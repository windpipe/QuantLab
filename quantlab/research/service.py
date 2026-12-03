"""PatternService: end-to-end orchestration for indexing, similarity query, scanning & prototypes."""
from __future__ import annotations

from typing import Sequence

import numpy as np

from ..model import TIMEFRAMES, series as make_series
from ..store import QualityError, Store
from .encoder import NormalizedOhlcvEncoder, PatternEncoder
from .geometry import GeometryExtractor
from .index import MultiScalePatternIndex, suppress_overlapping
from .outcomes import DEFAULT_HORIZONS, OutcomeAggregator
from .presets import BUILTIN_PATTERN_META, build_builtin_prototype_vectors
from .prototypes import PrototypeLibrary
from .schema import (
    PatternMatch,
    PrototypeEntry,
    PrototypeSampleRef,
    QueryResult,
    ScanResult,
)
from .windowing import (
    DEFAULT_SCALE_WINDOW,
    candles_to_ohlcv,
    slice_sliding_windows,
)


class PatternService:
    """High-level coordinator over Store, PatternEncoder, FAISS index, prototypes, geometry and outcomes."""

    def __init__(
        self,
        store: Store,
        encoder: PatternEncoder | None = None,
        fee_fraction_per_side: float = 0.001,
    ):
        self.store = store
        self.encoder: PatternEncoder = encoder or NormalizedOhlcvEncoder()
        self.indices = MultiScalePatternIndex(store.root)
        self.prototypes = PrototypeLibrary(store.root)
        self.geometry = GeometryExtractor()
        self.outcomes = OutcomeAggregator(fee_fraction_per_side=fee_fraction_per_side)
        self._builtin_cache: dict[str, dict[str, np.ndarray]] = {}

    def _builtin_vectors(self) -> dict[str, np.ndarray]:
        cid = self.encoder.encoder_id
        if cid not in self._builtin_cache:
            self._builtin_cache[cid] = build_builtin_prototype_vectors(self.encoder)
        return self._builtin_cache[cid]

    def _effective_prototypes(self) -> tuple[list[PrototypeEntry], dict[str, np.ndarray]]:
        entries_by_name: dict[str, PrototypeEntry] = {
            m["name"]: PrototypeEntry(
                name=m["name"],
                scale=m["scale"],
                category=m["category"],
                description=m["label"],
                samples=[],
            )
            for m in BUILTIN_PATTERN_META
        }
        vecs: dict[str, np.ndarray] = dict(self._builtin_vectors())
        for user_entry in self.prototypes.list_entries():
            entries_by_name[user_entry.name] = user_entry
        user_vecs = self.prototypes.load_vectors(self.encoder.encoder_id)
        vecs.update(user_vecs)
        ordered = [entries_by_name[k] for k in sorted(entries_by_name)]
        return ordered, vecs

    def _load_strict_series(
        self, symbol: str, timeframe: str, start: int | None = None, end: int | None = None, revision: str | None = None
    ):
        key = make_series(symbol, timeframe)
        step = TIMEFRAMES[timeframe]
        bars, manifest = self.store.read(key, revision)
        if not manifest or not bars:
            raise QualityError(f"No stored snapshot for {key}")
        s = start if start is not None else bars[0].time
        e = end if end is not None else bars[-1].time + step
        strict_bars, strict_manifest = self.store.strict(key, s, e, manifest["revision"])
        return key, step, strict_bars, strict_manifest

    def build_index(
        self,
        symbol: str,
        timeframe: str,
        scale: str = "mid",
        window_bars: int | None = None,
        stride: int = 1,
        start: int | None = None,
        end: int | None = None,
        revision: str | None = None,
    ) -> dict:
        w = window_bars or DEFAULT_SCALE_WINDOW.get(scale, 48)
        key, _step, bars, manifest = self._load_strict_series(symbol, timeframe, start, end, revision)
        ohlcv = candles_to_ohlcv(bars)
        times = [c.time for c in bars]
        windows, meta_rows = slice_sliding_windows(ohlcv, times, w, stride=stride)
        if len(windows) == 0:
            raise QualityError(f"Not enough bars ({len(bars)}) for window_bars={w}")
        vectors = self.encoder.encode_batch(windows, scale=scale)
        return self.indices.save_index(
            series_key=key,
            revision=manifest["revision"],
            encoder_id=self.encoder.encoder_id,
            encoder_version=self.encoder.encoder_version,
            scale=scale,
            window_bars=w,
            stride=stride,
            vectors=vectors,
            meta_rows=meta_rows,
        )

    def _ensure_index(
        self, symbol: str, timeframe: str, scale: str, window_bars: int, revision: str | None = None
    ):
        key, step, bars, manifest = self._load_strict_series(symbol, timeframe, revision=revision)
        rev = manifest["revision"]
        try:
            vindex, meta_rows, idx_manifest = self.indices.load_index(
                key, rev, self.encoder.encoder_id, scale, window_bars
            )
        except FileNotFoundError:
            self.build_index(symbol, timeframe, scale=scale, window_bars=window_bars, revision=rev)
            vindex, meta_rows, idx_manifest = self.indices.load_index(
                key, rev, self.encoder.encoder_id, scale, window_bars
            )
        return key, step, bars, manifest, vindex, meta_rows, idx_manifest

    def list_prototypes(self) -> list[PrototypeEntry]:
        entries, _ = self._effective_prototypes()
        return entries

    def register_prototype(
        self,
        name: str,
        scale: str,
        category: str,
        samples: Sequence[PrototypeSampleRef],
        description: str = "",
    ) -> PrototypeEntry:
        if not samples:
            raise ValueError("At least one sample is required to register a prototype")
        encoded_list: list[np.ndarray] = []
        resolved_refs: list[PrototypeSampleRef] = []
        for ref in samples:
            _key, step, bars, manifest = self._load_strict_series(
                ref.symbol, ref.timeframe, start=ref.start_time, end=ref.end_time, revision=ref.revision
            )
            if len(bars) < 2:
                raise QualityError(f"Sample range too short for {ref.symbol} {ref.timeframe}")
            ohlcv = candles_to_ohlcv(bars).astype(np.float32)
            vec = self.encoder.encode_batch(ohlcv[None, :, :], scale=scale)[0]
            encoded_list.append(vec)
            resolved_refs.append(
                PrototypeSampleRef(
                    symbol=ref.symbol,
                    timeframe=ref.timeframe,
                    start_time=bars[0].time,
                    end_time=bars[-1].time + step,
                    revision=manifest["revision"],
                )
            )
        vectors = np.stack(encoded_list, axis=0)
        return self.prototypes.register(
            name=name,
            scale=scale,
            category=category,
            samples=resolved_refs,
            vectors=vectors,
            encoder_id=self.encoder.encoder_id,
            description=description,
        )

    def query(
        self,
        symbol: str,
        timeframe: str,
        start_time: int,
        end_time: int,
        scale: str = "mid",
        window_bars: int | None = None,
        top_k: int = 20,
        horizons: Sequence[int] = DEFAULT_HORIZONS,
        exclude_future: bool = True,
        revision: str | None = None,
    ) -> QueryResult:
        _qkey, step, q_bars, q_manifest = self._load_strict_series(
            symbol, timeframe, start=start_time, end=end_time, revision=revision
        )
        if len(q_bars) < 2:
            raise QualityError("Query range must contain at least 2 validated candles")
        w = window_bars or len(q_bars)
        q_ohlcv = candles_to_ohlcv(q_bars).astype(np.float32)
        q_times = [c.time for c in q_bars]
        q_vec = self.encoder.encode_batch(q_ohlcv[None, :, :], scale=scale)[0]

        key, step, all_bars, manifest, vindex, meta_rows, _idx_manifest = self._ensure_index(
            symbol, timeframe, scale=scale, window_bars=w, revision=q_manifest["revision"]
        )
        all_ohlcv = candles_to_ohlcv(all_bars)
        all_times = [c.time for c in all_bars]

        # Classify against registered multi-prototypes if available
        proto_scores = self.prototypes.score_query(q_vec, self.encoder.encoder_id, scale=scale)
        top_proto = proto_scores[0] if proto_scores else None
        pattern_type = top_proto["category"] if top_proto else ("candle" if scale == "short" else "arbitrary")
        pattern_name = top_proto["name"] if top_proto else None

        # Over-fetch candidates to leave headroom for NMS & future/self exclusion
        raw_k = min(len(vindex), max(top_k * 10, 200))
        scores, idxs = vindex.search(q_vec, raw_k)
        raw_candidates = []
        for score, idx in zip(scores.tolist(), idxs.tolist()):
            if idx < 0:
                continue
            m = meta_rows[idx]
            raw_candidates.append(
                {
                    "bar_end_idx": int(m["bar_end_idx"]),
                    "start_time": int(m["start_time"]),
                    "end_time": int(m["end_time"]),
                    "similarity": float(score),
                }
            )

        selected = suppress_overlapping(
            raw_candidates,
            top_k=top_k,
            max_iou=0.3,
            min_gap_ms=max(step, (w // 2) * step),
            exclude_after_ms=q_bars[-1].time if exclude_future else None,
            exclude_interval=(q_bars[0].time, q_bars[-1].time + step),
        )

        matches: list[PatternMatch] = []
        per_match_outcomes: list[dict[str, dict[str, float]]] = []
        for item in selected:
            end_idx = item["bar_end_idx"]
            start_idx = max(0, end_idx - w + 1)
            m_outcomes = self.outcomes.match_outcomes(all_ohlcv, end_idx, horizons=horizons)
            per_match_outcomes.append(m_outcomes)
            m_geom = self.geometry.extract(
                all_ohlcv[start_idx : end_idx + 1],
                all_times[start_idx : end_idx + 1],
                pattern_type=pattern_type,
                pattern_name=pattern_name,
            )
            matches.append(
                PatternMatch(
                    symbol=symbol,
                    timeframe=timeframe,
                    series=key,
                    snapshot_revision=manifest["revision"],
                    scale=scale,
                    window_bars=w,
                    start_time=item["start_time"],
                    end_time=item["end_time"],
                    similarity=round(item["similarity"], 6),
                    pattern_name=pattern_name,
                    outcomes=m_outcomes,
                    geometry=m_geom,
                )
            )

        stats = self.outcomes.aggregate(per_match_outcomes, horizons=horizons)
        q_geom = self.geometry.extract(q_ohlcv, q_times, pattern_type=pattern_type, pattern_name=pattern_name)
        classification = (
            {"top_pattern": top_proto["name"], "category": top_proto["category"], "similarity": round(top_proto["similarity"], 6), "candidates": proto_scores[:5]}
            if top_proto
            else None
        )
        return QueryResult(
            query={
                "symbol": symbol,
                "timeframe": timeframe,
                "start_time": q_bars[0].time,
                "end_time": q_bars[-1].time + step,
                "bars": len(q_bars),
                "scale": scale,
                "window_bars": w,
            },
            encoder_id=self.encoder.encoder_id,
            encoder_version=self.encoder.encoder_version,
            classification=classification,
            statistics=stats,
            matches=matches,
            query_geometry=q_geom,
        )

    def scan(
        self,
        symbol: str,
        timeframe: str,
        start: int | None = None,
        end: int | None = None,
        patterns: Sequence[str] | None = None,
        min_similarity: float = 0.80,
        limit: int = 50,
        horizons: Sequence[int] = DEFAULT_HORIZONS,
        revision: str | None = None,
    ) -> ScanResult:
        """Scan a validated range for built-in and registered multi-prototype patterns."""
        key, step, bars, manifest = self._load_strict_series(symbol, timeframe, start=start, end=end, revision=revision)
        all_ohlcv = candles_to_ohlcv(bars)
        all_times = [c.time for c in bars]
        entries, proto_vecs = self._effective_prototypes()
        if patterns:
            wanted = set(patterns)
            entries = [e for e in entries if e.name in wanted]

        detections: list[PatternMatch] = []
        # Group entries by scale so windows are encoded once per scale
        by_scale: dict[str, list[PrototypeEntry]] = {}
        for entry in entries:
            if entry.name in proto_vecs and len(proto_vecs[entry.name]) > 0:
                by_scale.setdefault(entry.scale, []).append(entry)

        for scale, scale_entries in by_scale.items():
            w = DEFAULT_SCALE_WINDOW.get(scale, 48)
            windows, meta_rows = slice_sliding_windows(all_ohlcv, all_times, w, stride=1)
            if len(windows) == 0:
                continue
            vecs = self.encoder.encode_batch(windows, scale=scale)
            for entry in scale_entries:
                pmat = proto_vecs[entry.name]  # (P, dim)
                sims_mat = vecs @ pmat.T  # (N, P)
                top_m = min(3, pmat.shape[0])
                if top_m == 1:
                    scores = sims_mat[:, 0]
                else:
                    part = np.sort(sims_mat, axis=1)[:, -top_m:]
                    scores = np.mean(part, axis=1)

                cands = []
                for score, (end_idx, s_time, e_time) in zip(scores.tolist(), meta_rows):
                    if score >= min_similarity:
                        cands.append(
                            {
                                "bar_end_idx": end_idx,
                                "start_time": s_time,
                                "end_time": e_time,
                                "similarity": float(score),
                            }
                        )
                kept = suppress_overlapping(
                    cands,
                    top_k=limit,
                    max_iou=0.3,
                    min_gap_ms=max(step, (w // 2) * step),
                )
                for item in kept:
                    end_idx = item["bar_end_idx"]
                    start_idx = max(0, end_idx - w + 1)
                    geom = self.geometry.extract(
                        all_ohlcv[start_idx : end_idx + 1],
                        all_times[start_idx : end_idx + 1],
                        pattern_type=entry.category,
                        pattern_name=entry.name,
                    )
                    m_outcomes = self.outcomes.match_outcomes(all_ohlcv, end_idx, horizons=horizons)
                    detections.append(
                        PatternMatch(
                            symbol=symbol,
                            timeframe=timeframe,
                            series=key,
                            snapshot_revision=manifest["revision"],
                            scale=scale,
                            window_bars=w,
                            start_time=item["start_time"],
                            end_time=item["end_time"],
                            similarity=round(item["similarity"], 6),
                            pattern_name=entry.name,
                            outcomes=m_outcomes,
                            geometry=geom,
                        )
                    )

        detections.sort(key=lambda d: d.similarity, reverse=True)
        top_detections = detections[:limit]
        stats = self.outcomes.aggregate([d.outcomes for d in top_detections], horizons=horizons)
        return ScanResult(
            symbol=symbol,
            timeframe=timeframe,
            series=key,
            snapshot_revision=manifest["revision"],
            encoder_id=self.encoder.encoder_id,
            encoder_version=self.encoder.encoder_version,
            detections=top_detections,
            statistics=stats,
        )
