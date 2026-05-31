import json
import os
import subprocess
import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch

from explore_cache.core import RepoExperienceLayer
from explore_cache.config import codex_heartbeat_template, doctor_codex, fix_codex, format_doctor, generate_config, generate_global_config, install_codex
from explore_cache.git_utils import uncommitted_changes
from explore_cache.deepseek import DeepSeekClient
from explore_cache.mcp_server import RepoExperienceLayerMCPServer
from explore_cache.storage import ChunkLeafRecord, parse_markdown_frontmatter


class RepoExperienceLayerTests(unittest.TestCase):
    def test_end_to_end_with_git(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            subprocess.run(["git", "init"], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.name", "Test"], cwd=root, check=True, capture_output=True)
            (root / "src").mkdir()
            (root / "src" / "auth.py").write_text("def login():\n    return True\n", encoding="utf-8")
            subprocess.run(["git", "add", "."], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "commit", "-m", "init"], cwd=root, check=True, capture_output=True)

            cache = RepoExperienceLayer(str(root))
            cache.init()
            write_result = cache.write(
                task="login flow",
                files=["src/auth.py"],
                tags=["auth", "login"],
                summary="Auth code lives in src/auth.py",
            )
            self.assertIn("id", write_result)
            frontmatter, body = parse_markdown_frontmatter((root / write_result["path"]).read_text(encoding="utf-8"))
            self.assertGreaterEqual(len(frontmatter["leaves"]), 2)
            self.assertTrue(any(leaf["kind"] == "summary" for leaf in frontmatter["leaves"]))
            self.assertTrue(any(leaf["kind"] == "file" and leaf["files"] == ["src/auth.py"] for leaf in frontmatter["leaves"]))
            self.assertIn("## Leaf: src/auth.py", body)
            leaf_hits = cache.sqlite.search_leaves("auth.py login", limit=5) if cache.sqlite else []
            self.assertTrue(any(hit.chunk_id == write_result["id"] and hit.kind == "file" for hit in leaf_hits))
            (root / "src" / "auth.py").write_text("def login():\n    return False\n", encoding="utf-8")
            self.assertEqual(uncommitted_changes(str(root)), ["src/auth.py"])
            self.assertIn("dirty_files", cache.status())
            (root / "src" / "auth.py").write_text("def login():\n    return True\n", encoding="utf-8")

            lookup = cache.lookup("login auth", output_format="json")
            payload = json.loads(lookup)
            self.assertEqual(payload["results"][0]["id"], write_result["id"])
            self.assertTrue(any(hit["kind"] == "file" for hit in payload["leaf_hits"]))
            self.assertTrue(payload["results"][0]["leaf_hits"])
            self.assertIn("#leaf/", payload["leaf_hits"][0]["citation_uri"])
            self.assertIn("context_budget", payload)
            self.assertIn("why_less", payload["context_budget"])
            self.assertIn("experience_hints", payload)

            details = json.loads(cache.get_chunks([write_result["id"]], output_format="json"))
            self.assertTrue(details["chunks"][0]["leaves"])
            self.assertTrue(details["chunks"][0]["leaves"][0]["citation_uri"].startswith(f"explore-cache://chunk/{write_result['id']}#leaf/"))

            status = cache.status()
            self.assertIn("chunks: 1", status)

            stats = json.loads(cache.stats("json"))
            self.assertEqual(stats["chunks"], 1)
            self.assertGreaterEqual(stats["total_accesses"], 1)

            report = json.loads(cache.report("json"))
            self.assertEqual(report["chunks"], 1)
            self.assertIn("benchmark", report)
            self.assertIn("estimated_saved_tokens", report["benchmark"])

            invalidated = cache.invalidate(tag="auth")
            self.assertEqual(invalidated["invalidated"], [write_result["id"]])
            self.assertIn("invalidated", cache.status())

            cache.rebuild_index()
            self.assertIn("chunks: 1", cache.status())

            chunk_file = root / write_result["path"]
            chunk_file.unlink()
            payload = json.loads(cache.lookup("login auth", output_format="json"))
            self.assertEqual(payload["results"], [])
            self.assertEqual(payload["suppressed_results"][0]["status"], "missing")

    def test_sensitive_paths_are_filtered(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            subprocess.run(["git", "init"], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.name", "Test"], cwd=root, check=True, capture_output=True)
            (root / ".env").write_text("SECRET=1", encoding="utf-8")
            subprocess.run(["git", "add", "."], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "commit", "-m", "init"], cwd=root, check=True, capture_output=True)

            cache = RepoExperienceLayer(str(root))
            cache.init()
            result = cache.write("secret task", [".env"], tags=["secret"], summary="token: abc123")
            self.assertEqual(result["reason"], "all_files_filtered")

    def test_summary_is_redacted_and_truncated(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "src").mkdir()
            (root / "src" / "app.py").write_text("print('ok')\n", encoding="utf-8")
            cache = RepoExperienceLayer(str(root))
            cache.init()
            result = cache.write(
                "app",
                ["src/app.py"],
                summary="api_key=supersecret " + ("x" * 1000),
            )
            content = Path(result["path"]).read_text(encoding="utf-8")
            self.assertIn("[REDACTED]", content)
            self.assertNotIn("supersecret", content)

    def test_report_handles_missing_chunk_and_empty_cache(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cache = RepoExperienceLayer(str(root))
            cache.init()
            report = json.loads(cache.report("json"))
            self.assertEqual(report["chunks"], 0)
            self.assertIsNone(report["benchmark"])
            self.assertIn("observability", report)
            self.assertEqual(report["observability"]["auto_read"]["lookup_count"], 0)
            self.assertEqual(report["observability"]["graph_health"]["indexed_files"], 0)
            self.assertIn("effectiveness", report)
            self.assertEqual(report["effectiveness"]["summary"]["cache_trust"], "low")
            self.assertEqual(report["effectiveness"]["saved_tokens"]["quality"], "none")

    def test_report_observability_tracks_graph_leaf_and_stale_health(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            subprocess.run(["git", "init"], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.name", "Test"], cwd=root, check=True, capture_output=True)
            (root / "src").mkdir()
            (root / "src" / "service.py").write_text(
                "import os\n\n"
                "def helper():\n"
                "    return os.getcwd()\n",
                encoding="utf-8",
            )
            (root / "src" / "other.py").write_text("def other():\n    return True\n", encoding="utf-8")
            subprocess.run(["git", "add", "."], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "commit", "-m", "init"], cwd=root, check=True, capture_output=True)

            cache = RepoExperienceLayer(str(root))
            session = cache.start_session("observability auto write")
            result = cache.end_session(
                session.session_id,
                files=["src/service.py", "src/other.py"],
                summary="Decision: observability should report graph-aware leaf evidence.",
            )
            self.assertIn(result["decision"], {"written", "updated"})
            (root / "src" / "service.py").write_text(
                "import os\n\n"
                "def helper():\n"
                "    return os.getcwd()\n\n"
                "def changed():\n"
                "    return helper()\n",
                encoding="utf-8",
            )

            report = json.loads(cache.report("json"))
            observability = report["observability"]
            self.assertGreaterEqual(observability["leaf_quality"]["graph_evidence_leaves"], 1)
            self.assertGreaterEqual(observability["graph_health"]["indexed_files"], 2)
            self.assertEqual(observability["graph_health"]["stale_files"], 1)
            self.assertIn("stale_graph_files", observability["top_warnings"])
            self.assertIn("observability_summary", json.loads(cache.stats("json")))

    def test_report_effectiveness_tracks_read_plan_adoption_and_repeated_reads(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            subprocess.run(["git", "init"], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.name", "Test"], cwd=root, check=True, capture_output=True)
            (root / "src").mkdir()
            (root / "src" / "service.py").write_text(
                "def service_entry():\n"
                "    return helper()\n\n"
                "def helper():\n"
                "    return True\n",
                encoding="utf-8",
            )
            subprocess.run(["git", "add", "."], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "commit", "-m", "init"], cwd=root, check=True, capture_output=True)

            cache = RepoExperienceLayer(str(root))
            cache.write(
                "service cache",
                ["src/service.py"],
                tags=["service"],
                summary="service_entry behavior lives in src/service.py",
            )
            start = cache.observe_and_maybe_write(
                task="inspect service_entry",
                lookup_query="service_entry service.py",
                lifecycle_phase="task_start",
                lookup_mode="auto",
                response_mode="minimal",
            )
            cache.observe_and_maybe_write(
                session_id=start["session_id"],
                events=[
                    {"type": "read_file", "payload": {"path": "src/service.py"}},
                    {"type": "read_file", "payload": {"path": "src/service.py"}},
                ],
                files=["src/service.py"],
                lookup_mode="never",
                response_mode="minimal",
            )
            cache.end_session(
                start["session_id"],
                files=["src/service.py"],
                summary="service_entry behavior was confirmed in src/service.py.",
            )

            report = json.loads(cache.report("json"))
            effectiveness = report["effectiveness"]
            self.assertGreaterEqual(effectiveness["read_plan"]["read_plan_count"], 1)
            self.assertGreaterEqual(effectiveness["read_plan"]["actionable_count"], 1)
            self.assertGreaterEqual(effectiveness["read_plan"]["observed_adoptions"], 1)
            self.assertGreaterEqual(effectiveness["repeat_reads"]["repeated_read_events"], 1)
            self.assertEqual(effectiveness["saved_tokens"]["quality"], "high")
            self.assertGreater(effectiveness["context_budget"]["replaced_source_tokens_estimate"], 0)
            self.assertIn("context_reduction_ratio", effectiveness["context_budget"])
            self.assertIn("noise_score", effectiveness["summary"])
            self.assertIn(effectiveness["health"]["judgment"], {"low", "medium", "high"})
            stats = json.loads(cache.stats("json"))
            self.assertIn("effectiveness_summary", stats)
            self.assertEqual(
                stats["effectiveness_summary"]["saved_token_estimate_quality"],
                effectiveness["summary"]["saved_token_estimate_quality"],
            )

    def test_quality_plan_empty_cache_has_no_actions(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache = RepoExperienceLayer(tmp)
            cache.init()
            plan = json.loads(cache.quality_plan(output_format="json"))
            self.assertTrue(plan["dry_run"])
            self.assertEqual(plan["actions"], [])
            self.assertEqual(plan["summary"]["total"], 0)

    def test_quality_plan_reports_graph_relation_and_duplicate_actions(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            subprocess.run(["git", "init"], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.name", "Test"], cwd=root, check=True, capture_output=True)
            (root / "src").mkdir()
            for name in ("a.py", "b.py", "c.py"):
                (root / "src" / name).write_text(f"def {name[0]}():\n    return True\n", encoding="utf-8")
            subprocess.run(["git", "add", "."], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "commit", "-m", "init"], cwd=root, check=True, capture_output=True)

            cache = RepoExperienceLayer(str(root))
            first = cache.write(
                "first related chunk",
                ["src/a.py", "src/b.py"],
                tags=["quality"],
                summary="Decision: first quality chunk covers a and b.",
            )
            cache.write(
                "second related chunk",
                ["src/b.py", "src/c.py"],
                tags=["quality"],
                summary="Decision: second quality chunk covers b and c.",
            )
            cache.graph_index(files=["src/a.py"], output_format="json")
            (root / "src" / "a.py").write_text("def a():\n    return False\n", encoding="utf-8")
            now = "2026-01-01T00:00:00Z"
            cache.sqlite.replace_chunk_leaves(
                first["id"],
                [
                    {
                        "id": "dup-leaf-1",
                        "chunk_id": first["id"],
                        "anchor": "dup-1",
                        "title": "dup",
                        "kind": "file",
                        "summary": "Reusable duplicate summary for quality actions.",
                        "evidence": "Task: quality",
                        "files": ["src/a.py"],
                    },
                    {
                        "id": "dup-leaf-2",
                        "chunk_id": first["id"],
                        "anchor": "dup-2",
                        "title": "dup",
                        "kind": "file",
                        "summary": "Reusable duplicate summary for quality actions.",
                        "evidence": "Task: quality",
                        "files": ["src/a.py"],
                    },
                    {
                        "id": "dup-exp-1",
                        "chunk_id": first["id"],
                        "anchor": "dup-exp-1",
                        "title": "failed",
                        "kind": "failed_attempt",
                        "summary": "Failed attempt: using stale graph facts did not work because file hashes changed.",
                        "evidence": "summary: failed attempt",
                        "files": ["src/a.py"],
                        "metadata": {"validation_hint": "rerun graph refresh"},
                    },
                    {
                        "id": "dup-exp-2",
                        "chunk_id": first["id"],
                        "anchor": "dup-exp-2",
                        "title": "failed",
                        "kind": "failed_attempt",
                        "summary": "Failed attempt: using stale graph facts did not work because file hashes changed.",
                        "evidence": "summary: failed attempt",
                        "files": ["src/a.py"],
                        "metadata": {"validation_hint": "rerun graph refresh"},
                    },
                ],
                created_at=now,
                updated_at=now,
            )

            plan = json.loads(cache.quality_plan(output_format="json"))
            kinds = {action["kind"] for action in plan["actions"]}
            self.assertIn("graph_refresh", kinds)
            self.assertIn("relation_suggestions", kinds)
            self.assertIn("duplicate_leaf_review", kinds)
            self.assertIn("experience_leaf_review", kinds)
            relation_actions = [action for action in plan["actions"] if action["kind"] == "relation_suggestions"]
            self.assertTrue(relation_actions)
            self.assertIn("suggested_relation", relation_actions[0]["metadata"])
            self.assertIn("evidence", relation_actions[0]["metadata"])
            self.assertGreaterEqual(plan["summary"]["apply_supported"], 2)
            candidates = cache.detect_candidates(max_insert=1, apply=False)
            self.assertEqual(len(candidates), 1)
            self.assertIn("suggested_relation", candidates[0])
            self.assertIn("evidence", candidates[0])
            report = json.loads(cache.report("json"))
            self.assertIn("quality_actions_summary", report["observability"])
            self.assertGreaterEqual(report["observability"]["quality_actions_summary"]["total"], 1)

    def test_quality_apply_refreshes_graph_and_creates_pending_relation_idempotently(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            subprocess.run(["git", "init"], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.name", "Test"], cwd=root, check=True, capture_output=True)
            (root / "src").mkdir()
            for name in ("a.py", "b.py", "c.py"):
                (root / "src" / name).write_text(f"def {name[0]}():\n    return True\n", encoding="utf-8")
            subprocess.run(["git", "add", "."], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "commit", "-m", "init"], cwd=root, check=True, capture_output=True)

            cache = RepoExperienceLayer(str(root))
            cache.write(
                "first related chunk",
                ["src/a.py", "src/b.py"],
                tags=["quality"],
                summary="Decision: first related chunk for apply.",
            )
            cache.write(
                "second related chunk",
                ["src/b.py", "src/c.py"],
                tags=["quality"],
                summary="Decision: second related chunk for apply.",
            )
            cache.graph_index(files=["src/a.py"], output_format="json")
            (root / "src" / "a.py").write_text("def a():\n    return False\n", encoding="utf-8")
            before_hash = cache.sqlite.graph_file_hash("src/a.py")

            applied = json.loads(cache.quality_apply(output_format="json"))
            self.assertGreaterEqual(applied["applied"], 2)
            self.assertNotEqual(cache.sqlite.graph_file_hash("src/a.py"), before_hash)
            self.assertEqual(cache.conflict_stats()["pending"], 1)

            second = json.loads(cache.quality_apply(output_format="json"))
            self.assertEqual(cache.conflict_stats()["pending"], 1)
            self.assertEqual(second["failed"], 0)

    def test_quality_apply_skips_manual_review_only_actions(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache = RepoExperienceLayer(tmp)
            cache.init()
            action = {
                "id": "qa-duplicate-test",
                "kind": "duplicate_leaf_review",
                "apply_supported": False,
            }
            result = cache._apply_quality_action(action)
            self.assertEqual(result["status"], "skipped")
            self.assertEqual(result["reason"], "manual_review_required")

    def test_quality_apply_previews_session_cleanup_without_mutation(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache = RepoExperienceLayer(tmp)
            cache.init()
            session = cache.start_session("stale session cleanup preview")
            session.updated_at = "2026-01-01T00:00:00Z"
            session.created_at = "2026-01-01T00:00:00Z"
            cache._save_session(session)

            plan = json.loads(cache.quality_plan(output_format="json"))
            cleanup = [action for action in plan["actions"] if action["kind"] == "session_cleanup"]
            self.assertTrue(cleanup)
            self.assertTrue(cleanup[0]["apply_supported"])
            self.assertTrue(cleanup[0]["metadata"]["would_end"])

            applied = json.loads(cache.quality_apply(kinds=["session_cleanup"], output_format="json"))
            self.assertEqual(applied["applied"], 0)
            self.assertGreaterEqual(applied["previewed"], 1)
            self.assertEqual(applied["failed"], 0)
            result = applied["results"][0]
            self.assertEqual(result["status"], "previewed")
            self.assertFalse(result["metadata"]["mutated"])
            self.assertEqual(cache._load_session(session.session_id).status, "active")
            ledger = cache.ledger(output_format="dict")
            self.assertEqual(ledger["entries"][-1]["action"], "quality_apply")
            self.assertEqual(ledger["entries"][-1]["status"], "previewed")

    def test_maintenance_reports_and_removes_missing_chunks(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "src").mkdir()
            (root / "src" / "app.py").write_text("print('ok')\n", encoding="utf-8")
            cache = RepoExperienceLayer(str(root))
            cache.init()
            result = cache.write("app", ["src/app.py"], summary="App code lives in src/app.py")
            Path(result["path"]).unlink()

            health = cache.maintenance()
            self.assertEqual(health["missing_chunks"], [result["id"]])
            self.assertEqual(health["actions"], [])
            self.assertEqual(cache.ledger(output_format="dict")["entries"][-1]["status"], "previewed")

            applied = cache.maintenance(apply=True)
            self.assertEqual(applied["actions"][0]["action"], "remove_missing_chunks")
            self.assertNotIn(result["id"], cache._load_index().chunks)
            self.assertEqual(cache.ledger(output_format="dict")["entries"][-1]["status"], "applied")

            cache._record_ledger(
                action="test",
                status="previewed",
                summary="Sensitive payload should be filtered",
                metadata={"path": ".env", "api_key": "secret"},
            )
            entry = cache.ledger(output_format="dict")["entries"][-1]
            self.assertEqual(entry["metadata"]["path"], "[SENSITIVE_PATH]")
            self.assertEqual(entry["metadata"]["api_key"], "[REDACTED]")

    def test_maintenance_can_prune_old_ended_sessions(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cache = RepoExperienceLayer(str(root))
            cache.init()
            ended = cache.start_session("old ended")
            cache.end_session(ended.session_id, no_cache=True)
            active = cache.start_session("active")
            old_path = root / "explore-cache" / "sessions" / f"{ended.session_id}.json"
            old_time = 1
            os.utime(old_path, (old_time, old_time))

            result = cache.maintenance(apply=True, prune_sessions=True, max_session_age_seconds=0)

            self.assertEqual(result["sessions_pruned"], 1)
            self.assertFalse(old_path.exists())
            self.assertTrue((root / "explore-cache" / "sessions" / f"{active.session_id}.json").exists())
            self.assertEqual(result["session_counts"]["active"], 1)

    def test_deepseek_client_parses_usage(self):
        fake_response = {
            "model": "deepseek-v3",
            "choices": [{"message": {"content": "OK"}}],
            "usage": {
                "prompt_tokens": 12,
                "completion_tokens": 3,
                "total_tokens": 15,
                "prompt_cache_hit_tokens": 8,
                "prompt_cache_miss_tokens": 4,
            },
        }

        class FakeHTTPResponse:
            def __enter__(self):
                return self

            def __exit__(self, exc_type, exc, tb):
                return False

            def read(self):
                return json.dumps(fake_response).encode("utf-8")

        with patch("explore_cache.deepseek.request.urlopen", return_value=FakeHTTPResponse()):
            client = DeepSeekClient("test-key", base_url="https://api.deepseek.com")
            result = client.chat_completions(model="deepseek-v3", messages=[{"role": "user", "content": "hi"}])
        self.assertEqual(result.model, "deepseek-v3")
        self.assertEqual(result.usage.prompt_tokens, 12)
        self.assertEqual(result.usage.total_tokens, 15)

    def test_session_auto_write_and_trace(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            subprocess.run(["git", "init"], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.name", "Test"], cwd=root, check=True, capture_output=True)
            (root / "src").mkdir()
            (root / "src" / "mod.py").write_text("def hello():\n    return 'hi'\n", encoding="utf-8")
            subprocess.run(["git", "add", "."], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "commit", "-m", "init"], cwd=root, check=True, capture_output=True)

            cache = RepoExperienceLayer(str(root))
            session = cache.start_session("inspect module", agent_role="main")
            cache.record_session_event(session.session_id, "read", {"path": "src/mod.py"})
            result = cache.end_session(session.session_id, files=["src/mod.py"], summary="Module contains hello")
            self.assertIn("id", result)
            session_data = json.loads((root / "explore-cache" / "sessions" / f"{session.session_id}.json").read_text(encoding="utf-8"))
            self.assertEqual(session_data["status"], "ended")
            self.assertEqual(session_data["agent_role"], "main")
            self.assertEqual(session_data["write_result"]["session_id"], session.session_id)

            lookup = json.loads(cache.lookup("module hello", output_format="json"))
            self.assertIn("trace", lookup)
            self.assertGreaterEqual(lookup["trace"]["final"]["selected_chunks"], 1)

    def test_progressive_lookup_detail_levels(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            subprocess.run(["git", "init"], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.name", "Test"], cwd=root, check=True, capture_output=True)
            (root / "src").mkdir()
            (root / "src" / "feature.py").write_text("def feature():\n    return 'hello world'\n", encoding="utf-8")
            subprocess.run(["git", "add", "."], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "commit", "-m", "init"], cwd=root, check=True, capture_output=True)

            cache = RepoExperienceLayer(str(root))
            cache.init()
            cache.write("feature", ["src/feature.py"], tags=["feature"], summary="Feature is in src/feature.py")
            low = json.loads(cache.lookup("feature", output_format="json", detail_level=1))
            mid = json.loads(cache.lookup("feature", output_format="json", detail_level=2))
            high = json.loads(cache.lookup("feature", output_format="json", detail_level=3))
            self.assertNotIn("excerpt", low["results"][0])
            self.assertIn("excerpt", mid["results"][0])
            self.assertNotIn("body", mid["results"][0])
            self.assertIn("body", high["results"][0])

    def test_lookup_returns_leaf_sections(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            subprocess.run(["git", "init"], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.name", "Test"], cwd=root, check=True, capture_output=True)
            (root / "src").mkdir()
            (root / "src" / "tree.py").write_text("def tree():\n    return 1\n", encoding="utf-8")
            subprocess.run(["git", "add", "."], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "commit", "-m", "init"], cwd=root, check=True, capture_output=True)

            cache = RepoExperienceLayer(str(root))
            cache.init()
            cache.write("tree", ["src/tree.py"], tags=["tree"], summary="Tree flow in src/tree.py")
            payload = json.loads(cache.lookup("tree", output_format="json", detail_level=2))
            self.assertIn("sections", payload["results"][0])
            self.assertGreaterEqual(len(payload["results"][0]["sections"]), 1)
            self.assertIn("title", payload["results"][0]["sections"][0])
            self.assertIn("excerpt", payload["results"][0]["sections"][0])

    def test_progressive_search_timeline_and_get_chunks(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            subprocess.run(["git", "init"], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.name", "Test"], cwd=root, check=True, capture_output=True)
            (root / "src").mkdir()
            (root / "src" / "auth.py").write_text("AUTH = True\n", encoding="utf-8")
            (root / "src" / "session.py").write_text("SESSION = True\n", encoding="utf-8")
            subprocess.run(["git", "add", "."], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "commit", "-m", "init"], cwd=root, check=True, capture_output=True)

            cache = RepoExperienceLayer(str(root))
            cache.init()
            first = cache.write("auth flow", ["src/auth.py"], tags=["auth"], summary="Auth flow lives in src/auth.py")
            cache.write("session flow", ["src/session.py"], tags=["session"], summary="Session flow lives in src/session.py")
            session = cache.start_session("auth investigation")
            cache.record_session_event(session.session_id, "lookup", {"query": "auth", "estimated_saved_tokens": 12})
            cache.end_session(session.session_id, files=["src/auth.py"], summary="Auth session summary")

            search = json.loads(cache.search("auth", output_format="json"))
            self.assertEqual(search["results"][0]["id"], first["id"])
            self.assertEqual(search["results"][0]["citation_uri"], f"explore-cache://chunk/{first['id']}")
            self.assertEqual(search["results"][0]["freshness_status"], "fresh")
            self.assertTrue(search["results"][0]["injectable"])
            self.assertIn("suppressed_by", search["results"][0])

            lookup = json.loads(cache.lookup("auth", output_format="json"))
            self.assertEqual(lookup["results"][0]["citation_uri"], f"explore-cache://chunk/{first['id']}")
            self.assertEqual(lookup["results"][0]["freshness_status"], "fresh")
            self.assertIsNone(lookup["results"][0]["suppressed_by"])

            timeline = json.loads(cache.timeline(chunk_id=first["id"], output_format="json"))
            self.assertTrue(any(item["type"] == "chunk" and item["id"] == first["id"] for item in timeline["events"]))
            self.assertTrue(any(item["type"] == "session" and item["id"] == session.session_id for item in timeline["events"]))

            details = json.loads(cache.get_chunks([first["id"], "missing-id"], output_format="json"))
            self.assertEqual(details["chunks"][0]["id"], first["id"])
            self.assertIn("body", details["chunks"][0])
            self.assertIn("frontmatter", details["chunks"][0])
            self.assertEqual(details["missing"], ["missing-id"])

            summary = json.loads(cache.session_summary(session.session_id, output_format="json"))
            self.assertEqual(summary["recent_lookup"]["query"], "auth")
            self.assertEqual(summary["recent_lookup"]["estimated_saved_tokens"], 12)

    def test_lookup_search_graph_and_report_include_performance_guardrails(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "src").mkdir()
            (root / "src" / "guard.py").write_text("def guard():\n    return True\n", encoding="utf-8")
            cache = RepoExperienceLayer(str(root))
            cache.init()
            cache.PERFORMANCE_LARGE_CHUNK_THRESHOLD = 1
            cache.PERFORMANCE_LARGE_LEAF_THRESHOLD = 1
            cache.PERFORMANCE_GRAPH_FILE_THRESHOLD = 1
            cache.write("guard performance", ["src/guard.py"], tags=["guard"], summary="Guard performance test chunk.")

            lookup = json.loads(cache.lookup("guard", output_format="json", inject_policy="include_stale"))
            self.assertEqual(lookup["performance"]["operation"], "lookup")
            self.assertIn("large_chunk_set", lookup["performance"]["warnings"])
            self.assertIn("large_leaf_set", lookup["performance"]["warnings"])

            search = json.loads(cache.search("guard", output_format="json", inject_policy="include_stale"))
            self.assertEqual(search["performance"]["operation"], "search")
            self.assertIn("large_chunk_set", search["performance"]["warnings"])

            graph_index = json.loads(cache.graph_index(files=["src/guard.py"], output_format="json"))
            self.assertEqual(graph_index["performance"]["operation"], "graph_index")
            self.assertIn("large_graph_file_set", graph_index["performance"]["warnings"])

            graph_symbols = json.loads(cache.graph_symbols("guard", output_format="json"))
            self.assertEqual(graph_symbols["performance"]["operation"], "graph_symbols")

            report = json.loads(cache.report("json"))
            self.assertEqual(report["performance_guardrails"]["operation"], "report")
            self.assertIn("large_chunk_set", report["performance_guardrails"]["warnings"])

    def test_workspace_sensitive_mode_suppresses_warm_or_cross_branch(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            subprocess.run(["git", "init"], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.name", "Test"], cwd=root, check=True, capture_output=True)
            (root / "src").mkdir()
            path = root / "src" / "branch.py"
            path.write_text("value = 1\n", encoding="utf-8")
            subprocess.run(["git", "add", "."], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "commit", "-m", "init"], cwd=root, check=True, capture_output=True)

            cache = RepoExperienceLayer(str(root))
            cache.init()
            cache.write("branch", ["src/branch.py"], tags=["branch"], summary="Branch detail in src/branch.py")
            path.write_text("value = 2\n", encoding="utf-8")
            payload = json.loads(cache.lookup("branch", output_format="json", workspace_mode="sensitive"))
            self.assertEqual(payload["results"], [])
            self.assertTrue(any(item["suppressed_by"] in {"freshness", "workspace_sensitive"} for item in payload["suppressed_results"]))

    def test_lookup_inject_policy_suppresses_dirty_results_by_default(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            subprocess.run(["git", "init"], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.name", "Test"], cwd=root, check=True, capture_output=True)
            (root / "src").mkdir()
            target = root / "src" / "feature.py"
            target.write_text("def feature():\n    return 'hello world'\n", encoding="utf-8")
            subprocess.run(["git", "add", "."], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "commit", "-m", "init"], cwd=root, check=True, capture_output=True)

            cache = RepoExperienceLayer(str(root))
            cache.init()
            cache.write("feature", ["src/feature.py"], tags=["feature"], summary="Feature lives in src/feature.py")
            target.write_text("def feature():\n    return 'changed'\n", encoding="utf-8")

            payload = json.loads(cache.lookup("feature", output_format="json"))
            self.assertEqual(payload["inject_policy"], "fresh_warm_only")
            self.assertEqual(payload["results"], [])
            self.assertGreaterEqual(len(payload["suppressed_results"]), 1)
            self.assertEqual(payload["suppressed_results"][0]["suppressed_by"], "freshness")
            self.assertEqual(payload["trace"]["selected_suppressed"], len(payload["suppressed_results"]))

    def test_lookup_include_stale_returns_dirty_results(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            subprocess.run(["git", "init"], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.name", "Test"], cwd=root, check=True, capture_output=True)
            (root / "src").mkdir()
            target = root / "src" / "feature.py"
            target.write_text("def feature():\n    return 'hello world'\n", encoding="utf-8")
            subprocess.run(["git", "add", "."], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "commit", "-m", "init"], cwd=root, check=True, capture_output=True)

            cache = RepoExperienceLayer(str(root))
            cache.init()
            cache.write("feature", ["src/feature.py"], tags=["feature"], summary="Feature lives in src/feature.py")
            target.write_text("def feature():\n    return 'changed'\n", encoding="utf-8")

            payload = json.loads(cache.lookup("feature", output_format="json", inject_policy="include_stale"))
            self.assertEqual(len(payload["results"]), 1)
            self.assertTrue(payload["results"][0]["injectable"])
            self.assertEqual(payload["results"][0]["status"], "dirty_files")

    def test_lookup_suppresses_low_relevance_results(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            subprocess.run(["git", "init"], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.name", "Test"], cwd=root, check=True, capture_output=True)
            (root / "src").mkdir()
            (root / "src" / "auth.py").write_text("AUTH = True\n", encoding="utf-8")
            (root / "src" / "misc.py").write_text("MISC = True\n", encoding="utf-8")
            subprocess.run(["git", "add", "."], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "commit", "-m", "init"], cwd=root, check=True, capture_output=True)

            cache = RepoExperienceLayer(str(root))
            cache.init()
            cache.write("auth flow", ["src/auth.py"], tags=["auth", "login"], summary="Auth login flow lives in src/auth.py")
            cache.write("misc note", ["src/misc.py"], tags=["misc"], summary="Misc implementation note for background tasks")

            payload = json.loads(cache.lookup("auth login", output_format="json", inject_policy="include_stale"))
            self.assertEqual(len(payload["results"]), 1)
            self.assertEqual(payload["results"][0]["files"], ["src/auth.py"])
            self.assertTrue(any(item["suppressed_by"] == "low_relevance" for item in payload["suppressed_results"]))

    def test_lookup_suppresses_conflicts_and_duplicates(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            subprocess.run(["git", "init"], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.name", "Test"], cwd=root, check=True, capture_output=True)
            (root / "src").mkdir()
            (root / "src" / "feature.py").write_text("FEATURE = True\n", encoding="utf-8")
            subprocess.run(["git", "add", "."], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "commit", "-m", "init"], cwd=root, check=True, capture_output=True)

            cache = RepoExperienceLayer(str(root))
            cache.init()
            first = cache.write("feature v1", ["src/feature.py"], tags=["feature"], summary="Feature implementation overview in src/feature.py")
            second = cache.write("feature v2", ["src/feature.py", "src/feature.py"], tags=["feature"], summary="Feature implementation overview in src/feature.py with extra detail")
            cache.compare_chunks(first["id"], second["id"], "duplicate", 0.99, "same information")
            cache.relations.add_relation(first["id"], second["id"], relation="conflicts", reason="contradiction")

            payload = json.loads(cache.lookup("feature", output_format="json", inject_policy="include_stale"))
            self.assertEqual(payload["results"], [])
            suppressed_by = {item["suppressed_by"] for item in payload["suppressed_results"]}
            self.assertIn("conflict", suppressed_by)

    def test_lookup_memoizes_chunk_body_and_status_within_call(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            subprocess.run(["git", "init"], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.name", "Test"], cwd=root, check=True, capture_output=True)
            (root / "src").mkdir()
            (root / "src" / "memo.py").write_text("value = 1\n", encoding="utf-8")
            subprocess.run(["git", "add", "."], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "commit", "-m", "init"], cwd=root, check=True, capture_output=True)

            cache = RepoExperienceLayer(str(root))
            cache.init()
            cache.write("memo", ["src/memo.py"], tags=["memo"], summary="Memo behavior lives in src/memo.py")
            original_read = cache._read_chunk_body
            original_status = cache._freshness_status
            read_counts = {}
            status_counts = {}

            def counted_read(chunk):
                if cache._lookup_body_cache is None or chunk.id not in cache._lookup_body_cache:
                    read_counts[chunk.id] = read_counts.get(chunk.id, 0) + 1
                return original_read(chunk)

            def counted_status(chunk):
                if cache._lookup_status_cache is None or chunk.id not in cache._lookup_status_cache:
                    status_counts[chunk.id] = status_counts.get(chunk.id, 0) + 1
                return original_status(chunk)

            with patch.object(cache, "_read_chunk_body", side_effect=counted_read), patch.object(cache, "_freshness_status", side_effect=counted_status):
                payload = json.loads(cache.lookup("memo", output_format="json", detail_level=3))

            chunk_id = payload["results"][0]["id"]
            self.assertEqual(read_counts[chunk_id], 1)
            self.assertEqual(status_counts[chunk_id], 1)
            self.assertIsNone(cache._lookup_body_cache)
            self.assertIsNone(cache._lookup_status_cache)

    def test_session_summary_and_observe_flow(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            subprocess.run(["git", "init"], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.name", "Test"], cwd=root, check=True, capture_output=True)
            (root / "src").mkdir()
            (root / "src" / "flow.py").write_text("def flow():\n    return 1\n", encoding="utf-8")
            subprocess.run(["git", "add", "."], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "commit", "-m", "init"], cwd=root, check=True, capture_output=True)

            cache = RepoExperienceLayer(str(root))
            session = cache.start_session("flow", source="mcp")
            result = cache.observe_and_maybe_write(
                session_id=session.session_id,
                events=[{"type": "read_file", "payload": {"path": "src/flow.py"}}],
                lookup_query="flow",
                auto_end=True,
                summary="Flow lives in src/flow.py",
            )
            self.assertIn("summary_payload", result)
            summary = json.loads(cache.session_summary(session.session_id, output_format="json"))
            self.assertEqual(summary["session_id"], session.session_id)
            self.assertGreaterEqual(summary["events"], 1)

    def test_session_summary_accumulates_lookup_saved_tokens(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            subprocess.run(["git", "init"], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.name", "Test"], cwd=root, check=True, capture_output=True)
            (root / "src").mkdir()
            (root / "src" / "large.py").write_text(("def large():\n    return 'value'\n" * 400), encoding="utf-8")
            subprocess.run(["git", "add", "."], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "commit", "-m", "init"], cwd=root, check=True, capture_output=True)

            cache = RepoExperienceLayer(str(root))
            cache.init()
            cache.write("large feature", ["src/large.py"], tags=["large"], summary="Large feature lives in src/large.py")
            session = cache.start_session("lookup savings", source="mcp")
            cache.lookup("large feature", output_format="json", detail_level=1, session_id=session.session_id)

            raw = cache._load_session(session.session_id)
            lookup_events = [event for event in raw.events if event["type"] == "lookup"]
            self.assertGreater(lookup_events[0]["payload"]["estimated_saved_tokens"], 0)
            summary = json.loads(cache.session_summary(session.session_id, output_format="json"))
            self.assertGreater(summary["estimated_saved_tokens"], 0)

    def test_session_event_collects_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            subprocess.run(["git", "init"], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.name", "Test"], cwd=root, check=True, capture_output=True)
            (root / "src").mkdir()
            (root / "src" / "event.py").write_text("value = 1\n", encoding="utf-8")
            subprocess.run(["git", "add", "."], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "commit", "-m", "init"], cwd=root, check=True, capture_output=True)

            cache = RepoExperienceLayer(str(root))
            session = cache.start_session("event tracking", source="mcp")
            cache.record_session_event(session.session_id, "read_file", {"path": "src/event.py"})
            cache.record_session_event(session.session_id, "note", {"message": "inspect `src/event.py` next"})
            summary = json.loads(cache.session_summary(session.session_id, output_format="json"))
            self.assertIn("src/event.py", summary["files"])
            self.assertGreaterEqual(summary["files_observed"], 1)

    def test_auto_write_allows_dirty_overlap_with_summary(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            subprocess.run(["git", "init"], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.name", "Test"], cwd=root, check=True, capture_output=True)
            (root / "src").mkdir()
            path = root / "src" / "dirty.py"
            path.write_text("value = 1\n", encoding="utf-8")
            subprocess.run(["git", "add", "."], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "commit", "-m", "init"], cwd=root, check=True, capture_output=True)
            path.write_text("value = 2\n", encoding="utf-8")

            cache = RepoExperienceLayer(str(root))
            session = cache.start_session("dirty summary", source="mcp")
            result = cache.observe_and_maybe_write(
                session_id=session.session_id,
                events=[{"type": "read_file", "payload": {"path": "src/dirty.py"}}],
                auto_end=True,
                summary="Dirty file behavior is understood well enough to cache.",
            )

            decision = result["write_decision"]
            self.assertIn(decision["decision"], {"written", "updated"})
            self.assertTrue(decision["evidence"]["dirty_overlap"])
            self.assertEqual(decision["evidence"]["dirty_files"], ["src/dirty.py"])
            self.assertTrue(decision["metadata"]["dirty_overlap"])
            self.assertEqual(decision["metadata"]["dirty_files"], ["src/dirty.py"])
            self.assertEqual(decision["metadata"]["dirty_policy"], "summary_or_high_signal_allowed")

            chunk_text = Path(decision["path"]).read_text(encoding="utf-8")
            frontmatter, _body = parse_markdown_frontmatter(chunk_text)
            self.assertTrue(frontmatter["metadata"]["dirty_overlap"])
            self.assertIn("dirty_files:", chunk_text)
            self.assertIn("- src/dirty.py", chunk_text)
            lookup = json.loads(cache.lookup("dirty summary", output_format="json", inject_policy="include_stale"))
            self.assertTrue(lookup["results"][0]["dirty_overlap"])
            self.assertEqual(lookup["results"][0]["dirty_files"], ["src/dirty.py"])
            markdown_lookup = cache.lookup("dirty summary", output_format="markdown", inject_policy="include_stale")
            self.assertIn("captured_with_dirty_files: src/dirty.py", markdown_lookup)

    def test_private_blocks_are_redacted_from_summary_and_events(self):
        from explore_cache.security import sanitize_summary

        self.assertEqual(
            sanitize_summary("keep <private>token=abc src/secret.py</private> visible"),
            "keep [PRIVATE] visible",
        )

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            subprocess.run(["git", "init"], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.name", "Test"], cwd=root, check=True, capture_output=True)
            (root / "src").mkdir()
            (root / "src" / "public.py").write_text("value = 1\n", encoding="utf-8")
            subprocess.run(["git", "add", "."], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "commit", "-m", "init"], cwd=root, check=True, capture_output=True)

            cache = RepoExperienceLayer(str(root))
            result = cache.write(
                "private summary",
                ["src/public.py"],
                summary="Public note <private>secret-token=abc</private> remains",
            )
            chunk_text = Path(result["path"]).read_text(encoding="utf-8")
            self.assertIn("[PRIVATE]", chunk_text)
            self.assertNotIn("secret-token", chunk_text)

            session = cache.start_session("private event")
            cache.record_session_event(
                session.session_id,
                "read_file",
                {"message": "inspect src/public.py <private>and src/hidden.py token=abc</private>"},
            )
            summary = json.loads(cache.session_summary(session.session_id, output_format="json"))
            self.assertEqual(summary["files"], ["src/public.py"])
            raw_session = json.loads((root / "explore-cache" / "sessions" / f"{session.session_id}.json").read_text(encoding="utf-8"))
            self.assertIn("[PRIVATE]", raw_session["events"][0]["payload"]["message"])
            self.assertNotIn("hidden.py", raw_session["events"][0]["payload"]["message"])

    def test_auto_write_skips_dirty_overlap_without_summary(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            subprocess.run(["git", "init"], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.name", "Test"], cwd=root, check=True, capture_output=True)
            (root / "src").mkdir()
            path = root / "src" / "dirty.py"
            path.write_text("value = 1\n", encoding="utf-8")
            subprocess.run(["git", "add", "."], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "commit", "-m", "init"], cwd=root, check=True, capture_output=True)
            path.write_text("value = 2\n", encoding="utf-8")

            cache = RepoExperienceLayer(str(root))
            session = cache.start_session("dirty no summary", source="mcp")
            result = cache.observe_and_maybe_write(
                session_id=session.session_id,
                events=[{"type": "read_file", "payload": {"path": "src/dirty.py"}}],
                auto_end=True,
            )

            decision = result["write_decision"]
            self.assertEqual(decision["decision"], "skipped")
            self.assertIn(decision["reason"], {"dirty_overlap", "low_information", "insufficient_code_reads"})

    def test_auto_write_skips_high_signal_dirty_overlap_without_summary(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            subprocess.run(["git", "init"], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.name", "Test"], cwd=root, check=True, capture_output=True)
            for directory in ["src", "lib"]:
                (root / directory).mkdir()
            files = ["src/a.py", "src/b.py", "lib/c.py"]
            for file in files:
                (root / file).write_text("value = 1\n", encoding="utf-8")
            subprocess.run(["git", "add", "."], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "commit", "-m", "init"], cwd=root, check=True, capture_output=True)
            (root / "src" / "a.py").write_text("value = 2\n", encoding="utf-8")

            cache = RepoExperienceLayer(str(root))
            session = cache.start_session("dirty high signal no summary", source="mcp")
            result = cache.observe_and_maybe_write(
                session_id=session.session_id,
                events=[{"type": "read_file", "payload": {"path": file}} for file in files],
                lookup_query="dirty high signal",
                auto_end=True,
            )

            decision = result["write_decision"]
            self.assertEqual(decision["decision"], "skipped")
            self.assertEqual(decision["reason"], "dirty_overlap")
            self.assertTrue(decision["evidence"]["dirty_overlap"])
            self.assertEqual(decision["evidence"]["dirty_files"], ["src/a.py"])

    def test_auto_write_skips_dirty_overlap_with_low_quality_summary(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            subprocess.run(["git", "init"], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.name", "Test"], cwd=root, check=True, capture_output=True)
            for directory in ["src", "lib"]:
                (root / directory).mkdir()
            files = ["src/a.py", "src/b.py", "lib/c.py"]
            for file in files:
                (root / file).write_text("value = 1\n", encoding="utf-8")
            subprocess.run(["git", "add", "."], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "commit", "-m", "init"], cwd=root, check=True, capture_output=True)
            (root / "src" / "a.py").write_text("value = 2\n", encoding="utf-8")

            cache = RepoExperienceLayer(str(root))
            session = cache.start_session("dirty low quality summary", source="mcp")
            result = cache.observe_and_maybe_write(
                session_id=session.session_id,
                events=[{"type": "read_file", "payload": {"path": file}} for file in files],
                lookup_query="dirty high signal",
                auto_end=True,
                summary="done",
            )

            decision = result["write_decision"]
            self.assertEqual(decision["decision"], "skipped")
            self.assertEqual(decision["reason"], "low_quality_summary")
            self.assertFalse(decision["evidence"]["summary_quality"]["ok"])
            self.assertEqual(decision["evidence"]["dirty_files"], ["src/a.py"])

    def test_lookup_trace_and_session_summary_suggestions(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            subprocess.run(["git", "init"], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.name", "Test"], cwd=root, check=True, capture_output=True)
            (root / "src").mkdir()
            (root / "src" / "suggest.py").write_text("value = 1\n", encoding="utf-8")
            subprocess.run(["git", "add", "."], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "commit", "-m", "init"], cwd=root, check=True, capture_output=True)

            cache = RepoExperienceLayer(str(root))
            cache.init()
            cache.write("suggest", ["src/suggest.py"], tags=["suggest"], summary="Suggestive cache entry")
            lookup = json.loads(cache.lookup("suggest", output_format="json"))
            self.assertIn("suggested_next_action", lookup["trace"])
            self.assertIn("suggested_next_action", lookup["user_trace"])

            session = cache.start_session("suggest session", source="auto")
            cache.record_session_event(session.session_id, "read_file", {"message": "look at `src/suggest.py`"})
            summary = json.loads(cache.session_summary(session.session_id, output_format="json"))
            self.assertEqual(summary["suggested_next_action"], "lookup_before_write")

    def test_observe_cli_and_session_summary_cli(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            subprocess.run(["git", "init"], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.name", "Test"], cwd=root, check=True, capture_output=True)
            (root / "src").mkdir()
            (root / "src" / "cli.py").write_text("print('ok')\n", encoding="utf-8")
            subprocess.run(["git", "add", "."], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "commit", "-m", "init"], cwd=root, check=True, capture_output=True)

            session = json.loads(subprocess.run(
                ["python3", "-m", "explore_cache.cli", "session-start", "--project", str(root), "--task", "cli observe"],
                check=True,
                capture_output=True,
                text=True,
                cwd=Path(__file__).resolve().parent.parent,
            ).stdout)
            obs = json.loads(subprocess.run(
                [
                    "python3", "-m", "explore_cache.cli", "observe",
                    "--project", str(root),
                    "--session-id", session["session_id"],
                    "--lookup-query", "cli",
                    "--events", json.dumps([{"type": "read_file", "payload": {"path": "src/cli.py"}}]),
                    "--files", "src/cli.py",
                    "--auto-end",
                ],
                check=True,
                capture_output=True,
                text=True,
                cwd=Path(__file__).resolve().parent.parent,
            ).stdout)
            self.assertIn("summary_payload", obs)
            stats = json.loads(subprocess.run(
                ["python3", "-m", "explore_cache.cli", "stats", "--project", str(root), "--format", "json"],
                check=True,
                capture_output=True,
                text=True,
                cwd=Path(__file__).resolve().parent.parent,
            ).stdout)
            self.assertIn("observability_summary", stats)
            report = json.loads(subprocess.run(
                ["python3", "-m", "explore_cache.cli", "report", "--project", str(root), "--format", "json"],
                check=True,
                capture_output=True,
                text=True,
                cwd=Path(__file__).resolve().parent.parent,
            ).stdout)
            self.assertIn("observability", report)
            quality_plan = json.loads(subprocess.run(
                ["python3", "-m", "explore_cache.cli", "quality", "plan", "--project", str(root), "--format", "json"],
                check=True,
                capture_output=True,
                text=True,
                cwd=Path(__file__).resolve().parent.parent,
            ).stdout)
            self.assertIn("actions", quality_plan)
            quality_apply = json.loads(subprocess.run(
                [
                    "python3", "-m", "explore_cache.cli", "quality", "apply",
                    "--project", str(root),
                    "--kinds", "graph_refresh",
                    "--format", "json",
                ],
                check=True,
                capture_output=True,
                text=True,
                cwd=Path(__file__).resolve().parent.parent,
            ).stdout)
            self.assertIn("results", quality_apply)
            summary = json.loads(subprocess.run(
                ["python3", "-m", "explore_cache.cli", "session-summary", "--project", str(root), "--session-id", session["session_id"], "--format", "json"],
                check=True,
                capture_output=True,
                text=True,
                cwd=Path(__file__).resolve().parent.parent,
            ).stdout)
            self.assertEqual(summary["session_id"], session["session_id"])


    def test_cli_tools_manifest_includes_workflow_alias_and_doctor(self):
        from explore_cache.cli import tools_manifest

        manifest = tools_manifest()
        tools = {tool["name"]: tool for tool in manifest["tools"]}
        self.assertIn("explore-workflow", tools)
        self.assertIn("explore_workflow", tools)
        self.assertIn("doctor", tools)
        required = {"task", "query", "session_id", "thread_id", "lifecycle_phase", "files", "summary", "lookup_mode", "response_mode", "auto_end"}
        self.assertTrue(required.issubset(tools["explore-workflow"]["input"]))
        self.assertEqual(tools["explore-workflow"]["input"], tools["explore_workflow"]["input"])
        self.assertEqual(tools["doctor"]["input"]["agent"], "codex")
        self.assertIn("marketplace", tools["doctor"]["input"])
        self.assertIn("heartbeat_template", tools["doctor"]["input"])
        self.assertIn("codex-heartbeat-template", tools)
        self.assertIn("maintenance", tools)
        self.assertIn("prune_sessions", tools["maintenance"]["input"])
        self.assertIn("search", tools)
        self.assertIn("timeline", tools)
        self.assertIn("get-chunks", tools)
        self.assertIn("query", tools["search"]["input"])
        self.assertIn("ids", tools["get-chunks"]["input"])

    def test_mcp_server_tools_list_and_call(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            subprocess.run(["git", "init"], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.name", "Test"], cwd=root, check=True, capture_output=True)
            (root / "src").mkdir()
            (root / "src" / "a.py").write_text("value = 1\n", encoding="utf-8")
            subprocess.run(["git", "add", "."], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "commit", "-m", "init"], cwd=root, check=True, capture_output=True)

            from explore_cache.mcp_server import RepoExperienceLayerMCPServer

            server = RepoExperienceLayerMCPServer(str(root))
            init = server._handle({"jsonrpc": "2.0", "method": "initialize", "id": 0})
            self.assertEqual(init["result"]["protocolVersion"], "2024-11-05")
            listed = server._handle({"jsonrpc": "2.0", "method": "tools/list", "id": 1})
            tool_names = [tool["name"] for tool in listed["result"]["tools"]]
            self.assertIn("lookup", tool_names)
            self.assertIn("search", tool_names)
            self.assertIn("timeline", tool_names)
            self.assertIn("get-chunks", tool_names)
            self.assertIn("explore-workflow", tool_names)
            self.assertIn("explore_workflow", tool_names)
            self.assertIn("maintenance", tool_names)
            maintenance_schema = next(tool for tool in listed["result"]["tools"] if tool["name"] == "maintenance")
            self.assertIn("prune_sessions", maintenance_schema["inputSchema"]["properties"])
            called = server._handle(
                {
                    "jsonrpc": "2.0",
                    "method": "tools/call",
                    "id": 2,
                    "params": {"name": "session-start", "arguments": {"task": "inspect", "source": "mcp"}, "_meta": {"progressToken": "p1"}},
                }
            )
            self.assertIn("content", called["result"])
            lookup = server._handle(
                {
                    "jsonrpc": "2.0",
                    "method": "tools/call",
                    "id": 3,
                    "params": {"name": "lookup", "arguments": {"query": "inspect", "feedback_level": "quiet"}, "_meta": {"progressToken": "p2"}},
                }
            )
            self.assertIn("content", lookup["result"])
            summary = server._handle(
                {
                    "jsonrpc": "2.0",
                    "method": "tools/call",
                    "id": 4,
                    "params": {"name": "session-summary", "arguments": {"session_id": json.loads(called["result"]["content"][0]["text"])["session_id"]}},
                }
            )
            self.assertIn("content", summary["result"])

    def test_mcp_explore_workflow_desktop_task_start_and_wrap_up_smoke(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            subprocess.run(["git", "init"], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.name", "Test"], cwd=root, check=True, capture_output=True)
            (root / "src").mkdir()
            (root / "src" / "app.py").write_text("def app_entry():\n    return True\n", encoding="utf-8")
            subprocess.run(["git", "add", "."], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "commit", "-m", "init"], cwd=root, check=True, capture_output=True)

            from explore_cache.mcp_server import RepoExperienceLayerMCPServer

            server = RepoExperienceLayerMCPServer(str(root))
            server._handle({"jsonrpc": "2.0", "method": "initialize", "id": 0})
            start = server._handle(
                {
                    "jsonrpc": "2.0",
                    "method": "tools/call",
                    "id": 1,
                    "params": {
                        "name": "explore-workflow",
                        "arguments": {
                            "task": "inspect app entry",
                            "query": "app_entry",
                            "thread_id": "desktop-thread",
                            "lifecycle_phase": "task_start",
                            "lookup_mode": "auto",
                            "response_mode": "minimal",
                        },
                    },
                }
            )
            start_payload = json.loads(start["result"]["content"][0]["text"])
            self.assertEqual(start_payload["status"], "active")
            self.assertEqual(start_payload["thread_binding"]["state"], "created")
            self.assertEqual(start_payload["lifecycle_phase"], "task_start")
            self.assertFalse(start_payload["auto_end"])
            self.assertIn("read_plan", start_payload)

            wrap = server._handle(
                {
                    "jsonrpc": "2.0",
                    "method": "tools/call",
                    "id": 2,
                    "params": {
                        "name": "explore-workflow",
                        "arguments": {
                            "thread_id": "desktop-thread",
                            "lifecycle_phase": "wrap_up",
                            "auto_end": True,
                            "no_cache": True,
                            "lookup_mode": "auto",
                            "response_mode": "silent",
                        },
                    },
                }
            )
            wrap_payload = json.loads(wrap["result"]["content"][0]["text"])
            self.assertEqual(wrap_payload["status"], "ended")
            self.assertEqual(wrap_payload["response_mode"], "silent")
            self.assertEqual(wrap_payload["session_id"], start_payload["session_id"])

            report = json.loads(RepoExperienceLayer(str(root)).report("json"))
            session_health = report["observability"]["session_health"]
            self.assertEqual(session_health["task_start_events"], 1)
            self.assertEqual(session_health["wrap_up_events"], 1)
            self.assertEqual(session_health["auto_end_events"], 1)
            self.assertEqual(session_health["thread_bound_sessions"], 1)
            self.assertTrue(session_health["desktop_workflow_ready"])
            self.assertEqual(session_health["desktop_health_judgment"], "healthy")
            self.assertEqual(report["observability"]["summary"]["desktop_health_judgment"], "healthy")

            payload = doctor_codex(str(root))
            self.assertEqual(payload["signals"]["sessions"], 1)
            self.assertEqual(payload["signals"]["ended_sessions"], 1)
            self.assertEqual(payload["signals"]["workflow_like_sessions"], 1)
            self.assertEqual(payload["metrics"]["desktop_task_start_count"], 1)
            self.assertEqual(payload["metrics"]["desktop_wrap_up_count"], 1)
            self.assertEqual(payload["metrics"]["desktop_auto_end_count"], 1)
            self.assertTrue(payload["metrics"]["desktop_workflow_ready"])
            diagnostics = {item["area"]: item for item in payload["diagnostics"]}
            self.assertEqual(diagnostics["desktop_lifecycle"]["reason"], "desktop_lifecycle_closed")

    def test_mcp_server_resources_and_prompts(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            subprocess.run(["git", "init"], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.name", "Test"], cwd=root, check=True, capture_output=True)
            (root / "src").mkdir()
            (root / "src" / "cache.py").write_text("value = 1\n", encoding="utf-8")
            subprocess.run(["git", "add", "."], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "commit", "-m", "init"], cwd=root, check=True, capture_output=True)

            from explore_cache.mcp_server import RepoExperienceLayerMCPServer

            cache = RepoExperienceLayer(str(root))
            cache.init()
            write_result = cache.write("cache", ["src/cache.py"], tags=["cache"], summary="Cache logic is here")
            session = cache.start_session("inspect cache", source="mcp")
            cache.record_session_event(session.session_id, "read_file", {"path": "src/cache.py"})

            server = RepoExperienceLayerMCPServer(str(root))
            server._handle({"jsonrpc": "2.0", "method": "initialize", "id": 0})

            resources = server._handle({"jsonrpc": "2.0", "method": "resources/list", "id": 1})
            resource_uris = [item["uri"] for item in resources["result"]["resources"]]
            self.assertIn("explore-cache://status", resource_uris)
            self.assertIn(f"explore-cache://chunk/{write_result['id']}", resource_uris)
            self.assertIn(f"explore-cache://session/{session.session_id}", resource_uris)

            chunk_read = server._handle(
                {
                    "jsonrpc": "2.0",
                    "method": "resources/read",
                    "id": 2,
                    "params": {"uri": f"explore-cache://chunk/{write_result['id']}"},
                }
            )
            chunk_payload = json.loads(chunk_read["result"]["contents"][0]["text"])
            self.assertEqual(chunk_payload["id"], write_result["id"])
            self.assertEqual(chunk_payload["citation_uri"], f"explore-cache://chunk/{write_result['id']}")
            self.assertEqual(chunk_payload["freshness_status"], "fresh")
            self.assertTrue(chunk_payload["injectable"])
            self.assertIsNone(chunk_payload["suppressed_by"])
            self.assertIn("body", chunk_payload)

            prompts = server._handle({"jsonrpc": "2.0", "method": "prompts/list", "id": 3})
            prompt_names = [item["name"] for item in prompts["result"]["prompts"]]
            self.assertIn("startup-lookup", prompt_names)

            prompt = server._handle(
                {
                    "jsonrpc": "2.0",
                    "method": "prompts/get",
                    "id": 4,
                    "params": {"name": "startup-lookup", "arguments": {"task": "fix cache", "query": "cache"}},
                }
            )
            self.assertIn("messages", prompt["result"])

    def test_viewer_payload_is_read_only_and_exposes_api(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            subprocess.run(["git", "init"], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.name", "Test"], cwd=root, check=True, capture_output=True)
            (root / "src").mkdir()
            (root / "src" / "viewer.py").write_text("value = 1\n", encoding="utf-8")
            subprocess.run(["git", "add", "."], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "commit", "-m", "init"], cwd=root, check=True, capture_output=True)

            cache = RepoExperienceLayer(str(root))
            cache.init()
            chunk = cache.write("viewer", ["src/viewer.py"], tags=["viewer"], summary="Viewer test chunk")
            session = cache.start_session("viewer session")
            before = {
                "index": (root / "explore-cache" / "index.json").read_text(encoding="utf-8"),
                "chunk": Path(chunk["path"]).read_text(encoding="utf-8"),
                "session": (root / "explore-cache" / "sessions" / f"{session.session_id}.json").read_text(encoding="utf-8"),
            }

            from explore_cache.viewer import viewer_payload

            body, content_type, status = viewer_payload(cache, "/api/chunks")
            self.assertEqual(status, 200)
            self.assertEqual(content_type, "application/json; charset=utf-8")
            self.assertEqual(json.loads(body)[0]["id"], chunk["id"])

            report_body, report_type, report_status = viewer_payload(cache, "/api/report")
            self.assertEqual(report_status, 200)
            self.assertEqual(report_type, "application/json; charset=utf-8")
            self.assertIn("observability", json.loads(report_body))
            self.assertIn("effectiveness", json.loads(report_body))

            effectiveness_body, effectiveness_type, effectiveness_status = viewer_payload(cache, "/api/effectiveness")
            self.assertEqual(effectiveness_status, 200)
            self.assertEqual(effectiveness_type, "application/json; charset=utf-8")
            self.assertIn("summary", json.loads(effectiveness_body))

            quality_body, _quality_type, quality_status = viewer_payload(cache, "/api/quality")
            self.assertEqual(quality_status, 200)
            self.assertIn("total_leaves", json.loads(quality_body))

            graph_body, _graph_type, graph_status = viewer_payload(cache, "/api/graph")
            self.assertEqual(graph_status, 200)
            self.assertIn("indexed_files", json.loads(graph_body))

            actions_body, actions_type, actions_status = viewer_payload(cache, "/api/actions")
            self.assertEqual(actions_status, 200)
            self.assertEqual(actions_type, "application/json; charset=utf-8")
            self.assertIn("actions", json.loads(actions_body))

            sync_body, sync_type, sync_status = viewer_payload(cache, "/api/sync")
            self.assertEqual(sync_status, 200)
            self.assertEqual(sync_type, "application/json; charset=utf-8")
            self.assertIn("source_counts", json.loads(sync_body))

            ledger_body, ledger_type, ledger_status = viewer_payload(cache, "/api/ledger")
            self.assertEqual(ledger_status, 200)
            self.assertEqual(ledger_type, "application/json; charset=utf-8")
            self.assertIn("entries", json.loads(ledger_body))

            detail_body, _content_type, detail_status = viewer_payload(cache, f"/api/chunks/{chunk['id']}")
            self.assertEqual(detail_status, 200)
            self.assertEqual(json.loads(detail_body)["chunks"][0]["citation_uri"], f"explore-cache://chunk/{chunk['id']}")

            html, html_type, html_status = viewer_payload(cache, "/")
            self.assertEqual(html_status, 200)
            self.assertEqual(html_type, "text/html; charset=utf-8")
            self.assertIn("Repository Experience Layer Viewer", html)
            self.assertIn("Observability", html)
            self.assertIn("Source Roots", html)
            self.assertIn("/api/sync", html)
            self.assertIn("/api/ledger", html)
            self.assertIn("Auto-read", html)
            self.assertIn("/api/quality", html)
            self.assertIn("Quality Actions", html)
            self.assertIn("/api/actions", html)

            after = {
                "index": (root / "explore-cache" / "index.json").read_text(encoding="utf-8"),
                "chunk": Path(chunk["path"]).read_text(encoding="utf-8"),
                "session": (root / "explore-cache" / "sessions" / f"{session.session_id}.json").read_text(encoding="utf-8"),
            }
            self.assertEqual(before, after)

    def test_viewer_cli_parser_accepts_host_and_port(self):
        from explore_cache.cli import build_parser

        args = build_parser().parse_args(["viewer", "--project", ".", "--host", "127.0.0.1", "--port", "37778"])
        self.assertEqual(args.command, "viewer")
        self.assertEqual(args.host, "127.0.0.1")
        self.assertEqual(args.port, 37778)

        graph_args = build_parser().parse_args(["graph", "symbols", "--project", ".", "--query", "RepoExperienceLayer"])
        self.assertEqual(graph_args.command, "graph")
        self.assertEqual(graph_args.action, "symbols")
        self.assertEqual(graph_args.query, "RepoExperienceLayer")

        ledger_args = build_parser().parse_args(["ledger", "--project", ".", "--limit", "5", "--format", "text"])
        self.assertEqual(ledger_args.command, "ledger")
        self.assertEqual(ledger_args.limit, 5)
        self.assertEqual(ledger_args.format, "text")

    def test_explore_workflow_thread_binding_lifecycle(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            subprocess.run(["git", "init"], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.name", "Test"], cwd=root, check=True, capture_output=True)
            (root / "src").mkdir()
            (root / "src" / "flow.py").write_text("def flow():\n    return 1\n", encoding="utf-8")
            subprocess.run(["git", "add", "."], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "commit", "-m", "init"], cwd=root, check=True, capture_output=True)

            cache = RepoExperienceLayer(str(root))
            start = cache.observe_and_maybe_write(
                task="flow task",
                lookup_query="flow",
                thread_id="thread-1",
                lifecycle_phase="task_start",
            )
            self.assertIn(start["thread_binding"]["state"], {"created", "reused"})
            session_id = start["session_id"]

            thread_index = json.loads((root / "explore-cache" / "thread_index.json").read_text(encoding="utf-8"))
            self.assertEqual(thread_index["threads"]["thread-1"]["session_id"], session_id)
            self.assertEqual(thread_index["threads"]["thread-1"]["project_root"], str(root.resolve()))

            observe = cache.observe_and_maybe_write(
                thread_id="thread-1",
                lifecycle_phase="observe",
                events=[{"type": "read_file", "payload": {"path": "src/flow.py"}}],
                summary="Flow lives in src/flow.py",
            )
            self.assertEqual(observe["session_id"], session_id)
            self.assertEqual(observe["thread_binding"]["state"], "reused")

            wrap_up = cache.observe_and_maybe_write(
                thread_id="thread-1",
                lifecycle_phase="wrap_up",
                auto_end=True,
            )
            self.assertEqual(wrap_up["session_id"], session_id)
            self.assertEqual(wrap_up["summary_payload"]["status"], "ended")
            session_payload = json.loads((root / "explore-cache" / "sessions" / f"{session_id}.json").read_text(encoding="utf-8"))
            lifecycle_events = [event for event in session_payload["events"] if event["type"] == "workflow_lifecycle"]
            self.assertEqual([event["payload"]["lifecycle_phase"] for event in lifecycle_events], ["task_start", "observe", "wrap_up"])
            self.assertTrue(lifecycle_events[-1]["payload"]["auto_end"])

    def test_explore_workflow_thread_binding_recovers_from_missing_session(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            subprocess.run(["git", "init"], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.name", "Test"], cwd=root, check=True, capture_output=True)
            (root / "src").mkdir()
            (root / "src" / "flow.py").write_text("def flow():\n    return 1\n", encoding="utf-8")
            subprocess.run(["git", "add", "."], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "commit", "-m", "init"], cwd=root, check=True, capture_output=True)

            cache = RepoExperienceLayer(str(root))
            start = cache.observe_and_maybe_write(
                task="flow task",
                lookup_query="flow",
                thread_id="thread-1",
                lifecycle_phase="task_start",
            )
            first_session_id = start["session_id"]
            (root / "explore-cache" / "sessions" / f"{first_session_id}.json").unlink()

            restarted = cache.observe_and_maybe_write(
                task="flow task",
                lookup_query="flow",
                thread_id="thread-1",
                lifecycle_phase="task_start",
            )
            self.assertNotEqual(restarted["session_id"], first_session_id)
            self.assertEqual(restarted["thread_binding"]["state"], "reset")

    def test_explore_workflow_without_thread_id_keeps_legacy_behavior(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            subprocess.run(["git", "init"], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.name", "Test"], cwd=root, check=True, capture_output=True)
            (root / "src").mkdir()
            (root / "src" / "legacy.py").write_text("value = 1\n", encoding="utf-8")
            subprocess.run(["git", "add", "."], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "commit", "-m", "init"], cwd=root, check=True, capture_output=True)

            cache = RepoExperienceLayer(str(root))
            result = cache.observe_and_maybe_write(
                task="legacy flow",
                lookup_query="legacy",
            )
            self.assertEqual(result["thread_binding"]["state"], "unbound")
            self.assertIn("session_id", result)

    def test_mcp_explore_workflow_schema_and_thread_binding(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            subprocess.run(["git", "init"], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.name", "Test"], cwd=root, check=True, capture_output=True)
            (root / "src").mkdir()
            (root / "src" / "mcp.py").write_text("value = 1\n", encoding="utf-8")
            subprocess.run(["git", "add", "."], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "commit", "-m", "init"], cwd=root, check=True, capture_output=True)

            server = RepoExperienceLayerMCPServer(str(root))
            server._handle({"jsonrpc": "2.0", "method": "initialize", "id": 0})
            listed = server._handle({"jsonrpc": "2.0", "method": "tools/list", "id": 1})
            tool_names = {tool["name"] for tool in listed["result"]["tools"]}
            self.assertIn("stats", tool_names)
            self.assertIn("report", tool_names)
            self.assertIn("quality-plan", tool_names)
            self.assertIn("quality-apply", tool_names)
            self.assertIn("ledger", tool_names)
            lookup_schema = next(tool for tool in listed["result"]["tools"] if tool["name"] == "lookup")
            search_schema = next(tool for tool in listed["result"]["tools"] if tool["name"] == "search")
            self.assertIn("source_kind", lookup_schema["inputSchema"]["properties"])
            self.assertIn("source_root", lookup_schema["inputSchema"]["properties"])
            self.assertIn("source_kind", search_schema["inputSchema"]["properties"])
            self.assertIn("source_root", search_schema["inputSchema"]["properties"])
            workflow_schema = next(tool for tool in listed["result"]["tools"] if tool["name"] == "explore-workflow")
            alias_schema = next(tool for tool in listed["result"]["tools"] if tool["name"] == "explore_workflow")
            props = workflow_schema["inputSchema"]["properties"]
            alias_props = alias_schema["inputSchema"]["properties"]
            self.assertIn("thread_id", props)
            self.assertIn("lifecycle_phase", props)
            self.assertEqual(props, alias_props)
            self.assertIn("Canonical name", workflow_schema["description"])
            self.assertIn("Compatibility alias", alias_schema["description"])
            self.assertIn("lookup_mode", props)
            self.assertIn("response_mode", props)
            self.assertIn("silent", props["response_mode"]["enum"])
            self.assertIn("attention", props["response_mode"]["enum"])

            stats_called = server._handle(
                {
                    "jsonrpc": "2.0",
                    "method": "tools/call",
                    "id": 20,
                    "params": {"name": "stats", "arguments": {"format": "json"}},
                }
            )
            stats_payload = json.loads(stats_called["result"]["content"][0]["text"])
            self.assertIn("observability_summary", stats_payload)

            report_called = server._handle(
                {
                    "jsonrpc": "2.0",
                    "method": "tools/call",
                    "id": 21,
                    "params": {"name": "report", "arguments": {"format": "json"}},
                }
            )
            report_payload = json.loads(report_called["result"]["content"][0]["text"])
            self.assertIn("observability", report_payload)
            self.assertIn("ledger", report_payload)

            quality_plan_called = server._handle(
                {
                    "jsonrpc": "2.0",
                    "method": "tools/call",
                    "id": 22,
                    "params": {"name": "quality-plan", "arguments": {"format": "json"}},
                }
            )
            quality_plan_payload = json.loads(quality_plan_called["result"]["content"][0]["text"])
            self.assertIn("actions", quality_plan_payload)

            quality_apply_called = server._handle(
                {
                    "jsonrpc": "2.0",
                    "method": "tools/call",
                    "id": 23,
                    "params": {"name": "quality-apply", "arguments": {"format": "json", "kinds": ["graph_refresh"]}},
                }
            )
            quality_apply_payload = json.loads(quality_apply_called["result"]["content"][0]["text"])
            self.assertIn("results", quality_apply_payload)

            ledger_called = server._handle(
                {
                    "jsonrpc": "2.0",
                    "method": "tools/call",
                    "id": 24,
                    "params": {"name": "ledger", "arguments": {"format": "json"}},
                }
            )
            ledger_payload = json.loads(ledger_called["result"]["content"][0]["text"])
            self.assertIn("entries", ledger_payload)

            called = server._handle(
                {
                    "jsonrpc": "2.0",
                    "method": "tools/call",
                    "id": 2,
                    "params": {
                        "name": "explore-workflow",
                        "arguments": {
                            "task": "mcp flow",
                            "query": "mcp",
                            "thread_id": "thread-1",
                            "lifecycle_phase": "task_start",
                        },
                    },
                }
            )
            payload = json.loads(called["result"]["content"][0]["text"])
            self.assertEqual(payload["thread_binding"]["state"], "created")
            self.assertIn("session_id", payload)

            alias_called = server._handle(
                {
                    "jsonrpc": "2.0",
                    "method": "tools/call",
                    "id": 3,
                    "params": {
                        "name": "explore_workflow",
                        "arguments": {
                            "task": "mcp alias flow",
                            "query": "mcp",
                            "thread_id": "thread-alias",
                            "lifecycle_phase": "task_start",
                        },
                    },
                }
            )
            alias_payload = json.loads(alias_called["result"]["content"][0]["text"])
            self.assertEqual(alias_payload["thread_binding"]["state"], "created")
            self.assertIn("session_id", alias_payload)

    def test_explore_workflow_auto_lookup_and_minimal_response(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            subprocess.run(["git", "init"], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.name", "Test"], cwd=root, check=True, capture_output=True)
            (root / "src").mkdir()
            (root / "src" / "light.py").write_text("value = 1\n", encoding="utf-8")
            subprocess.run(["git", "add", "."], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "commit", "-m", "init"], cwd=root, check=True, capture_output=True)

            cache = RepoExperienceLayer(str(root))
            start = cache.observe_and_maybe_write(
                task="light flow",
                lookup_query="light",
                thread_id="thread-light",
                lifecycle_phase="task_start",
                lookup_mode="auto",
                response_mode="minimal",
            )
            self.assertEqual(start["lookup_mode"], "auto")
            self.assertEqual(start["response_mode"], "minimal")
            self.assertIn("lookup_hit", start)
            self.assertEqual(start["read_plan"]["cache_confidence"], "none")
            self.assertEqual(start["read_plan"]["memory_confidence"], "none")
            self.assertEqual(start["read_plan"]["graph_confidence"], "none")
            self.assertEqual(start["read_plan"]["next_action"], "no_match")
            self.assertIn("read_files_if_needed", start["read_plan"])
            self.assertNotIn("summary_payload", start)

            observe = cache.observe_and_maybe_write(
                task="light flow",
                lookup_query="light",
                thread_id="thread-light",
                lifecycle_phase="observe",
                events=[{"type": "read_file", "payload": {"path": "src/light.py"}}],
                lookup_mode="auto",
                response_mode="minimal",
            )
            self.assertIsNone(observe.get("lookup_hit"))
            summary = json.loads(cache.session_summary(start["session_id"], output_format="json"))
            self.assertEqual(summary["lookup_count"], 1)
            self.assertEqual(summary["event_counts"]["read_plan"], 1)
            session_payload = json.loads((root / "explore-cache" / "sessions" / f"{start['session_id']}.json").read_text(encoding="utf-8"))
            read_plan_events = [event for event in session_payload["events"] if event["type"] == "read_plan"]
            self.assertEqual(read_plan_events[0]["payload"]["cache_confidence"], "none")
            report = json.loads(cache.report("json"))
            self.assertEqual(report["observability"]["auto_read"]["read_plan_count"], 1)
            self.assertEqual(report["observability"]["auto_read"]["next_actions"]["no_match"], 1)

    def test_explore_workflow_read_plan_high_confidence_with_leaf_hits(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            subprocess.run(["git", "init"], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.name", "Test"], cwd=root, check=True, capture_output=True)
            (root / "src").mkdir()
            (root / "src" / "planner.py").write_text("def plan_read():\n    return True\n", encoding="utf-8")
            subprocess.run(["git", "add", "."], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "commit", "-m", "init"], cwd=root, check=True, capture_output=True)

            cache = RepoExperienceLayer(str(root))
            cache.write(
                task="planner read flow",
                files=["src/planner.py"],
                tags=["planner", "read"],
                summary="Read planner logic lives in src/planner.py",
            )
            start = cache.observe_and_maybe_write(
                task="update read planner",
                lookup_query="planner read",
                thread_id="thread-read-plan",
                lifecycle_phase="task_start",
                lookup_mode="auto",
                response_mode="minimal",
            )
            read_plan = start["read_plan"]
            self.assertEqual(read_plan["cache_confidence"], "high")
            self.assertEqual(read_plan["memory_confidence"], "high")
            self.assertEqual(read_plan["next_action"], "use_cache")
            self.assertTrue(read_plan["recommended_leaf_hits"])
            self.assertTrue(read_plan["expand_next"])
            self.assertIn("src/planner.py", read_plan["read_files_if_needed"])
            self.assertIn("#leaf/", read_plan["recommended_leaf_hits"][0]["citation_uri"])

    def test_auto_write_materializes_semantic_module_test_and_decision_leaves(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            subprocess.run(["git", "init"], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.name", "Test"], cwd=root, check=True, capture_output=True)
            (root / "src").mkdir()
            (root / "src" / "reader.py").write_text("def read():\n    return True\n", encoding="utf-8")
            (root / "src" / "writer.py").write_text("def write():\n    return True\n", encoding="utf-8")
            subprocess.run(["git", "add", "."], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "commit", "-m", "init"], cwd=root, check=True, capture_output=True)

            cache = RepoExperienceLayer(str(root))
            session = cache.start_session("semantic auto write")
            cache.record_session_event(session.session_id, "read_file", {"path": "src/reader.py"})
            cache.record_session_event(session.session_id, "command", {"command": "python -m pytest tests/test_reader.py -q"})
            result = cache.end_session(
                session.session_id,
                files=["src/reader.py", "src/writer.py"],
                summary="Decision: default to deterministic read/write leaf extraction for src.",
            )
            self.assertIn(result["decision"], {"written", "updated"})
            self.assertGreaterEqual(result["leaves_written"], 5)
            self.assertEqual(result["read_plan_ready"], True)
            self.assertIn("module", result["leaf_kinds"])
            self.assertIn("test", result["leaf_kinds"])
            frontmatter, _body = parse_markdown_frontmatter(Path(result["path"]).read_text(encoding="utf-8"))
            leaf_kinds = {leaf["kind"] for leaf in frontmatter["leaves"]}
            self.assertIn("summary", leaf_kinds)
            self.assertIn("file", leaf_kinds)
            self.assertIn("module", leaf_kinds)
            self.assertIn("test", leaf_kinds)
            self.assertIn("decision", leaf_kinds)

    def test_auto_write_materializes_experience_leaves_and_read_plan_groups_them(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            subprocess.run(["git", "init"], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.name", "Test"], cwd=root, check=True, capture_output=True)
            (root / "src").mkdir()
            (root / "src" / "parser.py").write_text("def parse():\n    return True\n", encoding="utf-8")
            (root / "tests").mkdir()
            (root / "tests" / "test_parser.py").write_text("def test_parse():\n    assert True\n", encoding="utf-8")
            subprocess.run(["git", "add", "."], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "commit", "-m", "init"], cwd=root, check=True, capture_output=True)

            cache = RepoExperienceLayer(str(root))
            session = cache.start_session("experience auto write")
            cache.record_session_event(session.session_id, "command", {"command": "python -m pytest tests/test_parser.py -q"})
            result = cache.end_session(
                session.session_id,
                files=["src/parser.py", "tests/test_parser.py"],
                summary=(
                    "Tried moving parser state into generated files but failed because cache rebuilds overwrite it. "
                    "Do not edit generated cache unless the regeneration command is part of the task. "
                    "Must preserve parser citation metadata. "
                    "Pitfall: parser fixtures are fragile when filenames change. "
                    "Start in src/parser.py for parser behavior changes."
                ),
            )

            self.assertIn(result["decision"], {"written", "updated"})
            index = cache._load_index()
            leaves = index.chunks[result["id"]].leaves
            leaf_kinds = {leaf.kind for leaf in leaves}
            for kind in {"failed_attempt", "negative_hint", "invariant", "pitfall", "scope_hint", "test_hint"}:
                self.assertIn(kind, leaf_kinds)
            failed_leaf = next(leaf for leaf in leaves if leaf.kind == "failed_attempt")
            self.assertEqual(failed_leaf.metadata["confidence"], "high")
            self.assertIn("validation_hint", failed_leaf.metadata)

            start = cache.observe_and_maybe_write(
                task="parser generated cache follow-up",
                lookup_query="parser generated cache failed preserve pytest",
                thread_id="thread-experience-read-plan",
                lifecycle_phase="task_start",
                lookup_mode="always",
                response_mode="minimal",
            )
            read_plan = start["read_plan"]
            self.assertTrue(read_plan["failed_attempts"])
            self.assertTrue(read_plan["negative_hints"])
            self.assertTrue(read_plan["validation_hints"])
            self.assertTrue(read_plan["defer_reads"])
            self.assertIn("why_less", read_plan)
            self.assertTrue(read_plan["why_first_reads"])
            event_payload = cache._load_session(start["session_id"]).events[-1]["payload"]
            self.assertGreaterEqual(event_payload["failed_attempts"], 1)
            self.assertGreaterEqual(event_payload["negative_hints"], 1)

    def test_auto_write_attaches_graph_evidence_to_file_and_module_leaves(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            subprocess.run(["git", "init"], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.name", "Test"], cwd=root, check=True, capture_output=True)
            (root / "src").mkdir()
            (root / "src" / "service.py").write_text(
                "import os\n\n"
                "def helper():\n"
                "    return os.getcwd()\n\n"
                "class Service:\n"
                "    def run(self):\n"
                "        return helper()\n",
                encoding="utf-8",
            )
            (root / "src" / "api.py").write_text(
                "from src.service import Service\n\n"
                "def endpoint():\n"
                "    return Service().run()\n",
                encoding="utf-8",
            )
            subprocess.run(["git", "add", "."], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "commit", "-m", "init"], cwd=root, check=True, capture_output=True)

            cache = RepoExperienceLayer(str(root))
            session = cache.start_session("graph aware auto write")
            result = cache.end_session(
                session.session_id,
                files=["src/service.py", "src/api.py"],
                summary="Decision: graph aware auto-write records service symbols, imports, and call evidence.",
            )

            self.assertIn(result["decision"], {"written", "updated"})
            self.assertEqual(result["graph_files_indexed"], 2)
            self.assertGreaterEqual(result["graph_symbols_attached"], 4)
            self.assertGreaterEqual(result["graph_imports_attached"], 2)
            self.assertGreaterEqual(result["graph_references_attached"], 3)

            index = cache._load_index()
            leaves = index.chunks[result["id"]].leaves
            service_leaf = next(leaf for leaf in leaves if leaf.kind == "file" and leaf.files == ["src/service.py"])
            self.assertIn("graph_symbols", service_leaf.metadata)
            self.assertTrue(any(symbol["qualname"] == "Service.run" for symbol in service_leaf.metadata["graph_symbols"]))
            self.assertTrue(any(imp["module"] == "os" for imp in service_leaf.metadata["graph_imports"]))
            self.assertTrue(any(ref["reference_name"] == "helper" for ref in service_leaf.metadata["graph_references"]))
            self.assertIn("Service.run", service_leaf.symbols)
            self.assertIn("Graph evidence:", service_leaf.evidence)

            module_leaf = next(leaf for leaf in leaves if leaf.kind == "module" and leaf.title == "src")
            module_symbols = {symbol["qualname"] for symbol in module_leaf.metadata["graph_symbols"]}
            self.assertIn("endpoint", module_symbols)
            self.assertIn("Service.run", module_symbols)

    def test_auto_write_graph_parse_failure_degrades_to_plain_leaves(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            subprocess.run(["git", "init"], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.name", "Test"], cwd=root, check=True, capture_output=True)
            (root / "src").mkdir()
            (root / "src" / "broken.py").write_text("def broken(:\n    pass\n", encoding="utf-8")
            (root / "src" / "notes.txt").write_text("not python\n", encoding="utf-8")
            subprocess.run(["git", "add", "."], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "commit", "-m", "init"], cwd=root, check=True, capture_output=True)

            cache = RepoExperienceLayer(str(root))
            session = cache.start_session("graph parse fallback")
            result = cache.end_session(
                session.session_id,
                files=["src/broken.py", "src/notes.txt"],
                summary="Decision: syntax errors should not block semantic auto-write leaves.",
            )

            self.assertIn(result["decision"], {"written", "updated"})
            self.assertEqual(result["graph_files_indexed"], 1)
            self.assertEqual(result["graph_symbols_attached"], 0)
            index = cache._load_index()
            leaves = index.chunks[result["id"]].leaves
            broken_leaf = next(leaf for leaf in leaves if leaf.kind == "file" and leaf.files == ["src/broken.py"])
            self.assertNotIn("graph_symbols", broken_leaf.metadata)
            self.assertIn("src/broken.py was part of exploration", broken_leaf.summary)

    def test_auto_write_attaches_js_ts_graph_evidence_to_file_leaves(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            subprocess.run(["git", "init"], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.name", "Test"], cwd=root, check=True, capture_output=True)
            (root / "src").mkdir()
            (root / "src" / "Component.tsx").write_text(
                "import React from 'react';\n\n"
                "export class Component {\n"
                "  render() {\n"
                "    return helper();\n"
                "  }\n"
                "}\n\n"
                "export const helper = () => React.createElement('div');\n",
                encoding="utf-8",
            )
            subprocess.run(["git", "add", "."], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "commit", "-m", "init"], cwd=root, check=True, capture_output=True)

            cache = RepoExperienceLayer(str(root))
            session = cache.start_session("js ts graph aware auto write")
            result = cache.end_session(
                session.session_id,
                files=["src/Component.tsx"],
                summary="Decision: graph aware auto-write records TypeScript component symbols and calls.",
            )

            self.assertIn(result["decision"], {"written", "updated"})
            self.assertEqual(result["graph_files_indexed"], 1)
            self.assertGreaterEqual(result["graph_symbols_attached"], 2)
            self.assertGreaterEqual(result["graph_imports_attached"], 1)
            self.assertGreaterEqual(result["graph_references_attached"], 1)

            index = cache._load_index()
            leaves = index.chunks[result["id"]].leaves
            component_leaf = next(leaf for leaf in leaves if leaf.kind == "file" and leaf.files == ["src/Component.tsx"])
            self.assertTrue(any(symbol["qualname"] == "Component.render" for symbol in component_leaf.metadata["graph_symbols"]))
            self.assertTrue(any(symbol.get("language") == "typescript" for symbol in component_leaf.metadata["graph_symbols"]))

    def test_auto_write_same_file_set_updates_graph_aware_chunk(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            subprocess.run(["git", "init"], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.name", "Test"], cwd=root, check=True, capture_output=True)
            (root / "src").mkdir()
            (root / "src" / "a.py").write_text("def alpha():\n    return True\n", encoding="utf-8")
            (root / "src" / "b.py").write_text("def beta():\n    return alpha()\n", encoding="utf-8")
            subprocess.run(["git", "add", "."], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "commit", "-m", "init"], cwd=root, check=True, capture_output=True)

            cache = RepoExperienceLayer(str(root))
            first_session = cache.start_session("first graph write")
            first = cache.end_session(
                first_session.session_id,
                files=["src/a.py", "src/b.py"],
                summary="Decision: first graph-aware write for alpha and beta files.",
            )
            second_session = cache.start_session("second graph write")
            second = cache.end_session(
                second_session.session_id,
                files=["src/b.py", "src/a.py"],
                summary="Decision: second graph-aware write updates the same exact file signature.",
            )

            self.assertEqual(second["decision"], "updated")
            self.assertEqual(first["id"], second["id"])
            self.assertEqual(len(cache._load_index().chunks), 1)

    def test_leaf_quality_filter_skips_low_quality_and_duplicates(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache = RepoExperienceLayer(tmp)
            leaf = ChunkLeafRecord(
                id="leaf-1",
                chunk_id="chunk-1",
                anchor="leaf-1",
                title="src/a.py",
                kind="file",
                files=["src/a.py"],
                summary="Useful reusable summary for src/a.py behavior.",
                evidence="Task: inspect",
            )
            duplicate = ChunkLeafRecord(
                id="leaf-2",
                chunk_id="chunk-1",
                anchor="leaf-2",
                title="src/a.py duplicate",
                kind="file",
                files=["src/a.py"],
                summary="Useful reusable summary for src/a.py behavior.",
                evidence="Task: inspect",
            )
            weak = ChunkLeafRecord(
                id="leaf-3",
                chunk_id="chunk-1",
                anchor="leaf-3",
                title="weak",
                kind="file",
                files=["src/b.py"],
                summary="too short",
                evidence="",
            )
            filtered, skipped = cache._filter_and_dedupe_leaves([leaf, duplicate, weak])
            self.assertEqual([item.id for item in filtered], ["leaf-1"])
            self.assertEqual(skipped, 2)

    def test_read_plan_helpers_preserve_order_and_limit_expand_next(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache = RepoExperienceLayer(tmp)
            self.assertEqual(cache._ordered_limited_files(["src/b.py", "src/a.py", "src/b.py"], limit=2), ["src/b.py", "src/a.py"])
            compact = cache._compact_expand_next(
                [
                    {"type": "leaf", "id": "one"},
                    {"type": "leaf", "id": "one"},
                    {"type": "symbol", "id": "two"},
                    {"type": "chunk", "id": "three"},
                ],
                limit=2,
            )
            self.assertEqual([item["id"] for item in compact], ["one", "two"])

    def test_explore_workflow_silent_response_stays_tiny_without_action(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            subprocess.run(["git", "init"], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.name", "Test"], cwd=root, check=True, capture_output=True)
            (root / "src").mkdir()
            (root / "src" / "silent.py").write_text("value = 1\n", encoding="utf-8")
            subprocess.run(["git", "add", "."], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "commit", "-m", "init"], cwd=root, check=True, capture_output=True)

            cache = RepoExperienceLayer(str(root))
            start = cache.observe_and_maybe_write(
                task="silent flow",
                thread_id="thread-silent",
                lifecycle_phase="task_start",
                lookup_mode="never",
                response_mode="silent",
            )
            self.assertEqual(set(start), {"session_id", "status", "response_mode"})
            self.assertEqual(start["response_mode"], "silent")

            wrap = cache.observe_and_maybe_write(
                thread_id="thread-silent",
                lifecycle_phase="wrap_up",
                auto_end=True,
                no_cache=True,
                lookup_mode="auto",
                response_mode="silent",
            )
            self.assertEqual(set(wrap), {"session_id", "status", "response_mode"})
            self.assertEqual(wrap["status"], "ended")

    def test_explore_workflow_silent_response_surfaces_write(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            subprocess.run(["git", "init"], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.name", "Test"], cwd=root, check=True, capture_output=True)
            (root / "src").mkdir()
            (root / "src" / "silent.py").write_text("value = 1\n", encoding="utf-8")
            subprocess.run(["git", "add", "."], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "commit", "-m", "init"], cwd=root, check=True, capture_output=True)

            cache = RepoExperienceLayer(str(root))
            result = cache.observe_and_maybe_write(
                task="silent write",
                events=[{"type": "read_file", "payload": {"path": "src/silent.py"}}],
                summary="Silent write flow lives in src/silent.py",
                auto_end=True,
                lookup_mode="never",
                response_mode="silent",
            )
            self.assertIn("write_decision", result)
            self.assertIn(result["write_decision"]["decision"], {"written", "updated"})

    def test_explore_workflow_attention_response_is_empty_without_action(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            subprocess.run(["git", "init"], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.name", "Test"], cwd=root, check=True, capture_output=True)
            (root / "src").mkdir()
            (root / "src" / "attention.py").write_text("value = 1\n", encoding="utf-8")
            subprocess.run(["git", "add", "."], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "commit", "-m", "init"], cwd=root, check=True, capture_output=True)

            cache = RepoExperienceLayer(str(root))
            result = cache.observe_and_maybe_write(
                task="background heartbeat",
                thread_id="thread-attention",
                lifecycle_phase="observe",
                lookup_mode="never",
                response_mode="attention",
            )
            self.assertEqual(result, {})

    def test_explore_workflow_attention_response_surfaces_write(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            subprocess.run(["git", "init"], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.name", "Test"], cwd=root, check=True, capture_output=True)
            (root / "src").mkdir()
            (root / "src" / "attention.py").write_text("value = 1\n", encoding="utf-8")
            subprocess.run(["git", "add", "."], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "commit", "-m", "init"], cwd=root, check=True, capture_output=True)

            cache = RepoExperienceLayer(str(root))
            result = cache.observe_and_maybe_write(
                task="attention write",
                events=[{"type": "read_file", "payload": {"path": "src/attention.py"}}],
                summary="Attention response flow lives in src/attention.py",
                auto_end=True,
                lookup_mode="never",
                response_mode="attention",
            )
            self.assertEqual(result["response_mode"], "attention")
            self.assertIn("write_decision", result)
            self.assertIn(result["write_decision"]["decision"], {"written", "updated"})

    def test_codex_config_instructions_document_explicit_thread_contract(self):
        with tempfile.TemporaryDirectory() as tmp:
            output = generate_config("codex-desktop", tmp)
            joined = "\n".join(output)
            self.assertIn("thread_id", joined)
            self.assertIn("lifecycle_phase", joined)

            with patch.dict("explore_cache.config.GLOBAL_AGENT_CONFIGS", {
                "codex": {
                    **generate_global_config.__globals__["GLOBAL_AGENT_CONFIGS"]["codex"],
                    "path": lambda: Path(tmp) / "mcp.json",
                }
            }, clear=False):
                global_output = generate_global_config("codex")
                global_joined = "\n".join(global_output)
                self.assertIn("thread_id", global_joined)
                self.assertIn("lifecycle_phase", global_joined)

    def test_mcp_server_high_level_workflow_and_notifications(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            subprocess.run(["git", "init"], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.name", "Test"], cwd=root, check=True, capture_output=True)
            (root / "src").mkdir()
            (root / "src" / "workflow.py").write_text("value = 1\n", encoding="utf-8")
            subprocess.run(["git", "add", "."], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "commit", "-m", "init"], cwd=root, check=True, capture_output=True)

            from explore_cache.mcp_server import RepoExperienceLayerMCPServer

            server = RepoExperienceLayerMCPServer(str(root))
            server._handle({"jsonrpc": "2.0", "method": "initialize", "id": 0})
            result = server._handle(
                {
                    "jsonrpc": "2.0",
                    "method": "tools/call",
                    "id": 5,
                    "params": {
                        "name": "explore-workflow",
                        "arguments": {
                            "task": "workflow inspect",
                            "query": "workflow",
                            "events": [{"type": "read_file", "payload": {"path": "src/workflow.py"}}],
                            "files": ["src/workflow.py"],
                            "summary": "Workflow lives in workflow.py",
                            "auto_end": True,
                        },
                        "_meta": {"progressToken": "wf-1"},
                    },
                }
            )
            payload = json.loads(result["result"]["content"][0]["text"])
            self.assertIn("summary_payload", payload)
            methods = [item["method"] for item in server._pending_notifications]
            self.assertIn("notifications/message", methods)
            self.assertIn("notifications/progress", methods)

    def test_mcp_explore_workflow_wrap_up_without_task_or_query(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            subprocess.run(["git", "init"], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.name", "Test"], cwd=root, check=True, capture_output=True)
            (root / "src").mkdir()
            (root / "src" / "wrap.py").write_text("value = 1\n", encoding="utf-8")
            subprocess.run(["git", "add", "."], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "commit", "-m", "init"], cwd=root, check=True, capture_output=True)

            cache = RepoExperienceLayer(str(root))
            session = cache.start_session("wrap session", source="mcp")
            cache.record_session_event(session.session_id, "read_file", {"path": "src/wrap.py"})
            server = RepoExperienceLayerMCPServer(str(root))
            server._handle({"jsonrpc": "2.0", "method": "initialize", "id": 0})
            result = server._handle(
                {
                    "jsonrpc": "2.0",
                    "method": "tools/call",
                    "id": 6,
                    "params": {
                        "name": "explore_workflow",
                        "arguments": {"session_id": session.session_id, "auto_end": True},
                    },
                }
            )

            payload = json.loads(result["result"]["content"][0]["text"])
            self.assertEqual(payload["session_id"], session.session_id)
            self.assertEqual(payload["summary_payload"]["status"], "ended")

    def test_mcp_explore_workflow_thread_wrap_up_without_task_or_query(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            subprocess.run(["git", "init"], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.name", "Test"], cwd=root, check=True, capture_output=True)
            (root / "src").mkdir()
            (root / "src" / "wrap.py").write_text("value = 1\n", encoding="utf-8")
            subprocess.run(["git", "add", "."], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "commit", "-m", "init"], cwd=root, check=True, capture_output=True)

            server = RepoExperienceLayerMCPServer(str(root))
            server._handle({"jsonrpc": "2.0", "method": "initialize", "id": 0})
            start = server._handle(
                {
                    "jsonrpc": "2.0",
                    "method": "tools/call",
                    "id": 6,
                    "params": {
                        "name": "explore-workflow",
                        "arguments": {
                            "task": "thread wrap",
                            "query": "wrap",
                            "thread_id": "thread-wrap",
                            "lifecycle_phase": "task_start",
                        },
                    },
                }
            )
            start_payload = json.loads(start["result"]["content"][0]["text"])
            result = server._handle(
                {
                    "jsonrpc": "2.0",
                    "method": "tools/call",
                    "id": 7,
                    "params": {
                        "name": "explore-workflow",
                        "arguments": {
                            "thread_id": "thread-wrap",
                            "lifecycle_phase": "wrap_up",
                            "auto_end": True,
                        },
                    },
                }
            )

            payload = json.loads(result["result"]["content"][0]["text"])
            self.assertEqual(payload["session_id"], start_payload["session_id"])
            self.assertEqual(payload["summary_payload"]["status"], "ended")

    def test_mcp_server_cancellation(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            subprocess.run(["git", "init"], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.name", "Test"], cwd=root, check=True, capture_output=True)

            from explore_cache.mcp_server import RepoExperienceLayerMCPServer

            server = RepoExperienceLayerMCPServer(str(root))
            server._handle({"jsonrpc": "2.0", "method": "initialize", "id": 0})
            server._handle({"jsonrpc": "2.0", "method": "notifications/cancelled", "params": {"requestId": 9}})
            cancelled = server._handle_line(
                json.dumps(
                    {
                        "jsonrpc": "2.0",
                        "method": "tools/call",
                        "id": 9,
                        "params": {"name": "lookup", "arguments": {"query": "x"}, "_meta": {"progressToken": "cancel-1"}},
                    }
                )
            )
            self.assertEqual(cancelled["error"]["code"], -32800)

    def test_codex_config_generation(self):
        with tempfile.TemporaryDirectory() as tmp_home, tempfile.TemporaryDirectory() as tmp_project:
            home = Path(tmp_home)
            project = Path(tmp_project)

            with patch("pathlib.Path.home", return_value=home):
                lines = generate_config("codex", str(project), global_mode=True)
                self.assertTrue(any("codex" in line and "config.toml" in line for line in lines))
                config_path = home / ".codex" / "config.toml"
                self.assertTrue(config_path.exists())
                config_text = config_path.read_text(encoding="utf-8")
                self.assertIn("[mcp_servers.explore-cache]", config_text)
                self.assertIn('command = "explore-cache-mcp"', config_text)
                self.assertIn('"--project"', config_text)

                global_lines = generate_global_config("codex")
                self.assertTrue(any("Verify MCP connection" in line for line in global_lines))
                self.assertTrue(any(str(config_path) in line or "~/.codex/config.toml" in line for line in global_lines))

    def test_codex_skill_asset_contains_tightened_rules_and_alias(self):
        skill_text = Path("explore_cache/assets/skills/explore-cache/SKILL.md").read_text(encoding="utf-8")
        plugin_skill_text = Path("explore_cache/assets/plugins/explore-cache/skills/explore-cache/SKILL.md").read_text(encoding="utf-8")
        self.assertIn("call the `explore-workflow` MCP tool first", skill_text)
        self.assertIn("read 2+ meaningful files", skill_text)
        self.assertIn("lookup_mode", skill_text)
        self.assertIn("response_mode", skill_text)
        self.assertIn("response_mode: silent", skill_text)
        self.assertIn("silently continue", skill_text)
        self.assertIn("explore_workflow", skill_text)
        self.assertEqual(skill_text, plugin_skill_text)

    def test_codex_docs_mention_install_codex_and_workflow_alias(self):
        readme = Path("README.md").read_text(encoding="utf-8")
        codex_doc = Path("docs/install-codex.md").read_text(encoding="utf-8")
        self.assertIn("install-codex", readme)
        self.assertIn("--marketplace", readme)
        self.assertIn("--heartbeat-template", readme)
        self.assertIn("explore_workflow", readme)
        self.assertIn("lookup_mode=auto", readme)
        self.assertIn("response_mode=silent", readme)
        self.assertIn("maintenance", readme)
        self.assertIn("install-codex", codex_doc)
        self.assertIn("Marketplace", codex_doc)
        self.assertIn("Heartbeat template", codex_doc)
        self.assertIn("compatibility alias", codex_doc)
        self.assertIn("runtime readiness", codex_doc)
        self.assertIn("response_mode=silent", codex_doc)

    def test_context7_manifest_references_existing_docs(self):
        manifest = json.loads(Path("context7.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["project"], "Repository Experience Layer")
        self.assertIn("README.md", manifest["include"])
        self.assertIn("docs/**/*.md", manifest["include"])
        self.assertIn("llms.txt", manifest["include"])
        self.assertIn("explore-cache/", manifest["exclude"])
        self.assertIn("docs/roadmap.md", manifest["docs"])
        self.assertIn("docs/operational-playbook.md", manifest["docs"])
        self.assertIn("docs/release-checklist.md", manifest["docs"])
        self.assertIn("docs/rc-evidence-artifact.md", manifest["docs"])
        self.assertIn("docs/release-notes-template.md", manifest["docs"])
        self.assertIn("docs/known-issues-policy.md", manifest["docs"])
        self.assertTrue(any("llms.txt" in rule for rule in manifest["rules"]))

        for doc_path in manifest["docs"]:
            self.assertTrue(Path(doc_path).exists(), doc_path)

        llms_text = Path("llms.txt").read_text(encoding="utf-8")
        self.assertIn("./README.md", llms_text)
        self.assertIn("./docs/index.md", llms_text)
        self.assertIn("./docs/agent-usage.md", llms_text)
        self.assertIn("./docs/roadmap.md", llms_text)
        self.assertIn("./docs/operational-playbook.md", llms_text)
        self.assertIn("./docs/release-checklist.md", llms_text)
        self.assertIn("./docs/rc-evidence-artifact.md", llms_text)
        self.assertIn("./docs/release-notes-template.md", llms_text)
        self.assertIn("./docs/known-issues-policy.md", llms_text)

    def test_docs_check_cli_text_and_json(self):
        repo_root = Path(__file__).resolve().parent.parent
        text_result = subprocess.run(
            ["python3", "-m", "explore_cache.cli", "docs", "check", "--project", str(repo_root), "--format", "text"],
            check=True,
            capture_output=True,
            text=True,
            cwd=repo_root,
        )
        self.assertIn("Repository Experience Layer docs check", text_result.stdout)
        self.assertIn("status: ok", text_result.stdout)

        json_result = subprocess.run(
            ["python3", "-m", "explore_cache.cli", "docs", "check", "--project", str(repo_root), "--format", "json"],
            check=True,
            capture_output=True,
            text=True,
            cwd=repo_root,
        )
        payload = json.loads(json_result.stdout)
        self.assertTrue(payload["ok"])
        self.assertTrue(any(check["name"] == "context7-docs" for check in payload["checks"]))
        self.assertTrue(any(check["name"] == "release-gate-single-source" for check in payload["checks"]))
        self.assertTrue(any(check["name"] == "llms-required-refs" for check in payload["checks"]))

    def test_docs_check_cli_reports_missing_entrypoint_and_manifest_ref(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "docs").mkdir()
            (root / "README.md").write_text(
                "install-codex explore-workflow explore_workflow lookup_mode=auto response_mode=silent\n",
                encoding="utf-8",
            )
            (root / "docs" / "install-codex.md").write_text(
                "install-codex explore-workflow explore_workflow lookup_mode=auto response_mode=silent\n",
                encoding="utf-8",
            )
            (root / "docs" / "agent-usage.md").write_text(
                "Claude Code Codex Desktop Codex CLI Cursor Windsurf Copilot Cline Roo Code\n",
                encoding="utf-8",
            )
            (root / "context7.json").write_text(
                json.dumps({"docs": ["README.md", "docs/missing.md"]}),
                encoding="utf-8",
            )

            result = subprocess.run(
                ["python3", "-m", "explore_cache.cli", "docs", "check", "--project", str(root), "--format", "json"],
                check=False,
                capture_output=True,
                text=True,
                cwd=Path(__file__).resolve().parent.parent,
            )
            self.assertEqual(result.returncode, 1)
            payload = json.loads(result.stdout)
            self.assertFalse(payload["ok"])
            self.assertTrue(any("llms.txt is missing" in item for item in payload["errors"]))
            self.assertTrue(any("docs/missing.md" in item for item in payload["errors"]))

    def test_codex_config_generation_writes_skill(self):
        with tempfile.TemporaryDirectory() as tmp_project:
            project = Path(tmp_project)
            lines = generate_config("codex", str(project), global_mode=False)
            skill_path = project / ".codex" / "skills" / "explore-cache" / "SKILL.md"
            self.assertTrue(skill_path.exists())
            skill_text = skill_path.read_text(encoding="utf-8")
            self.assertIn("name: explore-cache", skill_text)
            self.assertIn("explore_workflow", skill_text)
            self.assertTrue(any("SKILL.md" in line for line in lines))

    def test_codex_plugin_generation(self):
        with tempfile.TemporaryDirectory() as tmp_project:
            project = Path(tmp_project)
            lines = generate_config("codex-plugin", str(project), global_mode=False)
            plugin_path = project / "plugins" / "explore-cache"
            manifest_path = plugin_path / ".codex-plugin" / "plugin.json"
            skill_path = plugin_path / "skills" / "explore-cache" / "SKILL.md"
            mcp_path = plugin_path / ".mcp.json"
            self.assertTrue(manifest_path.exists())
            self.assertTrue(skill_path.exists())
            self.assertTrue(mcp_path.exists())
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            self.assertEqual(manifest["name"], "explore-cache")
            self.assertEqual(manifest["skills"], "./skills/")
            self.assertEqual(manifest["mcpServers"], "./.mcp.json")
            self.assertTrue(any("Codex plugin bundle" in line for line in lines))

    def test_codex_plugin_generation_with_marketplace(self):
        with tempfile.TemporaryDirectory() as tmp_project:
            project = Path(tmp_project)
            lines = generate_config("codex-plugin", str(project), marketplace=True)
            marketplace_path = project / ".agents" / "plugins" / "marketplace.json"
            payload = json.loads(marketplace_path.read_text(encoding="utf-8"))
            entries = [item for item in payload["plugins"] if item["name"] == "explore-cache"]
            self.assertEqual(len(entries), 1)
            self.assertEqual(entries[0]["source"]["path"], "./plugins/explore-cache")
            self.assertTrue(any("marketplace.json" in line for line in lines))

    def test_codex_marketplace_generation_merges_existing_entries(self):
        with tempfile.TemporaryDirectory() as tmp_project:
            project = Path(tmp_project)
            marketplace_path = project / ".agents" / "plugins" / "marketplace.json"
            marketplace_path.parent.mkdir(parents=True)
            marketplace_path.write_text(
                json.dumps(
                    {
                        "name": "local",
                        "interface": {"displayName": "Local"},
                        "plugins": [
                            {
                                "name": "other-plugin",
                                "source": {"source": "local", "path": "./plugins/other-plugin"},
                                "policy": {"installation": "AVAILABLE", "authentication": "ON_INSTALL"},
                                "category": "Productivity",
                            }
                        ],
                    },
                    indent=2,
                )
                + "\n",
                encoding="utf-8",
            )
            generate_config("codex-plugin", str(project), marketplace=True)
            payload = json.loads(marketplace_path.read_text(encoding="utf-8"))
            self.assertEqual([item["name"] for item in payload["plugins"]], ["other-plugin", "explore-cache"])
            self.assertEqual(payload["interface"]["displayName"], "Local")

    def test_codex_marketplace_generation_is_idempotent(self):
        with tempfile.TemporaryDirectory() as tmp_project:
            project = Path(tmp_project)
            generate_config("codex-plugin", str(project), marketplace=True)
            generate_config("codex-plugin", str(project), marketplace=True)
            payload = json.loads((project / ".agents" / "plugins" / "marketplace.json").read_text(encoding="utf-8"))
            entries = [item for item in payload["plugins"] if item["name"] == "explore-cache"]
            self.assertEqual(len(entries), 1)

    def test_codex_doctor_fix_generates_project_skill(self):
        with tempfile.TemporaryDirectory() as tmp_project:
            project = Path(tmp_project)
            lines = fix_codex(str(project), plugin=False)
            skill_path = project / ".codex" / "skills" / "explore-cache" / "SKILL.md"
            self.assertTrue(skill_path.exists())
            self.assertFalse((project / "plugins" / "explore-cache").exists())
            self.assertTrue(any("global MCP config is not modified" in line for line in lines))

    def test_codex_doctor_fix_with_plugin_generates_plugin(self):
        with tempfile.TemporaryDirectory() as tmp_project:
            project = Path(tmp_project)
            fix_codex(str(project), plugin=True)
            self.assertTrue((project / ".codex" / "skills" / "explore-cache" / "SKILL.md").exists())
            self.assertTrue((project / "plugins" / "explore-cache" / ".codex-plugin" / "plugin.json").exists())

    def test_codex_doctor_fix_with_marketplace_and_heartbeat_is_project_local(self):
        with tempfile.TemporaryDirectory() as tmp_home, tempfile.TemporaryDirectory() as tmp_project:
            home = Path(tmp_home)
            project = Path(tmp_project)
            with patch("pathlib.Path.home", return_value=home):
                lines = fix_codex(str(project), marketplace=True, heartbeat_template=True)
            self.assertTrue((project / ".agents" / "plugins" / "marketplace.json").exists())
            self.assertTrue((project / ".codex" / "repo-experience-layer-heartbeat.md").exists())
            self.assertFalse((home / ".codex" / "config.toml").exists())
            self.assertTrue(any("global MCP config is not modified" in line for line in lines))

    def test_install_codex_plugin_generates_skill_plugin_and_report(self):
        with tempfile.TemporaryDirectory() as tmp_project:
            project = Path(tmp_project)
            output = install_codex(str(project), global_mode=False, plugin=True)
            self.assertTrue((project / ".codex" / "skills" / "explore-cache" / "SKILL.md").exists())
            self.assertTrue((project / "plugins" / "explore-cache" / ".codex-plugin" / "plugin.json").exists())
            self.assertIn("Doctor Summary", output)
            self.assertIn("Marketplace:", output)
            self.assertIn("Heartbeat Template:", output)
            self.assertIn("skipped; pass --global", output)

    def test_install_codex_global_writes_codex_config(self):
        with tempfile.TemporaryDirectory() as tmp_home, tempfile.TemporaryDirectory() as tmp_project:
            home = Path(tmp_home)
            project = Path(tmp_project)
            with patch("pathlib.Path.home", return_value=home):
                output = install_codex(str(project), global_mode=True, plugin=False)
            config_path = home / ".codex" / "config.toml"
            self.assertTrue(config_path.exists())
            self.assertIn("explore-cache-mcp", config_path.read_text(encoding="utf-8"))
            self.assertIn("Global MCP config", output)

    def test_codex_heartbeat_template_text_and_json_are_stable(self):
        with tempfile.TemporaryDirectory() as tmp_project:
            text_output = codex_heartbeat_template(tmp_project, "text")
            json_output = json.loads(codex_heartbeat_template(tmp_project, "json"))
            self.assertIn("Repository Experience Layer Codex Heartbeat Template", text_output)
            self.assertIn("wrap_up", text_output)
            self.assertIn("auto_end=true", text_output)
            self.assertIn("response_mode=silent", text_output)
            self.assertIn("thread", text_output)
            self.assertEqual(json_output["name"], "Repository Experience Layer silent wrap-up")
            self.assertIn("wrap_up", json_output["prompt"])
            self.assertIn("auto_end=true", json_output["prompt"])
            self.assertIn("lookup_mode=auto", json_output["prompt"])
            self.assertIn("response_mode=silent", json_output["prompt"])

    def test_install_codex_heartbeat_template_writes_project_file(self):
        with tempfile.TemporaryDirectory() as tmp_project:
            project = Path(tmp_project)
            output = install_codex(str(project), heartbeat_template=True)
            heartbeat_path = project / ".codex" / "repo-experience-layer-heartbeat.md"
            self.assertTrue(heartbeat_path.exists())
            heartbeat_text = heartbeat_path.read_text(encoding="utf-8")
            self.assertIn("wrap_up", heartbeat_text)
            self.assertIn("auto_end=true", heartbeat_text)
            self.assertIn("Heartbeat Template", output)

    def test_install_codex_full_bundle_satisfies_doctor_asset_checks(self):
        with tempfile.TemporaryDirectory() as tmp_home, tempfile.TemporaryDirectory() as tmp_project:
            home = Path(tmp_home)
            project = Path(tmp_project)
            runtime_checks = {
                "command_path": {"status": "ok", "command": "explore-cache-mcp", "path": "/bin/explore-cache-mcp"},
                "stdio_handshake": {"status": "ok", "command": "explore-cache-mcp --project <project>", "tool_count": 12},
            }
            with patch("pathlib.Path.home", return_value=home):
                output = install_codex(
                    str(project),
                    global_mode=True,
                    plugin=True,
                    marketplace=True,
                    heartbeat_template=True,
                )
            self.assertIn("Project Skill:", output)
            self.assertIn("Repo Plugin:", output)
            self.assertIn("Marketplace:", output)
            self.assertIn("Heartbeat Template:", output)

            with patch("pathlib.Path.home", return_value=home), patch("explore_cache.config._codex_runtime_checks", return_value=runtime_checks):
                payload = doctor_codex(str(project))

            self.assertEqual(payload["checks"]["mcp_server"]["status"], "ok")
            self.assertEqual(payload["checks"]["project_skill"]["status"], "ok")
            self.assertEqual(payload["checks"]["repo_plugin"]["status"], "ok")
            self.assertEqual(payload["checks"]["marketplace"]["status"], "ok")
            self.assertEqual(payload["checks"]["heartbeat_template"]["status"], "ok")
            action_ids = {item["id"] for item in payload["actions"]}
            self.assertNotIn("install_project_skill", action_ids)
            self.assertNotIn("install_plugin", action_ids)
            self.assertNotIn("install_marketplace", action_ids)
            self.assertNotIn("install_heartbeat_template", action_ids)

    def test_codex_doctor_reports_skill_plugin_and_approval(self):
        with tempfile.TemporaryDirectory() as tmp_home, tempfile.TemporaryDirectory() as tmp_project:
            home = Path(tmp_home)
            project = Path(tmp_project)
            config_dir = home / ".codex"
            config_dir.mkdir(parents=True, exist_ok=True)
            (config_dir / "config.toml").write_text(
                '\n'.join([
                    '[mcp_servers.explore-cache]',
                    'command = "explore-cache-mcp"',
                    'args = ["--project", "${workspaceFolder}"]',
                    '',
                    '[mcp_servers.explore-cache.tools.explore-workflow]',
                    'approval_mode = "approve"',
                ]),
                encoding="utf-8",
            )
            generate_config("codex", str(project), global_mode=False)

            with patch("pathlib.Path.home", return_value=home):
                payload = doctor_codex(str(project))

            self.assertEqual(payload["checks"]["mcp_server"]["status"], "ok")
            self.assertEqual(payload["checks"]["approval_friction"]["status"], "warning")
            self.assertEqual(payload["checks"]["project_skill"]["status"], "ok")
            self.assertEqual(payload["checks"]["repo_plugin"]["status"], "warning")
            self.assertIn("metrics", payload)
            self.assertIn("integration_score", payload["metrics"])
            self.assertIn("wrap_up_rate", payload["metrics"])
            self.assertIn("write_rate", payload["metrics"])
            self.assertIn("workflow_adoption_rate", payload["metrics"])
            self.assertIn("marketplace_ready", payload["metrics"])
            self.assertIn("heartbeat_template_ready", payload["metrics"])
            self.assertIn("approval_locations_count", payload["metrics"])
            self.assertIn("runtime_ready", payload["metrics"])
            self.assertIn("severity", payload)
            self.assertIn(payload["severity"]["highest"], {"warning", "advisory", "ok"})
            self.assertFalse(payload["severity"]["release_blocking"])
            rendered = format_doctor(payload, "text")
            self.assertIn("Integration score", rendered)
            self.assertIn("Severity:", rendered)
            self.assertIn("Runtime:", rendered)
            self.assertIn("approval_friction", rendered)
            self.assertIn("Diagnostics:", rendered)
            self.assertIn("Action plan:", rendered)

    def test_codex_doctor_explains_low_adoption_and_wrap_up_gap(self):
        with tempfile.TemporaryDirectory() as tmp_home, tempfile.TemporaryDirectory() as tmp_project:
            home = Path(tmp_home)
            project = Path(tmp_project)
            config_dir = home / ".codex"
            config_dir.mkdir(parents=True, exist_ok=True)
            (config_dir / "config.toml").write_text(
                '[mcp_servers.explore-cache]\ncommand = "explore-cache-mcp"\n',
                encoding="utf-8",
            )
            sessions_dir = project / "explore-cache" / "sessions"
            sessions_dir.mkdir(parents=True)
            (sessions_dir / "active.json").write_text(
                json.dumps(
                    {
                        "session_id": "active",
                        "status": "active",
                        "source": "manual",
                        "files": [],
                        "events": [],
                    }
                ),
                encoding="utf-8",
            )
            (sessions_dir / "ended.json").write_text(
                json.dumps(
                    {
                        "session_id": "ended",
                        "status": "ended",
                        "source": "manual",
                        "files": [],
                        "events": [],
                        "write_result": {"decision": "skipped"},
                    }
                ),
                encoding="utf-8",
            )
            runtime_checks = {
                "command_path": {"status": "ok", "command": "explore-cache-mcp", "path": "/bin/explore-cache-mcp"},
                "stdio_handshake": {"status": "ok", "command": "explore-cache-mcp --project <project>", "tool_count": 12},
            }

            with patch("pathlib.Path.home", return_value=home), patch("explore_cache.config._codex_runtime_checks", return_value=runtime_checks):
                payload = doctor_codex(str(project))

            diagnostics = {item["area"]: item for item in payload["diagnostics"]}
            self.assertEqual(diagnostics["workflow_adoption"]["reason"], "workflow_adoption_low")
            self.assertEqual(diagnostics["wrap_up"]["reason"], "wrap_up_missing_or_inconsistent")
            self.assertEqual(diagnostics["workflow_adoption"]["severity"], "warning")
            action_ids = {item["id"] for item in payload["actions"]}
            self.assertIn("install_project_skill", action_ids)
            self.assertIn("install_heartbeat_template", action_ids)
            self.assertIn("verify_workflow_smoke", action_ids)
            rendered = format_doctor(payload, "text")
            self.assertIn("workflow_adoption_low", rendered)
            self.assertIn("wrap_up_missing_or_inconsistent", rendered)
            self.assertIn("verify_workflow_smoke", rendered)

    def test_codex_doctor_classifies_runtime_failure_as_blocking(self):
        with tempfile.TemporaryDirectory() as tmp_home, tempfile.TemporaryDirectory() as tmp_project:
            home = Path(tmp_home)
            project = Path(tmp_project)
            runtime_checks = {
                "command_path": {"status": "missing", "command": "explore-cache-mcp", "path": None},
                "stdio_handshake": {"status": "missing", "command": "explore-cache-mcp --project <project>", "reason": "command_not_found"},
            }

            with patch("pathlib.Path.home", return_value=home), patch("explore_cache.config._codex_runtime_checks", return_value=runtime_checks):
                payload = doctor_codex(str(project))

            self.assertTrue(payload["severity"]["release_blocking"])
            self.assertEqual(payload["severity"]["highest"], "blocking")
            self.assertEqual(payload["severity"]["counts"]["blocking"], 1)
            diagnostics = {item["area"]: item for item in payload["diagnostics"]}
            self.assertEqual(diagnostics["runtime"]["severity"], "blocking")
            rendered = format_doctor(payload, "text")
            self.assertIn("release_blocking: True", rendered)
            self.assertIn("runtime: missing [blocking]", rendered)

    def test_codex_doctor_warns_about_stale_desktop_thread_session(self):
        with tempfile.TemporaryDirectory() as tmp_home, tempfile.TemporaryDirectory() as tmp_project:
            home = Path(tmp_home)
            project = Path(tmp_project)
            config_dir = home / ".codex"
            config_dir.mkdir(parents=True, exist_ok=True)
            (config_dir / "config.toml").write_text(
                '[mcp_servers.explore-cache]\ncommand = "explore-cache-mcp"\n',
                encoding="utf-8",
            )
            sessions_dir = project / "explore-cache" / "sessions"
            sessions_dir.mkdir(parents=True)
            old_time = "2000-01-01T00:00:00+00:00"
            (sessions_dir / "desktop-active.json").write_text(
                json.dumps(
                    {
                        "session_id": "desktop-active",
                        "status": "active",
                        "source": "auto",
                        "created_at": old_time,
                        "updated_at": old_time,
                        "files": [],
                        "events": [
                            {
                                "type": "workflow_lifecycle",
                                "ts": old_time,
                                "payload": {
                                    "lifecycle_phase": "task_start",
                                    "auto_end": False,
                                    "thread_id": "desktop-thread",
                                    "thread_binding": {"state": "created", "thread_id": "desktop-thread", "session_id": "desktop-active"},
                                },
                            }
                        ],
                        "metadata": {"thread_id": "desktop-thread"},
                    }
                ),
                encoding="utf-8",
            )
            runtime_checks = {
                "command_path": {"status": "ok", "command": "explore-cache-mcp", "path": "/bin/explore-cache-mcp"},
                "stdio_handshake": {"status": "ok", "command": "explore-cache-mcp --project <project>", "tool_count": 12},
            }

            with patch("pathlib.Path.home", return_value=home), patch("explore_cache.config._codex_runtime_checks", return_value=runtime_checks):
                payload = doctor_codex(str(project))

            self.assertEqual(payload["metrics"]["thread_bound_sessions"], 1)
            self.assertEqual(payload["metrics"]["stale_thread_bound_active"], 1)
            self.assertEqual(payload["metrics"]["desktop_health_judgment"], "attention")
            diagnostics = {item["area"]: item for item in payload["diagnostics"]}
            self.assertEqual(diagnostics["desktop_lifecycle"]["reason"], "desktop_stale_thread_sessions")
            action_ids = {item["id"] for item in payload["actions"]}
            self.assertIn("verify_desktop_lifecycle", action_ids)
            rendered = format_doctor(payload, "text")
            self.assertIn("desktop_stale_thread_sessions", rendered)
            self.assertIn("verify_desktop_lifecycle", rendered)

    def test_codex_doctor_runtime_ready_without_global_config_recommendation(self):
        with tempfile.TemporaryDirectory() as tmp_home, tempfile.TemporaryDirectory() as tmp_project:
            home = Path(tmp_home)
            project = Path(tmp_project)
            config_dir = home / ".codex"
            config_dir.mkdir(parents=True, exist_ok=True)
            (config_dir / "config.toml").write_text('model = "gpt-5"\n', encoding="utf-8")
            runtime_checks = {
                "command_path": {"status": "ok", "command": "explore-cache-mcp", "path": "/bin/explore-cache-mcp"},
                "stdio_handshake": {"status": "ok", "command": "explore-cache-mcp --project <project>", "tool_count": 12},
            }

            with patch("pathlib.Path.home", return_value=home), patch("explore_cache.config._codex_runtime_checks", return_value=runtime_checks):
                payload = doctor_codex(str(project))

            self.assertEqual(payload["checks"]["mcp_server"]["status"], "missing")
            self.assertTrue(payload["metrics"]["runtime_ready"])
            joined = "\n".join(payload["recommendations"])
            self.assertIn("Runtime MCP is available now", joined)
            self.assertNotIn("to install the MCP server.", joined)

    def test_codex_doctor_reports_global_and_project_approval_locations(self):
        with tempfile.TemporaryDirectory() as tmp_home, tempfile.TemporaryDirectory() as tmp_project:
            home = Path(tmp_home)
            project = Path(tmp_project)
            global_config = home / ".codex" / "config.toml"
            project_config = project / ".codex" / "config.toml"
            global_config.parent.mkdir(parents=True)
            project_config.parent.mkdir(parents=True)
            global_config.write_text(
                '[mcp_servers.explore-cache]\ncommand = "explore-cache-mcp"\n\n[mcp_servers.explore-cache.tools.explore-workflow]\napproval_mode = "approve"\n',
                encoding="utf-8",
            )
            project_config.write_text(
                '[mcp_servers.explore-cache.tools.explore_workflow]\napproval_mode = "approve"\n',
                encoding="utf-8",
            )

            with patch("pathlib.Path.home", return_value=home):
                payload = doctor_codex(str(project))

            locations = payload["checks"]["approval_friction"]["locations"]
            paths = {location["path"] for location in locations}
            self.assertIn(str(global_config), paths)
            self.assertIn(str(project_config.resolve()), paths)
            self.assertTrue(all("line" in location and "text" in location for location in locations))
            rendered = format_doctor(payload, "text")
            self.assertIn(f"{global_config}:5", rendered)
            self.assertIn(f"{project_config.resolve()}:2", rendered)

    def test_codex_config_generation_preserves_numeric_settings(self):
        with tempfile.TemporaryDirectory() as tmp_home:
            home = Path(tmp_home)
            config_dir = home / ".codex"
            config_dir.mkdir(parents=True, exist_ok=True)
            config_path = config_dir / "config.toml"
            config_path.write_text(
                '\n'.join(
                    [
                        'model = "gpt-5.5"',
                        "",
                        "[mcp_servers.node_repl]",
                        'type = "stdio"',
                        'command = "/Applications/Codex.app/Contents/Resources/node_repl"',
                        "startup_timeout_sec = 120",
                        "",
                    ]
                ),
                encoding="utf-8",
            )

            with patch("pathlib.Path.home", return_value=home):
                generate_global_config("codex")

            config_text = config_path.read_text(encoding="utf-8")
            self.assertIn('model = "gpt-5.5"', config_text)
            self.assertIn("startup_timeout_sec = 120", config_text)
            self.assertIn("[mcp_servers.explore-cache]", config_text)

    def test_codex_config_generation_quotes_complex_table_keys(self):
        with tempfile.TemporaryDirectory() as tmp_home:
            home = Path(tmp_home)
            config_dir = home / ".codex"
            config_dir.mkdir(parents=True, exist_ok=True)
            config_path = config_dir / "config.toml"
            config_path.write_text(
                '\n'.join(
                    [
                        '[projects."/Users/example/workspace"]',
                        'trust_level = "trusted"',
                        "",
                        '[plugins."github@claude-plugins-official"]',
                        "enabled = true",
                        "",
                    ]
                ),
                encoding="utf-8",
            )

            with patch("pathlib.Path.home", return_value=home):
                generate_global_config("codex")

            config_text = config_path.read_text(encoding="utf-8")
            self.assertIn('[projects."/Users/example/workspace"]', config_text)
            self.assertIn('[plugins."github@claude-plugins-official"]', config_text)
            self.assertIn("[mcp_servers.explore-cache]", config_text)

    def test_claude_code_config_includes_hooks(self):
        with tempfile.TemporaryDirectory() as tmp_home, tempfile.TemporaryDirectory() as tmp_project:
            home = Path(tmp_home)
            project = Path(tmp_project)

            with patch("pathlib.Path.home", return_value=home):
                lines = generate_config("claude-code", str(project), global_mode=False)
                self.assertTrue(any(".claude/settings.json" in line for line in lines))
                settings_path = project / ".claude" / "settings.json"
                self.assertTrue(settings_path.exists())
                payload = json.loads(settings_path.read_text(encoding="utf-8"))
                self.assertIn("hooks", payload)
                self.assertIn("SessionStart", payload["hooks"])
                self.assertIn("UserPromptSubmit", payload["hooks"])
                self.assertIn("Stop", payload["hooks"])
                self.assertIn("SessionEnd", payload["hooks"])
                self.assertIn("PreToolUse", payload["hooks"])
                self.assertEqual(payload["hooks"]["PreToolUse"][0]["matcher"], "write")

    def test_claude_hook_reminder_state_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            transcript = root / "transcript.jsonl"
            transcript.write_text(
                "\n".join(
                    [
                        json.dumps({"tool_name": "Read", "tool_input": {"path": "src/a.py"}}),
                        json.dumps({"tool_name": "Read", "tool_input": {"path": "src/b.py"}}),
                        json.dumps({"tool_name": "Read", "tool_input": {"path": "src/c.py"}}),
                    ]
                )
                + "\n",
                encoding="utf-8",
            )

            from explore_cache.claude_hooks import _should_remind

            should_remind, evidence = _should_remind(transcript)
            self.assertTrue(should_remind)
            self.assertEqual(evidence["read_count"], 3)

    def test_claude_hook_auto_writes_from_transcript_reads(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            subprocess.run(["git", "init"], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.name", "Test"], cwd=root, check=True, capture_output=True)
            (root / "src").mkdir()
            for name in ("a.py", "b.py", "c.py"):
                (root / "src" / name).write_text(f"# {name}\n" + ("x = True\n" * 50), encoding="utf-8")
            subprocess.run(["git", "add", "."], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "commit", "-m", "init"], cwd=root, check=True, capture_output=True)

            transcript = root / "transcript.jsonl"
            transcript.write_text(
                "\n".join(
                    [
                        json.dumps({"tool_name": "Read", "tool_input": {"file": "src/a.py"}}),
                        json.dumps({"tool_name": "Read", "tool_input": {"file": "src/b.py"}}),
                        json.dumps({"tool_name": "Read", "tool_input": {"file": "src/c.py"}}),
                    ]
                )
                + "\n",
                encoding="utf-8",
            )

            from explore_cache.claude_hooks import _auto_write_from_transcript

            result = _auto_write_from_transcript(root, transcript)
            self.assertIn(result["decision"], {"written", "updated"})
            self.assertEqual(result["source"], "claude-hook")
            self.assertEqual(result["files"], ["src/a.py", "src/b.py", "src/c.py"])
            self.assertEqual(result["metadata"]["capture_mode"], "transcript")
            self.assertEqual(result["quality_rank"], "hook-derived")

            cache = RepoExperienceLayer(str(root))
            payload = json.loads(cache.lookup("transcript exploration", output_format="json", inject_policy="include_stale"))
            self.assertEqual(len(payload["results"]), 1)
            self.assertEqual(payload["results"][0]["files"], ["src/a.py", "src/b.py", "src/c.py"])

            stats = json.loads(cache.stats("json"))
            self.assertEqual(stats["auto_captured_chunks"], 1)
            self.assertEqual(stats["source_counts"]["claude-hook"], 1)

    def test_claude_hook_extracts_paths_from_commands(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            subprocess.run(["git", "init"], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.name", "Test"], cwd=root, check=True, capture_output=True)
            (root / "src").mkdir()
            for name in ("a.py", "b.py", "c.py"):
                (root / "src" / name).write_text(f"{name} = True\n", encoding="utf-8")
            subprocess.run(["git", "add", "."], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "commit", "-m", "init"], cwd=root, check=True, capture_output=True)

            transcript = root / "transcript.jsonl"
            transcript.write_text(
                "\n".join(
                    [
                        json.dumps({"tool_name": "shell", "command": "rg -n 'hello' src/a.py src/b.py"}),
                        json.dumps({"tool_name": "apply_patch", "patch": "*** Update File: src/c.py\n"}),
                        json.dumps({"tool_name": "command", "message": "git diff -- src/a.py"}),
                        json.dumps({"tool_name": "shell", "command": "cat <private>src/private.py</private>"}),
                    ]
                )
                + "\n",
                encoding="utf-8",
            )

            from explore_cache.claude_hooks import _extract_signals

            files, has_cache_write = _extract_signals(transcript)
            self.assertFalse(has_cache_write)
            self.assertTrue({"src/a.py", "src/b.py", "src/c.py"}.issubset(files))
            self.assertNotIn("src/private.py", files)

    def test_collect_files_from_events_parses_command_text(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            subprocess.run(["git", "init"], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.name", "Test"], cwd=root, check=True, capture_output=True)
            (root / "src").mkdir()
            (root / "docs").mkdir()
            (root / "src" / "alpha.py").write_text("alpha = 1\n", encoding="utf-8")
            (root / "src" / "beta.py").write_text("beta = 1\n", encoding="utf-8")
            (root / "src" / "gamma.py").write_text("gamma = 1\n", encoding="utf-8")
            subprocess.run(["git", "add", "."], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "commit", "-m", "init"], cwd=root, check=True, capture_output=True)

            cache = RepoExperienceLayer(str(root))
            events = [
                {"type": "shell", "payload": {"command": "sed -n '1,20p' src/alpha.py"}},
                {"type": "apply_patch", "payload": {"patch": "*** Update File: src/beta.py\n"}},
                {"type": "diff", "payload": {"text": "git diff -- src/gamma.py"}},
                {"type": "read_file", "payload": {"message": "inspect `src/alpha.py` and `src/beta.py`"}},
            ]
            files = cache._collect_files_from_events(events)
            self.assertTrue({"src/alpha.py", "src/beta.py", "src/gamma.py"}.issubset(set(files)))

    def test_claude_hook_skips_shallow_two_file_scan(self):
        """Two tiny code files in one directory should skip (low token count)."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            subprocess.run(["git", "init"], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.name", "Test"], cwd=root, check=True, capture_output=True)
            (root / "src").mkdir()
            (root / "src" / "a.py").write_text("A = 1\n", encoding="utf-8")
            (root / "src" / "b.py").write_text("B = 1\n", encoding="utf-8")
            subprocess.run(["git", "add", "."], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "commit", "-m", "init"], cwd=root, check=True, capture_output=True)

            transcript = root / "transcript.jsonl"
            transcript.write_text(
                "\n".join(
                    [
                        json.dumps({"tool_name": "Read", "tool_input": {"file": "src/a.py"}}),
                        json.dumps({"tool_name": "Read", "tool_input": {"file": "src/b.py"}}),
                    ]
                )
                + "\n",
                encoding="utf-8",
            )

            from explore_cache.claude_hooks import _auto_write_from_transcript

            result = _auto_write_from_transcript(root, transcript)
            self.assertEqual(result["decision"], "skipped")
            self.assertIn(result["reason"], {"insufficient_code_reads", "low_information"})

    def test_ingest_exploration_events_auto_writes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            subprocess.run(["git", "init"], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.name", "Test"], cwd=root, check=True, capture_output=True)
            (root / "src").mkdir()
            (root / "config").mkdir()
            (root / "src" / "a.py").write_text("A = 1\n", encoding="utf-8")
            (root / "src" / "b.py").write_text("B = 1\n", encoding="utf-8")
            (root / "config" / "app.json").write_text("{\"ok\": true}\n", encoding="utf-8")
            subprocess.run(["git", "add", "."], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "commit", "-m", "init"], cwd=root, check=True, capture_output=True)

            cache = RepoExperienceLayer(str(root))
            result = cache.ingest_exploration_events(
                task="inspect runtime layout",
                events=[
                    {"type": "task_start", "payload": {"task": "inspect runtime layout"}},
                    {"type": "search", "payload": {"query": "app config"}},
                    {"type": "read_file", "payload": {"path": "src/a.py"}},
                    {"type": "read_file", "payload": {"path": "src/b.py"}},
                    {"type": "read_file", "payload": {"path": "config/app.json"}},
                    {"type": "lookup", "payload": {"query": "runtime layout"}},
                    {"type": "task_end", "payload": {"done": True}},
                ],
                source="event-derived",
                metadata={"capture_mode": "events", "quality_rank": "event-derived"},
            )
            self.assertIn(result["write_decision"]["decision"], {"written", "updated"})
            self.assertEqual(result["write_decision"]["quality_rank"], "event-derived")
            session_summary = result["summary_payload"]
            self.assertEqual(session_summary["source"], "event-derived")
            self.assertEqual(session_summary["metadata"]["capture_mode"], "events")

            report = json.loads(cache.report("json"))
            self.assertEqual(report["auto_captured_chunks"], 1)
            self.assertEqual(report["quality_counts"]["event-derived"], 1)

    def test_debug_auto_capture_reports_reason(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            subprocess.run(["git", "init"], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.name", "Test"], cwd=root, check=True, capture_output=True)
            (root / "src").mkdir()
            (root / "src" / "debug.py").write_text("value = 1\n", encoding="utf-8")
            subprocess.run(["git", "add", "."], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "commit", "-m", "init"], cwd=root, check=True, capture_output=True)

            cache = RepoExperienceLayer(str(root))
            result = cache.debug_auto_capture(
                events=[
                    {"type": "task_start", "payload": {"task": "debug"}},
                    {"type": "read_file", "payload": {"path": "src/debug.py"}},
                    {"type": "task_end", "payload": {"done": True}},
                ],
                source="event-derived",
                task="debug",
            )
            self.assertIn(result["decision"], {"skip", "write"})
            self.assertIn("total_tokens", result)
            self.assertIn("event_counts", result)

    def test_prefer_chunk_rewards_quality_rank(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            subprocess.run(["git", "init"], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.name", "Test"], cwd=root, check=True, capture_output=True)
            (root / "src").mkdir()
            (root / "src" / "winner.py").write_text("value = 1\n", encoding="utf-8")
            subprocess.run(["git", "add", "."], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "commit", "-m", "init"], cwd=root, check=True, capture_output=True)

            cache = RepoExperienceLayer(str(root))
            high = cache.write("winner", ["src/winner.py"], summary="High quality summary", tags=["winner"])
            low = cache.write("winner low", ["src/winner.py"], summary="Low summary", tags=["winner"])
            index = cache._load_index()
            index.chunks[high["id"]].metadata["quality_rank"] = "event-derived"
            index.chunks[low["id"]].metadata["quality_rank"] = "hook-derived"
            chosen = cache._prefer_chunk(index.chunks[high["id"]], index.chunks[low["id"]])
            self.assertEqual(chosen.id, high["id"])

    def test_claude_code_config_merges_existing_hooks(self):
        with tempfile.TemporaryDirectory() as tmp_home, tempfile.TemporaryDirectory() as tmp_project:
            home = Path(tmp_home)
            project = Path(tmp_project)
            settings_path = project / ".claude" / "settings.json"
            settings_path.parent.mkdir(parents=True, exist_ok=True)
            settings_path.write_text(
                json.dumps(
                    {
                        "enabledMcpjsonServers": ["existing"],
                        "hooks": {
                            "SessionStart": [
                                {
                                    "matcher": "existing-*",
                                    "hooks": [
                                        {
                                            "type": "command",
                                            "command": "existing-session-start",
                                        }
                                    ],
                                }
                            ],
                            "PreToolUse": [
                                {
                                    "matcher": "Write",
                                    "hooks": [
                                        {
                                            "type": "command",
                                            "command": "existing-write-hook",
                                        }
                                    ],
                                }
                            ],
                        },
                    },
                    indent=2,
                    ensure_ascii=False,
                )
                + "\n",
                encoding="utf-8",
            )

            with patch("pathlib.Path.home", return_value=home):
                generate_config("claude-code", str(project), global_mode=False)

            payload = json.loads(settings_path.read_text(encoding="utf-8"))
            self.assertIn("existing", payload["enabledMcpjsonServers"])
            self.assertIn("explore-cache", payload["enabledMcpjsonServers"])
            session_entries = payload["hooks"]["SessionStart"]
            self.assertEqual(len(session_entries), 2)
            self.assertIn("existing-session-start", json.dumps(session_entries))
            self.assertIn("python3 -m explore_cache.claude_hooks", json.dumps(session_entries))
            pretool_entries = payload["hooks"]["PreToolUse"]
            self.assertEqual(len(pretool_entries), 2)
            self.assertIn("existing-write-hook", json.dumps(pretool_entries))
            self.assertIn("python3 -m explore_cache.claude_hooks", json.dumps(pretool_entries))

    def test_mcp_server_rejects_invalid_requests(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            subprocess.run(["git", "init"], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.name", "Test"], cwd=root, check=True, capture_output=True)

            from explore_cache.mcp_server import RepoExperienceLayerMCPServer

            server = RepoExperienceLayerMCPServer(str(root))
            parse_error = server._handle_line("{")
            self.assertEqual(parse_error["error"]["code"], -32700)
            invalid = server._handle_line(json.dumps({"jsonrpc": "2.0", "method": "tools/list", "id": 1}))
            self.assertEqual(invalid["error"]["code"], -32600)

            server._handle({"jsonrpc": "2.0", "method": "initialize", "id": 0})
            bad_call = server._handle_line(
                json.dumps(
                    {
                        "jsonrpc": "2.0",
                        "method": "tools/call",
                        "id": 2,
                        "params": {"name": "write", "arguments": {"task": "x", "files": "not-a-list"}},
                    }
                )
            )
            self.assertEqual(bad_call["error"]["code"], -32602)
            bad_resource = server._handle_line(
                json.dumps(
                    {
                        "jsonrpc": "2.0",
                        "method": "resources/read",
                        "id": 3,
                        "params": {"uri": "bad://status"},
                    }
                )
            )
            self.assertEqual(bad_resource["error"]["code"], -32602)

    def test_verify_effect_returns_baseline_and_delta(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            subprocess.run(["git", "init"], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.name", "Test"], cwd=root, check=True, capture_output=True)
            (root / "src").mkdir()
            (root / "src" / "verify.py").write_text("value = 1\n", encoding="utf-8")
            (root / "README.md").write_text("verify repo\n", encoding="utf-8")
            subprocess.run(["git", "add", "."], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "commit", "-m", "init"], cwd=root, check=True, capture_output=True)

            cache = RepoExperienceLayer(str(root))
            cache.init()
            payload = json.loads(cache.verify_effect("full", output_format="json"))
            self.assertIn("baseline", payload)
            self.assertIn("after", payload)
            self.assertIn("delta", payload)
            self.assertIn("scenario_result", payload)
            self.assertIn("effectiveness", payload["delta"])

    def test_verify_effect_runs_big_update_9_benchmark_scenarios(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            subprocess.run(["git", "init"], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.name", "Test"], cwd=root, check=True, capture_output=True)
            (root / "src").mkdir()
            (root / "src" / "bench.py").write_text("def bench_entry():\n    return True\n", encoding="utf-8")
            (root / "README.md").write_text("benchmark repo\n", encoding="utf-8")
            subprocess.run(["git", "add", "."], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "commit", "-m", "init"], cwd=root, check=True, capture_output=True)

            cache = RepoExperienceLayer(str(root))
            cache.init()
            cache.graph_index(files=["src/bench.py"])
            cache.write(
                "bench warm cache",
                ["src/bench.py"],
                tags=["bench"],
                summary="bench_entry behavior lives in src/bench.py.",
            )

            for scenario in [
                "cold-start",
                "warm-cache",
                "stale-graph",
                "codex-desktop",
                "real-use-dogfood",
                "new-project-onboarding",
                "release-packaging",
            ]:
                payload = json.loads(cache.verify_effect(scenario, output_format="json"))
                self.assertEqual(payload["scenario"], scenario)
                self.assertIn("baseline", payload)
                self.assertIn("after", payload)
                self.assertIn("delta", payload)
                self.assertEqual(payload["scenario_result"]["scenario"], scenario)
                self.assertIn("effectiveness", payload["delta"])
            desktop = json.loads(cache.verify_effect("codex-desktop", output_format="json"))
            self.assertTrue(desktop["scenario_result"]["same_session"])
            dogfood = json.loads(cache.verify_effect("real-use-dogfood", output_format="json"))
            self.assertTrue(dogfood["scenario_result"]["lifecycle_ok"])
            self.assertTrue(dogfood["scenario_result"]["lookup_hit"])
            self.assertGreaterEqual(len(dogfood["scenario_result"]["observed_files"]), 2)
            onboarding = json.loads(cache.verify_effect("new-project-onboarding", output_format="json"))
            onboarding_result = onboarding["scenario_result"]
            self.assertTrue(onboarding_result["init_ok"])
            self.assertEqual(onboarding_result["wrap_status"], "ended")
            self.assertIn(onboarding_result["write_decision"], {"written", "updated"})
            self.assertGreaterEqual(onboarding_result["warm_lookup_hit"]["matched_chunks"], 1)
            self.assertTrue(onboarding_result["warm_same_session_closed"])
            self.assertGreaterEqual(onboarding_result["chunks"], 1)
            packaging = json.loads(cache.verify_effect("release-packaging", output_format="json"))
            packaging_result = packaging["scenario_result"]
            self.assertTrue(packaging_result["cli_help_ok"])
            self.assertTrue(packaging_result["mcp_entry_help_ok"])
            self.assertTrue(packaging_result["mcp_tools_ok"])
            self.assertTrue(packaging_result["required_tools_present"])
            self.assertGreaterEqual(packaging_result["tool_count"], 8)

    def test_verify_effect_clean_install_smoke(self):
        repo_root = Path(__file__).resolve().parent.parent
        cache = RepoExperienceLayer(str(repo_root))
        payload = json.loads(cache.verify_effect("clean-install", output_format="json"))
        result = payload["scenario_result"]
        self.assertEqual(result["scenario"], "clean-install")
        self.assertTrue(result["system_site_packages"])
        self.assertFalse(result["network_required"])
        self.assertTrue(result["install_ok"])
        self.assertTrue(result["cli_help_ok"])
        self.assertTrue(result["mcp_entry_help_ok"])
        self.assertTrue(result["mcp_tools_ok"])
        self.assertTrue(result["init_ok"])
        self.assertTrue(result["doctor_json_ok"])
        self.assertTrue(result["required_tools_present"])

    def test_verify_effect_rc_evidence_bundle(self):
        repo_root = Path(__file__).resolve().parent.parent
        cache = RepoExperienceLayer(str(repo_root))
        cache.init()
        payload = json.loads(cache.verify_effect("rc-evidence", output_format="json"))
        result = payload["scenario_result"]
        self.assertEqual(result["scenario"], "rc-evidence")
        self.assertTrue(result["ready_without_pytest"])
        self.assertFalse(result["pytest_gate"]["included"])
        self.assertTrue(result["checks"]["real_use_dogfood"])
        self.assertTrue(result["checks"]["new_project_onboarding"])
        self.assertTrue(result["checks"]["release_packaging"])
        self.assertTrue(result["checks"]["clean_install"])
        self.assertTrue(result["checks"]["docs_check"])
        self.assertTrue(result["checks"]["doctor_no_release_blockers"])
        self.assertIn("doctor_desktop_workflow", result["advisory"])
        self.assertIn("pytest -q", result["required_commands"])

    def test_subagent_session_parent_link(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            subprocess.run(["git", "init"], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.name", "Test"], cwd=root, check=True, capture_output=True)
            (root / "src").mkdir()
            (root / "src" / "sub.py").write_text("value = 1\n", encoding="utf-8")
            subprocess.run(["git", "add", "."], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "commit", "-m", "init"], cwd=root, check=True, capture_output=True)

            cache = RepoExperienceLayer(str(root))
            parent = cache.start_session("parent", agent_role="main")
            child = cache.start_session("child", agent_role="subagent", parent_session_id=parent.session_id, source="auto")
            result = cache.end_session(child.session_id, files=["src/sub.py"], summary="Child explored sub.py")
            self.assertEqual(result["agent_role"], "subagent")
            session_data = json.loads((root / "explore-cache" / "sessions" / f"{child.session_id}.json").read_text(encoding="utf-8"))
            self.assertEqual(session_data["parent_session_id"], parent.session_id)
            self.assertEqual(session_data["write_result"]["parent_session_id"], parent.session_id)


if __name__ == "__main__":
    unittest.main()
