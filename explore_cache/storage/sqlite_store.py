"""SQLite + FTS5 search layer for explore-cache.

Mirrors Engram's SQLite + FTS5 pattern: WAL mode, full-text search with
BM25 ranking, content-hash deduplication, and topic-key upsert.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

FTS_BM25_FLOOR = -2.0
TOPIC_PRIORITY_SCORE = -1000.0  # Highest priority: topic lookups beat FTS

SCHEMA = """
CREATE TABLE IF NOT EXISTS chunks (
    id              TEXT PRIMARY KEY,
    path            TEXT NOT NULL,
    task            TEXT NOT NULL DEFAULT '',
    summary         TEXT NOT NULL DEFAULT '',
    tags            TEXT NOT NULL DEFAULT '',
    files           TEXT NOT NULL DEFAULT '',
    dirs            TEXT NOT NULL DEFAULT '',
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL,
    access_count    INTEGER NOT NULL DEFAULT 0,
    last_accessed_at TEXT,
    status          TEXT NOT NULL DEFAULT 'fresh',
    base_commit     TEXT,
    content_hash    TEXT,
    topic_key       TEXT,
    revision_count  INTEGER NOT NULL DEFAULT 1,
    duplicate_count INTEGER NOT NULL DEFAULT 1,
    last_seen_at    TEXT,
    invalidated     INTEGER NOT NULL DEFAULT 0
);

CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(
    task, summary, tags,
    content='chunks',
    content_rowid='rowid'
);

CREATE TRIGGER IF NOT EXISTS fts_insert AFTER INSERT ON chunks BEGIN
    INSERT INTO chunks_fts(rowid, task, summary, tags)
    VALUES (new.rowid, new.task, new.summary, new.tags);
END;

CREATE TRIGGER IF NOT EXISTS fts_delete AFTER DELETE ON chunks BEGIN
    INSERT INTO chunks_fts(chunks_fts, rowid, task, summary, tags)
    VALUES ('delete', old.rowid, old.task, old.summary, old.tags);
END;

CREATE TRIGGER IF NOT EXISTS fts_update AFTER UPDATE ON chunks BEGIN
    INSERT INTO chunks_fts(chunks_fts, rowid, task, summary, tags)
    VALUES ('delete', old.rowid, old.task, old.summary, old.tags);
    INSERT INTO chunks_fts(rowid, task, summary, tags)
    VALUES (new.rowid, new.task, new.summary, new.tags);
END;

