"""Post-pattern future-N bar outcome aggregation (next-open entry, MFE/MAE, fees)."""
from __future__ import annotations

from typing import Sequence

import numpy as np

from .schema import HorizonStats, OutcomeStats

DEFAULT_HORIZONS = (12, 24, 48)
LOW_SAMPLE_THRESHOLD = 15


class OutcomeAggregator:
    """Computes forward return distributions from next-open fills after each matched window."""

    def __init__(self, fee_fraction_per_side: float = 0.001):
        if fee_fraction_per_side < 0 or fee_fraction_per_side >= 0.5:
            raise ValueError("fee_fraction_per_side must be in [0, 0.5)")
        self.fee = fee_fraction_per_side

    def match_outcomes(
        self,
        ohlcv: np.ndarray,
        end_bar_idx: int,
        horizons: Sequence[int] = DEFAULT_HORIZONS,
    ) -> dict[str, dict[str, float]]:
        """Compute forward outcomes for a single match ending at `end_bar_idx`.

        Entry price is strictly the next bar's open (`end_bar_idx + 1`) to prevent lookahead.
        """
        n = ohlcv.shape[0]
        entry_idx = end_bar_idx + 1
        if entry_idx >= n:
            return {}
        entry_price = float(ohlcv[entry_idx, 0])  # next-bar open
        if entry_price <= 0:
            return {}

        # Effective round-trip fee multiplier: buy at P*(1+fee), sell at P*(1-fee)
        buy_cost = entry_price * (1.0 + self.fee)
        sell_mult = 1.0 - self.fee

        out: dict[str, dict[str, float]] = {}
        for h in horizons:
            if h < 1 or entry_idx + h - 1 >= n:
                continue
            seg = ohlcv[entry_idx : entry_idx + h]
            exit_close = float(seg[-1, 3])
            max_high = float(np.max(seg[:, 1]))
            min_low = float(np.min(seg[:, 2]))

            ret_pct = ((exit_close * sell_mult) / buy_cost - 1.0) * 100.0
            mfe_pct = ((max_high * sell_mult) / buy_cost - 1.0) * 100.0
            mae_pct = ((min_low * sell_mult) / buy_cost - 1.0) * 100.0
            out[str(h)] = {
                "return_pct": round(ret_pct, 4),
                "mfe_pct": round(mfe_pct, 4),
                "mae_pct": round(mae_pct, 4),
            }
        return out

    def aggregate(
        self,
        per_match_outcomes: Sequence[dict[str, dict[str, float]]],
        horizons: Sequence[int] = DEFAULT_HORIZONS,
    ) -> OutcomeStats:
        horizon_map: dict[str, HorizonStats] = {}
        for h in horizons:
            key = str(h)
            rets = [m[key]["return_pct"] for m in per_match_outcomes if key in m]
            mfes = [m[key]["mfe_pct"] for m in per_match_outcomes if key in m]
            maes = [m[key]["mae_pct"] for m in per_match_outcomes if key in m]
            count = len(rets)
            if count == 0:
                horizon_map[key] = HorizonStats(
                    horizon_bars=h,
                    sample_count=0,
                    win_rate=None,
                    mean_return_pct=None,
                    median_return_pct=None,
                    p25_return_pct=None,
                    p75_return_pct=None,
                    avg_mfe_pct=None,
                    avg_mae_pct=None,
                    warning="No forward bars available for this horizon",
                )
                continue
            arr = np.array(rets, dtype=np.float64)
            warning = (
                f"Low sample count ({count} < {LOW_SAMPLE_THRESHOLD}); statistics have high uncertainty"
                if count < LOW_SAMPLE_THRESHOLD
                else None
            )
            horizon_map[key] = HorizonStats(
                horizon_bars=h,
                sample_count=count,
                win_rate=round(float(np.mean(arr > 0.0)), 4),
                mean_return_pct=round(float(np.mean(arr)), 4),
                median_return_pct=round(float(np.median(arr)), 4),
                p25_return_pct=round(float(np.percentile(arr, 25)), 4),
                p75_return_pct=round(float(np.percentile(arr, 75)), 4),
                avg_mfe_pct=round(float(np.mean(mfes)), 4),
                avg_mae_pct=round(float(np.mean(maes)), 4),
                warning=warning,
            )
        return OutcomeStats(
            sample_count=len(per_match_outcomes),
            fee_fraction_per_side=self.fee,
            horizons=horizon_map,
        )
