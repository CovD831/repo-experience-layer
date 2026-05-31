"""Tests for Git sync: export/import via manifest."""
from __future__ import annotations

import gzip
import json
import tempfile
from pathlib import Path

import pytest

from explore_cache.core import RepoExperienceLayer
from explore_cache.sync import SyncManager, chunk_id_for


@pytest.fixture
def tmp_project():
    with tempfile.TemporaryDirectory() as td:
        project = Path(td)
        (project / "src" / "auth").mkdir(parents=True)
        (project / "src" / "auth" / "login.py").write_text("# login module")
        (project / "src" / "api.py").write_text("# api module")
        yield str(project)


@pytest.fixture
def cache(tmp_project):
    c = RepoExperienceLayer(tmp_project)
    c.init()
    return c


class TestChunkId:
    def test_deterministic(self):
        cid1 = chunk_id_for("hello world")
        cid2 = chunk_id_for("hello world")
        assert cid1 == cid2
        assert len(cid1) == 8

    def test_different_content(self):
        cid1 = chunk_id_for("hello")
        cid2 = chunk_id_for("world")
        assert cid1 != cid2


class TestExport:
    def test_export_creates_chunks(self, cache):
        cache.write(
            "auth module",
            ["src/auth/login.py"],
            tags=["auth"],
            summary="Login handles JWT validation",
        )
        result = cache.sync_export()
        assert result["exported"] >= 1
        assert result["total_in_manifest"] >= 1

    def test_export_append_only(self, cache):
        cache.write(
            "auth module",
            ["src/auth/login.py"],
            tags=["auth"],
        )
        r1 = cache.sync_export()
        r2 = cache.sync_export()
        assert r2["exported"] == 0
        assert r1["total_in_manifest"] == r2["total_in_manifest"]

    def test_export_creates_manifest(self, cache):
        cache.write("test", ["src/api.py"], tags=["api"])
        cache.sync_export()
        manifest = cache.sync.manifest_path
        assert manifest.exists()
        data = json.loads(manifest.read_text())
        assert "version" in data
        assert data["source_kind"] == "workspace"
        assert data["source_root"]
        assert "chunks" in data

    def test_export_compressed_files(self, cache):
        cache.write("test", ["src/api.py"], tags=["api"])
        cache.sync_export()
        gz_files = list(cache.sync.chunks_dir.glob("*.jsonl.gz"))
        assert len(gz_files) >= 1
        # Verify it's valid gzip
        with gzip.open(gz_files[0], "rt") as f:
            data = json.loads(f.read())
            assert "id" in data
            assert "content" in data


