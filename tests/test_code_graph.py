from pathlib import Path

from explore_cache.core import RepoExperienceLayer
from explore_cache.code_graph import (
    discover_graph_files,
    discover_python_files,
    index_graph_file,
    index_python_file,
    should_index_graph_path,
    should_index_python_path,
)
from explore_cache.mcp_server import RepoExperienceLayerMCPServer


def test_should_index_python_path_filters_generated_and_sensitive():
    assert should_index_python_path("src/app.py")
    assert not should_index_python_path("explore-cache/chunks/x.py")
    assert not should_index_python_path(".venv/lib/site.py")
    assert not should_index_python_path(".env")


def test_should_index_graph_path_supports_js_ts_and_filters_generated():
    assert should_index_graph_path("src/app.tsx")
    assert should_index_graph_path("src/app.jsx")
    assert should_index_graph_path("src/app.mjs")
    assert should_index_graph_path("src/app.tsx", language="typescript")
    assert not should_index_graph_path("src/app.tsx", language="javascript")
    assert not should_index_graph_path("node_modules/pkg/index.ts")
    assert not should_index_graph_path("dist/app.js")
    assert not should_index_graph_path(".env")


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


def test_index_python_file_marks_methods_tests_and_decorators(tmp_path: Path):
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_service.py").write_text(
        "class ServiceTests:\n"
        "    @pytest.mark.slow\n"
        "    def test_run(self):\n"
        "        return helper()\n",
        encoding="utf-8",
    )
    facts = index_python_file(tmp_path, "tests/test_service.py")
    symbols = {item["qualname"]: item for item in facts.symbols}
    assert symbols["ServiceTests.test_run"]["kind"] == "test_function"
    assert symbols["ServiceTests.test_run"]["decorators"] == ["pytest.mark.slow"]
    references = {(item["reference_name"], item["kind"], item["context"]) for item in facts.references}
    assert ("pytest.mark.slow", "decorator", "ServiceTests.test_run") in references
    assert ("helper", "call", "ServiceTests.test_run") in references


def test_discover_python_files_ignores_cache_dirs(tmp_path: Path):
    (tmp_path / "src").mkdir()
    (tmp_path / "explore-cache").mkdir()
    (tmp_path / "src" / "app.py").write_text("x = 1\n", encoding="utf-8")
    (tmp_path / "explore-cache" / "ignored.py").write_text("x = 1\n", encoding="utf-8")
    assert discover_python_files(tmp_path) == ["src/app.py"]


def test_index_graph_file_extracts_javascript_and_typescript_facts(tmp_path: Path):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "Component.tsx").write_text(
        "import React, { useMemo as memo } from 'react';\n"
        "import type { Props } from './types';\n\n"
        "export class Component {\n"
        "  render(value: string) {\n"
        "    return memo(() => helper(value));\n"
        "  }\n"
        "}\n\n"
        "export function helper(value: string) {\n"
        "  return value.trim();\n"
        "}\n\n"
        "export const loadData = async (id: string) => fetch(id);\n",
        encoding="utf-8",
    )
    facts = index_graph_file(tmp_path, "src/Component.tsx")
    assert facts.language == "typescript"
    assert {item["module"] for item in facts.imports} == {"react", "./types"}
    assert {"Component", "Component.render", "helper", "loadData"}.issubset(
        {item["qualname"] for item in facts.symbols}
    )
    assert {"memo", "helper", "value.trim", "fetch"}.issubset(
        {item["reference_name"] for item in facts.references}
    )


def test_index_graph_file_extracts_js_ts_precision_facts(tmp_path: Path):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "ProfilePanel.tsx").write_text(
        "import React, { useEffect } from 'react';\n"
        "export { formatName as formatProfileName } from './formatters';\n"
        "export * from './shared';\n\n"
        "export interface ProfileProps { name: string }\n"
        "export type ProfileState = { active: boolean };\n\n"
        "const handlers = {\n"
        "  loadProfile(id: string) {\n"
        "    return fetchProfile(id);\n"
        "  },\n"
        "  saveProfile: async (profile: ProfileState) => persistProfile(profile),\n"
        "};\n\n"
        "export default function ProfilePanel(props: ProfileProps) {\n"
        "  useEffect(() => handlers.loadProfile(props.name), [props.name]);\n"
        "  return <section>{props.name}</section>;\n"
        "}\n",
        encoding="utf-8",
    )
    facts = index_graph_file(tmp_path, "src/ProfilePanel.tsx")
    symbols = {item["qualname"]: item for item in facts.symbols}
    imports = {(item["module"], item["name"], item["alias"], item["kind"]) for item in facts.imports}
    references = {item["reference_name"] for item in facts.references}
    assert symbols["ProfilePanel"]["kind"] == "component"
    assert symbols["ProfileProps"]["kind"] == "interface"
    assert symbols["ProfileState"]["kind"] == "type"
    assert symbols["handlers.loadProfile"]["kind"] == "object_method"
    assert symbols["handlers.saveProfile"]["kind"] == "object_method"
    assert ("./formatters", "formatName", "formatProfileName", "re_export") in imports
    assert ("./shared", "*", "", "export_from") in imports
    assert {"useEffect", "handlers.loadProfile", "fetchProfile", "persistProfile"}.issubset(references)


def test_index_graph_file_names_anonymous_default_export_from_file(tmp_path: Path):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "SettingsPanel.tsx").write_text(
        "export default () => renderSettings();\n",
        encoding="utf-8",
    )
    facts = index_graph_file(tmp_path, "src/SettingsPanel.tsx")
    assert {"SettingsPanel"}.issubset({item["qualname"] for item in facts.symbols})
    assert "renderSettings" in {item["reference_name"] for item in facts.references}


def test_index_graph_file_javascript_syntax_like_content_does_not_raise(tmp_path: Path):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "broken.js").write_text("export function broken( {\n  call(\n", encoding="utf-8")
    facts = index_graph_file(tmp_path, "src/broken.js")
    assert facts.file == "src/broken.js"
    assert facts.language == "javascript"


def test_index_graph_file_clears_one_line_class_scope(tmp_path: Path):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "app.ts").write_text(
        "export class Empty {}\n"
        "function afterClass() {\n"
        "  return runLater();\n"
        "}\n",
        encoding="utf-8",
    )
    facts = index_graph_file(tmp_path, "src/app.ts")
    assert "afterClass" in {item["qualname"] for item in facts.symbols}
    assert "Empty.afterClass" not in {item["qualname"] for item in facts.symbols}


def test_explore_cache_graph_index_symbols_and_impact(tmp_path: Path):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "app.py").write_text(
        "def helper():\n    return 1\n\n"
        "def run():\n    return helper()\n",
        encoding="utf-8",
    )
    cache = RepoExperienceLayer(str(tmp_path))
    index_payload = cache.graph_index(files=["src/app.py"])
    assert '"files_indexed": 1' in index_payload
    symbols_payload = cache.graph_symbols("run")
    assert "explore-cache://graph/src/app.py#L4" in symbols_payload
    impact_payload = cache.graph_impact("helper")
    assert "src/app.py" in impact_payload


def test_explore_cache_graph_index_discovers_python_and_js_ts(tmp_path: Path):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "app.py").write_text("def run_py():\n    return 1\n", encoding="utf-8")
    (tmp_path / "src" / "Component.tsx").write_text(
        "export const Component = () => renderView();\n",
        encoding="utf-8",
    )
    cache = RepoExperienceLayer(str(tmp_path))
    index_payload = cache.graph_index()
    assert '"files_indexed": 2' in index_payload
    symbols_payload = cache.graph_symbols("Component", language="typescript")
    assert "explore-cache://graph/src/Component.tsx#L1" in symbols_payload
    assert '"language": "typescript"' in symbols_payload


def test_graph_index_normalizes_project_absolute_paths(tmp_path: Path):
    (tmp_path / "src").mkdir()
    target = tmp_path / "src" / "Component.tsx"
    target.write_text("export const Component = () => renderView();\n", encoding="utf-8")
    cache = RepoExperienceLayer(str(tmp_path))
    cache.graph_index(files=[str(target)])
    payload = cache.graph_symbols("Component")
    assert "explore-cache://graph/src/Component.tsx#L1" in payload
    assert str(tmp_path) not in payload


def test_graph_symbol_output_normalizes_existing_absolute_rows(tmp_path: Path):
    (tmp_path / "src").mkdir()
    target = tmp_path / "src" / "Component.tsx"
    target.write_text("export const Component = () => renderView();\n", encoding="utf-8")
    cache = RepoExperienceLayer(str(tmp_path))
    facts = index_graph_file(tmp_path, "src/Component.tsx")
    cache.init()
    cache.sqlite.replace_graph_file(
        str(target),
        file_hash=facts.file_hash,
        language=facts.language,
        symbols=facts.symbols,
        imports=facts.imports,
        references=facts.references,
    )
    payload = cache.graph_symbols("Component")
    assert "explore-cache://graph/src/Component.tsx#L1" in payload
    assert str(tmp_path) not in payload


def test_graph_symbol_search_prioritizes_symbol_matches_over_file_matches(tmp_path: Path):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "App.tsx").write_text(
        "export class ProfileCard {}\n"
        "export const App = () => renderView();\n",
        encoding="utf-8",
    )
    cache = RepoExperienceLayer(str(tmp_path))
    cache.graph_index()
    results = cache.graph_symbols("App", language="typescript")
    assert results.index('"name": "App"') < results.index('"name": "ProfileCard"')


def test_read_plan_graph_recommendations_filter_path_token_noise(tmp_path: Path):
    (tmp_path / "src" / "components").mkdir(parents=True)
    (tmp_path / "src" / "utils").mkdir(parents=True)
    (tmp_path / "src" / "components" / "ProfilePanel.tsx").write_text(
        "export function ProfilePanel() {\n"
        "  return renderProfile();\n"
        "}\n",
        encoding="utf-8",
    )
    (tmp_path / "src" / "components" / "SettingsPanel.tsx").write_text(
        "export function SettingsPanel() {\n"
        "  return renderSettings();\n"
        "}\n",
        encoding="utf-8",
    )
    (tmp_path / "src" / "utils" / "profile.ts").write_text(
        "export function normalizeProfile() {\n"
        "  return true;\n"
        "}\n",
        encoding="utf-8",
    )
    cache = RepoExperienceLayer(str(tmp_path))
    cache.graph_index()
    result = cache.observe_and_maybe_write(
        task="update ProfilePanel component",
        lookup_query="src components ProfilePanel",
        lifecycle_phase="task_start",
        lookup_mode="auto",
        response_mode="minimal",
    )
    read_plan = result["read_plan"]
    assert read_plan["recommended_symbols"][0]["qualname"] == "ProfilePanel"
    assert read_plan["read_files_if_needed"][0] == "src/components/ProfilePanel.tsx"
    assert "src/components/SettingsPanel.tsx" not in read_plan["read_files_if_needed"]


def test_read_plan_uses_graph_when_leaf_cache_is_weak(tmp_path: Path):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "planner.py").write_text(
        "def plan_context():\n    return helper()\n\n"
        "def helper():\n    return True\n",
        encoding="utf-8",
    )
    cache = RepoExperienceLayer(str(tmp_path))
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
    cache = RepoExperienceLayer(str(tmp_path))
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


def test_read_plan_uses_js_ts_graph_candidate_without_full_scan(tmp_path: Path):
    (tmp_path / "src").mkdir()
    target = tmp_path / "src" / "Component.tsx"
    target.write_text("export const Component = () => renderView();\n", encoding="utf-8")
    (tmp_path / "src" / "legacy.js").write_text("export function legacyRun() {}\n", encoding="utf-8")
    cache = RepoExperienceLayer(str(tmp_path))
    cache.graph_index(files=["src/legacy.js"])
    result = cache.observe_and_maybe_write(
        task="inspect Component",
        lookup_query="src/Component.tsx Component",
        lifecycle_phase="task_start",
        lookup_mode="auto",
        response_mode="minimal",
    )
    read_plan = result["read_plan"]
    assert read_plan["graph_confidence"] == "high"
    assert read_plan["next_action"] == "read_suggested_files"
    assert "src/Component.tsx" in read_plan["read_files_if_needed"]
    assert "src/legacy.js" not in read_plan["read_files_if_needed"]
    assert any(note == "graph_missing:src/Component.tsx" for note in read_plan["freshness_notes"])


def test_read_plan_does_not_full_scan_when_no_candidate_file(tmp_path: Path):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "planner.py").write_text("def hidden():\n    return True\n", encoding="utf-8")
    cache = RepoExperienceLayer(str(tmp_path))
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
    server = RepoExperienceLayerMCPServer(str(tmp_path))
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
    ts_indexed = server._handle(
        {
            "jsonrpc": "2.0",
            "method": "tools/call",
            "id": 4,
            "params": {
                "name": "graph-index",
                "arguments": {"files": ["src/app.py"], "language": "python"},
            },
        }
    )
    assert '"language": "python"' in ts_indexed["result"]["content"][0]["text"]
