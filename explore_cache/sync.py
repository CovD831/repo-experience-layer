"""Git sync for explore-cache: append-only chunk export/import via manifest.

Mirrors Engram's sync pattern: compressed JSONL chunks, content-addressed IDs,
append-only manifest, upsert import semantics.
"""
from __future__ import annotations

import gzip
import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .storage import load_json
from .storage.legacy import ChunkRecord


@dataclass
class ChunkEntry:
    id: str
    created_at: str
    updated_at: str
    files_count: int
    tags: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "files_count": self.files_count,
            "tags": self.tags,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ChunkEntry":
        return cls(**data)


@dataclass
class Manifest:
    version: int = 1
    chunks: list[ChunkEntry] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "chunks": [c.to_dict() for c in self.chunks],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Manifest":
        return cls(
            version=data.get("version", 1),
            chunks=[ChunkEntry.from_dict(c) for c in data.get("chunks", [])],
        )

    def chunk_ids(self) -> set[str]:
        return {c.id for c in self.chunks}


@dataclass
class SyncedChunks:
    imported_ids: set[str] = field(default_factory=set)

    def to_dict(self) -> dict[str, Any]:
        return {"imported_ids": sorted(self.imported_ids)}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "SyncedChunks":
        return cls(imported_ids=set(data.get("imported_ids", [])))


def chunk_id_for(content: str) -> str:
    """Content-addressed chunk ID: SHA-256 hash prefix (8 chars)."""
    return hashlib.sha256(content.encode("utf-8")).hexdigest()[:8]


class SyncManager:
    """Manages export/import of cache chunks via git-friendly sync."""

    def __init__(self, cache_dir: Path):
        self.cache_dir = cache_dir
        self.sync_dir = cache_dir / "sync"
        self.chunks_dir = self.sync_dir / "chunks"
        self.manifest_path = self.sync_dir / "manifest.json"
        self.synced_path = self.sync_dir / "synced.json"

    def _ensure_dirs(self) -> None:
        self.sync_dir.mkdir(parents=True, exist_ok=True)
        self.chunks_dir.mkdir(parents=True, exist_ok=True)

    def _load_manifest(self) -> Manifest:
        if not self.manifest_path.exists():
            return Manifest()
        return Manifest.from_dict(load_json(self.manifest_path))

    def _save_manifest(self, manifest: Manifest) -> None:
        self._ensure_dirs()
        from .storage import atomic_write_json
        atomic_write_json(self.manifest_path, manifest.to_dict())

    def _load_synced(self) -> SyncedChunks:
        if not self.synced_path.exists():
            return SyncedChunks()
        return SyncedChunks.from_dict(load_json(self.synced_path))

    def _save_synced(self, synced: SyncedChunks) -> None:
        self._ensure_dirs()
        from .storage import atomic_write_json
        atomic_write_json(self.synced_path, synced.to_dict())

    def export(
        self,
        index_chunks: dict[str, ChunkRecord],
        project_root: Path,
    ) -> dict[str, Any]:
        """Export new chunks as compressed JSONL files.

        Append-only: only chunks not yet in manifest are exported.
        Returns stats about the export.
        """
        self._ensure_dirs()
        manifest = self._load_manifest()
        existing_cids = manifest.chunk_ids()

        exported = 0
        skipped = 0
        for chunk_id, chunk in index_chunks.items():
            chunk_path = project_root / chunk.path
            if not chunk_path.exists():
                skipped += 1
                continue

            chunk_content = chunk_path.read_text(encoding="utf-8")
            cid = chunk_id_for(chunk_content)

            if cid in existing_cids:
                skipped += 1
                continue

            chunk_data = {
                "id": chunk_id,
                "content_id": cid,
                "path": chunk.path,
                "content": chunk_content,
                "metadata": {
                    "files": chunk.files,
                    "tags": chunk.tags,
                    "dirs": chunk.dirs,
                    "base_commit": chunk.base_commit,
                    "created_at": chunk.created_at,
                    "updated_at": chunk.updated_at,
                    "access_count": chunk.access_count,
                },
            }

            chunk_file = self.chunks_dir / f"{cid}.jsonl.gz"
            with gzip.open(chunk_file, "wt", encoding="utf-8") as f:
                f.write(json.dumps(chunk_data, ensure_ascii=False))

            manifest.chunks.append(
                ChunkEntry(
                    id=cid,
                    created_at=chunk.created_at or "",
                    updated_at=chunk.updated_at or "",
                    files_count=len(chunk.files),
                    tags=chunk.tags[:5],
                )
            )
            exported += 1

        self._save_manifest(manifest)
        return {
            "exported": exported,
            "skipped": skipped,
            "total_in_manifest": len(manifest.chunks),
        }

    def import_chunks(
        self,
        sync_source_dir: Path,
    ) -> dict[str, Any]:
        """Import chunks from a sync directory (exported by another machine).

        Upsert semantics: if chunk already imported, skip.
        Returns stats about the import.
        """
        self._ensure_dirs()
        synced = self._load_synced()

        source_manifest_path = sync_source_dir / "manifest.json"
        if not source_manifest_path.exists():
            return {"error": "manifest not found", "imported": 0}

        source_manifest = Manifest.from_dict(load_json(source_manifest_path))
        source_chunks_dir = sync_source_dir / "chunks"

        imported = 0
        skipped = 0
        for entry in source_manifest.chunks:
            if entry.id in synced.imported_ids:
                skipped += 1
                continue

            chunk_file = source_chunks_dir / f"{entry.id}.jsonl.gz"
            if not chunk_file.exists():
                skipped += 1
                continue

            with gzip.open(chunk_file, "rt", encoding="utf-8") as f:
                chunk_data = json.loads(f.read())

            content = chunk_data.get("content", "")
            metadata = chunk_data.get("metadata", {})
            chunk_path = self.cache_dir.parent / chunk_data.get("path", "")

            if content:
                chunk_path.parent.mkdir(parents=True, exist_ok=True)
                chunk_path.write_text(content, encoding="utf-8")

            synced.imported_ids.add(entry.id)
            imported += 1

        self._save_synced(synced)
        return {
            "imported": imported,
            "skipped": skipped,
            "total_available": len(source_manifest.chunks),
        }

    def status(self) -> dict[str, Any]:
        """Return sync status."""
        manifest = self._load_manifest()
        synced = self._load_synced()
        return {
            "exported_chunks": len(manifest.chunks),
            "imported_chunks": len(synced.imported_ids),
            "manifest_exists": self.manifest_path.exists(),
            "sync_dir_exists": self.sync_dir.exists(),
        }
