"""Kronos 3-model (base / small / mini) K-line forecast service with Monte Carlo P10-P90 bands."""
from __future__ import annotations

import os
from pathlib import Path
import sys
import time
from typing import Any, Sequence

import numpy as np

from .kronos_encoder import KronosUnavailableError

KRONOS_MODELS: dict[str, dict[str, Any]] = {
    "base": {
        "key": "base",
        "label": "Kronos-base (102M · 정밀 · 최대 512봉)",
        "model_id": "NeoQuasar/Kronos-base",
        "tokenizer_id": "NeoQuasar/Kronos-Tokenizer-base",
        "max_context": 512,
    },
    "small": {
        "key": "small",
        "label": "Kronos-small (25M · 빠름 · 최대 512봉)",
        "model_id": "NeoQuasar/Kronos-small",
        "tokenizer_id": "NeoQuasar/Kronos-Tokenizer-base",
        "max_context": 512,
    },
    "mini": {
        "key": "mini",
        "label": "Kronos-mini (4M · 장기 · 최대 2,048봉)",
        "model_id": "NeoQuasar/Kronos-mini",
        "tokenizer_id": "NeoQuasar/Kronos-Tokenizer-2k",
        "max_context": 2048,
    },
}

_PREDICTOR_CACHE: dict[tuple[str, str], Any] = {}


def _find_kronos_repo(explicit: str | Path | None = None) -> Path | None:
    candidates = [
        explicit,
        os.environ.get("KRONOS_REPO_PATH"),
        Path(__file__).resolve().parents[2] / ".test-tmp" / "Kronos",
    ]
    for item in candidates:
        if not item:
            continue
        p = Path(item).resolve()
        if (p / "model" / "kronos.py").is_file():
            return p
    return None


def _get_predictor(model_key: str, device: str = "auto", kronos_repo: str | Path | None = None) -> tuple[Any, str]:
    if model_key not in KRONOS_MODELS:
        raise ValueError(f"Unsupported Kronos model '{model_key}'. Choose one of: {list(KRONOS_MODELS)}")
    try:
        import torch
    except ImportError as exc:
        raise KronosUnavailableError(
            "Kronos forecasting requires optional [kronos] dependencies (torch, einops, huggingface_hub)."
        ) from exc

    dev = ("cuda:0" if torch.cuda.is_available() else "cpu") if device == "auto" else device
    cache_key = (model_key, dev)
    if cache_key in _PREDICTOR_CACHE:
        return _PREDICTOR_CACHE[cache_key], dev

    repo = _find_kronos_repo(kronos_repo)
    if repo is not None and str(repo) not in sys.path:
        sys.path.insert(0, str(repo))

    try:
        from model import Kronos, KronosPredictor, KronosTokenizer  # type: ignore[import-not-found]
    except ImportError as exc:
        raise KronosUnavailableError(
            "Upstream Kronos repository (`shiyu-coder/Kronos`) is not available. "
            "Set KRONOS_REPO_PATH or clone it to `.test-tmp/Kronos`."
        ) from exc

    spec = KRONOS_MODELS[model_key]
    tokenizer = KronosTokenizer.from_pretrained(spec["tokenizer_id"])
    backbone = Kronos.from_pretrained(spec["model_id"])
    predictor = KronosPredictor(
        model=backbone,
        tokenizer=tokenizer,
        device=dev,
        max_context=int(spec["max_context"]),
    )
    _PREDICTOR_CACHE[cache_key] = predictor
    return predictor, dev


