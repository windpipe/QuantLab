"""Optional Kronos foundation-model PatternEncoder (lazy torch/Kronos imports).

Follows PATTERN_DETECTOR_DESIGN.md:
- Window-internal normalization only (lookahead-free).
- Frozen KronosTokenizer (BSQ s1/s2) + Kronos-small/base Transformer backbone.
- Optional LoRA adapter loading via `peft`.
- Short scale uses Recency/Last-token pooling to avoid diluting single-candle geometry;
  mid/long scales pool contextual hidden states for chart-pattern similarity.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np

from .windowing import l2_normalize_rows, normalize_window_ohlcv


class KronosUnavailableError(RuntimeError):
    """Raised when optional Kronos/PyTorch dependencies or model weights are unavailable."""


class KronosPatternEncoder:
    """Pluggable PatternEncoder backed by `shiyu-coder/Kronos` (optional [kronos] extra)."""

    def __init__(
        self,
        model_id: str = "NeoQuasar/Kronos-small",
        tokenizer_id: str = "NeoQuasar/Kronos-Tokenizer-base",
        lora_path: str | Path | None = None,
        device: str = "cpu",
        max_context: int = 512,
        dim: int = 256,
        backend: Any | None = None,
    ):
        self.model_id = model_id
        self.tokenizer_id = tokenizer_id
        self.lora_path = str(lora_path) if lora_path else None
        self.device = device
        self.max_context = max_context
        self.dim = dim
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
                "KronosPatternEncoder requires optional [kronos] dependencies (torch, transformers, peft). "
                "Install with: pip install -e '.[pattern,kronos]'"
            ) from exc
        try:
            # Support upstream shiyu-coder/Kronos package layout when installed in environment
            from model import Kronos, KronosTokenizer  # type: ignore[import-not-found]
        except ImportError as exc:
            raise KronosUnavailableError(
                "Upstream Kronos Python package (`shiyu-coder/Kronos`) is not installed in this environment. "
                "Install it or inject a compatible backend to run KronosPatternEncoder."
            ) from exc

        tokenizer = KronosTokenizer.from_pretrained(self.tokenizer_id).to(self.device).eval()
        backbone = Kronos.from_pretrained(self.model_id).to(self.device).eval()
        if self.lora_path:
            try:
                from peft import PeftModel
            except ImportError as exc:
                raise KronosUnavailableError("Loading a LoRA adapter requires `peft`.") from exc
            backbone = PeftModel.from_pretrained(backbone, self.lora_path).to(self.device).eval()
        self._backend = _UpstreamKronosBackend(tokenizer=tokenizer, backbone=backbone, device=self.device)
        return self._backend

    def _pool_hidden(self, hidden: np.ndarray, scale: str) -> np.ndarray:
        """Pool per-bar hidden states (B, W, H) into (B, H) without diluting short-candle signals."""
        if hidden.ndim != 3:
            raise ValueError("hidden states must have shape (B, W, H)")
        if scale == "short":
            # Recency weighting: focus on final 3 bars + light context mean
            w = hidden.shape[1]
            ctx_mean = np.mean(hidden, axis=1) * 0.25
            if w >= 3:
                recent = hidden[:, -3, :] * 0.15 + hidden[:, -2, :] * 0.25 + hidden[:, -1, :] * 0.60
            else:
                recent = hidden[:, -1, :]
            return (recent * 0.75 + ctx_mean).astype(np.float32)
        # mid / long chart patterns: combine global mean and final-state summary
        global_mean = np.mean(hidden, axis=1)
        tail_mean = np.mean(hidden[:, max(0, hidden.shape[1] // 2) :, :], axis=1)
        return (0.5 * global_mean + 0.5 * tail_mean).astype(np.float32)

    def _project_dim(self, pooled: np.ndarray) -> np.ndarray:
        """Deterministic projection/slice to `self.dim` when no trained projection head is attached."""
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
        norm_batch = np.stack([normalize_window_ohlcv(w) for w in windows], axis=0)
        backend = self._ensure_backend()
        hidden = np.asarray(backend.encode_hidden(norm_batch), dtype=np.float32)
        pooled = self._pool_hidden(hidden, scale)
        return self._project_dim(pooled)


class _UpstreamKronosBackend:
    """Thin adapter around upstream `KronosTokenizer` + `Kronos` hidden-state forward pass."""

    def __init__(self, tokenizer: Any, backbone: Any, device: str):
        self.tokenizer = tokenizer
        self.backbone = backbone
        self.device = device

    def encode_hidden(self, norm_windows: np.ndarray) -> np.ndarray:
        import torch

        with torch.no_grad():
            x = torch.from_numpy(norm_windows).to(self.device)
            tokens = self.tokenizer.encode(x)
            if isinstance(tokens, tuple):
                s1, s2 = tokens[0], tokens[1]
                out = self.backbone(s1, s2, return_hidden=True)
            else:
                out = self.backbone(tokens, return_hidden=True)
            hidden = out[0] if isinstance(out, tuple) else out
            return hidden.detach().cpu().numpy()