CREATE INDEX IF NOT EXISTS idx_chunks_status   ON chunks(status);
CREATE INDEX IF NOT EXISTS idx_chunks_created  ON chunks(created_at DESC);
CREATE INDEX IF NOT EXISTS idx_chunks_topic    ON chunks(topic_key, status);
CREATE INDEX IF NOT EXISTS idx_chunks_hash     ON chunks(content_hash, status);
CREATE INDEX IF NOT EXISTS idx_chunks_invalid  ON chunks(invalidated);
"""

PRAGMAS = [
    "PRAGMA journal_mode = WAL",
    "PRAGMA busy_timeout = 5000",
    "PRAGMA synchronous = NORMAL",
    "PRAGMA foreign_keys = ON",
]


@dataclass
class FtsSearchResult:
    id: str
    task: str
    summary: str
    tags: list[str]
    files: list[str]
    status: str
    score: float
    access_count: int
    created_at: str


class SqliteStore:
    """SQLite + FTS5 search store."""

    def __init__(self, cache_dir: Path):
        self.cache_dir = cache_dir
        self.db_path = cache_dir / "explore_cache.db"
        self._conn: sqlite3.Connection | None = None

    @property
    def conn(self) -> sqlite3.Connection:
        if self._conn is None:
            self._conn = sqlite3.connect(str(self.db_path))
            self._conn.row_factory = sqlite3.Row
            self._conn.execute("PRAGMA journal_mode = WAL")
            for pragma in PRAGMAS[1:]:
                self._conn.execute(pragma)
            self._migrate()
        return self._conn

    def close(self) -> None:
        if self._conn:
            self._conn.close()
            self._conn = None

    def _migrate(self) -> None:
        self.conn.executescript(SCHEMA)

    # -- Search --

    def search(
        self,
        query: str,
        limit: int = 10,
        status_filter: str | None = None,
        bm25_floor: float = FTS_BM25_FLOOR,
    ) -> list[FtsSearchResult]:
        """FTS5 search with BM25 ranking."""
        fts_query = _sanitize_fts(query)
        sql = """
            SELECT c.id, c.task, c.summary, c.tags, c.files,
                   c.status, c.access_count, c.created_at,
                   fts.rank
            FROM chunks_fts fts
            JOIN chunks c ON c.rowid = fts.rowid
            WHERE chunks_fts MATCH ?
              AND c.invalidated = 0
        """
        params: list[Any] = [fts_query]

        if status_filter:
            sql += " AND c.status = ?"
            params.append(status_filter)

        sql += " ORDER BY fts.rank LIMIT ?"
        params.append(limit)

        rows = self.conn.execute(sql, params).fetchall()
        results: list[FtsSearchResult] = []
        for row in rows:
            if row["rank"] is not None and row["rank"] < bm25_floor:
                continue
            results.append(FtsSearchResult(
                id=row["id"],
                task=row["task"],
                summary=row["summary"],
                tags=json.loads(row["tags"]) if row["tags"] else [],
                files=json.loads(row["files"]) if row["files"] else [],
                status=row["status"],
                score=float(row["rank"]) if row["rank"] is not None else 0.0,
                access_count=row["access_count"],
                created_at=row["created_at"],
            ))
        return results

    def search_by_topic(
        self,
        topic_key: str,
        limit: int = 5,
    ) -> list[FtsSearchResult]:
        """Direct topic_key lookup (highest priority)."""
        sql = """
            SELECT id, task, summary, tags, files, status, access_count, created_at
            FROM chunks
            WHERE topic_key = ? AND invalidated = 0
            ORDER BY updated_at DESC LIMIT ?
        """
        rows = self.conn.execute(sql, [topic_key, limit]).fetchall()
        return [
            FtsSearchResult(
                id=row["id"],
                task=row["task"],
                summary=row["summary"],
                tags=json.loads(row["tags"]) if row["tags"] else [],
                files=json.loads(row["files"]) if row["files"] else [],
                status=row["status"],
                score=TOPIC_PRIORITY_SCORE,  # Highest priority
                access_count=row["access_count"],
                created_at=row["created_at"],
            )
            for row in rows
        ]

    # -- Write --

    def upsert_chunk(
        self,
        chunk_id: str,
        path: str,
        task: str,
        summary: str,
        tags: list[str],
        files: list[str],
        dirs: list[str],
        created_at: str,
        updated_at: str,
        status: str = "fresh",
        base_commit: str | None = None,
        topic_key: str | None = None,
    ) -> str:
        """Upsert a chunk with dedup and topic-key upsert support."""
        content_hash = _content_hash(task, summary, files)
        existing = self._check_deduplicate(content_hash, topic_key)
        if existing:
            if topic_key:
                # Topic-key upsert: update existing record with new content
                self.conn.execute(
                    "UPDATE chunks SET task=?, summary=?, tags=?, files=?, dirs=?, "
                    "updated_at=?, status=?, base_commit=?, content_hash=?, topic_key=?, "
                    "revision_count=revision_count+1 WHERE id=?",
                    [task, summary, json.dumps(tags), json.dumps(files), json.dumps(dirs),
                     updated_at, status, base_commit, content_hash, topic_key, existing],
                )
                self.conn.commit()
            else:
                # Content hash dedup: increment count
                self._increment_duplicate(existing, content_hash)
            return existing

        sql = """
            INSERT INTO chunks
                (id, path, task, summary, tags, files, dirs,
                 created_at, updated_at, status, base_commit,
                 content_hash, topic_key, revision_count)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """
        try:
            self.conn.execute(sql, [
                chunk_id, path, task, summary,
                json.dumps(tags), json.dumps(files), json.dumps(dirs),
                created_at, updated_at, status, base_commit,
                content_hash, topic_key, 1,
            ])
            self.conn.commit()
        except sqlite3.IntegrityError:
            # Row exists, update it
            self.conn.execute(
                "UPDATE chunks SET task=?, summary=?, tags=?, files=?, dirs=?, "
                "updated_at=?, status=?, base_commit=?, content_hash=?, topic_key=?, "
                "revision_count=revision_count+1 WHERE id=?",
                [task, summary, json.dumps(tags), json.dumps(files), json.dumps(dirs),
                 updated_at, status, base_commit, content_hash, topic_key, chunk_id],
            )
            self.conn.commit()
        return chunk_id

    def _check_deduplicate(
        self, content_hash: str, topic_key: str | None
    ) -> str | None:
        """Check for existing chunk via topic_key or content hash."""
        if topic_key:
            row = self.conn.execute(
                "SELECT id FROM chunks WHERE topic_key = ? AND invalidated = 0 ORDER BY updated_at DESC LIMIT 1",
                [topic_key],
            ).fetchone()
            if row:
                return row["id"]

        # Content hash dedup: check within 15-minute rolling window
        row = self.conn.execute(
            "SELECT id FROM chunks WHERE content_hash = ? AND invalidated = 0 "
            "AND (julianday('now') - julianday(created_at)) * 24 * 60 <= 15",
            [content_hash],
        ).fetchone()
        if row:
            return row["id"]
        return None

    def _increment_duplicate(self, chunk_id: str, content_hash: str) -> None:
        self.conn.execute(
            "UPDATE chunks SET duplicate_count = duplicate_count + 1, last_seen_at = datetime('now'), updated_at = ? WHERE id = ?",
            [_iso_now(), chunk_id],
        )
        self.conn.commit()

    # -- Access tracking --

    def touch_chunk(self, chunk_id: str) -> None:
        self.conn.execute(
            "UPDATE chunks SET access_count = access_count + 1, last_accessed_at = ? WHERE id = ?",
            [_iso_now(), chunk_id],
        )
        self.conn.commit()

    def get_chunk(self, chunk_id: str) -> dict[str, Any] | None:
        row = self.conn.execute(
            "SELECT * FROM chunks WHERE id = ?", [chunk_id]
        ).fetchone()
        if not row:
            return None
        return dict(row)

    # -- Sync with file index --

    def sync_from_file_index(
        self,
        index_chunks: dict[str, Any],
        project_root: Path | None = None,
    ) -> int:
        """Bulk sync chunks from the file-based index into SQLite.

        Returns count of new/updated chunks.
        """
        count = 0
        for chunk_id, chunk in index_chunks.items():
            existing = self.get_chunk(chunk_id)
            task_text = ""
            summary_text = ""
            if project_root:
                chunk_path = project_root / getattr(chunk, "path", "")
                if chunk_path.exists():
                    task_text, summary_text = _read_chunk_body(chunk_path)

            tags = getattr(chunk, "tags", [])
            files = getattr(chunk, "files", [])
            dirs = getattr(chunk, "dirs", [])
            created_at = getattr(chunk, "created_at", _iso_now())
            updated_at = getattr(chunk, "updated_at", _iso_now())
            status = getattr(chunk, "status", "fresh")
            base_commit = getattr(chunk, "base_commit", None)
            invalidated = 1 if getattr(chunk, "invalidated", False) else 0
            access_count = getattr(chunk, "access_count", 0)
            last_accessed = getattr(chunk, "last_accessed_at", None)

            if existing:
                self.conn.execute(
                    "UPDATE chunks SET task=?, summary=?, status=?, "
                    "access_count=?, last_accessed_at=?, updated_at=?, invalidated=? "
                    "WHERE id=?",
                    [task_text, summary_text, status, access_count,
                     last_accessed, _iso_now(), invalidated, chunk_id],
                )
            else:
                self.conn.execute(
                    """INSERT INTO chunks
                        (id, path, task, summary, tags, files, dirs,
                         created_at, updated_at, status, base_commit,
                         content_hash, topic_key, revision_count, invalidated,
                         access_count, last_accessed_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    [
                        chunk_id,
                        getattr(chunk, "path", ""),
                        task_text,
                        summary_text,
                        json.dumps(tags),
                        json.dumps(files),
                        json.dumps(dirs),
                        created_at,
                        updated_at,
                        status,
                        base_commit,
                        _content_hash(task_text, summary_text, files),
                        None,
                        1,
                        invalidated,
                        access_count,
                        last_accessed,
                    ],
                )
            count += 1
        self.conn.commit()
        return count

    def stats(self) -> dict[str, Any]:
        row = self.conn.execute(
            "SELECT COUNT(*) as total, "
            "SUM(CASE WHEN invalidated = 0 THEN 1 ELSE 0 END) as active, "
            "SUM(access_count) as total_accesses, "
            "SUM(duplicate_count) as total_duplicates "
            "FROM chunks"
        ).fetchone()
        return {
            "total": row["total"],
            "active": row["active"],
            "total_accesses": row["total_accesses"],
            "total_duplicates": row["total_duplicates"],
        }

    def __del__(self) -> None:
        self.close()


