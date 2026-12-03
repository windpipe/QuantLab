"""Multi-prototype pattern library with zero-retraining registration and Top-m cosine scoring."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np

from .schema import PrototypeEntry, PrototypeSampleRef
from .windowing import l2_normalize_rows


class PrototypeLibrary:
    """Stores named pattern prototype definitions and per-encoder L2-normalized vector sets."""

    def __init__(self, root: Path):
        self.folder = Path(root) / "pattern_research" / "prototypes"
        self.folder.mkdir(parents=True, exist_ok=True)
        self.library_path = self.folder / "library.json"

    def _load_raw(self) -> dict[str, dict[str, Any]]:
        if not self.library_path.is_file():
            return {}
        return json.loads(self.library_path.read_text(encoding="utf-8"))

    def _save_raw(self, data: dict[str, dict[str, Any]]) -> None:
        self.library_path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")

    def list_entries(self) -> list[PrototypeEntry]:
        raw = self._load_raw()
        entries: list[PrototypeEntry] = []
        for item in raw.values():
            samples = [PrototypeSampleRef(**s) for s in item.get("samples", [])]
            entries.append(
                PrototypeEntry(
                    name=item["name"],
                    scale=item["scale"],
                    category=item["category"],
                    description=item.get("description", ""),
                    samples=samples,
                )
            )
        return sorted(entries, key=lambda e: e.name)

    def get_entry(self, name: str) -> PrototypeEntry | None:
        raw = self._load_raw()
        item = raw.get(name)
        if not item:
            return None
        return PrototypeEntry(
            name=item["name"],
            scale=item["scale"],
            category=item["category"],
            description=item.get("description", ""),
            samples=[PrototypeSampleRef(**s) for s in item.get("samples", [])],
        )

    def _vec_path(self, encoder_id: str) -> Path:
        return self.folder / f"{encoder_id}.npz"

    def load_vectors(self, encoder_id: str) -> dict[str, np.ndarray]:
        path = self._vec_path(encoder_id)
        if not path.is_file():
            return {}
        with np.load(path) as data:
            return {k: data[k].astype(np.float32) for k in data.files}

    def save_vectors(self, encoder_id: str, vectors_by_name: dict[str, np.ndarray]) -> None:
        path = self._vec_path(encoder_id)
        np.savez(path, **{k: l2_normalize_rows(v) for k, v in vectors_by_name.items()})

    def register(
        self,
        name: str,
        scale: str,
        category: str,
        samples: list[PrototypeSampleRef],
        vectors: np.ndarray,
        encoder_id: str,
        description: str = "",
    ) -> PrototypeEntry:
        """Register or update a multi-prototype pattern entry without model retraining."""
        if not name or not samples:
            raise ValueError("Pattern prototype requires a non-empty name and at least one sample")
        arr = l2_normalize_rows(np.asarray(vectors, dtype=np.float32))
        if arr.ndim != 2 or arr.shape[0] != len(samples):
            raise ValueError("vectors shape must match (len(samples), dim)")
        raw = self._load_raw()
        entry = PrototypeEntry(
            name=name,
            scale=scale,
            category=category,
            description=description,
            samples=samples,
        )
        raw[name] = entry.to_dict()
        self._save_raw(raw)

        all_vecs = self.load_vectors(encoder_id)
        all_vecs[name] = arr
        self.save_vectors(encoder_id, all_vecs)
        return entry

    def score_query(
        self,
        query_vector: np.ndarray,
        encoder_id: str,
        scale: str | None = None,
        top_m: int = 3,
    ) -> list[dict[str, Any]]:
        """Score a query vector against all registered pattern prototypes using Top-m cosine similarity."""
        q = l2_normalize_rows(np.asarray(query_vector, dtype=np.float32))
        all_vecs = self.load_vectors(encoder_id)
        entries = self.list_entries()
        results: list[dict[str, Any]] = []
        for entry in entries:
            if scale and entry.scale != scale:
                continue
            mat = all_vecs.get(entry.name)
            if mat is None or len(mat) == 0:
                continue
            sims = mat @ q
            m = min(max(1, top_m), len(sims))
            top_sims = np.sort(sims)[-m:]
            results.append(
                {
                    "name": entry.name,
                    "category": entry.category,
                    "scale": entry.scale,
                    "similarity": float(np.mean(top_sims)),
                    "max_similarity": float(np.max(sims)),
                    "prototype_count": int(len(sims)),
                }
            )
        return sorted(results, key=lambda r: r["similarity"], reverse=True)
