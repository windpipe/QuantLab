"""Optional Kronos foundation-model PatternEncoder (lazy torch/Kronos imports).

Follows upstream `shiyu-coder/Kronos` (`model/kronos.py`) exact contract:
- 6-channel input [open, high, low, close, volume, amount], where amount = volume * mean(OHLC).
- Strictly window-internal z-score normalization clipped to [-5, 5] (lookahead-free).
- Frozen `KronosTokenizer.encode(x, half=True)` -> `(s1_ids, s2_ids)`.
- `Kronos.decode_s1(s1_ids, s2_ids)` -> contextual Transformer hidden states `[B, W, d_model]`.
- Optional LoRA adapter loading via `peft`.
- Short scale uses Recency/Last-token pooling; mid/long scales pool contextual hidden states.
"""
from __future__ import annotations

import os
from pathlib import Path
import sys
from typing import Any

import numpy as np

from .windowing import l2_normalize_rows, normalize_window_ohlcv


class KronosUnavailableError(RuntimeError):
    """Raised when optional Kronos/PyTorch dependencies or model weights are unavailable."""


def _prepare_kronos_6ch(windows: np.ndarray, clip: float = 5.0) -> np.ndarray:
    """Convert raw (B, W, 5) [O,H,L,C,V] windows into upstream Kronos (B, W, 6) normalized tensor.

    Strictly uses per-window statistics only (zero lookahead).
    """
    b, w, _ = windows.shape
    out = np.empty((b, w, 6), dtype=np.float32)
    for i in range(b):
        arr = windows[i].astype(np.float64, copy=False)
        if np.any(arr[:, :4] <= 0) or not np.all(np.isfinite(arr)):
            raise ValueError("Invalid non-positive price or non-finite OHLCV in window")
        mean_price = np.mean(arr[:, :4], axis=1)
        vol = np.maximum(arr[:, 4], 0.0)
        amt = vol * mean_price
        x6 = np.column_stack([arr[:, :4], vol, amt])
        x_mean = np.mean(x6, axis=0)
        x_std = np.std(x6, axis=0)
        norm = (x6 - x_mean) / (x_std + 1e-5)
        out[i] = np.clip(norm, -clip, clip).astype(np.float32)
    return out


