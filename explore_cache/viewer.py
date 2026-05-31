from __future__ import annotations

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import unquote, urlparse

from .core import RepoExperienceLayer
from .storage import SessionRecord, load_json


def viewer_payload(cache: RepoExperienceLayer, path: str) -> tuple[str, str, int]:
    parsed = urlparse(path)
    route = parsed.path.rstrip("/") or "/"
    if route == "/":
        return _html(_render_home(cache)), "text/html; charset=utf-8", 200
    if route == "/api/status":
        return cache.status(), "text/plain; charset=utf-8", 200
    if route == "/api/report":
        return cache.report("json"), "application/json; charset=utf-8", 200
    if route == "/api/effectiveness":
        return _json(_report_section(cache, "effectiveness")), "application/json; charset=utf-8", 200
    if route == "/api/quality":
        return _json(_observability_payload(cache)["leaf_quality"]), "application/json; charset=utf-8", 200
    if route == "/api/graph":
        return _json(_observability_payload(cache)["graph_health"]), "application/json; charset=utf-8", 200
    if route == "/api/actions":
        return cache.quality_plan(output_format="json"), "application/json; charset=utf-8", 200
    if route == "/api/sync":
        return _json(cache.sync_status()), "application/json; charset=utf-8", 200
    if route == "/api/ledger":
        return cache.ledger(output_format="json"), "application/json; charset=utf-8", 200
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
    cache = RepoExperienceLayer(project)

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
        print(f"Repository Experience Layer viewer: http://{host}:{port}")
        server.serve_forever()
    finally:
        server.server_close()


def _chunk_list(cache: RepoExperienceLayer) -> list[dict[str, Any]]:
    index = cache._load_index()
    return [
        {
            "id": chunk.id,
            "path": chunk.path,
            "citation_uri": f"explore-cache://chunk/{chunk.id}",
            "freshness_status": cache._freshness_status(chunk),
            "files": chunk.files,
            "tags": chunk.tags,
            "source_scopes": cache._chunk_source_scopes(chunk),
            "summary": cache._chunk_summary(chunk),
            "created_at": chunk.created_at,
            "updated_at": chunk.updated_at,
        }
        for chunk in sorted(index.chunks.values(), key=lambda item: item.created_at or item.id)
    ]


def _session_list(cache: RepoExperienceLayer) -> list[dict[str, Any]]:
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


