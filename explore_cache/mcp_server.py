from __future__ import annotations

import json
import logging
import sys
from dataclasses import dataclass
from typing import Any, Callable
from urllib.parse import urlparse

from .core import RepoExperienceLayer

logger = logging.getLogger(__name__)

JSONValue = Any

JSONRPC_VERSION = "2.0"
MCP_PROTOCOL_VERSION = "2024-11-05"
SERVER_NAME = "explore-cache"
SERVER_VERSION = "0.1.0"
RESOURCE_URI_SCHEME = "explore-cache"
RESOURCE_PAGE_SIZE = 50
RESOURCE_BODY_LIMIT = 6000

JSONRPC_PARSE_ERROR = -32700
JSONRPC_INVALID_REQUEST = -32600
JSONRPC_METHOD_NOT_FOUND = -32601
JSONRPC_INVALID_PARAMS = -32602
JSONRPC_INTERNAL_ERROR = -32603
JSONRPC_REQUEST_CANCELLED = -32800


@dataclass
class JSONRPCError(Exception):
    code: int
    message: str
    data: JSONValue | None = None


class RepoExperienceLayerMCPServer:
    def __init__(self, project: str):
        self.project = project
        self.cache = RepoExperienceLayer(project)
        self._initialized = False
        self._cancelled_request_ids: set[Any] = set()
        self._pending_notifications: list[dict[str, Any]] = []
        self._emit_notifications_to_stdout = False
        self._tool_handlers: dict[str, Callable[[dict[str, Any]], JSONValue]] = {
            "lookup": self._tool_lookup,
            "search": self._tool_search,
            "timeline": self._tool_timeline,
            "get-chunks": self._tool_get_chunks,
            "write": self._tool_write,
            "status": self._tool_status,
            "stats": self._tool_stats,
            "report": self._tool_report,
            "quality-plan": self._tool_quality_plan,
            "quality-apply": self._tool_quality_apply,
            "ledger": self._tool_ledger,
            "maintenance": self._tool_maintenance,
            "invalidate": self._tool_invalidate,
            "session-start": self._tool_session_start,
            "session-event": self._tool_session_event,
            "session-end": self._tool_session_end,
            "session-summary": self._tool_session_summary,
            "session-show": self._tool_session_show,
            "graph-index": self._tool_graph_index,
            "graph-symbols": self._tool_graph_symbols,
            "graph-impact": self._tool_graph_impact,
            "observe_and_maybe_write": self._tool_observe_and_maybe_write,
            "explore-workflow": self._tool_explore_workflow,
            "explore_workflow": self._tool_explore_workflow,
        }
        self._tool_schemas = self._build_tool_schemas()
        self._prompt_templates = self._build_prompt_templates()

    def serve(self) -> int:
        self._emit_notifications_to_stdout = True
        for line in sys.stdin:
            line = line.strip()
            if not line:
                continue
            response = self._handle_line(line)
            if response is None:
                continue
            sys.stdout.write(json.dumps(response, ensure_ascii=False) + "\n")
            sys.stdout.flush()
        return 0

    def _handle_line(self, line: str) -> dict[str, Any] | None:
        try:
            request = json.loads(line)
        except json.JSONDecodeError as exc:
            return self._error_response(None, JSONRPC_PARSE_ERROR, "Parse error", str(exc))
        try:
            response = self._handle(request)
        except JSONRPCError as exc:
            logger.debug("mcp error: %s", exc, exc_info=True)
            self._notify_log("error", exc.message)
            return self._error_response(request.get("id") if isinstance(request, dict) else None, exc.code, exc.message, exc.data)
        except Exception as exc:
            logger.exception("Unexpected MCP error")
            self._notify_log("error", str(exc))
            return self._error_response(request.get("id") if isinstance(request, dict) else None, JSONRPC_INTERNAL_ERROR, "Internal error", str(exc))
        return response

    def _handle(self, request: dict[str, Any]) -> dict[str, Any] | None:
        self._validate_request(request)
        method = request["method"]
        req_id = request.get("id")
        params = request.get("params") or {}

        if method == "initialize":
            self._initialized = True
            return self._result_response(
                req_id,
                {
                    "protocolVersion": MCP_PROTOCOL_VERSION,
                    "capabilities": {
                        "tools": {"listChanged": False},
                        "resources": {"listChanged": False, "subscribe": False},
                        "prompts": {"listChanged": False},
                        "logging": {"structured": False},
                    },
                    "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
                    "instructions": (
                        "Passive cache for code exploration. "
                        "Before reading code, call `lookup` to find prior exploration. "
                        "At session end, call `explore-workflow` with auto_end=true, "
                        "or `write` to persist findings. "
                        "On Claude Code, Stop/SessionEnd hooks auto-capture from transcript. "
                        "Write when: 3+ files read with useful findings. "
                        "Skip: typos, git-derivable changes, sensitive files."
                    ),
                },
            )
        if method == "tools/list":
            self._require_initialized()
            return self._result_response(req_id, {"tools": list(self._tool_schemas)})
        if method == "tools/call":
            self._require_initialized()
            tool_name = self._require_str(params, "name")
            arguments = params.get("arguments") or {}
            if not isinstance(arguments, dict):
                raise JSONRPCError(JSONRPC_INVALID_PARAMS, "Field 'arguments' must be an object")
            meta = params.get("_meta") or {}
            if not isinstance(meta, dict):
                raise JSONRPCError(JSONRPC_INVALID_PARAMS, "Field '_meta' must be an object")
            self._notify_log("info", f"Calling tool: {tool_name}")
            progress_token = meta.get("progressToken")
            self._notify_progress(progress_token, 0, 2, f"Starting {tool_name}")
            self._check_cancelled(req_id)
            content = self._call_tool(tool_name, arguments)
            self._check_cancelled(req_id)
            self._notify_progress(progress_token, 2, 2, f"Finished {tool_name}")
            return self._result_response(req_id, {"content": content})
        if method == "resources/list":
            self._require_initialized()
            cursor = self._optional_str(params, "cursor", None)
            limit = self._optional_int(params, "limit", RESOURCE_PAGE_SIZE) if "limit" in params else RESOURCE_PAGE_SIZE
            return self._result_response(req_id, self._list_resources(cursor=cursor, limit=limit))
        if method == "resources/read":
            self._require_initialized()
            uri = self._require_str(params, "uri")
            return self._result_response(req_id, {"contents": self._read_resource(uri)})
        if method == "prompts/list":
            self._require_initialized()
            return self._result_response(req_id, {"prompts": self._list_prompts()})
        if method == "prompts/get":
            self._require_initialized()
            name = self._require_str(params, "name")
            arguments = params.get("arguments") or {}
            if not isinstance(arguments, dict):
                raise JSONRPCError(JSONRPC_INVALID_PARAMS, "Field 'arguments' must be an object")
            return self._result_response(req_id, self._get_prompt(name, arguments))
        if method == "notifications/cancelled":
            request_id = params.get("requestId")
            if request_id is not None:
                self._cancelled_request_ids.add(request_id)
                self._notify_log("warning", f"Cancellation requested for {request_id}")
            return None
        if method == "notifications/initialized":
            return None
        raise JSONRPCError(JSONRPC_METHOD_NOT_FOUND, f"Unknown method: {method}")

    def _validate_request(self, request: Any) -> None:
        if not isinstance(request, dict):
            raise JSONRPCError(JSONRPC_INVALID_REQUEST, "Request must be an object")
        if request.get("jsonrpc") != JSONRPC_VERSION:
            raise JSONRPCError(JSONRPC_INVALID_REQUEST, "Invalid or missing jsonrpc version")
        if "method" not in request:
            raise JSONRPCError(JSONRPC_INVALID_REQUEST, "Missing method")
        if not isinstance(request["method"], str):
            raise JSONRPCError(JSONRPC_INVALID_REQUEST, "Method must be a string")

    def _require_initialized(self) -> None:
        if not self._initialized:
            raise JSONRPCError(JSONRPC_INVALID_REQUEST, "Server not initialized")

    def _call_tool(self, tool: str, arguments: dict[str, Any]) -> list[dict[str, str]]:
        handler = self._tool_handlers.get(tool)
        if handler is None:
            raise JSONRPCError(JSONRPC_METHOD_NOT_FOUND, f"Unknown tool: {tool}")
        result = handler(arguments)
        return self._normalize_tool_content(result)

    def _normalize_tool_content(self, result: JSONValue) -> list[dict[str, str]]:
        if isinstance(result, str):
            return [{"type": "text", "text": result}]
        if isinstance(result, dict):
            return [{"type": "text", "text": json.dumps(result, ensure_ascii=False, indent=2)}]
        if isinstance(result, list):
            return [{"type": "text", "text": json.dumps(result, ensure_ascii=False, indent=2)}]
        return [{"type": "text", "text": json.dumps(result, ensure_ascii=False)}]

    def _tool_lookup(self, arguments: dict[str, Any]) -> str:
        query = self._optional_str(arguments, "query", "")
        max_chunks = self._optional_int(arguments, "max_chunks", 3)
        detail_level = self._optional_int(arguments, "detail_level", 1)
        expand_chunk_ids = self._optional_string_list(arguments, "expand_chunk_ids")
        feedback_level = self._optional_str(arguments, "feedback_level", "quiet")
        inject_policy = self._optional_str(arguments, "inject_policy", "fresh_warm_only")
        workspace_mode = self._optional_str(arguments, "workspace_mode", "default")
        source_kind = self._optional_str(arguments, "source_kind", None)
        source_root = self._optional_str(arguments, "source_root", None)
        session_id = self._optional_str(arguments, "session_id", None)
        output_format = self._optional_str(arguments, "format", "markdown")
        if output_format not in {"markdown", "json"}:
            raise JSONRPCError(JSONRPC_INVALID_PARAMS, "lookup.format must be 'markdown' or 'json'")
        return self.cache.lookup(
            query,
            max_chunks=max_chunks,
            output_format=output_format,
            detail_level=detail_level,
            expand_chunk_ids=expand_chunk_ids,
            feedback_level=feedback_level,
            session_id=session_id,
            inject_policy=inject_policy,
            workspace_mode=workspace_mode,
            source_kind=source_kind,
            source_root=source_root,
        )

    def _tool_search(self, arguments: dict[str, Any]) -> str:
        query = self._require_str(arguments, "query")
        max_chunks = self._optional_int(arguments, "max_chunks", 10)
        inject_policy = self._optional_str(arguments, "inject_policy", "fresh_warm_only")
        workspace_mode = self._optional_str(arguments, "workspace_mode", "default")
        source_kind = self._optional_str(arguments, "source_kind", None)
        source_root = self._optional_str(arguments, "source_root", None)
        output_format = self._optional_str(arguments, "format", "json")
        if output_format not in {"markdown", "json"}:
            raise JSONRPCError(JSONRPC_INVALID_PARAMS, "search.format must be 'markdown' or 'json'")
        return self.cache.search(
            query,
            max_chunks=max_chunks,
            inject_policy=inject_policy,
            workspace_mode=workspace_mode,
            source_kind=source_kind,
            source_root=source_root,
            output_format=output_format,
        )

    def _tool_timeline(self, arguments: dict[str, Any]) -> str:
        chunk_id = self._optional_str(arguments, "chunk", None)
        query = self._optional_str(arguments, "query", None)
        limit = self._optional_int(arguments, "limit", 10)
        output_format = self._optional_str(arguments, "format", "json")
        if output_format not in {"markdown", "json"}:
            raise JSONRPCError(JSONRPC_INVALID_PARAMS, "timeline.format must be 'markdown' or 'json'")
        return self.cache.timeline(
            chunk_id=chunk_id,
            query=query,
            limit=limit,
            output_format=output_format,
        )

    def _tool_get_chunks(self, arguments: dict[str, Any]) -> str:
        ids = self._require_string_list(arguments, "ids")
        output_format = self._optional_str(arguments, "format", "json")
        if output_format not in {"markdown", "json"}:
            raise JSONRPCError(JSONRPC_INVALID_PARAMS, "get-chunks.format must be 'markdown' or 'json'")
        return self.cache.get_chunks(ids, output_format=output_format)

    def _tool_write(self, arguments: dict[str, Any]) -> dict[str, Any]:
        task = self._require_str(arguments, "task")
        files = self._require_string_list(arguments, "files")
        tags = self._optional_string_list(arguments, "tags")
        summary = self._optional_str(arguments, "summary", None)
        no_cache = self._optional_bool(arguments, "no_cache", False)
        return self.cache.write(task, files, tags=tags, summary=summary, no_cache=no_cache)

    def _tool_status(self, arguments: dict[str, Any]) -> str:
        show = self._optional_str(arguments, "show", None)
        list_only = self._optional_bool(arguments, "list", False)
        rebuild_index = self._optional_bool(arguments, "rebuild_index", False)
        return self.cache.status(show, list_only, rebuild_index)

    def _tool_stats(self, arguments: dict[str, Any]) -> str:
        output_format = self._optional_str(arguments, "format", "json")
        if output_format not in {"json", "text"}:
            raise JSONRPCError(JSONRPC_INVALID_PARAMS, "stats.format must be 'json' or 'text'")
        return self.cache.stats(output_format)

    def _tool_report(self, arguments: dict[str, Any]) -> str:
        output_format = self._optional_str(arguments, "format", "json")
        if output_format not in {"json", "markdown"}:
            raise JSONRPCError(JSONRPC_INVALID_PARAMS, "report.format must be 'json' or 'markdown'")
        return self.cache.report(
            output_format=output_format,
            deepseek_api_key=self._optional_str(arguments, "deepseek_api_key", None),
            deepseek_model=self._optional_str(arguments, "deepseek_model", "deepseek-v4-flash"),
        )

    def _tool_quality_plan(self, arguments: dict[str, Any]) -> str:
        output_format = self._optional_str(arguments, "format", "json")
        if output_format not in {"json", "text"}:
            raise JSONRPCError(JSONRPC_INVALID_PARAMS, "quality-plan.format must be 'json' or 'text'")
        return self.cache.quality_plan(
            max_actions=self._optional_int(arguments, "max_actions", 50),
            output_format=output_format,
        )

    def _tool_quality_apply(self, arguments: dict[str, Any]) -> str:
        output_format = self._optional_str(arguments, "format", "json")
        if output_format not in {"json", "text"}:
            raise JSONRPCError(JSONRPC_INVALID_PARAMS, "quality-apply.format must be 'json' or 'text'")
        return self.cache.quality_apply(
            kinds=self._optional_string_list(arguments, "kinds"),
            max_actions=self._optional_int(arguments, "max_actions", 50),
            output_format=output_format,
        )

    def _tool_ledger(self, arguments: dict[str, Any]) -> str:
        output_format = self._optional_str(arguments, "format", "json")
        if output_format not in {"json", "text"}:
            raise JSONRPCError(JSONRPC_INVALID_PARAMS, "ledger.format must be 'json' or 'text'")
        return self.cache.ledger(
            limit=self._optional_int(arguments, "limit", 50),
            output_format=output_format,
        )

    def _tool_maintenance(self, arguments: dict[str, Any]) -> dict[str, Any]:
        return self.cache.maintenance(
            apply=self._optional_bool(arguments, "apply", False),
            prune_sessions=self._optional_bool(arguments, "prune_sessions", False),
            max_session_age_seconds=self._optional_int(arguments, "max_session_age_seconds", 86400),
            missing_only=self._optional_bool(arguments, "missing_only", True),
        )

    def _tool_invalidate(self, arguments: dict[str, Any]) -> dict[str, Any]:
        return self.cache.invalidate(
            self._optional_bool(arguments, "all", False),
            self._optional_str(arguments, "dir", None),
            self._optional_str(arguments, "tag", None),
            self._optional_str(arguments, "chunk", None),
            self._optional_bool(arguments, "delete", False),
        )

    def _tool_session_start(self, arguments: dict[str, Any]) -> dict[str, Any]:
        session = self.cache.start_session(
            self._require_str(arguments, "task"),
            agent_role=self._optional_str(arguments, "agent_role", "main"),
            parent_session_id=self._optional_str(arguments, "parent_session_id", None),
            source=self._optional_str(arguments, "source", "mcp"),
        )
        return session.to_dict()

    def _tool_session_event(self, arguments: dict[str, Any]) -> dict[str, Any]:
        session_id = self._require_str(arguments, "session_id")
        event_type = self._require_str(arguments, "type")
        payload = arguments.get("payload") or {}
        if not isinstance(payload, dict):
            raise JSONRPCError(JSONRPC_INVALID_PARAMS, "Field 'payload' must be an object")
        self.cache.record_session_event(session_id, event_type, payload)
        return {"ok": True}

    def _tool_session_end(self, arguments: dict[str, Any]) -> dict[str, Any]:
        return self.cache.end_session(
            self._require_str(arguments, "session_id"),
            files=self._optional_string_list(arguments, "files"),
            tags=self._optional_string_list(arguments, "tags"),
            summary=self._optional_str(arguments, "summary", None),
            no_cache=self._optional_bool(arguments, "no_cache", False),
        )

    def _tool_session_summary(self, arguments: dict[str, Any]) -> str:
        output_format = self._optional_str(arguments, "format", "json")
        if output_format not in {"json", "text"}:
            raise JSONRPCError(JSONRPC_INVALID_PARAMS, "session-summary.format must be 'json' or 'text'")
        return self.cache.session_summary(self._require_str(arguments, "session_id"), output_format=output_format)

    def _tool_session_show(self, arguments: dict[str, Any]) -> dict[str, Any]:
        session_id = self._require_str(arguments, "session_id")
        return self.cache._load_session(session_id).to_dict()

    def _tool_graph_index(self, arguments: dict[str, Any]) -> str:
        output_format = self._optional_str(arguments, "format", "json")
        if output_format not in {"json", "text"}:
            raise JSONRPCError(JSONRPC_INVALID_PARAMS, "graph-index.format must be 'json' or 'text'")
        return self.cache.graph_index(
            files=self._optional_string_list(arguments, "files"),
            language=self._optional_str(arguments, "language", None),
            output_format=output_format,
        )

    def _tool_graph_symbols(self, arguments: dict[str, Any]) -> str:
        output_format = self._optional_str(arguments, "format", "json")
        if output_format not in {"json", "text"}:
            raise JSONRPCError(JSONRPC_INVALID_PARAMS, "graph-symbols.format must be 'json' or 'text'")
        return self.cache.graph_symbols(
            self._require_str(arguments, "query"),
            limit=self._optional_int(arguments, "limit", 20),
            language=self._optional_str(arguments, "language", None),
            output_format=output_format,
        )

    def _tool_graph_impact(self, arguments: dict[str, Any]) -> str:
        output_format = self._optional_str(arguments, "format", "json")
        if output_format not in {"json", "text"}:
            raise JSONRPCError(JSONRPC_INVALID_PARAMS, "graph-impact.format must be 'json' or 'text'")
        return self.cache.graph_impact(
            self._require_str(arguments, "query"),
            limit=self._optional_int(arguments, "limit", 20),
            language=self._optional_str(arguments, "language", None),
            output_format=output_format,
        )

    def _tool_observe_and_maybe_write(self, arguments: dict[str, Any]) -> dict[str, Any]:
        events = arguments.get("events") or []
        files = self._optional_string_list(arguments, "files")
        tags = self._optional_string_list(arguments, "tags")
        if not isinstance(events, list):
            raise JSONRPCError(JSONRPC_INVALID_PARAMS, "Field 'events' must be an array")
        for event in events:
            if not isinstance(event, dict):
                raise JSONRPCError(JSONRPC_INVALID_PARAMS, "Each event must be an object")
        return self.cache.observe_and_maybe_write(
            self._optional_str(arguments, "task", None),
            session_id=self._optional_str(arguments, "session_id", None),
            events=events,
            files=files,
            tags=tags,
            summary=self._optional_str(arguments, "summary", None),
            lookup_query=self._optional_str(arguments, "lookup_query", None),
            feedback_level=self._optional_str(arguments, "feedback_level", "quiet"),
            auto_end=self._optional_bool(arguments, "auto_end", False),
            no_cache=self._optional_bool(arguments, "no_cache", False),
            lookup_mode=self._optional_str(arguments, "lookup_mode", "always"),
            response_mode=self._optional_str(arguments, "response_mode", "summary"),
        )

    def _tool_explore_workflow(self, arguments: dict[str, Any]) -> dict[str, Any]:
        events = arguments.get("events") or []
        if not isinstance(events, list):
            raise JSONRPCError(JSONRPC_INVALID_PARAMS, "Field 'events' must be an array")
        for event in events:
            if not isinstance(event, dict):
                raise JSONRPCError(JSONRPC_INVALID_PARAMS, "Each event must be an object")
        task = self._optional_str(arguments, "task", None)
        query = self._optional_str(arguments, "query", None)
        session_id = self._optional_str(arguments, "session_id", None)
        thread_id = self._optional_str(arguments, "thread_id", None)
        lifecycle_phase = self._optional_str(arguments, "lifecycle_phase", None)
        auto_end = self._optional_bool(arguments, "auto_end", False)
        can_wrap_without_lookup = auto_end and (
            bool(session_id) or (bool(thread_id) and lifecycle_phase == "wrap_up")
        )
        if not task and not query and not can_wrap_without_lookup:
            raise JSONRPCError(
                JSONRPC_INVALID_PARAMS,
                "explore-workflow requires 'task' or 'query' unless wrapping up a session or thread",
            )
        return self.cache.observe_and_maybe_write(
            task=task,
            session_id=session_id,
            thread_id=thread_id,
            lifecycle_phase=lifecycle_phase,
            events=events,
            files=self._optional_string_list(arguments, "files"),
            tags=self._optional_string_list(arguments, "tags"),
            summary=self._optional_str(arguments, "summary", None),
            lookup_query=query,
            feedback_level=self._optional_str(arguments, "feedback_level", "quiet"),
            auto_end=auto_end,
            no_cache=self._optional_bool(arguments, "no_cache", False),
            lookup_mode=self._optional_str(arguments, "lookup_mode", "always"),
            response_mode=self._optional_str(arguments, "response_mode", "summary"),
        )

    def _explore_workflow_schema(self, name: str, description: str) -> dict[str, Any]:
        return {
            "name": name,
            "description": description,
            "inputSchema": {
                "type": "object",
                "properties": {
                    "task": {"type": "string"},
                    "query": {"type": "string"},
                    "session_id": {"type": "string"},
                    "thread_id": {"type": "string"},
                    "lifecycle_phase": {"type": "string", "enum": ["task_start", "observe", "wrap_up"]},
                    "events": {"type": "array", "items": {"type": "object"}},
                    "files": {"type": "array", "items": {"type": "string"}},
                    "tags": {"type": "array", "items": {"type": "string"}},
                    "summary": {"type": "string"},
                    "feedback_level": {"type": "string", "enum": ["quiet", "verbose", "off"]},
                    "lookup_mode": {"type": "string", "enum": ["always", "auto", "never"]},
                    "response_mode": {"type": "string", "enum": ["silent", "attention", "minimal", "summary", "debug"]},
                    "auto_end": {"type": "boolean"},
                    "no_cache": {"type": "boolean"},
                },
            },
        }

    def _build_tool_schemas(self) -> list[dict[str, Any]]:
        canonical_workflow_description = (
            "Primary entry point for code exploration. Call this BEFORE starting any code task — "
            "it automatically starts a session, looks up prior exploration in the cache, records "
            "events from your work, and writes back findings when the session ends.\n\n"
            "Usage: Call with task='<what you are doing>' and query='<search keywords for cache>'. "
            "The workflow handles session lifecycle (start → lookup → observe → auto-write → end) "
            "in a single call. Set auto_end=true to auto-close the session after recording events.\n\n"
            "Canonical name: explore-workflow. This is the preferred tool — use it instead of "
            "calling lookup/write/session-* individually."
        )
        alias_workflow_description = (
            "Compatibility alias for `explore-workflow` for clients or telemetry systems that prefer "
            "underscore tool names. Behavior and input schema are identical; prefer the canonical "
            "`explore-workflow` name when both are available."
        )
        return [
            {
                "name": "lookup",
                "description": (
                    "Search the code exploration cache before reading files. "
                    "Use when starting a task you may have explored before, or checking "
                    "if prior sessions documented patterns about this area.\n\n"
                    "Returns matched chunks with file lists, tags, and excerpts. "
                    "If no matches, proceed to read code normally."
                ),
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "query": {"type": "string"},
                        "max_chunks": {"type": "integer", "minimum": 1},
                        "detail_level": {"type": "integer", "minimum": 1, "maximum": 3},
                        "expand_chunk_ids": {"type": "array", "items": {"type": "string"}},
                        "feedback_level": {"type": "string", "enum": ["quiet", "verbose", "off"]},
                        "inject_policy": {"type": "string", "enum": ["fresh_only", "fresh_warm_only", "include_stale"]},
                        "workspace_mode": {"type": "string", "enum": ["default", "sensitive"]},
                        "source_kind": {"type": "string", "enum": ["workspace", "reference", "vendor"]},
                        "source_root": {"type": "string"},
                        "session_id": {"type": "string"},
                        "format": {"type": "string", "enum": ["markdown", "json"]},
                    },
                },
            },
            {
                "name": "search",
                "description": (
                    "Return a compact index of matching exploration chunks. "
                    "Use this as the first step in progressive retrieval before fetching full chunk bodies."
                ),
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "query": {"type": "string"},
                        "max_chunks": {"type": "integer", "minimum": 1},
                        "inject_policy": {"type": "string", "enum": ["fresh_only", "fresh_warm_only", "include_stale"]},
                        "workspace_mode": {"type": "string", "enum": ["default", "sensitive"]},
                        "source_kind": {"type": "string", "enum": ["workspace", "reference", "vendor"]},
                        "source_root": {"type": "string"},
                        "format": {"type": "string", "enum": ["markdown", "json"]},
                    },
                    "required": ["query"],
                },
            },
            {
                "name": "timeline",
                "description": "Return chronological context around a chunk id or query.",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "chunk": {"type": "string"},
                        "query": {"type": "string"},
                        "limit": {"type": "integer", "minimum": 1},
                        "format": {"type": "string", "enum": ["markdown", "json"]},
                    },
                },
            },
            {
                "name": "get-chunks",
                "description": "Fetch full chunk details by id after narrowing candidates with search or timeline.",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "ids": {"type": "array", "items": {"type": "string"}, "minItems": 1},
                        "format": {"type": "string", "enum": ["markdown", "json"]},
                    },
                    "required": ["ids"],
                },
            },
            self._explore_workflow_schema("explore-workflow", canonical_workflow_description),
            self._explore_workflow_schema("explore_workflow", alias_workflow_description),
            {
                "name": "write",
                "description": (
                    "Write findings after exploring code and forming reusable understanding.\n\n"
                    "Write when: you read 3+ files, discovered non-obvious patterns or relationships, "
                    "or the findings would help a future agent avoid re-reading the same code.\n"
                    "Skip when: simple fixes, changes derivable from git diff, or sensitive files.\n\n"
                    "Auto-deduplicates by file signature. Updates existing entries rather than creating duplicates."
                ),
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "task": {"type": "string"},
                        "files": {"type": "array", "items": {"type": "string"}, "minItems": 1},
                        "tags": {"type": "array", "items": {"type": "string"}},
                        "summary": {"type": "string"},
                        "no_cache": {"type": "boolean"},
                    },
                    "required": ["task", "files"],
                },
            },
            {
                "name": "status",
                "description": "Inspect cache health, chunk counts, and index state.",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "show": {"type": "string"},
                        "list": {"type": "boolean"},
                        "rebuild_index": {"type": "boolean"},
                    },
                },
            },
            {
                "name": "stats",
                "description": "Return compact cache usage and observability counters.",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "format": {"type": "string", "enum": ["json", "text"]},
                    },
                },
            },
            {
                "name": "report",
                "description": "Return the full cache observability and quality report.",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "format": {"type": "string", "enum": ["json", "markdown"]},
                        "deepseek_api_key": {"type": "string"},
                        "deepseek_model": {"type": "string"},
                    },
                },
            },
            {
                "name": "quality-plan",
                "description": "Return suggested quality maintenance actions without applying changes.",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "max_actions": {"type": "integer", "minimum": 1},
                        "format": {"type": "string", "enum": ["json", "text"]},
                    },
                },
            },
            {
                "name": "quality-apply",
                "description": "Apply explicitly requested low-risk quality actions, including graph refresh, pending relation creation, and session cleanup preview.",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "kinds": {"type": "array", "items": {"type": "string"}},
                        "max_actions": {"type": "integer", "minimum": 1},
                        "format": {"type": "string", "enum": ["json", "text"]},
                    },
                },
            },
            {
                "name": "ledger",
                "description": "View recent audit ledger entries for maintenance, sync import, and quality apply actions.",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "limit": {"type": "integer", "minimum": 1},
                        "format": {"type": "string", "enum": ["json", "text"]},
                    },
                },
            },
            {
                "name": "maintenance",
                "description": "Inspect cache health and optionally remove missing chunk records from the index.",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "apply": {"type": "boolean"},
                        "prune_sessions": {"type": "boolean"},
                        "max_session_age_seconds": {"type": "integer", "minimum": 0},
                        "missing_only": {"type": "boolean"},
                    },
                },
            },
            {
                "name": "invalidate",
                "description": "Mark chunks stale or delete them from the cache.",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "all": {"type": "boolean"},
                        "dir": {"type": "string"},
                        "tag": {"type": "string"},
                        "chunk": {"type": "string"},
                        "delete": {"type": "boolean"},
                    },
                },
            },
            {
                "name": "session-start",
                "description": "Start a tracked exploration session.",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "task": {"type": "string"},
                        "agent_role": {"type": "string"},
                        "parent_session_id": {"type": "string"},
                        "source": {"type": "string"},
                    },
                    "required": ["task"],
                },
            },
            {
                "name": "session-event",
                "description": "Record a session event.",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "session_id": {"type": "string"},
                        "type": {"type": "string"},
                        "payload": {"type": "object"},
                    },
                    "required": ["session_id", "type"],
                },
            },
            {
                "name": "session-end",
                "description": (
                    "Close a tracked exploration session. Automatically evaluates whether to write "
                    "a cache chunk based on files read, events recorded, and information depth.\n\n"
                    "Prefer `explore-workflow` with auto_end=true instead of managing sessions manually."
                ),
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "session_id": {"type": "string"},
                        "files": {"type": "array", "items": {"type": "string"}},
                        "tags": {"type": "array", "items": {"type": "string"}},
                        "summary": {"type": "string"},
                        "no_cache": {"type": "boolean"},
                    },
                    "required": ["session_id"],
                },
            },
            {
                "name": "session-summary",
                "description": "Render a concise session summary.",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "session_id": {"type": "string"},
                        "format": {"type": "string", "enum": ["json", "text"]},
                    },
                    "required": ["session_id"],
                },
            },
            {
                "name": "session-show",
                "description": "Fetch the raw session record.",
                "inputSchema": {
                    "type": "object",
                    "properties": {"session_id": {"type": "string"}},
                    "required": ["session_id"],
                },
            },
            {
                "name": "graph-index",
                "description": "Index Python, JavaScript, and TypeScript source files into the local code graph.",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "files": {"type": "array", "items": {"type": "string"}},
                        "language": {"type": "string", "enum": ["python", "javascript", "typescript"]},
                        "format": {"type": "string", "enum": ["json", "text"]},
                    },
                },
            },
            {
                "name": "graph-symbols",
                "description": "Search indexed code symbols.",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "query": {"type": "string"},
                        "limit": {"type": "integer"},
                        "language": {"type": "string", "enum": ["python", "javascript", "typescript"]},
                        "format": {"type": "string", "enum": ["json", "text"]},
                    },
                    "required": ["query"],
                },
            },
            {
                "name": "graph-impact",
                "description": "Find files impacted by a symbol or call reference query.",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "query": {"type": "string"},
                        "limit": {"type": "integer"},
                        "language": {"type": "string", "enum": ["python", "javascript", "typescript"]},
                        "format": {"type": "string", "enum": ["json", "text"]},
                    },
                    "required": ["query"],
                },
            },
            {
                "name": "observe_and_maybe_write",
                "description": "Record observation events, run lookup, and optionally auto-write a session chunk.",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "task": {"type": "string"},
                        "session_id": {"type": "string"},
                        "events": {"type": "array", "items": {"type": "object"}},
                        "files": {"type": "array", "items": {"type": "string"}},
                        "tags": {"type": "array", "items": {"type": "string"}},
                        "summary": {"type": "string"},
                        "lookup_query": {"type": "string"},
                        "feedback_level": {"type": "string", "enum": ["quiet", "verbose", "off"]},
                        "lookup_mode": {"type": "string", "enum": ["always", "auto", "never"]},
                        "response_mode": {"type": "string", "enum": ["silent", "attention", "minimal", "summary", "debug"]},
                        "auto_end": {"type": "boolean"},
                        "no_cache": {"type": "boolean"},
                    },
                },
            },
        ]

    def _build_prompt_templates(self) -> dict[str, dict[str, Any]]:
        return {
            "startup-lookup": {
                "description": "Look up prior exploration for the current task before starting work.",
                "arguments": [
                    {"name": "task", "description": "Current task or bug description", "required": False},
                    {"name": "query", "description": "Search query to send to lookup", "required": False},
                ],
            },
            "session-wrap-up": {
                "description": "Summarize a session and prepare it for caching.",
                "arguments": [
                    {"name": "session_id", "description": "Session identifier", "required": False},
                    {"name": "summary", "description": "Short architecture summary", "required": False},
                ],
            },
            "invalidate-stale-cache": {
                "description": "Inspect and invalidate cache entries that may be stale.",
                "arguments": [
                    {"name": "path", "description": "Directory or file path to invalidate", "required": False},
                    {"name": "tag", "description": "Tag to invalidate", "required": False},
                ],
            },
        }

    def _list_resources(self, *, cursor: str | None = None, limit: int = RESOURCE_PAGE_SIZE) -> dict[str, Any]:
        resources = self._resource_catalog()
        start = self._cursor_to_offset(cursor)
        end = min(start + max(1, limit), len(resources))
        next_cursor = str(end) if end < len(resources) else None
        payload: dict[str, Any] = {"resources": resources[start:end]}
        if next_cursor is not None:
            payload["nextCursor"] = next_cursor
        return payload

    def _resource_catalog(self) -> list[dict[str, Any]]:
        index = self.cache._load_index()
        resources = [
            {
                "uri": self._status_uri(),
                "name": "cache-status",
                "description": "Human-readable cache status and health summary",
                "mimeType": "text/plain",
            },
            {
                "uri": self._index_uri(),
                "name": "cache-index",
                "description": "Index metadata and summary information",
                "mimeType": "application/json",
            },
        ]
        for chunk in sorted(index.chunks.values(), key=lambda chunk: chunk.id):
            resources.append(
                {
                    "uri": self._chunk_uri(chunk.id),
                    "name": f"chunk:{chunk.id}",
                    "description": f"Exploration chunk for {', '.join(chunk.files[:3]) or chunk.id}",
                    "mimeType": "application/json",
                }
            )
        for session_file in sorted(self.cache.sessions_dir.glob("*.json")):
            session_id = session_file.stem
            resources.append(
                {
                    "uri": self._session_uri(session_id),
                    "name": f"session:{session_id}",
                    "description": "Session record and observation history",
                    "mimeType": "application/json",
                }
            )
        return resources

    def _read_resource(self, uri: str) -> list[dict[str, Any]]:
        parsed = urlparse(uri)
        if parsed.scheme != RESOURCE_URI_SCHEME:
            raise JSONRPCError(JSONRPC_INVALID_PARAMS, f"Unsupported resource scheme: {parsed.scheme or uri}")
        if parsed.netloc == "status":
            return [{"uri": uri, "mimeType": "text/plain", "text": self.cache.status()}]
        if parsed.netloc == "index":
            index = self.cache._load_index()
            payload = {
                "project_root": index.project_root,
                "version": index.version,
                "chunks": len(index.chunks),
                "tags": sorted(index.tag_index.keys()),
                "dirs": sorted(index.dir_index.keys()),
            }
            return [{"uri": uri, "mimeType": "application/json", "text": json.dumps(payload, ensure_ascii=False, indent=2) + "\n"}]
        if parsed.netloc == "chunk":
            chunk_id = parsed.path.lstrip("/")
            if not chunk_id:
                raise JSONRPCError(JSONRPC_INVALID_PARAMS, "Chunk URI must include an id")
            return [self._read_chunk_resource(uri, chunk_id)]
        if parsed.netloc == "session":
            session_id = parsed.path.lstrip("/")
            if not session_id:
                raise JSONRPCError(JSONRPC_INVALID_PARAMS, "Session URI must include an id")
            return [self._read_session_resource(uri, session_id)]
        raise JSONRPCError(JSONRPC_INVALID_PARAMS, f"Unsupported resource: {uri}")

    def _read_chunk_resource(self, uri: str, chunk_id: str) -> dict[str, Any]:
        index = self.cache._load_index()
        chunk = index.chunks.get(chunk_id)
        if chunk is None:
            raise JSONRPCError(JSONRPC_INVALID_PARAMS, f"Unknown chunk: {chunk_id}")
        path = self.cache.project_root / chunk.path
        body = path.read_text(encoding="utf-8") if path.exists() else ""
        payload = {
            "id": chunk.id,
            "path": chunk.path,
            "citation_uri": self._chunk_uri(chunk.id),
            "files": chunk.files,
            "dirs": chunk.dirs,
            "tags": chunk.tags,
            "base_commit": chunk.base_commit,
            "freshness_status": self.cache._freshness_status(chunk),
            "injectable": self.cache._freshness_status(chunk) in {"fresh", "warm"},
            "suppressed_by": None if self.cache._freshness_status(chunk) in {"fresh", "warm"} else "freshness",
            "summary": self._chunk_resource_summary(chunk, body),
            "body": self._truncate_text(body, RESOURCE_BODY_LIMIT),
            "truncated": len(body) > RESOURCE_BODY_LIMIT,
            "missing": not path.exists(),
        }
        return {"uri": uri, "mimeType": "application/json", "text": json.dumps(payload, ensure_ascii=False, indent=2) + "\n"}

    def _read_session_resource(self, uri: str, session_id: str) -> dict[str, Any]:
        session = self.cache._load_session(session_id)
        payload = session.to_dict()
        payload["summary_preview"] = self._truncate_text(session.summary or "", 1000) if session.summary else None
        return {"uri": uri, "mimeType": "application/json", "text": json.dumps(payload, ensure_ascii=False, indent=2) + "\n"}

    def _list_prompts(self) -> list[dict[str, Any]]:
        prompts = []
        for name, template in self._prompt_templates.items():
            prompts.append(
                {
                    "name": name,
                    "description": template["description"],
                    "arguments": template["arguments"],
                }
            )
        return prompts

    def _get_prompt(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        template = self._prompt_templates.get(name)
        if template is None:
            raise JSONRPCError(JSONRPC_METHOD_NOT_FOUND, f"Unknown prompt: {name}")
        if name == "startup-lookup":
            task = self._optional_str(arguments, "task", "")
            query = self._optional_str(arguments, "query", task or "")
            text = (
                "Use explore-cache first.\n\n"
                f"Task: {task or '(not provided)'}\n"
                f"Query: {query or task or '(not provided)'}\n"
                "1. Call lookup to find prior exploration.\n"
                "2. If nothing matches, inspect code and write a new chunk at the end.\n"
            )
        elif name == "session-wrap-up":
            session_id = self._optional_str(arguments, "session_id", "")
            summary = self._optional_str(arguments, "summary", "")
            text = (
                "Wrap up this exploration session.\n\n"
                f"Session ID: {session_id or '(not provided)'}\n"
                f"Summary: {summary or '(not provided)'}\n"
                "1. Summarize the architecture findings.\n"
                "2. Ensure files and tags are ready for session-end or write.\n"
            )
        else:
            path = self._optional_str(arguments, "path", "")
            tag = self._optional_str(arguments, "tag", "")
            text = (
                "Invalidate stale Repository Experience Layer entries.\n\n"
                f"Path: {path or '(not provided)'}\n"
                f"Tag: {tag or '(not provided)'}\n"
                "1. Inspect status and list matching chunks.\n"
                "2. Invalidate or delete stale entries as needed.\n"
            )
        return {
            "description": template["description"],
            "messages": [
                {
                    "role": "user",
                    "content": {"type": "text", "text": text},
                }
            ],
        }

    def _cursor_to_offset(self, cursor: str | None) -> int:
        if not cursor:
            return 0
        try:
            return max(0, int(cursor))
        except ValueError:
            raise JSONRPCError(JSONRPC_INVALID_PARAMS, "Invalid cursor")

    def _status_uri(self) -> str:
        return f"{RESOURCE_URI_SCHEME}://status"

    def _index_uri(self) -> str:
        return f"{RESOURCE_URI_SCHEME}://index"

    def _chunk_uri(self, chunk_id: str) -> str:
        return f"{RESOURCE_URI_SCHEME}://chunk/{chunk_id}"

    def _session_uri(self, session_id: str) -> str:
        return f"{RESOURCE_URI_SCHEME}://session/{session_id}"

    def _truncate_text(self, text: str, limit: int) -> str:
        if len(text) <= limit:
            return text
        return text[: max(0, limit - 20)] + "\n...[truncated]...\n"

    def _chunk_resource_summary(self, chunk: Any, body: str) -> str:
        for line in body.splitlines():
            stripped = line.strip()
            if stripped and not stripped.startswith("#") and stripped != "---":
                return stripped
        return f"Chunk {chunk.id} covering {len(chunk.files)} files"

    def _result_response(self, req_id: Any, result: dict[str, Any]) -> dict[str, Any]:
        return {"jsonrpc": JSONRPC_VERSION, "id": req_id, "result": result}

    def _error_response(self, req_id: Any, code: int, message: str, data: JSONValue | None = None) -> dict[str, Any]:
        error: dict[str, Any] = {"code": code, "message": message}
        if data is not None:
            error["data"] = data
        return {"jsonrpc": JSONRPC_VERSION, "id": req_id, "error": error}

    def _require_str(self, arguments: dict[str, Any], key: str) -> str:
        value = arguments.get(key)
        if not isinstance(value, str) or not value:
            raise JSONRPCError(JSONRPC_INVALID_PARAMS, f"Field '{key}' is required and must be a non-empty string")
        return value

    def _optional_str(self, arguments: dict[str, Any], key: str, default: str | None) -> str | None:
        value = arguments.get(key, default)
        if value is None:
            return None
        if not isinstance(value, str):
            raise JSONRPCError(JSONRPC_INVALID_PARAMS, f"Field '{key}' must be a string")
        return value

    def _optional_int(self, arguments: dict[str, Any], key: str, default: int) -> int:
        value = arguments.get(key, default)
        if not isinstance(value, int) or isinstance(value, bool):
            raise JSONRPCError(JSONRPC_INVALID_PARAMS, f"Field '{key}' must be an integer")
        return value

    def _optional_bool(self, arguments: dict[str, Any], key: str, default: bool) -> bool:
        value = arguments.get(key, default)
        if not isinstance(value, bool):
            raise JSONRPCError(JSONRPC_INVALID_PARAMS, f"Field '{key}' must be a boolean")
        return value

    def _require_string_list(self, arguments: dict[str, Any], key: str) -> list[str]:
        value = arguments.get(key)
        if not isinstance(value, list) or not value:
            raise JSONRPCError(JSONRPC_INVALID_PARAMS, f"Field '{key}' must be a non-empty array of strings")
        if not all(isinstance(item, str) and item for item in value):
            raise JSONRPCError(JSONRPC_INVALID_PARAMS, f"Field '{key}' must be a non-empty array of strings")
        return value

    def _optional_string_list(self, arguments: dict[str, Any], key: str) -> list[str]:
        value = arguments.get(key) or []
        if value == []:
            return []
        if not isinstance(value, list) or not all(isinstance(item, str) and item for item in value):
            raise JSONRPCError(JSONRPC_INVALID_PARAMS, f"Field '{key}' must be an array of strings")
        return value

    def _check_cancelled(self, request_id: Any) -> None:
        if request_id is not None and request_id in self._cancelled_request_ids:
            self._cancelled_request_ids.discard(request_id)
            raise JSONRPCError(JSONRPC_REQUEST_CANCELLED, "Request cancelled")

    def _notify_log(self, level: str, message: str) -> None:
        self._emit_notification(
            "notifications/message",
            {
                "level": level,
                "data": message,
                "logger": SERVER_NAME,
            },
        )

    def _notify_progress(self, progress_token: Any, progress: int, total: int, message: str) -> None:
        if progress_token is None:
            return
        self._emit_notification(
            "notifications/progress",
            {
                "progressToken": progress_token,
                "progress": progress,
                "total": total,
                "message": message,
            },
        )

    def _emit_notification(self, method: str, params: dict[str, Any]) -> None:
        notification = {"jsonrpc": JSONRPC_VERSION, "method": method, "params": params}
        self._pending_notifications.append(notification)
        if self._emit_notifications_to_stdout:
            try:
                sys.stdout.write(json.dumps(notification, ensure_ascii=False) + "\n")
                sys.stdout.flush()
            except Exception:
                logger.debug("Failed to emit notification", exc_info=True)
