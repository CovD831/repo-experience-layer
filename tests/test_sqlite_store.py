"""Tests for SQLite + FTS5 search layer."""
from __future__ import annotations

import json
import tempfile
from pathlib import Path

import pytest

from explore_cache.storage.sqlite_store import (
    FtsSearchResult,
    SqliteStore,
    _content_hash,
    _sanitize_fts,
    _iso_now,
)


@pytest.fixture
def store():
    with tempfile.TemporaryDirectory() as td:
        s = SqliteStore(Path(td))
        yield s
        s.close()


@pytest.fixture
def populated_store(store):
    store.upsert_chunk(
        "auth-login-abc",
        "explore-cache/chunks/auth-login-abc.md",
        "fix login redirect bug",
        "Login middleware redirects unauthenticated users to /auth/login",
        ["auth", "login", "middleware"],
        ["src/auth/login.py", "src/auth/middleware.py"],
        ["src/auth"],
        "2026-05-20T10:00:00Z",
        "2026-05-20T10:00:00Z",
    )
    store.upsert_chunk(
        "auth-session-def",
        "explore-cache/chunks/auth-session-def.md",
        "session token refresh",
        "Session tokens expire after 1 hour and must be refreshed",
        ["auth", "session", "tokens"],
        ["src/auth/session.py"],
        ["src/auth"],
        "2026-05-20T11:00:00Z",
        "2026-05-20T11:00:00Z",
    )
    store.upsert_chunk(
        "api-users-ghi",
        "explore-cache/chunks/api-users-ghi.md",
        "user API endpoints",
        "REST API for user CRUD operations",
        ["api", "users", "crud"],
        ["src/api/users.py"],
        ["src/api"],
        "2026-05-20T12:00:00Z",
        "2026-05-20T12:00:00Z",
    )
    return store


class TestSanitizeFts:
    def test_simple_query(self):
        assert _sanitize_fts("auth login") == '"auth" "login"'

    def test_special_chars_stripped(self):
        result = _sanitize_fts('auth "login"')
        assert '"' not in result.replace('"auth"', "").replace('"login"', "")

    def test_empty_query(self):
        assert _sanitize_fts("  ") == '""'

    def test_single_term(self):
        assert _sanitize_fts("auth") == '"auth"'


class TestContentHash:
    def test_deterministic(self):
        h1 = _content_hash("task", "summary", ["a.py", "b.py"])
        h2 = _content_hash("task", "summary", ["b.py", "a.py"])
        assert h1 == h2

    def test_different_content_different_hash(self):
        h1 = _content_hash("task1", "summary", ["a.py"])
        h2 = _content_hash("task2", "summary", ["a.py"])
        assert h1 != h2


