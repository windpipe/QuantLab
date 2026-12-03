"""QuantLab pattern detection & similarity research engine (pure-OHLCV, lookahead-free)."""
from .encoder import NormalizedOhlcvEncoder, PatternEncoder
from .geometry import GeometryExtractor
from .index import MultiScalePatternIndex, VectorIndex
from .kronos_encoder import KronosPatternEncoder
from .outcomes import OutcomeAggregator
from .prototypes import PrototypeLibrary
from .schema import (
    Geometry,
    Guide,
    GuidePoint,
    HorizonStats,
    Landmark,
    OutcomeStats,
    PatternBox,
    PatternMatch,
    PrototypeEntry,
    QueryResult,
    ScanResult,
)
from .service import PatternService

__all__ = [
    "Geometry",
    "GeometryExtractor",
    "Guide",
    "GuidePoint",
    "HorizonStats",
    "KronosPatternEncoder",
    "Landmark",
    "MultiScalePatternIndex",
    "NormalizedOhlcvEncoder",
    "OutcomeAggregator",
    "OutcomeStats",
    "PatternBox",
    "PatternEncoder",
    "PatternMatch",
    "PatternService",
    "PrototypeEntry",
    "PrototypeLibrary",
    "QueryResult",
    "ScanResult",
    "VectorIndex",
]
