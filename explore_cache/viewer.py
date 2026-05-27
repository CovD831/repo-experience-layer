from __future__ import annotations

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import unquote, urlparse

from .core import ExploreCache
from .storage import SessionRecord, load_json


def viewer_payload(cache: ExploreCache, path: str) -> tuple[str, str, int]:
    parsed = urlparse(path)
    route = parsed.path.rstrip("/") or "/"
    if route == "/":
        return _html(_render_home(cache)), "text/html; charset=utf-8", 200
    if route == "/api/status":
        return cache.status(), "text/plain; charset=utf-8", 200
    if route == "/api/chunks":
        return _json(_chunk_list(cache)), "application/json; charset=utf-8", 200
    if route.startswith("/api/chunks/"):
        chunk_id = unquote(route.removeprefix("/api/chunks/"))
        payload = json.loads(cache.get_chunks([chunk_id], output_format="json"))
        status = 404 if payload["missing"] else 200
        return _json(payload), "application/json; charset=utf-8", status
    if route == "/api/sessions":
        return _json(_session_list(cache)), "application/json; charset=utf-8", 200
    if route.startswith("/api/sessions/"):
        session_id = unquote(route.removeprefix("/api/sessions/"))
        try:
            session = cache._load_session(session_id)
        except FileNotFoundError:
            return _json({"error": "not_found", "session_id": session_id}), "application/json; charset=utf-8", 404
        return _json(session.to_dict()), "application/json; charset=utf-8", 200
    if route == "/api/relations":
        return _json(cache.list_relations()), "application/json; charset=utf-8", 200
    return _json({"error": "not_found", "path": route}), "application/json; charset=utf-8", 404


def serve_viewer(project: str, host: str = "127.0.0.1", port: int = 37777) -> None:
    cache = ExploreCache(project)

    class ViewerHandler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802 - stdlib handler name
            body, content_type, status = viewer_payload(cache, self.path)
            data = body.encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, format: str, *args: Any) -> None:
            return

    server = ThreadingHTTPServer((host, port), ViewerHandler)
    try:
        print(f"Explore Cache viewer: http://{host}:{port}")
        server.serve_forever()
    finally:
        server.server_close()


def _chunk_list(cache: ExploreCache) -> list[dict[str, Any]]:
    index = cache._load_index()
    return [
        {
            "id": chunk.id,
            "path": chunk.path,
            "citation_uri": f"explore-cache://chunk/{chunk.id}",
            "freshness_status": cache._freshness_status(chunk),
            "files": chunk.files,
            "tags": chunk.tags,
            "summary": cache._chunk_summary(chunk),
            "created_at": chunk.created_at,
            "updated_at": chunk.updated_at,
        }
        for chunk in sorted(index.chunks.values(), key=lambda item: item.created_at or item.id)
    ]


def _session_list(cache: ExploreCache) -> list[dict[str, Any]]:
    sessions: list[dict[str, Any]] = []
    for path in sorted(cache.sessions_dir.glob("*.json")):
        try:
            session = SessionRecord.from_dict(load_json(path))
        except Exception:
            continue
        sessions.append(
            {
                "session_id": session.session_id,
                "task": session.task,
                "status": session.status,
                "files": session.files,
                "tags": session.tags,
                "created_at": session.created_at,
                "updated_at": session.updated_at,
            }
        )
    return sessions


def _render_home(cache: ExploreCache) -> str:
    chunks = _chunk_list(cache)
    sessions = _session_list(cache)
    chunk_items = "\n".join(
        f"<li><code>{_escape(chunk['id'])}</code> [{_escape(chunk['freshness_status'])}] "
        f"{_escape(', '.join(chunk['files']))}</li>"
        for chunk in chunks[:50]
    )
    session_items = "\n".join(
        f"<li><code>{_escape(session['session_id'])}</code> [{_escape(session['status'])}] "
        f"{_escape(session['task'])}</li>"
        for session in sessions[:50]
    )
    return f"""<!doctype html>
<html>
<head>
  <meta charset="utf-8">
  <title>Explore Cache Viewer</title>
  <style>
    body {{ font-family: -apple-system, BlinkMacSystemFont, sans-serif; margin: 2rem; line-height: 1.4; }}
    code {{ background: #f3f4f6; padding: 0.1rem 0.25rem; border-radius: 4px; }}
  </style>
</head>
<body>
  <h1>Explore Cache Viewer</h1>
  <p>Read-only local cache view.</p>
  <h2>Chunks</h2>
  <ul>{chunk_items}</ul>
  <h2>Sessions</h2>
  <ul>{session_items}</ul>
  <h2>API</h2>
  <ul>
    <li><code>/api/status</code></li>
    <li><code>/api/chunks</code></li>
    <li><code>/api/sessions</code></li>
    <li><code>/api/relations</code></li>
  </ul>
</body>
</html>"""


def _json(payload: Any) -> str:
    return json.dumps(payload, ensure_ascii=False, indent=2) + "\n"


def _html(payload: str) -> str:
    return payload


def _escape(value: str) -> str:
    return (
        value.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )
