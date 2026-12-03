"""PIP (Perceptually Important Points) landmark snap & unified chart geometry extraction."""
from __future__ import annotations

from typing import Sequence

import numpy as np

from .schema import Geometry, Guide, GuidePoint, Landmark, PatternBox


def extract_pip_indices(series: np.ndarray, num_points: int) -> list[int]:
    """Extract Perceptually Important Points (PIP) indices by max vertical distance."""
    n = len(series)
    if n == 0:
        return []
    if n <= num_points:
        return list(range(n))
    selected = [0, n - 1]
    while len(selected) < num_points:
        selected.sort()
        best_idx = -1
        best_dist = -1.0
        for seg_i in range(len(selected) - 1):
            a, b = selected[seg_i], selected[seg_i + 1]
            if b - a <= 1:
                continue
            ya, yb = float(series[a]), float(series[b])
            span = float(b - a)
            for idx in range(a + 1, b):
                interp = ya + (yb - ya) * ((idx - a) / span)
                dist = abs(float(series[idx]) - interp)
                if dist > best_dist:
                    best_dist = dist
                    best_idx = idx
        if best_idx < 0:
            break
        selected.append(best_idx)
    selected.sort()
    return selected


def _fit_line(xs: np.ndarray, ys: np.ndarray) -> tuple[float, float]:
    """Simple least-squares line y = slope * x + intercept."""
    if len(xs) < 2:
        return 0.0, float(ys[0]) if len(ys) else 0.0
    xm = float(np.mean(xs))
    ym = float(np.mean(ys))
    denom = float(np.dot(xs - xm, xs - xm))
    if denom <= 1e-12:
        return 0.0, ym
    slope = float(np.dot(xs - xm, ys - ym) / denom)
    return slope, ym - slope * xm


class GeometryExtractor:
    """Produces unified `Geometry` JSON (`box`, `polyline`, `guides`) for any pattern category."""

    WAVE_LABELS_7 = ("Start", "LS", "Neck1", "Head", "Neck2", "RS", "End")
    WAVE_LABELS_5 = ("Start", "P1", "Mid", "P2", "End")

    def extract(
        self,
        ohlcv: np.ndarray,
        times: Sequence[int],
        pattern_type: str = "arbitrary",
        pattern_name: str | None = None,
    ) -> Geometry:
        if len(ohlcv) == 0 or len(ohlcv) != len(times):
            raise ValueError("ohlcv and times must be non-empty and equal length")

        highs = ohlcv[:, 1].astype(np.float64)
        lows = ohlcv[:, 2].astype(np.float64)
        closes = ohlcv[:, 3].astype(np.float64)

        if pattern_type == "candle":
            return self._extract_candle(ohlcv, times, pattern_name)
        if pattern_type == "wave":
            return self._extract_wave(highs, lows, closes, times, pattern_name)
        if pattern_type == "channel":
            return self._extract_channel(highs, lows, closes, times, pattern_name)
        return self._extract_arbitrary(highs, lows, closes, times)

    def _make_box(self, highs: np.ndarray, lows: np.ndarray, times: Sequence[int], start_i: int, end_i: int) -> PatternBox:
        return PatternBox(
            start_time=int(times[start_i]),
            end_time=int(times[end_i]),
            high=float(np.max(highs[start_i : end_i + 1])),
            low=float(np.min(lows[start_i : end_i + 1])),
        )

    def _extract_candle(self, ohlcv: np.ndarray, times: Sequence[int], pattern_name: str | None) -> Geometry:
        n = len(ohlcv)
        focus_len = min(3, n)
        start_i = n - focus_len
        end_i = n - 1
        box = self._make_box(ohlcv[:, 1], ohlcv[:, 2], times, start_i, end_i)
        last_close = float(ohlcv[end_i, 3])
        label = pattern_name or "Candle"
        landmarks = [Landmark(label=label, time=int(times[end_i]), price=last_close)]
        guides = [
            Guide(
                kind="marker",
                points=[GuidePoint(time=int(times[end_i]), price=float(ohlcv[end_i, 2]))],
            )
        ]
        return Geometry(pattern_type="candle", box=box, polyline=landmarks, guides=guides)

    def _extract_wave(
        self,
        highs: np.ndarray,
        lows: np.ndarray,
        closes: np.ndarray,
        times: Sequence[int],
        pattern_name: str | None,
    ) -> Geometry:
        is_hns = bool(pattern_name and ("head" in pattern_name.lower() or "hns" in pattern_name.lower()))
        target_pts = 7 if (is_hns and len(closes) >= 7) else min(5, len(closes))
        idxs = extract_pip_indices(closes, target_pts)
        labels = self.WAVE_LABELS_7 if len(idxs) == 7 else self.WAVE_LABELS_5

        # Snap each internal PIP point to high or low depending on whether it's a local peak or trough
        landmarks: list[Landmark] = []
        for pos, idx in enumerate(idxs):
            if 0 < pos < len(idxs) - 1:
                prev_c, cur_c, next_c = closes[idxs[pos - 1]], closes[idx], closes[idxs[pos + 1]]
                if cur_c >= prev_c and cur_c >= next_c:
                    price = float(highs[idx])
                elif cur_c <= prev_c and cur_c <= next_c:
                    price = float(lows[idx])
                else:
                    price = float(closes[idx])
            else:
                price = float(closes[idx])
            lbl = labels[pos] if pos < len(labels) else f"P{pos}"
            landmarks.append(Landmark(label=lbl, time=int(times[idx]), price=price))

        guides: list[Guide] = []
        if len(landmarks) == 7:
            # Neckline connects Neck1 (idx 2) and Neck2 (idx 4)
            guides.append(
                Guide(
                    kind="neckline",
                    points=[
                        GuidePoint(time=landmarks[2].time, price=landmarks[2].price),
                        GuidePoint(time=landmarks[4].time, price=landmarks[4].price),
                    ],
                )
            )
        elif len(landmarks) == 5:
            # Horizontal/sloped neckline through the middle pivot to the end
            guides.append(
                Guide(
                    kind="neckline",
                    points=[
                        GuidePoint(time=landmarks[2].time, price=landmarks[2].price),
                        GuidePoint(time=landmarks[4].time, price=landmarks[2].price),
                    ],
                )
            )

        box = self._make_box(highs, lows, times, idxs[0], idxs[-1])
        return Geometry(pattern_type="wave", box=box, polyline=landmarks, guides=guides)

    def _extract_channel(
        self,
        highs: np.ndarray,
        lows: np.ndarray,
        closes: np.ndarray,
        times: Sequence[int],
        pattern_name: str | None,
    ) -> Geometry:
        n = len(closes)
        bearish = bool(pattern_name and "bear" in pattern_name.lower())
        # Split flagpole vs flag consolidation using extreme point in first 70% of window
        search_end = max(2, int(n * 0.7))
        pole_end = int(np.argmin(lows[:search_end]) if bearish else np.argmax(highs[:search_end]))
        pole_end = max(1, min(pole_end, n - 3)) if n >= 5 else max(0, n - 2)
        pole_start = int(np.argmax(highs[: pole_end + 1]) if bearish else np.argmin(lows[: pole_end + 1]))

        flag_xs = np.arange(pole_end, n, dtype=np.float64)
        flag_highs = highs[pole_end:]
        flag_lows = lows[pole_end:]
        hi_slope, hi_int = _fit_line(flag_xs, flag_highs)
        lo_slope, lo_int = _fit_line(flag_xs, flag_lows)

        # Shift upper/lower lines slightly to envelope consolidation highs/lows
        hi_resid = flag_highs - (hi_slope * flag_xs + hi_int)
        lo_resid = flag_lows - (lo_slope * flag_xs + lo_int)
        hi_int += float(np.percentile(hi_resid, 85))
        lo_int += float(np.percentile(lo_resid, 15))

        t_flag_start, t_flag_end = int(times[pole_end]), int(times[n - 1])
        upper_guide = Guide(
            kind="upper_channel",
            points=[
                GuidePoint(time=t_flag_start, price=float(hi_slope * pole_end + hi_int)),
                GuidePoint(time=t_flag_end, price=float(hi_slope * (n - 1) + hi_int)),
            ],
        )
        lower_guide = Guide(
            kind="lower_channel",
            points=[
                GuidePoint(time=t_flag_start, price=float(lo_slope * pole_end + lo_int)),
                GuidePoint(time=t_flag_end, price=float(lo_slope * (n - 1) + lo_int)),
            ],
        )

        landmarks = [
            Landmark(
                label="PoleStart",
                time=int(times[pole_start]),
                price=float(highs[pole_start] if bearish else lows[pole_start]),
            ),
            Landmark(
                label="PoleTop" if not bearish else "PoleBottom",
                time=int(times[pole_end]),
                price=float(lows[pole_end] if bearish else highs[pole_end]),
            ),
            Landmark(label="FlagEnd", time=t_flag_end, price=float(closes[n - 1])),
        ]
        box = self._make_box(highs, lows, times, pole_end, n - 1)
        return Geometry(pattern_type="channel", box=box, polyline=landmarks, guides=[upper_guide, lower_guide])

    def _extract_arbitrary(
        self,
        highs: np.ndarray,
        lows: np.ndarray,
        closes: np.ndarray,
        times: Sequence[int],
    ) -> Geometry:
        idxs = extract_pip_indices(closes, min(5, len(closes)))
        landmarks = [
            Landmark(label=f"P{i}", time=int(times[idx]), price=float(closes[idx]))
            for i, idx in enumerate(idxs)
        ]
        box = self._make_box(highs, lows, times, 0, len(closes) - 1)
        return Geometry(pattern_type="arbitrary", box=box, polyline=landmarks, guides=[])
