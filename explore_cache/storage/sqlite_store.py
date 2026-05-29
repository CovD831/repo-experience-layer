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

CREATE TABLE IF NOT EXISTS chunk_leaves (
    id              TEXT PRIMARY KEY,
    chunk_id        TEXT NOT NULL,
    anchor          TEXT NOT NULL,
    title           TEXT NOT NULL DEFAULT '',
    kind            TEXT NOT NULL DEFAULT 'summary',
    source_kind     TEXT NOT NULL DEFAULT 'workspace',
    source_root     TEXT NOT NULL DEFAULT '.',
    summary         TEXT NOT NULL DEFAULT '',
    evidence        TEXT NOT NULL DEFAULT '',
    tags            TEXT NOT NULL DEFAULT '',
    files           TEXT NOT NULL DEFAULT '',
    symbols         TEXT NOT NULL DEFAULT '',
    metadata        TEXT NOT NULL DEFAULT '{}',
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL,
    status          TEXT NOT NULL DEFAULT 'fresh',
    invalidated     INTEGER NOT NULL DEFAULT 0,
    FOREIGN KEY(chunk_id) REFERENCES chunks(id) ON DELETE CASCADE
);

CREATE VIRTUAL TABLE IF NOT EXISTS chunk_leaves_fts USING fts5(
    title, summary, evidence, tags, files, symbols,
    content='chunk_leaves',
    content_rowid='rowid'
);

CREATE TRIGGER IF NOT EXISTS leaf_fts_insert AFTER INSERT ON chunk_leaves BEGIN
    INSERT INTO chunk_leaves_fts(rowid, title, summary, evidence, tags, files, symbols)
    VALUES (new.rowid, new.title, new.summary, new.evidence, new.tags, new.files, new.symbols);
END;

CREATE TRIGGER IF NOT EXISTS leaf_fts_delete AFTER DELETE ON chunk_leaves BEGIN
    INSERT INTO chunk_leaves_fts(chunk_leaves_fts, rowid, title, summary, evidence, tags, files, symbols)
    VALUES ('delete', old.rowid, old.title, old.summary, old.evidence, old.tags, old.files, old.symbols);
END;

CREATE TRIGGER IF NOT EXISTS leaf_fts_update AFTER UPDATE ON chunk_leaves BEGIN
    INSERT INTO chunk_leaves_fts(chunk_leaves_fts, rowid, title, summary, evidence, tags, files, symbols)
    VALUES ('delete', old.rowid, old.title, old.summary, old.evidence, old.tags, old.files, old.symbols);
    INSERT INTO chunk_leaves_fts(rowid, title, summary, evidence, tags, files, symbols)
    VALUES (new.rowid, new.title, new.summary, new.evidence, new.tags, new.files, new.symbols);
END;

CREATE INDEX IF NOT EXISTS idx_chunk_leaves_chunk  ON chunk_leaves(chunk_id);
CREATE INDEX IF NOT EXISTS idx_chunk_leaves_kind   ON chunk_leaves(kind);
CREATE INDEX IF NOT EXISTS idx_chunk_leaves_source ON chunk_leaves(source_kind, source_root);
CREATE INDEX IF NOT EXISTS idx_chunk_leaves_status ON chunk_leaves(status, invalidated);

CREATE TABLE IF NOT EXISTS code_graph_runs (
    id              TEXT PRIMARY KEY,
    project_root    TEXT NOT NULL DEFAULT '',
    indexed_at      TEXT NOT NULL,
    files_indexed   INTEGER NOT NULL DEFAULT 0,
    status          TEXT NOT NULL DEFAULT 'ok',
    metadata        TEXT NOT NULL DEFAULT '{}'
);