def forecast_candles(
    candles: Sequence[dict[str, Any]],
    model_key: str = "base",
    pred_len: int = 24,
    sample_count: int = 5,
    temperature: float = 1.0,
    top_p: float = 0.9,
    device: str = "auto",
    kronos_repo: str | Path | None = None,
    predictor_override: Any | None = None,
) -> dict[str, Any]:
    """Run Kronos autoregressive K-line forecast and return mean candles + P10/P50/P90 bands."""
    if model_key not in KRONOS_MODELS:
        raise ValueError(f"Unsupported Kronos model '{model_key}'")
    if len(candles) < 16:
        raise ValueError("Kronos forecast requires at least 16 historical candles")
    if pred_len < 1 or pred_len > 120:
        raise ValueError("pred_len must be between 1 and 120")
    if sample_count < 1 or sample_count > 20:
        raise ValueError("sample_count must be between 1 and 20")

    import pandas as pd

    spec = KRONOS_MODELS[model_key]
    max_ctx = int(spec["max_context"])
    sliced = list(candles)[-max_ctx:]

    times = [int(c["time"]) for c in sliced]
    if any(times[i] <= times[i - 1] for i in range(1, len(times))):
        raise ValueError("Input candle timestamps must be strictly increasing")
    step_ms = int(np.median(np.diff(times)))
    if step_ms <= 0:
        raise ValueError("Invalid candle time step")

    df = pd.DataFrame(
        {
            "open": [float(c["open"]) for c in sliced],
            "high": [float(c["high"]) for c in sliced],
            "low": [float(c["low"]) for c in sliced],
            "close": [float(c["close"]) for c in sliced],
            "volume": [max(0.0, float(c.get("volume", 0.0))) for c in sliced],
        }
    )
    if not np.all(np.isfinite(df.values)) or np.any(df[["open", "high", "low", "close"]].values <= 0):
        raise ValueError("Input candles contain non-finite or non-positive OHLC values")

    x_ts = pd.Series(pd.to_datetime(times, unit="ms", utc=True))
    future_times = [times[-1] + (k + 1) * step_ms for k in range(pred_len)]
    y_ts = pd.Series(pd.to_datetime(future_times, unit="ms", utc=True))

    t0 = time.perf_counter()
    if predictor_override is not None:
        predictor, used_device = predictor_override, "mock"
    else:
        predictor, used_device = _get_predictor(model_key, device=device, kronos_repo=kronos_repo)

    # Run `sample_count` parallel Monte Carlo trajectories in one batch to compute P10/P50/P90
    if sample_count > 1 and hasattr(predictor, "predict_batch"):
        path_dfs = predictor.predict_batch(
            [df] * sample_count,
            [x_ts] * sample_count,
            [y_ts] * sample_count,
            pred_len=pred_len,
            T=temperature,
            top_p=top_p,
            sample_count=1,
            verbose=False,
        )
    else:
        path_dfs = [
            predictor.predict(
                df,
                x_timestamp=x_ts,
                y_timestamp=y_ts,
                pred_len=pred_len,
                T=temperature,
                top_p=top_p,
                sample_count=1,
                verbose=False,
            )
            for _ in range(sample_count)
        ]

    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)

    # Stack trajectories: (S, pred_len, 5)
    paths = np.stack(
        [p[["open", "high", "low", "close", "volume"]].values.astype(np.float64) for p in path_dfs],
        axis=0,
    )
    mean_path = np.mean(paths, axis=0)
    closes = paths[:, :, 3]  # (S, pred_len)
    p10 = np.percentile(closes, 10, axis=0)
    p50 = np.percentile(closes, 50, axis=0)
    p90 = np.percentile(closes, 90, axis=0)

    forecast_bars = []
    bands = []
    for k in range(pred_len):
        o, h, l, c, v = [float(x) for x in mean_path[k]]
        # Enforce OHLC invariants on averaged forecast bars
        hi = max(h, o, c)
        lo = min(l, o, c)
        forecast_bars.append(
            {
                "time": future_times[k],
                "open": round(o, 6),
                "high": round(hi, 6),
                "low": round(lo, 6),
                "close": round(c, 6),
                "volume": round(max(0.0, v), 4),
            }
        )
        bands.append(
            {
                "time": future_times[k],
                "p10": round(float(p10[k]), 6),
                "p50": round(float(p50[k]), 6),
                "p90": round(float(p90[k]), 6),
            }
        )

    last_close = float(df["close"].iloc[-1])
    end_close = float(p50[-1])
    expected_change_pct = ((end_close / last_close) - 1.0) * 100.0
    upside_prob = float(np.mean(closes[:, -1] > last_close))

    return {
        "model_key": model_key,
        "model_id": spec["model_id"],
        "device": used_device,
        "context_bars": len(sliced),
        "pred_len": pred_len,
        "sample_count": sample_count,
        "step_ms": step_ms,
        "anchor_times": [times[-2], times[-1]],
        "anchor_closes": [float(df["close"].iloc[-2]), last_close],
        "elapsed_ms": elapsed_ms,
        "summary": {
            "last_close": round(last_close, 6),
            "predicted_end_close": round(end_close, 6),
            "expected_change_pct": round(expected_change_pct, 3),
            "upside_prob": round(upside_prob, 4),
            "p10_end_pct": round(((float(p10[-1]) / last_close) - 1.0) * 100.0, 3),
            "p90_end_pct": round(((float(p90[-1]) / last_close) - 1.0) * 100.0, 3),
        },
        "candles": forecast_bars,
        "bands": bands,
    }
