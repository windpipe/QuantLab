"""Built-in canonical + multi-variation pattern prototypes (no manual seeding required)."""
from __future__ import annotations

import math

import numpy as np

from .encoder import PatternEncoder
from .windowing import l2_normalize_rows

BUILTIN_PATTERN_META: list[dict[str, str]] = [
    {"name": "bullish_flag", "label": "상승 깃발형 (Bullish Flag)", "scale": "mid", "category": "channel"},
    {"name": "bearish_flag", "label": "하락 깃발형 (Bearish Flag)", "scale": "mid", "category": "channel"},
    {"name": "head_and_shoulders", "label": "헤드앤숄더 (Head & Shoulders)", "scale": "mid", "category": "wave"},
    {"name": "inverse_head_and_shoulders", "label": "역헤드앤숄더 W형 (Inverse H&S)", "scale": "mid", "category": "wave"},
    {"name": "double_bottom", "label": "이중바닥 W형 (Double Bottom)", "scale": "mid", "category": "wave"},
    {"name": "double_top", "label": "이중천장 M형 (Double Top)", "scale": "mid", "category": "wave"},
    {"name": "hammer", "label": "망치형 (Hammer)", "scale": "short", "category": "candle"},
    {"name": "hanging_man", "label": "교수형 (Hanging Man)", "scale": "short", "category": "candle"},
    {"name": "inverted_hammer", "label": "역망치형 (Inverted Hammer)", "scale": "short", "category": "candle"},
    {"name": "shooting_star", "label": "유성형 (Shooting Star)", "scale": "short", "category": "candle"},
    {"name": "bullish_engulfing", "label": "상승 장악형 (Bullish Engulfing)", "scale": "short", "category": "candle"},
    {"name": "bearish_engulfing", "label": "하락 장악형 (Bearish Engulfing)", "scale": "short", "category": "candle"},
]


def _closes_to_ohlcv(closes: np.ndarray, volumes: np.ndarray | None = None, wick: float = 0.002) -> np.ndarray:
    n = len(closes)
    out = np.empty((n, 5), dtype=np.float32)
    prev = float(closes[0])
    for i in range(n):
        c = float(closes[i])
        o = prev if i > 0 else c * 0.999
        hi = max(o, c) * (1.0 + wick)
        lo = min(o, c) * (1.0 - wick)
        v = float(volumes[i]) if volumes is not None else 20.0
        out[i] = [o, hi, lo, c, v]
        prev = c
    return out


def _interp_anchors(anchors: list[tuple[int, float]], length: int) -> np.ndarray:
    xs = np.array([a[0] for a in anchors], dtype=np.float64)
    ys = np.array([a[1] for a in anchors], dtype=np.float64)
    grid = np.linspace(0, xs[-1], length)
    return np.interp(grid, xs, ys)


def _flag_variations(bullish: bool, length: int = 48) -> list[np.ndarray]:
    variants: list[np.ndarray] = []
    for pole_ratio in (0.30, 0.38, 0.45):
        for drift in (0.015, 0.030):
            pole_n = max(8, int(length * pole_ratio))
            flag_n = length - pole_n
            p0 = 100.0
            pole_end = 108.0 if bullish else 92.0
            pole = np.linspace(p0, pole_end, pole_n)
            flag_end = pole_end * (1.0 - drift if bullish else 1.0 + drift)
            t = np.linspace(0.0, 1.0, flag_n)
            osc = 0.8 * np.sin(t * 2.5 * math.pi)
            flag = np.linspace(pole_end, flag_end, flag_n) + osc
            closes = np.concatenate([pole, flag])
            vols = np.concatenate([np.linspace(35.0, 50.0, pole_n), np.linspace(30.0, 12.0, flag_n)])
            variants.append(_closes_to_ohlcv(closes, vols))
    return variants


def _hns_variations(inverse: bool, length: int = 48) -> list[np.ndarray]:
    variants: list[np.ndarray] = []
    sign = -1.0 if inverse else 1.0
    for head_amp in (9.0, 12.0):
        for shoulder_amp in (5.0, 6.5):
            anchors = [
                (0, 100.0),
                (8, 100.0 + sign * shoulder_amp),
                (15, 100.0 + sign * 1.0),
                (24, 100.0 + sign * head_amp),
                (33, 100.0 + sign * 1.0),
                (40, 100.0 + sign * shoulder_amp * 0.95),
                (47, 100.0),
            ]
            closes = _interp_anchors(anchors, length)
            variants.append(_closes_to_ohlcv(closes))
    return variants


