"""Data contracts for pattern detection, similarity search, outcomes and chart geometry."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass(frozen=True)
class PatternBox:
    start_time: int
    end_time: int
    high: float
    low: float


@dataclass(frozen=True)
class Landmark:
    label: str
    time: int
    price: float


@dataclass(frozen=True)
class GuidePoint:
    time: int
    price: float


@dataclass(frozen=True)
class Guide:
    kind: str  # "neckline" | "upper_channel" | "lower_channel" | "marker" | "trend"
    points: list[GuidePoint]


@dataclass(frozen=True)
class Geometry:
    pattern_type: str  # "wave" | "channel" | "candle" | "arbitrary"
    box: PatternBox
    polyline: list[Landmark] = field(default_factory=list)
    guides: list[Guide] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class HorizonStats:
    horizon_bars: int
    sample_count: int
    win_rate: float | None
    mean_return_pct: float | None
    median_return_pct: float | None
    p25_return_pct: float | None
    p75_return_pct: float | None
    avg_mfe_pct: float | None
    avg_mae_pct: float | None
    warning: str | None = None


@dataclass(frozen=True)
class OutcomeStats:
    sample_count: int
    fee_fraction_per_side: float
    horizons: dict[str, HorizonStats] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class PatternMatch:
    symbol: str
    timeframe: str
    series: str
    snapshot_revision: str
    scale: str
    window_bars: int
    start_time: int
    end_time: int
    similarity: float
    pattern_name: str | None = None
    outcomes: dict[str, dict[str, float]] = field(default_factory=dict)
    geometry: Geometry | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class PrototypeSampleRef:
    symbol: str
    timeframe: str
    start_time: int
    end_time: int
    revision: str | None = None


@dataclass(frozen=True)
class PrototypeEntry:
    name: str
    scale: str  # "short" | "mid" | "long"
    category: str  # "wave" | "channel" | "candle" | "arbitrary"
    description: str = ""
    samples: list[PrototypeSampleRef] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class QueryResult:
    query: dict[str, Any]
    encoder_id: str
    encoder_version: str
    classification: dict[str, Any] | None
    statistics: OutcomeStats
    matches: list[PatternMatch]
    query_geometry: Geometry | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class ScanResult:
    symbol: str
    timeframe: str
    series: str
    snapshot_revision: str
    encoder_id: str
    encoder_version: str
    detections: list[PatternMatch]
    statistics: OutcomeStats | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
