from pathlib import Path

from explore_cache.core import ExploreCache
from explore_cache.code_graph import discover_python_files, index_python_file, should_index_python_path
from explore_cache.mcp_server import ExploreCacheMCPServer


def test_should_index_python_path_filters_generated_and_sensitive():
    assert should_index_python_path("src/app.py")
    assert not should_index_python_path("explore-cache/chunks/x.py")
    assert not should_index_python_path(".venv/lib/site.py")
    assert not should_index_python_path(".env")


def test_index_python_file_extracts_symbols_imports_and_calls(tmp_path: Path):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "app.py").write_text(
        "import os\n"
        "from pkg.mod import helper as h\n\n"
        "class Service:\n"
        "    def run(self):\n"
        "        return h(os.getcwd())\n\n"
        "def main():\n"
        "    return Service().run()\n",
        encoding="utf-8",
    )
    facts = index_python_file(tmp_path, "src/app.py")
    assert facts.file == "src/app.py"
    assert {item["qualname"] for item in facts.symbols} == {"Service", "Service.run", "main"}
    assert {item["module"] for item in facts.imports} == {"os", "pkg.mod"}
    assert {"h", "os.getcwd", "Service", "Service.run"}.issubset(
        {item["reference_name"] for item in facts.references}
    )


def test_discover_python_files_ignores_cache_dirs(tmp_path: Path):
    (tmp_path / "src").mkdir()
    (tmp_path / "explore-cache").mkdir()
    (tmp_path / "src" / "app.py").write_text("x = 1\n", encoding="utf-8")
    (tmp_path / "explore-cache" / "ignored.py").write_text("x = 1\n", encoding="utf-8")
    assert discover_python_files(tmp_path) == ["src/app.py"]


def test_explore_cache_graph_index_symbols_and_impact(tmp_path: Path):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "app.py").write_text(
        "def helper():\n    return 1\n\n"
        "def run():\n    return helper()\n",
        encoding="utf-8",
    )
    cache = ExploreCache(str(tmp_path))
    index_payload = cache.graph_index(files=["src/app.py"])
    assert '"files_indexed": 1' in index_payload
    symbols_payload = cache.graph_symbols("run")
    assert "explore-cache://graph/src/app.py#L4" in symbols_payload
    impact_payload = cache.graph_impact("helper")
    assert "src/app.py" in impact_payload


def test_read_plan_uses_graph_when_leaf_cache_is_weak(tmp_path: Path):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "planner.py").write_text(
        "def plan_context():\n    return helper()\n\n"
        "def helper():\n    return True\n",
        encoding="utf-8",
    )
    cache = ExploreCache(str(tmp_path))
    cache.graph_index(files=["src/planner.py"])
    result = cache.observe_and_maybe_write(
        task="update plan_context behavior",
        lookup_query="plan_context",
        lifecycle_phase="task_start",
        lookup_mode="auto",
        response_mode="minimal",
    )
    read_plan = result["read_plan"]
    assert read_plan["graph_confidence"] == "high"
    assert read_plan["memory_confidence"] == "none"
    assert read_plan["cache_confidence"] == "medium"
    assert read_plan["next_action"] == "read_suggested_files"
    assert read_plan["recommended_symbols"][0]["qualname"] == "plan_context"
    assert "src/planner.py" in read_plan["read_files_if_needed"]


def test_read_plan_lazy_refreshes_only_stale_candidate_files(tmp_path: Path):
    (tmp_path / "src").mkdir()
    target = tmp_path / "src" / "planner.py"
    target.write_text("def old_name():\n    return True\n", encoding="utf-8")
    cache = ExploreCache(str(tmp_path))
    cache.graph_index(files=["src/planner.py"])
    before_runs = cache.sqlite.conn.execute("SELECT COUNT(*) FROM code_graph_runs").fetchone()[0]

    fresh = cache.observe_and_maybe_write(
        task="inspect src/planner.py",
        lookup_query="src/planner.py old_name",
        lifecycle_phase="task_start",
        lookup_mode="auto",
        response_mode="minimal",
    )
    after_fresh_runs = cache.sqlite.conn.execute("SELECT COUNT(*) FROM code_graph_runs").fetchone()[0]
    assert after_fresh_runs == before_runs
    assert not any(note.startswith("graph_refreshed") for note in fresh["read_plan"]["freshness_notes"])

    target.write_text("def new_name():\n    return True\n", encoding="utf-8")
    stale = cache.observe_and_maybe_write(
        task="inspect src/planner.py",
        lookup_query="src/planner.py new_name",
        lifecycle_phase="task_start",
        lookup_mode="auto",
        response_mode="minimal",
    )
    after_stale_runs = cache.sqlite.conn.execute("SELECT COUNT(*) FROM code_graph_runs").fetchone()[0]
    assert after_stale_runs == before_runs + 1
    assert "graph_stale:src/planner.py" in stale["read_plan"]["freshness_notes"]
    assert cache.graph_symbols("new_name")


def test_read_plan_does_not_full_scan_when_no_candidate_file(tmp_path: Path):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "planner.py").write_text("def hidden():\n    return True\n", encoding="utf-8")
    cache = ExploreCache(str(tmp_path))
    result = cache.observe_and_maybe_write(
        task="unknown symbol",
        lookup_query="hidden",
        lifecycle_phase="task_start",
        lookup_mode="auto",
        response_mode="minimal",
    )
    runs = cache.sqlite.conn.execute("SELECT COUNT(*) FROM code_graph_runs").fetchone()[0]
    assert runs == 0
    assert result["read_plan"]["next_action"] == "no_match"


def test_mcp_graph_tools_are_listed_and_callable(tmp_path: Path):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "app.py").write_text("def run():\n    return 1\n", encoding="utf-8")
    server = ExploreCacheMCPServer(str(tmp_path))
    server._handle({"jsonrpc": "2.0", "method": "initialize", "id": 1, "params": {}})
    listed = server._handle({"jsonrpc": "2.0", "method": "tools/list", "id": 2})
    names = {tool["name"] for tool in listed["result"]["tools"]}
    assert {"graph-index", "graph-symbols", "graph-impact"}.issubset(names)
    indexed = server._handle(
        {
            "jsonrpc": "2.0",
            "method": "tools/call",
            "id": 3,
            "params": {"name": "graph-index", "arguments": {"files": ["src/app.py"]}},
        }
    )
    assert "files_indexed" in indexed["result"]["content"][0]["text"]
