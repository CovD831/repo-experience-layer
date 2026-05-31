from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import uuid
import re
import time
import tempfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .code_graph import discover_graph_files, graph_language_for_path, index_graph_file, should_index_graph_path
from .config import doctor_codex
from .deepseek import DeepSeekClient
from .docs_check import check_docs
from .git_utils import any_path_matches, file_exact_match, git_context, is_ancestor, merge_base, tracked_changes_since, uncommitted_changes, watched_dirs_from_files
from .relations import RelationStore
from .relations import (
    RELATION_CONFLICTS,
    RELATION_DUPLICATE,
    RELATION_SUPERSEDES,
)
from .security import filter_sensitive_paths, is_sensitive_path, path_prefix, sanitize_event_payload, sanitize_summary, slugify, strip_private_blocks
from .storage import (
    INDEX_VERSION,
    ChunkRecord,
    ChunkLeafRecord,
    IndexData,
    atomic_write_json,
    atomic_write_text,
    file_lock,
    iso_now,
    load_json,
    markdown_frontmatter,
    parse_markdown_frontmatter,
    SessionRecord,
)
from .storage.sqlite_store import SqliteStore, _sanitize_fts, FTS_BM25_FLOOR
from .sync import SyncManager

QUALITY_RANK_ORDER = {
    "event-derived": 4,
    "manual-with-summary": 3,
    "hook-derived": 2,
    "manual-without-summary": 1,
}


def _now() -> str:
    return iso_now()


def _fingerprint(path: Path) -> str:
    stat = path.stat()
    return f"{path.as_posix()}::{int(stat.st_mtime)}::{stat.st_size}"


AUTO_CAPTURE_EXCLUDED_DOC_EXTENSIONS = {
    ".rtf", ".org",
}
AUTO_CAPTURE_DOC_EXTENSIONS = {
    ".md", ".mdx", ".rst", ".txt", ".adoc",
}
AUTO_CAPTURE_CODE_EXTENSIONS = {
    ".py", ".pyi", ".js", ".jsx", ".ts", ".tsx", ".json", ".yml", ".yaml",
    ".toml", ".ini", ".cfg", ".conf", ".sh", ".bash", ".zsh", ".mjs", ".cjs",
    ".go", ".rs", ".java", ".kt", ".swift", ".rb", ".php", ".css", ".scss",
    ".html", ".sql", ".proto",
}
AUTO_CAPTURE_IGNORED_NAMES = {
    "readme", "changelog", "license", "copying", "notice",
}
AUTO_CAPTURE_IGNORED_PARTS = {
    ".git", "node_modules", "__pycache__", ".pytest_cache", ".mypy_cache",
    ".ruff_cache", ".venv", "venv", "dist", "build", "coverage", ".next",
    ".nuxt", ".cache", "tmp", "temp",
}
AUTO_TAG_STOP_WORDS = {
    "src", "config", "test", "lib", "app", "core", "utils", "cache", "explore",
    "the", "and", "for", "with", "from", "into", "via", "base", "common",
    "model", "type", "service", "module", "helper", "util",
}

GRAPH_LEAF_EVIDENCE_LIMIT = 20
EXPERIENCE_LEAF_KINDS = {
    "orientation",
    "scope_hint",
    "negative_hint",
    "pitfall",
    "failed_attempt",
    "invariant",
    "test_hint",
}
EXPERIENCE_READ_PLAN_SECTIONS = {
    "orientation": "orientation_hints",
    "scope_hint": "scope_hints",
    "pitfall": "pitfalls",
    "failed_attempt": "failed_attempts",
    "negative_hint": "negative_hints",
    "invariant": "validation_hints",
    "test_hint": "validation_hints",
    "test": "validation_hints",
}
GRAPH_QUERY_TOKEN_STOP_WORDS = {
    "src", "lib", "apps", "packages", "package", "test", "tests",
    "spec", "specs", "py", "js", "jsx", "ts", "tsx", "mjs", "cjs",
    "component", "components", "page", "pages", "hook", "hooks", "util",
    "utils", "shared", "common", "index",
}


