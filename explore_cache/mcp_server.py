from __future__ import annotations

import json
import sys
from dataclasses import dataclass
from typing import Any

from .core import ExploreCache


@dataclass
class MCPRequest:
    jsonrpc: str
    method: str
    params: dict[str, Any] | None
    id: Any


class ExploreCacheMCPServer:
    def __init__(self, project: str):
        self.project = project
        self.cache = ExploreCache(project)

    def serve(self) -> int:
        for line in sys.stdin:
            line = line.strip()
            if not line:
                continue
            try:
                request = json.loads(line)
                response = self._handle(request)
            except Exception as exc:
                response = {"jsonrpc": "2.0", "error": {"code": -32603, "message": str(exc)}, "id": None}
            sys.stdout.write(json.dumps(response, ensure_ascii=False) + "\n")
            sys.stdout.flush()
        return 0

    def _handle(self, request: dict[str, Any]) -> dict[str, Any]:
        method = request.get("method")
        req_id = request.get("id")
        params = request.get("params") or {}
        if method == "initialize":
            return {
                "jsonrpc": "2.0",
                "result": {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "explore-cache", "version": "0.1.0"}
                },
                "id": req_id
            }
        if method == "tools/list":
            return {"jsonrpc": "2.0", "result": {"tools": self._tools_manifest()["tools"]}, "id": req_id}
        if method == "tools/call":
            tool = params.get("name")
            arguments = params.get("arguments") or {}
            return {"jsonrpc": "2.0", "result": {"content": [{"type": "text", "text": self._call_tool(tool, arguments)}]}, "id": req_id}
        return {"jsonrpc": "2.0", "error": {"code": -32601, "message": f"unknown method: {method}"}, "id": req_id}

    def _call_tool(self, tool: str, arguments: dict[str, Any]) -> str:
        if tool == "lookup":
            return self.cache.lookup(
                arguments.get("query", ""),
                max_chunks=int(arguments.get("max_chunks", 3)),
                output_format="markdown",
                detail_level=int(arguments.get("detail_level", 1)),
                expand_chunk_ids=list(arguments.get("expand_chunk_ids") or []),
                feedback_level=arguments.get("feedback_level", "quiet"),
                session_id=arguments.get("session_id"),
            )
        if tool == "session-summary":
            return self.cache.session_summary(arguments["session_id"], output_format="json")
        if tool == "observe_and_maybe_write":
            return json.dumps(
                self.cache.observe_and_maybe_write(
                    arguments.get("task"),
                    session_id=arguments.get("session_id"),
                    events=list(arguments.get("events") or []),
                    files=list(arguments.get("files") or []),
                    tags=list(arguments.get("tags") or []),
                    summary=arguments.get("summary"),
                    lookup_query=arguments.get("lookup_query"),
                    feedback_level=arguments.get("feedback_level", "quiet"),
                    auto_end=bool(arguments.get("auto_end", False)),
                    no_cache=bool(arguments.get("no_cache", False)),
                ),
                ensure_ascii=False,
                indent=2,
            )
        if tool == "session-summary":
            return self.cache.session_summary(arguments["session_id"], output_format=arguments.get("format", "json"))
        if tool == "write":
            return json.dumps(
                self.cache.write(
                    arguments["task"],
                    list(arguments.get("files") or []),
                    tags=list(arguments.get("tags") or []),
                    summary=arguments.get("summary"),
                    no_cache=bool(arguments.get("no_cache", False)),
                ),
                ensure_ascii=False,
                indent=2,
            )
        if tool == "status":
            return self.cache.status(arguments.get("show"), bool(arguments.get("list", False)), bool(arguments.get("rebuild_index", False)))
        if tool == "invalidate":
            return json.dumps(
                self.cache.invalidate(
                    bool(arguments.get("all", False)),
                    arguments.get("dir"),
                    arguments.get("tag"),
                    arguments.get("chunk"),
                    bool(arguments.get("delete", False)),
                ),
                ensure_ascii=False,
                indent=2,
            )
        if tool == "session-start":
            session = self.cache.start_session(
                arguments["task"],
                agent_role=arguments.get("agent_role", "main"),
                parent_session_id=arguments.get("parent_session_id"),
                source=arguments.get("source", "mcp"),
            )
            return json.dumps(session.to_dict(), ensure_ascii=False, indent=2)
        if tool == "session-event":
            self.cache.record_session_event(arguments["session_id"], arguments["type"], arguments.get("payload") or {})
            return json.dumps({"ok": True}, ensure_ascii=False)
        if tool == "session-end":
            return json.dumps(
                self.cache.end_session(
                    arguments["session_id"],
                    files=list(arguments.get("files") or []),
                    tags=list(arguments.get("tags") or []),
                    summary=arguments.get("summary"),
                    no_cache=bool(arguments.get("no_cache", False)),
                ),
                ensure_ascii=False,
                indent=2,
            )
        if tool == "session-show":
            return json.dumps(self.cache._load_session(arguments["session_id"]).to_dict(), ensure_ascii=False, indent=2)
        raise ValueError(f"unknown tool: {tool}")

    def _tools_manifest(self) -> dict[str, Any]:
        return {
            "tools": [
                {"name": "lookup", "inputSchema": {"type": "object", "properties": {"query": {"type": "string"}, "max_chunks": {"type": "integer"}, "detail_level": {"type": "integer"}, "expand_chunk_ids": {"type": "array", "items": {"type": "string"}}}}},
                {"name": "session-summary", "inputSchema": {"type": "object", "properties": {"session_id": {"type": "string"}}, "required": ["session_id"]}},
                {"name": "observe_and_maybe_write", "inputSchema": {"type": "object", "properties": {"task": {"type": "string"}, "session_id": {"type": "string"}, "events": {"type": "array", "items": {"type": "object"}}, "files": {"type": "array", "items": {"type": "string"}}, "tags": {"type": "array", "items": {"type": "string"}}, "summary": {"type": "string"}, "lookup_query": {"type": "string"}, "feedback_level": {"type": "string"}, "auto_end": {"type": "boolean"}, "no_cache": {"type": "boolean"}}}},
                {"name": "write", "inputSchema": {"type": "object", "properties": {"task": {"type": "string"}, "files": {"type": "array", "items": {"type": "string"}}, "tags": {"type": "array", "items": {"type": "string"}}, "summary": {"type": "string"}, "no_cache": {"type": "boolean"}}, "required": ["task", "files"]}},
                {"name": "status", "inputSchema": {"type": "object", "properties": {"show": {"type": "string"}, "list": {"type": "boolean"}, "rebuild_index": {"type": "boolean"}}}},
                {"name": "invalidate", "inputSchema": {"type": "object", "properties": {"all": {"type": "boolean"}, "dir": {"type": "string"}, "tag": {"type": "string"}, "chunk": {"type": "string"}, "delete": {"type": "boolean"}}}},
                {"name": "session-start", "inputSchema": {"type": "object", "properties": {"task": {"type": "string"}, "agent_role": {"type": "string"}, "parent_session_id": {"type": "string"}, "source": {"type": "string"}}, "required": ["task"]}},
                {"name": "session-event", "inputSchema": {"type": "object", "properties": {"session_id": {"type": "string"}, "type": {"type": "string"}, "payload": {"type": "object"}}, "required": ["session_id", "type"]}},
                {"name": "session-end", "inputSchema": {"type": "object", "properties": {"session_id": {"type": "string"}, "files": {"type": "array", "items": {"type": "string"}}, "tags": {"type": "array", "items": {"type": "string"}}, "summary": {"type": "string"}, "no_cache": {"type": "boolean"}}, "required": ["session_id"]}},
                {"name": "session-show", "inputSchema": {"type": "object", "properties": {"session_id": {"type": "string"}}, "required": ["session_id"]}},
            ]
        }