class TestImport:
    def test_import_roundtrip(self, cache):
        cache.write("auth module", ["src/auth/login.py"], tags=["auth"])
        cache.sync_export()

        # Simulate importing on another machine
        with tempfile.TemporaryDirectory() as td:
            import_target = Path(td) / "explore-cache"
            import_target.mkdir()
            # Copy sync dir
            import shutil
            shutil.copytree(cache.sync.sync_dir, import_target / "sync")

            result = cache.sync.import_chunks(import_target / "sync")
            assert result["imported"] >= 1

    def test_import_idempotent(self, cache):
        cache.write("auth module", ["src/auth/login.py"], tags=["auth"])
        cache.sync_export()

        with tempfile.TemporaryDirectory() as td:
            import_target = Path(td) / "explore-cache"
            import_target.mkdir()
            import shutil
            shutil.copytree(cache.sync.sync_dir, import_target / "sync")

            r1 = cache.sync.import_chunks(import_target / "sync")
            r2 = cache.sync.import_chunks(import_target / "sync")
            assert r2["imported"] == 0
            assert r1["imported"] >= 1

    def test_import_missing_manifest(self, cache):
        with tempfile.TemporaryDirectory() as td:
            result = cache.sync.import_chunks(Path(td))
            assert result["error"] == "manifest not found"

    def test_import_reference_context_keeps_source_boundary(self, cache):
        cache.write(
            "reference auth module",
            ["src/auth/login.py"],
            tags=["auth", "reference"],
            summary="Reference login module documents JWT validation behavior.",
        )
        cache.sync_export()

        with tempfile.TemporaryDirectory() as td:
            project_b = Path(td)
            cache_b = RepoExperienceLayer(str(project_b))
            cache_b.init()

            result = cache_b.sync_import(
                str(cache.sync.sync_dir),
                source_kind="reference",
                source_root="reference_repos/auth-lib",
            )
            assert result["imported"] >= 1
            assert result["source_counts"]["reference:reference_repos/auth-lib"] >= 1
            ledger = cache_b.ledger(output_format="dict")
            assert ledger["entries"][-1]["action"] == "sync_import"
            assert ledger["entries"][-1]["status"] == "applied"
            assert ledger["entries"][-1]["metadata"]["source_kind"] == "reference"
            assert result["source_summary"] == {
                "source_kind": "reference",
                "source_root": "reference_repos/auth-lib",
                "imported_chunks": result["imported"],
                "skipped_chunks": result["skipped"],
                "conflicts": 0,
            }
            assert "--source-kind reference" in result["import_command"]
            assert "--source-root reference_repos/auth-lib" in result["import_command"]

            imported_chunks = cache_b._load_index().chunks
            assert imported_chunks
            imported_leaves = [leaf for chunk in imported_chunks.values() for leaf in chunk.leaves]
            assert imported_leaves
            assert {leaf.source_kind for leaf in imported_leaves} == {"reference"}
            assert {leaf.source_root for leaf in imported_leaves} == {"reference_repos/auth-lib"}

            lookup = json.loads(cache_b.lookup("JWT validation", output_format="json", inject_policy="include_stale"))
            assert lookup["leaf_hits"]
            assert lookup["leaf_hits"][0]["source_kind"] == "reference"
            assert lookup["results"][0]["source_scopes"] == [
                {"source_kind": "reference", "source_root": "reference_repos/auth-lib"}
            ]
            status = cache_b.sync_status()
            assert status["source_counts"]["reference:reference_repos/auth-lib"] >= 1
            assert status["reference_sources"][0]["source_root"] == "reference_repos/auth-lib"
            assert status["reference_sources"][0]["imported_chunks"] >= 1
            assert status["reference_sources"][0]["import_command"].startswith("explore-cache sync import")
            assert status["import_commands"]

            report = json.loads(cache_b.report("json"))
            source_summary = report["observability"]["source_summary"]
            assert source_summary["reference_source_roots"] == 1
            assert source_summary["reference_sources"][0]["source_root"] == "reference_repos/auth-lib"

            reference_lookup = json.loads(
                cache_b.lookup(
                    "JWT validation",
                    output_format="json",
                    inject_policy="include_stale",
                    source_kind="reference",
                )
            )
            assert reference_lookup["results"]
            assert reference_lookup["source_filter"] == {"source_kind": "reference"}
            workspace_lookup = json.loads(
                cache_b.lookup(
                    "JWT validation",
                    output_format="json",
                    inject_policy="include_stale",
                    source_kind="workspace",
                )
            )
            assert workspace_lookup["results"] == []
            assert workspace_lookup["leaf_hits"] == []

            scoped_search = json.loads(
                cache_b.search(
                    "JWT validation",
                    output_format="json",
                    inject_policy="include_stale",
                    source_kind="reference",
                    source_root="reference_repos/auth-lib",
                )
            )
            assert scoped_search["source_filter"] == {
                "source_kind": "reference",
                "source_root": "reference_repos/auth-lib",
            }
            assert scoped_search["results"]

    def test_import_reports_conflict_without_overwriting_chunk(self, cache):
        cache.write("auth module", ["src/auth/login.py"], tags=["auth"])
        cache.sync_export()
        chunk_file = next(cache.chunks_dir.glob("*.md"))
        original = chunk_file.read_text(encoding="utf-8")

        with tempfile.TemporaryDirectory() as td:
            import shutil
            import_target = Path(td) / "explore-cache"
            import_target.mkdir()
            shutil.copytree(cache.sync.sync_dir, import_target / "sync")

            chunk_file.write_text(original + "\nlocal edit\n", encoding="utf-8")
            result = cache.sync.import_chunks(import_target / "sync")
            assert result["imported"] == 0
            assert result["conflicts"]
            assert result["conflict_count"] == 1
            assert chunk_file.read_text(encoding="utf-8").endswith("local edit\n")
            status = cache.sync_status()
            assert status["conflict_count"] == 1
            assert status["recent_conflicts"][0]["reason"] == "target_chunk_path_differs"


class TestSyncStatus:
    def test_status_initial(self, cache):
        status = cache.sync_status()
        assert status["exported_chunks"] == 0
        assert status["imported_chunks"] == 0

    def test_status_after_export(self, cache):
        cache.write("auth module", ["src/auth/login.py"], tags=["auth"])
        cache.sync_export()
        status = cache.sync_status()
        assert status["exported_chunks"] >= 1
        assert status["manifest_exists"]


class TestCrossMachineSimulation:
    def test_export_import_simulate(self, cache):
        """Simulate two machines sharing cache via sync."""
        cache.write("auth v1", ["src/auth/login.py"], tags=["auth"])
        cache.sync_export()

        # Machine B: fresh cache, import from machine A's sync
        with tempfile.TemporaryDirectory() as td_b:
            project_b = Path(td_b)
            (project_b / "src" / "auth").mkdir(parents=True)
            (project_b / "src" / "auth" / "login.py").write_text("# login module")

            cache_b = RepoExperienceLayer(str(project_b))
            cache_b.init()

            # Copy sync dir from machine A
            import shutil
            shutil.copytree(cache.sync.sync_dir, cache_b.sync.sync_dir)

            # Machine B exports its own chunks too
            cache_b.write("auth v2", ["src/auth/login.py"], tags=["auth"], summary="OAuth now")
            cache_b.sync_export()

            # Machine A imports from machine B
            cache.sync_import(str(cache_b.sync.sync_dir))

            # Both should have each other's chunks now
            status_a = cache.sync_status()
            status_b = cache_b.sync_status()
            assert status_a["exported_chunks"] >= 1
            assert status_b["exported_chunks"] >= 1
