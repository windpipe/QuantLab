"""FAISS-backed (with exact NumPy fallback) multi-scale vector index & NMS suppression."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq

from .windowing import l2_normalize_rows

try:
    import faiss  # type: ignore[import-not-found]
except ImportError:  # pragma: no cover - optional dependency
    faiss = None


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _series_slug(series_key: str) -> str:
    return series_key.replace(":", "_")


class VectorIndex:
    """Exact inner-product (cosine similarity on L2-normalized vectors) index.

    Uses `faiss.IndexFlatIP` when `faiss-cpu` is installed, otherwise falls back to
    exact NumPy matrix multiplication with identical cosine scores and persistence.
    """

    def __init__(self, dim: int):
        self.dim = dim
        self._vectors = np.empty((0, dim), dtype=np.float32)
        self._faiss_index = faiss.IndexFlatIP(dim) if faiss is not None else None

    @property
    def backend_name(self) -> str:
        return "faiss-flat-ip" if self._faiss_index is not None else "numpy-flat-ip"

    def __len__(self) -> int:
        return int(self._vectors.shape[0])

    def add(self, vectors: np.ndarray) -> None:
        arr = l2_normalize_rows(np.asarray(vectors, dtype=np.float32))
        if arr.ndim != 2 or arr.shape[1] != self.dim:
            raise ValueError(f"Expected vectors of shape (N, {self.dim})")
        if arr.shape[0] == 0:
            return
        self._vectors = np.vstack([self._vectors, arr]) if len(self._vectors) else arr.copy()
        if self._faiss_index is not None:
            self._faiss_index.add(np.ascontiguousarray(arr, dtype=np.float32))

    def search(self, query: np.ndarray, k: int) -> tuple[np.ndarray, np.ndarray]:
        """Return (scores, indices) of shape (k,) sorted descending by cosine similarity."""
        if len(self) == 0 or k <= 0:
            return np.empty((0,), dtype=np.float32), np.empty((0,), dtype=np.int64)
        q = l2_normalize_rows(np.asarray(query, dtype=np.float32).reshape(1, self.dim))
        k = min(k, len(self))
        if self._faiss_index is not None:
            scores, idxs = self._faiss_index.search(np.ascontiguousarray(q, dtype=np.float32), k)
            return scores[0].astype(np.float32), idxs[0].astype(np.int64)
        sims = (self._vectors @ q[0]).astype(np.float32)
        if k == len(self):
            order = np.argsort(-sims)
        else:
            part = np.argpartition(-sims, k - 1)[:k]
            order = part[np.argsort(-sims[part])]
        return sims[order], order.astype(np.int64)

    def save(self, folder: Path) -> dict[str, str]:
        folder.mkdir(parents=True, exist_ok=True)
        files: dict[str, str] = {}
        npy_path = folder / "vectors.npy"
        np.save(npy_path, self._vectors)
        files["vectors.npy"] = _sha256(npy_path)
        if self._faiss_index is not None and faiss is not None:
            faiss_path = folder / "vectors.faiss"
            faiss.write_index(self._faiss_index, str(faiss_path))
            files["vectors.faiss"] = _sha256(faiss_path)
        return files

    @classmethod
    def load(cls, folder: Path, dim: int, expected_sha256: dict[str, str] | None = None) -> "VectorIndex":
        idx = cls(dim)
        npy_path = folder / "vectors.npy"
        if not npy_path.is_file():
            raise FileNotFoundError(f"Missing index vectors file: {npy_path}")
        if expected_sha256 and "vectors.npy" in expected_sha256:
            if _sha256(npy_path) != expected_sha256["vectors.npy"]:
                raise ValueError("Pattern index checksum mismatch for vectors.npy")
        vectors = np.load(npy_path).astype(np.float32)
        if vectors.ndim != 2 or vectors.shape[1] != dim:
            raise ValueError("Corrupted pattern index vector dimensions")
        idx._vectors = vectors
        faiss_path = folder / "vectors.faiss"
        if faiss is not None and faiss_path.is_file():
            if expected_sha256 and "vectors.faiss" in expected_sha256:
                if _sha256(faiss_path) != expected_sha256["vectors.faiss"]:
                    raise ValueError("Pattern index checksum mismatch for vectors.faiss")
            idx._faiss_index = faiss.read_index(str(faiss_path))
        elif idx._faiss_index is not None and len(vectors):
            idx._faiss_index.add(np.ascontiguousarray(vectors, dtype=np.float32))
        return idx


def interval_iou(a_start: int, a_end: int, b_start: int, b_end: int) -> float:
    inter = max(0, min(a_end, b_end) - max(a_start, b_start))
    if inter <= 0:
        return 0.0
    union = max(a_end, b_end) - min(a_start, b_start)
    return inter / union if union > 0 else 0.0


def suppress_overlapping(
    candidates: list[dict[str, Any]],
    top_k: int,
    max_iou: float = 0.3,
    min_gap_ms: int = 0,
    exclude_after_ms: int | None = None,
    exclude_interval: tuple[int, int] | None = None,
) -> list[dict[str, Any]]:
    """Non-Maximum Suppression (NMS) removing overlapping windows, self-matches, and future windows."""
    ordered = sorted(candidates, key=lambda item: float(item["similarity"]), reverse=True)
    kept: list[dict[str, Any]] = []
    for item in ordered:
        s, e = int(item["start_time"]), int(item["end_time"])
        if exclude_after_ms is not None and e >= exclude_after_ms:
            continue
        if exclude_interval is not None:
            ex_s, ex_e = exclude_interval
            if interval_iou(s, e, ex_s, ex_e) > 0.0:
                continue
        conflict = False
        for prev in kept:
            ps, pe = int(prev["start_time"]), int(prev["end_time"])
            if interval_iou(s, e, ps, pe) >= max_iou:
                conflict = True
                break
            if min_gap_ms > 0 and abs(e - pe) < min_gap_ms:
                conflict = True
                break
        if conflict:
            continue
        kept.append(item)
        if len(kept) >= top_k:
            break
    return kept


class MultiScalePatternIndex:
    """Manages persisted FAISS/NumPy indices and Parquet metadata under `{data_root}/pattern_research/indices/`."""

    def __init__(self, root: Path):
        self.root = Path(root) / "pattern_research" / "indices"
        self.root.mkdir(parents=True, exist_ok=True)

    def folder_for(self, series_key: str, revision: str, encoder_id: str, scale: str, window_bars: int) -> Path:
        return self.root / f"{_series_slug(series_key)}_{revision}_{encoder_id}_{scale}_w{window_bars}"

    def save_index(
        self,
        series_key: str,
        revision: str,
        encoder_id: str,
        encoder_version: str,
        scale: str,
        window_bars: int,
        stride: int,
        vectors: np.ndarray,
        meta_rows: list[tuple[int, int, int]],
    ) -> dict[str, Any]:
        folder = self.folder_for(series_key, revision, encoder_id, scale, window_bars)
        dim = int(vectors.shape[1])
        vindex = VectorIndex(dim)
        vindex.add(vectors)
        checksums = vindex.save(folder)

        table = pa.table(
            {
                "vector_id": pa.array(list(range(len(meta_rows))), type=pa.int64()),
                "bar_end_idx": pa.array([r[0] for r in meta_rows], type=pa.int64()),
                "start_time": pa.array([r[1] for r in meta_rows], type=pa.int64()),
                "end_time": pa.array([r[2] for r in meta_rows], type=pa.int64()),
            }
        )
        meta_path = folder / "meta.parquet"
        pq.write_table(table, meta_path)
        checksums["meta.parquet"] = _sha256(meta_path)

        manifest = {
            "series": series_key,
            "revision": revision,
            "encoder_id": encoder_id,
            "encoder_version": encoder_version,
            "scale": scale,
            "window_bars": window_bars,
            "stride": stride,
            "dim": dim,
            "count": len(meta_rows),
            "backend": vindex.backend_name,
            "sha256": checksums,
        }
        (folder / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
        return manifest

    def load_index(
        self, series_key: str, revision: str, encoder_id: str, scale: str, window_bars: int
    ) -> tuple[VectorIndex, list[dict[str, int]], dict[str, Any]]:
        folder = self.folder_for(series_key, revision, encoder_id, scale, window_bars)
        manifest_path = folder / "manifest.json"
        if not manifest_path.is_file():
            raise FileNotFoundError(f"Pattern index not found at {folder}")
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        checksums = manifest.get("sha256", {})
        meta_path = folder / "meta.parquet"
        if "meta.parquet" in checksums and _sha256(meta_path) != checksums["meta.parquet"]:
            raise ValueError("Pattern index checksum mismatch for meta.parquet")
        vindex = VectorIndex.load(folder, int(manifest["dim"]), expected_sha256=checksums)
        meta_rows = pq.read_table(meta_path).to_pylist()
        if len(meta_rows) != len(vindex):
            raise ValueError("Pattern index vector/metadata row count mismatch")
        return vindex, meta_rows, manifest
