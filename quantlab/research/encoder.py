"""PatternEncoder protocol and CPU-first baseline encoder (NormalizedOhlcvEncoder)."""
from __future__ import annotations

from typing import Protocol

import numpy as np

from .windowing import EPS, l2_normalize_rows, normalize_window_ohlcv, resample_ohlcv_window


class PatternEncoder(Protocol):
    encoder_id: str
    encoder_version: str
    dim: int

    def encode_batch(self, windows: np.ndarray, scale: str) -> np.ndarray:
        """Encode raw OHLCV windows (B, W, 5) into L2-normalized float32 embeddings (B, dim)."""
        ...


def _candle_ratios(bar: np.ndarray, prev_range: float, avg_vol: float) -> list[float]:
    """Explicit single-candle geometry ratios (body, upper/lower wicks, direction, volume)."""
    o, h, l, c, v = float(bar[0]), float(bar[1]), float(bar[2]), float(bar[3]), float(bar[4])
    rng = max(h - l, EPS)
    body = c - o
    upper_wick = h - max(o, c)
    lower_wick = min(o, c) - l
    rel_range = rng / max(prev_range, EPS)
    rel_vol = math.log1p(max(v, 0.0)) / max(math.log1p(max(avg_vol, 0.0)), 1.0)
    return [
        body / rng,
        abs(body) / rng,
        upper_wick / rng,
        lower_wick / rng,
        min(rel_range, 5.0) / 5.0,
        min(rel_vol, 3.0) / 3.0,
    ]


import math


class NormalizedOhlcvEncoder:
    """Deterministic CPU-first baseline encoder using window-internal normalization.

    - short scale: emphasizes last 3 bars' explicit candle geometry (preventing pooling dilution
      for Hammer/Hanging Man/Engulfing) combined with prior trend slope & return context.
    - mid / long scale: time-resamples window to fixed length L=32 preserving OHLCV structure,
      normalizes window-internally, and flattens to a fixed 160-d unit vector.
    """

    def __init__(self, target_len: int = 32):
        self.target_len = target_len
        self.dim = target_len * 5  # 160 by default
        self.encoder_id = f"cpu-ohlcv-l{target_len}"
        self.encoder_version = f"cpu-ohlcv-v1-l{target_len}"

    def _encode_short(self, window: np.ndarray) -> np.ndarray:
        norm = normalize_window_ohlcv(window)
        w = window.shape[0]
        ctx_len = max(2, w - 3)
        ctx = norm[:ctx_len]
        # Prior trend features: linear slope on close, cumulative return, volatility
        x = np.linspace(-1.0, 1.0, ctx_len, dtype=np.float64)
        y = ctx[:, 3].astype(np.float64)
        slope = float(np.dot(x, y - y.mean()) / (np.dot(x, x) + EPS))
        cum_ret = float(ctx[-1, 3] - ctx[0, 3])
        vol_std = float(np.std(y))

        # Resampled context silhouette (16 steps x 4 OHLC = 64 features)
        ctx_resampled = resample_ohlcv_window(window[:ctx_len], 16)
        ctx_norm = normalize_window_ohlcv(ctx_resampled)
        ctx_flat = ctx_norm[:, :4].reshape(-1) * 0.5  # context weight

        # Explicit last-3 candle geometry with strong recency weighting
        ranges = np.maximum(window[:, 1] - window[:, 2], EPS)
        avg_range = float(np.mean(ranges))
        avg_vol = float(np.mean(window[:, 4]))
        recent_feats: list[float] = []
        weights = (0.6, 1.0, 2.2)
        last3 = window[-3:] if w >= 3 else np.vstack([window[0:1]] * (3 - w) + [window])
        for bar, weight in zip(last3, weights):
            ratios = _candle_ratios(bar, avg_range, avg_vol)
            recent_feats.extend(r * weight for r in ratios)

        vec = np.zeros(self.dim, dtype=np.float32)
        head = np.array([slope * 1.5, cum_ret * 0.8, vol_std * 0.5], dtype=np.float32)
        recent_arr = np.array(recent_feats, dtype=np.float32)
        combined = np.concatenate([recent_arr, head, ctx_flat.astype(np.float32)])
        n = min(self.dim, combined.shape[0])
        vec[:n] = combined[:n]
        return l2_normalize_rows(vec)

    def _encode_chart(self, window: np.ndarray) -> np.ndarray:
        resampled = resample_ohlcv_window(window, self.target_len)
        norm = normalize_window_ohlcv(resampled)
        # Weight prices (OHLC) higher than volume so shape dominates while volume still contributes
        weighted = norm.copy()
        weighted[:, 4] *= 0.35
        return l2_normalize_rows(weighted.reshape(-1))

    def encode_batch(self, windows: np.ndarray, scale: str) -> np.ndarray:
        if windows.ndim != 3 or windows.shape[2] != 5:
            raise ValueError("windows must have shape (B, W, 5)")
        if windows.shape[0] == 0:
            return np.empty((0, self.dim), dtype=np.float32)
        out = np.empty((windows.shape[0], self.dim), dtype=np.float32)
        fn = self._encode_short if scale == "short" else self._encode_chart
        for i in range(windows.shape[0]):
            out[i] = fn(windows[i])
        return out
