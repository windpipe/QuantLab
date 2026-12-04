"""Tests for QuantLab pattern detector engine, anti-leakage rules, geometry, and API routes."""
from __future__ import annotations

from decimal import Decimal as D
import math

from fastapi.testclient import TestClient
import numpy as np
import pytest

from quantlab.api import create_app
from quantlab.model import Candle, series
from quantlab.research.encoder import NormalizedOhlcvEncoder
from quantlab.research.geometry import GeometryExtractor
from quantlab.research.index import MultiScalePatternIndex, VectorIndex, suppress_overlapping
from quantlab.research.kronos_encoder import KronosPatternEncoder, KronosUnavailableError
from quantlab.research.outcomes import OutcomeAggregator
from quantlab.research.schema import PrototypeSampleRef
from quantlab.research.service import PatternService
from quantlab.research.windowing import candles_to_ohlcv, slice_sliding_windows
from quantlab.store import QualityError, Store

STEP = 300_000  # 5m
KEY = series("BTCUSDT", "5m")
EVIDENCE = {"reason": "pattern detector test fixture"}


def _candle(t: int, o: float, h: float, l: float, c: float, v: float = 10.0) -> Candle:
    hi = max(h, o, c)
    lo = min(l, o, c)
    return Candle(
        time=t,
        open=D(f"{o:.4f}"),
        high=D(f"{hi:.4f}"),
        low=D(f"{lo:.4f}"),
        close=D(f"{c:.4f}"),
        volume=D(f"{v:.4f}"),
        turnover=D(f"{c * v:.4f}"),
    )


def _bullish_flag_segment(start_price: float = 100.0, pole_bars: int = 12, flag_bars: int = 20) -> list[tuple[float, float, float, float, float]]:
    """Synthetic Bullish Flag: strong rally flagpole followed by mild downward-drifting consolidation."""
    rows = []
    p = start_price
    for i in range(pole_bars):
        nxt = p * 1.008
        rows.append((p, nxt * 1.002, p * 0.999, nxt, 40.0 + i * 2.0))
        p = nxt
    for i in range(flag_bars):
        drift = p * (0.9985 + 0.002 * math.sin(i * 1.2))
        hi = max(p, drift) * 1.002
        lo = min(p, drift) * 0.998
        rows.append((p, hi, lo, drift, max(8.0, 25.0 - i * 0.7)))
        p = drift
    return rows


def _make_dataset(n_bars: int = 240) -> list[Candle]:
    """Build a contiguous synthetic 5m dataset embedding two Bullish Flags at known offsets."""
    raw: list[tuple[float, float, float, float, float]] = []
    p = 100.0
    for i in range(n_bars):
        nxt = p * (1.0 + 0.001 * math.sin(i * 0.35))
        raw.append((p, max(p, nxt) * 1.002, min(p, nxt) * 0.998, nxt, 15.0))
        p = nxt

    # Embed two similar Bullish Flags at bar 30..61 and bar 130..161 (when n_bars permits)
    for offset in (30, 130):
        if offset + 32 > n_bars:
            continue
        seg = _bullish_flag_segment(start_price=raw[offset][0], pole_bars=12, flag_bars=20)
        raw[offset : offset + len(seg)] = seg
        # Followed by post-flag breakout rally so forward outcomes are positive
        bp = seg[-1][3]
        for j in range(1, 30):
            if offset + len(seg) + j - 1 < n_bars:
                nxt = bp * 1.003
                raw[offset + len(seg) + j - 1] = (bp, nxt * 1.001, bp * 0.999, nxt, 30.0)
                bp = nxt

    return [_candle(i * STEP, *row) for i, row in enumerate(raw)]