class RepoExperienceLayer:
    SQLITE_AVAILABLE = True  # Set to False if sqlite import fails
    INJECT_POLICIES = {"fresh_only", "fresh_warm_only", "include_stale"}
    WORKSPACE_MODES = {"default", "sensitive"}
    WORKFLOW_LOOKUP_MODES = {"always", "auto", "never"}
    WORKFLOW_RESPONSE_MODES = {"silent", "attention", "minimal", "summary", "debug"}
    PERFORMANCE_SLOW_QUERY_MS = 500.0
    PERFORMANCE_LARGE_CHUNK_THRESHOLD = 1000
    PERFORMANCE_LARGE_LEAF_THRESHOLD = 10000
    PERFORMANCE_GRAPH_FILE_THRESHOLD = 500
    SECTION_NAME_ALIASES = {
        "summary": "summary",
        "task": "task",
        "key files": "key_files",
        "tags": "tags",
        "decisions / notes": "decisions",
        "decisions": "decisions",
        "details": "details",
    }

    def __init__(self, project_root: str):
        self.project_root = Path(project_root).resolve()
        self.cache_dir = self.project_root / "explore-cache"
        self.chunks_dir = self.cache_dir / "chunks"
        self.index_path = self.cache_dir / "index.json"
        self.lock_path = self.cache_dir / ".lock"
        self.sessions_dir = self.cache_dir / "sessions"
        self.thread_index_path = self.cache_dir / "thread_index.json"
        self.ledger_path = self.cache_dir / "ledger.jsonl"
        self.ctx = git_context(str(self.project_root))
        self.relations = RelationStore(self.cache_dir)
        self.sqlite = self._init_sqlite()
        self.sync = SyncManager(self.cache_dir)
        self._lookup_body_cache: dict[str, str] | None = None
        self._lookup_summary_cache: dict[str, str] | None = None
        self._lookup_status_cache: dict[str, str] | None = None

    def _init_sqlite(self) -> SqliteStore | None:
        """Initialize SQLite store, falling back gracefully if unavailable."""
        try:
            return SqliteStore(self.cache_dir)
        except Exception:
            return None

    def _sync_sqlite_from_index(self, index: IndexData) -> None:
        """Sync file-based chunks into SQLite if available."""
        if self.sqlite:
            self.sqlite.sync_from_file_index(index.chunks, project_root=self.project_root)

    def init(self) -> dict[str, Any]:
        self.chunks_dir.mkdir(parents=True, exist_ok=True)
        self.sessions_dir.mkdir(parents=True, exist_ok=True)
        if not self.index_path.exists():
            index = IndexData(
                version=INDEX_VERSION,
                project_root=str(self.project_root),
                created_at=_now(),
                updated_at=_now(),
            )
            self._save_index(index)
        if not self.thread_index_path.exists():
            atomic_write_json(self.thread_index_path, {"threads": {}, "updated_at": _now()})
        self._ensure_git_exclude()
        index = self._load_index()
        self._sync_sqlite_from_index(index)
        return {"project_root": str(self.project_root), "cache_dir": str(self.cache_dir)}

    def start_session(
        self,
        task: str,
        *,
        agent_role: str = "main",
        parent_session_id: str | None = None,
        source: str = "auto",
        metadata: dict[str, Any] | None = None,
    ) -> SessionRecord:
        self.init()
        session = self._create_session_record(
            task,
            agent_role=agent_role,
            parent_session_id=parent_session_id,
            source=source,
            metadata=metadata,
        )
        self._save_session(session)
        return session

    def _create_session_record(
        self,
        task: str,
        *,
        agent_role: str,
        parent_session_id: str | None,
        source: str,
        metadata: dict[str, Any] | None = None,
    ) -> SessionRecord:
        return SessionRecord(
            session_id=str(uuid.uuid4()),
            project_root=str(self.project_root),
            task=task,
            agent_role=agent_role,
            parent_session_id=parent_session_id,
            source=source,
            created_at=_now(),
            updated_at=_now(),
            status="active",
            metadata=dict(metadata or {}),
        )

    def record_session_event(self, session_id: str, event_type: str, payload: dict[str, Any]) -> None:
        payload = sanitize_event_payload(payload)
        with file_lock(self.lock_path):
            session = self._load_session(session_id)
            session.events.append(
                {
                    "type": event_type,
                    "ts": _now(),
                    "payload": payload,
                }
            )
            observed_files = self._collect_files_from_events([{"type": event_type, "payload": payload}])
            if observed_files:
                session.files = sorted(
                    set(
                        session.files
                        + filter_sensitive_paths([_normalize_relpath(f) for f in observed_files])
                    )
                )
            session.updated_at = _now()
            self._save_session_unlocked(session)

    def ingest_exploration_events(
        self,
        *,
        task: str,
        events: list[dict[str, Any]],
        files: list[str] | None = None,
        tags: list[str] | None = None,
        summary: str | None = None,
        source: str = "event-derived",
        agent_role: str = "main",
        parent_session_id: str | None = None,
        metadata: dict[str, Any] | None = None,
        auto_end: bool = True,
        no_cache: bool = False,
    ) -> dict[str, Any]:
        session = self.start_session(
            task,
            agent_role=agent_role,
            parent_session_id=parent_session_id,
            source=source,
            metadata=metadata,
        )
        return self.observe_and_maybe_write(
            session_id=session.session_id,
            events=events,
            files=files,
            tags=tags,
            summary=summary,
            source=source,
            auto_end=auto_end,
            no_cache=no_cache,
        )

    def end_session(
        self,
        session_id: str,
        *,
        files: list[str] | None = None,
        tags: list[str] | None = None,
        summary: str | None = None,
        no_cache: bool = False,
    ) -> dict[str, Any]:
        session = self._load_session(session_id)
        session.status = "ended"
        session.ended_at = _now()
        session.files = list(files or session.files)
        session.tags = list(tags or session.tags)
        session.summary = sanitize_summary(summary) if summary else session.summary
        session.updated_at = _now()
        write_result = self._auto_write_from_session(session, no_cache=no_cache)
        session.write_result = write_result
        self._save_session(session)
        return write_result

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
            return {"decision": "skipped", "reason": "no_cache", "confidence": 1.0, "evidence": {"no_cache": True}}
        sanitized_files = filter_sensitive_paths([_normalize_relpath(f) for f in files])
        if not sanitized_files:
            return {"decision": "skipped", "reason": "all_files_filtered", "confidence": 1.0, "evidence": {"files": files}}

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
        leaves, leaf_stats = self._materialize_leaf_result(
            chunk_id=chunk_id,
            task=task,
            files=sanitized_files,
            tags=tags,
            summary=summary,
        )
        body = self._render_body(task, sanitized_files, tags, summary, leaves)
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
            leaves=leaves,
        )
        atomic_write_text(chunk_path, markdown_frontmatter(frontmatter.to_dict(), body))
        index.chunks[chunk_id] = frontmatter
        self._rebuild_indexes(index)
        self._save_index(index)
        self._sync_sqlite_from_index(index)
        candidates = self._detect_candidates(chunk_id, index)
        return {
            "decision": "written" if not existing else "updated",
            "reason": "ok",
            "confidence": 0.93,
            "evidence": {"files": sanitized_files, "tags": tags, "base_commit": base_commit},
            "id": chunk_id,
            "path": str(chunk_path),
            "tags": tags,
            "files": sanitized_files,
            **leaf_stats,
            "candidates": candidates,
            "judgment_required": len(candidates) > 0,
        }

    def auto_write(
        self,
        session_id: str,
        *,
        files: list[str],
        summary: str | None = None,
        tags: list[str] | None = None,
        no_cache: bool = False,
    ) -> dict[str, Any]:
        session = self._load_session(session_id)
        session.files = list(files)
        session.summary = summary or session.summary
        session.tags = list(tags or session.tags)
        session.updated_at = _now()
        self._save_session(session)
        return self._auto_write_from_session(session, no_cache=no_cache)

    def lookup(
        self,
        query: str,
        max_chunks: int = 3,
        output_format: str = "markdown",
        detail_level: int = 1,
        expand_chunk_ids: list[str] | None = None,
        feedback_level: str = "quiet",
        session_id: str | None = None,
        inject_policy: str = "fresh_warm_only",
        workspace_mode: str = "default",
        track_access: bool = True,
        source_kind: str | None = None,
        source_root: str | None = None,
    ) -> str:
        if inject_policy not in self.INJECT_POLICIES:
            raise ValueError(f"invalid inject_policy: {inject_policy}")
        if workspace_mode not in self.WORKSPACE_MODES:
            raise ValueError(f"invalid workspace_mode: {workspace_mode}")
        started_at = time.perf_counter()

        # Cache git state for this lookup round
        project_root = str(self.project_root)
        self._git_dirty_cache = uncommitted_changes(project_root)
        self._git_changed_cache = tracked_changes_since(self.ctx.head_commit, project_root) if self.ctx.head_commit else []
        self._lookup_body_cache = {}
        self._lookup_summary_cache = {}
        self._lookup_status_cache = {}

        try:
            index = self._load_index()
            if " " in query or len(query) >= 4:
                candidates = self._rank_chunks_fts(index, query, max_chunks)
            else:
                candidates = self._rank_chunks(index, query)
            candidates = self._filter_ranked_chunks_by_source(candidates, source_kind=source_kind, source_root=source_root)
            injectables, suppressed_prefilter = self._apply_injection_policy(
                candidates,
                query=query,
                inject_policy=inject_policy,
                workspace_mode=workspace_mode,
            )
            selected, trace, extras = self._select_with_budget(
                injectables,
                max_chunks=max_chunks,
                detail_level=detail_level,
                expand_chunk_ids=expand_chunk_ids or [],
            )
            leaf_trace = self._build_leaf_trace(selected, query, detail_level, expand_chunk_ids or [])
            trace["leaf_trace"] = leaf_trace
            suppressed_budget = self._budget_suppressed(trace, extras)
            suppressed_selected = suppressed_prefilter + suppressed_budget
            suggested_next_action = self._suggest_lookup_next_action(selected, extras, detail_level)
            trace["suggested_next_action"] = suggested_next_action
            trace["selected_injected"] = len(selected)
            trace["selected_suppressed"] = len(suppressed_selected)
            if suppressed_selected:
                trace["suppressed_results"] = suppressed_selected
            if track_access:
                for _, chunk, _ in selected:
                    self._touch_chunk(index, chunk.id)
                self._save_index(index)
            lookup_hit = {
                "matched_chunks": len(selected),
                "top_chunk_id": selected[0][1].id if selected else None,
                "top_status": selected[0][2] if selected else None,
            }
            user_trace = self._build_user_lookup_trace(query, selected, extras, detail_level)
            debug_trace = trace
            leaf_hits = self._leaf_hits_for_query(
                query,
                chunk_ids=[chunk.id for _, chunk, _ in selected],
                limit=max_chunks * 5,
                source_kind=source_kind,
                source_root=source_root,
            )
            performance = self._performance_guardrails(
                operation="lookup",
                started_at=started_at,
                index=index,
                result_count=len(selected),
                requested_limit=max_chunks,
            )
            lookup_budget = self._lookup_context_budget(
                selected=selected,
                output_chars=0,
                suppressed_selected=suppressed_selected,
            )
            if output_format == "json":
                payload = {
                    "query": query,
                    "inject_policy": inject_policy,
                    "workspace_mode": workspace_mode,
                    "source_filter": self._source_filter_payload(source_kind, source_root),
                    "trace": debug_trace,
                    "user_trace": user_trace,
                    "debug_trace": debug_trace,
                    "detail_level": detail_level,
                    "feedback_level": feedback_level,
                    "suggested_next_action": suggested_next_action,
                    "lookup_hit": lookup_hit,
                    "results": [
                        {
                            "id": chunk.id,
                            "path": chunk.path,
                            "files": chunk.files,
                            "dirs": chunk.dirs,
                            "tags": chunk.tags,
                            "status": status,
                            "freshness_status": status,
                            "score": score,
                            "injectable": True,
                            "suppressed_by": None,
                            "summary": self._chunk_summary(chunk),
                            "reason": self._chunk_reason(chunk, query, status),
                            "source_scopes": self._chunk_source_scopes(chunk),
                            "citation_uri": self._chunk_citation_uri(chunk.id),
                            **self._chunk_dirty_metadata(chunk),
                            "expanded": detail_level >= 2 or chunk.id in (expand_chunk_ids or []),
                            "sections": leaf_trace.get(chunk.id, []),
                            "leaf_hits": [hit for hit in leaf_hits if hit.get("chunk_id") == chunk.id],
                            **(
                                {"body": self._read_chunk_body(chunk)}
                                if detail_level >= 3 or chunk.id in (expand_chunk_ids or [])
                                else {}
                            ),
                            **(
                                {"excerpt": self._chunk_excerpt(chunk)}
                                if detail_level >= 2 and detail_level < 3 and chunk.id not in (expand_chunk_ids or [])
                                else {}
                            ),
                        }
                        for score, chunk, status in selected
                    ],
                    "leaf_hits": leaf_hits,
                    "experience_hints": self._read_plan_experience_sections(leaf_hits),
                    "context_budget": lookup_budget,
                    "more_candidates": extras,
                    "suppressed_results": [self._suppressed_lookup_entry(item) for item in suppressed_selected],
                    "performance": performance,
                }
                output_text = json.dumps(payload, indent=2, ensure_ascii=False) + "\n"
                payload["context_budget"] = self._lookup_context_budget(
                    selected=selected,
                    output_chars=len(output_text),
                    suppressed_selected=suppressed_selected,
                )
                output_text = json.dumps(payload, indent=2, ensure_ascii=False) + "\n"
                if session_id:
                    self.record_session_event(
                        session_id,
                        "lookup",
                        self._lookup_event_payload(
                            query=query,
                            max_chunks=max_chunks,
                            detail_level=detail_level,
                            feedback_level=feedback_level,
                            selected=selected,
                            extras=extras,
                            suppressed_selected=suppressed_selected,
                            inject_policy=inject_policy,
                            workspace_mode=workspace_mode,
                            source_kind=source_kind,
                            source_root=source_root,
                            output_format=output_format,
                            output_chars=len(output_text),
                        ),
                    )
                return output_text
            blocks = []
            if feedback_level != "off":
                summary_lines = [
                    "## Summary",
                    f"- matched_chunks: {lookup_hit['matched_chunks']}",
                    f"- suggested_next_action: {suggested_next_action}",
                ]
                if performance["warnings"]:
                    summary_lines.append(f"- performance_warnings: {', '.join(performance['warnings'])}")
                if user_trace.get("reason"):
                    summary_lines.append(f"- reason: {user_trace['reason']}")
                blocks.append("\n".join(summary_lines) + "\n")
            if feedback_level == "verbose" and trace:
                blocks.append(f"## Trace\n{json.dumps(trace, ensure_ascii=False, indent=2)}\n")
            for score, chunk, status in selected:
                reason = self._chunk_reason(chunk, query, status)
                sections = leaf_trace.get(chunk.id, [])
                dirty_lines = self._render_chunk_dirty_lookup_lines(chunk)
                excerpt_part = ""
                body_part = ""
                if detail_level >= 2:
                    rendered = []
                    for section in sections:
                        rendered.append(f"### {section['title']}\n{self._render_leaf_excerpt(section)}")
                    excerpt_part = "\n\n".join(rendered).strip()
                    if excerpt_part:
                        excerpt_part += "\n\n"
                if detail_level >= 3 or chunk.id in (expand_chunk_ids or []):
                    rendered_body = []
                    for section in sections:
                        rendered_body.append(f"### {section['title']}\n{self._render_leaf_body(section)}")
                    body_part = "\n\n".join(rendered_body).strip()
                blocks.append(
                    f"## {chunk.id} [{status}] score={score:.2f}\n"
                    f"- files: {', '.join(chunk.files)}\n"
                    f"- tags: {', '.join(chunk.tags)}\n"
                    f"- accessed: {chunk.access_count}\n\n"
                    f"- why: {reason}\n"
                    f"{dirty_lines}"
                    f"{excerpt_part}"
                    f"{body_part}\n"
                )
            if extras:
                blocks.append(
                    "## More candidates\n"
                    + "\n".join(
                        f"- {item['id']} [{item['status']}] score={item['score']:.2f} reason={item['reason']}"
                        for item in extras
                    )
                    + "\n"
                )
            if suppressed_selected:
                counts: dict[str, int] = {}
                for item in suppressed_selected:
                    counts[item["status"]] = counts.get(item["status"], 0) + 1
                counts_text = ", ".join(f"{status}={count}" for status, count in sorted(counts.items()))
                blocks.append(
                    f"## Suppressed matches\n- {len(suppressed_selected)} matches suppressed under policy `{inject_policy}`: {counts_text}\n"
                )
            if session_id:
                output_text = "\n".join(blocks).strip() + "\n"
                self.record_session_event(
                    session_id,
                    "lookup",
                    self._lookup_event_payload(
                        query=query,
                        max_chunks=max_chunks,
                        detail_level=detail_level,
                        feedback_level=feedback_level,
                        selected=selected,
                        extras=extras,
                        suppressed_selected=suppressed_selected,
                        inject_policy=inject_policy,
                        workspace_mode=workspace_mode,
                        source_kind=source_kind,
                        source_root=source_root,
                        output_format=output_format,
                        output_chars=len(output_text),
                    ),
                )
        finally:
            self._git_dirty_cache = None
            self._git_changed_cache = None
            self._lookup_body_cache = None
            self._lookup_summary_cache = None
            self._lookup_status_cache = None
        return "\n".join(blocks).strip() + "\n"

    def search(
        self,
        query: str,
        max_chunks: int = 10,
        *,
        inject_policy: str = "fresh_warm_only",
        workspace_mode: str = "default",
        output_format: str = "json",
        source_kind: str | None = None,
        source_root: str | None = None,
    ) -> str:
        """Return a compact, citation-friendly index of matching chunks."""
        started_at = time.perf_counter()
        payload = json.loads(
            self.lookup(
                query,
                max_chunks=max_chunks,
                output_format="json",
                detail_level=1,
                feedback_level="quiet",
                inject_policy=inject_policy,
                workspace_mode=workspace_mode,
                source_kind=source_kind,
                source_root=source_root,
            )
        )
        results = [
            self._chunk_search_entry(
                item,
                injectable=True,
                suppressed_by=None,
            )
            for item in payload.get("results", [])
        ]
        suppressed = [
            self._chunk_search_entry(
                item,
                injectable=False,
                suppressed_by=item.get("suppressed_by"),
            )
            for item in payload.get("suppressed_results", [])
        ]
        response = {
            "query": query,
            "results": results,
            "suppressed_results": suppressed,
            "leaf_hits": self._leaf_hits_for_query(
                query,
                chunk_ids=[item["id"] for item in results],
                limit=max_chunks * 5,
                source_kind=source_kind,
                source_root=source_root,
            ),
            "suggested_next_action": payload.get("suggested_next_action"),
            "lookup_hit": payload.get("lookup_hit"),
            "source_filter": self._source_filter_payload(source_kind, source_root),
            "performance": self._performance_guardrails(
                operation="search",
                started_at=started_at,
                index=self._load_index(),
                result_count=len(results),
                requested_limit=max_chunks,
            ),
        }
        if output_format == "json":
            return json.dumps(response, indent=2, ensure_ascii=False) + "\n"
        lines = [f"# Search results for: {query}"]
        for item in results:
            lines.append(
                f"- {item['id']} [{item['freshness_status']}] score={item['score']:.2f} "
                f"files={', '.join(item['files'])} citation={item['citation_uri']}"
            )
        if suppressed:
            lines.append(f"\nSuppressed: {len(suppressed)}")
        return "\n".join(lines) + "\n"

    def timeline(
        self,
        *,
        chunk_id: str | None = None,
        query: str | None = None,
        limit: int = 10,
        output_format: str = "json",
    ) -> str:
        """Return chronological context around a chunk id or query."""
        index = self._load_index()
        selected_ids: set[str] = set()
        if chunk_id:
            if chunk_id not in index.chunks:
                raise KeyError(chunk_id)
            selected_ids.add(chunk_id)
            base = index.chunks[chunk_id]
            for cid, chunk in index.chunks.items():
                if cid == chunk_id:
                    continue
                if set(base.files) & set(chunk.files) or set(base.tags) & set(chunk.tags):
                    selected_ids.add(cid)
        elif query:
            payload = json.loads(
                self.search(
                    query,
                    max_chunks=limit,
                    inject_policy="include_stale",
                    output_format="json",
                )
            )
            selected_ids.update(item["id"] for item in payload.get("results", []))
        else:
            selected_ids.update(index.chunks.keys())

        events: list[dict[str, Any]] = []
        for cid in selected_ids:
            chunk = index.chunks.get(cid)
            if not chunk:
                continue
            events.append(
                {
                    "type": "chunk",
                    "id": chunk.id,
                    "ts": chunk.created_at or chunk.updated_at,
                    "summary": self._chunk_summary(chunk),
                    "files": chunk.files,
                    "tags": chunk.tags,
                    "freshness_status": self._freshness_status(chunk),
                    "citation_uri": self._chunk_citation_uri(chunk.id),
                    "session_id": chunk.session_id,
                }
            )
        for session_path in sorted(self.sessions_dir.glob("*.json")):
            try:
                session = SessionRecord.from_dict(load_json(session_path))
            except Exception:
                continue
            if chunk_id and not any(event.get("session_id") == session.session_id for event in events):
                continue
            if query and not self._timeline_session_matches(session, query):
                continue
            events.append(
                {
                    "type": "session",
                    "id": session.session_id,
                    "ts": session.created_at or session.updated_at,
                    "summary": session.summary or session.task,
                    "files": sorted(set(session.files)),
                    "tags": session.tags,
                    "status": session.status,
                }
            )
        events.sort(key=lambda item: item.get("ts") or "")
        events = events[-limit:]
        response = {"chunk_id": chunk_id, "query": query, "events": events}
        if output_format == "json":
            return json.dumps(response, indent=2, ensure_ascii=False) + "\n"
        lines = ["# Timeline"]
        for event in events:
            lines.append(f"- {event.get('ts')}: {event['type']} {event['id']} - {event.get('summary', '')}")
        return "\n".join(lines) + "\n"

    def get_chunks(self, ids: list[str], *, output_format: str = "json") -> str:
        """Fetch full chunk details for the provided ids."""
        index = self._load_index()
        chunks: list[dict[str, Any]] = []
        missing: list[str] = []
        for chunk_id in ids:
            chunk = index.chunks.get(chunk_id)
            if not chunk:
                missing.append(chunk_id)
                continue
            status = self._freshness_status(chunk)
            relations = self.list_relations(chunk_id=chunk.id)
            chunks.append(
                {
                    "id": chunk.id,
                    "path": chunk.path,
                    "citation_uri": self._chunk_citation_uri(chunk.id),
                    "freshness_status": status,
                    "injectable": status in {"fresh", "warm"},
                    "suppressed_by": None if status in {"fresh", "warm"} else "freshness",
                    "frontmatter": chunk.to_dict(),
                    "leaves": [self._leaf_payload(leaf) for leaf in chunk.leaves],
                    "summary": self._chunk_summary(chunk),
                    "body": self._read_chunk_body(chunk),
                    "relations": relations,
                }
            )
        response = {"chunks": chunks, "missing": missing}
        if output_format == "json":
            return json.dumps(response, indent=2, ensure_ascii=False) + "\n"
        lines = ["# Chunks"]
        for chunk in chunks:
            lines.append(f"## {chunk['id']} [{chunk['freshness_status']}]\n{chunk['body']}")
        if missing:
            lines.append("Missing: " + ", ".join(missing))
        return "\n".join(lines).rstrip() + "\n"

    def graph_index(self, *, files: list[str] | None = None, language: str | None = None, output_format: str = "json") -> str:
        started_at = time.perf_counter()
        self.init()
        target_files = files or discover_graph_files(self.project_root, language=language)
        indexed = 0
        totals = {"symbols": 0, "imports": 0, "references": 0}
        skipped: list[str] = []
        for file in sorted(set(self._normalize_project_relpath(f) for f in target_files)):
            if not should_index_graph_path(file, language=language):
                skipped.append(file)
                continue
            path = self.project_root / file
            if not path.exists():
                skipped.append(file)
                continue
            facts = index_graph_file(self.project_root, file)
            result = self.sqlite.replace_graph_file(
                facts.file,
                file_hash=facts.file_hash,
                language=facts.language,
                symbols=facts.symbols,
                imports=facts.imports,
                references=facts.references,
            ) if self.sqlite else {"symbols": 0, "imports": 0, "references": 0}
            for key in totals:
                totals[key] += result.get(key, 0)
            indexed += 1
        run_id = f"graph-{uuid.uuid4()}"
        if self.sqlite:
            self.sqlite.record_graph_run(
                run_id,
                project_root=str(self.project_root),
                files_indexed=indexed,
                metadata={"skipped": skipped, "language": language, **totals},
            )
        payload = {
            "run_id": run_id,
            "files_indexed": indexed,
            "language": language,
            "skipped": skipped,
            **totals,
            "performance": self._performance_guardrails(
                operation="graph_index",
                started_at=started_at,
                result_count=indexed,
                requested_limit=len(target_files),
                scanned_files=len(target_files),
            ),
        }
        if output_format == "json":
            return json.dumps(payload, indent=2, ensure_ascii=False) + "\n"
        return "\n".join(f"{key}: {value}" for key, value in payload.items()) + "\n"

    def graph_symbols(self, query: str, *, limit: int = 20, language: str | None = None, output_format: str = "json") -> str:
        started_at = time.perf_counter()
        rows = self.sqlite.search_symbols(query, limit=limit, language=language) if self.sqlite else []
        results = [self._graph_symbol_entry(row) for row in rows]
        payload = {
            "query": query,
            "language": language,
            "results": results,
            "performance": self._performance_guardrails(
                operation="graph_symbols",
                started_at=started_at,
                result_count=len(results),
                requested_limit=limit,
            ),
        }
        if output_format == "json":
            return json.dumps(payload, indent=2, ensure_ascii=False) + "\n"
        return "\n".join(f"- {item['qualname']} {item['citation_uri']}" for item in results) + "\n"

    def graph_impact(self, query: str, *, limit: int = 20, language: str | None = None, output_format: str = "json") -> str:
        started_at = time.perf_counter()
        rows = self.sqlite.impact_files(query, limit=limit, language=language) if self.sqlite else []
        payload = {
            "query": query,
            "language": language,
            "impact_files": rows,
            "performance": self._performance_guardrails(
                operation="graph_impact",
                started_at=started_at,
                result_count=len(rows),
                requested_limit=limit,
            ),
        }
        if output_format == "json":
            return json.dumps(payload, indent=2, ensure_ascii=False) + "\n"
        return "\n".join(f"- {item['file']}" for item in rows) + "\n"

    def _auto_write_graph_evidence(self, files: list[str]) -> dict[str, Any]:
        """Index and collect graph facts for exactly the files auto-write saw.

        Auto-write is intentionally passive: it never scans directories here.
        Broken or unparseable files degrade to empty evidence and do not block
        memory capture.
        """
        stats = {
            "graph_files_indexed": 0,
            "graph_symbols_attached": 0,
            "graph_imports_attached": 0,
            "graph_references_attached": 0,
        }
        evidence: dict[str, Any] = {"facts": {}, "errors": [], **stats}
        if not self.sqlite:
            return evidence
        target_files: list[str] = []
        for file in sorted(set(self._normalize_project_relpath(f) for f in files)):
            if not should_index_graph_path(file):
                continue
            path = self.project_root / file
            if not path.is_file():
                continue
            target_files.append(file)
            try:
                facts = index_graph_file(self.project_root, file)
                self.sqlite.replace_graph_file(
                    facts.file,
                    file_hash=facts.file_hash,
                    language=facts.language,
                    symbols=facts.symbols,
                    imports=facts.imports,
                    references=facts.references,
                )
                stats["graph_files_indexed"] += 1
            except Exception as exc:
                evidence["errors"].append({"file": file, "error": type(exc).__name__})
        if target_files:
            facts_by_file = self.sqlite.graph_facts_for_files(target_files, limit_per_kind=GRAPH_LEAF_EVIDENCE_LIMIT)
            evidence["facts"] = facts_by_file
            stats["graph_symbols_attached"] = sum(len(facts.get("symbols", [])) for facts in facts_by_file.values())
            stats["graph_imports_attached"] = sum(len(facts.get("imports", [])) for facts in facts_by_file.values())
            stats["graph_references_attached"] = sum(len(facts.get("references", [])) for facts in facts_by_file.values())
        evidence.update(stats)
        return evidence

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

    def maintenance(
        self,
        *,
        apply: bool = False,
        prune_sessions: bool = False,
        max_session_age_seconds: int = 86400,
        missing_only: bool = True,
    ) -> dict[str, Any]:
        index = self._load_index()
        status_counts: dict[str, int] = {}
        missing_chunks: list[str] = []
        dirty_chunks: list[dict[str, str]] = []
        for chunk in index.chunks.values():
            status = self._freshness_status(chunk)
            status_counts[status] = status_counts.get(status, 0) + 1
            if status == "missing":
                missing_chunks.append(chunk.id)
            elif status in {"dirty_files", "dirty_dirs", "cross_branch", "invalidated"}:
                dirty_chunks.append({"id": chunk.id, "status": status})

        actions: list[dict[str, Any]] = []
        if apply and missing_chunks:
            for chunk_id in missing_chunks:
                index.chunks.pop(chunk_id, None)
            self._rebuild_indexes(index)
            self._save_index(index)
            self._sync_sqlite_from_index(index)
            actions.append({"action": "remove_missing_chunks", "count": len(missing_chunks), "chunks": missing_chunks})
        session_counts = self._session_counts()
        sessions_pruned = 0
        if apply and prune_sessions:
            sessions_pruned = self._cleanup_old_sessions(max_age_seconds=max_session_age_seconds)
            actions.append({"action": "prune_old_sessions", "count": sessions_pruned, "max_age_seconds": max_session_age_seconds})
            session_counts = self._session_counts()

        recommendations: list[str] = []
        if missing_chunks and not apply:
            recommendations.append("Run maintenance with apply=true to remove missing chunk records from the index.")
        if dirty_chunks:
            recommendations.append("Review dirty chunks before invalidating; they may still be useful but should not be injected by default.")
        if session_counts["ended"] > 0 and not prune_sessions:
            recommendations.append("Pass prune_sessions=true with apply=true to prune old ended session files when desired.")
        if not recommendations:
            recommendations.append("Cache health looks clean.")

        payload = {
            "project": str(self.project_root),
            "apply": apply,
            "prune_sessions": prune_sessions,
            "max_session_age_seconds": max_session_age_seconds,
            "missing_only": missing_only,
            "status_counts": status_counts,
            "missing_chunks": missing_chunks,
            "dirty_chunks": dirty_chunks[:20],
            "session_counts": session_counts,
            "sessions_pruned": sessions_pruned,
            "actions": actions,
            "recommendations": recommendations,
        }
        self._record_ledger(
            action="maintenance",
            status="applied" if apply else "previewed",
            summary="Cache maintenance apply" if apply else "Cache maintenance preview",
            metadata={
                "missing_chunks": len(missing_chunks),
                "dirty_chunks": len(dirty_chunks),
                "sessions_pruned": sessions_pruned,
                "actions": [item.get("action") for item in actions],
                "prune_sessions": prune_sessions,
            },
        )
        return payload

    def _session_counts(self) -> dict[str, int]:
        counts = {"total": 0, "active": 0, "ended": 0, "other": 0}
        for session_path in self.sessions_dir.glob("*.json"):
            try:
                status = load_json(session_path).get("status")
            except Exception:
                continue
            counts["total"] += 1
            if status in {"active", "ended"}:
                counts[status] += 1
            else:
                counts["other"] += 1
        return counts

    def _cleanup_old_sessions(self, max_age_seconds: int = 86400) -> int:
        """Remove session files older than max_age_seconds."""
        import time as _time
        cutoff = _time.time() - max_age_seconds
        removed = 0
        for session_path in self.sessions_dir.glob("*.json"):
            try:
                mtime = session_path.stat().st_mtime
                status = load_json(session_path).get("status")
                if status == "ended" and mtime < cutoff:
                    session_path.unlink()
                    removed += 1
            except (OSError, json.JSONDecodeError):
                pass
        return removed

    def _record_ledger(
        self,
        *,
        action: str,
        status: str,
        summary: str,
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        self.init()
        entry = {
            "id": str(uuid.uuid4()),
            "ts": _now(),
            "project": str(self.project_root),
            "action": action,
            "status": status,
            "summary": sanitize_summary(summary, max_chars=240),
            "metadata": self._sanitize_ledger_metadata(metadata or {}),
        }
        with file_lock(self.lock_path):
            self.ledger_path.parent.mkdir(parents=True, exist_ok=True)
            with self.ledger_path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(entry, ensure_ascii=False, sort_keys=True) + "\n")
        return entry

    def _sanitize_ledger_metadata(self, value: Any) -> Any:
        if isinstance(value, dict):
            cleaned: dict[str, Any] = {}
            for key, item in value.items():
                key_text = str(key)
                if any(token in key_text.lower() for token in ("token", "secret", "password", "credential", "api_key")):
                    cleaned[key_text] = "[REDACTED]"
                else:
                    cleaned[key_text] = self._sanitize_ledger_metadata(item)
            return cleaned
        if isinstance(value, list):
            return [self._sanitize_ledger_metadata(item) for item in value[:50]]
        if isinstance(value, tuple):
            return [self._sanitize_ledger_metadata(item) for item in list(value)[:50]]
        if isinstance(value, str):
            if is_sensitive_path(value):
                return "[SENSITIVE_PATH]"
            return sanitize_summary(value, max_chars=240)
        return value

    def ledger(self, *, limit: int = 50, output_format: str = "json") -> Any:
        entries: list[dict[str, Any]] = []
        if self.ledger_path.exists():
            try:
                lines = self.ledger_path.read_text(encoding="utf-8").splitlines()
            except OSError:
                lines = []
            for line in lines[-max(1, limit):]:
                try:
                    payload = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if isinstance(payload, dict):
                    entries.append(payload)
        payload = {
            "project": str(self.project_root),
            "limit": limit,
            "entries": entries,
            "count": len(entries),
        }
        if output_format == "dict":
            return payload
        if output_format == "json":
            return json.dumps(payload, indent=2, ensure_ascii=False) + "\n"
        lines = [
            f"project: {payload['project']}",
            f"count: {payload['count']}",
            "entries:",
        ]
        for entry in entries:
            lines.append(f"- {entry.get('ts')} {entry.get('action')} {entry.get('status')}: {entry.get('summary')}")
        return "\n".join(lines) + "\n"

    def _performance_guardrails(
        self,
        *,
        operation: str,
        started_at: float,
        index: IndexData | None = None,
        result_count: int | None = None,
        requested_limit: int | None = None,
        scanned_files: int | None = None,
    ) -> dict[str, Any]:
        elapsed_ms = round((time.perf_counter() - started_at) * 1000, 3)
        chunk_count = len(index.chunks) if index else None
        leaf_count = sum(len(chunk.leaves) for chunk in index.chunks.values()) if index else None
        warnings: list[str] = []
        next_actions: list[str] = []
        if elapsed_ms >= self.PERFORMANCE_SLOW_QUERY_MS:
            warnings.append("slow_operation")
            next_actions.append("narrow_query_or_source_filter")
        if chunk_count is not None and chunk_count >= self.PERFORMANCE_LARGE_CHUNK_THRESHOLD:
            warnings.append("large_chunk_set")
            next_actions.append("use_source_kind_source_root_or_more_specific_query")
        if leaf_count is not None and leaf_count >= self.PERFORMANCE_LARGE_LEAF_THRESHOLD:
            warnings.append("large_leaf_set")
            next_actions.append("use_search_before_detail_lookup")
        if scanned_files is not None and scanned_files >= self.PERFORMANCE_GRAPH_FILE_THRESHOLD:
            warnings.append("large_graph_file_set")
            next_actions.append("index_specific_files_or_language")
        return {
            "operation": operation,
            "elapsed_ms": elapsed_ms,
            "chunk_count": chunk_count,
            "leaf_count": leaf_count,
            "result_count": result_count,
            "requested_limit": requested_limit,
            "scanned_files": scanned_files,
            "warnings": warnings,
            "next_actions": sorted(set(next_actions)),
        }

    def stats(self, output_format: str = "text") -> str:
        index = self._load_index()
        chunks = list(index.chunks.values())
        freshness: dict[str, int] = {}
        total_accesses = 0
        invalidated = 0
        hit_count = 0
        skip_reasons: dict[str, int] = {}
        write_success = 0
        auto_captured = 0
        source_counts: dict[str, int] = {}
        hot_chunks = []
        for chunk in chunks:
            status = self._freshness_status(chunk)
            freshness[status] = freshness.get(status, 0) + 1
            total_accesses += chunk.access_count
            if chunk.invalidated:
                invalidated += 1
            if chunk.access_count > 0:
                hit_count += 1
            hot_chunks.append(
                {
                    "id": chunk.id,
                    "access_count": chunk.access_count,
                    "last_accessed_at": chunk.last_accessed_at,
                    "tags": chunk.tags,
                    "status": status,
                }
            )
            source_counts[chunk.source] = source_counts.get(chunk.source, 0) + 1
            if chunk.source in {"claude-hook", "hook-derived", "event-derived"}:
                auto_captured += 1
        for session_path in self.sessions_dir.glob("*.json"):
            try:
                session = SessionRecord.from_dict(load_json(session_path))
            except Exception:
                continue
            if session.write_result and isinstance(session.write_result, dict):
                decision = session.write_result.get("decision")
                if decision in {"written", "updated"}:
                    write_success += 1
                elif decision == "skipped":
                    reason = session.write_result.get("reason", "unknown")
                    skip_reasons[reason] = skip_reasons.get(reason, 0) + 1
        hot_chunks.sort(key=lambda item: item["access_count"], reverse=True)
        payload = {
            "project": str(self.project_root),
            "chunks": len(chunks),
            "total_accesses": total_accesses,
            "hit_rate": 0.0 if not chunks else hit_count / len(chunks),
            "auto_write_success_rate": 0.0 if not chunks else write_success / max(1, len(list(self.sessions_dir.glob('*.json')))),
            "skip_reason_counts": skip_reasons,
            "estimated_saved_tokens_total": self._estimated_saved_tokens_total(),
            "freshness": freshness,
            "invalidated": invalidated,
            "auto_captured_chunks": auto_captured,
            "source_counts": source_counts,
            "hot_chunks": hot_chunks[:5],
        }
        observability = self._observability_report(index=index)
        effectiveness = self._effectiveness_report(index=index, observability=observability)
        payload["observability_summary"] = {
            "auto_read_hit_rate": observability["auto_read"]["hit_rate"],
            "auto_write_success_rate": observability["auto_write"]["success_rate"],
            "leaf_graph_evidence_coverage": observability["leaf_quality"]["graph_evidence_coverage"],
            "graph_stale_files": observability["graph_health"]["stale_files"],
            "graph_missing_files": observability["graph_health"]["missing_files"],
            "desktop_health_judgment": observability["session_health"].get("desktop_health_judgment"),
            "desktop_workflow_ready": observability["session_health"].get("desktop_workflow_ready"),
            "reference_source_roots": observability["source_summary"].get("reference_source_roots"),
            "top_warnings": observability["top_warnings"],
        }
        payload["effectiveness_summary"] = effectiveness["summary"]
        if output_format == "json":
            return json.dumps(payload, indent=2, ensure_ascii=False) + "\n"
        lines = [
            f"project: {payload['project']}",
            f"chunks: {payload['chunks']}",
            f"total_accesses: {payload['total_accesses']}",
            f"hit_rate: {payload['hit_rate']:.3f}",
            f"auto_write_success_rate: {payload['auto_write_success_rate']:.3f}",
            f"auto_captured_chunks: {payload['auto_captured_chunks']}",
            f"estimated_saved_tokens_total: {payload['estimated_saved_tokens_total']}",
            f"invalidated: {payload['invalidated']}",
            f"freshness: {json.dumps(freshness, ensure_ascii=False, sort_keys=True)}",
            f"source_counts: {json.dumps(source_counts, ensure_ascii=False, sort_keys=True)}",
            f"observability_summary: {json.dumps(payload['observability_summary'], ensure_ascii=False, sort_keys=True)}",
            f"effectiveness_summary: {json.dumps(payload['effectiveness_summary'], ensure_ascii=False, sort_keys=True)}",
            "hot_chunks:",
        ]
        for chunk in hot_chunks[:5]:
            lines.append(f"- {chunk['id']} access_count={chunk['access_count']} status={chunk['status']}")
        return "\n".join(lines) + "\n"

    def report(
        self,
        output_format: str = "markdown",
        deepseek_api_key: str | None = None,
        deepseek_model: str = "deepseek-v4-flash",
        deepseek_base_url: str = "https://api.deepseek.com",
        deepseek_timeout: float = 30.0,
    ) -> str:
        started_at = time.perf_counter()
        index = self._load_index()
        chunks = list(index.chunks.values())
        status_counts: dict[str, int] = {}
        duplicates: dict[str, list[str]] = {}
        missing_chunks: list[str] = []
        dirty_chunks: list[dict[str, str]] = []
        hot_chunks: list[dict[str, Any]] = []
        for chunk in chunks:
            status = self._freshness_status(chunk)
            status_counts[status] = status_counts.get(status, 0) + 1
            duplicates.setdefault(self._signature(chunk.files), []).append(chunk.id)
            hot_chunks.append(
                {
                    "id": chunk.id,
                    "status": status,
                    "access_count": chunk.access_count,
                    "tags": chunk.tags,
                }
            )
            if status == "missing":
                missing_chunks.append(chunk.id)
            if status in {"dirty_files", "dirty_dirs", "cross_branch", "invalidated"}:
                dirty_chunks.append({"id": chunk.id, "status": status})

        hot_chunks.sort(key=lambda item: item["access_count"], reverse=True)
        duplicate_groups = [sorted(ids) for ids in duplicates.values() if len(ids) > 1]
        auto_captured_chunks = [chunk.id for chunk in chunks if chunk.source in {"claude-hook", "hook-derived", "event-derived"}]
        source_counts: dict[str, int] = {}
        quality_counts: dict[str, int] = {}
        for chunk in chunks:
            source_counts[chunk.source] = source_counts.get(chunk.source, 0) + 1
            quality = (chunk.metadata or {}).get("quality_rank")
            if isinstance(quality, str) and quality:
                quality_counts[quality] = quality_counts.get(quality, 0) + 1

        sample = self._select_benchmark_chunk(chunks)
        sample_report = self._benchmark_sample(sample) if sample else None
        deepseek_report = None
        if sample_report and deepseek_api_key:
            deepseek_report = self._deepseek_benchmark(
                sample_report,
                api_key=deepseek_api_key,
                model=deepseek_model,
                base_url=deepseek_base_url,
                timeout=deepseek_timeout,
            )

        payload = {
            "project": str(self.project_root),
            "chunks": len(chunks),
            "status_counts": status_counts,
            "hit_rate": 0.0 if not chunks else sum(1 for c in chunks if c.access_count > 0) / len(chunks),
            "auto_write_success_rate": self._auto_write_success_rate(),
            "skip_reason_counts": self._skip_reason_counts(),
            "estimated_saved_tokens_total": self._estimated_saved_tokens_total(),
            "auto_captured_chunks": len(auto_captured_chunks),
            "source_counts": source_counts,
            "quality_counts": quality_counts,
            "hot_chunks": hot_chunks[:5],
            "duplicate_groups": duplicate_groups,
            "duplicate_group_count": len(duplicate_groups),
            "duplicate_suppression_winners": self._duplicate_group_winners(duplicate_groups, index),
            "missing_chunks": missing_chunks,
            "dirty_chunks": dirty_chunks[:10],
            "benchmark": sample_report,
            "deepseek": deepseek_report,
            "sessions": self._session_report(),
        }
        payload["observability"] = self._observability_report(
            index=index,
            duplicate_groups=duplicate_groups,
            relation_candidate_count=len(self.relations.scan_candidates(self, max_insert=50, apply=False)),
        )
        payload["effectiveness"] = self._effectiveness_report(index=index, observability=payload["observability"])
        payload["ledger"] = self.ledger(limit=20, output_format="dict")
        payload["performance_guardrails"] = self._performance_guardrails(
            operation="report",
            started_at=started_at,
            index=index,
            result_count=len(chunks),
        )

        if output_format == "json":
            return json.dumps(payload, indent=2, ensure_ascii=False) + "\n"

        lines = [
            f"project: {payload['project']}",
            f"chunks: {payload['chunks']}",
            f"status_counts: {json.dumps(status_counts, ensure_ascii=False, sort_keys=True)}",
            f"hit_rate: {payload['hit_rate']:.3f}",
            f"auto_write_success_rate: {payload['auto_write_success_rate']:.3f}",
            f"auto_captured_chunks: {payload['auto_captured_chunks']}",
            f"skip_reason_counts: {json.dumps(payload['skip_reason_counts'], ensure_ascii=False, sort_keys=True)}",
            f"source_counts: {json.dumps(payload['source_counts'], ensure_ascii=False, sort_keys=True)}",
            f"quality_counts: {json.dumps(payload['quality_counts'], ensure_ascii=False, sort_keys=True)}",
            f"duplicate_group_count: {payload['duplicate_group_count']}",
            f"estimated_saved_tokens_total: {payload['estimated_saved_tokens_total']}",
            f"observability: {json.dumps(payload['observability']['summary'], ensure_ascii=False, sort_keys=True)}",
            f"effectiveness: {json.dumps(payload['effectiveness']['summary'], ensure_ascii=False, sort_keys=True)}",
        ]
        if sample_report:
            lines.extend(
                [
                    "benchmark:",
                    f"- chunk: {sample_report['chunk_id']}",
                    f"- source_chars: {sample_report['source_chars']}",
                    f"- lookup_chars: {sample_report['lookup_chars']}",
                    f"- estimated_source_tokens: {sample_report['estimated_source_tokens']}",
                    f"- estimated_lookup_tokens: {sample_report['estimated_lookup_tokens']}",
                    f"- estimated_saved_tokens: {sample_report['estimated_saved_tokens']}",
                    f"- estimated_savings_percent: {sample_report['estimated_savings_percent']:.1f}%",
                ]
            )
        else:
            lines.append("benchmark: none")
        if deepseek_report:
            lines.extend(
                [
                    "deepseek:",
                    f"- baseline_prompt_tokens: {deepseek_report['baseline_prompt_tokens']}",
                    f"- cached_prompt_tokens: {deepseek_report['cached_prompt_tokens']}",
                    f"- saved_prompt_tokens: {deepseek_report['saved_prompt_tokens']}",
                    f"- savings_percent: {deepseek_report['savings_percent']:.1f}%",
                    f"- model: {deepseek_report['model']}",
                ]
            )
        if duplicate_groups:
            lines.append(f"duplicate_groups: {duplicate_groups}")
        if missing_chunks:
            lines.append(f"missing_chunks: {missing_chunks}")
        if dirty_chunks:
            lines.append(f"dirty_chunks: {dirty_chunks}")
        lines.append(f"sessions: {json.dumps(payload['sessions'], ensure_ascii=False)}")
        return "\n".join(lines) + "\n"

    def _observability_report(
        self,
        *,
        index: IndexData | None = None,
        duplicate_groups: list[list[str]] | None = None,
        relation_candidate_count: int | None = None,
    ) -> dict[str, Any]:
        index = index or self._load_index()
        sessions = self._load_all_sessions()
        auto_read = self._observability_auto_read(sessions)
        auto_write = self._observability_auto_write(sessions)
        leaf_quality = self._observability_leaf_quality(index)
        source_summary = self._observability_source_summary(index)
        graph_health = self._observability_graph_health(index, sessions)
        duplicate_groups = duplicate_groups if duplicate_groups is not None else self._observability_duplicate_groups(index)
        relation_stats = self.conflict_stats()
        if relation_candidate_count is None:
            relation_candidate_count = len(self.relations.scan_candidates(self, max_insert=50, apply=False))
        relations_quality = {
            "duplicate_group_count": len(duplicate_groups),
            "duplicate_groups": duplicate_groups[:10],
            "candidate_count": relation_candidate_count,
            "relation_stats": relation_stats,
        }
        session_health = self._observability_session_health(sessions)
        top_warnings = self._observability_warnings(
            auto_read=auto_read,
            auto_write=auto_write,
            leaf_quality=leaf_quality,
            graph_health=graph_health,
            relations_quality=relations_quality,
            session_health=session_health,
        )
        quality_actions = self._build_quality_actions(
            index=index,
            graph_health=graph_health,
            leaf_quality=leaf_quality,
            relation_candidates=self.relations.scan_candidates(self, max_insert=50, apply=False),
            sessions=sessions,
            max_actions=50,
        )
        return {
            "summary": {
                "auto_read_hit_rate": auto_read["hit_rate"],
                "auto_write_success_rate": auto_write["success_rate"],
                "leaf_graph_evidence_coverage": leaf_quality["graph_evidence_coverage"],
                "graph_stale_files": graph_health["stale_files"],
                "graph_missing_files": graph_health["missing_files"],
                "desktop_health_judgment": session_health.get("desktop_health_judgment"),
                "desktop_workflow_ready": session_health.get("desktop_workflow_ready"),
                "reference_source_roots": source_summary["reference_source_roots"],
                "warnings": len(top_warnings),
            },
            "quality_actions_summary": self._quality_actions_summary(quality_actions),
            "auto_read": auto_read,
            "auto_write": auto_write,
            "leaf_quality": leaf_quality,
            "source_summary": source_summary,
            "graph_health": graph_health,
            "relations_quality": relations_quality,
            "session_health": session_health,
            "top_warnings": top_warnings,
        }

    def _observability_source_summary(self, index: IndexData) -> dict[str, Any]:
        sources: dict[tuple[str, str], dict[str, Any]] = {}
        for chunk in index.chunks.values():
            scopes = self._chunk_source_scopes(chunk)
            for scope in scopes:
                key = (scope["source_kind"], scope["source_root"])
                summary = sources.setdefault(
                    key,
                    {
                        "source_kind": scope["source_kind"],
                        "source_root": scope["source_root"],
                        "chunks": 0,
                        "leaves": 0,
                        "files": set(),
                    },
                )
                summary["chunks"] += 1
                summary["files"].update(chunk.files)
            for leaf in chunk.leaves:
                key = (leaf.source_kind or "workspace", leaf.source_root or ".")
                summary = sources.setdefault(
                    key,
                    {
                        "source_kind": key[0],
                        "source_root": key[1],
                        "chunks": 0,
                        "leaves": 0,
                        "files": set(),
                    },
                )
                summary["leaves"] += 1
                summary["files"].update(leaf.files)
        source_roots: list[dict[str, Any]] = []
        for item in sources.values():
            files = sorted(str(file) for file in item["files"] if file)
            source_roots.append(
                {
                    "source_kind": item["source_kind"],
                    "source_root": item["source_root"],
                    "chunks": item["chunks"],
                    "leaves": item["leaves"],
                    "files": files[:10],
                    "file_count": len(files),
                }
            )
        source_roots.sort(key=lambda item: (item["source_kind"], item["source_root"]))
        return {
            "source_roots": source_roots,
            "reference_sources": [item for item in source_roots if item["source_kind"] == "reference"],
            "reference_source_roots": len([item for item in source_roots if item["source_kind"] == "reference"]),
            "workspace_source_roots": len([item for item in source_roots if item["source_kind"] == "workspace"]),
        }

    def _effectiveness_report(
        self,
        *,
        index: IndexData | None = None,
        sessions: list[SessionRecord] | None = None,
        observability: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        index = index or self._load_index()
        sessions = sessions or self._load_all_sessions()
        observability = observability or self._observability_report(index=index)
        read_plan = self._effectiveness_read_plan(sessions)
        repeat_reads = self._effectiveness_repeat_reads(sessions)
        saved_tokens = self._effectiveness_saved_tokens(sessions)
        context_budget = self._effectiveness_context_budget(sessions, observability=observability)
        auto_write = observability.get("auto_write", {})
        health = self._effectiveness_health(
            observability=observability,
            read_plan=read_plan,
            repeat_reads=repeat_reads,
            saved_tokens=saved_tokens,
            chunks=len(index.chunks),
        )
        return {
            "summary": {
                "cache_trust": health["judgment"],
                "read_plan_recommendation_rate": read_plan["recommendation_rate"],
                "read_plan_observed_adoption_rate": read_plan["observed_adoption_rate"],
                "estimated_saved_tokens_total": saved_tokens["estimated_saved_tokens_total"],
                "saved_token_estimate_quality": saved_tokens["quality"],
                "injected_tokens_estimate": context_budget["injected_tokens_estimate"],
                "replaced_source_tokens_estimate": context_budget["replaced_source_tokens_estimate"],
                "context_reduction_ratio": context_budget["context_reduction_ratio"],
                "noise_score": context_budget["noise_score"],
                "stale_suppression_count": context_budget["stale_suppression_count"],
                "experience_leaf_reuse_count": context_budget["experience_leaf_reuse_count"],
                "pitfall_reuse_count": context_budget["pitfall_reuse_count"],
                "repeated_read_reduction_estimate": repeat_reads["reduction_estimate"],
                "auto_write_top_skip_reason": auto_write.get("top_skip_reason"),
            },
            "read_plan": read_plan,
            "repeat_reads": repeat_reads,
            "saved_tokens": saved_tokens,
            "context_budget": context_budget,
            "auto_write_skip_reasons": auto_write.get("skip_reasons", {}),
            "health": health,
        }

    def _effectiveness_read_plan(self, sessions: list[SessionRecord]) -> dict[str, Any]:
        total = 0
        actionable = 0
        observed_adoptions = 0
        recommended_files_total = 0
        next_actions: dict[str, int] = {}
        confidence: dict[str, int] = {}
        for session in sessions:
            session_files = {self._normalize_project_relpath(file) for file in session.files}
            for event in session.events:
                if event.get("type") != "read_plan":
                    continue
                payload = event.get("payload") or {}
                if not isinstance(payload, dict):
                    continue
                total += 1
                action = str(payload.get("next_action") or "unknown")
                next_actions[action] = next_actions.get(action, 0) + 1
                cache_confidence = str(payload.get("cache_confidence") or "unknown")
                confidence[cache_confidence] = confidence.get(cache_confidence, 0) + 1
                if action in {"use_cache", "read_suggested_files", "expand_context"}:
                    actionable += 1
                recommended_files = [
                    self._normalize_project_relpath(file)
                    for file in payload.get("read_files_if_needed_files") or []
                    if isinstance(file, str)
                ]
                recommended_files_total += len(recommended_files)
                if recommended_files and session_files.intersection(recommended_files):
                    observed_adoptions += 1
                elif action == "use_cache":
                    observed_adoptions += 1
        return {
            "read_plan_count": total,
            "actionable_count": actionable,
            "recommendation_rate": 0.0 if total == 0 else actionable / total,
            "observed_adoptions": observed_adoptions,
            "observed_adoption_rate": 0.0 if actionable == 0 else observed_adoptions / actionable,
            "recommended_files_total": recommended_files_total,
            "next_actions": next_actions,
            "cache_confidence": confidence,
        }

    def _effectiveness_repeat_reads(self, sessions: list[SessionRecord]) -> dict[str, Any]:
        read_events = 0
        file_counts: dict[str, int] = {}
        repeated_within_sessions = 0
        for session in sessions:
            session_counts: dict[str, int] = {}
            for event in session.events:
                if event.get("type") not in {"read_file", "read"}:
                    continue
                for file in self._collect_files_from_events([event]):
                    rel = self._normalize_project_relpath(file)
                    if is_sensitive_path(rel):
                        continue
                    read_events += 1
                    file_counts[rel] = file_counts.get(rel, 0) + 1
                    session_counts[rel] = session_counts.get(rel, 0) + 1
            repeated_within_sessions += sum(max(0, count - 1) for count in session_counts.values())
        repeated_across_sessions = sum(max(0, count - 1) for count in file_counts.values())
        lookup_hits = 0
        for session in sessions:
            for event in session.events:
                payload = event.get("payload") or {}
                if event.get("type") == "lookup" and isinstance(payload, dict) and int(payload.get("result_count", 0) or 0) > 0:
                    lookup_hits += 1
        reduction_estimate = min(repeated_across_sessions, lookup_hits)
        repeated_files = sorted(
            ({"file": file, "reads": count} for file, count in file_counts.items() if count > 1),
            key=lambda item: (-item["reads"], item["file"]),
        )
        return {
            "read_events": read_events,
            "unique_files_read": len(file_counts),
            "repeated_read_events": repeated_across_sessions,
            "repeated_within_sessions": repeated_within_sessions,
            "lookup_hits": lookup_hits,
            "reduction_estimate": reduction_estimate,
            "top_repeated_files": repeated_files[:10],
        }

    def _effectiveness_saved_tokens(self, sessions: list[SessionRecord]) -> dict[str, Any]:
        estimated_total = 0.0
        lookup_events = 0
        events_with_estimates = 0
        source_token_total = 0.0
        lookup_token_total = 0.0
        for session in sessions:
            for event in session.events:
                payload = event.get("payload") or {}
                if event.get("type") != "lookup" or not isinstance(payload, dict):
                    continue
                lookup_events += 1
                saved = float(payload.get("estimated_saved_tokens", 0.0) or 0.0)
                estimated_total += saved
                if payload.get("estimated_source_tokens") is not None and payload.get("estimated_lookup_tokens") is not None:
                    events_with_estimates += 1
                    source_token_total += float(payload.get("estimated_source_tokens", 0.0) or 0.0)
                    lookup_token_total += float(payload.get("estimated_lookup_tokens", 0.0) or 0.0)
        coverage = 0.0 if lookup_events == 0 else events_with_estimates / lookup_events
        if lookup_events == 0:
            quality = "none"
        elif coverage >= 0.8 and source_token_total > 0:
            quality = "high"
        elif coverage >= 0.4 or estimated_total > 0:
            quality = "medium"
        else:
            quality = "low"
        return {
            "estimated_saved_tokens_total": estimated_total,
            "lookup_events": lookup_events,
            "events_with_token_estimates": events_with_estimates,
            "estimate_coverage": coverage,
            "estimated_source_tokens_total": source_token_total,
            "estimated_lookup_tokens_total": lookup_token_total,
            "quality": quality,
        }

    def _effectiveness_context_budget(self, sessions: list[SessionRecord], *, observability: dict[str, Any]) -> dict[str, Any]:
        injected_tokens = 0.0
        replaced_tokens = 0.0
        stale_suppression_count = 0
        lookup_events = 0
        read_plan_events = 0
        experience_leaf_reuse_count = 0
        pitfall_reuse_count = 0
        for session in sessions:
            for event in session.events:
                payload = event.get("payload") or {}
                if not isinstance(payload, dict):
                    continue
                if event.get("type") == "lookup":
                    lookup_events += 1
                    injected_tokens += float(payload.get("estimated_lookup_tokens", 0.0) or 0.0)
                    replaced_tokens += float(payload.get("estimated_source_tokens", 0.0) or 0.0)
                    stale_suppression_count += int(payload.get("suppressed_results", 0) or 0)
                elif event.get("type") == "read_plan":
                    read_plan_events += 1
                    section_counts = {
                        key: int(payload.get(key, 0) or 0)
                        for key in (
                            "orientation_hints",
                            "scope_hints",
                            "pitfalls",
                            "failed_attempts",
                            "negative_hints",
                            "validation_hints",
                        )
                    }
                    experience_leaf_reuse_count += sum(section_counts.values())
                    pitfall_reuse_count += section_counts["pitfalls"] + section_counts["failed_attempts"]

        if replaced_tokens <= 0:
            reduction_ratio = 0.0
        else:
            reduction_ratio = max(0.0, 1.0 - (injected_tokens / replaced_tokens))
        read_plan = self._effectiveness_read_plan(sessions)
        guardrail_warnings = len(observability.get("top_warnings", []) or [])
        noise_score = 0.0
        if lookup_events:
            noise_score += min(0.35, stale_suppression_count / max(lookup_events, 1) * 0.05)
        if read_plan.get("actionable_count", 0):
            noise_score += max(0.0, 1.0 - read_plan.get("observed_adoption_rate", 0.0)) * 0.4
        if reduction_ratio < 0.25 and lookup_events:
            noise_score += 0.2
        noise_score += min(0.2, guardrail_warnings * 0.05)
        return {
            "lookup_events": lookup_events,
            "read_plan_events": read_plan_events,
            "injected_tokens_estimate": injected_tokens,
            "replaced_source_tokens_estimate": replaced_tokens,
            "context_reduction_ratio": reduction_ratio,
            "stale_suppression_count": stale_suppression_count,
            "experience_leaf_reuse_count": experience_leaf_reuse_count,
            "pitfall_reuse_count": pitfall_reuse_count,
            "noise_score": min(noise_score, 1.0),
            "noise_factors": {
                "guardrail_warnings": guardrail_warnings,
                "read_plan_observed_adoption_rate": read_plan.get("observed_adoption_rate", 0.0),
                "low_reduction_ratio": reduction_ratio < 0.25 and lookup_events > 0,
            },
        }

    def _effectiveness_health(
        self,
        *,
        observability: dict[str, Any],
        read_plan: dict[str, Any],
        repeat_reads: dict[str, Any],
        saved_tokens: dict[str, Any],
        chunks: int,
    ) -> dict[str, Any]:
        reasons: list[str] = []
        next_actions: list[str] = []
        auto_read = observability.get("auto_read", {})
        auto_write = observability.get("auto_write", {})
        graph_health = observability.get("graph_health", {})
        warnings = list(observability.get("top_warnings", []))
        score = 0
        if chunks > 0:
            score += 20
        else:
            reasons.append("no_chunks")
            next_actions.append("build_warm_cache")
        if auto_read.get("hit_rate", 0.0) >= 0.3:
            score += 20
        else:
            reasons.append("auto_read_hit_rate_low")
            next_actions.append("use_explore_workflow_at_task_start")
        if read_plan.get("recommendation_rate", 0.0) >= 0.5:
            score += 20
        else:
            reasons.append("read_plan_actionable_rate_low")
        if auto_write.get("success_rate", 0.0) >= 0.25:
            score += 15
        else:
            reasons.append("auto_write_success_rate_low")
            next_actions.append("inspect_auto_write_skip_reasons")
        if graph_health.get("missing_files", 0) == 0 and graph_health.get("stale_files", 0) == 0:
            score += 15
        else:
            reasons.append("graph_needs_refresh")
            next_actions.append("run_quality_plan_or_graph_refresh")
        if saved_tokens.get("quality") in {"high", "medium"}:
            score += 10
        else:
            reasons.append("saved_token_estimates_sparse")
        if score >= 75 and not warnings:
            judgment = "high"
        elif score >= 45:
            judgment = "medium"
        else:
            judgment = "low"
        return {
            "judgment": judgment,
            "score": score,
            "reasons": reasons[:8],
            "warnings": warnings[:8],
            "next_actions": sorted(set(next_actions))[:8],
        }

    def quality_plan(self, *, max_actions: int = 50, output_format: str = "json") -> str:
        index = self._load_index()
        sessions = self._load_all_sessions()
        graph_health = self._observability_graph_health(index, sessions)
        leaf_quality = self._observability_leaf_quality(index)
        relation_candidates = self.relations.scan_candidates(self, max_insert=max_actions, apply=False)
        actions = self._build_quality_actions(
            index=index,
            graph_health=graph_health,
            leaf_quality=leaf_quality,
            relation_candidates=relation_candidates,
            sessions=sessions,
            max_actions=max_actions,
        )
        payload = {
            "project": str(self.project_root),
            "dry_run": True,
            "max_actions": max_actions,
            "actions": actions,
            "summary": self._quality_actions_summary(actions),
        }
        if output_format == "json":
            return json.dumps(payload, indent=2, ensure_ascii=False) + "\n"
        lines = [
            f"project: {payload['project']}",
            f"dry_run: {payload['dry_run']}",
            f"summary: {json.dumps(payload['summary'], ensure_ascii=False, sort_keys=True)}",
            "actions:",
        ]
        for action in actions:
            lines.append(f"- {action['id']} [{action['severity']}] {action['kind']}: {action['title']}")
        return "\n".join(lines) + "\n"

    def quality_apply(
        self,
        *,
        kinds: list[str] | None = None,
        max_actions: int = 50,
        output_format: str = "json",
    ) -> str:
        requested_kinds = kinds or ["graph_refresh", "relation_suggestions", "session_cleanup"]
        plan_limit = max_actions if kinds is None else max(max_actions * 10, 500)
        plan = json.loads(self.quality_plan(max_actions=plan_limit, output_format="json"))
        results: list[dict[str, Any]] = []
        applied = 0
        previewed = 0
        skipped = 0
        failed = 0
        for action in plan.get("actions", []):
            if action.get("kind") not in requested_kinds:
                continue
            if len(results) >= max_actions:
                break
            result = self._apply_quality_action(action)
            results.append(result)
            if result["status"] == "applied":
                applied += 1
            elif result["status"] == "previewed":
                previewed += 1
            elif result["status"] == "failed":
                failed += 1
            else:
                skipped += 1
        payload = {
            "project": str(self.project_root),
            "requested_kinds": requested_kinds,
            "max_actions": max_actions,
            "applied": applied,
            "previewed": previewed,
            "skipped": skipped,
            "failed": failed,
            "results": results,
        }
        ledger_status = "applied" if applied else ("previewed" if previewed else ("failed" if failed else "skipped"))
        self._record_ledger(
            action="quality_apply",
            status=ledger_status,
            summary="Applied low-risk quality actions",
            metadata={
                "requested_kinds": requested_kinds,
                "max_actions": max_actions,
                "applied": applied,
                "previewed": previewed,
                "skipped": skipped,
                "failed": failed,
                "result_kinds": sorted({str(result.get("kind")) for result in results if result.get("kind")}),
            },
        )
        if output_format == "json":
            return json.dumps(payload, indent=2, ensure_ascii=False) + "\n"
        lines = [
            f"project: {payload['project']}",
            f"requested_kinds: {','.join(requested_kinds)}",
            f"applied: {applied}",
            f"previewed: {previewed}",
            f"skipped: {skipped}",
            f"failed: {failed}",
            "results:",
        ]
        for result in results:
            lines.append(f"- {result['action_id']} {result['status']}: {result['reason']}")
        return "\n".join(lines) + "\n"

    def _apply_quality_action(self, action: dict[str, Any]) -> dict[str, Any]:
        if not action.get("apply_supported"):
            return self._quality_apply_result(action, "skipped", "manual_review_required")
        kind = action.get("kind")
        try:
            if kind == "graph_refresh":
                return self._apply_quality_graph_refresh(action)
            if kind == "relation_suggestions":
                return self._apply_quality_relation_suggestion(action)
            if kind == "session_cleanup":
                return self._apply_quality_session_cleanup_preview(action)
            return self._quality_apply_result(action, "skipped", "manual_review_required")
        except Exception as exc:
            return self._quality_apply_result(action, "failed", type(exc).__name__)

    def _apply_quality_graph_refresh(self, action: dict[str, Any]) -> dict[str, Any]:
        indexed = 0
        totals = {"symbols": 0, "imports": 0, "references": 0}
        for file in action.get("files", []):
            file = self._normalize_project_relpath(file)
            if not should_index_graph_path(file):
                continue
            path = self.project_root / file
            if not path.is_file():
                continue
            facts = index_graph_file(self.project_root, file)
            result = self.sqlite.replace_graph_file(
                facts.file,
                file_hash=facts.file_hash,
                language=facts.language,
                symbols=facts.symbols,
                imports=facts.imports,
                references=facts.references,
            ) if self.sqlite else {"symbols": 0, "imports": 0, "references": 0}
            for key in totals:
                totals[key] += int(result.get(key, 0) or 0)
            indexed += 1
        if indexed == 0:
            return self._quality_apply_result(action, "skipped", "no_indexable_files")
        return self._quality_apply_result(action, "applied", "graph_refreshed", {"files_indexed": indexed, **totals})

    def _apply_quality_relation_suggestion(self, action: dict[str, Any]) -> dict[str, Any]:
        chunks = action.get("chunks") or []
        if len(chunks) < 2:
            return self._quality_apply_result(action, "skipped", "missing_chunks")
        source_id, target_id = chunks[0], chunks[1]
        rel_index = self.relations._load_index()
        existing_id = self.relations._find_existing_relation_id(rel_index, source_id, target_id)
        if existing_id:
            return self._quality_apply_result(action, "skipped", "already_exists", {"relation_id": existing_id})
        rel = self.relations.add_relation(
            source_id,
            target_id,
            reason=action.get("reason"),
            evidence=json.dumps(
                {
                    "source": "quality_apply",
                    "action_id": action.get("id"),
                    "suggested_relation": (action.get("metadata") or {}).get("suggested_relation"),
                    "evidence": (action.get("metadata") or {}).get("evidence", {}),
                },
                ensure_ascii=False,
            ),
            confidence=float((action.get("metadata") or {}).get("score", 0.0) or 0.0),
        )
        return self._quality_apply_result(action, "applied", "pending_relation_created", {"relation_id": rel.id})

    def _apply_quality_session_cleanup_preview(self, action: dict[str, Any]) -> dict[str, Any]:
        metadata = action.get("metadata") or {}
        session_id = metadata.get("session_id")
        if not session_id:
            return self._quality_apply_result(action, "skipped", "missing_session_id")
        return self._quality_apply_result(
            action,
            "previewed",
            "session_cleanup_preview",
            {
                "session_id": session_id,
                "age_seconds": metadata.get("age_seconds"),
                "status": metadata.get("status"),
                "would_prune": bool(metadata.get("would_prune")),
                "would_end": bool(metadata.get("would_end")),
                "mutated": False,
            },
        )

    def _quality_apply_result(
        self,
        action: dict[str, Any],
        status: str,
        reason: str,
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        return {
            "action_id": action.get("id"),
            "kind": action.get("kind"),
            "status": status,
            "reason": reason,
            "metadata": metadata or {},
        }

    def _build_quality_actions(
        self,
        *,
        index: IndexData,
        graph_health: dict[str, Any],
        leaf_quality: dict[str, Any],
        relation_candidates: list[dict[str, Any]],
        sessions: list[SessionRecord],
        max_actions: int,
    ) -> list[dict[str, Any]]:
        actions: list[dict[str, Any]] = []
        for file in graph_health.get("stale_file_paths", []):
            actions.append(
                self._quality_action(
                    "graph_refresh",
                    "high",
                    f"Refresh stale graph for {file}",
                    "Stored graph hash differs from the current file hash.",
                    files=[file],
                    apply_supported=True,
                    command="explore-cache quality apply --kinds graph_refresh",
                )
            )
        for file in graph_health.get("missing_file_paths", []):
            actions.append(
                self._quality_action(
                    "graph_refresh",
                    "medium",
                    f"Index missing graph for {file}",
                    "Known graph-indexable file has no graph facts yet.",
                    files=[file],
                    apply_supported=True,
                    command="explore-cache quality apply --kinds graph_refresh",
                )
            )
        for candidate in relation_candidates:
            if candidate.get("relation_id"):
                continue
            score = float(candidate.get("score", 0.0) or 0.0)
            suggested_relation = str(candidate.get("suggested_relation") or "related")
            actions.append(
                self._quality_action(
                    "relation_suggestions",
                    "high" if score >= 0.75 else "medium",
                    f"Create pending {suggested_relation} review for {candidate.get('source_id')} ↔ {candidate.get('target_id')}",
                    str(candidate.get("reason") or "Potentially related chunks."),
                    chunks=[candidate.get("source_id"), candidate.get("target_id")],
                    apply_supported=True,
                    command="explore-cache quality apply --kinds relation_suggestions",
                    metadata={
                        "score": score,
                        "suggested_relation": suggested_relation,
                        "evidence": candidate.get("evidence", {}),
                    },
                )
            )
        for duplicate in leaf_quality.get("duplicate_signatures", [])[:20]:
            signature = str(duplicate.get("signature") or "")
            duplicate_kind = signature.split("|", 1)[0]
            is_experience_duplicate = duplicate_kind in EXPERIENCE_LEAF_KINDS
            actions.append(
                self._quality_action(
                    "experience_leaf_review" if is_experience_duplicate else "duplicate_leaf_review",
                    "high" if duplicate_kind in {"pitfall", "failed_attempt", "invariant"} else "medium",
                    f"Review duplicate {duplicate_kind or 'leaf'} signature ({duplicate.get('count')} leaves)",
                    "Duplicate pitfall/failed-attempt/invariant leaves may indicate repeated or conflicting experience."
                    if is_experience_duplicate
                    else "Duplicate leaf signatures may indicate shallow repeated cache writes.",
                    apply_supported=False,
                    command="explore-cache report --format json",
                    metadata={
                        "leaf_ids": duplicate.get("leaf_ids", []),
                        "signature": duplicate.get("signature"),
                        "kind": duplicate_kind,
                    },
                )
            )
        if int(leaf_quality.get("stale_experience_leaves", 0) or 0):
            actions.append(
                self._quality_action(
                    "experience_leaf_review",
                    "high",
                    "Review stale experience leaves",
                    "Experience leaves marked stale/suppressed/conflicting/superseded should be verified before reuse.",
                    apply_supported=False,
                    command="explore-cache report --format json",
                    metadata={"stale_experience_leaves": leaf_quality.get("stale_experience_leaves", 0)},
                )
            )
        if int(leaf_quality.get("unsupported_experience_leaves", 0) or 0):
            actions.append(
                self._quality_action(
                    "experience_leaf_review",
                    "medium",
                    "Review unsupported experience leaves",
                    "Experience leaves without evidence or validation hints are weak pitfall/decision memory.",
                    apply_supported=False,
                    command="explore-cache report --format json",
                    metadata={"unsupported_experience_leaves": leaf_quality.get("unsupported_experience_leaves", 0)},
                )
            )
        for chunk in index.chunks.values():
            status = self._freshness_status(chunk)
            if status in {"missing", "dirty_files", "dirty_dirs", "cross_branch", "invalidated"}:
                actions.append(
                    self._quality_action(
                        "stale_chunk_review",
                        "high" if status == "missing" else "medium",
                        f"Review {status} chunk {chunk.id}",
                        "Chunk freshness requires manual review or existing maintenance commands.",
                        chunks=[chunk.id],
                        files=chunk.files,
                        apply_supported=False,
                        command="explore-cache maintenance --project .",
                        metadata={"status": status},
                    )
                )
        now = datetime.now(timezone.utc)
        for session in sessions:
            ts = self._parse_time(session.updated_at or session.created_at)
            age = (now - ts).total_seconds() if ts else 0
            if session.status == "active" and age > 86400:
                actions.append(
                    self._quality_action(
                        "session_cleanup",
                        "medium",
                        f"Review stale active session {session.session_id}",
                        "Session has been active for more than 24 hours; quality apply can preview cleanup only.",
                        apply_supported=True,
                        command="explore-cache quality apply --kinds session_cleanup",
                        metadata={
                            "session_id": session.session_id,
                            "age_seconds": int(age),
                            "status": session.status,
                            "would_end": True,
                            "would_prune": False,
                        },
                    )
                )
            elif session.status == "ended" and age > 86400:
                actions.append(
                    self._quality_action(
                        "session_cleanup",
                        "low",
                        f"Prune old ended session {session.session_id}",
                        "Ended session is older than 24 hours; quality apply can preview pruning only.",
                        apply_supported=True,
                        command="explore-cache quality apply --kinds session_cleanup",
                        metadata={
                            "session_id": session.session_id,
                            "age_seconds": int(age),
                            "status": session.status,
                            "would_end": False,
                            "would_prune": True,
                        },
                    )
                )
        severity_order = {"high": 0, "medium": 1, "low": 2}
        actions.sort(key=lambda item: (severity_order.get(item["severity"], 9), item["kind"], item["id"]))
        return actions[:max_actions]

    def _quality_action(
        self,
        kind: str,
        severity: str,
        title: str,
        reason: str,
        *,
        files: list[str] | None = None,
        chunks: list[str | None] | None = None,
        apply_supported: bool,
        command: str,
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        clean_files = sorted(set(filter_sensitive_paths([_normalize_relpath(f) for f in (files or []) if f])))
        clean_chunks = [chunk for chunk in (chunks or []) if chunk]
        digest = hashlib.sha256(
            json.dumps([kind, clean_files, clean_chunks, title], sort_keys=True).encode("utf-8")
        ).hexdigest()[:10]
        return {
            "id": f"qa-{kind}-{digest}",
            "kind": kind,
            "severity": severity,
            "title": title,
            "reason": reason,
            "files": clean_files,
            "chunks": clean_chunks,
            "apply_supported": apply_supported,
            "command": command,
            "metadata": metadata or {},
        }

    def _quality_actions_summary(self, actions: list[dict[str, Any]]) -> dict[str, Any]:
        by_kind: dict[str, int] = {}
        by_severity: dict[str, int] = {}
        apply_supported = 0
        for action in actions:
            by_kind[action["kind"]] = by_kind.get(action["kind"], 0) + 1
            by_severity[action["severity"]] = by_severity.get(action["severity"], 0) + 1
            if action.get("apply_supported"):
                apply_supported += 1
        return {
            "total": len(actions),
            "apply_supported": apply_supported,
            "by_kind": by_kind,
            "by_severity": by_severity,
        }

    def _load_all_sessions(self) -> list[SessionRecord]:
        sessions: list[SessionRecord] = []
        for session_path in self.sessions_dir.glob("*.json"):
            try:
                sessions.append(SessionRecord.from_dict(load_json(session_path)))
            except Exception:
                continue
        return sessions

    def _observability_auto_read(self, sessions: list[SessionRecord]) -> dict[str, Any]:
        lookup_count = 0
        lookup_hits = 0
        suppressed_results = 0
        estimated_saved_tokens = 0.0
        read_plan_count = 0
        cache_confidence: dict[str, int] = {}
        memory_confidence: dict[str, int] = {}
        graph_confidence: dict[str, int] = {}
        next_actions: dict[str, int] = {}
        for session in sessions:
            for event in session.events:
                payload = event.get("payload") or {}
                if event.get("type") == "lookup" and isinstance(payload, dict):
                    lookup_count += 1
                    result_count = int(payload.get("result_count", 0) or 0)
                    if result_count > 0:
                        lookup_hits += 1
                    suppressed_results += int(payload.get("suppressed_results", 0) or 0)
                    estimated_saved_tokens += float(payload.get("estimated_saved_tokens", 0.0) or 0.0)
                if event.get("type") == "read_plan" and isinstance(payload, dict):
                    read_plan_count += 1
                    for key, target in (
                        ("cache_confidence", cache_confidence),
                        ("memory_confidence", memory_confidence),
                        ("graph_confidence", graph_confidence),
                        ("next_action", next_actions),
                    ):
                        value = str(payload.get(key) or "unknown")
                        target[value] = target.get(value, 0) + 1
                    for section in (
                        "orientation_hints",
                        "scope_hints",
                        "pitfalls",
                        "failed_attempts",
                        "negative_hints",
                        "validation_hints",
                    ):
                        count = int(payload.get(section, 0) or 0)
                        if count:
                            key = f"{section}:{count}"
                            next_actions[key] = next_actions.get(key, 0) + 1
        return {
            "lookup_count": lookup_count,
            "lookup_hits": lookup_hits,
            "hit_rate": 0.0 if lookup_count == 0 else lookup_hits / lookup_count,
            "suppressed_results": suppressed_results,
            "estimated_saved_tokens": estimated_saved_tokens,
            "read_plan_count": read_plan_count,
            "cache_confidence": cache_confidence,
            "memory_confidence": memory_confidence,
            "graph_confidence": graph_confidence,
            "next_actions": next_actions,
        }

    def _observability_auto_write(self, sessions: list[SessionRecord]) -> dict[str, Any]:
        decisions: dict[str, int] = {}
        skip_reasons: dict[str, int] = {}
        graph_stats = {
            "graph_files_indexed": 0,
            "graph_symbols_attached": 0,
            "graph_imports_attached": 0,
            "graph_references_attached": 0,
        }
        experience_stats: dict[str, int] = {}
        for session in sessions:
            write_result = session.write_result or {}
            if not isinstance(write_result, dict):
                continue
            decision = str(write_result.get("decision") or "none")
            decisions[decision] = decisions.get(decision, 0) + 1
            if decision == "skipped":
                reason = str(write_result.get("reason") or "unknown")
                skip_reasons[reason] = skip_reasons.get(reason, 0) + 1
            for key in graph_stats:
                graph_stats[key] += int(write_result.get(key, 0) or 0)
            for kind in write_result.get("leaf_kinds", []) or []:
                if kind in EXPERIENCE_LEAF_KINDS:
                    experience_stats[kind] = experience_stats.get(kind, 0) + 1
        attempts = sum(decisions.values())
        success = decisions.get("written", 0) + decisions.get("updated", 0)
        top_skip_reason = None
        if skip_reasons:
            top_skip_reason = sorted(skip_reasons.items(), key=lambda item: (-item[1], item[0]))[0][0]
        return {
            "attempts": attempts,
            "decisions": decisions,
            "success_rate": 0.0 if attempts == 0 else success / attempts,
            "skip_reasons": skip_reasons,
            "top_skip_reason": top_skip_reason,
            "experience_leaf_writes": experience_stats,
            **graph_stats,
        }

    def _observability_leaf_quality(self, index: IndexData) -> dict[str, Any]:
        if self.sqlite:
            try:
                return self.sqlite.leaf_quality_stats()
            except Exception:
                pass
        leaves = [leaf for chunk in index.chunks.values() for leaf in chunk.leaves]
        by_kind: dict[str, int] = {}
        missing_evidence = 0
        low_quality = 0
        graph_evidence_leaves = 0
        experience_leaves = 0
        stale_experience_leaves = 0
        unsupported_experience_leaves = 0
        experience_by_quality_state: dict[str, int] = {}
        for leaf in leaves:
            by_kind[leaf.kind] = by_kind.get(leaf.kind, 0) + 1
            if not leaf.evidence.strip():
                missing_evidence += 1
            if len(leaf.summary.strip()) < 20:
                low_quality += 1
            if leaf.metadata.get("graph_symbols") or leaf.metadata.get("graph_imports") or leaf.metadata.get("graph_references"):
                graph_evidence_leaves += 1
            if leaf.kind in EXPERIENCE_LEAF_KINDS:
                experience_leaves += 1
                quality_state = str(leaf.metadata.get("quality_state") or "fresh")
                experience_by_quality_state[quality_state] = experience_by_quality_state.get(quality_state, 0) + 1
                if quality_state in {"stale", "suppressed", "conflicting", "superseded"}:
                    stale_experience_leaves += 1
                if not leaf.evidence.strip() and not leaf.metadata.get("validation_hint"):
                    unsupported_experience_leaves += 1
        total = len(leaves)
        return {
            "total_leaves": total,
            "by_kind": by_kind,
            "by_source": {},
            "missing_evidence": missing_evidence,
            "low_quality": low_quality,
            "duplicate_signature_count": 0,
            "duplicate_signatures": [],
            "graph_evidence_leaves": graph_evidence_leaves,
            "graph_evidence_coverage": 0.0 if total == 0 else graph_evidence_leaves / total,
            "graph_symbols": 0,
            "graph_imports": 0,
            "graph_references": 0,
            "experience_leaves": experience_leaves,
            "experience_leaf_coverage": 0.0 if total == 0 else experience_leaves / total,
            "experience_by_quality_state": experience_by_quality_state,
            "stale_experience_leaves": stale_experience_leaves,
            "unsupported_experience_leaves": unsupported_experience_leaves,
        }

    def _observability_graph_health(self, index: IndexData, sessions: list[SessionRecord]) -> dict[str, Any]:
        graph_stats = self.sqlite.graph_stats() if self.sqlite else {"indexed_files": 0, "files": [], "symbols": 0, "imports": 0, "references": 0, "by_language": {}}
        known_files = self._known_graph_files(index, sessions)
        missing: list[str] = []
        stale: list[str] = []
        fresh = 0
        for file in known_files:
            stored_hash = self.sqlite.graph_file_hash(file, language=graph_language_for_path(file)) if self.sqlite else None
            if not stored_hash:
                missing.append(file)
                continue
            current_hash = self._current_file_hash(file)
            if current_hash and current_hash != stored_hash:
                stale.append(file)
            else:
                fresh += 1
        indexed_files = set(graph_stats.get("files", []))
        orphan_files = sorted(indexed_files - set(known_files))
        return {
            **graph_stats,
            "known_python_files": len(known_files),
            "known_graph_files": len(known_files),
            "fresh_known_files": fresh,
            "stale_files": len(stale),
            "stale_file_paths": stale[:20],
            "missing_files": len(missing),
            "missing_file_paths": missing[:20],
            "orphan_graph_files": len(orphan_files),
            "orphan_graph_file_paths": orphan_files[:20],
        }

    def _known_graph_files(self, index: IndexData, sessions: list[SessionRecord]) -> list[str]:
        files: set[str] = set()
        for chunk in index.chunks.values():
            files.update(chunk.files)
        for session in sessions:
            files.update(session.files)
        return sorted(
            file
            for file in files
            if should_index_graph_path(file) and (self.project_root / file).is_file()
        )

    def _current_file_hash(self, file: str) -> str | None:
        try:
            text = (self.project_root / file).read_text(encoding="utf-8", errors="replace")
        except OSError:
            return None
        return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]

    def _observability_duplicate_groups(self, index: IndexData) -> list[list[str]]:
        duplicates: dict[str, list[str]] = {}
        for chunk in index.chunks.values():
            duplicates.setdefault(self._signature(chunk.files), []).append(chunk.id)
        return [sorted(ids) for ids in duplicates.values() if len(ids) > 1]

    def _observability_session_health(self, sessions: list[SessionRecord]) -> dict[str, Any]:
        active = 0
        ended = 0
        stale_active = 0
        workflow_like = 0
        written = 0
        workflow_lifecycle_events = 0
        task_start_events = 0
        wrap_up_events = 0
        auto_end_events = 0
        thread_bound_sessions = 0
        thread_binding_states: dict[str, int] = {}
        stale_thread_bound_active = 0
        now = datetime.now(timezone.utc)
        for session in sessions:
            thread_bound = bool(session.metadata.get("thread_id"))
            session_stale_active = False
            if session.status == "active":
                active += 1
                ts = self._parse_time(session.updated_at or session.created_at)
                if ts and (now - ts).total_seconds() > 86400:
                    stale_active += 1
                    session_stale_active = True
            elif session.status == "ended":
                ended += 1
            for event in session.events:
                if event.get("type") != "workflow_lifecycle":
                    continue
                payload = event.get("payload") or {}
                if not isinstance(payload, dict):
                    continue
                workflow_lifecycle_events += 1
                phase = str(payload.get("lifecycle_phase") or "")
                if phase == "task_start":
                    task_start_events += 1
                if phase == "wrap_up":
                    wrap_up_events += 1
                if payload.get("auto_end"):
                    auto_end_events += 1
                binding = payload.get("thread_binding") or {}
                if isinstance(binding, dict):
                    state = str(binding.get("state") or "unknown")
                    thread_binding_states[state] = thread_binding_states.get(state, 0) + 1
                    if state != "unbound":
                        thread_bound = True
                elif payload.get("thread_id"):
                    thread_bound = True
            if session.source in {"auto", "mcp", "event-derived"} and (session.events or session.files):
                workflow_like += 1
            if isinstance(session.write_result, dict) and session.write_result.get("decision") in {"written", "updated"}:
                written += 1
            if thread_bound:
                thread_bound_sessions += 1
                if session_stale_active:
                    stale_thread_bound_active += 1
        total = len(sessions)
        desktop_ready = bool(thread_bound_sessions and task_start_events and wrap_up_events and auto_end_events and stale_thread_bound_active == 0)
        desktop_next_actions: list[str] = []
        if not thread_bound_sessions:
            desktop_judgment = "missing"
            desktop_next_actions.append("pass_thread_id")
        elif not task_start_events:
            desktop_judgment = "partial"
            desktop_next_actions.append("call_task_start")
        elif not wrap_up_events or not auto_end_events:
            desktop_judgment = "attention"
            desktop_next_actions.append("call_silent_auto_end_wrap_up")
        elif stale_thread_bound_active:
            desktop_judgment = "attention"
            desktop_next_actions.append("cleanup_or_wrap_stale_thread_sessions")
        else:
            desktop_judgment = "healthy"
        return {
            "total": total,
            "active": active,
            "ended": ended,
            "stale_active": stale_active,
            "workflow_adoption_rate": 0.0 if total == 0 else workflow_like / total,
            "wrap_up_rate": 0.0 if total == 0 else ended / total,
            "write_rate": 0.0 if ended == 0 else written / ended,
            "workflow_lifecycle_events": workflow_lifecycle_events,
            "task_start_events": task_start_events,
            "wrap_up_events": wrap_up_events,
            "auto_end_events": auto_end_events,
            "thread_bound_sessions": thread_bound_sessions,
            "thread_binding_states": thread_binding_states,
            "thread_binding_created_count": thread_binding_states.get("created", 0),
            "thread_binding_reused_count": thread_binding_states.get("reused", 0),
            "thread_binding_reset_count": thread_binding_states.get("reset", 0),
            "stale_thread_bound_active": stale_thread_bound_active,
            "desktop_workflow_ready": desktop_ready,
            "desktop_health_judgment": desktop_judgment,
            "desktop_next_actions": desktop_next_actions,
        }

    def _parse_time(self, value: str | None) -> datetime | None:
        if not value:
            return None
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)

    def _observability_warnings(
        self,
        *,
        auto_read: dict[str, Any],
        auto_write: dict[str, Any],
        leaf_quality: dict[str, Any],
        graph_health: dict[str, Any],
        relations_quality: dict[str, Any],
        session_health: dict[str, Any],
    ) -> list[str]:
        warnings: list[str] = []
        if auto_read["lookup_count"] and auto_read["hit_rate"] < 0.25:
            warnings.append("auto_read_hit_rate_low")
        if auto_write["attempts"] and auto_write["success_rate"] < 0.25:
            warnings.append("auto_write_success_rate_low")
        if leaf_quality["duplicate_signature_count"] > 0:
            warnings.append("duplicate_leaf_signatures")
        if graph_health["stale_files"] > 0:
            warnings.append("stale_graph_files")
        if graph_health["missing_files"] > 0:
            warnings.append("missing_graph_files")
        if relations_quality["candidate_count"] > 0:
            warnings.append("relation_candidates_pending")
        if session_health["stale_active"] > 0:
            warnings.append("stale_active_sessions")
        if session_health.get("desktop_health_judgment") in {"partial", "attention"}:
            warnings.append("desktop_workflow_incomplete")
        return warnings[:10]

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

    def session_summary(self, session_id: str, output_format: str = "json") -> str:
        session = self._load_session(session_id)
        payload = self._build_session_summary(session)
        if output_format == "json":
            return json.dumps(payload, indent=2, ensure_ascii=False) + "\n"
        lines = [
            f"session_id: {payload['session_id']}",
            f"status: {payload['status']}",
            f"files_observed: {payload['files_observed']}",
            f"events: {payload['events']}",
            f"chunks_written: {payload['chunks_written']}",
            f"estimated_saved_tokens: {payload['estimated_saved_tokens']}",
        ]
        if payload.get("recent_lookup"):
            lookup = payload["recent_lookup"]
            lines.append(f"recent_lookup: {lookup.get('query')} ({lookup.get('result_count')} results)")
        if payload.get("reason"):
            lines.append(f"reason: {payload['reason']}")
        return "\n".join(lines) + "\n"

    def observe_and_maybe_write(
        self,
        task: str | None = None,
        *,
        session_id: str | None = None,
        thread_id: str | None = None,
        lifecycle_phase: str | None = None,
        events: list[dict[str, Any]] | None = None,
        files: list[str] | None = None,
        tags: list[str] | None = None,
        summary: str | None = None,
        lookup_query: str | None = None,
        feedback_level: str = "quiet",
        agent_role: str = "main",
        parent_session_id: str | None = None,
        source: str = "auto",
        no_cache: bool = False,
        auto_end: bool = False,
        lookup_mode: str = "always",
        response_mode: str = "summary",
    ) -> dict[str, Any]:
        if lookup_mode not in self.WORKFLOW_LOOKUP_MODES:
            raise ValueError(f"invalid lookup_mode: {lookup_mode}")
        if response_mode not in self.WORKFLOW_RESPONSE_MODES:
            raise ValueError(f"invalid response_mode: {response_mode}")
        binding_info = {"state": "unbound"}
        phase = lifecycle_phase or ("wrap_up" if auto_end else "observe")
        if thread_id:
            session, binding_info = self._resolve_thread_session(
                thread_id=thread_id,
                lifecycle_phase=phase,
                task=task or lookup_query or "observe",
                session_id_hint=session_id,
                agent_role=agent_role,
                parent_session_id=parent_session_id,
                source=source,
            )
        else:
            session = self._load_session(session_id) if session_id else self.start_session(task or lookup_query or "observe", agent_role=agent_role, parent_session_id=parent_session_id, source=source)
        recorded_events = events or []
        for event in recorded_events:
            event_type = event.get("type") or "event"
            payload = event.get("payload") or {}
            self.record_session_event(session.session_id, event_type, payload)
            if event_type in {"task_start", "task_end"}:
                session.status = "active" if event_type == "task_start" else "ended"
            if event_type == "task_end":
                auto_end = True
        lifecycle_payload = {
            "lifecycle_phase": phase,
            "auto_end": bool(auto_end),
            "lookup_mode": lookup_mode,
            "response_mode": response_mode,
            "thread_binding": binding_info,
        }
        if thread_id:
            lifecycle_payload["thread_id"] = thread_id
        self.record_session_event(session.session_id, "workflow_lifecycle", lifecycle_payload)
        session = self._load_session(session.session_id)
        observed_files = self._collect_files_from_events(recorded_events)
        if files:
            observed_files.extend(files)
        observed_files = sorted(set(filter_sensitive_paths([_normalize_relpath(f) for f in observed_files])))
        if observed_files:
            session.files = sorted(set(session.files + observed_files))
        if tags:
            session.tags = sorted(set(session.tags + [tag for tag in tags if not is_sensitive_path(tag)]))
        if summary:
            session.summary = sanitize_summary(summary)
        session.updated_at = _now()
        self._save_session(session)
        lookup_payload = None
        should_lookup = self._workflow_should_lookup(
            lookup_mode=lookup_mode,
            lifecycle_phase=phase,
            has_query=bool(lookup_query or task),
        )
        if should_lookup:
            lookup_text = self.lookup(
                lookup_query or task or "",
                max_chunks=3,
                output_format="json",
                detail_level=1,
                feedback_level=feedback_level,
                session_id=session.session_id,
            )
            lookup_payload = json.loads(lookup_text)
        write_result = None
        if auto_end:
            write_result = self.end_session(
                session.session_id,
                files=session.files,
                tags=session.tags,
                summary=session.summary,
                no_cache=no_cache,
            )
        read_plan = self._build_read_plan(lookup_payload, query=lookup_query or task or "", lifecycle_phase=phase)
        if phase == "task_start" and read_plan:
            self.record_session_event(session.session_id, "read_plan", self._read_plan_telemetry_payload(read_plan))
        summary_payload = self._build_session_summary(self._load_session(session.session_id))
        payload = {
            "session_id": session.session_id,
            "thread_binding": binding_info,
            "lifecycle_phase": phase,
            "auto_end": bool(auto_end),
            "lookup_hit": lookup_payload.get("lookup_hit") if lookup_payload else None,
            "read_plan": read_plan,
            "write_decision": write_result or session.write_result or None,
            "summary_payload": summary_payload,
            "feedback_level": feedback_level,
            "lookup_mode": lookup_mode,
            "response_mode": response_mode,
        }
        if response_mode == "debug":
            payload["lookup_payload"] = lookup_payload
        return self._workflow_response(payload, response_mode)

    def _read_plan_telemetry_payload(self, read_plan: dict[str, Any]) -> dict[str, Any]:
        payload = {
            "cache_confidence": read_plan.get("cache_confidence"),
            "memory_confidence": read_plan.get("memory_confidence"),
            "graph_confidence": read_plan.get("graph_confidence"),
            "next_action": read_plan.get("next_action"),
            "recommended_leaf_hits": len(read_plan.get("recommended_leaf_hits") or []),
            "recommended_symbols": len(read_plan.get("recommended_symbols") or []),
            "impact_files": len(read_plan.get("impact_files") or []),
            "read_files_if_needed": len(read_plan.get("read_files_if_needed") or []),
            "read_files_if_needed_files": list(read_plan.get("read_files_if_needed") or [])[:8],
            "expand_next": len(read_plan.get("expand_next") or []),
        }
        for section in set(EXPERIENCE_READ_PLAN_SECTIONS.values()):
            payload[section] = len(read_plan.get(section) or [])
        return payload

    def _workflow_should_lookup(self, *, lookup_mode: str, lifecycle_phase: str, has_query: bool) -> bool:
        if not has_query or lookup_mode == "never":
            return False
        if lookup_mode == "always":
            return True
        return lifecycle_phase == "task_start"

    def _workflow_response(self, payload: dict[str, Any], response_mode: str) -> dict[str, Any]:
        if response_mode == "attention":
            return self._attention_workflow_response(payload)
        if response_mode == "silent":
            return self._silent_workflow_response(payload)
        if response_mode != "minimal":
            return payload
        summary = payload.get("summary_payload") or {}
        compact = {
            "session_id": payload.get("session_id"),
            "thread_binding": payload.get("thread_binding"),
            "lookup_hit": payload.get("lookup_hit"),
            "read_plan": payload.get("read_plan"),
            "write_decision": payload.get("write_decision"),
            "status": summary.get("status"),
            "files_observed": summary.get("files_observed"),
            "suggested_next_action": summary.get("suggested_next_action"),
            "lifecycle_phase": payload.get("lifecycle_phase"),
            "auto_end": payload.get("auto_end"),
            "lookup_mode": payload.get("lookup_mode"),
            "response_mode": response_mode,
        }
        return {key: value for key, value in compact.items() if value is not None}

    def _silent_workflow_response(self, payload: dict[str, Any]) -> dict[str, Any]:
        summary = payload.get("summary_payload") or {}
        write_decision = payload.get("write_decision")
        lookup_hit = payload.get("lookup_hit")
        compact = {
            "session_id": payload.get("session_id"),
            "status": summary.get("status"),
            "response_mode": "silent",
        }
        useful_lookup = isinstance(lookup_hit, dict) and int(lookup_hit.get("matched_chunks") or 0) > 0
        useful_write = isinstance(write_decision, dict) and write_decision.get("decision") in {"written", "updated"}
        judgment_required = isinstance(write_decision, dict) and bool(write_decision.get("judgment_required"))
        if useful_lookup:
            compact["lookup_hit"] = lookup_hit
        if self._read_plan_has_recommendation(payload.get("read_plan")):
            compact["read_plan"] = payload.get("read_plan")
        if useful_write or judgment_required:
            compact["write_decision"] = write_decision
        return {key: value for key, value in compact.items() if value is not None}

    def _attention_workflow_response(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Return only actionable signals for background/heartbeat execution.

        `silent` still acknowledges the session lifecycle for clients that need a
        compact receipt. `attention` is stricter: no-op background calls return an
        empty object, while cache hits, writes, or decisions that need judgment
        are surfaced so the agent knows when to interrupt the user or its own
        flow.
        """
        write_decision = payload.get("write_decision")
        lookup_hit = payload.get("lookup_hit")
        compact: dict[str, Any] = {}
        useful_lookup = isinstance(lookup_hit, dict) and int(lookup_hit.get("matched_chunks") or 0) > 0
        useful_write = isinstance(write_decision, dict) and write_decision.get("decision") in {"written", "updated"}
        judgment_required = isinstance(write_decision, dict) and bool(write_decision.get("judgment_required"))
        if useful_lookup:
            compact["lookup_hit"] = lookup_hit
        if self._read_plan_has_recommendation(payload.get("read_plan")):
            compact["read_plan"] = payload.get("read_plan")
        if useful_write or judgment_required:
            compact["write_decision"] = write_decision
        if compact:
            summary = payload.get("summary_payload") or {}
            compact["session_id"] = payload.get("session_id")
            compact["status"] = summary.get("status")
            compact["response_mode"] = "attention"
        return {key: value for key, value in compact.items() if value is not None}

    def _read_plan_has_recommendation(self, read_plan: Any) -> bool:
        return isinstance(read_plan, dict) and read_plan.get("cache_confidence") in {"high", "medium"}

    def _build_read_plan(
        self,
        lookup_payload: dict[str, Any] | None,
        *,
        query: str,
        lifecycle_phase: str,
    ) -> dict[str, Any] | None:
        if lifecycle_phase != "task_start" or not lookup_payload:
            return None
        leaf_hits = list(lookup_payload.get("leaf_hits") or [])
        results = list(lookup_payload.get("results") or [])
        suppressed = list(lookup_payload.get("suppressed_results") or [])
        more = list(lookup_payload.get("more_candidates") or [])
        lookup_hit = lookup_payload.get("lookup_hit") or {}
        matched = int(lookup_hit.get("matched_chunks") or 0)
        top_status = lookup_hit.get("top_status")

        recommended_leaf_hits = leaf_hits[:5]
        expand_next: list[dict[str, Any]] = []
        for hit in recommended_leaf_hits[:3]:
            expand_next.append(
                {
                    "type": "leaf",
                    "id": hit.get("id"),
                    "chunk_id": hit.get("chunk_id"),
                    "citation_uri": hit.get("citation_uri"),
                }
            )
        if not expand_next and results:
            for item in results[:2]:
                expand_next.append({"type": "chunk", "id": item.get("id"), "citation_uri": item.get("citation_uri")})

        read_files_if_needed: list[str] = []
        for item in (recommended_leaf_hits or results or more or suppressed):
            read_files_if_needed.extend(item.get("files") or [])
            if len(read_files_if_needed) >= 8:
                break
        memory_files = filter_sensitive_paths([_normalize_relpath(f) for f in read_files_if_needed])
        lazy_notes = self._lazy_refresh_graph_for_read_plan(
            self._ordered_limited_files(memory_files + self._query_file_candidates(query), limit=8)
        )

        if recommended_leaf_hits and matched > 0 and top_status in {"fresh", "warm"}:
            memory_confidence = "high"
            reason = "fresh_or_warm_leaf_hits"
        elif matched > 0:
            memory_confidence = "medium"
            reason = "chunk_hits_without_strong_leafs" if not recommended_leaf_hits else "leaf_hits_with_limited_freshness"
        elif suppressed or more:
            memory_confidence = "low"
            reason = "only_suppressed_or_budgeted_candidates"
        else:
            memory_confidence = "none"
            reason = "no_cache_match"
        recommended_symbols = self._graph_recommend_symbols(query)
        impact_files = self._graph_impact_recommendations(query)
        graph_confidence = "high" if recommended_symbols else ("medium" if impact_files else "none")
        experience_sections = self._read_plan_experience_sections(leaf_hits)
        for symbol in recommended_symbols[:3]:
            expand_next.append(
                {
                    "type": "symbol",
                    "id": symbol.get("id"),
                    "file": symbol.get("file"),
                    "citation_uri": symbol.get("citation_uri"),
                }
            )
        symbol_files = [item.get("file") for item in recommended_symbols if item.get("file")]
        impact_file_list = [item.get("file") for item in impact_files if item.get("file")]
        read_files_if_needed = self._ordered_limited_files(symbol_files + memory_files + impact_file_list, limit=8)
        expand_next = self._compact_expand_next(expand_next, limit=5)
        confidence = self._combine_read_confidence(memory_confidence, graph_confidence)
        if memory_confidence in {"none", "low"} and graph_confidence in {"high", "medium"}:
            reason = "graph_recommendations_available"
        freshness_notes = self._read_plan_freshness_notes(memory_confidence, graph_confidence, suppressed=suppressed)
        freshness_notes.extend(lazy_notes)
        next_action = self._read_plan_next_action(
            confidence,
            memory_confidence=memory_confidence,
            graph_confidence=graph_confidence,
            recommended_leaf_hits=recommended_leaf_hits,
            recommended_symbols=recommended_symbols,
            read_files_if_needed=read_files_if_needed,
            expand_next=expand_next,
        )
        return {
            "query": query,
            "cache_confidence": confidence,
            "memory_confidence": memory_confidence,
            "graph_confidence": graph_confidence,
            "freshness_notes": freshness_notes,
            "next_action": next_action,
            "recommended_leaf_hits": recommended_leaf_hits,
            "recommended_symbols": recommended_symbols,
            "impact_files": impact_files,
            "expand_next": expand_next,
            "read_files_if_needed": read_files_if_needed,
            "suggested_first_reads": read_files_if_needed[:3],
            "defer_reads": self._read_plan_defer_reads(experience_sections.get("negative_hints", [])),
            "why_less": self._read_plan_why_less(
                memory_confidence=memory_confidence,
                graph_confidence=graph_confidence,
                experience_sections=experience_sections,
            ),
            "why_first_reads": self._read_plan_why_first_reads(read_files_if_needed, recommended_symbols, recommended_leaf_hits),
            "reason": reason,
            **experience_sections,
        }

    def _read_plan_experience_sections(self, leaf_hits: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
        sections: dict[str, list[dict[str, Any]]] = {
            section: []
            for section in sorted(set(EXPERIENCE_READ_PLAN_SECTIONS.values()))
        }
        for hit in leaf_hits:
            section = EXPERIENCE_READ_PLAN_SECTIONS.get(str(hit.get("kind") or ""))
            if not section:
                continue
            metadata = hit.get("metadata") if isinstance(hit.get("metadata"), dict) else {}
            sections[section].append(
                {
                    "kind": hit.get("kind"),
                    "title": hit.get("title"),
                    "summary": hit.get("summary"),
                    "evidence": hit.get("evidence"),
                    "files": list(hit.get("files") or [])[:5],
                    "citation_uri": hit.get("citation_uri"),
                    "applicability": metadata.get("applicability"),
                    "validation_hint": metadata.get("validation_hint"),
                    "confidence": metadata.get("confidence"),
                    "source_kind": hit.get("source_kind"),
                    "source_root": hit.get("source_root"),
                }
            )
        return {section: items[:3] for section, items in sections.items()}

    def _read_plan_why_less(
        self,
        *,
        memory_confidence: str,
        graph_confidence: str,
        experience_sections: dict[str, list[dict[str, Any]]],
    ) -> str:
        experience_count = sum(len(items) for items in experience_sections.values())
        if experience_count:
            return "Use grouped experience hints first; they summarize prior pitfalls, scope, and validation paths before reading source."
        if memory_confidence in {"high", "medium"}:
            return "Use matching cache leaves/chunks first, then read only files that remain relevant."
        if graph_confidence in {"high", "medium"}:
            return "Use graph-localized files first instead of scanning the repository."
        return "No reliable cache context is available; explore normally."

    def _read_plan_why_first_reads(
        self,
        read_files_if_needed: list[str],
        recommended_symbols: list[dict[str, Any]],
        recommended_leaf_hits: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        reasons: list[dict[str, Any]] = []
        symbol_files = {item.get("file"): item for item in recommended_symbols if item.get("file")}
        leaf_files: set[str] = set()
        for hit in recommended_leaf_hits:
            leaf_files.update(str(file) for file in hit.get("files") or [])
        for file in read_files_if_needed[:5]:
            if file in symbol_files:
                symbol = symbol_files[file]
                reason = f"Graph match: {symbol.get('qualname') or symbol.get('name')}"
            elif file in leaf_files:
                reason = "Matched prior leaf evidence."
            else:
                reason = "Related impact or memory file."
            reasons.append({"file": file, "reason": reason})
        return reasons

    def _read_plan_defer_reads(self, negative_hints: list[dict[str, Any]]) -> list[dict[str, Any]]:
        deferred: list[dict[str, Any]] = []
        for hint in negative_hints:
            files = [file for file in hint.get("files") or [] if file]
            if not files:
                continue
            deferred.append(
                {
                    "files": files[:5],
                    "unless": hint.get("applicability") or "the negative hint no longer applies",
                    "citation_uri": hint.get("citation_uri"),
                }
            )
        return deferred[:3]

    def _ordered_limited_files(self, files: list[str], *, limit: int) -> list[str]:
        ordered: list[str] = []
        for file in filter_sensitive_paths([self._normalize_project_relpath(f) for f in files if f]):
            if file not in ordered:
                ordered.append(file)
            if len(ordered) >= limit:
                break
        return ordered

    def _compact_expand_next(self, items: list[dict[str, Any]], *, limit: int) -> list[dict[str, Any]]:
        compact: list[dict[str, Any]] = []
        seen: set[tuple[Any, Any]] = set()
        for item in items:
            key = (item.get("type"), item.get("id") or item.get("citation_uri") or item.get("file"))
            if key in seen:
                continue
            seen.add(key)
            compact.append(item)
            if len(compact) >= limit:
                break
        return compact

    def _query_file_candidates(self, query: str) -> list[str]:
        candidates: list[str] = []
        for token in re.split(r"\s+", query.strip()):
            cleaned = token.strip("`'\" ,;:()[]{}")
            relpath = self._normalize_project_relpath(cleaned)
            if should_index_graph_path(relpath) and (self.project_root / relpath).exists():
                candidates.append(relpath)
        return sorted(set(filter_sensitive_paths(candidates)))

    def _lazy_refresh_graph_for_read_plan(self, files: list[str], limit: int = 8) -> list[str]:
        notes: list[str] = []
        refresh_files: list[str] = []
        for file in files[:limit]:
            status = self._graph_file_status(file)
            if status in {"missing", "stale"}:
                refresh_files.append(file)
                notes.append(f"graph_{status}:{file}")
        if refresh_files:
            self.graph_index(files=refresh_files, output_format="json")
            notes.append(f"graph_refreshed:{len(refresh_files)}")
        return notes[:8]

    def _graph_file_status(self, file: str) -> str:
        file = self._normalize_project_relpath(file)
        if not should_index_graph_path(file):
            return "skipped"
        path = self.project_root / file
        if not path.exists():
            return "missing_file"
        current_hash = self._graph_current_file_hash(file)
        stored_hash = self.sqlite.graph_file_hash(file, language=graph_language_for_path(file)) if self.sqlite else None
        if not stored_hash:
            return "missing"
        return "fresh" if stored_hash == current_hash else "stale"

    def _graph_current_file_hash(self, file: str) -> str:
        file = self._normalize_project_relpath(file)
        text = (self.project_root / file).read_text(encoding="utf-8", errors="replace")
        return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]

    def _combine_read_confidence(self, memory_confidence: str, graph_confidence: str) -> str:
        rank = {"none": 0, "low": 1, "medium": 2, "high": 3}
        best = max(rank.get(memory_confidence, 0), rank.get(graph_confidence, 0))
        if memory_confidence == "high" and graph_confidence in {"medium", "high"}:
            best = 3
        elif best == 3 and memory_confidence in {"none", "low"}:
            best = 2
        return {value: key for key, value in rank.items()}[best]

    def _read_plan_next_action(
        self,
        confidence: str,
        *,
        memory_confidence: str,
        graph_confidence: str,
        recommended_leaf_hits: list[dict[str, Any]],
        recommended_symbols: list[dict[str, Any]],
        read_files_if_needed: list[str],
        expand_next: list[dict[str, Any]],
    ) -> str:
        if confidence == "none":
            return "no_match"
        if recommended_leaf_hits and memory_confidence == "high":
            return "use_cache"
        if read_files_if_needed and graph_confidence in {"high", "medium"}:
            return "read_suggested_files"
        if recommended_symbols and not recommended_leaf_hits:
            return "read_suggested_files"
        if expand_next:
            return "expand_context"
        return "no_match"

    def _read_plan_freshness_notes(
        self,
        memory_confidence: str,
        graph_confidence: str,
        *,
        suppressed: list[dict[str, Any]],
    ) -> list[str]:
        notes: list[str] = []
        if memory_confidence in {"none", "low"}:
            notes.append("memory_weak_or_missing")
        stale_statuses = sorted({item.get("freshness_status") or item.get("status") for item in suppressed if item.get("freshness_status") or item.get("status")})
        for status in stale_statuses:
            if status not in {"fresh", "warm"}:
                notes.append(f"memory_{status}")
        if graph_confidence == "none":
            notes.append("graph_missing_or_unmatched")
        return notes[:5]

    def _graph_recommend_symbols(self, query: str, limit: int = 5) -> list[dict[str, Any]]:
        if not query.strip() or not self.sqlite:
            return []
        try:
            rows: list[dict[str, Any]] = []
            seen: set[tuple[str, str, int, str]] = set()
            for candidate in self._graph_query_candidates(query):
                for row in self.sqlite.search_symbols(candidate, limit=limit):
                    rel_file = self._normalize_project_relpath(str(row.get("file") or ""))
                    key = (
                        rel_file,
                        str(row.get("qualname") or row.get("name") or ""),
                        int(row.get("line_start") or 0),
                        str(row.get("language") or graph_language_for_path(rel_file) or "python"),
                    )
                    if key in seen:
                        continue
                    seen.add(key)
                    rows.append(row)
                    if len(rows) >= limit:
                        return [self._graph_symbol_entry(item) for item in rows]
            return [self._graph_symbol_entry(row) for row in rows]
        except Exception:
            return []

    def _graph_impact_recommendations(self, query: str, limit: int = 5) -> list[dict[str, Any]]:
        if not query.strip() or not self.sqlite:
            return []
        try:
            merged: dict[str, dict[str, Any]] = {}
            for candidate in self._graph_query_candidates(query):
                for item in self.sqlite.impact_files(candidate, limit=limit):
                    file = self._normalize_project_relpath(str(item.get("file") or ""))
                    bucket = merged.setdefault(file, {"file": file, "matches": []})
                    seen_matches = {
                        (
                            match.get("match"),
                            match.get("kind"),
                            int(match.get("line") or 0),
                            match.get("language"),
                        )
                        for match in bucket["matches"]
                    }
                    for match in item.get("matches") or []:
                        match = dict(match)
                        match["file"] = file
                        match_key = (
                            match.get("match"),
                            match.get("kind"),
                            int(match.get("line") or 0),
                            match.get("language"),
                        )
                        if match_key in seen_matches:
                            continue
                        seen_matches.add(match_key)
                        bucket["matches"].append(match)
                    if len(merged) >= limit:
                        return list(merged.values())[:limit]
            return list(merged.values())[:limit]
        except Exception:
            return []

    def _graph_query_candidates(self, query: str) -> list[str]:
        stripped = query.strip()
        candidates: list[str] = [stripped] if stripped and not re.search(r"\s", stripped) else []
        symbol_like: list[str] = []
        other_tokens: list[str] = []
        for token in re.split(r"[\s/\\:.,;(){}\[\]`'\"]+", stripped):
            token = token.strip()
            if len(token) < 2:
                continue
            if self._is_graph_query_noise_token(token):
                continue
            if re.search(r"[A-Z_]", token) or re.search(r"\d", token):
                symbol_like.append(token)
            else:
                other_tokens.append(token)
        for token in symbol_like + other_tokens:
            if token not in candidates:
                candidates.append(token)
        return candidates[:8]

    def _is_graph_query_noise_token(self, token: str) -> bool:
        lowered = token.lower()
        if lowered in GRAPH_QUERY_TOKEN_STOP_WORDS and token == lowered:
            return True
        if lowered.startswith("."):
            return True
        return False

    def _resolve_thread_session(
        self,
        *,
        thread_id: str,
        lifecycle_phase: str,
        task: str,
        session_id_hint: str | None,
        agent_role: str,
        parent_session_id: str | None,
        source: str,
    ) -> tuple[SessionRecord, dict[str, Any]]:
        self.init()
        with file_lock(self.lock_path):
            thread_index = self._load_thread_index()
            existing = thread_index["threads"].get(thread_id)
            resolved: SessionRecord | None = None
            state = "created"
            reset_reason = None

            if existing:
                try:
                    if existing.get("project_root") != str(self.project_root):
                        raise ValueError("project_root_mismatch")
                    resolved = self._load_session(existing["session_id"])
                    if lifecycle_phase != "wrap_up" and resolved.status != "active":
                        raise ValueError("session_not_active")
                    state = "reused"
                except (FileNotFoundError, KeyError, ValueError, json.JSONDecodeError):
                    reset_reason = "invalid_binding"
                    resolved = None

            if not resolved and session_id_hint:
                try:
                    candidate = self._load_session(session_id_hint)
                    if candidate.project_root == str(self.project_root):
                        resolved = candidate
                        state = "reset" if existing else "created"
                except (FileNotFoundError, json.JSONDecodeError):
                    resolved = None

            if not resolved:
                resolved = self._create_session_record(
                    task,
                    agent_role=agent_role,
                    parent_session_id=parent_session_id,
                    source=source,
                    metadata={"thread_id": thread_id},
                )
                self._save_session_unlocked(resolved)
                state = "reset" if existing else "created"

            thread_index["threads"][thread_id] = {
                "session_id": resolved.session_id,
                "project_root": str(self.project_root),
                "task": resolved.task,
                "status": resolved.status,
                "updated_at": _now(),
            }
            self._save_thread_index_unlocked(thread_index)
            info = {"state": state, "thread_id": thread_id, "session_id": resolved.session_id}
            if reset_reason:
                info["reason"] = reset_reason
            return resolved, info

    def _load_thread_index(self) -> dict[str, Any]:
        self.init()
        try:
            data = load_json(self.thread_index_path)
        except (FileNotFoundError, json.JSONDecodeError):
            data = {"threads": {}, "updated_at": _now()}
        data.setdefault("threads", {})
        return data

    def _save_thread_index(self, data: dict[str, Any]) -> None:
        with file_lock(self.lock_path):
            self._save_thread_index_unlocked(data)

    def _save_thread_index_unlocked(self, data: dict[str, Any]) -> None:
        data["updated_at"] = _now()
        atomic_write_json(self.thread_index_path, data)

    def verify_effect(self, scenario: str = "full", output_format: str = "json") -> str:
        before_stats = json.loads(self.stats("json"))
        before_report = json.loads(self.report("json"))
        scenario_result = self._run_verification_scenario(scenario)
        after_stats = json.loads(self.stats("json"))
        after_report = json.loads(self.report("json"))
        payload = {
            "scenario": scenario,
            "baseline": {
                "stats": before_stats,
                "report": before_report,
            },
            "scenario_result": scenario_result,
            "after": {
                "stats": after_stats,
                "report": after_report,
            },
            "delta": {
                "chunks": after_stats["chunks"] - before_stats["chunks"],
                "hit_rate": after_stats["hit_rate"] - before_stats["hit_rate"],
                "auto_write_success_rate": after_stats["auto_write_success_rate"] - before_stats["auto_write_success_rate"],
                "estimated_saved_tokens_total": after_stats["estimated_saved_tokens_total"] - before_stats["estimated_saved_tokens_total"],
                "effectiveness": self._effectiveness_delta(
                    before_stats.get("effectiveness_summary", {}),
                    after_stats.get("effectiveness_summary", {}),
                ),
            },
        }
        if output_format == "json":
            return json.dumps(payload, indent=2, ensure_ascii=False) + "\n"
        lines = [
            f"scenario: {scenario}",
            f"chunks_delta: {payload['delta']['chunks']}",
            f"hit_rate_delta: {payload['delta']['hit_rate']:.3f}",
            f"auto_write_success_rate_delta: {payload['delta']['auto_write_success_rate']:.3f}",
            f"estimated_saved_tokens_total_delta: {payload['delta']['estimated_saved_tokens_total']}",
            f"effectiveness_delta: {json.dumps(payload['delta']['effectiveness'], ensure_ascii=False, sort_keys=True)}",
            f"scenario_result: {json.dumps(self._compact_verify_scenario_result(scenario_result), ensure_ascii=False, sort_keys=True)}",
        ]
        return "\n".join(lines) + "\n"

    def _compact_verify_scenario_result(self, scenario_result: dict[str, Any]) -> dict[str, Any]:
        noisy_keys = {"start", "observe", "wrap"}
        compact: dict[str, Any] = {}
        for key, value in scenario_result.items():
            if key in noisy_keys:
                continue
            if isinstance(value, (str, int, float, bool)) or value is None:
                compact[key] = value
            elif isinstance(value, list):
                compact[key] = value[:5]
            elif isinstance(value, dict):
                nested = {
                    nested_key: nested_value
                    for nested_key, nested_value in value.items()
                    if isinstance(nested_value, (str, int, float, bool)) or nested_value is None
                }
                if nested:
                    compact[key] = nested
        return compact

    def _effectiveness_delta(self, before: dict[str, Any], after: dict[str, Any]) -> dict[str, Any]:
        numeric_keys = {
            "read_plan_recommendation_rate",
            "read_plan_observed_adoption_rate",
            "estimated_saved_tokens_total",
            "repeated_read_reduction_estimate",
            "injected_tokens_estimate",
            "replaced_source_tokens_estimate",
            "context_reduction_ratio",
            "noise_score",
            "stale_suppression_count",
            "experience_leaf_reuse_count",
            "pitfall_reuse_count",
        }
        delta: dict[str, Any] = {}
        for key in numeric_keys:
            delta[key] = float(after.get(key, 0.0) or 0.0) - float(before.get(key, 0.0) or 0.0)
        if before.get("cache_trust") != after.get("cache_trust"):
            delta["cache_trust_change"] = {"before": before.get("cache_trust"), "after": after.get("cache_trust")}
        if before.get("saved_token_estimate_quality") != after.get("saved_token_estimate_quality"):
            delta["saved_token_estimate_quality_change"] = {
                "before": before.get("saved_token_estimate_quality"),
                "after": after.get("saved_token_estimate_quality"),
            }
        return delta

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
                if 3 <= len(token) <= 32 and token not in AUTO_TAG_STOP_WORDS:
                    tokens.add(token)
        max_tags = min(8, max(3, len(files)))
        return sorted(tokens)[:max_tags]
    def _generate_summary(self, files: list[str], tags: list[str]) -> str:
        head = ", ".join(files[:3])
        tail = f"tags: {', '.join(tags[:5])}" if tags else "no tags"
        return sanitize_summary(f"Exploration covers {head}. {tail}.")

    def _normalized_task_name(self, task: str, files: list[str]) -> str:
        normalized = (task or "").strip()
        if normalized and normalized.lower() not in {"observe", "auto", "task", "explore"}:
            return normalized
        groups = self._group_files_for_summary(files)
        if groups:
            head = ", ".join(f"{name}({count})" for name, count in groups[:3])
            return f"Inspect {head}"
        if files:
            return f"Inspect {', '.join(files[:2])}"
        return "Inspect captured exploration"

    def _group_files_for_summary(self, files: list[str]) -> list[tuple[str, int]]:
        buckets: dict[str, int] = {}
        for file in files:
            path = Path(file)
            top = path.parts[0] if path.parts else "."
            if top in {"src", "config", "schemas", "tests", "docs"}:
                key = top
            elif path.suffix:
                key = path.suffix.lstrip(".")
            else:
                key = "misc"
            buckets[key] = buckets.get(key, 0) + 1
        return sorted(buckets.items(), key=lambda item: (-item[1], item[0]))

    def _auto_capture_summary(self, files: list[str], source: str, metadata: dict[str, Any]) -> str:
        groups = self._group_files_for_summary(files)
        if groups:
            focus = ", ".join(f"{name}({count})" for name, count in groups[:3])
        else:
            focus = ", ".join(files[:3]) if files else "no files"
        capture_mode = metadata.get("capture_mode", "session")
        event_counts = metadata.get("event_counts", {})
        lookup_hits = event_counts.get("lookup", 0)
        search_hits = event_counts.get("search", 0)
        enriched_parts = []
        if lookup_hits:
            enriched_parts.append(f"{lookup_hits} prior cache hit{'s' if lookup_hits > 1 else ''}")
        if search_hits:
            enriched_parts.append(f"{search_hits} search{'es' if search_hits > 1 else ''}")
        extra = f" (found {', '.join(enriched_parts)})" if enriched_parts else ""
        return sanitize_summary(
            f"Auto-captured exploration from {source} via {capture_mode}. "
            f"Coverage: {focus}.{extra}"
        )
    def _is_auto_capture_candidate(self, relpath: str) -> bool:
        path = Path(relpath)
        suffix = path.suffix.lower()
        stem = path.stem.lower()
        parts = {part.lower() for part in path.parts}
        if stem in AUTO_CAPTURE_IGNORED_NAMES:
            return False
        if parts & AUTO_CAPTURE_IGNORED_PARTS:
            return False
        if suffix in AUTO_CAPTURE_EXCLUDED_DOC_EXTENSIONS:
            return False
        if suffix:
            return suffix in AUTO_CAPTURE_CODE_EXTENSIONS or suffix in AUTO_CAPTURE_DOC_EXTENSIONS
        return any(token in stem for token in ("dockerfile", "makefile", "justfile"))

    def _count_tokens(self, text: str) -> int:
        """Rough token estimate: chars / 4, capped per-file at 2000."""
        return min(len(text) // 4, 2000)

    def _estimate_file_tokens(self, relpath: str) -> int:
        """Estimate tokens for a file by reading its content or falling back to file size."""
        try:
            content = Path(self.project_root, relpath).read_text(encoding="utf-8")
            return self._count_tokens(content)
        except (OSError, UnicodeDecodeError):
            try:
                size = Path(self.project_root, relpath).stat().st_size
                return min(size // 4, 2000)
            except OSError:
                return 0

    def _classify_file(self, relpath: str) -> str:
        """Classify a file as 'code', 'doc', or 'other'."""
        path = Path(relpath)
        suffix = path.suffix.lower()
        if suffix in AUTO_CAPTURE_CODE_EXTENSIONS:
            return "code"
        if suffix in AUTO_CAPTURE_DOC_EXTENSIONS:
            return "doc"
        if suffix:
            return "other"
        stem = path.stem.lower()
        if any(token in stem for token in ("dockerfile", "makefile", "justfile")):
            return "code"
        return "other"

    def _auto_capture_reason(self, session: SessionRecord, files: list[str]) -> dict[str, Any]:
        event_counts: dict[str, int] = {}
        for event in session.events:
            etype = event.get("type", "event")
            event_counts[etype] = event_counts.get(etype, 0) + 1
        filtered_files = [file for file in files if self._is_auto_capture_candidate(file)]
        unique_dirs = {Path(f).parent.as_posix().lstrip("./") or "." for f in filtered_files}

        # Count repeated reads from events (session.files is already deduped)
        read_counts: dict[str, int] = {}
        for event in session.events:
            if event.get("type") == "read_file":
                path = event.get("payload", {}).get("path", "")
                if path:
                    read_counts[path] = read_counts.get(path, 0) + 1
        repeated_focus = sum(1 for count in read_counts.values() if count > 1)

        lookup_count = event_counts.get("lookup", 0)
        search_count = event_counts.get("search", 0)
        read_count = event_counts.get("read_file", 0) + event_counts.get("read", 0)
        task_wrapup = event_counts.get("task_end", 0) > 0

        total_tokens = sum(self._estimate_file_tokens(f) for f in filtered_files)
        doc_count = sum(1 for f in filtered_files if self._classify_file(f) == "doc")

        confidence = 0.0
        reasons: list[str] = []

        if total_tokens >= 600:
            confidence += 0.45
            reasons.append("enough_tokens")
        elif total_tokens >= 300:
            confidence += 0.40
            reasons.append("moderate_tokens")
        elif len(filtered_files) >= 3:
            confidence += 0.30
            reasons.append("many_files")
        elif len(filtered_files) >= 2:
            confidence += 0.20
            reasons.append("two_files")
        else:
            return {
                "decision": "skip",
                "reason": "insufficient_code_reads",
                "confidence": 0.25,
                "files": filtered_files,
                "event_counts": event_counts,
                "total_tokens": total_tokens,
            }
        if len(unique_dirs) >= 2:
            confidence += 0.2
            reasons.append("multi_dir")
        elif repeated_focus <= 0 and read_count <= 1 and not task_wrapup and lookup_count == 0 and search_count == 0:
            return {
                "decision": "skip",
                "reason": "shallow_single_directory_scan",
                "confidence": 0.35,
                "files": filtered_files,
                "event_counts": event_counts,
                "total_tokens": total_tokens,
            }
        if lookup_count > 0:
            confidence += 0.15
            reasons.append("lookup")
        if search_count > 0:
            confidence += 0.1
            reasons.append("search")
        if event_counts.get("note", 0) > 0:
            confidence += 0.05
            reasons.append("note")
        if task_wrapup:
            confidence += 0.15
            reasons.append("task_end")
        if repeated_focus >= 3:
            confidence += 0.15
            reasons.append("strong_revisit")
        elif repeated_focus >= 1:
            confidence += 0.10
            reasons.append("revisit")
        if doc_count > 0:
            confidence += 0.10
            reasons.append("has_docs")

        return {
            "decision": "write" if confidence >= 0.55 else "skip",
            "reason": "auto_capture_ready" if confidence >= 0.55 else "low_information",
            "confidence": min(confidence, 0.98),
            "files": filtered_files,
            "event_counts": event_counts,
            "signals": reasons,
            "total_tokens": total_tokens,
        }

    def _materialize_leaf_result(
        self,
        *,
        chunk_id: str,
        task: str,
        files: list[str],
        tags: list[str],
        summary: str,
        metadata: dict[str, Any] | None = None,
        events: list[dict[str, Any]] | None = None,
        graph_evidence: dict[str, Any] | None = None,
    ) -> tuple[list[ChunkLeafRecord], dict[str, Any]]:
        """Create fine-grained retrieval leaves for a persisted chunk.

        The chunk remains the durable document; leaves are the retrievable
        semantic units that point back to anchors inside that document.
        """
        source_kind, source_root = self._source_scope_for_files(files)
        base_metadata = dict(metadata or {})
        graph_evidence = graph_evidence or {}
        leaves: list[ChunkLeafRecord] = [
            ChunkLeafRecord(
                id=f"{chunk_id}--summary",
                chunk_id=chunk_id,
                anchor="summary",
                title="Summary",
                kind="summary",
                source_kind=source_kind,
                source_root=source_root,
                files=files,
                tags=tags,
                summary=summary,
                evidence=f"Task: {task}",
                metadata=dict(base_metadata),
            )
        ]
        for file in files:
            file_source_kind, file_source_root = self._source_scope_for_files([file])
            leaf_id = f"{chunk_id}--file-{self._signature([file])}"
            file_graph = self._leaf_graph_metadata([file], graph_evidence)
            file_metadata = {**base_metadata, **file_graph} if file_graph else dict(base_metadata)
            file_graph_note = self._graph_evidence_note(file_graph)
            leaves.append(
                ChunkLeafRecord(
                    id=leaf_id,
                    chunk_id=chunk_id,
                    anchor=f"file-{slugify(file) or self._signature([file])}",
                    title=file,
                    kind="file",
                    source_kind=file_source_kind,
                    source_root=file_source_root,
                    files=[file],
                    symbols=self._graph_symbol_names(file_graph),
                    tags=tags,
                    summary=f"{file} was part of exploration for: {summary}",
                    evidence=f"Task: {task}" + (f"; Graph evidence: {file_graph_note}" if file_graph_note else ""),
                    metadata=file_metadata,
                )
            )
        for directory, dir_files in self._module_leaf_groups(files).items():
            module_source_kind, module_source_root = self._source_scope_for_files(dir_files)
            module_graph = self._leaf_graph_metadata(dir_files, graph_evidence)
            module_metadata = {**base_metadata, **module_graph} if module_graph else dict(base_metadata)
            module_graph_note = self._graph_evidence_note(module_graph)
            leaves.append(
                ChunkLeafRecord(
                    id=f"{chunk_id}--module-{self._signature(dir_files)}",
                    chunk_id=chunk_id,
                    anchor=f"module-{slugify(directory) or self._signature(dir_files)}",
                    title=directory,
                    kind="module",
                    source_kind=module_source_kind,
                    source_root=module_source_root,
                    files=dir_files,
                    symbols=self._graph_symbol_names(module_graph),
                    tags=tags,
                    summary=f"Module `{directory}` participated in exploration for: {summary}",
                    evidence=f"Task: {task}" + (f"; Graph evidence: {module_graph_note}" if module_graph_note else ""),
                    metadata=module_metadata,
                )
            )
        for idx, command in enumerate(self._extract_test_commands(events or []), start=1):
            leaves.append(
                ChunkLeafRecord(
                    id=f"{chunk_id}--test-{idx}",
                    chunk_id=chunk_id,
                    anchor=f"test-{idx}",
                    title=f"Test command {idx}",
                    kind="test",
                    source_kind=source_kind,
                    source_root=source_root,
                    files=files,
                    tags=sorted(set(tags + ["test"])),
                    summary=f"Validation command used during exploration: {command}",
                    evidence=command,
                    metadata=dict(base_metadata),
                )
            )
        if self._summary_has_decision_signal(summary):
            leaves.append(
                ChunkLeafRecord(
                    id=f"{chunk_id}--decision",
                    chunk_id=chunk_id,
                    anchor="decision",
                    title="Decision / constraints",
                    kind="decision",
                    source_kind=source_kind,
                    source_root=source_root,
                    files=files,
                    tags=sorted(set(tags + ["decision"])),
                    summary=summary,
                    evidence=f"Task: {task}",
                    metadata=dict(base_metadata),
                )
            )
        leaves.extend(
            self._extract_experience_leaves(
                chunk_id=chunk_id,
                task=task,
                files=files,
                tags=tags,
                summary=summary,
                events=events or [],
                source_kind=source_kind,
                source_root=source_root,
                base_metadata=base_metadata,
            )
        )
        leaves, skipped = self._filter_and_dedupe_leaves(leaves)
        graph_stats = {
            "graph_files_indexed": int(graph_evidence.get("graph_files_indexed", 0) or 0),
            "graph_symbols_attached": int(graph_evidence.get("graph_symbols_attached", 0) or 0),
            "graph_imports_attached": int(graph_evidence.get("graph_imports_attached", 0) or 0),
            "graph_references_attached": int(graph_evidence.get("graph_references_attached", 0) or 0),
        }
        return leaves, {
            "leaves_written": len(leaves),
            "leaves_skipped": skipped,
            "leaf_kinds": sorted({leaf.kind for leaf in leaves}),
            "read_plan_ready": bool(leaves),
            **graph_stats,
        }

    def _leaf_graph_metadata(self, files: list[str], graph_evidence: dict[str, Any]) -> dict[str, Any]:
        facts_by_file = graph_evidence.get("facts") or {}
        symbols: list[dict[str, Any]] = []
        imports: list[dict[str, Any]] = []
        references: list[dict[str, Any]] = []
        for file in files:
            facts = facts_by_file.get(file) or {}
            symbols.extend(facts.get("symbols", []))
            imports.extend(facts.get("imports", []))
            references.extend(facts.get("references", []))
        if not symbols and not imports and not references:
            return {}
        return {
            "graph_symbols": symbols[:GRAPH_LEAF_EVIDENCE_LIMIT],
            "graph_imports": imports[:GRAPH_LEAF_EVIDENCE_LIMIT],
            "graph_references": references[:GRAPH_LEAF_EVIDENCE_LIMIT],
        }

    def _graph_evidence_note(self, graph_metadata: dict[str, Any]) -> str:
        if not graph_metadata:
            return ""
        counts = {
            "symbols": len(graph_metadata.get("graph_symbols", [])),
            "imports": len(graph_metadata.get("graph_imports", [])),
            "references": len(graph_metadata.get("graph_references", [])),
        }
        parts = [f"{value} {name}" for name, value in counts.items() if value]
        return ", ".join(parts)

    def _graph_symbol_names(self, graph_metadata: dict[str, Any]) -> list[str]:
        names: list[str] = []
        for symbol in graph_metadata.get("graph_symbols", []):
            name = symbol.get("qualname") or symbol.get("name")
            if name:
                names.append(str(name))
        return sorted(set(names))

    def _extract_experience_leaves(
        self,
        *,
        chunk_id: str,
        task: str,
        files: list[str],
        tags: list[str],
        summary: str,
        events: list[dict[str, Any]],
        source_kind: str,
        source_root: str,
        base_metadata: dict[str, Any],
    ) -> list[ChunkLeafRecord]:
        candidates: list[dict[str, Any]] = []
        for source, text in self._experience_source_texts(summary, events):
            for sentence in self._experience_sentences(text):
                candidate = self._experience_candidate_from_sentence(sentence, source=source)
                if candidate:
                    candidates.append(candidate)
        for command in self._extract_test_commands(events):
            candidates.append(
                {
                    "kind": "test_hint",
                    "summary": f"Run `{command}` to validate related changes.",
                    "evidence": f"Event command: {command}",
                    "applicability": "When touching the explored files or behavior.",
                    "validation_hint": command,
                    "confidence": "high",
                }
            )

        leaves: list[ChunkLeafRecord] = []
        seen: set[tuple[str, str]] = set()
        for candidate in candidates:
            kind = str(candidate["kind"])
            candidate_summary = sanitize_summary(str(candidate["summary"]))
            key = (kind, self._normalize_leaf_summary(candidate_summary))
            if kind not in EXPERIENCE_LEAF_KINDS or key in seen:
                continue
            seen.add(key)
            idx = len(leaves) + 1
            metadata = dict(base_metadata)
            metadata.update(
                {
                    "applicability": candidate.get("applicability") or f"Tasks related to: {task}",
                    "confidence": candidate.get("confidence") or "medium",
                    "quality_state": "fresh",
                    "validation_hint": candidate.get("validation_hint") or "Re-read the cited files before relying on this hint.",
                }
            )
            leaves.append(
                ChunkLeafRecord(
                    id=f"{chunk_id}--{kind}-{idx}-{self._signature([kind, candidate_summary])[:8]}",
                    chunk_id=chunk_id,
                    anchor=f"{kind}-{idx}",
                    title=self._experience_leaf_title(kind),
                    kind=kind,
                    source_kind=source_kind,
                    source_root=source_root,
                    files=files,
                    tags=sorted(set(tags + ["experience", kind])),
                    summary=candidate_summary,
                    evidence=str(candidate.get("evidence") or f"Task: {task}"),
                    metadata=metadata,
                )
            )
            if len(leaves) >= 8:
                break
        return leaves

    def _experience_source_texts(self, summary: str, events: list[dict[str, Any]]) -> list[tuple[str, str]]:
        texts: list[tuple[str, str]] = []
        if summary.strip():
            texts.append(("summary", summary))
        for event in events:
            payload = event.get("payload") or {}
            if not isinstance(payload, dict):
                continue
            values = [
                payload.get("summary"),
                payload.get("message"),
                payload.get("body"),
                payload.get("command"),
                payload.get("cmd"),
                payload.get("error"),
            ]
            text = " ".join(str(value) for value in values if value).strip()
            if text:
                texts.append((str(event.get("type") or "event"), text))
        return texts

    def _experience_sentences(self, text: str) -> list[str]:
        stripped = strip_private_blocks(text)
        parts = re.split(r"(?:\n+|[.;]\s+|(?:^|\n)\s*[-*]\s+)", stripped)
        sentences: list[str] = []
        for part in parts:
            sentence = re.sub(r"\s+", " ", part).strip(" -\t\r\n")
            if len(sentence) >= 20:
                sentences.append(sentence)
        return sentences[:12]

    def _experience_candidate_from_sentence(self, sentence: str, *, source: str) -> dict[str, Any] | None:
        lowered = sentence.lower()
        evidence = f"{source}: {sentence}"
        if (
            re.search(r"\b(tried|attempted)\b.*\b(failed|did not work|didn't work|does not work|doesn't work)\b", lowered)
            or re.search(r"\bfailed attempt\b", lowered)
            or re.search(r"\b(?:failed|fails)\b.*\bbecause\b", lowered)
        ):
            return {
                "kind": "failed_attempt",
                "summary": f"Failed attempt: {sentence}",
                "evidence": evidence,
                "applicability": "When considering the same implementation path.",
                "validation_hint": "Verify the failure still applies before avoiding this path.",
                "confidence": "high",
            }
        if re.search(r"\b(do not|don't|avoid|skip)\b.*\b(unless|except when)\b", lowered):
            return {
                "kind": "negative_hint",
                "summary": f"Negative hint: {sentence}",
                "evidence": evidence,
                "applicability": "Defer this path unless the stated condition is met.",
                "validation_hint": "Check whether the exception condition now applies.",
                "confidence": "high",
            }
        if re.search(r"\b(must preserve|must keep|must remain|never change|invariant)\b", lowered):
            return {
                "kind": "invariant",
                "summary": f"Invariant: {sentence}",
                "evidence": evidence,
                "applicability": "When changing the explored files or behavior.",
                "validation_hint": "Run focused tests or inspect callers to confirm the invariant still holds.",
                "confidence": "high",
            }
        if re.search(r"\b(pitfall|gotcha|fragile|be careful|watch out|trap)\b", lowered):
            return {
                "kind": "pitfall",
                "summary": f"Pitfall: {sentence}",
                "evidence": evidence,
                "applicability": "When working in this area again.",
                "validation_hint": "Re-read the cited files and verify the constraint before editing.",
                "confidence": "medium",
            }
        if re.search(r"\b(start|begin|look first)\b.*\b(in|with|at)\b", lowered):
            return {
                "kind": "scope_hint",
                "summary": f"Scope hint: {sentence}",
                "evidence": evidence,
                "applicability": "When localizing similar work.",
                "validation_hint": "Use this as the first read, then confirm with current code.",
                "confidence": "medium",
            }
        if re.search(r"\brun\b.*\b(after|when|before)\b.*\b(touching|changing|editing|release|verify|validate)\b", lowered):
            return {
                "kind": "test_hint",
                "summary": f"Test hint: {sentence}",
                "evidence": evidence,
                "applicability": "When making the described change.",
                "validation_hint": sentence,
                "confidence": "medium",
            }
        return None

    def _experience_leaf_title(self, kind: str) -> str:
        titles = {
            "orientation": "Orientation",
            "scope_hint": "Scope hint",
            "negative_hint": "Negative hint",
            "pitfall": "Pitfall",
            "failed_attempt": "Failed attempt",
            "invariant": "Invariant",
            "test_hint": "Test hint",
        }
        return titles.get(kind, kind.replace("_", " ").title())

    def _filter_and_dedupe_leaves(self, leaves: list[ChunkLeafRecord]) -> tuple[list[ChunkLeafRecord], int]:
        filtered: list[ChunkLeafRecord] = []
        skipped = 0
        seen: set[tuple[str, str, tuple[str, ...], str]] = set()
        for leaf in leaves:
            if not self._leaf_has_quality(leaf):
                skipped += 1
                continue
            key = (
                leaf.kind,
                leaf.source_root,
                tuple(sorted(leaf.files)),
                self._normalize_leaf_summary(leaf.summary),
            )
            if key in seen:
                skipped += 1
                continue
            seen.add(key)
            filtered.append(leaf)
        return filtered, skipped

    def _leaf_has_quality(self, leaf: ChunkLeafRecord) -> bool:
        if not leaf.summary or len(leaf.summary.strip()) < 20:
            return False
        if leaf.kind != "summary" and not leaf.files:
            return False
        if leaf.kind == "test" and not leaf.evidence.strip():
            return False
        if leaf.kind == "decision" and not self._summary_has_decision_signal(leaf.summary):
            return False
        return True

    def _normalize_leaf_summary(self, summary: str) -> str:
        return re.sub(r"\s+", " ", summary.strip().lower())[:240]

    def _module_leaf_groups(self, files: list[str]) -> dict[str, list[str]]:
        groups: dict[str, list[str]] = {}
        for file in files:
            directory = Path(file).parent.as_posix().lstrip("./") or "."
            groups.setdefault(directory, []).append(file)
        return {directory: sorted(group_files) for directory, group_files in groups.items()}

    def _extract_test_commands(self, events: list[dict[str, Any]]) -> list[str]:
        commands: list[str] = []
        markers = ("pytest", " unittest", "npm test", "pnpm test", "yarn test", "cargo test", "go test", "docs check")
        for event in events:
            payload = event.get("payload") or {}
            if not isinstance(payload, dict):
                continue
            values = [
                str(payload.get("command") or ""),
                str(payload.get("cmd") or ""),
                str(payload.get("message") or ""),
            ]
            text = " ".join(value for value in values if value).strip()
            lower = f" {text.lower()}"
            if text and any(marker in lower for marker in markers):
                commands.append(sanitize_summary(text))
        deduped: list[str] = []
        for command in commands:
            if command not in deduped:
                deduped.append(command)
        return deduped[:5]

    def _summary_has_decision_signal(self, summary: str) -> bool:
        lowered = summary.lower()
        signals = (
            "decision", "decide", "decided", "constraint", "must", "should",
            "default", "选择", "决定", "约束", "必须", "默认", "策略",
        )
        return any(signal in lowered for signal in signals)

    def _source_scope_for_files(self, files: list[str]) -> tuple[str, str]:
        if not files:
            return "workspace", "."
        first_parts = Path(files[0]).parts
        if first_parts and first_parts[0] in {"research_repos", "reference_repos", "references", "external"}:
            if len(first_parts) >= 2:
                return "reference", f"{first_parts[0]}/{first_parts[1]}"
            return "reference", first_parts[0]
        if first_parts and first_parts[0] in {"vendor", "third_party"}:
            return "vendor", first_parts[0]
        return "workspace", "."

    def _render_body(
        self,
        task: str,
        files: list[str],
        tags: list[str],
        summary: str,
        leaves: list[ChunkLeafRecord] | None = None,
    ) -> str:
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
        for leaf in leaves or []:
            lines.extend(
                [
                    "",
                    f"## Leaf: {leaf.title}",
                    f"- id: `{leaf.id}`",
                    f"- anchor: `{leaf.anchor}`",
                    f"- kind: `{leaf.kind}`",
                    f"- source_kind: `{leaf.source_kind}`",
                    f"- source_root: `{leaf.source_root}`",
                ]
            )
            if leaf.files:
                lines.append(f"- files: {', '.join(f'`{file}`' for file in leaf.files)}")
            if leaf.symbols:
                lines.append(f"- symbols: {', '.join(f'`{symbol}`' for symbol in leaf.symbols)}")
            if leaf.summary:
                lines.extend(["", leaf.summary])
            if leaf.evidence:
                lines.extend(["", f"Evidence: {leaf.evidence}"])
        return "\n".join(lines)

    def _parse_sections(self, body: str) -> list[dict[str, Any]]:
        sections: list[dict[str, Any]] = []
        current: dict[str, Any] | None = None
        current_lines: list[str] = []
        for line in body.splitlines():
            if line.startswith("#"):
                if current is not None:
                    current["content"] = "\n".join(current_lines).strip()
                    sections.append(current)
                title = line.lstrip("#").strip()
                current = {
                    "title": title,
                    "slug": self.SECTION_NAME_ALIASES.get(title.lower(), slugify(title) or "section"),
                    "content": "",
                    "children": [],
                }
                current_lines = []
                continue
            if current is None:
                continue
            current_lines.append(line)
        if current is not None:
            current["content"] = "\n".join(current_lines).strip()
            sections.append(current)
        return sections

    def _section_score(self, section: dict[str, Any], query_tokens: set[str]) -> float:
        content = section.get("content", "")
        title = section.get("title", "")
        tokens = set(_tokenize(title)) | set(_tokenize(content))
        overlap = len(query_tokens & tokens)
        if overlap:
            return overlap * 2.5 + min(len(content) / 160.0, 1.0)
        return min(len(content) / 300.0, 0.5)

    def _select_leaf_sections(
        self,
        chunk: ChunkRecord,
        query: str,
        detail_level: int,
        expand_chunk: bool = False,
    ) -> list[dict[str, Any]]:
        body = self._read_chunk_body(chunk)
        sections = self._parse_sections(body)
        if not sections:
            return [{"title": "Body", "slug": "body", "content": body.strip(), "score": 0.0}]
        if detail_level >= 3 or expand_chunk:
            return sections
        query_tokens = set(_tokenize(query))
        scored = [
            (self._section_score(section, query_tokens), idx, section)
            for idx, section in enumerate(sections)
        ]
        scored.sort(key=lambda item: (item[0], -item[1]), reverse=True)
        selected: list[dict[str, Any]] = []
        for score, _, section in scored:
            if not selected:
                selected.append({**section, "score": score})
                continue
            if len(selected) >= 3:
                break
            if score <= 0 and selected[0]["score"] > 0:
                continue
            if score < max(0.35, selected[0]["score"] * 0.45):
                continue
            selected.append({**section, "score": score})
        if not selected:
            selected.append({**scored[0][2], "score": scored[0][0]})
        return selected

    def _render_leaf_excerpt(self, section: dict[str, Any], max_chars: int = 500) -> str:
        content = (section.get("content") or "").strip()
        if not content:
            return ""
        parts = []
        for line in content.splitlines():
            if not line.strip():
                continue
            parts.append(line.strip())
            if len(" ".join(parts)) >= max_chars:
                break
        excerpt = " ".join(parts)
        if len(excerpt) > max_chars:
            excerpt = excerpt[: max_chars - 3].rstrip() + "..."
        return excerpt

    def _render_leaf_body(self, section: dict[str, Any], max_chars: int = 3000) -> str:
        content = (section.get("content") or "").strip()
        if len(content) <= max_chars:
            return content
        return content[: max_chars - 3].rstrip() + "..."

    def _find_existing_by_signature(self, index: IndexData, signature: str) -> ChunkRecord | None:
        for chunk in index.chunks.values():
            if self._signature(chunk.files) == signature:
                return chunk
        return None

    def _read_chunk_body(self, chunk: ChunkRecord) -> str:
        if self._lookup_body_cache is not None and chunk.id in self._lookup_body_cache:
            return self._lookup_body_cache[chunk.id]
        path = self.project_root / chunk.path
        if not path.exists():
            body = "# Summary\n(Missing chunk file)"
        else:
            frontmatter, body = parse_markdown_frontmatter(path.read_text(encoding="utf-8"))
            body = body or "# Summary\n(Empty)"
        if self._lookup_body_cache is not None:
            self._lookup_body_cache[chunk.id] = body
        return body

    def _chunk_summary(self, chunk: ChunkRecord) -> str:
        if self._lookup_summary_cache is not None and chunk.id in self._lookup_summary_cache:
            return self._lookup_summary_cache[chunk.id]
        body = self._read_chunk_body(chunk)
        for line in body.splitlines():
            if line.strip() and not line.startswith("#"):
                summary = line.strip()
                break
        else:
            summary = ""
        if self._lookup_summary_cache is not None:
            self._lookup_summary_cache[chunk.id] = summary
        return summary

    def _select_benchmark_chunk(self, chunks: list[ChunkRecord]) -> ChunkRecord | None:
        eligible = [chunk for chunk in chunks if self._freshness_status(chunk) != "missing"]
        if not eligible:
            return None
        eligible.sort(
            key=lambda chunk: (
                chunk.access_count,
                self._estimate_source_chars(chunk),
                -len(chunk.files),
            ),
            reverse=True,
        )
        return eligible[0]

    def _select_with_budget(
        self,
        candidates: list[tuple[float, ChunkRecord, str]],
        *,
        max_chunks: int,
        max_chars: int = 8000,
        max_per_chunk_chars: int = 3000,
        detail_level: int = 1,
        expand_chunk_ids: list[str] | None = None,
    ) -> tuple[list[tuple[float, ChunkRecord, str]], dict[str, Any], list[dict[str, Any]]]:
        selected: list[tuple[float, ChunkRecord, str]] = []
        expand_chunk_ids = expand_chunk_ids or []
        trace: dict[str, Any] = {
            "budget": {
                "max_chunks": max_chunks,
                "max_chars": max_chars,
                "max_per_chunk_chars": max_per_chunk_chars,
                "detail_level": detail_level,
            },
            "decisions": [],
        }
        used_chars = 0
        extras: list[dict[str, Any]] = []
        for score, chunk, status in candidates:
            if len(selected) >= max_chunks:
                extras.append(
                    {
                        "id": chunk.id,
                        "status": status,
                        "freshness_status": status,
                        "score": score,
                        "reason": self._chunk_reason(chunk, "", status),
                        "citation_uri": self._chunk_citation_uri(chunk.id),
                        "injectable": False,
                        "suppressed_by": "budget",
                    }
                )
                trace["decisions"].append({"chunk_id": chunk.id, "action": "skip", "reason": "max_chunks"})
                continue
            body = self._read_chunk_body(chunk) if detail_level >= 3 or chunk.id in expand_chunk_ids else self._chunk_excerpt(chunk, max_chars=max_per_chunk_chars)
            body_chars = min(len(body), max_per_chunk_chars)
            projected = used_chars + body_chars
            if projected > max_chars and selected:
                extras.append(
                    {
                        "id": chunk.id,
                        "status": status,
                        "freshness_status": status,
                        "score": score,
                        "reason": self._chunk_reason(chunk, "", status),
                        "citation_uri": self._chunk_citation_uri(chunk.id),
                        "injectable": False,
                        "suppressed_by": "budget",
                    }
                )
                trace["decisions"].append({"chunk_id": chunk.id, "action": "skip", "reason": "max_chars"})
                continue
            selected.append((score, chunk, status))
            used_chars += body_chars
            trace["decisions"].append(
                {
                    "chunk_id": chunk.id,
                    "action": "include",
                    "status": status,
                    "score": score,
                    "body_chars": body_chars,
                    "used_chars": used_chars,
                }
            )
        trace["final"] = {"selected_chunks": len(selected), "used_chars": used_chars, "more_candidates": len(extras)}
        return selected, trace, extras

    def _build_leaf_trace(
        self,
        selected: list[tuple[float, ChunkRecord, str]],
        query: str,
        detail_level: int,
        expand_chunk_ids: list[str],
    ) -> dict[str, list[dict[str, Any]]]:
        leaf_trace: dict[str, list[dict[str, Any]]] = {}
        for _, chunk, _ in selected:
            sections = self._select_leaf_sections(
                chunk,
                query,
                detail_level,
                expand_chunk=chunk.id in expand_chunk_ids,
            )
            leaf_trace[chunk.id] = [
                {
                    "title": section["title"],
                    "slug": section["slug"],
                    "score": section.get("score", 0.0),
                    "excerpt": self._render_leaf_excerpt(section),
                    "expanded": detail_level >= 3 or chunk.id in expand_chunk_ids,
                }
                for section in sections
            ]
        return leaf_trace

    def _apply_injection_policy(
        self,
        candidates: list[tuple[float, ChunkRecord, str]],
        *,
        query: str,
        inject_policy: str,
        workspace_mode: str,
    ) -> tuple[list[tuple[float, ChunkRecord, str]], list[dict[str, Any]]]:
        relation_map = self.relations.relation_map_for_chunks([chunk.id for _, chunk, _ in candidates])
        injectables: list[tuple[float, ChunkRecord, str]] = []
        suppressed: list[dict[str, Any]] = []
        top_score = candidates[0][0] if candidates else 0.0
        duplicate_winners = self._choose_duplicate_winners(candidates, relation_map)

        for score, chunk, status in candidates:
            suppression = self._suppression_reason(
                chunk,
                status,
                score,
                top_score,
                inject_policy,
                workspace_mode,
                relation_map.get(chunk.id, []),
                duplicate_winners,
                query=query,
            )
            if suppression is None:
                injectables.append((score, chunk, status))
                continue
            suppressed.append(
                {
                    "id": chunk.id,
                    "path": chunk.path,
                    "status": status,
                    "freshness_status": status,
                    "score": score,
                    "files": chunk.files,
                    "tags": chunk.tags,
                    "summary": self._chunk_summary(chunk),
                    "citation_uri": self._chunk_citation_uri(chunk.id),
                    "injectable": False,
                    "suppressed_by": suppression,
                    "reason": self._chunk_reason(chunk, query, status),
                }
            )
        return injectables, suppressed

    def _suppression_reason(
        self,
        chunk: ChunkRecord,
        status: str,
        score: float,
        top_score: float,
        inject_policy: str,
        workspace_mode: str,
        relations,
        duplicate_winners: set[str],
        *,
        query: str,
    ) -> str | None:
        if self._is_low_quality_chunk(chunk):
            return "low_quality"
        if self._should_force_stale_suppression(chunk, workspace_mode):
            return "workspace_sensitive"
        if not self._status_allowed_by_policy(status, inject_policy, workspace_mode, chunk):
            return "freshness"
        relation_reason = self._relation_suppression_reason(chunk, relations, duplicate_winners)
        if relation_reason:
            return relation_reason
        if self._is_low_relevance(chunk, score, top_score, query):
            return "low_relevance"
        return None

    def _status_allowed_by_policy(self, status: str, inject_policy: str, workspace_mode: str, chunk: ChunkRecord) -> bool:
        if inject_policy == "include_stale":
            return True
        if inject_policy == "fresh_only":
            return status == "fresh"
        if inject_policy == "fresh_warm_only":
            if workspace_mode == "sensitive" and status in {"warm", "cross_branch"}:
                return False
            return status in {"fresh", "warm"}
        return False

    def _is_low_relevance(self, chunk: ChunkRecord, score: float, top_score: float, query: str) -> bool:
        query_tokens = set(_tokenize(query))
        overlap = self._query_overlap_count(chunk, query_tokens) if query_tokens else 0
        if query_tokens and overlap <= 0:
            return True
        if overlap > 0:
            return False
        if top_score <= 0:
            return False
        if query.strip() and len(_tokenize(query)) >= 2 and score < 1.2:
            return True
        return score < 0.35 or score < top_score * 0.35

    def _query_overlap_count(self, chunk: ChunkRecord, query_tokens: set[str]) -> int:
        chunk_tokens = set(chunk.tags)
        chunk_tokens.update(token for file in chunk.files for token in _tokenize(file))
        chunk_tokens.update(token for directory in chunk.dirs for token in _tokenize(directory))
        chunk_tokens.update(_tokenize(self._chunk_summary(chunk)))
        return len(query_tokens & chunk_tokens)

    def _is_low_quality_chunk(self, chunk: ChunkRecord) -> bool:
        summary = self._chunk_summary(chunk).strip()
        if len(summary) < 12:
            return True
        body = self._read_chunk_body(chunk).strip()
        return not body

    def _should_force_stale_suppression(self, chunk: ChunkRecord, workspace_mode: str) -> bool:
        if workspace_mode != "sensitive":
            return False
        return chunk.invalidated or not chunk.files or not chunk.dirs

    def _relation_suppression_reason(self, chunk: ChunkRecord, relations, duplicate_winners: set[str]) -> str | None:
        for relation in relations:
            if relation.relation == RELATION_CONFLICTS:
                return "conflict"
            if relation.relation == RELATION_SUPERSEDES and relation.source_id == chunk.id:
                return "superseded"
        if chunk.id not in duplicate_winners:
            for relation in relations:
                if relation.relation == RELATION_DUPLICATE:
                    return "duplicate"
        return None

    def _choose_duplicate_winners(self, candidates, relation_map) -> set[str]:
        winners = {chunk.id for _, chunk, _ in candidates}
        best_by_pair: dict[frozenset[str], str] = {}
        chunk_by_id = {chunk.id: chunk for _, chunk, _ in candidates}
        for chunk_id, relations in relation_map.items():
            for relation in relations:
                if relation.relation != RELATION_DUPLICATE:
                    continue
                pair = frozenset({relation.source_id, relation.target_id})
                if len(pair) != 2:
                    continue
                ids = list(pair)
                first = chunk_by_id.get(ids[0])
                second = chunk_by_id.get(ids[1])
                if not first or not second:
                    continue
                winner = self._prefer_chunk(first, second).id
                best_by_pair[pair] = winner
        for pair, winner in best_by_pair.items():
            for chunk_id in pair:
                if chunk_id != winner:
                    winners.discard(chunk_id)
        return winners

    def _prefer_chunk(self, left: ChunkRecord, right: ChunkRecord) -> ChunkRecord:
        left_quality = QUALITY_RANK_ORDER.get((left.metadata or {}).get("quality_rank", ""), 0)
        right_quality = QUALITY_RANK_ORDER.get((right.metadata or {}).get("quality_rank", ""), 0)
        left_summary_len = len(self._chunk_summary(left).strip())
        right_summary_len = len(self._chunk_summary(right).strip())
        left_key = (left_quality, left.access_count, left_summary_len, left.updated_at or "", left.id)
        right_key = (right_quality, right.access_count, right_summary_len, right.updated_at or "", right.id)
        return left if left_key >= right_key else right

    def _budget_suppressed(self, trace: dict[str, Any], extras: list[dict[str, Any]]) -> list[dict[str, Any]]:
        suppressed: list[dict[str, Any]] = []
        decision_map = {item.get("id"): item for item in extras}
        for decision in trace.get("decisions", []):
            if decision.get("action") != "skip":
                continue
            item = decision_map.get(decision.get("chunk_id"))
            if not item:
                continue
            suppressed.append(
                {
                    **item,
                    "injectable": False,
                    "suppressed_by": "budget",
                }
            )
        return suppressed

    def _estimate_source_chars(self, chunk: ChunkRecord) -> int:
        return sum(len(self._safe_read_file(file)) for file in chunk.files)

    def _session_report(self) -> dict[str, Any]:
        sessions = list(self.sessions_dir.glob("*.json"))
        return {
            "count": len(sessions),
            "active": sum(1 for path in sessions if json.loads(path.read_text(encoding="utf-8")).get("status") == "active"),
            "ended": sum(1 for path in sessions if json.loads(path.read_text(encoding="utf-8")).get("status") == "ended"),
        }

    def _duplicate_group_winners(self, duplicate_groups: list[list[str]], index: IndexData) -> list[str]:
        winners: list[str] = []
        for group in duplicate_groups:
            chunks = [index.chunks[item] for item in group if item in index.chunks]
            if not chunks:
                continue
            winner = chunks[0]
            for candidate in chunks[1:]:
                winner = self._prefer_chunk(winner, candidate)
            winners.append(winner.id)
        return winners

    def debug_auto_capture(
        self,
        *,
        session_id: str | None = None,
        events: list[dict[str, Any]] | None = None,
        files: list[str] | None = None,
        source: str = "event-derived",
        task: str = "debug auto capture",
    ) -> dict[str, Any]:
        if session_id:
            session = self._load_session(session_id)
        else:
            session = SessionRecord(
                session_id="debug",
                project_root=str(self.project_root),
                task=task,
                source=source,
                status="ended",
                files=list(files or []),
                events=list(events or []),
                metadata={},
            )
        merged_files = sorted(set(filter_sensitive_paths([_normalize_relpath(f) for f in session.files] + self._collect_files_from_events(session.events))))
        gate = self._auto_capture_reason(session, merged_files)
        return {
            "task": session.task,
            "source": session.source,
            "files": merged_files,
            "decision": gate.get("decision"),
            "reason": gate.get("reason"),
            "confidence": gate.get("confidence"),
            "signals": gate.get("signals", []),
            "event_counts": gate.get("event_counts", {}),
            "total_tokens": gate.get("total_tokens", 0),
        }

    def _safe_read_file(self, relpath: str) -> str:
        path = self.project_root / relpath
        if not path.exists() or not path.is_file():
            return ""
        return path.read_text(encoding="utf-8", errors="replace")

    def _lookup_preview(self, query: str, max_chunks: int = 1) -> str:
        return self.lookup(query, max_chunks=max_chunks, output_format="markdown", detail_level=2, track_access=False)

    def _rank_chunks(self, index: IndexData, query: str) -> list[tuple[float, ChunkRecord, str]]:
        candidates = []
        for chunk in index.chunks.values():
            status = self._freshness_status(chunk)
            score = self._score_chunk(chunk, query, status)
            candidates.append((score, chunk, status))
        candidates.sort(key=lambda item: item[0], reverse=True)
        return candidates

    def _rank_chunks_fts(
        self, index: IndexData, query: str, max_chunks: int = 3
    ) -> list[tuple[float, ChunkRecord, str]]:
        """Rank chunks using FTS5 BM25 when SQLite is available."""
        if not self.sqlite:
            return self._rank_chunks(index, query)

        try:
            fts_results = self.sqlite.search(query, limit=max(max_chunks * 5, 10))
        except Exception:
            return self._rank_chunks(index, query)

        candidates: list[tuple[float, ChunkRecord, str]] = []
        for fts_r in fts_results:
            chunk = index.chunks.get(fts_r.id)
            if not chunk:
                continue
            status = self._freshness_status(chunk)
            score = fts_r.score + self._status_penalty(status)
            score += min(chunk.access_count, 10) * 0.4
            candidates.append((score, chunk, status))

        for chunk_id, chunk in index.chunks.items():
            if chunk_id not in {c[1].id for c in candidates}:
                status = self._freshness_status(chunk)
                score = self._score_chunk(chunk, query, status) * 0.5
                candidates.append((score, chunk, status))

        candidates.sort(key=lambda item: item[0], reverse=True)
        return candidates

    def _status_penalty(self, status: str) -> float:
        return {
            "fresh": 0.0,
            "warm": -0.5,
            "cross_branch": -1.0,
            "dirty_dirs": -2.5,
            "dirty_files": -3.0,
            "invalidated": -5.0,
            "missing": -10.0,
        }.get(status, -1.0)

    def _benchmark_query(self, chunk: ChunkRecord) -> str:
        parts = []
        parts.extend(chunk.tags[:5])
        parts.extend(Path(file).stem for file in chunk.files[:3])
        summary = self._chunk_summary(chunk)
        if summary:
            parts.append(summary)
        return " ".join(parts).strip()

    def _benchmark_sample(self, chunk: ChunkRecord) -> dict[str, Any]:
        query = self._benchmark_query(chunk)
        source_chars = self._estimate_source_chars(chunk)
        lookup_text = self._lookup_preview(query, max_chunks=1)
        lookup_chars = len(lookup_text)
        source_tokens = self._estimate_tokens(source_chars)
        lookup_tokens = self._estimate_tokens(lookup_chars)
        saved_tokens = max(0.0, source_tokens - lookup_tokens)
        savings_percent = 0.0 if source_chars == 0 else max(0.0, (source_chars - lookup_chars) / source_chars * 100)
        return {
            "chunk_id": chunk.id,
            "query": query,
            "source_chars": source_chars,
            "lookup_chars": lookup_chars,
            "estimated_source_tokens": source_tokens,
            "estimated_lookup_tokens": lookup_tokens,
            "estimated_saved_tokens": saved_tokens,
            "estimated_savings_percent": savings_percent,
            "chunk_status": self._freshness_status(chunk),
            "chunk_files": chunk.files,
        }

    def _deepseek_benchmark(
        self,
        sample_report: dict[str, Any],
        *,
        api_key: str,
        model: str,
        base_url: str,
        timeout: float,
    ) -> dict[str, Any]:
        client = DeepSeekClient(api_key=api_key, base_url=base_url, timeout=timeout)
        system_prompt = "You compare cache-backed code exploration context and return a one-line label."
        baseline_context = self._build_baseline_context(sample_report["chunk_files"])
        cached_context = self._lookup_preview(sample_report["query"], max_chunks=1)
        baseline = client.chat_completions(
            model=model,
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": f"Baseline context:\n{baseline_context}\nReturn OK."},
            ],
            max_tokens=8,
            temperature=0.0,
            thinking="disabled",
        )
        cached = client.chat_completions(
            model=model,
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": f"Cached context:\n{cached_context}\nReturn OK."},
            ],
            max_tokens=8,
            temperature=0.0,
            thinking="disabled",
        )
        saved_prompt_tokens = max(0, baseline.usage.prompt_tokens - cached.usage.prompt_tokens)
        savings_percent = 0.0
        if baseline.usage.prompt_tokens:
            savings_percent = saved_prompt_tokens / baseline.usage.prompt_tokens * 100
        return {
            "model": baseline.model,
            "baseline_prompt_tokens": baseline.usage.prompt_tokens,
            "cached_prompt_tokens": cached.usage.prompt_tokens,
            "saved_prompt_tokens": saved_prompt_tokens,
            "savings_percent": savings_percent,
            "baseline_total_tokens": baseline.usage.total_tokens,
            "cached_total_tokens": cached.usage.total_tokens,
        }

    def _build_baseline_context(self, files: list[str]) -> str:
        parts = []
        for file in files:
            content = self._safe_read_file(file)
            if not content:
                continue
            parts.append(f"## {file}\n{content}")
        return "\n\n".join(parts)

    def _build_user_lookup_trace(
        self,
        query: str,
        selected: list[tuple[float, ChunkRecord, str]],
        extras: list[dict[str, Any]],
        detail_level: int,
    ) -> dict[str, Any]:
        if not selected:
            return {
                "reason": "no_match",
                "detail_level": detail_level,
                "selected_chunks": 0,
                "expanded": False,
                "suggested_next_action": "expand_search",
            }
        top_score, top_chunk, top_status = selected[0]
        return {
            "reason": self._chunk_reason(top_chunk, query, top_status),
            "detail_level": detail_level,
            "selected_chunks": len(selected),
            "top_chunk_id": top_chunk.id,
            "top_status": top_status,
            "expanded": detail_level >= 2 or bool(extras),
            "more_candidates": len(extras),
            "score": round(top_score, 3),
            "suggested_next_action": self._suggest_lookup_next_action(selected, extras, detail_level),
        }

    def _suggest_lookup_next_action(
        self,
        selected: list[tuple[float, ChunkRecord, str]],
        extras: list[dict[str, Any]],
        detail_level: int,
    ) -> str:
        if not selected:
            return "expand_search"
        if detail_level < 2:
            return "expand_top_1"
        if extras:
            return "show_more_candidates"
        if detail_level < 3:
            return "deep_expand_top_1"
        return "done"

    def _auto_write_from_session(self, session: SessionRecord, no_cache: bool = False) -> dict[str, Any]:
        files = filter_sensitive_paths([_normalize_relpath(f) for f in session.files])
        if no_cache:
            evidence = self._auto_write_evidence(
                files=files,
                gate={},
                dirty_files=[],
                summary_quality=self._summary_quality(session.summary, files),
            )
            evidence["no_cache"] = True
            return {"decision": "skipped", "reason": "no_cache", "confidence": 1.0, "evidence": evidence, "session_id": session.session_id}
        if not files:
            summary_quality = self._summary_quality(session.summary, [])
            evidence = self._auto_write_evidence(
                files=session.files,
                gate={},
                dirty_files=[],
                summary_quality=summary_quality,
            )
            return {"decision": "skipped", "reason": "all_files_filtered", "confidence": 1.0, "evidence": evidence, "session_id": session.session_id}
        capture_metadata = dict(session.metadata or {})
        quality_rank = capture_metadata.get("quality_rank")
        # Unified gate: all paths use _auto_capture_reason
        gate = self._auto_capture_reason(session, files)
        files = gate.get("files", files)
        dirty_files = self._session_dirty_overlap(files)
        summary_quality = self._summary_quality(session.summary, files)
        capture_metadata["capture_confidence"] = gate.get("confidence", 0.0)
        capture_metadata["auto_write_reason"] = gate.get("reason")
        capture_metadata["event_counts"] = gate.get("event_counts", {})
        capture_metadata["signals"] = gate.get("signals", [])
        capture_metadata["summary_quality"] = summary_quality
        if session.source in {"claude-hook", "hook-derived"}:
            capture_metadata.setdefault("capture_mode", "transcript")
            capture_metadata.setdefault("quality_rank", "hook-derived")
        elif session.source == "event-derived":
            capture_metadata.setdefault("capture_mode", "events")
            capture_metadata.setdefault("quality_rank", "event-derived")
        if gate.get("decision") != "write":
            if session.summary and session.summary.strip():
                capture_metadata["fallback_reason"] = "summary_override"
                capture_metadata["original_confidence"] = gate.get("confidence", 0.0)
            else:
                session.metadata = capture_metadata
                self._save_session(session)
                return {
                    "decision": "skipped",
                    "reason": gate.get("reason", "low_information"),
                    "confidence": gate.get("confidence", 0.5),
                    "evidence": self._auto_write_evidence(
                        files=files,
                        gate=gate,
                        dirty_files=dirty_files,
                        summary_quality=summary_quality,
                    ),
                    "session_id": session.session_id,
                    "source": session.source,
                    "metadata": capture_metadata,
                }
        if dirty_files:
            if not summary_quality["ok"]:
                session.metadata = capture_metadata
                self._save_session(session)
                return {
                    "decision": "skipped",
                    "reason": "low_quality_summary" if summary_quality["present"] else "dirty_overlap",
                    "confidence": 0.8,
                    "evidence": self._auto_write_evidence(
                        files=files,
                        gate=gate,
                        dirty_files=dirty_files,
                        summary_quality=summary_quality,
                    ),
                    "session_id": session.session_id,
                    "source": session.source,
                    "metadata": capture_metadata,
                }
            capture_metadata["dirty_overlap"] = True
            capture_metadata["dirty_files"] = dirty_files
            capture_metadata["dirty_policy"] = "summary_or_high_signal_allowed"
        task = session.task
        extra_tags = self._auto_tags(task, files, session.summary or "")
        if capture_metadata.get("fallback_reason") == "summary_override":
            extra_tags.append("manual-summary")
        tags = sorted(set([tag for tag in session.tags if not is_sensitive_path(tag)] + extra_tags))
        if session.summary:
            summary = sanitize_summary(session.summary)
        elif session.source in {"claude-hook", "hook-derived", "event-derived"}:
            summary = self._auto_capture_summary(files, session.source, capture_metadata)
        else:
            summary = sanitize_summary(self._generate_summary(files, tags))
        index = self._load_index()
        base_commit = self.ctx.head_commit
        dirs = watched_dirs_from_files(files)
        fingerprints = self._capture_fingerprints(files)
        dir_snapshots = self._capture_dir_snapshots(dirs)
        file_signature = self._signature(files)
        existing = self._find_existing_by_signature(index, file_signature)
        if existing:
            chunk_id = existing.id
        else:
            chunk_id = self._new_chunk_id(task, files, tags)
        chunk_path = self.chunks_dir / f"{chunk_id}.md"
        graph_evidence = self._auto_write_graph_evidence(files)
        capture_metadata["graph_auto_write"] = {
            "files_indexed": graph_evidence.get("graph_files_indexed", 0),
            "symbols_attached": graph_evidence.get("graph_symbols_attached", 0),
            "imports_attached": graph_evidence.get("graph_imports_attached", 0),
            "references_attached": graph_evidence.get("graph_references_attached", 0),
            "errors": graph_evidence.get("errors", []),
        }
        leaves, leaf_stats = self._materialize_leaf_result(
            chunk_id=chunk_id,
            task=task,
            files=files,
            tags=tags,
            summary=summary,
            metadata=capture_metadata,
            events=session.events,
            graph_evidence=graph_evidence,
        )
        body = self._render_body(task, files, tags, summary, leaves)
        frontmatter = ChunkRecord(
            id=chunk_id,
            path=str(chunk_path.relative_to(self.project_root)),
            dirs=dirs,
            files=files,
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
            session_id=session.session_id,
            parent_session_id=session.parent_session_id,
            agent_role=session.agent_role,
            source=session.source,
            metadata=capture_metadata,
            leaves=leaves,
        )
        atomic_write_text(chunk_path, markdown_frontmatter(frontmatter.to_dict(), body))
        index.chunks[chunk_id] = frontmatter
        self._rebuild_indexes(index)
        self._save_index(index)
        self._sync_sqlite_from_index(index)
        candidates = self._detect_candidates(chunk_id, index)
        session.metadata = capture_metadata
        self._save_session(session)
        return {
            "decision": "written" if not existing else "updated",
            "reason": "ok",
            "confidence": capture_metadata.get("capture_confidence", 0.95),
            "evidence": self._auto_write_evidence(
                files=files,
                gate=gate,
                dirty_files=dirty_files,
                summary_quality=summary_quality,
                tags=tags,
                session_id=session.session_id,
            ),
            "id": chunk_id,
            "path": str(chunk_path),
            "tags": tags,
            "files": files,
            "session_id": session.session_id,
            "agent_role": session.agent_role,
            "parent_session_id": session.parent_session_id,
            "source": session.source,
            "quality_rank": quality_rank or capture_metadata.get("quality_rank"),
            "metadata": capture_metadata,
            **leaf_stats,
            "candidates": candidates,
            "judgment_required": len(candidates) > 0,
        }

    def _session_has_dirty_overlap(self, files: list[str]) -> bool:
        return bool(self._session_dirty_overlap(files))

    def _session_dirty_overlap(self, files: list[str]) -> list[str]:
        dirty = set(uncommitted_changes(str(self.project_root)))
        return sorted(file for file in files if file_exact_match(dirty, [file]))

    def _chunk_dirty_metadata(self, chunk: ChunkRecord) -> dict[str, Any]:
        metadata = chunk.metadata or {}
        if not metadata.get("dirty_overlap"):
            return {}
        dirty_files = metadata.get("dirty_files") or []
        return {"dirty_overlap": True, "dirty_files": dirty_files}

    def _render_chunk_dirty_lookup_lines(self, chunk: ChunkRecord) -> str:
        dirty = self._chunk_dirty_metadata(chunk)
        if not dirty:
            return ""
        dirty_files = dirty.get("dirty_files") or []
        files_text = ", ".join(dirty_files) if dirty_files else "unknown"
        return f"- captured_with_dirty_files: {files_text}\n"

    def _summary_quality(self, summary: str | None, files: list[str]) -> dict[str, Any]:
        text = (summary or "").strip()
        normalized = re.sub(r"\s+", " ", text).lower()
        placeholders = {"", "ok", "done", "summary", "n/a", "na", "none", "todo", "tbd"}
        signals: list[str] = []
        if len(text) >= 20:
            signals.append("length")
        if any(file and file in text for file in files):
            signals.append("file_reference")
        if re.search(r"\b(because|therefore|handles|uses|writes|reads|returns|stores|skips|allows|prevents|config|workflow|session|cache)\b", normalized):
            signals.append("behavior")
        ok = normalized not in placeholders and "length" in signals and ("file_reference" in signals or "behavior" in signals)
        reason = "ok" if ok else ("missing" if not text else "too_vague")
        return {
            "present": bool(text),
            "ok": ok,
            "length": len(text),
            "reason": reason,
            "signals": signals,
        }

    def _auto_write_evidence(
        self,
        *,
        files: list[str],
        gate: dict[str, Any],
        dirty_files: list[str],
        summary_quality: dict[str, Any],
        tags: list[str] | None = None,
        session_id: str | None = None,
    ) -> dict[str, Any]:
        evidence = {
            "files": files,
            "signals": gate.get("signals", []),
            "event_counts": gate.get("event_counts", {}),
            "capture_confidence": gate.get("confidence", 0.0),
            "dirty_overlap": bool(dirty_files),
            "dirty_files": dirty_files,
            "summary_quality": summary_quality,
        }
        if tags is not None:
            evidence["tags"] = tags
        if session_id is not None:
            evidence["session_id"] = session_id
        return evidence

    def _save_session(self, session: SessionRecord) -> None:
        with file_lock(self.lock_path):
            self._save_session_unlocked(session)

    def _save_session_unlocked(self, session: SessionRecord) -> None:
        path = self.sessions_dir / f"{session.session_id}.json"
        atomic_write_json(path, session.to_dict())

    def _load_session(self, session_id: str) -> SessionRecord:
        path = self.sessions_dir / f"{session_id}.json"
        if not path.exists():
            raise FileNotFoundError(str(path))
        return SessionRecord.from_dict(load_json(path))

    def _estimate_tokens(self, chars: int) -> float:
        return chars / 4.0

    def _estimated_saved_tokens_total(self) -> float:
        total = 0.0
        for session_path in self.sessions_dir.glob("*.json"):
            try:
                session = SessionRecord.from_dict(load_json(session_path))
            except Exception:
                continue
            if isinstance(session.write_result, dict):
                payload = session.write_result.get("summary_payload")
                if isinstance(payload, dict):
                    total += float(payload.get("estimated_saved_tokens", 0.0) or 0.0)
            total += self._session_lookup_saved_tokens(session)
        return total

    def _lookup_context_budget(
        self,
        *,
        selected: list[tuple[float, ChunkRecord, str]],
        output_chars: int,
        suppressed_selected: list[dict[str, Any]],
    ) -> dict[str, Any]:
        source_chars = self._estimate_unique_source_chars([chunk for _, chunk, _ in selected])
        replaced_tokens = self._estimate_tokens(source_chars)
        injected_tokens = self._estimate_tokens(output_chars)
        reduction_ratio = 0.0 if replaced_tokens <= 0 else max(0.0, 1.0 - (injected_tokens / replaced_tokens))
        stale_suppression_count = len([item for item in suppressed_selected if item.get("status") not in {"fresh", "warm"}])
        if not selected:
            why_less = "No cache context was injected; read files normally."
        elif reduction_ratio > 0:
            why_less = "Lookup injects compact chunk/leaf context instead of rereading full matched source files."
        else:
            why_less = "Lookup context is not smaller than the matched source estimate; narrow the query or lower detail_level."
        noise_score = 0.0
        if selected and reduction_ratio < 0.25:
            noise_score += 0.4
        noise_score += min(0.4, len(suppressed_selected) * 0.05)
        return {
            "injected_tokens_estimate": injected_tokens,
            "replaced_source_tokens_estimate": replaced_tokens,
            "context_reduction_ratio": reduction_ratio,
            "stale_suppression_count": stale_suppression_count,
            "noise_score": min(noise_score, 1.0),
            "why_less": why_less,
        }

    def _lookup_event_payload(
        self,
        *,
        query: str,
        max_chunks: int,
        detail_level: int,
        feedback_level: str,
        selected: list[tuple[float, ChunkRecord, str]],
        extras: list[dict[str, Any]],
        suppressed_selected: list[dict[str, Any]],
        inject_policy: str,
        workspace_mode: str,
        source_kind: str | None,
        source_root: str | None,
        output_format: str,
        output_chars: int,
    ) -> dict[str, Any]:
        source_chars = self._estimate_unique_source_chars([chunk for _, chunk, _ in selected])
        source_tokens = self._estimate_tokens(source_chars)
        lookup_tokens = self._estimate_tokens(output_chars)
        saved_tokens = max(0.0, source_tokens - lookup_tokens)
        return {
            "query": query,
            "max_chunks": max_chunks,
            "detail_level": detail_level,
            "feedback_level": feedback_level,
            "result_count": len(selected),
            "more_candidates": len(extras),
            "suppressed_results": len(suppressed_selected),
            "inject_policy": inject_policy,
            "workspace_mode": workspace_mode,
            "source_kind": source_kind,
            "source_root": source_root,
            "output_format": output_format,
            "source_chars": source_chars,
            "lookup_chars": output_chars,
            "estimated_source_tokens": source_tokens,
            "estimated_lookup_tokens": lookup_tokens,
            "estimated_saved_tokens": saved_tokens,
        }

    def _estimate_unique_source_chars(self, chunks: list[ChunkRecord]) -> int:
        files: set[str] = set()
        for chunk in chunks:
            files.update(chunk.files)
        return sum(len(self._safe_read_file(file)) for file in sorted(files))

    def _session_lookup_saved_tokens(self, session: SessionRecord) -> float:
        total = 0.0
        for event in session.events:
            if event.get("type") != "lookup":
                continue
            payload = event.get("payload") or {}
            if isinstance(payload, dict):
                total += float(payload.get("estimated_saved_tokens", 0.0) or 0.0)
        return total

    def _auto_write_success_rate(self) -> float:
        sessions = 0
        success = 0
        for session_path in self.sessions_dir.glob("*.json"):
            try:
                session = SessionRecord.from_dict(load_json(session_path))
            except Exception:
                continue
            sessions += 1
            if isinstance(session.write_result, dict) and session.write_result.get("decision") in {"written", "updated"}:
                success += 1
        return 0.0 if not sessions else success / sessions

    def _skip_reason_counts(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for session_path in self.sessions_dir.glob("*.json"):
            try:
                session = SessionRecord.from_dict(load_json(session_path))
            except Exception:
                continue
            if isinstance(session.write_result, dict) and session.write_result.get("decision") == "skipped":
                reason = session.write_result.get("reason", "unknown")
                counts[reason] = counts.get(reason, 0) + 1
        return counts

    def _collect_files_from_events(self, events: list[dict[str, Any]]) -> list[str]:
        paths: list[str] = []
        for event in events:
            if not isinstance(event, dict):
                continue
            event_type = event.get("type")
            payload = event.get("payload") or {}
            if not isinstance(payload, dict):
                continue
            for key in ("path", "file"):
                value = payload.get(key)
                if isinstance(value, str):
                    paths.append(value)
            for key in ("paths", "files"):
                value = payload.get(key)
                if isinstance(value, list):
                    paths.extend([item for item in value if isinstance(item, str)])
            for key in ("path", "file"):
                value = event.get(key)
                if isinstance(value, str):
                    paths.append(value)
            for key in ("paths", "files"):
                value = event.get(key)
                if isinstance(value, list):
                    paths.extend([item for item in value if isinstance(item, str)])
            for key in ("command", "diff", "patch", "text", "content"):
                value = payload.get(key)
                if isinstance(value, str):
                    paths.extend(self._extract_paths_from_text(strip_private_blocks(value, "")))
            for key in ("command", "diff", "patch", "text", "content"):
                value = event.get(key)
                if isinstance(value, str):
                    paths.extend(self._extract_paths_from_text(strip_private_blocks(value, "")))
            payload_message = payload.get("message")
            if isinstance(payload_message, str):
                paths.extend(self._extract_paths_from_text(strip_private_blocks(payload_message, "")))
            message = event.get("message")
            if isinstance(message, str):
                paths.extend(self._extract_paths_from_text(strip_private_blocks(message, "")))
            if isinstance(event_type, str) and event_type in {"command", "shell", "diff", "patch", "apply_patch", "git_diff"}:
                for key in ("command", "diff", "patch", "text", "content", "message"):
                    value = payload.get(key)
                    if isinstance(value, str):
                        paths.extend(self._extract_paths_from_text(strip_private_blocks(value, "")))
                for key in ("command", "diff", "patch", "text", "content", "message"):
                    value = event.get(key)
                    if isinstance(value, str):
                        paths.extend(self._extract_paths_from_text(strip_private_blocks(value, "")))
        return paths

    def _extract_paths_from_text(self, text: str) -> list[str]:
        candidates: list[str] = []
        for raw in re.findall(r"`([^`]+)`", text):
            normalized = _normalize_relpath(raw)
            if self._looks_like_path(normalized):
                candidates.append(normalized)
        for raw in re.findall(r"(?<![\w./-])([A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)+)", text):
            normalized = _normalize_relpath(raw)
            if self._looks_like_path(normalized):
                candidates.append(normalized)
        return candidates

    def _looks_like_path(self, path: str) -> bool:
        if not path or path.startswith(("http://", "https://")):
            return False
        if is_sensitive_path(path):
            return False
        if "/" not in path and "." not in path:
            return False
        return True

    def _build_session_summary(self, session: SessionRecord) -> dict[str, Any]:
        observed_files = sorted(set(filter_sensitive_paths([_normalize_relpath(f) for f in session.files] + self._collect_files_from_events(session.events))))
        event_counts: dict[str, int] = {}
        lookup_count = 0
        recent_lookup: dict[str, Any] | None = None
        for event in session.events:
            etype = event.get("type", "event")
            event_counts[etype] = event_counts.get(etype, 0) + 1
            if etype == "lookup":
                lookup_count += 1
                payload = event.get("payload") or {}
                if isinstance(payload, dict):
                    recent_lookup = {
                        "query": payload.get("query"),
                        "result_count": payload.get("result_count", 0),
                        "more_candidates": payload.get("more_candidates", 0),
                        "suppressed_results": payload.get("suppressed_results", 0),
                        "estimated_saved_tokens": payload.get("estimated_saved_tokens", 0.0),
                    }
        write_result = session.write_result or {}
        chunks_written = 0
        decision = None
        reason = None
        if isinstance(write_result, dict):
            decision = write_result.get("decision")
            reason = write_result.get("reason")
            if decision in {"written", "updated"}:
                chunks_written = 1
        lookup_hit = lookup_count > 0
        estimated_saved_tokens = self._session_lookup_saved_tokens(session)
        if isinstance(write_result, dict):
            payload = write_result.get("summary_payload")
            if isinstance(payload, dict) and estimated_saved_tokens <= 0:
                estimated_saved_tokens = float(payload.get("estimated_saved_tokens", 0.0) or 0.0)
        suggested_next_action = "none"
        if session.status == "active":
            if lookup_count == 0 and observed_files:
                suggested_next_action = "lookup_before_write"
            elif lookup_count > 0 and not chunks_written:
                suggested_next_action = "consider_write"
            elif chunks_written:
                suggested_next_action = "done"
        return {
            "session_id": session.session_id,
            "status": session.status,
            "task": session.task,
            "source": session.source,
            "metadata": session.metadata,
            "events": len(session.events),
            "event_counts": event_counts,
            "files_observed": len(observed_files),
            "files": observed_files,
            "lookup_count": lookup_count,
            "cache_hit": lookup_hit,
            "recent_lookup": recent_lookup,
            "chunks_written": chunks_written,
            "estimated_saved_tokens": estimated_saved_tokens,
            "decision": decision,
            "reason": reason,
            "suggested_next_action": suggested_next_action,
        }

    def _run_verification_scenario(self, scenario: str) -> dict[str, Any]:
        if scenario == "cold-start":
            return self._run_cold_start_scenario()
        if scenario == "warm-cache":
            return self._run_warm_cache_scenario()
        if scenario == "stale-graph":
            return self._run_stale_graph_scenario()
        if scenario == "codex-desktop":
            return self._run_codex_desktop_scenario()
        if scenario == "real-use-dogfood":
            return self._run_real_use_dogfood_scenario()
        if scenario == "new-project-onboarding":
            return self._run_new_project_onboarding_scenario()
        if scenario == "release-packaging":
            return self._run_release_packaging_scenario()
        if scenario == "clean-install":
            return self._run_clean_install_scenario()
        if scenario == "rc-evidence":
            return self._run_rc_evidence_scenario()
        if scenario == "quiet":
            return self._run_quiet_scenario()
        if scenario == "recall":
            return self._run_recall_scenario()
        return self._run_full_scenario()

    def _run_cold_start_scenario(self) -> dict[str, Any]:
        result = self.observe_and_maybe_write(
            task="benchmark cold start",
            lookup_query="benchmark-cold-start-no-prior-cache",
            lifecycle_phase="task_start",
            lookup_mode="auto",
            response_mode="minimal",
        )
        return {
            "scenario": "cold-start",
            "session_id": result.get("session_id"),
            "lookup_hit": result.get("lookup_hit"),
            "read_plan": result.get("read_plan"),
            "expected": "no_match_or_low_confidence",
        }

    def _run_warm_cache_scenario(self) -> dict[str, Any]:
        index = self._load_index()
        chunk = next(iter(index.chunks.values()), None)
        if not chunk:
            seed_file = "README.md" if (self.project_root / "README.md").is_file() else None
            if not seed_file:
                candidates = [path for path in self.project_root.rglob("*") if path.is_file() and not is_sensitive_path(path.relative_to(self.project_root).as_posix())]
                seed_file = candidates[0].relative_to(self.project_root).as_posix() if candidates else None
            if seed_file:
                self.write(
                    "benchmark warm cache seed",
                    [seed_file],
                    tags=["benchmark", "warm-cache"],
                    summary=f"Benchmark warm cache seed for {seed_file}.",
                )
                index = self._load_index()
                chunk = next(iter(index.chunks.values()), None)
        if not chunk:
            return {"scenario": "warm-cache", "skipped": True, "reason": "no_seed_file"}
        query = self._benchmark_query(chunk) or "benchmark warm cache"
        result = self.observe_and_maybe_write(
            task="benchmark warm cache",
            lookup_query=query,
            lifecycle_phase="task_start",
            lookup_mode="auto",
            response_mode="minimal",
        )
        return {
            "scenario": "warm-cache",
            "query": query,
            "chunk_id": chunk.id,
            "session_id": result.get("session_id"),
            "lookup_hit": result.get("lookup_hit"),
            "read_plan": result.get("read_plan"),
        }

    def _run_stale_graph_scenario(self) -> dict[str, Any]:
        index = self._load_index()
        sessions = self._load_all_sessions()
        graph_health = self._observability_graph_health(index, sessions)
        target_files = list(graph_health.get("stale_file_paths") or graph_health.get("missing_file_paths") or [])
        if not target_files:
            known = self._known_graph_files(index, sessions)
            target_files = known[:1]
        if not target_files:
            return {
                "scenario": "stale-graph",
                "skipped": True,
                "reason": "no_indexable_graph_candidate",
                "graph_health": graph_health,
            }
        before_status = {file: self._graph_file_status(file) for file in target_files}
        index_result = json.loads(self.graph_index(files=target_files, output_format="json"))
        after_status = {file: self._graph_file_status(file) for file in target_files}
        return {
            "scenario": "stale-graph",
            "files": target_files,
            "before_status": before_status,
            "after_status": after_status,
            "graph_index": index_result,
        }

    def _run_codex_desktop_scenario(self) -> dict[str, Any]:
        thread_id = f"benchmark-codex-desktop-{uuid.uuid4()}"
        start = self.observe_and_maybe_write(
            task="benchmark Codex Desktop workflow",
            lookup_query="benchmark Codex Desktop workflow",
            thread_id=thread_id,
            lifecycle_phase="task_start",
            lookup_mode="auto",
            response_mode="minimal",
        )
        wrap = self.observe_and_maybe_write(
            thread_id=thread_id,
            lifecycle_phase="wrap_up",
            auto_end=True,
            no_cache=True,
            lookup_mode="auto",
            response_mode="silent",
        )
        return {
            "scenario": "codex-desktop",
            "thread_id": thread_id,
            "start_status": start.get("status"),
            "wrap_status": wrap.get("status"),
            "same_session": start.get("session_id") == wrap.get("session_id"),
            "start": start,
            "wrap": wrap,
        }

    def _run_real_use_dogfood_scenario(self) -> dict[str, Any]:
        seed_files = self._dogfood_seed_files()
        if not seed_files:
            return {"scenario": "real-use-dogfood", "skipped": True, "reason": "no_safe_seed_files"}
        self.write(
            "dogfood real workflow seed",
            seed_files,
            tags=["dogfood", "real-use"],
            summary=f"Dogfood workflow seed covers {', '.join(seed_files)}.",
        )
        thread_id = f"dogfood-real-use-{uuid.uuid4()}"
        query = "dogfood real workflow " + " ".join(Path(path).stem for path in seed_files)
        start = self.observe_and_maybe_write(
            task="dogfood real workflow adoption",
            lookup_query=query,
            thread_id=thread_id,
            lifecycle_phase="task_start",
            lookup_mode="always",
            response_mode="minimal",
        )
        observe = self.observe_and_maybe_write(
            session_id=start.get("session_id"),
            thread_id=thread_id,
            task="dogfood real workflow adoption",
            lookup_query=query,
            lifecycle_phase="observe",
            events=[
                {"type": "read_file", "payload": {"path": path}}
                for path in seed_files
            ],
            files=seed_files,
            lookup_mode="auto",
            response_mode="minimal",
        )
        wrap = self.observe_and_maybe_write(
            session_id=start.get("session_id"),
            thread_id=thread_id,
            lifecycle_phase="wrap_up",
            auto_end=True,
            lookup_mode="auto",
            response_mode="silent",
            files=seed_files,
            summary=f"Dogfood workflow verified read adoption and wrap-up for {', '.join(seed_files)}.",
            tags=["dogfood", "real-use"],
        )
        report = json.loads(self.report("json"))
        session_health = report.get("observability", {}).get("session_health", {})
        effectiveness = report.get("effectiveness", {}).get("summary", {})
        lifecycle_ok = start.get("session_id") == wrap.get("session_id") and wrap.get("status") == "ended"
        read_plan = start.get("read_plan") or {}
        return {
            "scenario": "real-use-dogfood",
            "thread_id": thread_id,
            "files": seed_files,
            "same_session": start.get("session_id") == wrap.get("session_id"),
            "lifecycle_ok": lifecycle_ok,
            "lookup_hit": bool(start.get("lookup_hit")),
            "read_plan_next_action": read_plan.get("next_action"),
            "observed_files": observe.get("files") or seed_files,
            "wrap_status": wrap.get("status"),
            "write_decision": wrap.get("write_decision") or wrap.get("decision"),
            "session_health": {
                "desktop_lifecycle": session_health.get("desktop_lifecycle"),
                "workflow_adoption_rate": session_health.get("workflow_adoption_rate"),
                "thread_bound_sessions": session_health.get("thread_bound_sessions"),
            },
            "effectiveness": {
                "cache_trust": effectiveness.get("cache_trust"),
                "read_plan_observed_adoption_rate": effectiveness.get("read_plan_observed_adoption_rate"),
            },
            "start": start,
            "observe": observe,
            "wrap": wrap,
        }

    def _dogfood_seed_files(self) -> list[str]:
        preferred = ["docs/roadmap.md", "docs/PROGRESS.md", "README.md"]
        existing = [
            path
            for path in preferred
            if (self.project_root / path).is_file() and not is_sensitive_path(path)
        ]
        if len(existing) >= 2:
            return existing[:3]
        fallback: list[str] = []
        for candidate in self.project_root.rglob("*"):
            if not candidate.is_file():
                continue
            rel = candidate.relative_to(self.project_root).as_posix()
            if rel.startswith(".git/") or is_sensitive_path(rel):
                continue
            fallback.append(rel)
            if len(fallback) >= 3:
                break
        return fallback

    def _run_new_project_onboarding_scenario(self) -> dict[str, Any]:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "src").mkdir()
            (root / "tests").mkdir()
            (root / "README.md").write_text("New onboarding project\n", encoding="utf-8")
            (root / "src" / "app.py").write_text(
                "def app_entry():\n"
                "    return 'ready'\n",
                encoding="utf-8",
            )
            (root / "tests" / "test_app.py").write_text(
                "from src.app import app_entry\n\n"
                "def test_app_entry():\n"
                "    assert app_entry() == 'ready'\n",
                encoding="utf-8",
            )

            cache = RepoExperienceLayer(str(root))
            init_result = cache.init()
            cold_thread = f"new-project-cold-{uuid.uuid4()}"
            cold_start = cache.observe_and_maybe_write(
                task="new project onboarding cold start",
                lookup_query="app_entry onboarding smoke",
                thread_id=cold_thread,
                lifecycle_phase="task_start",
                lookup_mode="always",
                response_mode="minimal",
            )
            observe = cache.observe_and_maybe_write(
                session_id=cold_start.get("session_id"),
                thread_id=cold_thread,
                lifecycle_phase="observe",
                events=[
                    {"type": "read_file", "payload": {"path": "src/app.py"}},
                    {"type": "read_file", "payload": {"path": "tests/test_app.py"}},
                    {"type": "command", "payload": {"command": "python -m pytest tests/test_app.py -q"}},
                ],
                files=["src/app.py", "tests/test_app.py"],
                lookup_mode="never",
                response_mode="minimal",
            )
            wrap = cache.observe_and_maybe_write(
                session_id=cold_start.get("session_id"),
                thread_id=cold_thread,
                lifecycle_phase="wrap_up",
                auto_end=True,
                lookup_mode="auto",
                response_mode="silent",
                files=["src/app.py", "tests/test_app.py"],
                summary=(
                    "Start in src/app.py for app_entry onboarding changes. "
                    "Run python -m pytest tests/test_app.py -q after touching app_entry."
                ),
                tags=["onboarding", "smoke"],
            )

            warm_thread = f"new-project-warm-{uuid.uuid4()}"
            warm_start = cache.observe_and_maybe_write(
                task="new project onboarding warm reuse",
                lookup_query="app_entry pytest onboarding",
                thread_id=warm_thread,
                lifecycle_phase="task_start",
                lookup_mode="always",
                response_mode="minimal",
            )
            warm_wrap = cache.observe_and_maybe_write(
                thread_id=warm_thread,
                lifecycle_phase="wrap_up",
                auto_end=True,
                no_cache=True,
                lookup_mode="auto",
                response_mode="silent",
            )
            report = json.loads(cache.report("json"))
            doctor = doctor_codex(str(root))
            return {
                "scenario": "new-project-onboarding",
                "project_root": str(root),
                "init_ok": Path(init_result["cache_dir"]).is_dir(),
                "cold_next_action": (cold_start.get("read_plan") or {}).get("next_action"),
                "cold_lookup_hit": cold_start.get("lookup_hit"),
                "observed_files": observe.get("files") or ["src/app.py", "tests/test_app.py"],
                "wrap_status": wrap.get("status"),
                "write_decision": (wrap.get("write_decision") or {}).get("decision"),
                "warm_lookup_hit": warm_start.get("lookup_hit"),
                "warm_next_action": (warm_start.get("read_plan") or {}).get("next_action"),
                "warm_same_session_closed": warm_start.get("session_id") == warm_wrap.get("session_id") and warm_wrap.get("status") == "ended",
                "chunks": report.get("chunks"),
                "cache_trust": report.get("effectiveness", {}).get("summary", {}).get("cache_trust"),
                "desktop_workflow_ready": report.get("observability", {}).get("session_health", {}).get("desktop_workflow_ready"),
                "doctor_runtime_ready": doctor.get("metrics", {}).get("runtime_ready"),
                "doctor_desktop_workflow_ready": doctor.get("metrics", {}).get("desktop_workflow_ready"),
            }

    def _run_release_packaging_scenario(self) -> dict[str, Any]:
        commands = {
            "cli_help": [sys.executable, "-m", "explore_cache.cli", "--help"],
            "mcp_entry_help": [sys.executable, "-m", "explore_cache.mcp_entry", "--help"],
            "mcp_tools": [sys.executable, "-m", "explore_cache.cli", "mcp-tools"],
        }
        results: dict[str, Any] = {}
        outputs: dict[str, str] = {}
        for name, command in commands.items():
            completed = subprocess.run(
                command,
                cwd=self.project_root,
                text=True,
                capture_output=True,
                timeout=20,
                check=False,
            )
            outputs[name] = completed.stdout
            results[name] = {
                "ok": completed.returncode == 0,
                "returncode": completed.returncode,
                "stdout_preview": completed.stdout[:500],
                "stderr_preview": completed.stderr[:500],
            }

        manifest: dict[str, Any] = {}
        if results["mcp_tools"]["ok"]:
            try:
                manifest = json.loads(outputs["mcp_tools"])
            except json.JSONDecodeError as exc:
                results["mcp_tools"]["ok"] = False
                results["mcp_tools"]["error"] = str(exc)

        tools = {tool.get("name") for tool in manifest.get("tools", []) if isinstance(tool, dict)}
        required_tools = {
            "explore-workflow",
            "explore_workflow",
            "lookup",
            "write",
            "report",
            "doctor",
            "ledger",
            "quality",
        }
        missing_tools = sorted(required_tools - tools)
        return {
            "scenario": "release-packaging",
            "project_root": str(self.project_root),
            "cli_help_ok": results["cli_help"]["ok"],
            "mcp_entry_help_ok": results["mcp_entry_help"]["ok"],
            "mcp_tools_ok": results["mcp_tools"]["ok"],
            "required_tools_present": not missing_tools,
            "missing_tools": missing_tools,
            "tool_count": len(tools),
            "commands": results,
        }

    def _run_clean_install_scenario(self) -> dict[str, Any]:
        def run_step(name: str, command: list[str], *, cwd: Path) -> dict[str, Any]:
            try:
                completed = subprocess.run(
                    command,
                    cwd=cwd,
                    text=True,
                    capture_output=True,
                    timeout=60,
                    check=False,
                    env={**os.environ, "PIP_DISABLE_PIP_VERSION_CHECK": "1", "PIP_NO_CACHE_DIR": "1"},
                )
            except (OSError, subprocess.TimeoutExpired) as exc:
                return {
                    "name": name,
                    "ok": False,
                    "returncode": None,
                    "command": command,
                    "stdout_preview": "",
                    "stderr_preview": str(exc)[:500],
                    "stdout": "",
                    "error": type(exc).__name__,
                }
            return {
                "name": name,
                "ok": completed.returncode == 0,
                "returncode": completed.returncode,
                "command": command,
                "stdout_preview": completed.stdout[:500],
                "stderr_preview": completed.stderr[:500],
                "stdout": completed.stdout,
            }

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            venv_dir = root / "venv"
            target_project = root / "project"
            target_project.mkdir()
            bin_dir = venv_dir / ("Scripts" if sys.platform == "win32" else "bin")
            python_bin = bin_dir / ("python.exe" if sys.platform == "win32" else "python")
            explore_cache_bin = bin_dir / ("explore-cache.exe" if sys.platform == "win32" else "explore-cache")
            explore_cache_mcp_bin = bin_dir / ("explore-cache-mcp.exe" if sys.platform == "win32" else "explore-cache-mcp")

            steps = [
                run_step("venv", [sys.executable, "-m", "venv", "--system-site-packages", str(venv_dir)], cwd=self.project_root),
                run_step("install", [str(python_bin), "-m", "pip", "install", "--no-index", "--no-build-isolation", "-e", str(self.project_root)], cwd=self.project_root),
                run_step("cli_help", [str(explore_cache_bin), "--help"], cwd=target_project),
                run_step("mcp_entry_help", [str(explore_cache_mcp_bin), "--help"], cwd=target_project),
                run_step("mcp_tools", [str(explore_cache_bin), "mcp-tools"], cwd=target_project),
                run_step("init", [str(explore_cache_bin), "init", "--project", str(target_project)], cwd=target_project),
                run_step("doctor", [str(explore_cache_bin), "doctor", "--agent", "codex", "--project", str(target_project), "--format", "json"], cwd=target_project),
            ]

            step_map = {step["name"]: step for step in steps}
            manifest: dict[str, Any] = {}
            if step_map["mcp_tools"]["ok"]:
                try:
                    manifest = json.loads(step_map["mcp_tools"]["stdout"])
                except json.JSONDecodeError as exc:
                    step_map["mcp_tools"]["ok"] = False
                    step_map["mcp_tools"]["error"] = str(exc)
            tools = {tool.get("name") for tool in manifest.get("tools", []) if isinstance(tool, dict)}
            doctor_payload: dict[str, Any] = {}
            if step_map["doctor"]["ok"]:
                try:
                    doctor_payload = json.loads(step_map["doctor"]["stdout"])
                except json.JSONDecodeError as exc:
                    step_map["doctor"]["ok"] = False
                    step_map["doctor"]["error"] = str(exc)

            required_tools = {"explore-workflow", "explore_workflow", "lookup", "write", "report", "doctor"}
            missing_tools = sorted(required_tools - tools)
            return {
                "scenario": "clean-install",
                "project_root": str(self.project_root),
                "isolated": False,
                "system_site_packages": True,
                "network_required": False,
                "venv_ok": step_map["venv"]["ok"],
                "install_ok": step_map["install"]["ok"],
                "cli_help_ok": step_map["cli_help"]["ok"],
                "mcp_entry_help_ok": step_map["mcp_entry_help"]["ok"],
                "mcp_tools_ok": step_map["mcp_tools"]["ok"],
                "init_ok": step_map["init"]["ok"] and (target_project / "explore-cache" / "index.json").exists(),
                "doctor_json_ok": step_map["doctor"]["ok"] and bool(doctor_payload),
                "required_tools_present": not missing_tools,
                "missing_tools": missing_tools,
                "tool_count": len(tools),
                "doctor_release_blocking": bool((doctor_payload.get("severity") or {}).get("release_blocking", False)),
                "steps": {step["name"]: {key: value for key, value in step.items() if key != "stdout"} for step in steps},
            }

    def _run_rc_evidence_scenario(self) -> dict[str, Any]:
        dogfood = self._run_real_use_dogfood_scenario()
        onboarding = self._run_new_project_onboarding_scenario()
        packaging = self._run_release_packaging_scenario()
        clean_install = self._run_clean_install_scenario()
        docs = check_docs(self.project_root)
        doctor = doctor_codex(str(self.project_root))
        doctor_metrics = doctor.get("metrics", {})
        doctor_severity = doctor.get("severity", {})

        checks = {
            "real_use_dogfood": bool(dogfood.get("lifecycle_ok") and dogfood.get("lookup_hit")),
            "new_project_onboarding": bool(
                onboarding.get("init_ok")
                and onboarding.get("wrap_status") == "ended"
                and onboarding.get("write_decision") in {"written", "updated"}
                and (onboarding.get("warm_lookup_hit") or {}).get("matched_chunks", 0) >= 1
                and onboarding.get("warm_same_session_closed")
            ),
            "release_packaging": bool(
                packaging.get("cli_help_ok")
                and packaging.get("mcp_entry_help_ok")
                and packaging.get("mcp_tools_ok")
                and packaging.get("required_tools_present")
            ),
            "clean_install": bool(
                clean_install.get("install_ok")
                and clean_install.get("cli_help_ok")
                and clean_install.get("mcp_entry_help_ok")
                and clean_install.get("mcp_tools_ok")
                and clean_install.get("init_ok")
                and clean_install.get("doctor_json_ok")
                and clean_install.get("required_tools_present")
            ),
            "docs_check": bool(docs.get("ok")),
            "doctor_no_release_blockers": not bool(doctor_severity.get("release_blocking", True)),
        }
        return {
            "scenario": "rc-evidence",
            "project_root": str(self.project_root),
            "ready_without_pytest": all(checks.values()),
            "checks": checks,
            "advisory": {
                "doctor_desktop_workflow": bool(doctor_metrics.get("desktop_workflow_ready")),
                "doctor_workflow_adoption": bool(doctor_metrics.get("workflow_adoption_ready")),
            },
            "pytest_gate": {
                "command": "pytest -q",
                "included": False,
                "reason": "Run separately so rc-evidence remains safe inside test suites and automation.",
            },
            "evidence": {
                "real_use_dogfood": {
                    "lifecycle_ok": dogfood.get("lifecycle_ok"),
                    "lookup_hit": dogfood.get("lookup_hit"),
                    "same_session": dogfood.get("same_session"),
                    "wrap_status": dogfood.get("wrap_status"),
                    "observed_files": dogfood.get("observed_files"),
                    "cache_trust": dogfood.get("effectiveness", {}).get("cache_trust"),
                },
                "new_project_onboarding": {
                    "init_ok": onboarding.get("init_ok"),
                    "wrap_status": onboarding.get("wrap_status"),
                    "write_decision": onboarding.get("write_decision"),
                    "warm_lookup_hit": onboarding.get("warm_lookup_hit"),
                    "warm_same_session_closed": onboarding.get("warm_same_session_closed"),
                    "doctor_runtime_ready": onboarding.get("doctor_runtime_ready"),
                },
                "release_packaging": {
                    "cli_help_ok": packaging.get("cli_help_ok"),
                    "mcp_entry_help_ok": packaging.get("mcp_entry_help_ok"),
                    "mcp_tools_ok": packaging.get("mcp_tools_ok"),
                    "required_tools_present": packaging.get("required_tools_present"),
                    "missing_tools": packaging.get("missing_tools"),
                    "tool_count": packaging.get("tool_count"),
                },
                "clean_install": {
                    "isolated": clean_install.get("isolated"),
                    "system_site_packages": clean_install.get("system_site_packages"),
                    "network_required": clean_install.get("network_required"),
                    "install_ok": clean_install.get("install_ok"),
                    "cli_help_ok": clean_install.get("cli_help_ok"),
                    "mcp_entry_help_ok": clean_install.get("mcp_entry_help_ok"),
                    "mcp_tools_ok": clean_install.get("mcp_tools_ok"),
                    "init_ok": clean_install.get("init_ok"),
                    "doctor_json_ok": clean_install.get("doctor_json_ok"),
                    "required_tools_present": clean_install.get("required_tools_present"),
                    "missing_tools": clean_install.get("missing_tools"),
                    "doctor_release_blocking": clean_install.get("doctor_release_blocking"),
                },
                "docs_check": {
                    "ok": docs.get("ok"),
                    "errors": docs.get("errors", []),
                    "warnings": docs.get("warnings", []),
                },
                "doctor": {
                    "runtime_ready": doctor_metrics.get("runtime_ready"),
                    "desktop_workflow_ready": doctor_metrics.get("desktop_workflow_ready"),
                    "workflow_adoption_ready": doctor_metrics.get("workflow_adoption_ready"),
                    "severity": doctor_severity,
                },
            },
            "required_commands": [
                "python -m explore_cache.cli verify --project . --scenario rc-evidence --format text",
                "pytest -q",
            ],
        }

    def _run_full_scenario(self) -> dict[str, Any]:
        session = self.start_session("verification full", source="verify")
        path = "README.md" if (self.project_root / "README.md").exists() else None
        events: list[dict[str, Any]] = [{"type": "task_start", "payload": {"task": "verification full"}}]
        if path:
            events.append({"type": "read_file", "payload": {"path": path}})
        result = self.observe_and_maybe_write(
            session_id=session.session_id,
            events=events,
            files=[path] if path else [],
            lookup_query="explore cache verify",
            summary="Verification scenario",
            auto_end=True,
            feedback_level="quiet",
        )
        return result

    def _run_quiet_scenario(self) -> dict[str, Any]:
        session = self.start_session("verification quiet", source="verify")
        result = self.observe_and_maybe_write(
            session_id=session.session_id,
            events=[{"type": "task_start", "payload": {"task": "verification quiet"}}],
            lookup_query="quiet verification",
            auto_end=True,
            feedback_level="quiet",
        )
        return result

    def _run_recall_scenario(self) -> dict[str, Any]:
        index = self._load_index()
        top = next(iter(index.chunks.values()), None)
        if not top:
            return {"lookup": None, "session_summary": None}
        lookup_low = json.loads(self.lookup("verification recall", output_format="json", detail_level=1, feedback_level="quiet"))
        lookup_mid = json.loads(self.lookup("verification recall", output_format="json", detail_level=2, feedback_level="verbose"))
        lookup_high = json.loads(self.lookup("verification recall", output_format="json", detail_level=3, feedback_level="verbose"))
        return {
            "lookup_low": lookup_low,
            "lookup_mid": lookup_mid,
            "lookup_high": lookup_high,
            "top_chunk_id": top.id,
        }

    def _freshness_status(self, chunk: ChunkRecord) -> str:
        if self._lookup_status_cache is not None and chunk.id in self._lookup_status_cache:
            return self._lookup_status_cache[chunk.id]
        if not (self.project_root / chunk.path).exists():
            status = "missing"
        elif chunk.invalidated:
            status = "invalidated"
        else:
            project_root = str(self.project_root)
            if not self.ctx.repo_root:
                status = self._mtime_status(chunk)
            else:
                # Use cached git state if available (set by lookup())
                dirty = getattr(self, "_git_dirty_cache", None)
                if dirty is None:
                    dirty = uncommitted_changes(project_root)
                changed = getattr(self, "_git_changed_cache", None)
                if changed is None:
                    changed = tracked_changes_since(chunk.base_commit, project_root)
                if dirty and file_exact_match(dirty, chunk.files):
                    status = "dirty_files"
                elif changed and any_path_matches(changed, chunk.files, chunk.dirs):
                    status = "dirty_dirs"
                elif self.ctx.head_commit and chunk.base_commit and not is_ancestor(chunk.base_commit, self.ctx.head_commit, project_root):
                    status = "cross_branch"
                elif changed or dirty:
                    status = "warm"
                else:
                    status = "fresh"
        if self._lookup_status_cache is not None:
            self._lookup_status_cache[chunk.id] = status
        return status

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
        summary_text = self._chunk_summary(chunk)
        score += len(query_tokens & {token for token in _tokenize(summary_text)}) * 1.2
        score += min(chunk.access_count, 10) * 0.4
        if summary_text:
            score += min(len(summary_text) / 200.0, 0.8)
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
            f"citation_uri: {self._chunk_citation_uri(chunk.id)}\n"
            f"status: {status}\n"
            f"tags: {', '.join(chunk.tags)}\n"
            f"files: {', '.join(chunk.files)}\n"
            f"dirs: {', '.join(chunk.dirs)}\n"
            f"access_count: {chunk.access_count}\n"
            f"last_accessed_at: {chunk.last_accessed_at}\n"
            f"invalidated: {chunk.invalidated}\n"
        )

    def _chunk_citation_uri(self, chunk_id: str) -> str:
        return f"explore-cache://chunk/{chunk_id}"

    def _leaf_citation_uri(self, chunk_id: str, leaf_id: str) -> str:
        return f"{self._chunk_citation_uri(chunk_id)}#leaf/{leaf_id}"

    def _graph_citation_uri(self, file: str, line: int = 0) -> str:
        return f"explore-cache://graph/{file}#L{line}" if line else f"explore-cache://graph/{file}"

    def _graph_symbol_entry(self, row: dict[str, Any]) -> dict[str, Any]:
        line = int(row.get("line_start") or 0)
        file = self._normalize_project_relpath(str(row.get("file") or ""))
        return {
            "id": row.get("id"),
            "file": file,
            "language": row.get("language") or graph_language_for_path(file) or "python",
            "name": row.get("name"),
            "qualname": row.get("qualname"),
            "kind": row.get("kind"),
            "line_start": line,
            "line_end": int(row.get("line_end") or 0),
            "signature": row.get("signature") or "",
            "citation_uri": self._graph_citation_uri(file, line),
        }

    def _leaf_payload(self, leaf: ChunkLeafRecord, *, score: float | None = None) -> dict[str, Any]:
        payload = leaf.to_dict()
        payload["citation_uri"] = self._leaf_citation_uri(leaf.chunk_id, leaf.id)
        if score is not None:
            payload["score"] = score
        return payload

    def _source_filter_payload(self, source_kind: str | None, source_root: str | None) -> dict[str, str]:
        payload: dict[str, str] = {}
        if source_kind:
            payload["source_kind"] = source_kind
        if source_root:
            payload["source_root"] = source_root
        return payload

    def _filter_ranked_chunks_by_source(
        self,
        candidates: list[tuple[Any, ...]],
        *,
        source_kind: str | None = None,
        source_root: str | None = None,
    ) -> list[tuple[Any, ...]]:
        if not source_kind and not source_root:
            return candidates
        return [
            item
            for item in candidates
            for chunk in [item[1]]
            if self._chunk_matches_source_filter(chunk, source_kind=source_kind, source_root=source_root)
        ]

    def _chunk_matches_source_filter(
        self,
        chunk: ChunkRecord,
        *,
        source_kind: str | None = None,
        source_root: str | None = None,
    ) -> bool:
        for scope in self._chunk_source_scopes(chunk):
            if source_kind and scope["source_kind"] != source_kind:
                continue
            if source_root and scope["source_root"] != source_root:
                continue
            return True
        return False

    def _chunk_source_scopes(self, chunk: ChunkRecord) -> list[dict[str, str]]:
        scopes: set[tuple[str, str]] = set()
        for leaf in chunk.leaves:
            scopes.add((leaf.source_kind or "workspace", leaf.source_root or "."))
        if not scopes:
            source_kind, source_root = self._source_scope_for_files(chunk.files)
            scopes.add((source_kind, source_root))
        return [{"source_kind": kind, "source_root": root} for kind, root in sorted(scopes)]

    def _leaf_hits_for_query(
        self,
        query: str,
        *,
        chunk_ids: list[str] | None = None,
        limit: int = 10,
        source_kind: str | None = None,
        source_root: str | None = None,
    ) -> list[dict[str, Any]]:
        if not query.strip():
            return []
        selected_ids = set(chunk_ids or [])
        hits: list[dict[str, Any]] = []
        if self.sqlite:
            try:
                for hit in self.sqlite.search_leaves(
                    query,
                    limit=max(limit * 2, 10),
                    source_kind=source_kind,
                    source_root=source_root,
                ):
                    if selected_ids and hit.chunk_id not in selected_ids:
                        continue
                    hits.append(
                        {
                            "id": hit.id,
                            "chunk_id": hit.chunk_id,
                            "anchor": hit.anchor,
                            "title": hit.title,
                            "kind": hit.kind,
                            "source_kind": hit.source_kind,
                            "source_root": hit.source_root,
                            "summary": hit.summary,
                            "evidence": hit.evidence,
                            "files": hit.files,
                            "symbols": hit.symbols,
                            "tags": hit.tags,
                            "metadata": dict(hit.metadata or {}),
                            "score": hit.score,
                            "citation_uri": self._leaf_citation_uri(hit.chunk_id, hit.id),
                        }
                    )
                    if len(hits) >= limit:
                        break
                if hits:
                    return hits
            except Exception:
                pass
        index = self._load_index()
        query_tokens = set(_tokenize(query))
        scored: list[tuple[float, ChunkLeafRecord]] = []
        for chunk in index.chunks.values():
            if selected_ids and chunk.id not in selected_ids:
                continue
            for leaf in chunk.leaves:
                if source_kind and leaf.source_kind != source_kind:
                    continue
                if source_root and leaf.source_root != source_root:
                    continue
                haystack = " ".join(
                    [
                        leaf.title,
                        leaf.summary,
                        leaf.evidence,
                        " ".join(leaf.files),
                        " ".join(leaf.symbols),
                        " ".join(leaf.tags),
                    ]
                )
                overlap = len(query_tokens & set(_tokenize(haystack)))
                if overlap:
                    scored.append((float(overlap), leaf))
        scored.sort(key=lambda item: item[0], reverse=True)
        return [self._leaf_payload(leaf, score=score) for score, leaf in scored[:limit]]

    def _chunk_search_entry(
        self,
        item: dict[str, Any],
        *,
        injectable: bool,
        suppressed_by: str | None,
    ) -> dict[str, Any]:
        chunk_id = item.get("id")
        status = item.get("status") or item.get("freshness_status")
        return {
            "id": chunk_id,
            "status": status,
            "freshness_status": status,
            "score": float(item.get("score", 0.0) or 0.0),
            "files": list(item.get("files") or []),
            "tags": list(item.get("tags") or []),
            "summary": item.get("summary") or "",
            "reason": item.get("reason") or "",
            "citation_uri": self._chunk_citation_uri(chunk_id) if chunk_id else "",
            "injectable": injectable,
            "suppressed_by": suppressed_by,
        }

    def _suppressed_lookup_entry(self, item: dict[str, Any]) -> dict[str, Any]:
        chunk_id = item.get("id")
        status = item.get("status") or item.get("freshness_status")
        return {
            **item,
            "freshness_status": status,
            "citation_uri": self._chunk_citation_uri(chunk_id) if chunk_id else "",
            "injectable": False,
            "suppressed_by": item.get("suppressed_by"),
        }

    def _timeline_session_matches(self, session: SessionRecord, query: str) -> bool:
        tokens = set(_tokenize(query))
        haystack = " ".join(
            [
                session.task,
                session.summary or "",
                " ".join(session.files),
                " ".join(session.tags),
            ]
        )
        return bool(tokens & set(_tokenize(haystack)))

    def _chunk_reason(self, chunk: ChunkRecord, query: str, status: str) -> str:
        query_tokens = set(_tokenize(query))
        tag_hits = sorted(query_tokens & set(chunk.tags))
        file_hits = sorted(query_tokens & {token for file in chunk.files for token in _tokenize(file)})
        dir_hits = sorted(query_tokens & {token for directory in chunk.dirs for token in _tokenize(directory)})
        summary_hits = sorted(query_tokens & {token for token in _tokenize(self._chunk_summary(chunk))})
        parts = []
        if tag_hits:
            parts.append(f"tags={','.join(tag_hits[:3])}")
        if file_hits:
            parts.append(f"files={','.join(file_hits[:3])}")
        if dir_hits:
            parts.append(f"dirs={','.join(dir_hits[:3])}")
        if summary_hits:
            parts.append(f"summary={','.join(summary_hits[:3])}")
        parts.append(f"status={status}")
        if chunk.access_count:
            parts.append(f"hot={chunk.access_count}")
        return "; ".join(parts)

    def _chunk_excerpt(self, chunk: ChunkRecord, max_chars: int = 400) -> str:
        body = self._read_chunk_body(chunk)
        if not body:
            return ""
        text = []
        seen_heading = False
        for line in body.splitlines():
            if line.startswith("#"):
                seen_heading = True
                continue
            if not line.strip():
                continue
            text.append(line.strip())
            if len(" ".join(text)) >= max_chars:
                break
        if not text and seen_heading:
            return ""
        excerpt = " ".join(text)
        if len(excerpt) > max_chars:
            excerpt = excerpt[: max_chars - 3].rstrip() + "..."
        return excerpt

    def _detect_candidates(
        self,
        chunk_id: str,
        index: IndexData,
    ) -> list[dict[str, Any]]:
        """Detect chunks that may conflict/duplicate the given chunk."""
        chunk = index.chunks.get(chunk_id)
        if not chunk:
            return []
        rel_index = self.relations._load_index()
        candidates: list[dict[str, Any]] = []
        for other_id, other in index.chunks.items():
            if other_id == chunk_id or other.invalidated:
                continue
            score = self.relations._candidate_score(chunk, other)
            if score >= 0.3:
                relation_id = self.relations._find_existing_relation_id(
                    rel_index, chunk_id, other_id
                )
                candidates.append({
                    "id": other_id,
                    "score": round(score, 3),
                    "reason": self.relations._candidate_reason(chunk, other, score),
                    "relation_id": relation_id,
                })
        candidates.sort(key=lambda c: c["score"], reverse=True)
        return candidates[:5]

    def detect_candidates(
        self,
        max_insert: int = 50,
        apply: bool = False,
    ) -> list[dict[str, Any]]:
        """Scan all chunks for potential conflicts/duplicates."""
        return self.relations.scan_candidates(self, max_insert=max_insert, apply=apply)

    def judge_relation(
        self,
        relation_id: str,
        verdict: str,
        reason: str | None = None,
        evidence: str | None = None,
        confidence: float | None = None,
        judged_by: str | None = None,
    ) -> dict[str, Any] | None:
        """Record a verdict on a pending conflict relation."""
        rel = self.relations.judge_relation(
            relation_id, verdict, reason, evidence, confidence, judged_by
        )
        if not rel:
            return None
        return rel.to_dict()

    def compare_chunks(
        self,
        source_id: str,
        target_id: str,
        relation: str,
        confidence: float,
        reasoning: str,
        model: str | None = None,
    ) -> dict[str, Any]:
        """Persist a verdict between two chunks."""
        rel = self.relations.compare(
            source_id, target_id, relation, confidence, reasoning, model
        )
        return rel.to_dict()

    def list_relations(
        self,
        chunk_id: str | None = None,
        status: str | None = None,
    ) -> list[dict[str, Any]]:
        """List conflict relations, optionally filtered."""
        return [r.to_dict() for r in self.relations.list_relations(chunk_id, status)]

    def conflict_stats(self) -> dict[str, Any]:
        """Get statistics on conflict relations."""
        return self.relations.stats()

    def sync_export(self) -> dict[str, Any]:
        """Export new chunks as compressed sync files."""
        index = self._load_index()
        return self.sync.export(index.chunks, project_root=self.project_root)

    def sync_import(
        self,
        source_dir: str,
        *,
        source_kind: str = "workspace",
        source_root: str | None = None,
    ) -> dict[str, Any]:
        """Import chunks from an exported sync directory."""
        result = self.sync.import_chunks(Path(source_dir), source_kind=source_kind, source_root=source_root)
        if result.get("imported"):
            self._sync_sqlite_from_index(self._load_index())
        self._record_ledger(
            action="sync_import",
            status="applied" if result.get("imported") else ("conflict" if result.get("conflicts") else "skipped"),
            summary="Imported sync context",
            metadata={
                "source_dir": source_dir,
                "source_kind": source_kind,
                "source_root": source_root,
                "imported": result.get("imported", 0),
                "skipped": result.get("skipped", 0),
                "conflict_count": result.get("conflict_count", len(result.get("conflicts") or [])),
            },
        )
        return result

    def sync_status(self) -> dict[str, Any]:
        """Return sync status."""
        return self.sync.status()

    def _normalize_project_relpath(self, path: str) -> str:
        normalized = _normalize_relpath(path)
        candidate = Path(normalized)
        if candidate.is_absolute():
            try:
                return candidate.resolve().relative_to(self.project_root).as_posix()
            except (OSError, ValueError):
                return normalized
        return normalized


def _normalize_relpath(path: str) -> str:
    normalized = Path(path).as_posix()
    while normalized.startswith("./"):
        normalized = normalized[2:]
    return normalized


def _tokenize(text: str) -> list[str]:
    return [token for token in "".join(ch.lower() if ch.isalnum() else " " for ch in text).split() if len(token) >= 2]
