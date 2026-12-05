"""Read-only, loopback default HTTP API. Collection is an explicit CLI operation."""
import os
import csv
import json

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from .model import TIMEFRAMES, series
from .research.feedback import FeedbackStore
from .research.forecast import KRONOS_MODELS, forecast_candles
from .research.kronos_encoder import KronosUnavailableError
from .research.schema import PrototypeSampleRef
from .research.service import PatternService
from .store import QualityError, Store, digest


class ForecastCandleInput(BaseModel):
    time: int
    open: float
    high: float
    low: float
    close: float
    volume: float = 0.0


class KronosForecastRequest(BaseModel):
    model: str = Field("base", pattern="^(base|small|mini)$")
    pred_len: int = Field(24, ge=4, le=96)
    sample_count: int = Field(5, ge=1, le=15)
    temperature: float = Field(1.0, ge=0.1, le=2.0)
    top_p: float = Field(0.9, ge=0.1, le=1.0)
    candles: list[ForecastCandleInput] = Field(..., min_length=16, max_length=2048)


class PatternFeedbackRequest(BaseModel):
    symbol: str
    timeframe: str
    pattern_name: str = Field(..., min_length=1, max_length=64)
    scale: str = Field("mid", pattern="^(short|mid|long)$")
    category: str = Field("arbitrary", pattern="^(wave|channel|candle|arbitrary)$")
    start_time: int
    end_time: int
    verdict: str = Field(..., pattern="^(positive|negative)$")
    similarity: float = 0.0
    encoder_id: str = ""
    revision: str | None = None


class PatternQueryRequest(BaseModel):
    symbol: str
    timeframe: str
    start_time: int
    end_time: int
    scale: str = Field("mid", pattern="^(short|mid|long)$")
    window_bars: int | None = Field(None, ge=2, le=512)
    top_k: int = Field(20, ge=1, le=200)
    horizons: list[int] = Field(default_factory=lambda: [12, 24, 48])
    exclude_future: bool = True
    revision: str | None = None


class PrototypeSampleInput(BaseModel):
    symbol: str
    timeframe: str
    start_time: int
    end_time: int
    revision: str | None = None


class RegisterPrototypeRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=64)
    scale: str = Field("mid", pattern="^(short|mid|long)$")
    category: str = Field("arbitrary", pattern="^(wave|channel|candle|arbitrary)$")
    description: str = Field("", max_length=300)
    samples: list[PrototypeSampleInput] = Field(..., min_length=1, max_length=100)