# -- Helpers --

def _read_chunk_body(chunk_path: Path) -> tuple[str, str]:
    """Extract task and summary from a chunk markdown file."""
    try:
        text = chunk_path.read_text(encoding="utf-8", errors="replace")
    except Exception:
        return "", ""

    task = ""
    summary = ""
    current_section = ""
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("# Summary"):
            current_section = "summary"
            continue
        elif stripped.startswith("# Task"):
            current_section = "task"
            continue
        elif stripped.startswith("#"):
            current_section = ""
            continue
        elif stripped.startswith("---"):
            continue

        if not stripped:
            continue

        if current_section == "summary" and not summary:
            summary = stripped
        elif current_section == "task" and not task:
            task = stripped
        elif current_section == "" and not summary and not task:
            if not summary:
                summary = stripped

    return task, summary


def _sanitize_fts(query: str) -> str:
    """Sanitize query for FTS5: wrap each term in quotes, escape special chars."""
    terms = query.strip().split()
    sanitized = []
    for term in terms:
        clean = term.replace('"', '').replace('*', '')
        if clean:
            sanitized.append(f'"{clean}"')
    return " ".join(sanitized) if sanitized else '""'


def _content_hash(task: str, summary: str, files: list[str]) -> str:
    """Generate a content hash for deduplication."""
    content = f"{task}||{summary}||{','.join(sorted(files))}"
    return hashlib.sha256(content.encode("utf-8")).hexdigest()[:16]


def _iso_now() -> str:
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _extract_task(chunk: Any) -> str:
    for attr in ("task", "title"):
        val = getattr(chunk, attr, None)
        if val:
            return str(val)
    return ""


def _extract_summary(chunk: Any) -> str:
    for attr in ("summary", "content", "observation"):
        val = getattr(chunk, attr, None)
        if val:
            return str(val)
    return ""