class TestSqliteStore:
    def test_init_creates_db(self):
        with tempfile.TemporaryDirectory() as td:
            s = SqliteStore(Path(td))
            s.conn  # Force lazy init
            assert s.db_path.exists()
            s.close()

    def test_upsert_and_get(self, store):
        store.upsert_chunk(
            "chunk-1",
            "path.md",
            "test task",
            "test summary",
            ["tag1"],
            ["file.py"],
            ["dir"],
            "2026-01-01T00:00:00Z",
            "2026-01-01T00:00:00Z",
        )
        result = store.get_chunk("chunk-1")
        assert result is not None
        assert result["task"] == "test task"

    def test_fts_search_returns_results(self, populated_store):
        results = populated_store.search("auth login")
        assert len(results) >= 1
        assert results[0].id == "auth-login-abc"

    def test_fts_search_ranking(self, populated_store):
        results = populated_store.search("auth")
        assert len(results) >= 2
        ids = [r.id for r in results[:2]]
        assert "auth-login-abc" in ids
        assert "auth-session-def" in ids

    def test_fts_search_no_results(self, populated_store):
        results = populated_store.search("nonexistent_xyz")
        assert len(results) == 0

    def test_search_by_topic(self, populated_store):
        populated_store.upsert_chunk(
            "topic-chunk",
            "path.md",
            "topic task",
            "topic summary",
            ["topic"],
            ["file.py"],
            ["dir"],
            "2026-01-01T00:00:00Z",
            "2026-01-01T00:00:00Z",
            topic_key="architecture/auth-model",
        )
        results = populated_store.search_by_topic("architecture/auth-model")
        assert len(results) >= 1
        assert results[0].id == "topic-chunk"

    def test_deduplication_by_content_hash(self, store):
        now = _iso_now()
        store.upsert_chunk(
            "chunk-1",
            "path.md",
            "same task",
            "same summary",
            ["tag"],
            ["file.py"],
            ["dir"],
            now,
            now,
        )
        dup_id = store.upsert_chunk(
            "chunk-2",
            "path2.md",
            "same task",
            "same summary",
            ["tag"],
            ["file.py"],
            ["dir"],
            now,
            now,
        )
        assert dup_id == "chunk-1"

    def test_topic_key_upsert(self, store):
        store.upsert_chunk(
            "chunk-1",
            "path.md",
            "task v1",
            "summary v1",
            ["tag"],
            ["file.py"],
            ["dir"],
            "2026-01-01T00:00:00Z",
            "2026-01-01T00:00:00Z",
            topic_key="arch/auth",
        )
        result_id = store.upsert_chunk(
            "chunk-2",
            "path2.md",
            "task v2",
            "summary v2",
            ["tag"],
            ["file2.py"],
            ["dir"],
            "2026-01-01T00:01:00Z",
            "2026-01-01T00:01:00Z",
            topic_key="arch/auth",
        )
        # Upsert returns existing ID but updates content
        assert result_id == "chunk-1"
        results = store.search_by_topic("arch/auth")
        assert len(results) == 1
        assert results[0].task == "task v2"
        assert results[0].id == "chunk-1"

    def test_touch_chunk(self, store):
        store.upsert_chunk(
            "chunk-1",
            "path.md",
            "task",
            "summary",
            ["tag"],
            ["file.py"],
            ["dir"],
            "2026-01-01T00:00:00Z",
            "2026-01-01T00:00:00Z",
        )
        store.touch_chunk("chunk-1")
        row = store.get_chunk("chunk-1")
        assert row["access_count"] == 1

    def test_stats(self, populated_store):
        stats = populated_store.stats()
        assert stats["total"] == 3
        assert stats["active"] == 3

    def test_code_graph_replace_query_and_idempotency(self, store):
        result = store.replace_graph_file(
            "src/a.py",
            file_hash="hash-1",
            symbols=[
                {"name": "Service", "qualname": "Service", "kind": "class", "line_start": 1, "line_end": 5},
                {"name": "run", "qualname": "Service.run", "kind": "function", "line_start": 2, "line_end": 4},
            ],
            imports=[{"module": "os", "name": "os", "kind": "import", "line": 1}],
            references=[{"symbol_name": "Service.run", "reference_name": "helper", "kind": "call", "line": 3}],
        )
        assert result == {"symbols": 2, "imports": 1, "references": 1}
        assert [row["qualname"] for row in store.search_symbols("Service")] == ["Service", "Service.run"]
        impact = store.impact_files("helper")
        assert impact[0]["file"] == "src/a.py"

        store.replace_graph_file(
            "src/a.py",
            file_hash="hash-2",
            symbols=[{"name": "only", "qualname": "only", "kind": "function", "line_start": 10}],
            imports=[],
            references=[],
        )
        assert [row["name"] for row in store.search_symbols("only")] == ["only"]
        assert store.search_symbols("Service") == []

    def test_graph_facts_for_files_groups_by_file(self, store):
        store.replace_graph_file(
            "src/a.py",
            file_hash="hash-1",
            symbols=[{"name": "Service", "qualname": "Service", "kind": "class", "line_start": 1}],
            imports=[{"module": "os", "name": "os", "kind": "import", "line": 1}],
            references=[{"symbol_name": "Service.run", "reference_name": "helper", "kind": "call", "line": 3}],
        )
        store.replace_graph_file(
            "src/b.py",
            file_hash="hash-2",
            symbols=[{"name": "other", "qualname": "other", "kind": "function", "line_start": 1}],
            imports=[],
            references=[],
        )

        facts = store.graph_facts_for_files(["src/a.py", "src/missing.py"])

        assert facts["src/a.py"]["symbols"][0]["qualname"] == "Service"
        assert facts["src/a.py"]["imports"][0]["module"] == "os"
        assert facts["src/a.py"]["references"][0]["reference_name"] == "helper"
        assert facts["src/missing.py"] == {"symbols": [], "imports": [], "references": []}
        assert "src/b.py" not in facts

    def test_graph_and_leaf_quality_stats(self, store):
        store.replace_graph_file(
            "src/a.py",
            file_hash="hash-1",
            symbols=[{"name": "Service", "qualname": "Service", "kind": "class", "line_start": 1}],
            imports=[{"module": "os", "name": "os", "kind": "import", "line": 1}],
            references=[{"symbol_name": "Service.run", "reference_name": "helper", "kind": "call", "line": 3}],
        )
        now = _iso_now()
        store.upsert_chunk(
            "chunk-1",
            "path.md",
            "inspect service",
            "Reusable summary about Service behavior.",
            ["graph"],
            ["src/a.py"],
            ["src"],
            now,
            now,
        )
        store.replace_chunk_leaves(
            "chunk-1",
            [
                {
                    "id": "leaf-1",
                    "chunk_id": "chunk-1",
                    "anchor": "file-a",
                    "title": "src/a.py",
                    "kind": "file",
                    "source_kind": "workspace",
                    "source_root": ".",
                    "summary": "Reusable summary about Service behavior.",
                    "evidence": "Task: inspect",
                    "files": ["src/a.py"],
                    "tags": ["graph"],
                    "symbols": ["Service"],
                    "metadata": {"graph_symbols": [{"qualname": "Service"}]},
                },
                {
                    "id": "leaf-2",
                    "chunk_id": "chunk-1",
                    "anchor": "file-a-copy",
                    "title": "src/a.py",
                    "kind": "file",
                    "source_kind": "workspace",
                    "source_root": ".",
                    "summary": "Reusable summary about Service behavior.",
                    "evidence": "Task: inspect",
                    "files": ["src/a.py"],
                    "tags": ["graph"],
                    "symbols": ["Service"],
                    "metadata": {},
                },
            ],
            created_at=now,
            updated_at=now,
        )

        graph_stats = store.graph_stats()
        assert graph_stats["indexed_files"] == 1
        assert graph_stats["symbols"] == 1
        assert graph_stats["imports"] == 1
        assert graph_stats["references"] == 1

        leaf_stats = store.leaf_quality_stats()
        assert leaf_stats["total_leaves"] == 2
        assert leaf_stats["by_kind"]["file"] == 2
        assert leaf_stats["graph_evidence_leaves"] == 1
        assert leaf_stats["duplicate_signature_count"] == 1

    def test_wal_mode(self, store):
        row = store.conn.execute("PRAGMA journal_mode").fetchone()
        assert row[0] == "wal"

    def test_search_bm25_floor(self, populated_store):
        results = populated_store.search("auth login", bm25_floor=-100.0)
        assert len(results) >= 1

    def test_invalidated_excluded(self, store):
        store.upsert_chunk(
            "chunk-inv",
            "path.md",
            "task",
            "summary",
            ["tag"],
            ["file.py"],
            ["dir"],
            "2026-01-01T00:00:00Z",
            "2026-01-01T00:00:00Z",
        )
        store.conn.execute("UPDATE chunks SET invalidated = 1 WHERE id = ?", ["chunk-inv"])
        store.conn.commit()
        results = store.search("task")
        ids = [r.id for r in results]
        assert "chunk-inv" not in ids