def create_app(root=None):
    app = FastAPI(title="QuantLab Market Data", version="0.1.0")
    app.add_middleware(CORSMiddleware,
                       allow_origins=["http://127.0.0.1:5173", "http://localhost:5173", "http://127.0.0.1:4173", "http://localhost:4173"],
                       allow_methods=["GET", "POST"], allow_headers=["Content-Type"])

    def store():
        return Store(root or os.environ.get("QUANTLAB_DATA_ROOT", "E:/QuantLabData"))

    @app.get("/health")
    def health():
        return {"status": "ok", "device": "cpu"}

    @app.get("/symbols")
    def symbols():
        grouped = {}
        for key in store().symbols():
            _, _, symbol, tf, _ = key.split(":")
            grouped.setdefault(symbol, []).append(tf)
        return [{"symbol": symbol, "base": symbol[:-4] if symbol.endswith("USDT") else symbol,
                 "quote": "USDT" if symbol.endswith("USDT") else "", "pricePrecision": 8,
                 "volumePrecision": 8, "market": "crypto", "exchange": "Binance spot",
                 "timeframes": sorted(tfs)} for symbol, tfs in grouped.items()]

    @app.get("/candles")
    def candles(symbol: str, timeframe: str, before: int | None = None,
                limit: int = Query(500, ge=1, le=10000), start: int | None = None,
                end: int | None = None, revision: str | None = None):
        try:
            key = series(symbol, timeframe)
            s = store()
            bars, manifest = s.read(key, revision)
            if not manifest:
                raise QualityError("No stored snapshot for requested symbol/timeframe")
            selected = [c for c in bars if (before is None or c.time < before)
                        and (start is None or c.time >= start) and (end is None or c.time + TIMEFRAMES[timeframe] <= end)]
            selected = selected[-limit:]
            if selected:
                # Never return a silently shortened or gapped chart page.
                s.strict(key, selected[0].time, selected[-1].time + TIMEFRAMES[timeframe], revision)
            return {"candles": [c.chart() for c in selected], "snapshot": manifest,
                    "exhausted": not selected or selected[0].time == bars[0].time}
        except (ValueError, KeyError) as exc:
            raise HTTPException(409, str(exc)) from exc

    @app.get("/coverage")
    def coverage(symbol: str, timeframe: str, start: int, end: int):
        try:
            s = store()
            key = series(symbol, timeframe)
            s.read(key)
            return {"series": key, "intervals": s.coverage(key, start, end)}
        except (ValueError, KeyError) as exc:
            raise HTTPException(409, str(exc)) from exc

    @app.get("/backtests/baseline-001")
    def baseline_result():
        s = store()
        reports = list((s.root / "backtest_results").glob("baseline_001_*/summary.json"))
        if not reports:
            raise HTTPException(404, "Baseline #001 has not been run. Run: python -m quantlab.cli baseline --collect")
        path = max(reports, key=lambda p: p.stat().st_mtime_ns)
        try:
            summary = json.loads(path.read_text(encoding="utf-8"))
            snapshot = summary["snapshot"]
            s.strict(snapshot["series"], summary["start_utc_ms"] - 60 * 300_000,
                     summary["end_utc_ms"], snapshot["revision"])
            output = {"summary": summary}
            for name in ("equity", "trades"):
                file = path.parent / f"{name}.csv"
                if digest(file) != summary["artifact_sha256"][file.name]:
                    raise QualityError("Backtest artifact checksum mismatch; rerun baseline")
                with file.open(encoding="utf-8", newline="") as f:
                    output[name] = list(csv.DictReader(f))
            return output
        except (ValueError, KeyError, OSError) as exc:
            raise HTTPException(409, str(exc)) from exc

    @app.get("/backtests/btc-12m")
    def annual_result(strategy: str = "double-b"):
        if strategy not in ("sma", "double-b"):
            raise HTTPException(422, "Unknown research strategy")
        s = store()
        folder = s.root / "backtest_results/btc_12m_20251124_20261123"
        path = folder / f"{strategy}_report.json"
        if not path.exists():
            raise HTTPException(404, "Annual research result has not been generated")
        try:
            if digest(path) != (folder / f"{strategy}_report.sha256").read_text().strip():
                raise QualityError("Annual report checksum mismatch")
            report = json.loads(path.read_text(encoding="utf-8"))
            summary = report["summary"]
            snapshot = summary["snapshot"]
            s.strict("binance:spot:BTCUSDT:5m:raw", summary["start_utc_ms"] - 60 * 300000,
                     summary["end_utc_ms"], snapshot["revision"])
            summary["output_kind"] = "saved-research"
            return report
        except (ValueError, KeyError, OSError) as exc:
            raise HTTPException(409, str(exc)) from exc

    @app.get("/patterns/prototypes")
    def list_pattern_prototypes():
        svc = PatternService(store())
        return {
            "encoder_id": svc.encoder.encoder_id,
            "encoder_version": svc.encoder.encoder_version,
            "prototypes": [entry.to_dict() for entry in svc.list_prototypes()],
        }

    @app.post("/patterns/prototypes")
    def register_pattern_prototype(req: RegisterPrototypeRequest):
        try:
            svc = PatternService(store())
            refs = [
                PrototypeSampleRef(
                    symbol=s.symbol,
                    timeframe=s.timeframe,
                    start_time=s.start_time,
                    end_time=s.end_time,
                    revision=s.revision,
                )
                for s in req.samples
            ]
            entry = svc.register_prototype(
                name=req.name,
                scale=req.scale,
                category=req.category,
                samples=refs,
                description=req.description,
            )
            return {"encoder_id": svc.encoder.encoder_id, "prototype": entry.to_dict()}
        except (ValueError, KeyError, OSError) as exc:
            raise HTTPException(409, str(exc)) from exc

    @app.post("/patterns/query")
    def query_patterns(req: PatternQueryRequest):
        try:
            svc = PatternService(store())
            return svc.query(
                symbol=req.symbol,
                timeframe=req.timeframe,
                start_time=req.start_time,
                end_time=req.end_time,
                scale=req.scale,
                window_bars=req.window_bars,
                top_k=req.top_k,
                horizons=req.horizons,
                exclude_future=req.exclude_future,
                revision=req.revision,
            ).to_dict()
        except (ValueError, KeyError, OSError) as exc:
            raise HTTPException(409, str(exc)) from exc

    @app.get("/patterns/scan")
    def scan_patterns(
        symbol: str,
        timeframe: str,
        start: int | None = None,
        end: int | None = None,
        patterns: str | None = None,
        min_sim: float = Query(0.80, ge=-1.0, le=1.0),
        limit: int = Query(50, ge=1, le=200),
        revision: str | None = None,
    ):
        try:
            svc = PatternService(store())
            wanted = [p.strip() for p in patterns.split(",") if p.strip()] if patterns else None
            return svc.scan(
                symbol=symbol,
                timeframe=timeframe,
                start=start,
                end=end,
                patterns=wanted,
                min_similarity=min_sim,
                limit=limit,
                revision=revision,
            ).to_dict()
        except (ValueError, KeyError, OSError) as exc:
            raise HTTPException(409, str(exc)) from exc

    @app.get("/patterns/feedback")
    def get_pattern_feedback(pattern: str | None = None):
        fb = FeedbackStore(store().root)
        return {
            "summary": fb.summary(),
            "records": [r.to_dict() for r in fb.list_records(pattern_name=pattern)],
        }

    @app.post("/patterns/feedback")
    def post_pattern_feedback(req: PatternFeedbackRequest):
        try:
            fb = FeedbackStore(store().root)
            rec = fb.add(
                symbol=req.symbol,
                timeframe=req.timeframe,
                pattern_name=req.pattern_name,
                scale=req.scale,
                category=req.category,
                start_time=req.start_time,
                end_time=req.end_time,
                verdict=req.verdict,
                similarity=req.similarity,
                encoder_id=req.encoder_id,
                revision=req.revision,
            )
            return {"record": rec.to_dict(), "summary": fb.summary()}
        except (ValueError, KeyError, OSError) as exc:
            raise HTTPException(409, str(exc)) from exc

    @app.get("/kronos/models")
    def list_kronos_models():
        return {"models": list(KRONOS_MODELS.values())}

    @app.get("/kronos/onnx/{model_key}/{filename}")
    def serve_kronos_onnx(model_key: str, filename: str):
        if model_key not in KRONOS_MODELS:
            raise HTTPException(404, "Unknown Kronos model")
        if "/" in filename or "\\" in filename or ".." in filename or not (filename == "manifest.json" or filename.endswith(".onnx")):
            raise HTTPException(400, "Invalid ONNX asset filename")
        from pathlib import Path

        candidates = [
            store().root / "pattern_research" / "onnx" / f"kronos-{model_key}" / filename,
            Path(__file__).resolve().parents[1] / ".test-tmp" / "onnx-export" / f"kronos-{model_key}" / filename,
        ]
        for path in candidates:
            if path.is_file():
                media_type = "application/json" if filename.endswith(".json") else "application/octet-stream"
                return FileResponse(path, media_type=media_type)
        raise HTTPException(404, f"Exported ONNX asset not found. Run: python -m quantlab.research.cli export-onnx --model {model_key}")

    @app.post("/kronos/forecast")
    def run_kronos_forecast(req: KronosForecastRequest):
        try:
            return forecast_candles(
                candles=[c.model_dump() for c in req.candles],
                model_key=req.model,
                pred_len=req.pred_len,
                sample_count=req.sample_count,
                temperature=req.temperature,
                top_p=req.top_p,
            )
        except KronosUnavailableError as exc:
            raise HTTPException(503, str(exc)) from exc
        except (ValueError, KeyError, OSError) as exc:
            raise HTTPException(409, str(exc)) from exc

    return app


app = create_app()
