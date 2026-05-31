"""Tests for conflict detection and relation management."""
from __future__ import annotations

import json
import tempfile
from pathlib import Path

import pytest

from explore_cache.core import RepoExperienceLayer
from explore_cache.relations import (
    RELATION_CONFLICTS,
    RELATION_DUPLICATE,
    RELATION_PENDING,
    RELATION_RELATED,
    RELATION_SUPERSEDES,
    ChunkRelation,
    RelationStore,
)


@pytest.fixture
def tmp_project():
    with tempfile.TemporaryDirectory() as td:
        project = Path(td)
        (project / "src").mkdir()
        (project / "src" / "auth").mkdir()
        (project / "src" / "auth" / "login.py").write_text("# login")
        (project / "src" / "auth" / "session.py").write_text("# session")
        (project / "src" / "api.py").write_text("# api")
        yield str(project)


@pytest.fixture
def cache(tmp_project):
    c = RepoExperienceLayer(tmp_project)
    c.init()
    return c


class TestRelationStore:
    def test_add_and_list(self, cache):
        rel = cache.relations.add_relation("chunk-a", "chunk-b")
        assert rel.source_id == "chunk-a"
        assert rel.target_id == "chunk-b"
        assert rel.relation == RELATION_PENDING

        relations = cache.relations.list_relations()
        assert len(relations) == 1

    def test_judge_relation(self, cache):
        rel = cache.relations.add_relation("chunk-a", "chunk-b")
        result = cache.relations.judge_relation(
            rel.id, RELATION_CONFLICTS, reason="contradictory conclusions"
        )
        assert result.relation == RELATION_CONFLICTS
        assert result.judged_at is not None

    def test_compare_chunks(self, cache):
        rel = cache.relations.compare(
            "chunk-a", "chunk-b", RELATION_DUPLICATE,
            confidence=0.95, reasoning="same files, same summary"
        )
        assert rel.relation == RELATION_DUPLICATE
        assert rel.confidence == 0.95

    def test_compare_not_conflict_is_noop(self, cache):
        rel = cache.relations.compare(
            "chunk-a", "chunk-b", "not_conflict",
            confidence=1.0, reasoning="unrelated"
        )
        assert rel.id == ""

    def test_stats(self, cache):
        cache.relations.add_relation("a", "b")
        cache.relations.add_relation("c", "d")
        stats = cache.relations.stats()
        assert stats["total"] == 2
        assert stats["pending"] == 2

    def test_list_filter_by_chunk(self, cache):
        cache.relations.add_relation("a", "b")
        cache.relations.add_relation("c", "a")
        relations = cache.relations.list_relations(chunk_id="a")
        assert len(relations) == 2

    def test_list_filter_by_status(self, cache):
        cache.relations.add_relation("a", "b")
        rel = cache.relations.add_relation("c", "d")
        cache.relations.judge_relation(rel.id, RELATION_CONFLICTS)
        pending = cache.relations.list_relations(status=RELATION_PENDING)
        assert len(pending) == 1


class TestCandidateDetection:
    def test_file_overlap_scores_high(self, cache):
        chunk_a = type(
            "Chunk", (),
            {"files": ["src/auth/login.py"], "tags": ["auth"], "dirs": ["src/auth"]}
        )()
        chunk_b = type(
            "Chunk", (),
            {"files": ["src/auth/login.py"], "tags": ["auth"], "dirs": ["src/auth"]}
        )()
        score = cache.relations._candidate_score(chunk_a, chunk_b)
        assert score >= 0.8

    def test_no_overlap_scores_low(self, cache):
        chunk_a = type(
            "Chunk", (),
            {"files": ["src/auth/login.py"], "tags": ["auth"], "dirs": ["src/auth"]}
        )()
        chunk_b = type(
            "Chunk", (),
            {"files": ["src/api.py"], "tags": ["api"], "dirs": ["src"]}
        )()
        score = cache.relations._candidate_score(chunk_a, chunk_b)
        assert score < 0.3

    def test_partial_overlap(self, cache):
        chunk_a = type(
            "Chunk", (),
            {"files": ["src/auth/login.py", "src/auth/session.py"], "tags": ["auth"], "dirs": ["src/auth"]}
        )()
        chunk_b = type(
            "Chunk", (),
            {"files": ["src/auth/session.py", "src/auth/middleware.py"], "tags": ["auth"], "dirs": ["src/auth"]}
        )()
        score = cache.relations._candidate_score(chunk_a, chunk_b)
        assert 0.3 <= score <= 0.9


class TestWriteWithCandidates:
    def test_write_returns_candidates(self, cache):
        # Write first chunk
        cache.write(
            "auth module v1",
            ["src/auth/login.py"],
            tags=["auth"],
            summary="Login uses JWT tokens",
        )
        # Write second chunk with overlapping files (different signature)
        result = cache.write(
            "auth module v2",
            ["src/auth/login.py", "src/auth/session.py"],
            tags=["auth"],
            summary="Login uses OAuth now",
        )
        assert "candidates" in result
        assert "judgment_required" in result
        assert result["judgment_required"] is True
        assert len(result["candidates"]) >= 1

    def test_no_candidates_for_unrelated_files(self, cache):
        cache.write(
            "auth module",
            ["src/auth/login.py"],
            tags=["auth"],
        )
        result = cache.write(
            "api endpoint",
            ["src/api.py"],
            tags=["api"],
        )
        assert result.get("judgment_required") is False


class TestConflictCLI:
    def test_scan_and_stats(self, cache):
        cache.write("auth v1", ["src/auth/login.py"], tags=["auth"])
        cache.write("auth v2", ["src/auth/login.py", "src/auth/session.py"], tags=["auth"], summary="different")

        stats = cache.conflict_stats()
        assert "total" in stats

        candidates = cache.detect_candidates()
        assert isinstance(candidates, list)

    def test_judge_via_api(self, cache):
        cache.write("auth v1", ["src/auth/login.py"], tags=["auth"])
        cache.write("auth v2", ["src/auth/login.py", "src/auth/session.py"], tags=["auth"], summary="different")
        cache.detect_candidates(apply=True)

        relations = cache.list_relations(status=RELATION_PENDING)
        assert len(relations) >= 1

        result = cache.judge_relation(
            relations[0]["id"],
            RELATION_CONFLICTS,
            reason="contradictory conclusions",
        )
        assert result is not None
        assert result["relation"] == RELATION_CONFLICTS
