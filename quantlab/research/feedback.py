"""Append-only Active Learning feedback store (👍 positive / 👎 hard-negative labels)."""
from __future__ import annotations

from dataclasses import asdict, dataclass
import json
from pathlib import Path
from typing import Any
import uuid

from ..store import now


@dataclass(frozen=True)
class FeedbackRecord:
    id: str
    symbol: str
    timeframe: str
    pattern_name: str
    scale: str
    category: str
    start_time: int
    end_time: int
    verdict: str  # "positive" | "negative"
    similarity: float
    encoder_id: str
    revision: str | None
    created_at: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class FeedbackStore:
    """Stores user-confirmed positives and hard negatives under `{data_root}/pattern_research/feedback/`."""

    def __init__(self, root: Path):
        self.folder = Path(root) / "pattern_research" / "feedback"
        self.folder.mkdir(parents=True, exist_ok=True)
        self.path = self.folder / "labels.jsonl"

    def add(
        self,
        symbol: str,
        timeframe: str,
        pattern_name: str,
        scale: str,
        category: str,
        start_time: int,
        end_time: int,
        verdict: str,
        similarity: float = 0.0,
        encoder_id: str = "",
        revision: str | None = None,
    ) -> FeedbackRecord:
        if verdict not in ("positive", "negative"):
            raise ValueError("verdict must be 'positive' or 'negative'")
        if end_time < start_time:
            raise ValueError("end_time must be >= start_time")
        rec = FeedbackRecord(
            id=uuid.uuid4().hex[:12],
            symbol=symbol,
            timeframe=timeframe,
            pattern_name=pattern_name,
            scale=scale,
            category=category,
            start_time=int(start_time),
            end_time=int(end_time),
            verdict=verdict,
            similarity=float(similarity),
            encoder_id=encoder_id,
            revision=revision,
            created_at=now(),
        )
        with self.path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(rec.to_dict(), ensure_ascii=False) + "\n")
        return rec

    def list_records(self, pattern_name: str | None = None) -> list[FeedbackRecord]:
        if not self.path.is_file():
            return []
        out: list[FeedbackRecord] = []
        for line in self.path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            item = json.loads(line)
            if pattern_name and item.get("pattern_name") != pattern_name:
                continue
            out.append(FeedbackRecord(**item))
        return out

    def summary(self) -> dict[str, Any]:
        records = self.list_records()
        by_pattern: dict[str, dict[str, int]] = {}
        for r in records:
            slot = by_pattern.setdefault(r.pattern_name, {"positive": 0, "negative": 0})
            slot[r.verdict] += 1
        return {
            "total": len(records),
            "positive": sum(1 for r in records if r.verdict == "positive"),
            "negative": sum(1 for r in records if r.verdict == "negative"),
            "by_pattern": by_pattern,
        }
