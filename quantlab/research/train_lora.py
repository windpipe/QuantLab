"""Phase B: Contrastive LoRA fine-tuning for KronosPatternEncoder (zero future-return leakage).

Training strictly uses:
- Chronological Train split (first 70% of validated snapshot) with an Embargo gap before Val/Test.
- Pure shape-based positive pairs up to bar t (never future returns):
  1. Mined real BTC train-only candidates (Hammer, Hanging Man, Bullish Flag) + noisy augmentations.
  2. Canonical + realistic noisy/warped variations of all 12 built-in pattern classes.
  3. Self-supervised augmented pairs of real BTC train windows (jitter + duration warp).
"""
from __future__ import annotations

import json
import math
from pathlib import Path
import random
import sys
import time
from typing import Any

import numpy as np
import torch
import torch.nn as nn
import torch.nn.functional as F

from ..model import TIMEFRAMES, series as make_series
from ..store import QualityError, Store, now
from .eval import mine_rule_candidates
from .kronos_encoder import _prepare_kronos_6ch
from .lora import DEFAULT_LORA_TARGETS, PatternProjectionHead, inject_kronos_lora, save_lora_bundle
from .presets import (
    _double_variations,
    _engulfing_variations,
    _flag_variations,
    _hns_variations,
    _pinbar_variations,
)
from .windowing import candles_to_ohlcv, resample_ohlcv_window