def test_lookahead_invariance_cpu_and_kronos():
    bars = _make_dataset(100)
    ohlcv = candles_to_ohlcv(bars).astype(np.float32)
    times = [c.time for c in bars]

    # Mutate all bars strictly AFTER index 63 by 10x
    mutated = ohlcv.copy()
    mutated[64:, :4] *= 10.0

    w_orig, _ = slice_sliding_windows(ohlcv[:64], times[:64], 32)
    w_mut, _ = slice_sliding_windows(mutated[:64], times[:64], 32)

    cpu_enc = NormalizedOhlcvEncoder()
    v1 = cpu_enc.encode_batch(w_orig[-1:], scale="mid")
    v2 = cpu_enc.encode_batch(w_mut[-1:], scale="mid")
    assert np.array_equal(v1, v2)

    class _FakeKronosBackend:
        def encode_hidden(self, norm_windows: np.ndarray) -> np.ndarray:
            # Deterministic linear projection of normalized OHLCV to hidden dim=32
            b, w, _ = norm_windows.shape
            proj = np.linspace(0.1, 1.0, 5 * 32, dtype=np.float32).reshape(5, 32)
            return norm_windows @ proj

    kronos_enc = KronosPatternEncoder(dim=64, backend=_FakeKronosBackend())
    k1 = kronos_enc.encode_batch(w_orig[-1:], scale="mid")
    k2 = kronos_enc.encode_batch(w_mut[-1:], scale="mid")
    assert k1.shape == (1, 64)
    assert np.isclose(np.linalg.norm(k1[0]), 1.0, atol=1e-5)
    assert np.array_equal(k1, k2)


def test_hammer_vs_hanging_man_separated_by_prior_context():
    def make_window(downtrend: bool, scale_price: float) -> np.ndarray:
        rows = []
        p = scale_price
        step_mult = 0.992 if downtrend else 1.008
        for _ in range(15):
            nxt = p * step_mult
            rows.append([p, max(p, nxt) * 1.002, min(p, nxt) * 0.998, nxt, 15.0])
            p = nxt
        # Identical final candle shape: tiny body + long lower wick
        rows.append([p, p * 1.001, p * 0.975, p * 1.0005, 30.0])
        return np.array(rows, dtype=np.float32)

    enc = NormalizedOhlcvEncoder()
    hammer_a = make_window(downtrend=True, scale_price=100.0)
    hammer_b = make_window(downtrend=True, scale_price=250.0)
    hanging = make_window(downtrend=False, scale_price=100.0)

    vecs = enc.encode_batch(np.stack([hammer_a, hammer_b, hanging], axis=0), scale="short")
    sim_same = float(vecs[0] @ vecs[1])
    sim_diff = float(vecs[0] @ vecs[2])
    assert sim_same > 0.95
    assert sim_same > sim_diff + 0.15


def test_geometry_extractor_wave_channel_and_candle():
    geo = GeometryExtractor()

    # 1. Wave pattern (Head & Shoulders)
    hns_closes = np.array(
        [100, 102, 105, 103, 101, 104, 108, 111, 107, 102, 105, 106, 103, 100],
        dtype=np.float64,
    )
    hns_ohlcv = np.column_stack([hns_closes, hns_closes + 1.0, hns_closes - 1.0, hns_closes, np.full_like(hns_closes, 10.0)])
    hns_times = [i * STEP for i in range(len(hns_closes))]
    wave = geo.extract(hns_ohlcv, hns_times, pattern_type="wave", pattern_name="head_and_shoulders")
    assert wave.pattern_type == "wave"
    assert len(wave.polyline) == 7
    assert [lm.label for lm in wave.polyline] == ["Start", "LS", "Neck1", "Head", "Neck2", "RS", "End"]
    assert all(wave.polyline[i].time < wave.polyline[i + 1].time for i in range(6))
    assert len(wave.guides) == 1 and wave.guides[0].kind == "neckline"

    # 2. Channel pattern (Bullish Flag)
    seg = np.array(_bullish_flag_segment(100.0, 12, 20), dtype=np.float64)
    flag_times = [i * STEP for i in range(len(seg))]
    chan = geo.extract(seg, flag_times, pattern_type="channel", pattern_name="bullish_flag")
    assert chan.pattern_type == "channel"
    assert {g.kind for g in chan.guides} == {"upper_channel", "lower_channel"}
    assert chan.box.start_time < chan.box.end_time

    # 3. Short candle pattern (Hammer)
    candle_geom = geo.extract(seg[:16], flag_times[:16], pattern_type="candle", pattern_name="hammer")
    assert candle_geom.pattern_type == "candle"
    assert candle_geom.box.start_time == flag_times[13]
    assert candle_geom.box.end_time == flag_times[15]
    assert candle_geom.guides[0].kind == "marker"