class KronosPatternEncoder:
    """Pluggable PatternEncoder backed by `shiyu-coder/Kronos` (optional [kronos] extra)."""

    def __init__(
        self,
        model_id: str = "NeoQuasar/Kronos-small",
        tokenizer_id: str = "NeoQuasar/Kronos-Tokenizer-base",
        lora_path: str | Path | None = None,
        kronos_repo: str | Path | None = None,
        device: str = "cpu",
        max_context: int = 512,
        dim: int = 256,
        batch_size: int = 64,
        backend: Any | None = None,
    ):
        self.model_id = model_id
        self.tokenizer_id = tokenizer_id
        self.lora_path = str(lora_path) if lora_path else None
        self.kronos_repo = str(kronos_repo) if kronos_repo else os.environ.get("KRONOS_REPO_PATH")
        self.device = device
        self.max_context = max_context
        self.dim = dim
        self.batch_size = max(1, batch_size)
        suffix = Path(lora_path).name if lora_path else "zeroshot"
        slug = model_id.split("/")[-1].lower()
        self.encoder_id = f"kronos-{slug}-{suffix}"
        self.encoder_version = f"{self.encoder_id}-ctx{max_context}-d{dim}"
        self._backend = backend  # injectable for testing without downloading weights

    def _ensure_backend(self) -> Any:
        if self._backend is not None:
            return self._backend
        try:
            import torch  # noqa: F401
        except ImportError as exc:
            raise KronosUnavailableError(
                "KronosPatternEncoder requires optional [kronos] dependencies (torch, einops, huggingface_hub). "
                "Install with: pip install -e '.[pattern,kronos]'"
            ) from exc

        if self.kronos_repo:
            repo_path = str(Path(self.kronos_repo).resolve())
            if repo_path not in sys.path:
                sys.path.insert(0, repo_path)

        try:
            from model import Kronos, KronosTokenizer  # type: ignore[import-not-found]
        except ImportError as exc:
            raise KronosUnavailableError(
                "Upstream Kronos Python package (`shiyu-coder/Kronos`) is not importable. "
                "Set KRONOS_REPO_PATH or pass kronos_repo=... pointing to the cloned Kronos repo."
            ) from exc

        tokenizer = KronosTokenizer.from_pretrained(self.tokenizer_id).to(self.device).eval()
        backbone = Kronos.from_pretrained(self.model_id).to(self.device).eval()
        proj_head = None
        if self.lora_path:
            from .lora import load_lora_bundle

            proj_head, cfg = load_lora_bundle(Path(self.lora_path), backbone, device=self.device)
            self.dim = int(cfg["dim"])
        self._backend = _UpstreamKronosBackend(
            tokenizer=tokenizer, backbone=backbone, device=self.device, batch_size=self.batch_size, proj_head=proj_head
        )
        return self._backend

    def _pool_hidden(self, hidden: np.ndarray, scale: str) -> np.ndarray:
        """Pool per-bar hidden states (B, W, H) into (B, H) without diluting short-candle signals."""
        if hidden.ndim != 3:
            raise ValueError("hidden states must have shape (B, W, H)")
        if scale == "short":
            w = hidden.shape[1]
            ctx_mean = np.mean(hidden, axis=1) * 0.25
            if w >= 3:
                recent = hidden[:, -3, :] * 0.15 + hidden[:, -2, :] * 0.25 + hidden[:, -1, :] * 0.60
            else:
                recent = hidden[:, -1, :]
            return (recent * 0.75 + ctx_mean).astype(np.float32)
        global_mean = np.mean(hidden, axis=1)
        tail_mean = np.mean(hidden[:, max(0, hidden.shape[1] // 2) :, :], axis=1)
        return (0.5 * global_mean + 0.5 * tail_mean).astype(np.float32)

    def _project_dim(self, pooled: np.ndarray) -> np.ndarray:
        h = pooled.shape[1]
        if h == self.dim:
            return l2_normalize_rows(pooled)
        if h > self.dim:
            return l2_normalize_rows(pooled[:, : self.dim])
        padded = np.zeros((pooled.shape[0], self.dim), dtype=np.float32)
        padded[:, :h] = pooled
        return l2_normalize_rows(padded)

    def encode_batch(self, windows: np.ndarray, scale: str) -> np.ndarray:
        if windows.ndim != 3 or windows.shape[2] != 5:
            raise ValueError("windows must have shape (B, W, 5)")
        if windows.shape[0] == 0:
            return np.empty((0, self.dim), dtype=np.float32)
        if windows.shape[1] > self.max_context:
            windows = windows[:, -self.max_context :, :]
        backend = self._ensure_backend()
        if isinstance(backend, _UpstreamKronosBackend):
            norm_batch = _prepare_kronos_6ch(windows)
            if backend.proj_head is not None:
                return backend.encode_projected(norm_batch, scale=scale)
        else:
            norm_batch = np.stack([normalize_window_ohlcv(w) for w in windows], axis=0)
        hidden = np.asarray(backend.encode_hidden(norm_batch), dtype=np.float32)
        pooled = self._pool_hidden(hidden, scale)
        return self._project_dim(pooled)


class _UpstreamKronosBackend:
    """Adapter around upstream `KronosTokenizer.encode(..., half=True)` + `Kronos.decode_s1(...)`."""

    def __init__(self, tokenizer: Any, backbone: Any, device: str, batch_size: int = 64, proj_head: Any | None = None):
        self.tokenizer = tokenizer
        self.backbone = backbone
        self.device = device
        self.batch_size = batch_size
        self.proj_head = proj_head

    def encode_hidden(self, norm_windows_6ch: np.ndarray) -> np.ndarray:
        import torch

        chunks: list[np.ndarray] = []
        n = norm_windows_6ch.shape[0]
        with torch.no_grad():
            for start in range(0, n, self.batch_size):
                batch = torch.from_numpy(norm_windows_6ch[start : start + self.batch_size]).to(self.device)
                tokens = self.tokenizer.encode(batch, half=True)
                s1_ids, s2_ids = tokens[0], tokens[1]
                _s1_logits, context = self.backbone.decode_s1(s1_ids, s2_ids, stamp=None)
                chunks.append(context.detach().cpu().numpy())
        return np.concatenate(chunks, axis=0)

    def encode_projected(self, norm_windows_6ch: np.ndarray, scale: str) -> np.ndarray:
        import torch

        chunks: list[np.ndarray] = []
        n = norm_windows_6ch.shape[0]
        with torch.no_grad():
            for start in range(0, n, self.batch_size):
                batch = torch.from_numpy(norm_windows_6ch[start : start + self.batch_size]).to(self.device)
                tokens = self.tokenizer.encode(batch, half=True)
                s1_ids, s2_ids = tokens[0], tokens[1]
                _s1_logits, context = self.backbone.decode_s1(s1_ids, s2_ids, stamp=None)
                emb = self.proj_head(context, scale=scale)
                chunks.append(emb.detach().cpu().numpy())
        return np.concatenate(chunks, axis=0).astype(np.float32)
