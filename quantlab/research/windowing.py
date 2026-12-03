"""Lookahead-free window slicing, fixed-length candle resampling and window-only normalization."""
from __future__ import annotations

import math
from typing import Sequence

import numpy as np

from ..model import Candle

SCALE_WINDOWS: dict[str, tuple[int, ...]] = {
    "short": (16,),
    "mid": (32, 64),
    "long": (128, 256),
}

DEFAULT_SCALE_WINDOW: dict[str, int] = {
    "short": 16,
    "mid": 48,
    "long": 128,
}

EPS = 1e-8


def candles_to_ohlcv(bars: Sequence[Candle]) -> np.ndarray:
    """Convert validated Candle sequence into float64 array of shape (N, 5): [O, H, L, C, V]."""
    if not bars:
        return np.empty((0, 5), dtype=np.float64)
    return np.array(
        [[float(c.open), float(c.high), float(c.low), float(c.close), float(c.volume)] for c in bars],
        dtype=np.float64,
    )


def resample_ohlcv_window(window: np.ndarray, target_len: int) -> np.ndarray:
    """Resample an OHLCV window (W, 5) to fixed length target_len preserving OHLC structure.

    Uses window-local index mapping only; never reads outside the provided window.
    """
    if window.ndim != 2 or window.shape[1] != 5:
        raise ValueError("window must have shape (W, 5)")
    if target_len < 2:
        raise ValueError("target_len must be >= 2")
    w = window.shape[0]
    if w == 0:
        raise ValueError("window must be non-empty")
    if w == target_len:
        return window.astype(np.float32, copy=True)

    out = np.empty((target_len, 5), dtype=np.float64)
    if w > target_len:
        edges = np.linspace(0, w, target_len + 1)
        for i in range(target_len):
            a = int(math.floor(edges[i]))
            b = max(a + 1, int(math.ceil(edges[i + 1])))
            b = min(b, w)
            chunk = window[a:b]
            out[i, 0] = chunk[0, 0]
            out[i, 1] = np.max(chunk[:, 1])
            out[i, 2] = np.min(chunk[:, 2])
            out[i, 3] = chunk[-1, 3]
            out[i, 4] = np.mean(chunk[:, 4])
    else:
        src_x = np.linspace(0.0, 1.0, w)
        dst_x = np.linspace(0.0, 1.0, target_len)
        for col in range(5):
            out[:, col] = np.interp(dst_x, src_x, window[:, col])
        # Preserve OHLC invariant after linear interpolation
        out[:, 1] = np.maximum(out[:, 1], np.maximum(out[:, 0], out[:, 3]))
        out[:, 2] = np.minimum(out[:, 2], np.minimum(out[:, 0], out[:, 3]))
        out[:, 4] = np.maximum(out[:, 4], 0.0)
    return out.astype(np.float32)


def normalize_window_ohlcv(window: np.ndarray) -> np.ndarray:
    """Window-internal normalization only (strictly lookahead-free).

    Prices (O, H, L, C): log ratio relative to window[0, close], scaled by window price std.
    Volume (V): log1p followed by window-internal z-score.
    """
    if window.ndim != 2 or window.shape[1] != 5 or window.shape[0] < 2:
        raise ValueError("window must have shape (W>=2, 5)")
    arr = window.astype(np.float64, copy=False)
    prices = arr[:, :4]
    if np.any(prices <= 0) or not np.all(np.isfinite(arr)):
        raise ValueError("Invalid non-positive price or non-finite OHLCV in window")

    anchor = arr[0, 3]  # first bar close inside the window
    log_p = np.log(prices / anchor)
    p_std = float(np.std(log_p))
    if p_std < EPS:
        norm_p = np.zeros_like(log_p)
    else:
        norm_p = log_p / p_std

    log_v = np.log1p(np.maximum(arr[:, 4], 0.0))
    v_mean = float(np.mean(log_v))
    v_std = float(np.std(log_v))
    if v_std < EPS:
        norm_v = np.zeros_like(log_v)
    else:
        norm_v = (log_v - v_mean) / v_std

    out = np.empty_like(arr, dtype=np.float32)
    out[:, :4] = norm_p.astype(np.float32)
    out[:, 4] = norm_v.astype(np.float32)
    return out


def slice_sliding_windows(
    ohlcv: np.ndarray,
    times: Sequence[int],
    window_bars: int,
    stride: int = 1,
) -> tuple[np.ndarray, list[tuple[int, int, int]]]:
    """Slice contiguous sliding windows [i - W + 1 .. i] with metadata (bar_end_idx, start_time, end_time)."""
    if window_bars < 2:
        raise ValueError("window_bars must be >= 2")
    if stride < 1:
        raise ValueError("stride must be >= 1")
    n = ohlcv.shape[0]
    if n < window_bars or len(times) != n:
        return np.empty((0, window_bars, 5), dtype=np.float32), []

    indices = list(range(window_bars - 1, n, stride))
    windows = np.empty((len(indices), window_bars, 5), dtype=np.float32)
    meta: list[tuple[int, int, int]] = []
    for k, end_idx in enumerate(indices):
        start_idx = end_idx - window_bars + 1
        windows[k] = ohlcv[start_idx : end_idx + 1]
        meta.append((end_idx, int(times[start_idx]), int(times[end_idx])))
    return windows, meta


def l2_normalize_rows(mat: np.ndarray) -> np.ndarray:
    """Row-wise L2 normalization returning float32 unit vectors."""
    arr = np.asarray(mat, dtype=np.float32)
    if arr.ndim == 1:
        norm = float(np.linalg.norm(arr))
        return arr / norm if norm > EPS else np.zeros_like(arr)
    norms = np.linalg.norm(arr, axis=1, keepdims=True)
    safe = np.where(norms > EPS, norms, 1.0)
    out = arr / safe
    zero_mask = (norms[:, 0] <= EPS)
    if np.any(zero_mask):
        out[zero_mask] = 0.0
    return out.astype(np.float32)
