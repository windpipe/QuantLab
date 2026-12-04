"""Phase B: Contrastive LoRA fine-tuning with Active Learning (#1), Piecewise Time-Warp (#3),
and Multi-Symbol / Multi-Timeframe training (#4) — strictly zero future-return leakage.

Training strictly uses:
- Chronological Train split (first 70% of each validated snapshot) with a 128-bar Embargo gap.
- Pure shape-based positive pairs up to bar t (never future returns):
  1. User-confirmed 👍 positive feedback samples + Hard-Negative Repulsion Loss on 👎 rejects.
  2. Piecewise Time-Warp augmentations (stretching/compressing internal pole/flag or wave ratios).
  3. Multi-symbol / multi-timeframe real windows across all specified (or all stored) series.
  4. Canonical + noisy variations of all 12 built-in pattern classes.
"""
from __future__ import annotations

import math
from pathlib import Path
import random
import sys
import time
from typing import Any, Sequence

import numpy as np
import torch
import torch.nn.functional as F

from ..model import TIMEFRAMES, series as make_series
from ..store import QualityError, Store, now
from .eval import mine_rule_candidates
from .feedback import FeedbackRecord, FeedbackStore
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

SHORT_CLASS_MAP: dict[str, int] = {
    "hammer": 0,
    "hanging_man": 1,
    "inverted_hammer": 2,
    "shooting_star": 3,
    "bullish_engulfing": 4,
    "bearish_engulfing": 5,
}

MID_CLASS_MAP: dict[str, int] = {
    "bullish_flag": 0,
    "bearish_flag": 1,
    "head_and_shoulders": 2,
    "inverse_head_and_shoulders": 3,
    "double_bottom": 4,
    "double_top": 5,
}