def test_vector_index_roundtrip_checksum_and_nms(tmp_path):
    rng = np.random.default_rng(42)
    vecs = rng.normal(size=(50, 32)).astype(np.float32)
    meta = [(i + 15, i * STEP, (i + 15) * STEP) for i in range(50)]

    ms = MultiScalePatternIndex(tmp_path)
    manifest = ms.save_index(KEY, "rev1", "cpu-test", "v1", "short", 16, 1, vecs, meta)
    assert manifest["count"] == 50

    loaded_idx, loaded_meta, _ = ms.load_index(KEY, "rev1", "cpu-test", "short", 16)
    scores, idxs = loaded_idx.search(vecs[7], 3)
    assert int(idxs[0]) == 7
    assert float(scores[0]) > 0.999
    assert len(loaded_meta) == 50

    # Tampering must fail checksum verification
    folder = ms.folder_for(KEY, "rev1", "cpu-test", "short", 16)
    (folder / "vectors.npy").write_bytes(b"corrupted")
    with pytest.raises(ValueError, match="checksum"):
        ms.load_index(KEY, "rev1", "cpu-test", "short", 16)

    # NMS suppresses overlapping windows and excludes future windows
    cands = [
        {"start_time": 100 * STEP, "end_time": 131 * STEP, "similarity": 0.99},  # future (excluded)
        {"start_time": 10 * STEP, "end_time": 41 * STEP, "similarity": 0.95},
        {"start_time": 12 * STEP, "end_time": 43 * STEP, "similarity": 0.94},  # overlaps 10..41
        {"start_time": 50 * STEP, "end_time": 81 * STEP, "similarity": 0.90},
    ]
    kept = suppress_overlapping(cands, top_k=5, max_iou=0.3, exclude_after_ms=90 * STEP)
    assert [k["start_time"] for k in kept] == [10 * STEP, 50 * STEP]


def test_strict_gap_blocks_pattern_indexing(tmp_path):
    store = Store(tmp_path)
    bars = _make_dataset(60)
    # Drop bar 25 to create a coverage gap
    gapped = bars[:25] + bars[26:]
    store.publish(KEY, gapped, EVIDENCE)
    svc = PatternService(store)
    with pytest.raises(QualityError):
        svc.build_index("BTCUSDT", "5m", scale="mid", window_bars=32)


def test_outcomes_next_open_entry_and_fees():
    bars = _make_dataset(80)
    ohlcv = candles_to_ohlcv(bars)
    agg = OutcomeAggregator(fee_fraction_per_side=0.001)
    # Match ends at bar 61 -> entry must be bar 62 open
    out = agg.match_outcomes(ohlcv, end_bar_idx=61, horizons=(12,))
    assert "12" in out
    assert out["12"]["return_pct"] > 0.0
    assert out["12"]["mfe_pct"] >= out["12"]["return_pct"]
    stats = agg.aggregate([out], horizons=(12,))
    assert stats.horizons["12"].sample_count == 1
    assert stats.horizons["12"].warning is not None  # low sample warning