CREATE TABLE IF NOT EXISTS code_symbols (
    id              TEXT PRIMARY KEY,
    file            TEXT NOT NULL,
    language        TEXT NOT NULL DEFAULT 'python',
    name            TEXT NOT NULL,
    qualname        TEXT NOT NULL DEFAULT '',
    kind            TEXT NOT NULL,
    line_start      INTEGER NOT NULL DEFAULT 0,
    line_end        INTEGER NOT NULL DEFAULT 0,
    col_start       INTEGER NOT NULL DEFAULT 0,
    col_end         INTEGER NOT NULL DEFAULT 0,
    signature       TEXT NOT NULL DEFAULT '',
    file_hash       TEXT NOT NULL DEFAULT '',
    updated_at      TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS code_imports (
    id              TEXT PRIMARY KEY,
    file            TEXT NOT NULL,
    language        TEXT NOT NULL DEFAULT 'python',
    module          TEXT NOT NULL DEFAULT '',
    name            TEXT NOT NULL DEFAULT '',
    alias           TEXT NOT NULL DEFAULT '',
    kind            TEXT NOT NULL,
    line            INTEGER NOT NULL DEFAULT 0,
    file_hash       TEXT NOT NULL DEFAULT '',
    updated_at      TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS code_references (
    id              TEXT PRIMARY KEY,
    file            TEXT NOT NULL,
    language        TEXT NOT NULL DEFAULT 'python',
    symbol_name     TEXT NOT NULL DEFAULT '',
    reference_name  TEXT NOT NULL DEFAULT '',
    kind            TEXT NOT NULL DEFAULT 'call',
    line            INTEGER NOT NULL DEFAULT 0,
    col             INTEGER NOT NULL DEFAULT 0,
    context         TEXT NOT NULL DEFAULT '',
    file_hash       TEXT NOT NULL DEFAULT '',
    updated_at      TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_code_symbols_name    ON code_symbols(name);
CREATE INDEX IF NOT EXISTS idx_code_symbols_qual    ON code_symbols(qualname);
CREATE INDEX IF NOT EXISTS idx_code_symbols_file    ON code_symbols(file);
CREATE INDEX IF NOT EXISTS idx_code_imports_file    ON code_imports(file);
CREATE INDEX IF NOT EXISTS idx_code_imports_module  ON code_imports(module);
CREATE INDEX IF NOT EXISTS idx_code_refs_name       ON code_references(reference_name);
CREATE INDEX IF NOT EXISTS idx_code_refs_file       ON code_references(file);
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


@dataclass
class LeafSearchResult:
    id: str
    chunk_id: str
    anchor: str
    title: str
    kind: str
    source_kind: str
    source_root: str
    summary: str
    evidence: str
    tags: list[str]
    files: list[str]
    symbols: list[str]
    status: str
    score: float
    metadata: dict[str, Any] = field(default_factory=dict)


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
        self._ensure_column("code_symbols", "language", "TEXT NOT NULL DEFAULT 'python'")
        self._ensure_column("code_imports", "language", "TEXT NOT NULL DEFAULT 'python'")
        self._ensure_column("code_references", "language", "TEXT NOT NULL DEFAULT 'python'")
        self.conn.execute("CREATE INDEX IF NOT EXISTS idx_code_symbols_lang ON code_symbols(language)")
        self.conn.execute("CREATE INDEX IF NOT EXISTS idx_code_imports_lang ON code_imports(language)")
        self.conn.execute("CREATE INDEX IF NOT EXISTS idx_code_refs_lang ON code_references(language)")
        self.conn.commit()

    def _ensure_column(self, table: str, column: str, definition: str) -> None:
        rows = self.conn.execute(f"PRAGMA table_info({table})").fetchall()
        if column not in {str(row["name"]) for row in rows}:
            self.conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")
            self.conn.commit()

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

    def search_leaves(
        self,
        query: str,
        limit: int = 10,
        source_kind: str | None = None,
        source_root: str | None = None,
        bm25_floor: float = FTS_BM25_FLOOR,
    ) -> list[LeafSearchResult]:
        """FTS5 search over fine-grained chunk leaves."""
        fts_query = _sanitize_fts(query)
        sql = """
            SELECT l.id, l.chunk_id, l.anchor, l.title, l.kind,
                   l.source_kind, l.source_root, l.summary, l.evidence,
                   l.tags, l.files, l.symbols, l.metadata, l.status, fts.rank
            FROM chunk_leaves_fts fts
            JOIN chunk_leaves l ON l.rowid = fts.rowid
            WHERE chunk_leaves_fts MATCH ?
              AND l.invalidated = 0
        """
        params: list[Any] = [fts_query]
        if source_kind:
            sql += " AND l.source_kind = ?"
            params.append(source_kind)
        if source_root:
            sql += " AND l.source_root = ?"
            params.append(source_root)
        sql += " ORDER BY fts.rank LIMIT ?"
        params.append(limit)
        rows = self.conn.execute(sql, params).fetchall()
        results: list[LeafSearchResult] = []
        for row in rows:
            if row["rank"] is not None and row["rank"] < bm25_floor:
                continue
            results.append(
                LeafSearchResult(
                    id=row["id"],
                    chunk_id=row["chunk_id"],
                    anchor=row["anchor"],
                    title=row["title"],
                    kind=row["kind"],
                    source_kind=row["source_kind"],
                    source_root=row["source_root"],
                    summary=row["summary"],
                    evidence=row["evidence"],
                    tags=json.loads(row["tags"]) if row["tags"] else [],
                    files=json.loads(row["files"]) if row["files"] else [],
                    symbols=json.loads(row["symbols"]) if row["symbols"] else [],
                    status=row["status"],
                    score=float(row["rank"]) if row["rank"] is not None else 0.0,
                    metadata=json.loads(row["metadata"]) if row["metadata"] else {},
                )
            )
        return results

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

    def replace_chunk_leaves(
        self,
        chunk_id: str,
        leaves: list[Any],
        *,
        created_at: str,
        updated_at: str,
        status: str = "fresh",
        invalidated: bool = False,
    ) -> int:
        """Replace the materialized leaf index for a chunk."""
        self.conn.execute("DELETE FROM chunk_leaves WHERE chunk_id = ?", [chunk_id])
        for leaf in leaves:
            leaf_dict = leaf.to_dict() if hasattr(leaf, "to_dict") else dict(leaf)
            self.conn.execute(
                """INSERT OR REPLACE INTO chunk_leaves
                    (id, chunk_id, anchor, title, kind, source_kind, source_root,
                     summary, evidence, tags, files, symbols, metadata,
                     created_at, updated_at, status, invalidated)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                [
                    leaf_dict["id"],
                    leaf_dict.get("chunk_id", chunk_id),
                    leaf_dict.get("anchor", leaf_dict["id"]),
                    leaf_dict.get("title", ""),
                    leaf_dict.get("kind", "summary"),
                    leaf_dict.get("source_kind", "workspace"),
                    leaf_dict.get("source_root", "."),
                    leaf_dict.get("summary", ""),
                    leaf_dict.get("evidence", ""),
                    json.dumps(leaf_dict.get("tags", [])),
                    json.dumps(leaf_dict.get("files", [])),
                    json.dumps(leaf_dict.get("symbols", [])),
                    json.dumps(leaf_dict.get("metadata", {})),
                    created_at,
                    updated_at,
                    status,
                    1 if invalidated else 0,
                ],
            )
        self.conn.commit()
        return len(leaves)

    # -- Code graph --

    def replace_graph_file(
        self,
        file: str,
        *,
        file_hash: str,
        language: str = "python",
        symbols: list[dict[str, Any]],
        imports: list[dict[str, Any]],
        references: list[dict[str, Any]],
        updated_at: str | None = None,
    ) -> dict[str, int]:
        """Replace all graph facts for one source file."""
        ts = updated_at or _iso_now()
        for table in ("code_symbols", "code_imports", "code_references"):
            self.conn.execute(f"DELETE FROM {table} WHERE file = ?", [file])
        for idx, symbol in enumerate(symbols):
            self.conn.execute(
                """INSERT OR REPLACE INTO code_symbols
                    (id, file, language, name, qualname, kind, line_start, line_end,
                     col_start, col_end, signature, file_hash, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                [
                    symbol.get("id") or _graph_id("sym", language, file, symbol.get("qualname") or symbol.get("name") or "", idx),
                    file,
                    symbol.get("language") or language,
                    symbol.get("name", ""),
                    symbol.get("qualname", symbol.get("name", "")),
                    symbol.get("kind", "symbol"),
                    int(symbol.get("line_start", 0) or 0),
                    int(symbol.get("line_end", 0) or 0),
                    int(symbol.get("col_start", 0) or 0),
                    int(symbol.get("col_end", 0) or 0),
                    symbol.get("signature", ""),
                    file_hash,
                    ts,
                ],
            )
        for idx, imp in enumerate(imports):
            self.conn.execute(
                """INSERT OR REPLACE INTO code_imports
                    (id, file, language, module, name, alias, kind, line, file_hash, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                [
                    imp.get("id") or _graph_id("imp", language, file, imp.get("module") or imp.get("name") or "", idx),
                    file,
                    imp.get("language") or language,
                    imp.get("module", ""),
                    imp.get("name", ""),
                    imp.get("alias", ""),
                    imp.get("kind", "import"),
                    int(imp.get("line", 0) or 0),
                    file_hash,
                    ts,
                ],
            )
        for idx, ref in enumerate(references):
            self.conn.execute(
                """INSERT OR REPLACE INTO code_references
                    (id, file, language, symbol_name, reference_name, kind, line, col, context, file_hash, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                [
                    ref.get("id") or _graph_id("ref", language, file, ref.get("reference_name") or "", idx),
                    file,
                    ref.get("language") or language,
                    ref.get("symbol_name", ""),
                    ref.get("reference_name", ""),
                    ref.get("kind", "call"),
                    int(ref.get("line", 0) or 0),
                    int(ref.get("col", 0) or 0),
                    ref.get("context", ""),
                    file_hash,
                    ts,
                ],
            )
        self.conn.commit()
        return {"symbols": len(symbols), "imports": len(imports), "references": len(references)}

    def record_graph_run(
        self,
        run_id: str,
        *,
        project_root: str,
        files_indexed: int,
        status: str = "ok",
        metadata: dict[str, Any] | None = None,
    ) -> None:
        self.conn.execute(
            """INSERT OR REPLACE INTO code_graph_runs
                (id, project_root, indexed_at, files_indexed, status, metadata)
               VALUES (?, ?, ?, ?, ?, ?)""",
            [run_id, project_root, _iso_now(), files_indexed, status, json.dumps(metadata or {})],
        )
        self.conn.commit()

    def search_symbols(self, query: str, limit: int = 20, language: str | None = None) -> list[dict[str, Any]]:
        like = f"%{query}%"
        params: list[Any] = [like, like, like]
        language_filter = ""
        if language:
            language_filter = " AND language = ?"
            params.append(language)
        params.extend([query, query, like, like])
        params.append(limit)
        rows = self.conn.execute(
            """SELECT * FROM code_symbols
               WHERE (name LIKE ? OR qualname LIKE ? OR file LIKE ?)"""
            + language_filter +
            """
               ORDER BY
                 CASE
                   WHEN name = ? OR qualname = ? THEN 0
                   WHEN name LIKE ? OR qualname LIKE ? THEN 1
                   ELSE 2
                 END,
                 file,
                 line_start
               LIMIT ?""",
            params,
        ).fetchall()
        return [dict(row) for row in rows]

    def impact_files(self, query: str, limit: int = 20, language: str | None = None) -> list[dict[str, Any]]:
        like = f"%{query}%"
        files: dict[str, dict[str, Any]] = {}
        symbol_params: list[Any] = [like, like]
        ref_params: list[Any] = [like, like]
        symbol_language = ""
        ref_language = ""
        if language:
            symbol_language = " AND language = ?"
            ref_language = " AND language = ?"
            symbol_params.append(language)
            ref_params.append(language)
        for row in self.conn.execute(
            """SELECT file, language, name AS match, kind, line_start AS line
               FROM code_symbols
               WHERE (name LIKE ? OR qualname LIKE ?)"""
            + symbol_language,
            symbol_params,
        ).fetchall():
            files.setdefault(row["file"], {"file": row["file"], "matches": []})["matches"].append(dict(row))
        for row in self.conn.execute(
            """SELECT file, language, reference_name AS match, kind, line
               FROM code_references
               WHERE (reference_name LIKE ? OR symbol_name LIKE ?)"""
            + ref_language,
            ref_params,
        ).fetchall():
                files.setdefault(row["file"], {"file": row["file"], "matches": []})["matches"].append(dict(row))
        return list(files.values())[:limit]

    def graph_file_hash(self, file: str, language: str | None = None) -> str | None:
        for table in ("code_symbols", "code_imports", "code_references"):
            params: list[Any] = [file]
            language_filter = ""
            if language:
                language_filter = " AND language = ?"
                params.append(language)
            row = self.conn.execute(
                f"SELECT file_hash FROM {table} WHERE file = ?{language_filter} LIMIT 1",
                params,
            ).fetchone()
            if row and row["file_hash"]:
                return str(row["file_hash"])
        return None

    def graph_facts_for_files(self, files: list[str], *, limit_per_kind: int = 50) -> dict[str, dict[str, list[dict[str, Any]]]]:
        """Return indexed graph facts grouped by source file.

        This is intentionally file-scoped so auto-write can attach evidence only
        for files the agent actually read, without scanning or inferring broader
        repository context.
        """
        facts: dict[str, dict[str, list[dict[str, Any]]]] = {
            file: {"symbols": [], "imports": [], "references": []}
            for file in sorted(set(files))
        }
        if not facts:
            return facts
        for file in facts:
            symbol_rows = self.conn.execute(
                """SELECT file, language, name, qualname, kind, line_start, line_end, signature, file_hash, updated_at
                   FROM code_symbols
                   WHERE file = ?
                   ORDER BY line_start, qualname
                   LIMIT ?""",
                [file, limit_per_kind],
            ).fetchall()
            facts[file]["symbols"] = [dict(row) for row in symbol_rows]
            import_rows = self.conn.execute(
                """SELECT file, language, module, name, alias, kind, line, file_hash, updated_at
                   FROM code_imports
                   WHERE file = ?
                   ORDER BY line, module, name
                   LIMIT ?""",
                [file, limit_per_kind],
            ).fetchall()
            facts[file]["imports"] = [dict(row) for row in import_rows]
            reference_rows = self.conn.execute(
                """SELECT file, language, symbol_name, reference_name, kind, line, col, context, file_hash, updated_at
                   FROM code_references
                   WHERE file = ?
                   ORDER BY line, reference_name
                   LIMIT ?""",
                [file, limit_per_kind],
            ).fetchall()
            facts[file]["references"] = [dict(row) for row in reference_rows]
        return facts

    def graph_stats(self) -> dict[str, Any]:
        """Return lightweight code graph row/file counts."""
        counts: dict[str, int] = {}
        for name, table in (
            ("symbols", "code_symbols"),
            ("imports", "code_imports"),
            ("references", "code_references"),
        ):
            row = self.conn.execute(f"SELECT COUNT(*) AS count FROM {table}").fetchone()
            counts[name] = int(row["count"] or 0)
        rows = self.conn.execute(
            """SELECT file FROM code_symbols
               UNION SELECT file FROM code_imports
               UNION SELECT file FROM code_references
               ORDER BY file"""
        ).fetchall()
        files = [str(row["file"]) for row in rows]
        language_rows = self.conn.execute(
            """SELECT language, COUNT(DISTINCT file) AS count FROM (
                   SELECT file, language FROM code_symbols
                   UNION ALL SELECT file, language FROM code_imports
                   UNION ALL SELECT file, language FROM code_references
               )
               GROUP BY language
               ORDER BY language"""
        ).fetchall()
        return {
            "indexed_files": len(files),
            "files": files,
            "by_language": {str(row["language"]): int(row["count"] or 0) for row in language_rows},
            **counts,
        }

    def leaf_quality_stats(self, *, duplicate_limit: int = 20) -> dict[str, Any]:
        """Return deterministic quality counters for materialized leaves."""
        rows = self.conn.execute(
            """SELECT id, chunk_id, kind, source_kind, source_root,
                      summary, evidence, files, metadata
               FROM chunk_leaves
               WHERE invalidated = 0"""
        ).fetchall()
        by_kind: dict[str, int] = {}
        by_source: dict[str, int] = {}
        duplicate_map: dict[tuple[str, str, str, str], list[str]] = {}
        missing_evidence = 0
        low_quality = 0
        graph_symbols = 0
        graph_imports = 0
        graph_references = 0
        graph_evidence_leaves = 0
        experience_leaves = 0
        by_quality_state: dict[str, int] = {}
        stale_experience_leaves = 0
        unsupported_experience_leaves = 0
        experience_kinds = {
            "orientation",
            "scope_hint",
            "negative_hint",
            "pitfall",
            "failed_attempt",
            "invariant",
            "test_hint",
        }
        for row in rows:
            kind = str(row["kind"])
            source = f"{row['source_kind']}:{row['source_root']}"
            by_kind[kind] = by_kind.get(kind, 0) + 1
            by_source[source] = by_source.get(source, 0) + 1
            summary = str(row["summary"] or "")
            evidence = str(row["evidence"] or "")
            if not evidence.strip():
                missing_evidence += 1
            if len(summary.strip()) < 20:
                low_quality += 1
            files = str(row["files"] or "[]")
            key = (kind, str(row["source_root"] or ""), files, " ".join(summary.lower().split())[:240])
            duplicate_map.setdefault(key, []).append(str(row["id"]))
            try:
                metadata = json.loads(row["metadata"] or "{}")
            except json.JSONDecodeError:
                metadata = {}
            if isinstance(metadata, dict):
                quality_state = str(metadata.get("quality_state") or "fresh")
                by_quality_state[quality_state] = by_quality_state.get(quality_state, 0) + 1
                symbol_count = len(metadata.get("graph_symbols") or [])
                import_count = len(metadata.get("graph_imports") or [])
                reference_count = len(metadata.get("graph_references") or [])
                graph_symbols += symbol_count
                graph_imports += import_count
                graph_references += reference_count
                if symbol_count or import_count or reference_count:
                    graph_evidence_leaves += 1
                if kind in experience_kinds:
                    experience_leaves += 1
                    if quality_state in {"stale", "suppressed", "conflicting", "superseded"}:
                        stale_experience_leaves += 1
                    if not metadata.get("validation_hint") and not evidence.strip():
                        unsupported_experience_leaves += 1
        duplicates = [
            {"signature": "|".join(key), "count": len(ids), "leaf_ids": ids[:10]}
            for key, ids in duplicate_map.items()
            if len(ids) > 1
        ]
        duplicates.sort(key=lambda item: item["count"], reverse=True)
        total = len(rows)
        return {
            "total_leaves": total,
            "by_kind": by_kind,
            "by_source": by_source,
            "missing_evidence": missing_evidence,
            "low_quality": low_quality,
            "duplicate_signature_count": len(duplicates),
            "duplicate_signatures": duplicates[:duplicate_limit],
            "graph_evidence_leaves": graph_evidence_leaves,
            "graph_evidence_coverage": 0.0 if total == 0 else graph_evidence_leaves / total,
            "graph_symbols": graph_symbols,
            "graph_imports": graph_imports,
            "graph_references": graph_references,
            "experience_leaves": experience_leaves,
            "experience_leaf_coverage": 0.0 if total == 0 else experience_leaves / total,
            "experience_by_quality_state": by_quality_state,
            "stale_experience_leaves": stale_experience_leaves,
            "unsupported_experience_leaves": unsupported_experience_leaves,
        }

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
            self.replace_chunk_leaves(
                chunk_id,
                getattr(chunk, "leaves", []),
                created_at=created_at,
                updated_at=updated_at,
                status=status,
                invalidated=bool(invalidated),
            )
            count += 1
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


def _graph_id(prefix: str, *parts: Any) -> str:
    content = "||".join([prefix, *[str(part) for part in parts]])
    return f"{prefix}-{hashlib.sha1(content.encode('utf-8')).hexdigest()[:16]}"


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