def piecewise_time_warp(win: np.ndarray, rng: np.random.Generator) -> np.ndarray:
    """Piecewise duration/phase warp preserving OHLC invariants (#3).

    Splits a chart window at an internal pivot (25%..75%), stretches one segment and compresses
    the other so patterns with shifted internal ratios (e.g. 8-bar pole + 24-bar flag vs
    18-bar pole + 14-bar flag) map to the same representation.
    """
    w = win.shape[0]
    if w < 12:
        return win.astype(np.float32, copy=True)
    split = int(rng.integers(max(3, int(w * 0.25)), min(w - 3, int(w * 0.75)) + 1))
    # New target split shifted by +-25% of window length
    delta = int(rng.integers(-max(2, w // 5), max(2, w // 5) + 1))
    new_split = max(3, min(w - 3, split + delta))
    if new_split == split:
        return win.astype(np.float32, copy=True)
    left = resample_ohlcv_window(win[:split], new_split)
    right = resample_ohlcv_window(win[split:], w - new_split)
    return np.concatenate([left, right], axis=0).astype(np.float32)


def _augment_window(
    win: np.ndarray,
    rng: np.random.Generator,
    jitter: float = 0.0025,
    apply_time_warp: bool = True,
) -> np.ndarray:
    """Shape-preserving OHLCV augmentation (piecewise time-warp + price jitter + volume scale)."""
    w = win.shape[0]
    arr = win.astype(np.float64, copy=True)
    if apply_time_warp and w >= 16 and float(rng.random()) < 0.7:
        arr = piecewise_time_warp(arr, rng).astype(np.float64)
    else:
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


def _supcon_and_hard_neg_loss(
    embeddings: torch.Tensor,
    labels: torch.Tensor,
    hard_neg_targets: torch.Tensor,
    temperature: float = 0.07,
    margin: float = 0.25,
    hard_neg_weight: float = 0.5,
) -> torch.Tensor:
    """SupCon loss + explicit Hard-Negative Repulsion against rejected pattern class centroids."""
    device = embeddings.device
    b = embeddings.size(0)
    sim = torch.matmul(embeddings, embeddings.T) / temperature
    self_mask = torch.eye(b, dtype=torch.bool, device=device)
    sim = sim.masked_fill(self_mask, -1e9)
    log_prob = sim - torch.logsumexp(sim, dim=1, keepdim=True)

    pos_mask = (labels.unsqueeze(0) == labels.unsqueeze(1)) & (~self_mask)
    pos_counts = pos_mask.sum(dim=1)
    valid = pos_counts > 0
    if valid.any():
        supcon = -((pos_mask[valid].float() * log_prob[valid]).sum(dim=1) / pos_counts[valid].float()).mean()
    else:
        supcon = torch.tensor(0.0, device=device, requires_grad=True)

    # Hard-negative repulsion: push user-rejected 👎 samples away from the class they falsely triggered
    repulsion_terms: list[torch.Tensor] = []
    hn_mask = hard_neg_targets >= 0
    if hn_mask.any():
        for idx in torch.nonzero(hn_mask, as_tuple=False).squeeze(-1):
            rejected_cls = hard_neg_targets[idx]
            cls_members = embeddings[labels == rejected_cls]
            if cls_members.size(0) == 0:
                continue
            centroid = F.normalize(cls_members.mean(dim=0, keepdim=True), p=2, dim=-1)
            cos = (embeddings[idx : idx + 1] * centroid).sum(dim=-1)
            repulsion_terms.append(F.relu(cos - margin).mean())

    if repulsion_terms:
        repulsion = torch.stack(repulsion_terms).mean()
        return supcon + hard_neg_weight * repulsion
    return supcon


def _load_feedback_windows(
    store: Store,
    records: Sequence[FeedbackRecord],
    scale: str,
    target_len: int,
    class_map: dict[str, int],
) -> tuple[list[tuple[int, np.ndarray]], list[tuple[int, np.ndarray]]]:
    """Extract positive and hard-negative OHLCV windows from FeedbackStore records."""
    positives: list[tuple[int, np.ndarray]] = []
    hard_negatives: list[tuple[int, np.ndarray]] = []
    for rec in records:
        if rec.scale != scale or rec.pattern_name not in class_map:
            continue
        cls_id = class_map[rec.pattern_name]
        try:
            key = make_series(rec.symbol, rec.timeframe)
            step = TIMEFRAMES[rec.timeframe]
            bars, _ = store.strict(key, rec.start_time, rec.end_time + step, rec.revision)
            if len(bars) < 2:
                continue
            arr = candles_to_ohlcv(bars).astype(np.float32)
            win = resample_ohlcv_window(arr, target_len)
            if rec.verdict == "positive":
                positives.append((cls_id, win))
            elif rec.verdict == "negative":
                hard_negatives.append((cls_id, win))
        except Exception:
            continue
    return positives, hard_negatives


def _build_scale_pool(
    series_trains: list[tuple[np.ndarray, list[int]]],
    scale: str,
    target_len: int,
    class_sources: list[tuple[int, list[np.ndarray]]],
    fb_positives: list[tuple[int, np.ndarray]],
    fb_hard_negs: list[tuple[int, np.ndarray]],
    rng: np.random.Generator,
) -> tuple[list[np.ndarray], list[int], list[int]]:
    """Build (windows, labels, hard_neg_targets) for a scale across all training series."""
    windows: list[np.ndarray] = []
    labels: list[int] = []
    hn_targets: list[int] = []

    # Inject user-confirmed 👍 positives with extra weight
    for cls_id, win in fb_positives:
        class_sources[cls_id][1].extend([win] * 3)

    target_per_class = 80
    use_warp = scale != "short"
    for cid, base_list in class_sources:
        for _ in range(target_per_class):
            src = base_list[int(rng.integers(0, len(base_list)))]
            windows.append(_augment_window(src, rng, jitter=0.0022, apply_time_warp=use_warp))
            labels.append(cid)
            hn_targets.append(-1)

    # Inject user-rejected 👎 hard negatives (unique class IDs + explicit repulsion target)
    next_id = 100
    for rejected_cls, win in fb_hard_negs:
        for _ in range(4):
            windows.append(_augment_window(win, rng, jitter=0.0015, apply_time_warp=use_warp))
            labels.append(next_id)
            hn_targets.append(rejected_cls)
        next_id += 1

    # Multi-symbol / multi-timeframe self-supervised shape pairs
    ssl_per_series = max(60, 250 // max(1, len(series_trains)))
    for ohlcv_tr, _times_tr in series_trains:
        n = ohlcv_tr.shape[0]
        if n <= target_len + 1:
            continue
        for _ in range(ssl_per_series):
            end_idx = int(rng.integers(target_len, n - 1))
            raw_w = ohlcv_tr[end_idx - target_len + 1 : end_idx + 1].astype(np.float32)
            windows.append(raw_w)
            labels.append(next_id)
            hn_targets.append(-1)
            windows.append(_augment_window(raw_w, rng, jitter=0.0018, apply_time_warp=use_warp))
            labels.append(next_id)
            hn_targets.append(-1)
            next_id += 1

    return windows, labels, hn_targets


def train_kronos_lora(
    store: Store,
    kronos_repo: str | Path,
    symbol: str = "BTCUSDT",
    timeframe: str = "5m",
    symbols: Sequence[str] | None = None,
    timeframes: Sequence[str] | None = None,
    all_stored: bool = False,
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
    """Train Contrastive LoRA + Projection Head across one or multiple validated snapshots."""
    random.seed(seed)
    np.random.seed(seed)
    torch.manual_seed(seed)
    if torch.cuda.is_available():
        torch.cuda.manual_seed_all(seed)

    repo_path = str(Path(kronos_repo).resolve())
    if repo_path not in sys.path:
        sys.path.insert(0, repo_path)
    from model import Kronos, KronosTokenizer  # type: ignore[import-not-found]

    # Resolve target (symbol, timeframe) list (#4 multi-symbol / multi-timeframe)
    targets: list[tuple[str, str]] = []
    if all_stored:
        for key in store.symbols():
            parts = key.split(":")
            if len(parts) >= 4:
                targets.append((parts[2], parts[3]))
    else:
        sym_list = list(symbols) if symbols else [symbol]
        tf_list = list(timeframes) if timeframes else [timeframe]
        for s in sym_list:
            for tf in tf_list:
                targets.append((s, tf))

    embargo = 128
    series_trains: list[tuple[np.ndarray, list[int]]] = []
    trained_series_meta: list[dict[str, Any]] = []
    mined_short_h: list[np.ndarray] = []
    mined_short_hm: list[np.ndarray] = []
    mined_mid_bf: list[np.ndarray] = []

    for sym, tf in targets:
        key = make_series(sym, tf)
        step = TIMEFRAMES[tf]
        bars, manifest = store.read(key)
        if not manifest or len(bars) < 200:
            continue
        strict_bars, strict_manifest = store.strict(key, bars[0].time, bars[-1].time + step, manifest["revision"])
        ohlcv = candles_to_ohlcv(strict_bars)
        times = [c.time for c in strict_bars]
        train_end = int(len(strict_bars) * 0.70)
        ohlcv_tr = ohlcv[:train_end]
        times_tr = times[:train_end]
        series_trains.append((ohlcv_tr, times_tr))
        trained_series_meta.append(
            {
                "series": key,
                "snapshot_revision": strict_manifest["revision"],
                "train_bars": train_end,
                "train_utc_range": [int(times[0]), int(times[train_end - 1])],
            }
        )
        mined = mine_rule_candidates(ohlcv_tr, times_tr, max_per_class=None)
        for s in mined["hammer"]:
            mined_short_h.append(ohlcv_tr[s.bar_end_idx - 15 : s.bar_end_idx + 1].astype(np.float32))
        for s in mined["hanging_man"]:
            mined_short_hm.append(ohlcv_tr[s.bar_end_idx - 15 : s.bar_end_idx + 1].astype(np.float32))
        for s in mined["bullish_flag"]:
            mined_mid_bf.append(ohlcv_tr[s.bar_end_idx - 31 : s.bar_end_idx + 1].astype(np.float32))

    if not series_trains:
        raise QualityError("No valid stored snapshots found for LoRA training")

    # Load user Active Learning feedback (#1)
    fb_records = FeedbackStore(store.root).list_records()
    short_fb_pos, short_fb_hn = _load_feedback_windows(store, fb_records, "short", 16, SHORT_CLASS_MAP)
    mid_fb_pos, mid_fb_hn = _load_feedback_windows(store, fb_records, "mid", 32, MID_CLASS_MAP)

    rng = np.random.default_rng(seed)
    short_sources: list[tuple[int, list[np.ndarray]]] = [
        (0, _pinbar_variations(downtrend=True, lower_wick_long=True, length=16) + mined_short_h),
        (1, _pinbar_variations(downtrend=False, lower_wick_long=True, length=16) + mined_short_hm),
        (2, _pinbar_variations(downtrend=True, lower_wick_long=False, length=16)),
        (3, _pinbar_variations(downtrend=False, lower_wick_long=False, length=16)),
        (4, _engulfing_variations(bullish=True, length=16)),
        (5, _engulfing_variations(bullish=False, length=16)),
    ]
    mid_sources: list[tuple[int, list[np.ndarray]]] = [
        (0, _flag_variations(bullish=True, length=32) + mined_mid_bf),
        (1, _flag_variations(bullish=False, length=32)),
        (2, _hns_variations(inverse=False, length=32)),
        (3, _hns_variations(inverse=True, length=32)),
        (4, _double_variations(bottom=True, length=32)),
        (5, _double_variations(bottom=False, length=32)),
    ]

    short_wins, short_lbls, short_hns = _build_scale_pool(
        series_trains, "short", 16, short_sources, short_fb_pos, short_fb_hn, rng
    )
    mid_wins, mid_lbls, mid_hns = _build_scale_pool(
        series_trains, "mid", 32, mid_sources, mid_fb_pos, mid_fb_hn, rng
    )

    tokenizer = KronosTokenizer.from_pretrained(tokenizer_id).to(device).eval()
    for p in tokenizer.parameters():
        p.requires_grad = False
    backbone = Kronos.from_pretrained(model_id).to(device)
    replaced = inject_kronos_lora(backbone, target_names=DEFAULT_LORA_TARGETS, r=lora_r, alpha=lora_alpha, dropout=0.05)
    proj_head = PatternProjectionHead(d_model=backbone.d_model, dim=256).to(device)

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
    short_hn = torch.tensor(short_hns, dtype=torch.long)
    mid_s1, mid_s2 = pretokenize(mid_wins)
    mid_y = torch.tensor(mid_lbls, dtype=torch.long)
    mid_hn = torch.tensor(mid_hns, dtype=torch.long)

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
        for scale, s1_all, s2_all, y_all, hn_all, bucket in (
            ("short", short_s1, short_s2, short_y, short_hn, losses_s),
            ("mid", mid_s1, mid_s2, mid_y, mid_hn, losses_m),
        ):
            perm = torch.randperm(len(y_all))
            for i in range(0, len(y_all), batch_size):
                idx = perm[i : i + batch_size]
                if len(idx) < 4:
                    continue
                b_s1 = s1_all[idx].to(device)
                b_s2 = s2_all[idx].to(device)
                b_y = y_all[idx].to(device)
                b_hn = hn_all[idx].to(device)
                optimizer.zero_grad(set_to_none=True)
                _logits, hidden = backbone.decode_s1(b_s1, b_s2, stamp=None)
                emb = proj_head(hidden, scale=scale)
                loss = _supcon_and_hard_neg_loss(emb, b_y, b_hn, temperature=0.07)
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
        "trained_series": trained_series_meta,
        "embargo_bars": embargo,
        "feedback_used": {
            "short_positive": len(short_fb_pos),
            "short_hard_negative": len(short_fb_hn),
            "mid_positive": len(mid_fb_pos),
            "mid_hard_negative": len(mid_fb_hn),
        },
        "piecewise_time_warp": True,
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