def test_fastapi_pattern_endpoints_end_to_end(tmp_path):
    store = Store(tmp_path)
    bars = _make_dataset(240)
    store.publish(KEY, bars, EVIDENCE)

    client = TestClient(create_app(tmp_path))

    # 1. Register bullish_flag prototype from the first embedded flag (bars 30..61)
    reg = client.post(
        "/patterns/prototypes",
        json={
            "name": "bullish_flag",
            "scale": "mid",
            "category": "channel",
            "description": "Strong rally flagpole + mild consolidation",
            "samples": [
                {
                    "symbol": "BTCUSDT",
                    "timeframe": "5m",
                    "start_time": 30 * STEP,
                    "end_time": 62 * STEP,
                }
            ],
        },
    )
    assert reg.status_code == 200, reg.text
    assert reg.json()["prototype"]["name"] == "bullish_flag"

    # 2. List prototypes (12 built-in presets + user-registered override)
    listed = client.get("/patterns/prototypes")
    assert listed.status_code == 200
    assert len(listed.json()["prototypes"]) >= 12

    # 3. Query using the second embedded flag (bars 130..161) -> should find the first flag in history (no future leak)
    q = client.post(
        "/patterns/query",
        json={
            "symbol": "BTCUSDT",
            "timeframe": "5m",
            "start_time": 130 * STEP,
            "end_time": 162 * STEP,
            "scale": "mid",
            "window_bars": 32,
            "top_k": 5,
            "horizons": [12, 24],
            "exclude_future": True,
        },
    )
    assert q.status_code == 200, q.text
    payload = q.json()
    assert payload["classification"]["top_pattern"] == "bullish_flag"
    assert payload["classification"]["similarity"] > 0.90
    assert payload["query_geometry"]["pattern_type"] == "channel"
    assert len(payload["matches"]) >= 1
    # Top match must be strictly before query end time and near the first flag (bar 30..61)
    top_match = payload["matches"][0]
    assert top_match["end_time"] < 161 * STEP
    assert abs(top_match["start_time"] - 30 * STEP) <= 4 * STEP
    assert top_match["similarity"] > 0.90
    assert "12" in top_match["outcomes"]

    # 4. Scan across the full series for registered bullish_flag
    scan = client.get(
        "/patterns/scan",
        params={"symbol": "BTCUSDT", "timeframe": "5m", "patterns": "bullish_flag", "min_sim": 0.85, "limit": 10},
    )
    assert scan.status_code == 200, scan.text
    detections = scan.json()["detections"]
    assert len(detections) >= 1
    assert all(d["pattern_name"] == "bullish_flag" for d in detections)
    assert detections[0]["geometry"]["pattern_type"] == "channel"


def test_kronos_encoder_raises_clear_error_when_optional_deps_missing():
    enc = KronosPatternEncoder()
    sample = np.ones((1, 16, 5), dtype=np.float32) * 100.0
    with pytest.raises(KronosUnavailableError):
        enc.encode_batch(sample, scale="short")


def test_phase_a_evaluate_encoder_on_synthetic_snapshot(tmp_path):
    from quantlab.research.eval import evaluate_encoder

    store = Store(tmp_path)
    bars = _make_dataset(240)
    store.publish(KEY, bars, EVIDENCE)
    report = evaluate_encoder(store, "BTCUSDT", "5m", top_k=5, save_report=True)
    assert report["bars"] == 240
    assert report["scales"]["short"]["vector_count"] == 240 - 16 + 1
    assert report["scales"]["mid"]["vector_count"] == 240 - 32 + 1
    assert (tmp_path / "pattern_research" / "eval_reports" / f"phase_a_{report['encoder_id']}.json").is_file()


def test_builtin_presets_scan_without_manual_registration(tmp_path):
    store = Store(tmp_path)
    bars = _make_dataset(240)
    store.publish(KEY, bars, EVIDENCE)

    client = TestClient(create_app(tmp_path))
    listed = client.get("/patterns/prototypes")
    assert listed.status_code == 200
    names = {p["name"] for p in listed.json()["prototypes"]}
    assert {"bullish_flag", "head_and_shoulders", "inverse_head_and_shoulders", "hammer", "hanging_man"}.issubset(names)

    scan = client.get(
        "/patterns/scan",
        params={"symbol": "BTCUSDT", "timeframe": "5m", "patterns": "bullish_flag", "min_sim": 0.65, "limit": 10},
    )
    assert scan.status_code == 200, scan.text
    payload = scan.json()
    assert len(payload["detections"]) >= 1
    assert payload["detections"][0]["pattern_name"] == "bullish_flag"
    assert payload["statistics"] is not None


