from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from .git_utils import any_path_matches, git_context, merge_base, tracked_changes_since, uncommitted_changes, watched_dirs_from_files
from .security import filter_sensitive_paths, is_sensitive_path, path_prefix, sanitize_summary, slugify
from .storage import (
    INDEX_VERSION,
    ChunkRecord,
    IndexData,
    atomic_write_json,
    atomic_write_text,
    file_lock,
    iso_now,
    load_json,
    markdown_frontmatter,
    parse_markdown_frontmatter,
)


def _now() -> str:
    return iso_now()


def _fingerprint(path: Path) -> str:
    stat = path.stat()
    return f"{path.as_posix()}::{int(stat.st_mtime)}::{stat.st_size}"


class ExploreCache:
    def __init__(self, project_root: str):
        self.project_root = Path(project_root).resolve()
        self.cache_dir = self.project_root / "explore-cache"
        self.chunks_dir = self.cache_dir / "chunks"
        self.index_path = self.cache_dir / "index.json"
        self.lock_path = self.cache_dir / ".lock"
        self.ctx = git_context(str(self.project_root))

    def init(self) -> dict[str, Any]:
        self.chunks_dir.mkdir(parents=True, exist_ok=True)
        if not self.index_path.exists():
            index = IndexData(
                version=INDEX_VERSION,
                project_root=str(self.project_root),
                created_at=_now(),
                updated_at=_now(),
            )
            self._save_index(index)
        self._ensure_git_exclude()
        return {"project_root": str(self.project_root), "cache_dir": str(self.cache_dir)}

    def write(
        self,
        task: str,
        files: list[str],
        tags: list[str] | None = None,
        summary: str | None = None,
        no_cache: bool = False,
    ) -> dict[str, Any]:
        self.init()
        if no_cache:
            return {"skipped": True, "reason": "no_cache"}
        sanitized_files = filter_sensitive_paths([_normalize_relpath(f) for f in files])
        if not sanitized_files:
            return {"skipped": True, "reason": "all_files_filtered"}

        index = self._load_index()
        summary = sanitize_summary(summary or self._generate_summary(sanitized_files, tags))
        explicit_tags = [tag for tag in (tags or []) if not is_sensitive_path(tag)]
        tags = sorted(set(explicit_tags + self._auto_tags(task, sanitized_files, summary)))
        base_commit = self.ctx.head_commit
        dirs = watched_dirs_from_files(sanitized_files)
        fingerprints = self._capture_fingerprints(sanitized_files)
        dir_snapshots = self._capture_dir_snapshots(dirs)
        file_signature = self._signature(sanitized_files)
        existing = self._find_existing_by_signature(index, file_signature)
        if existing:
            chunk_id = existing.id
        else:
            chunk_id = self._new_chunk_id(task, sanitized_files, tags)
        chunk_path = self.chunks_dir / f"{chunk_id}.md"
        body = self._render_body(task, sanitized_files, tags, summary)
        frontmatter = ChunkRecord(
            id=chunk_id,
            path=str(chunk_path.relative_to(self.project_root)),
            dirs=dirs,
            files=sanitized_files,
            tags=tags,
            base_commit=base_commit,
            created_at=existing.created_at if existing else _now(),
            updated_at=_now(),
            last_accessed_at=existing.last_accessed_at if existing else _now(),
            access_count=existing.access_count if existing else 0,
            invalidated=False,
            invalidated_at=None,
            invalidated_reason=None,
            file_fingerprints=fingerprints,
            dir_snapshots=dir_snapshots,
        )
        atomic_write_text(chunk_path, markdown_frontmatter(frontmatter.to_dict(), body))
        index.chunks[chunk_id] = frontmatter
        self._rebuild_indexes(index)
        self._save_index(index)
        return {"id": chunk_id, "path": str(chunk_path), "tags": tags, "files": sanitized_files}

    def lookup(self, query: str, max_chunks: int = 3, output_format: str = "markdown") -> str:
        index = self._load_index()
        candidates = []
        for chunk in index.chunks.values():
            status = self._freshness_status(chunk)
            score = self._score_chunk(chunk, query, status)
            candidates.append((score, chunk, status))
        candidates.sort(key=lambda item: item[0], reverse=True)
        selected = candidates[:max_chunks]
        for _, chunk, _ in selected:
            self._touch_chunk(index, chunk.id)
        self._save_index(index)
        if output_format == "json":
            payload = {
                "query": query,
                "results": [
                    {
                        "id": chunk.id,
                        "path": chunk.path,
                        "files": chunk.files,
                        "dirs": chunk.dirs,
                        "tags": chunk.tags,
                        "status": status,
                        "score": score,
                        "summary": self._chunk_summary(chunk),
                    }
                    for score, chunk, status in selected
                ],
            }
            return json.dumps(payload, indent=2, ensure_ascii=False) + "\n"
        blocks = []
        for score, chunk, status in selected:
            body = self._read_chunk_body(chunk)
            blocks.append(
                f"## {chunk.id} [{status}] score={score:.2f}\n"
                f"- files: {', '.join(chunk.files)}\n"
                f"- tags: {', '.join(chunk.tags)}\n"
                f"- accessed: {chunk.access_count}\n\n"
                f"{body.strip()}\n"
            )
        return "\n".join(blocks).strip() + "\n"

    def status(self, show: str | None = None, list_only: bool = False, rebuild_index: bool = False) -> str:
        if rebuild_index:
            self.rebuild_index()
        index = self._load_index()
        if show:
            chunk = index.chunks[show]
            status = self._freshness_status(chunk)
            return self._render_chunk_detail(chunk, status)
        lines = []
        fresh_counts = {}
        for chunk in index.chunks.values():
            status = self._freshness_status(chunk)
            fresh_counts[status] = fresh_counts.get(status, 0) + 1
            if list_only:
                lines.append(f"{chunk.id}\t{status}\t{','.join(chunk.tags)}\t{len(chunk.files)} files")
        if list_only:
            return "\n".join(lines) + ("\n" if lines else "")
        return (
            f"project: {index.project_root}\n"
            f"chunks: {len(index.chunks)}\n"
            f"tag_index: {len(index.tag_index)}\n"
            f"dir_index: {len(index.dir_index)}\n"
            f"freshness: {json.dumps(fresh_counts, ensure_ascii=False, sort_keys=True)}\n"
        )

    def stats(self, output_format: str = "text") -> str:
        index = self._load_index()
        chunks = list(index.chunks.values())
        freshness: dict[str, int] = {}
        total_accesses = 0
        invalidated = 0
        hot_chunks = []
        for chunk in chunks:
            status = self._freshness_status(chunk)
            freshness[status] = freshness.get(status, 0) + 1
            total_accesses += chunk.access_count
            if chunk.invalidated:
                invalidated += 1
            hot_chunks.append(
                {
                    "id": chunk.id,
                    "access_count": chunk.access_count,
                    "last_accessed_at": chunk.last_accessed_at,
                    "tags": chunk.tags,
                    "status": status,
                }
            )
        hot_chunks.sort(key=lambda item: item["access_count"], reverse=True)
        payload = {
            "project": str(self.project_root),
            "chunks": len(chunks),
            "total_accesses": total_accesses,
            "freshness": freshness,
            "invalidated": invalidated,
            "hot_chunks": hot_chunks[:5],
        }
        if output_format == "json":
            return json.dumps(payload, indent=2, ensure_ascii=False) + "\n"
        lines = [
            f"project: {payload['project']}",
            f"chunks: {payload['chunks']}",
            f"total_accesses: {payload['total_accesses']}",
            f"invalidated: {payload['invalidated']}",
            f"freshness: {json.dumps(freshness, ensure_ascii=False, sort_keys=True)}",
            "hot_chunks:",
        ]
        for chunk in hot_chunks[:5]:
            lines.append(f"- {chunk['id']} access_count={chunk['access_count']} status={chunk['status']}")
        return "\n".join(lines) + "\n"

    def invalidate(
        self,
        all_: bool = False,
        directory: str | None = None,
        tag: str | None = None,
        chunk_id: str | None = None,
        delete: bool = False,
    ) -> dict[str, Any]:
        index = self._load_index()
        target_ids: set[str] = set()
        if all_:
            target_ids.update(index.chunks.keys())
        if directory:
            target_ids.update(index.dir_index.get(directory, []))
        if tag:
            target_ids.update(index.tag_index.get(tag, []))
        if chunk_id:
            target_ids.add(chunk_id)
        for cid in target_ids:
            chunk = index.chunks[cid]
            if delete:
                chunk_path = self.project_root / chunk.path
                try:
                    chunk_path.unlink()
                except FileNotFoundError:
                    pass
                index.chunks.pop(cid, None)
            else:
                chunk.invalidated = True
                chunk.invalidated_at = _now()
                chunk.invalidated_reason = "manual"
                chunk.updated_at = _now()
        self._rebuild_indexes(index)
        self._save_index(index)
        return {"invalidated": sorted(target_ids), "deleted": delete}

    def rebuild_index(self) -> dict[str, Any]:
        index = self._load_index(create_if_missing=True)
        chunks: dict[str, ChunkRecord] = {}
        for md_path in sorted(self.chunks_dir.glob("*.md")):
            frontmatter, _ = parse_markdown_frontmatter(md_path.read_text(encoding="utf-8"))
            if not frontmatter:
                continue
            chunk = ChunkRecord.from_dict(frontmatter)
            chunk.path = str(md_path.relative_to(self.project_root))
            chunks[chunk.id] = chunk
        index.chunks = chunks
        self._rebuild_indexes(index)
        self._save_index(index)
        return {"chunks": len(index.chunks)}

    def _load_index(self, create_if_missing: bool = True) -> IndexData:
        if not self.index_path.exists():
            if not create_if_missing:
                raise FileNotFoundError(str(self.index_path))
            self.init()
        data = load_json(self.index_path)
        return IndexData.from_dict(data)

    def _save_index(self, index: IndexData) -> None:
        index.updated_at = _now()
        with file_lock(self.lock_path):
            atomic_write_json(self.index_path, index.to_dict())

    def _ensure_git_exclude(self) -> None:
        git_dir = self.project_root / ".git"
        if not git_dir.exists():
            return
        exclude = git_dir / "info" / "exclude"
        try:
            exclude.parent.mkdir(parents=True, exist_ok=True)
            line = "explore-cache/\n"
            if exclude.exists():
                content = exclude.read_text(encoding="utf-8", errors="replace")
                if line in content:
                    return
                exclude.write_text(content + line, encoding="utf-8")
            else:
                exclude.write_text(line, encoding="utf-8")
        except OSError:
            return

    def _rebuild_indexes(self, index: IndexData) -> None:
        tag_index: dict[str, list[str]] = {}
        dir_index: dict[str, list[str]] = {}
        for chunk_id, chunk in index.chunks.items():
            for tag in chunk.tags:
                tag_index.setdefault(tag, []).append(chunk_id)
            for directory in chunk.dirs:
                dir_index.setdefault(directory, []).append(chunk_id)
        index.tag_index = {k: sorted(v) for k, v in tag_index.items()}
        index.dir_index = {k: sorted(v) for k, v in dir_index.items()}

    def _capture_fingerprints(self, files: list[str]) -> list[str]:
        fingerprints = []
        for file in files:
            path = self.project_root / file
            if path.exists() and path.is_file():
                fingerprints.append(_fingerprint(path))
        return fingerprints

    def _capture_dir_snapshots(self, dirs: list[str]) -> dict[str, list[str]]:
        snapshots: dict[str, list[str]] = {}
        for directory in dirs:
            base = self.project_root / directory
            if not base.exists():
                continue
            items: list[str] = []
            for candidate in base.rglob("*"):
                if candidate.is_file():
                    rel = candidate.relative_to(self.project_root).as_posix()
                    if not is_sensitive_path(rel):
                        items.append(rel)
            snapshots[directory] = sorted(items)
        return snapshots

    def _signature(self, files: list[str]) -> str:
        joined = "\n".join(sorted(files))
        return hashlib.sha1(joined.encode("utf-8")).hexdigest()[:10]

    def _new_chunk_id(self, task: str, files: list[str], tags: list[str]) -> str:
        prefix = slugify(path_prefix(files[0]) if files else task)
        suffix = self._signature(files)
        return f"{prefix}-{suffix}"

    def _auto_tags(self, task: str, files: list[str], summary: str | None) -> list[str]:
        tokens = set()
        for value in [task, summary or "", " ".join(files)]:
            for token in value.lower().replace("/", " ").replace("-", " ").split():
                token = "".join(ch for ch in token if ch.isalnum())
                if 3 <= len(token) <= 32:
                    tokens.add(token)
        return sorted(tokens)[:8]

    def _generate_summary(self, files: list[str], tags: list[str]) -> str:
        head = ", ".join(files[:3])
        tail = f"tags: {', '.join(tags[:5])}" if tags else "no tags"
        return sanitize_summary(f"Exploration covers {head}. {tail}.")

    def _render_body(self, task: str, files: list[str], tags: list[str], summary: str) -> str:
        lines = [
            "# Summary",
            summary,
            "",
            "# Task",
            task,
            "",
            "# Key Files",
        ]
        for file in files:
            lines.append(f"- `{file}`")
        if tags:
            lines.extend(["", "# Tags", ", ".join(f"`{tag}`" for tag in tags)])
        return "\n".join(lines)

    def _find_existing_by_signature(self, index: IndexData, signature: str) -> ChunkRecord | None:
        for chunk in index.chunks.values():
            if self._signature(chunk.files) == signature:
                return chunk
        return None

    def _read_chunk_body(self, chunk: ChunkRecord) -> str:
        path = self.project_root / chunk.path
        if not path.exists():
            return "# Summary\n(Missing chunk file)"
        frontmatter, body = parse_markdown_frontmatter(path.read_text(encoding="utf-8"))
        return body or "# Summary\n(Empty)"

    def _chunk_summary(self, chunk: ChunkRecord) -> str:
        body = self._read_chunk_body(chunk)
        for line in body.splitlines():
            if line.strip() and not line.startswith("#"):
                return line.strip()
        return ""

    def _freshness_status(self, chunk: ChunkRecord) -> str:
        if not (self.project_root / chunk.path).exists():
            return "missing"
        if chunk.invalidated:
            return "invalidated"
        project_root = str(self.project_root)
        if not self.ctx.repo_root:
            return self._mtime_status(chunk)
        changed = tracked_changes_since(chunk.base_commit, project_root)
        dirty = uncommitted_changes(project_root)
        if dirty and any_path_matches(dirty, chunk.files, chunk.dirs):
            return "dirty_files"
        if changed and any_path_matches(changed, chunk.files, chunk.dirs):
            return "dirty_dirs"
        if self.ctx.head_commit and chunk.base_commit and merge_base(chunk.base_commit, self.ctx.head_commit, project_root) != chunk.base_commit:
            return "cross_branch"
        if changed or dirty:
            return "warm"
        return "fresh"

    def _mtime_status(self, chunk: ChunkRecord) -> str:
        current = self._capture_fingerprints(chunk.files)
        if current == chunk.file_fingerprints:
            return "fresh"
        current_dirs = self._capture_dir_snapshots(chunk.dirs)
        if current_dirs == chunk.dir_snapshots:
            return "warm"
        if current:
            return "dirty_files"
        return "dirty_dirs"

    def _score_chunk(self, chunk: ChunkRecord, query: str, status: str) -> float:
        query_tokens = {token for token in _tokenize(query)}
        score = 0.0
        score += len(query_tokens & set(chunk.tags)) * 3.0
        score += len(query_tokens & {token for file in chunk.files for token in _tokenize(file)}) * 2.0
        score += len(query_tokens & {token for directory in chunk.dirs for token in _tokenize(directory)}) * 2.0
        score += len(query_tokens & {token for token in _tokenize(self._chunk_summary(chunk))}) * 1.2
        score += min(chunk.access_count, 10) * 0.4
        status_penalty = {
            "fresh": 0.0,
            "warm": -0.5,
            "cross_branch": -1.0,
            "dirty_dirs": -2.5,
            "dirty_files": -3.0,
            "invalidated": -5.0,
            "missing": -10.0,
        }.get(status, -1.0)
        score += status_penalty
        score += max(0.0, 3.0 - len(chunk.files) * 0.1)
        return score

    def _touch_chunk(self, index: IndexData, chunk_id: str) -> None:
        chunk = index.chunks[chunk_id]
        chunk.access_count += 1
        chunk.last_accessed_at = _now()
        chunk.updated_at = _now()

    def _render_chunk_detail(self, chunk: ChunkRecord, status: str) -> str:
        return (
            f"id: {chunk.id}\n"
            f"path: {chunk.path}\n"
            f"status: {status}\n"
            f"tags: {', '.join(chunk.tags)}\n"
            f"files: {', '.join(chunk.files)}\n"
            f"dirs: {', '.join(chunk.dirs)}\n"
            f"access_count: {chunk.access_count}\n"
            f"last_accessed_at: {chunk.last_accessed_at}\n"
            f"invalidated: {chunk.invalidated}\n"
        )


def _normalize_relpath(path: str) -> str:
    normalized = Path(path).as_posix()
    while normalized.startswith("./"):
        normalized = normalized[2:]
    return normalized


def _tokenize(text: str) -> list[str]:
    return [token for token in "".join(ch.lower() if ch.isalnum() else " " for ch in text).split() if len(token) >= 2]
