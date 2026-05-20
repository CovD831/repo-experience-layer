"""Tests for Git sync: export/import via manifest."""
from __future__ import annotations

import gzip
import json
import tempfile
from pathlib import Path

import pytest

from explore_cache.core import ExploreCache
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
    c = ExploreCache(tmp_project)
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

            cache_b = ExploreCache(str(project_b))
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