def _double_variations(bottom: bool, length: int = 48) -> list[np.ndarray]:
    variants: list[np.ndarray] = []
    sign = -1.0 if bottom else 1.0
    for depth in (6.0, 9.0):
        for mid_bounce in (1.5, 3.0):
            anchors = [
                (0, 100.0),
                (12, 100.0 + sign * depth),
                (24, 100.0 + sign * mid_bounce),
                (36, 100.0 + sign * depth * 0.98),
                (47, 100.0 - sign * 1.5),
            ]
            closes = _interp_anchors(anchors, length)
            variants.append(_closes_to_ohlcv(closes))
    return variants


def _pinbar_variations(downtrend: bool, lower_wick_long: bool, length: int = 16) -> list[np.ndarray]:
    variants: list[np.ndarray] = []
    for step_pct in (0.005, 0.009, 0.013):
        for wick_pct in (0.022, 0.032):
            rows = []
            p = 100.0
            mult = (1.0 - step_pct) if downtrend else (1.0 + step_pct)
            for _ in range(length - 1):
                nxt = p * mult
                rows.append([p, max(p, nxt) * 1.002, min(p, nxt) * 0.998, nxt, 16.0])
                p = nxt
            body_top = p * 1.0015
            body_bot = p * 0.9995
            if lower_wick_long:
                rows.append([body_bot, body_top * 1.0005, p * (1.0 - wick_pct), body_top, 32.0])
            else:
                rows.append([body_top, p * (1.0 + wick_pct), body_bot * 0.9995, body_bot, 32.0])
            variants.append(np.array(rows, dtype=np.float32))
    return variants


def _engulfing_variations(bullish: bool, length: int = 16) -> list[np.ndarray]:
    variants: list[np.ndarray] = []
    for step_pct in (0.005, 0.009):
        for body_mult in (1.8, 2.5):
            rows = []
            p = 100.0
            mult = (1.0 - step_pct) if bullish else (1.0 + step_pct)
            for _ in range(length - 2):
                nxt = p * mult
                rows.append([p, max(p, nxt) * 1.002, min(p, nxt) * 0.998, nxt, 15.0])
                p = nxt
            # Small prior candle opposite to reversal, then large engulfing candle
            small = p * (0.995 if bullish else 1.005)
            rows.append([p, max(p, small) * 1.001, min(p, small) * 0.999, small, 18.0])
            eng_open = small * (0.998 if bullish else 1.002)
            eng_close = eng_open * (1.0 + 0.008 * body_mult if bullish else 1.0 - 0.008 * body_mult)
            rows.append([eng_open, max(eng_open, eng_close) * 1.001, min(eng_open, eng_close) * 0.999, eng_close, 36.0])
            variants.append(np.array(rows, dtype=np.float32))
    return variants


def build_builtin_prototype_vectors(encoder: PatternEncoder) -> dict[str, np.ndarray]:
    """Encode built-in canonical pattern variations for the given PatternEncoder."""
    raw_by_name: dict[str, list[np.ndarray]] = {
        "bullish_flag": _flag_variations(bullish=True, length=48),
        "bearish_flag": _flag_variations(bullish=False, length=48),
        "head_and_shoulders": _hns_variations(inverse=False, length=48),
        "inverse_head_and_shoulders": _hns_variations(inverse=True, length=48),
        "double_bottom": _double_variations(bottom=True, length=48),
        "double_top": _double_variations(bottom=False, length=48),
        "hammer": _pinbar_variations(downtrend=True, lower_wick_long=True, length=16),
        "hanging_man": _pinbar_variations(downtrend=False, lower_wick_long=True, length=16),
        "inverted_hammer": _pinbar_variations(downtrend=True, lower_wick_long=False, length=16),
        "shooting_star": _pinbar_variations(downtrend=False, lower_wick_long=False, length=16),
        "bullish_engulfing": _engulfing_variations(bullish=True, length=16),
        "bearish_engulfing": _engulfing_variations(bullish=False, length=16),
    }

    encoded: dict[str, np.ndarray] = {}
    for meta in BUILTIN_PATTERN_META:
        name = meta["name"]
        scale = meta["scale"]
        batch = np.stack(raw_by_name[name], axis=0)
        encoded[name] = l2_normalize_rows(encoder.encode_batch(batch, scale=scale))
    return encoded
