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

from .storage import atomic_write_json, iso_now, load_json, markdown_frontmatter, parse_markdown_frontmatter
from .storage.legacy import ChunkRecord, IndexData


@dataclass
class ChunkEntry:
    id: str
    created_at: str
    updated_at: str
    files_count: int
    tags: list[str] = field(default_factory=list)
    source_kind: str = "workspace"
    source_root: str = "."

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "files_count": self.files_count,
            "tags": self.tags,
            "source_kind": self.source_kind,
            "source_root": self.source_root,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ChunkEntry":
        return cls(**data)


@dataclass
class Manifest:
    version: int = 1
    chunks: list[ChunkEntry] = field(default_factory=list)
    source_kind: str = "workspace"
    source_root: str = "."

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "source_kind": self.source_kind,
            "source_root": self.source_root,
            "chunks": [c.to_dict() for c in self.chunks],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Manifest":
        return cls(
            version=data.get("version", 1),
            chunks=[ChunkEntry.from_dict(c) for c in data.get("chunks", [])],
            source_kind=data.get("source_kind", "workspace"),
            source_root=data.get("source_root", "."),
        )

    def chunk_ids(self) -> set[str]:
        return {c.id for c in self.chunks}


@dataclass
class SyncedChunks:
    imported_ids: set[str] = field(default_factory=set)
    sources: dict[str, dict[str, Any]] = field(default_factory=dict)
    conflicts: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "imported_ids": sorted(self.imported_ids),
            "sources": self.sources,
            "conflicts": self.conflicts,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "SyncedChunks":
        return cls(
            imported_ids=set(data.get("imported_ids", [])),
            sources=dict(data.get("sources", {})),
            conflicts=list(data.get("conflicts", [])),
        )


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
        self.index_path = cache_dir / "index.json"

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
        atomic_write_json(self.synced_path, synced.to_dict())

    def _import_command(self, source_dir: Path, source_kind: str, source_root: str) -> str:
        return (
            "explore-cache sync import --project . "
            f"--source-dir {source_dir.as_posix()} "
            f"--source-kind {source_kind} --source-root {source_root}"
        )

    def _source_summaries(self, sources: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
        summaries: dict[tuple[str, str], dict[str, Any]] = {}
        for source in sources.values():
            source_kind = str(source.get("source_kind") or "unknown")
            source_root = str(source.get("source_root") or ".")
            key = (source_kind, source_root)
            summary = summaries.setdefault(
                key,
                {
                    "source_kind": source_kind,
                    "source_root": source_root,
                    "imported_chunks": 0,
                    "original_sources": {},
                    "last_import_source_dir": source.get("import_source_dir"),
                },
            )
            summary["imported_chunks"] += 1
            original_key = f"{source.get('original_source_kind', 'unknown')}:{source.get('original_source_root', '.')}"
            summary["original_sources"][original_key] = summary["original_sources"].get(original_key, 0) + 1
            if source.get("import_source_dir"):
                summary["last_import_source_dir"] = source.get("import_source_dir")
        result = list(summaries.values())
        for item in result:
            item["original_sources"] = [
                {"source": key, "chunks": count}
                for key, count in sorted(item["original_sources"].items())
            ]
            if item.get("last_import_source_dir"):
                item["import_command"] = self._import_command(
                    Path(str(item["last_import_source_dir"])),
                    str(item["source_kind"]),
                    str(item["source_root"]),
                )
        return sorted(result, key=lambda item: (item["source_kind"], item["source_root"]))

    def _load_index(self) -> IndexData:
        if not self.index_path.exists():
            return IndexData(version=1, project_root=str(self.cache_dir.parent), created_at=iso_now(), updated_at=iso_now())
        return IndexData.from_dict(load_json(self.index_path))

    def _save_index(self, index: IndexData) -> None:
        index.updated_at = iso_now()
        atomic_write_json(self.index_path, index.to_dict())

    def _rebuild_indexes(self, index: IndexData) -> None:
        tag_index: dict[str, list[str]] = {}
        dir_index: dict[str, list[str]] = {}
        for chunk_id, chunk in index.chunks.items():
            for tag in chunk.tags:
                tag_index.setdefault(tag, []).append(chunk_id)
            for directory in chunk.dirs:
                dir_index.setdefault(directory, []).append(chunk_id)
        index.tag_index = {key: sorted(set(value)) for key, value in tag_index.items()}
        index.dir_index = {key: sorted(set(value)) for key, value in dir_index.items()}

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
        if manifest.source_root == ".":
            manifest.source_root = project_root.name or "."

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
                    "source_kind": "workspace",
                    "source_root": project_root.name or ".",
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
                    source_kind="workspace",
                    source_root=project_root.name or ".",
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
        *,
        source_kind: str = "workspace",
        source_root: str | None = None,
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
        resolved_source_kind = source_kind or source_manifest.source_kind or "workspace"
        if source_root:
            resolved_source_root = source_root
        elif resolved_source_kind == "workspace":
            resolved_source_root = "."
        else:
            resolved_source_root = source_manifest.source_root or "."

        imported = 0
        skipped = 0
        conflicts: list[dict[str, Any]] = []
        source_counts: dict[str, int] = {}
        import_command = self._import_command(sync_source_dir, resolved_source_kind, resolved_source_root)
        index = self._load_index()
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
            chunk_record: ChunkRecord | None = None
            if content:
                frontmatter, body = parse_markdown_frontmatter(content)
                chunk_record = ChunkRecord.from_dict(frontmatter)
                target_source_kind = resolved_source_kind
                target_source_root = resolved_source_root
                if target_source_kind != "workspace" or target_source_root != ".":
                    for leaf in chunk_record.leaves:
                        leaf.source_kind = target_source_kind
                        leaf.source_root = target_source_root
                    chunk_record.metadata = {
                        **(chunk_record.metadata or {}),
                        "imported_source_kind": target_source_kind,
                        "imported_source_root": target_source_root,
                        "original_chunk_id": chunk_record.id,
                    }
                    content = markdown_frontmatter(chunk_record.to_dict(), body)

            if content:
                if chunk_path.exists() and chunk_path.read_text(encoding="utf-8") != content:
                    conflict = {
                        "content_id": entry.id,
                        "path": str(chunk_path),
                        "reason": "target_chunk_path_differs",
                        "source_kind": resolved_source_kind,
                        "source_root": resolved_source_root,
                        "import_source_dir": str(sync_source_dir),
                        "detected_at": iso_now(),
                    }
                    conflicts.append(conflict)
                    synced.conflicts.append(conflict)
                    skipped += 1
                    continue
                chunk_path.parent.mkdir(parents=True, exist_ok=True)
                chunk_path.write_text(content, encoding="utf-8")
            if chunk_record:
                index.chunks[chunk_record.id] = chunk_record
                source_key = f"{resolved_source_kind}:{resolved_source_root}"
                source_counts[source_key] = source_counts.get(source_key, 0) + 1

            synced.imported_ids.add(entry.id)
            synced.sources[entry.id] = {
                "source_kind": resolved_source_kind,
                "source_root": resolved_source_root,
                "original_source_kind": metadata.get("source_kind", entry.source_kind),
                "original_source_root": metadata.get("source_root", entry.source_root),
                "chunk_id": chunk_data.get("id"),
                "import_source_dir": str(sync_source_dir),
                "imported_at": iso_now(),
            }
            imported += 1

        if imported:
            self._rebuild_indexes(index)
            self._save_index(index)
        self._save_synced(synced)
        return {
            "imported": imported,
            "skipped": skipped,
            "total_available": len(source_manifest.chunks),
            "conflicts": conflicts,
            "conflict_count": len(conflicts),
            "source_counts": source_counts,
            "source_summary": {
                "source_kind": resolved_source_kind,
                "source_root": resolved_source_root,
                "imported_chunks": imported,
                "skipped_chunks": skipped,
                "conflicts": len(conflicts),
            },
            "import_command": import_command,
        }

    def status(self) -> dict[str, Any]:
        """Return sync status."""
        manifest = self._load_manifest()
        synced = self._load_synced()
        source_counts: dict[str, int] = {}
        for source in synced.sources.values():
            key = f"{source.get('source_kind', 'unknown')}:{source.get('source_root', '.')}"
            source_counts[key] = source_counts.get(key, 0) + 1
        sources = self._source_summaries(synced.sources)
        reference_sources = [source for source in sources if source["source_kind"] == "reference"]
        exported_sources: dict[str, int] = {}
        for entry in manifest.chunks:
            key = f"{entry.source_kind}:{entry.source_root}"
            exported_sources[key] = exported_sources.get(key, 0) + 1
        return {
            "exported_chunks": len(manifest.chunks),
            "imported_chunks": len(synced.imported_ids),
            "source_counts": source_counts,
            "sources": sources,
            "reference_sources": reference_sources,
            "exported_source_counts": exported_sources,
            "recent_conflicts": synced.conflicts[-10:],
            "conflict_count": len(synced.conflicts),
            "import_commands": [source["import_command"] for source in sources if source.get("import_command")],
            "manifest_exists": self.manifest_path.exists(),
            "sync_dir_exists": self.sync_dir.exists(),
        }