def test_feedback_store_and_api(tmp_path):
    client = TestClient(create_app(tmp_path))

    r1 = client.post(
        "/patterns/feedback",
        json={
            "symbol": "BTCUSDT",
            "timeframe": "5m",
            "pattern_name": "bullish_flag",
            "scale": "mid",
            "category": "channel",
            "start_time": 30 * STEP,
            "end_time": 61 * STEP,
            "verdict": "positive",
            "similarity": 0.91,
            "encoder_id": "cpu-ohlcv-l32",
        },
    )
    assert r1.status_code == 200, r1.text
    r2 = client.post(
        "/patterns/feedback",
        json={
            "symbol": "BTCUSDT",
            "timeframe": "5m",
            "pattern_name": "bullish_flag",
            "scale": "mid",
            "category": "channel",
            "start_time": 80 * STEP,
            "end_time": 111 * STEP,
            "verdict": "negative",
            "similarity": 0.86,
            "encoder_id": "cpu-ohlcv-l32",
        },
    )
    assert r2.status_code == 200, r2.text
    assert r2.json()["summary"]["positive"] == 1
    assert r2.json()["summary"]["negative"] == 1

    listed = client.get("/patterns/feedback", params={"pattern": "bullish_flag"})
    assert listed.status_code == 200
    assert len(listed.json()["records"]) == 2


def test_piecewise_time_warp_and_hard_negative_loss():
    torch = pytest.importorskip("torch")
    from quantlab.research.train_lora import _supcon_and_hard_neg_loss, piecewise_time_warp

    seg = np.array(_bullish_flag_segment(100.0, 12, 20), dtype=np.float32)
    rng = np.random.default_rng(7)
    warped = piecewise_time_warp(seg, rng)
    assert warped.shape == seg.shape
    # OHLC invariants preserved after piecewise time-warp
    assert np.all(warped[:, 1] >= np.maximum(warped[:, 0], warped[:, 3]) - 1e-4)
    assert np.all(warped[:, 2] <= np.minimum(warped[:, 0], warped[:, 3]) + 1e-4)

    # Hard-negative repulsion loss activates when a rejected sample is too close to its rejected class centroid
    emb = torch.nn.functional.normalize(
        torch.tensor([[1.0, 0.0], [0.98, 0.1], [0.95, 0.2], [0.0, 1.0]], dtype=torch.float32), dim=-1
    )
    labels = torch.tensor([0, 0, 100, 1], dtype=torch.long)
    hn_targets = torch.tensor([-1, -1, 0, -1], dtype=torch.long)  # sample 2 rejected from class 0
    loss_with_hn = _supcon_and_hard_neg_loss(emb, labels, hn_targets)
    loss_no_hn = _supcon_and_hard_neg_loss(emb, labels, torch.full_like(hn_targets, -1))
    assert float(loss_with_hn.item()) > float(loss_no_hn.item())


def test_kronos_forecast_service_and_models_endpoint(tmp_path):
    import pandas as pd
    from quantlab.research.forecast import forecast_candles

    client = TestClient(create_app(tmp_path))
    models = client.get("/kronos/models")
    assert models.status_code == 200
    keys = {m["key"] for m in models.json()["models"]}
    assert keys == {"base", "small", "mini"}

    class _MockPredictor:
        def predict_batch(self, df_list, x_ts_list, y_ts_list, pred_len, **_kw):
            out = []
            for idx, (df, y_ts) in enumerate(zip(df_list, y_ts_list)):
                base = float(df["close"].iloc[-1])
                drift = 1.002 + idx * 0.001
                rows = []
                p = base
                for _ in range(pred_len):
                    nxt = p * drift
                    rows.append([p, max(p, nxt) * 1.001, min(p, nxt) * 0.999, nxt, 20.0, nxt * 20.0])
                    p = nxt
                out.append(pd.DataFrame(rows, columns=["open", "high", "low", "close", "volume", "amount"], index=y_ts))
            return out

    bars = [
        {"time": i * STEP, "open": 100.0 + i * 0.1, "high": 100.5 + i * 0.1, "low": 99.5 + i * 0.1, "close": 100.2 + i * 0.1, "volume": 10.0}
        for i in range(40)
    ]
    res = forecast_candles(bars, model_key="base", pred_len=12, sample_count=5, predictor_override=_MockPredictor())
    assert res["model_key"] == "base"
    assert len(res["candles"]) == 12
    assert len(res["bands"]) == 12
    assert res["candles"][0]["time"] == 40 * STEP
    assert res["bands"][-1]["p90"] >= res["bands"][-1]["p50"] >= res["bands"][-1]["p10"]
    assert res["summary"]["upside_prob"] == 1.0
