"""Phase A evaluation & benchmark suite for PatternEncoder implementations.

Measures Precision@K, Hammer vs Hanging Man separation, index build time,
query latency (ms), and index memory footprint (MB) on real or synthetic snapshots.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
import json
from pathlib import Path
import time
from typing import Sequence

import numpy as np

from ..model import TIMEFRAMES, series as make_series
from ..store import QualityError, Store
from .encoder import NormalizedOhlcvEncoder, PatternEncoder
from .index import MultiScalePatternIndex, suppress_overlapping
from .windowing import candles_to_ohlcv, slice_sliding_windows


@dataclass(frozen=True)
class LabeledSample:
    label: str
    scale: str
    start_time: int
    end_time: int
    bar_end_idx: int


def mine_rule_candidates(
    ohlcv: np.ndarray,
    times: Sequence[int],
    max_per_class: int | None = None,
) -> dict[str, list[LabeledSample]]:
    """Mine unambiguous rule-based reference samples from real OHLCV for Phase A probing.

    Used purely as a benchmark reference set (not as the production detector).
    """
    n = ohlcv.shape[0]
    out: dict[str, list[LabeledSample]] = {
        "hammer": [],
        "hanging_man": [],
        "bullish_flag": [],
    }
    if n < 60:
        return out

    # 1. Short-scale Hammer vs Hanging Man (16-bar window: 15 prior bars + final signal candle)
    for i in range(20, n - 1):
        o, h, l, c, _v = ohlcv[i]
        rng = h - l
        if rng <= 0:
            continue
        body = abs(c - o)
        lower_wick = min(o, c) - l
        upper_wick = h - max(o, c)
        if lower_wick < 2.2 * max(body, rng * 0.05) or upper_wick > 0.25 * rng:
            continue
        prior_ret = (ohlcv[i - 1, 3] - ohlcv[i - 15, 3]) / max(ohlcv[i - 15, 3], 1e-8)
        if prior_ret <= -0.012 and (max_per_class is None or len(out["hammer"]) < max_per_class):
            if not out["hammer"] or i - out["hammer"][-1].bar_end_idx >= 16:
                out["hammer"].append(
                    LabeledSample("hammer", "short", int(times[i - 15]), int(times[i]), i)
                )
        elif prior_ret >= 0.012 and (max_per_class is None or len(out["hanging_man"]) < max_per_class):
            if not out["hanging_man"] or i - out["hanging_man"][-1].bar_end_idx >= 16:
                out["hanging_man"].append(
                    LabeledSample("hanging_man", "short", int(times[i - 15]), int(times[i]), i)
                )

    # 2. Mid-scale Bullish Flag (32-bar window: 12-bar strong rally + 20-bar mild consolidation)
    for i in range(32, n - 1):
        if max_per_class is not None and len(out["bullish_flag"]) >= max_per_class:
            break
        if out["bullish_flag"] and i - out["bullish_flag"][-1].bar_end_idx < 32:
            continue
        w = ohlcv[i - 31 : i + 1]
        pole_ret = (w[11, 3] - w[0, 0]) / max(w[0, 0], 1e-8)
        if pole_ret < 0.025:
            continue
        pole_height = max(float(np.max(w[:12, 1]) - np.min(w[:12, 2])), 1e-8)
        flag_low = float(np.min(w[12:, 2]))
        flag_high = float(np.max(w[12:, 1]))
        retrace = (float(np.max(w[:12, 1])) - flag_low) / pole_height
        flag_end_ret = (w[-1, 3] - w[12, 0]) / max(w[12, 0], 1e-8)
        if 0.10 <= retrace <= 0.55 and -0.02 <= flag_end_ret <= 0.005 and flag_high <= float(np.max(w[:12, 1])) * 1.005:
            out["bullish_flag"].append(
                LabeledSample("bullish_flag", "mid", int(times[i - 31]), int(times[i]), i)
            )

    return out


def evaluate_encoder(
    store: Store,
    symbol: str = "BTCUSDT",
    timeframe: str = "5m",
    encoder: PatternEncoder | None = None,
    top_k: int = 20,
    save_report: bool = True,
) -> dict:
    """Run Phase A benchmark on a validated snapshot and return metrics + Go/No-Go status."""
    enc = encoder or NormalizedOhlcvEncoder()
    key = make_series(symbol, timeframe)
    step = TIMEFRAMES[timeframe]
    bars, manifest = store.read(key)
    if not manifest or not bars:
        raise QualityError(f"No stored snapshot for {key}")
    strict_bars, strict_manifest = store.strict(key, bars[0].time, bars[-1].time + step, manifest["revision"])
    ohlcv = candles_to_ohlcv(strict_bars)
    times = [c.time for c in strict_bars]

    samples_by_class = mine_rule_candidates(ohlcv, times, max_per_class=None)
    ms_index = MultiScalePatternIndex(store.root)

    # Index short (w=16) and mid (w=32) scales
    scale_metrics: dict[str, dict] = {}
    loaded_indices: dict[str, tuple] = {}
    for scale, w in (("short", 16), ("mid", 32)):
        t0 = time.perf_counter()
        windows, meta_rows = slice_sliding_windows(ohlcv, times, w, stride=1)
        encode_t0 = time.perf_counter()
        vecs = enc.encode_batch(windows, scale=scale)
        encode_ms = (time.perf_counter() - encode_t0) * 1000.0
        ms_index.save_index(
            series_key=key,
            revision=strict_manifest["revision"],
            encoder_id=enc.encoder_id,
            encoder_version=enc.encoder_version,
            scale=scale,
            window_bars=w,
            stride=1,
            vectors=vecs,
            meta_rows=meta_rows,
        )
        vindex, loaded_meta, idx_manifest = ms_index.load_index(
            key, strict_manifest["revision"], enc.encoder_id, scale, w
        )
        total_ms = (time.perf_counter() - t0) * 1000.0
        ram_mb = (vecs.nbytes) / (1024.0 * 1024.0)
        loaded_indices[scale] = (vindex, loaded_meta)
        scale_metrics[scale] = {
            "window_bars": w,
            "vector_count": len(loaded_meta),
            "dim": enc.dim,
            "backend": idx_manifest["backend"],
            "ram_mb": round(ram_mb, 3),
            "encode_ms": round(encode_ms, 2),
            "total_build_ms": round(total_ms, 2),
        }

    # Evaluate Precision@K (leave-one-out against mined class samples) & Hammer vs Hanging Man separation
    class_results: dict[str, dict] = {}
    query_latencies_ms: list[float] = []

    for cls_name, cls_samples in samples_by_class.items():
        if len(cls_samples) < 2:
            class_results[cls_name] = {"sample_count": len(cls_samples), "precision_at_k": None}
            continue
        scale = cls_samples[0].scale
        w = 16 if scale == "short" else 32
        vindex, meta_rows = loaded_indices[scale]

        # Build time set of all same-class windows across the full series; evaluate up to 30 evenly spaced queries
        same_times = [s.end_time for s in cls_samples]
        query_indices = np.linspace(0, len(cls_samples) - 1, min(30, len(cls_samples)), dtype=int)
        query_samples = [cls_samples[int(qi)] for qi in query_indices]
        precisions: list[float] = []
        for s in query_samples:
            q_win = ohlcv[s.bar_end_idx - w + 1 : s.bar_end_idx + 1].astype(np.float32)
            qt0 = time.perf_counter()
            q_vec = enc.encode_batch(q_win[None, :, :], scale=scale)[0]
            raw_scores, raw_idxs = vindex.search(q_vec, min(len(vindex), max(top_k * 10, 200)))
            cands = [
                {
                    "bar_end_idx": int(meta_rows[idx]["bar_end_idx"]),
                    "start_time": int(meta_rows[idx]["start_time"]),
                    "end_time": int(meta_rows[idx]["end_time"]),
                    "similarity": float(score),
                }
                for score, idx in zip(raw_scores.tolist(), raw_idxs.tolist())
                if idx >= 0
            ]
            kept = suppress_overlapping(
                cands,
                top_k=top_k,
                max_iou=0.3,
                min_gap_ms=max(step, (w // 2) * step),
                exclude_interval=(s.start_time, s.end_time + step),
            )
            query_latencies_ms.append((time.perf_counter() - qt0) * 1000.0)
            if not kept:
                continue
            hits = sum(
                1
                for item in kept
                if any(abs(item["end_time"] - st) <= 3 * step for st in same_times if st != s.end_time)
            )
            precisions.append(hits / len(kept))

        class_results[cls_name] = {
            "sample_count": len(cls_samples),
            "evaluated_queries": len(precisions),
            f"precision_at_{top_k}": round(float(np.mean(precisions)), 4) if precisions else None,
        }

    # Hammer vs Hanging Man cosine separation (same-class mean sim vs cross-class mean sim)
    separation = None
    if len(samples_by_class["hammer"]) >= 2 and len(samples_by_class["hanging_man"]) >= 2:
        h_wins = np.stack(
            [ohlcv[s.bar_end_idx - 15 : s.bar_end_idx + 1].astype(np.float32) for s in samples_by_class["hammer"]],
            axis=0,
        )
        hm_wins = np.stack(
            [ohlcv[s.bar_end_idx - 15 : s.bar_end_idx + 1].astype(np.float32) for s in samples_by_class["hanging_man"]],
            axis=0,
        )
        h_vecs = enc.encode_batch(h_wins, scale="short")
        hm_vecs = enc.encode_batch(hm_wins, scale="short")
        same_h = h_vecs @ h_vecs.T
        np.fill_diagonal(same_h, np.nan)
        cross = h_vecs @ hm_vecs.T
        separation = {
            "hammer_intra_cos": round(float(np.nanmean(same_h)), 4),
            "hammer_vs_hanging_cos": round(float(np.mean(cross)), 4),
            "margin": round(float(np.nanmean(same_h) - np.mean(cross)), 4),
        }

    report = {
        "series": key,
        "snapshot_revision": strict_manifest["revision"],
        "bars": len(strict_bars),
        "encoder_id": enc.encoder_id,
        "encoder_version": enc.encoder_version,
        "top_k": top_k,
        "scales": scale_metrics,
        "classes": class_results,
        "hammer_hanging_separation": separation,
        "avg_query_latency_ms": round(float(np.mean(query_latencies_ms)), 3) if query_latencies_ms else None,
    }

    if save_report:
        out_dir = Path(store.root) / "pattern_research" / "eval_reports"
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / f"phase_a_{enc.encoder_id}.json").write_text(
            json.dumps(report, indent=2), encoding="utf-8"
        )
    return report