def _augment_window(win: np.ndarray, rng: np.random.Generator, jitter: float = 0.0025) -> np.ndarray:
    """Shape-preserving OHLCV augmentation (price jitter + volume scale + mild duration warp)."""
    w = win.shape[0]
    arr = win.astype(np.float64, copy=True)
    # Mild time warp: crop 0..2 bars from start and resample back to w
    crop = int(rng.integers(0, min(3, max(1, w // 8))))
    if crop > 0:
        arr = resample_ohlcv_window(arr[crop:], w).astype(np.float64)
    noise = 1.0 + rng.normal(0.0, jitter, size=(w, 4))
    arr[:, :4] = np.maximum(arr[:, :4] * noise, 1e-6)
    arr[:, 1] = np.maximum(arr[:, 1], np.maximum(arr[:, 0], arr[:, 3]))
    arr[:, 2] = np.minimum(arr[:, 2], np.minimum(arr[:, 0], arr[:, 3]))
    vol_scale = float(rng.uniform(0.7, 1.35))
    arr[:, 4] = np.maximum(arr[:, 4] * vol_scale * (1.0 + rng.normal(0.0, 0.08, size=w)), 0.0)
    return arr.astype(np.float32)


def _supcon_loss(embeddings: torch.Tensor, labels: torch.Tensor, temperature: float = 0.07) -> torch.Tensor:
    """Supervised Contrastive Loss (Khosla et al.) on L2-normalized embeddings (B, D)."""
    device = embeddings.device
    b = embeddings.size(0)
    sim = torch.matmul(embeddings, embeddings.T) / temperature
    # Mask self-similarity
    self_mask = torch.eye(b, dtype=torch.bool, device=device)
    sim = sim.masked_fill(self_mask, -1e9)
    log_prob = sim - torch.logsumexp(sim, dim=1, keepdim=True)

    pos_mask = (labels.unsqueeze(0) == labels.unsqueeze(1)) & (~self_mask)
    pos_counts = pos_mask.sum(dim=1)
    valid = pos_counts > 0
    if not valid.any():
        return torch.tensor(0.0, device=device, requires_grad=True)
    mean_log_prob_pos = (pos_mask[valid].float() * log_prob[valid]).sum(dim=1) / pos_counts[valid].float()
    return -mean_log_prob_pos.mean()


def _build_short_pool(ohlcv_train: np.ndarray, times_train: list[int], rng: np.random.Generator) -> tuple[list[np.ndarray], list[int]]:
    """Build 16-bar short-scale labeled pool from Train-only real BTC + noisy canonical patterns."""
    mined = mine_rule_candidates(ohlcv_train, times_train, max_per_class=None)
    windows: list[np.ndarray] = []
    labels: list[int] = []

    class_sources: list[tuple[int, list[np.ndarray]]] = [
        (0, _pinbar_variations(downtrend=True, lower_wick_long=True, length=16)),   # hammer
        (1, _pinbar_variations(downtrend=False, lower_wick_long=True, length=16)),  # hanging_man
        (2, _pinbar_variations(downtrend=True, lower_wick_long=False, length=16)),  # inverted_hammer
        (3, _pinbar_variations(downtrend=False, lower_wick_long=False, length=16)), # shooting_star
        (4, _engulfing_variations(bullish=True, length=16)),                        # bullish_engulfing
        (5, _engulfing_variations(bullish=False, length=16)),                       # bearish_engulfing
    ]
    # Add real mined BTC Train hammers & hanging men directly to classes 0 and 1
    for s in mined["hammer"]:
        class_sources[0][1].append(ohlcv_train[s.bar_end_idx - 15 : s.bar_end_idx + 1].astype(np.float32))
    for s in mined["hanging_man"]:
        class_sources[1][1].append(ohlcv_train[s.bar_end_idx - 15 : s.bar_end_idx + 1].astype(np.float32))

    # Balance each pattern class with realistic augmented views
    target_per_class = 80
    for cid, base_list in class_sources:
        for _ in range(target_per_class):
            src = base_list[int(rng.integers(0, len(base_list)))]
            windows.append(_augment_window(src, rng, jitter=0.002))
            labels.append(cid)

    # Add real BTC self-supervised pairs (unique class ID per real window -> 2 augmented views each)
    n = ohlcv_train.shape[0]
    next_id = 100
    for _ in range(250):
        end_idx = int(rng.integers(16, n - 1))
        raw_w = ohlcv_train[end_idx - 15 : end_idx + 1].astype(np.float32)
        windows.append(raw_w)
        labels.append(next_id)
        windows.append(_augment_window(raw_w, rng, jitter=0.0015))
        labels.append(next_id)
        next_id += 1

    return windows, labels


def _build_mid_pool(ohlcv_train: np.ndarray, times_train: list[int], rng: np.random.Generator) -> tuple[list[np.ndarray], list[int]]:
    """Build 32-bar mid-scale labeled pool from Train-only real BTC + noisy canonical chart patterns."""
    mined = mine_rule_candidates(ohlcv_train, times_train, max_per_class=None)
    windows: list[np.ndarray] = []
    labels: list[int] = []

    class_sources: list[tuple[int, list[np.ndarray]]] = [
        (0, _flag_variations(bullish=True, length=32)),
        (1, _flag_variations(bullish=False, length=32)),
        (2, _hns_variations(inverse=False, length=32)),
        (3, _hns_variations(inverse=True, length=32)),
        (4, _double_variations(bottom=True, length=32)),
        (5, _double_variations(bottom=False, length=32)),
    ]
    for s in mined["bullish_flag"]:
        class_sources[0][1].append(ohlcv_train[s.bar_end_idx - 31 : s.bar_end_idx + 1].astype(np.float32))

    target_per_class = 80
    for cid, base_list in class_sources:
        for _ in range(target_per_class):
            src = base_list[int(rng.integers(0, len(base_list)))]
            windows.append(_augment_window(src, rng, jitter=0.0025))
            labels.append(cid)

    n = ohlcv_train.shape[0]
    next_id = 100
    for _ in range(250):
        end_idx = int(rng.integers(32, n - 1))
        raw_w = ohlcv_train[end_idx - 31 : end_idx + 1].astype(np.float32)
        windows.append(raw_w)
        labels.append(next_id)
        windows.append(_augment_window(raw_w, rng, jitter=0.002))
        labels.append(next_id)
        next_id += 1

    return windows, labels


def train_kronos_lora(
    store: Store,
    kronos_repo: str | Path,
    symbol: str = "BTCUSDT",
    timeframe: str = "5m",
    model_id: str = "NeoQuasar/Kronos-small",
    tokenizer_id: str = "NeoQuasar/Kronos-Tokenizer-base",
    output_name: str = "kronos-small-lora-v1",
    device: str = "cuda:0",
    epochs: int = 8,
    batch_size: int = 64,
    lr: float = 3e-4,
    lora_r: int = 16,
    lora_alpha: float = 32.0,
    seed: int = 42,
) -> dict[str, Any]:
    """Train Contrastive LoRA + Projection Head on chronological Train 70% split."""
    random.seed(seed)
    np.random.seed(seed)
    torch.manual_seed(seed)
    if torch.cuda.is_available():
        torch.cuda.manual_seed_all(seed)

    repo_path = str(Path(kronos_repo).resolve())
    if repo_path not in sys.path:
        sys.path.insert(0, repo_path)
    from model import Kronos, KronosTokenizer  # type: ignore[import-not-found]

    key = make_series(symbol, timeframe)
    step = TIMEFRAMES[timeframe]
    bars, manifest = store.read(key)
    if not manifest or not bars:
        raise QualityError(f"No stored snapshot for {key}")
    strict_bars, strict_manifest = store.strict(key, bars[0].time, bars[-1].time + step, manifest["revision"])
    ohlcv = candles_to_ohlcv(strict_bars)
    times = [c.time for c in strict_bars]

    # Strict chronological split: Train 70% | Embargo 128 bars | Held-out Test ~30%
    train_end = int(len(strict_bars) * 0.70)
    embargo = 128
    ohlcv_train = ohlcv[:train_end]
    times_train = times[:train_end]

    rng = np.random.default_rng(seed)
    short_wins, short_lbls = _build_short_pool(ohlcv_train, times_train, rng)
    mid_wins, mid_lbls = _build_mid_pool(ohlcv_train, times_train, rng)

    tokenizer = KronosTokenizer.from_pretrained(tokenizer_id).to(device).eval()
    for p in tokenizer.parameters():
        p.requires_grad = False
    backbone = Kronos.from_pretrained(model_id).to(device)
    replaced = inject_kronos_lora(backbone, target_names=DEFAULT_LORA_TARGETS, r=lora_r, alpha=lora_alpha, dropout=0.05)
    proj_head = PatternProjectionHead(d_model=backbone.d_model, dim=256).to(device)

    # Pre-tokenize training pools once with frozen KronosTokenizer (huge speedup!)
    def pretokenize(wins: list[np.ndarray]) -> tuple[torch.Tensor, torch.Tensor]:
        arr = _prepare_kronos_6ch(np.stack(wins, axis=0))
        s1_list, s2_list = [], []
        with torch.no_grad():
            for i in range(0, len(arr), 128):
                bt = torch.from_numpy(arr[i : i + 128]).to(device)
                t1, t2 = tokenizer.encode(bt, half=True)
                s1_list.append(t1.cpu())
                s2_list.append(t2.cpu())
        return torch.cat(s1_list, dim=0), torch.cat(s2_list, dim=0)

    short_s1, short_s2 = pretokenize(short_wins)
    short_y = torch.tensor(short_lbls, dtype=torch.long)
    mid_s1, mid_s2 = pretokenize(mid_wins)
    mid_y = torch.tensor(mid_lbls, dtype=torch.long)

    trainable = [p for p in backbone.parameters() if p.requires_grad] + list(proj_head.parameters())
    optimizer = torch.optim.AdamW(trainable, lr=lr, weight_decay=0.01)
    total_steps = epochs * (math.ceil(len(short_y) / batch_size) + math.ceil(len(mid_y) / batch_size))
    scheduler = torch.optim.lr_scheduler.CosineAnnealingLR(optimizer, T_max=max(1, total_steps))

    backbone.train()
    proj_head.train()
    t0 = time.perf_counter()
    epoch_losses: list[dict[str, float]] = []

    for ep in range(epochs):
        losses_s: list[float] = []
        losses_m: list[float] = []
        for scale, s1_all, s2_all, y_all, bucket in (
            ("short", short_s1, short_s2, short_y, losses_s),
            ("mid", mid_s1, mid_s2, mid_y, losses_m),
        ):
            perm = torch.randperm(len(y_all))
            for i in range(0, len(y_all), batch_size):
                idx = perm[i : i + batch_size]
                if len(idx) < 4:
                    continue
                b_s1 = s1_all[idx].to(device)
                b_s2 = s2_all[idx].to(device)
                b_y = y_all[idx].to(device)
                optimizer.zero_grad(set_to_none=True)
                _logits, hidden = backbone.decode_s1(b_s1, b_s2, stamp=None)
                emb = proj_head(hidden, scale=scale)
                loss = _supcon_loss(emb, b_y, temperature=0.07)
                loss.backward()
                torch.nn.utils.clip_grad_norm_(trainable, 1.0)
                optimizer.step()
                scheduler.step()
                bucket.append(float(loss.item()))
        epoch_losses.append(
            {
                "epoch": ep + 1,
                "short_loss": round(float(np.mean(losses_s)), 4),
                "mid_loss": round(float(np.mean(losses_m)), 4),
            }
        )

    elapsed_s = round(time.perf_counter() - t0, 2)
    out_dir = Path(store.root) / "pattern_research" / "models" / output_name
    lora_config = {
        "r": lora_r,
        "alpha": lora_alpha,
        "target_names": list(DEFAULT_LORA_TARGETS),
        "d_model": int(backbone.d_model),
        "dim": 256,
        "replaced_layers": len(replaced),
    }
    model_manifest = {
        "output_name": output_name,
        "base_model": model_id,
        "tokenizer_id": tokenizer_id,
        "series": key,
        "snapshot_revision": strict_manifest["revision"],
        "train_bars": train_end,
        "embargo_bars": embargo,
        "train_utc_range": [int(times[0]), int(times[train_end - 1])],
        "seed": seed,
        "epochs": epochs,
        "batch_size": batch_size,
        "lr": lr,
        "device": device,
        "trainable_params": sum(p.numel() for p in trainable),
        "elapsed_seconds": elapsed_s,
        "epoch_losses": epoch_losses,
        "trained_at": now(),
    }
    saved = save_lora_bundle(out_dir, backbone, proj_head, lora_config, model_manifest)
    saved["output_dir"] = str(out_dir)
    return saved
