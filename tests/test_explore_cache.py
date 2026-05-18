import json
import subprocess
import tempfile
from pathlib import Path
import unittest

from explore_cache.core import ExploreCache
from explore_cache.git_utils import uncommitted_changes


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


if __name__ == "__main__":
    unittest.main()