def _render_home(cache: RepoExperienceLayer) -> str:
    chunks = _chunk_list(cache)
    sessions = _session_list(cache)
    observability = _observability_payload(cache)
    summary = observability.get("summary", {})
    source_summary = observability.get("source_summary", {})
    sync_status = cache.sync_status()
    ledger = cache.ledger(limit=10, output_format="dict")
    cards = [
        ("Effectiveness", f"trust={_report_section(cache, 'effectiveness').get('summary', {}).get('cache_trust', 'unknown')}"),
        ("Auto-read", f"hit_rate={summary.get('auto_read_hit_rate', 0):.3f}"),
        ("Auto-write", f"success_rate={summary.get('auto_write_success_rate', 0):.3f}"),
        ("Leaf quality", f"graph_coverage={summary.get('leaf_graph_evidence_coverage', 0):.3f}"),
        ("Graph health", f"stale={summary.get('graph_stale_files', 0)} missing={summary.get('graph_missing_files', 0)}"),
        ("Sources", f"reference_roots={source_summary.get('reference_source_roots', 0)} imported={sync_status.get('imported_chunks', 0)}"),
        ("Relations", f"candidates={observability.get('relations_quality', {}).get('candidate_count', 0)}"),
        ("Sessions", f"active={observability.get('session_health', {}).get('active', 0)} ended={observability.get('session_health', {}).get('ended', 0)}"),
    ]
    card_items = "\n".join(
        f"<div class=\"card\"><strong>{_escape(title)}</strong><br><code>{_escape(value)}</code></div>"
        for title, value in cards
    )
    warning_items = "\n".join(
        f"<li><code>{_escape(str(warning))}</code></li>"
        for warning in observability.get("top_warnings", [])[:10]
    ) or "<li>none</li>"
    actions_payload = json.loads(cache.quality_plan(max_actions=10, output_format="json"))
    action_items = "\n".join(
        f"<li><code>{_escape(action['kind'])}</code> [{_escape(action['severity'])}] {_escape(action['title'])}</li>"
        for action in actions_payload.get("actions", [])[:10]
    ) or "<li>none</li>"
    chunk_items = "\n".join(
        f"<li><code>{_escape(chunk['id'])}</code> [{_escape(chunk['freshness_status'])}] "
        f"{_escape(', '.join(chunk['files']))} "
        f"<small>{_escape(', '.join('{}:{}'.format(scope['source_kind'], scope['source_root']) for scope in chunk['source_scopes']))}</small></li>"
        for chunk in chunks[:50]
    )
    source_items = "\n".join(
        f"<li><code>{_escape(source['source_kind'])}:{_escape(source['source_root'])}</code> "
        f"chunks={source.get('chunks', 0)} leaves={source.get('leaves', 0)} files={source.get('file_count', 0)}</li>"
        for source in source_summary.get("source_roots", [])[:20]
    ) or "<li>none</li>"
    sync_items = "\n".join(
        f"<li><code>{_escape(source['source_kind'])}:{_escape(source['source_root'])}</code> "
        f"imported={source.get('imported_chunks', 0)}"
        f"{' <code>' + _escape(source.get('import_command', '')) + '</code>' if source.get('import_command') else ''}</li>"
        for source in sync_status.get("sources", [])[:20]
    ) or "<li>none</li>"
    conflict_items = "\n".join(
        f"<li><code>{_escape(conflict.get('source_kind', 'unknown'))}:{_escape(conflict.get('source_root', '.'))}</code> "
        f"{_escape(conflict.get('reason', 'conflict'))} {_escape(conflict.get('path', ''))}</li>"
        for conflict in sync_status.get("recent_conflicts", [])[:10]
    ) or "<li>none</li>"
    ledger_items = "\n".join(
        f"<li><code>{_escape(entry.get('action', 'unknown'))}</code> "
        f"[{_escape(entry.get('status', 'unknown'))}] {_escape(entry.get('summary', ''))}</li>"
        for entry in ledger.get("entries", [])[:10]
    ) or "<li>none</li>"
    session_items = "\n".join(
        f"<li><code>{_escape(session['session_id'])}</code> [{_escape(session['status'])}] "
        f"{_escape(session['task'])}</li>"
        for session in sessions[:50]
    )
    return f"""<!doctype html>
<html>
<head>
  <meta charset="utf-8">
  <title>Repository Experience Layer Viewer</title>
  <style>
    body {{ font-family: -apple-system, BlinkMacSystemFont, sans-serif; margin: 2rem; line-height: 1.4; }}
    code {{ background: #f3f4f6; padding: 0.1rem 0.25rem; border-radius: 4px; }}
    .cards {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(180px, 1fr)); gap: 0.75rem; margin: 1rem 0; }}
    .card {{ border: 1px solid #e5e7eb; border-radius: 8px; padding: 0.75rem; background: #fafafa; }}
  </style>
</head>
<body>
  <h1>Repository Experience Layer Viewer</h1>
  <p>Read-only local cache view.</p>
  <h2>Observability</h2>
  <div class="cards">{card_items}</div>
  <h3>Top warnings</h3>
  <ul>{warning_items}</ul>
  <h3>Quality Actions</h3>
  <ul>{action_items}</ul>
  <h2>Source Roots</h2>
  <ul>{source_items}</ul>
  <h2>Sync</h2>
  <ul>{sync_items}</ul>
  <h3>Recent sync conflicts</h3>
  <ul>{conflict_items}</ul>
  <h2>Ledger</h2>
  <ul>{ledger_items}</ul>
  <h2>Chunks</h2>
  <ul>{chunk_items}</ul>
  <h2>Sessions</h2>
  <ul>{session_items}</ul>
  <h2>API</h2>
  <ul>
    <li><code>/api/status</code></li>
    <li><code>/api/report</code></li>
    <li><code>/api/effectiveness</code></li>
    <li><code>/api/quality</code></li>
    <li><code>/api/graph</code></li>
    <li><code>/api/actions</code></li>
    <li><code>/api/sync</code></li>
    <li><code>/api/ledger</code></li>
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


def _observability_payload(cache: RepoExperienceLayer) -> dict[str, Any]:
    observability = _report_section(cache, "observability")
    return observability if isinstance(observability, dict) else {}


def _report_section(cache: RepoExperienceLayer, section: str) -> dict[str, Any]:
    report = json.loads(cache.report("json"))
    payload = report.get(section) or {}
    return payload if isinstance(payload, dict) else {}


def _escape(value: str) -> str:
    return (
        value.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )
