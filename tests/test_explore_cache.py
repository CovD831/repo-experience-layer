import json
import subprocess
import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch

from explore_cache.core import ExploreCache
from explore_cache.git_utils import uncommitted_changes
from explore_cache.deepseek import DeepSeekClient


class ExploreCacheTests(unittest.TestCase):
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

            cache = ExploreCache(str(root))
            cache.init()
            write_result = cache.write(
                task="login flow",
                files=["src/auth.py"],
                tags=["auth", "login"],
                summary="Auth code lives in src/auth.py",
            )
            self.assertIn("id", write_result)
            (root / "src" / "auth.py").write_text("def login():\n    return False\n", encoding="utf-8")
            self.assertEqual(uncommitted_changes(str(root)), ["src/auth.py"])
            self.assertIn("dirty_files", cache.status())
            (root / "src" / "auth.py").write_text("def login():\n    return True\n", encoding="utf-8")

            lookup = cache.lookup("login auth", output_format="json")
            payload = json.loads(lookup)
            self.assertEqual(payload["results"][0]["id"], write_result["id"])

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
            self.assertEqual(payload["results"][0]["status"], "missing")

    def test_sensitive_paths_are_filtered(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            subprocess.run(["git", "init"], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.name", "Test"], cwd=root, check=True, capture_output=True)
            (root / ".env").write_text("SECRET=1", encoding="utf-8")
            subprocess.run(["git", "add", "."], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "commit", "-m", "init"], cwd=root, check=True, capture_output=True)

            cache = ExploreCache(str(root))
            cache.init()
            result = cache.write("secret task", [".env"], tags=["secret"], summary="token: abc123")
            self.assertEqual(result["reason"], "all_files_filtered")

    def test_summary_is_redacted_and_truncated(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "src").mkdir()
            (root / "src" / "app.py").write_text("print('ok')\n", encoding="utf-8")
            cache = ExploreCache(str(root))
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
            cache = ExploreCache(str(root))
            cache.init()
            report = json.loads(cache.report("json"))
            self.assertEqual(report["chunks"], 0)
            self.assertIsNone(report["benchmark"])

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

            cache = ExploreCache(str(root))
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

            cache = ExploreCache(str(root))
            parent = cache.start_session("parent", agent_role="main")
            child = cache.start_session("child", agent_role="subagent", parent_session_id=parent.session_id, source="auto")
            result = cache.end_session(child.session_id, files=["src/sub.py"], summary="Child explored sub.py")
            self.assertEqual(result["agent_role"], "subagent")
            session_data = json.loads((root / "explore-cache" / "sessions" / f"{child.session_id}.json").read_text(encoding="utf-8"))
            self.assertEqual(session_data["parent_session_id"], parent.session_id)
            self.assertEqual(session_data["write_result"]["parent_session_id"], parent.session_id)


if __name__ == "__main__":
    unittest.main()
