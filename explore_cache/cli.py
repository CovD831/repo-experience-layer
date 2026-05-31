from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from .core import RepoExperienceLayer
from .mcp_server import RepoExperienceLayerMCPServer
from .config import codex_heartbeat_template, fix_codex, generate_config, doctor_codex, format_doctor, install_codex
from .docs_check import check_docs, format_docs_check
from .viewer import serve_viewer


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="explore-cache")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("init")
    p.add_argument("--project", default=".")

    p = sub.add_parser("write")
    p.add_argument("--project", default=".")
    p.add_argument("--task", required=True)
    p.add_argument("--files", nargs="+", required=True)
    p.add_argument("--tags", nargs="*")
    p.add_argument("--summary")
    p.add_argument("--no-cache", action="store_true")

    p = sub.add_parser("lookup")
    p.add_argument("--project", default=".")
    p.add_argument("--query")
    p.add_argument("--query-file")
    p.add_argument("--max-chunks", type=int, default=3)
    p.add_argument("--format", choices=["markdown", "json"], default="markdown")
    p.add_argument("--session-id")
    p.add_argument("--detail-level", type=int, default=1)
    p.add_argument("--expand-chunk", action="append", dest="expand_chunks")
    p.add_argument("--feedback-level", choices=["quiet", "verbose", "off"], default="quiet")
    p.add_argument("--inject-policy", choices=["fresh_only", "fresh_warm_only", "include_stale"], default="fresh_warm_only")
    p.add_argument("--workspace-mode", choices=["default", "sensitive"], default="default")
    p.add_argument("--source-kind", choices=["workspace", "reference", "vendor"])
    p.add_argument("--source-root")

    p = sub.add_parser("search")
    p.add_argument("--project", default=".")
    p.add_argument("--query", required=True)
    p.add_argument("--max-chunks", type=int, default=10)
    p.add_argument("--format", choices=["markdown", "json"], default="json")
    p.add_argument("--inject-policy", choices=["fresh_only", "fresh_warm_only", "include_stale"], default="fresh_warm_only")
    p.add_argument("--workspace-mode", choices=["default", "sensitive"], default="default")
    p.add_argument("--source-kind", choices=["workspace", "reference", "vendor"])
    p.add_argument("--source-root")

    p = sub.add_parser("timeline")
    p.add_argument("--project", default=".")
    p.add_argument("--chunk")
    p.add_argument("--query")
    p.add_argument("--limit", type=int, default=10)
    p.add_argument("--format", choices=["markdown", "json"], default="json")

    p = sub.add_parser("get-chunks")
    p.add_argument("--project", default=".")
    p.add_argument("--ids", nargs="+", required=True)
    p.add_argument("--format", choices=["markdown", "json"], default="json")

    p = sub.add_parser("graph")
    graph_sub = p.add_subparsers(dest="action", required=True)
    gp = graph_sub.add_parser("index")
    gp.add_argument("--project", default=".")
    gp.add_argument("--files", nargs="*")
    gp.add_argument("--language", choices=["python", "javascript", "typescript"])
    gp.add_argument("--format", choices=["json", "text"], default="json")
    gp = graph_sub.add_parser("symbols")
    gp.add_argument("--project", default=".")
    gp.add_argument("--query", required=True)
    gp.add_argument("--limit", type=int, default=20)
    gp.add_argument("--language", choices=["python", "javascript", "typescript"])
    gp.add_argument("--format", choices=["json", "text"], default="json")
    gp = graph_sub.add_parser("impact")
    gp.add_argument("--project", default=".")
    gp.add_argument("--query", required=True)
    gp.add_argument("--limit", type=int, default=20)
    gp.add_argument("--language", choices=["python", "javascript", "typescript"])
    gp.add_argument("--format", choices=["json", "text"], default="json")

    p = sub.add_parser("status")
    p.add_argument("--project", default=".")
    p.add_argument("--rebuild-index", action="store_true")
    p.add_argument("--list", action="store_true")
    p.add_argument("--show")

    p = sub.add_parser("maintenance")
    p.add_argument("--project", default=".")
    p.add_argument("--apply", action="store_true")
    p.add_argument("--prune-sessions", action="store_true")
    p.add_argument("--max-session-age-seconds", type=int, default=86400)
    p.add_argument("--include-dirty", action="store_true", help="Report intent to include dirty chunks; dirty chunks are still not modified")
    p.add_argument("--format", choices=["text", "json"], default="text")

    p = sub.add_parser("stats")
    p.add_argument("--project", default=".")
    p.add_argument("--format", choices=["text", "json"], default="text")

    p = sub.add_parser("report")
    p.add_argument("--project", default=".")
    p.add_argument("--format", choices=["markdown", "json"], default="markdown")
    p.add_argument("--deepseek-api-key")
    p.add_argument("--deepseek-model", default="deepseek-v3")
    p.add_argument("--deepseek-base-url", default="https://api.deepseek.com")
    p.add_argument("--deepseek-timeout", type=float, default=30.0)

    p = sub.add_parser("quality")
    quality_sub = p.add_subparsers(dest="action", required=True)
    qp = quality_sub.add_parser("plan")
    qp.add_argument("--project", default=".")
    qp.add_argument("--max-actions", type=int, default=50)
    qp.add_argument("--format", choices=["json", "text"], default="json")
    qp = quality_sub.add_parser("apply")
    qp.add_argument("--project", default=".")
    qp.add_argument("--kinds", default="graph_refresh,relation_suggestions,session_cleanup")
    qp.add_argument("--max-actions", type=int, default=50)
    qp.add_argument("--format", choices=["json", "text"], default="json")

    p = sub.add_parser("ledger")
    p.add_argument("--project", default=".")
    p.add_argument("--limit", type=int, default=50)
    p.add_argument("--format", choices=["json", "text"], default="json")

    p = sub.add_parser("invalidate")
    p.add_argument("--project", default=".")
    p.add_argument("--all", action="store_true", dest="all_")
    p.add_argument("--dir")
    p.add_argument("--tag")
    p.add_argument("--chunk")
    p.add_argument("--delete", action="store_true")

    p = sub.add_parser("session-start")
    p.add_argument("--project", default=".")
    p.add_argument("--task", required=True)
    p.add_argument("--agent-role", default="main")
    p.add_argument("--parent-session-id")
    p.add_argument("--source", default="auto")

    p = sub.add_parser("session-event")
    p.add_argument("--project", default=".")
    p.add_argument("--session-id", required=True)
    p.add_argument("--type", required=True)
    p.add_argument("--payload", default="{}")

    p = sub.add_parser("session-end")
    p.add_argument("--project", default=".")
    p.add_argument("--session-id", required=True)
    p.add_argument("--files", nargs="*")
    p.add_argument("--tags", nargs="*")
    p.add_argument("--summary")
    p.add_argument("--no-cache", action="store_true")

    p = sub.add_parser("session-show")
    p.add_argument("--project", default=".")
    p.add_argument("--session-id", required=True)

    p = sub.add_parser("session-summary")
    p.add_argument("--project", default=".")
    p.add_argument("--session-id", required=True)
    p.add_argument("--format", choices=["json", "text"], default="json")

    p = sub.add_parser("observe")
    p.add_argument("--project", default=".")
    p.add_argument("--task")
    p.add_argument("--session-id")
    p.add_argument("--lookup-query")
    p.add_argument("--events", default="[]")
    p.add_argument("--files", nargs="*")
    p.add_argument("--tags", nargs="*")
    p.add_argument("--summary")
    p.add_argument("--feedback-level", choices=["quiet", "verbose", "off"], default="quiet")
    p.add_argument("--lookup-mode", choices=["always", "auto", "never"], default="always")
    p.add_argument("--response-mode", choices=["silent", "attention", "minimal", "summary", "debug"], default="summary")
    p.add_argument("--auto-end", action="store_true")
    p.add_argument("--no-cache", action="store_true")

    p = sub.add_parser("debug-auto-capture")
    p.add_argument("--project", default=".")
    p.add_argument("--session-id")
    p.add_argument("--events", default="[]")
    p.add_argument("--files", nargs="*")
    p.add_argument("--source", default="event-derived")
    p.add_argument("--task", default="debug auto capture")

    p = sub.add_parser("doctor")
    p.add_argument("--agent", default="codex", choices=["codex"])
    p.add_argument("--project", default=".")
    p.add_argument("--format", choices=["text", "json"], default="text")
    p.add_argument("--fix", action="store_true")
    p.add_argument("--plugin", action="store_true")
    p.add_argument("--marketplace", action="store_true")
    p.add_argument("--heartbeat-template", action="store_true")

    p = sub.add_parser("install-codex")
    p.add_argument("--project", default=".")
    p.add_argument("--global", action="store_true", dest="global_")
    p.add_argument("--plugin", action="store_true")
    p.add_argument("--marketplace", action="store_true")
    p.add_argument("--heartbeat-template", action="store_true")

    p = sub.add_parser("codex-heartbeat-template")
    p.add_argument("--project", default=".")
    p.add_argument("--format", choices=["text", "json"], default="text")

    p = sub.add_parser("docs")
    p.add_argument("action", choices=["check"], nargs="?", default="check")
    p.add_argument("--project", default=".")
    p.add_argument("--format", choices=["text", "json"], default="text")

    p = sub.add_parser("viewer")
    p.add_argument("--project", default=".")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=37777)

    p = sub.add_parser("config")
    p.add_argument("--agent", required=True,
                   choices=["claude-code", "cursor", "windsurf", "copilot",
                            "cline", "roo", "continue", "codex", "codex-desktop", "codex-plugin", "codex-desktop-automation", "all"])
    p.add_argument("--project", default=".")
    p.add_argument("--global", action="store_true", dest="global_",
                   help="Write global MCP config for all supported agents")
    p.add_argument("--marketplace", action="store_true",
                   help="For --agent codex-plugin, also write repo-local marketplace.json")

    p = sub.add_parser("verify")
    p.add_argument("--project", default=".")
    p.add_argument(
        "--scenario",
        choices=[
            "full",
            "quiet",
            "recall",
            "cold-start",
            "warm-cache",
            "stale-graph",
            "codex-desktop",
            "real-use-dogfood",
            "new-project-onboarding",
            "release-packaging",
            "clean-install",
            "rc-evidence",
        ],
        default="full",
    )
    p.add_argument("--format", choices=["json", "text"], default="json")

    p = sub.add_parser("conflicts")
    p.add_argument("--project", default=".")
    p.add_argument("action", choices=["list", "scan", "stats", "judge", "compare"], nargs="?", default="list")
    p.add_argument("--chunk", help="Filter by chunk ID")
    p.add_argument("--status", help="Filter by relation status (pending, conflicts, etc.)")
    p.add_argument("--apply", action="store_true", help="Auto-create relation entries")
    p.add_argument("--max-insert", type=int, default=50)
    p.add_argument("--relation-id", help="Relation ID to judge (for judge action)")
    p.add_argument("--verdict", choices=["related", "compatible", "conflicts", "duplicate", "supersedes", "not_conflict"])
    p.add_argument("--reason")
    p.add_argument("--source-id")
    p.add_argument("--target-id")
    p.add_argument("--confidence", type=float)

    p = sub.add_parser("sync")
    p.add_argument("--project", default=".")
    p.add_argument("action", choices=["export", "import", "status"], nargs="?", default="status")
    p.add_argument("--source-dir", help="Source directory for import")
    p.add_argument("--source-kind", choices=["workspace", "reference", "vendor"], default="workspace")
    p.add_argument("--source-root", help="Source root label for imported chunks, for example reference_repos/lib")

    p = sub.add_parser("setup")
    p.add_argument("--project", default=".")
    p.add_argument("--agent", default="claude-code",
                   choices=["claude-code", "cursor", "windsurf", "copilot",
                            "cline", "roo", "continue", "codex", "all"])
    p.add_argument("--global", action="store_true", dest="global_")

    p = sub.add_parser("mcp-tools")
    p.add_argument("--project", default=".")
    p.add_argument("--serve", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "mcp-tools":
        if args.serve:
            return RepoExperienceLayerMCPServer(args.project).serve()
        print(json.dumps(tools_manifest(), indent=2, ensure_ascii=False))
        return 0

    if args.command == "doctor":
        if args.agent == "codex":
            if args.fix:
                sys.stdout.write(
                    "\n".join(
                        fix_codex(
                            args.project,
                            plugin=args.plugin,
                            marketplace=args.marketplace,
                            heartbeat_template=args.heartbeat_template,
                        )
                    )
                    + "\n"
                )
            sys.stdout.write(format_doctor(doctor_codex(args.project), args.format))
            return 0
    if args.command == "install-codex":
        sys.stdout.write(
            install_codex(
                args.project,
                global_mode=args.global_,
                plugin=args.plugin,
                marketplace=args.marketplace,
                heartbeat_template=args.heartbeat_template,
            )
        )
        return 0
    if args.command == "codex-heartbeat-template":
        sys.stdout.write(codex_heartbeat_template(args.project, args.format))
        return 0
    if args.command == "docs":
        if args.action == "check":
            result = check_docs(args.project)
            sys.stdout.write(format_docs_check(result, args.format))
            return 0 if result["ok"] else 1
    if args.command == "viewer":
        try:
            serve_viewer(args.project, host=args.host, port=args.port)
        except OSError as exc:
            print(f"error: could not start viewer on {args.host}:{args.port}: {exc}", file=sys.stderr)
            return 1
        return 0
    cache = RepoExperienceLayer(args.project)
    if args.command == "setup":
        output = generate_config(args.agent, args.project, global_mode=args.global_)
        print("\n".join(output))
        return 0
    if args.command == "config":
        output = generate_config(
            args.agent,
            args.project,
            global_mode=getattr(args, "global_", False),
            marketplace=getattr(args, "marketplace", False),
        )
        print("\n".join(output))
        return 0
    if args.command == "init":
        result = cache.init()
        print(json.dumps(result, indent=2, ensure_ascii=False))
    elif args.command == "write":
        result = cache.write(args.task, args.files, args.tags, args.summary, args.no_cache)
        print(json.dumps(result, indent=2, ensure_ascii=False))
    elif args.command == "lookup":
        query = args.query
        if not query and args.query_file:
            query = Path(args.query_file).read_text(encoding="utf-8")
        if not query:
            query = ""
        output = cache.lookup(
            query,
            args.max_chunks,
            args.format,
            detail_level=args.detail_level,
            expand_chunk_ids=args.expand_chunks or [],
            feedback_level=args.feedback_level,
            session_id=args.session_id,
            inject_policy=args.inject_policy,
            workspace_mode=args.workspace_mode,
            source_kind=args.source_kind,
            source_root=args.source_root,
        )
        sys.stdout.write(output)
        if args.session_id and args.feedback_level != "off":
            cache.record_session_event(
                args.session_id,
                "lookup_rendered",
                {
                    "query": query,
                    "max_chunks": args.max_chunks,
                    "format": args.format,
                    "detail_level": args.detail_level,
                    "feedback_level": args.feedback_level,
                    "inject_policy": args.inject_policy,
                    "workspace_mode": args.workspace_mode,
                    "source_kind": args.source_kind,
                    "source_root": args.source_root,
                    "expand_chunks": args.expand_chunks or [],
                    "output_chars": len(output),
                },
            )
    elif args.command == "search":
        sys.stdout.write(
            cache.search(
                args.query,
                max_chunks=args.max_chunks,
                output_format=args.format,
                inject_policy=args.inject_policy,
                workspace_mode=args.workspace_mode,
                source_kind=args.source_kind,
                source_root=args.source_root,
            )
        )
    elif args.command == "timeline":
        sys.stdout.write(
            cache.timeline(
                chunk_id=args.chunk,
                query=args.query,
                limit=args.limit,
                output_format=args.format,
            )
        )
    elif args.command == "get-chunks":
        sys.stdout.write(cache.get_chunks(args.ids, output_format=args.format))
    elif args.command == "graph":
        if args.action == "index":
            sys.stdout.write(cache.graph_index(files=args.files, language=args.language, output_format=args.format))
        elif args.action == "symbols":
            sys.stdout.write(cache.graph_symbols(args.query, limit=args.limit, language=args.language, output_format=args.format))
        elif args.action == "impact":
            sys.stdout.write(cache.graph_impact(args.query, limit=args.limit, language=args.language, output_format=args.format))
    elif args.command == "status":
        sys.stdout.write(cache.status(args.show, args.list, args.rebuild_index))
    elif args.command == "maintenance":
        result = cache.maintenance(
            apply=args.apply,
            prune_sessions=args.prune_sessions,
            max_session_age_seconds=args.max_session_age_seconds,
            missing_only=not args.include_dirty,
        )
        if args.format == "json":
            print(json.dumps(result, indent=2, ensure_ascii=False))
        else:
            sys.stdout.write(format_maintenance(result))
    elif args.command == "stats":
        sys.stdout.write(cache.stats(args.format))
    elif args.command == "report":
        deepseek_api_key = args.deepseek_api_key or os.environ.get("DEEPSEEK_API_KEY")
        sys.stdout.write(
            cache.report(
                args.format,
                deepseek_api_key=deepseek_api_key,
                deepseek_model=args.deepseek_model,
                deepseek_base_url=args.deepseek_base_url,
                deepseek_timeout=args.deepseek_timeout,
            )
        )
    elif args.command == "quality":
        if args.action == "plan":
            sys.stdout.write(cache.quality_plan(max_actions=args.max_actions, output_format=args.format))
        elif args.action == "apply":
            kinds = [kind.strip() for kind in args.kinds.split(",") if kind.strip()]
            sys.stdout.write(cache.quality_apply(kinds=kinds, max_actions=args.max_actions, output_format=args.format))
    elif args.command == "ledger":
        sys.stdout.write(cache.ledger(limit=args.limit, output_format=args.format))
    elif args.command == "invalidate":
        result = cache.invalidate(args.all_, args.dir, args.tag, args.chunk, args.delete)
        print(json.dumps(result, indent=2, ensure_ascii=False))
    elif args.command == "session-start":
        session = cache.start_session(
            args.task,
            agent_role=args.agent_role,
            parent_session_id=args.parent_session_id,
            source=args.source,
        )
        print(json.dumps(session.to_dict(), indent=2, ensure_ascii=False))
    elif args.command == "session-event":
        payload = json.loads(args.payload)
        cache.record_session_event(args.session_id, args.type, payload)
        print(json.dumps({"ok": True}, indent=2, ensure_ascii=False))
    elif args.command == "session-end":
        result = cache.end_session(
            args.session_id,
            files=args.files,
            tags=args.tags,
            summary=args.summary,
            no_cache=args.no_cache,
        )
        print(json.dumps(result, indent=2, ensure_ascii=False))
    elif args.command == "session-show":
        session = cache._load_session(args.session_id)
        print(json.dumps(session.to_dict(), indent=2, ensure_ascii=False))
    elif args.command == "session-summary":
        print(cache.session_summary(args.session_id, output_format=args.format))
    elif args.command == "observe":
        payload = json.loads(args.events)
        result = cache.observe_and_maybe_write(
            task=args.task,
            session_id=args.session_id,
            events=payload,
            files=args.files,
            tags=args.tags,
            summary=args.summary,
            lookup_query=args.lookup_query,
            feedback_level=args.feedback_level,
            lookup_mode=args.lookup_mode,
            response_mode=args.response_mode,
            auto_end=args.auto_end,
            no_cache=args.no_cache,
        )
        print(json.dumps(result, indent=2, ensure_ascii=False))
    elif args.command == "debug-auto-capture":
        payload = json.loads(args.events)
        result = cache.debug_auto_capture(
            session_id=args.session_id,
            events=payload,
            files=args.files,
            source=args.source,
            task=args.task,
        )
        print(json.dumps(result, indent=2, ensure_ascii=False))
    elif args.command == "verify":
        result = cache.verify_effect(args.scenario, output_format=args.format)
        print(result)
    elif args.command == "conflicts":
        if args.action == "list":
            result = cache.list_relations(chunk_id=args.chunk, status=args.status)
            print(json.dumps(result, indent=2, ensure_ascii=False))
        elif args.action == "scan":
            result = cache.detect_candidates(max_insert=args.max_insert, apply=args.apply)
            print(json.dumps(result, indent=2, ensure_ascii=False))
        elif args.action == "stats":
            result = cache.conflict_stats()
            print(json.dumps(result, indent=2, ensure_ascii=False))
        elif args.action == "judge":
            if not args.relation_id or not args.verdict:
                print("error: --relation-id and --verdict required for judge", file=sys.stderr)
                return 1
            result = cache.judge_relation(
                args.relation_id,
                args.verdict,
                reason=args.reason,
                confidence=args.confidence,
            )
            print(json.dumps(result, indent=2, ensure_ascii=False))
        elif args.action == "compare":
            if not args.source_id or not args.target_id or not args.verdict or args.confidence is None:
                print("error: --source-id, --target-id, --verdict, --confidence required for compare", file=sys.stderr)
                return 1
            result = cache.compare_chunks(
                args.source_id,
                args.target_id,
                args.verdict,
                args.confidence,
                args.reason or "",
            )
            print(json.dumps(result, indent=2, ensure_ascii=False))
    elif args.command == "sync":
        if args.action == "export":
            result = cache.sync_export()
            print(json.dumps(result, indent=2, ensure_ascii=False))
        elif args.action == "import":
            if not args.source_dir:
                print("error: --source-dir required for import", file=sys.stderr)
                return 1
            result = cache.sync_import(args.source_dir, source_kind=args.source_kind, source_root=args.source_root)
            print(json.dumps(result, indent=2, ensure_ascii=False))
        elif args.action == "status":
            result = cache.sync_status()
            print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0


def tools_manifest() -> dict:
    workflow_input = {
        "task": "string",
        "query": "string",
        "session_id": "string",
        "thread_id": "string",
        "lifecycle_phase": "task_start|observe|wrap_up",
        "events": "json[]",
        "files": "string[]",
        "tags": "string[]",
        "summary": "string",
        "feedback_level": "quiet|verbose|off",
        "lookup_mode": "always|auto|never",
        "response_mode": "silent|attention|minimal|summary|debug",
        "auto_end": "boolean",
        "no_cache": "boolean",
    }
    return {
        "tools": [
            {"name": "lookup", "input": {"query": "string", "max_chunks": "integer", "detail_level": "integer", "expand_chunk_ids": "string[]", "inject_policy": "fresh_only|fresh_warm_only|include_stale", "workspace_mode": "default|sensitive", "source_kind": "workspace|reference|vendor", "source_root": "string"}},
            {"name": "search", "input": {"query": "string", "max_chunks": "integer", "inject_policy": "fresh_only|fresh_warm_only|include_stale", "workspace_mode": "default|sensitive", "source_kind": "workspace|reference|vendor", "source_root": "string", "format": "markdown|json"}},
            {"name": "timeline", "input": {"chunk": "string", "query": "string", "limit": "integer", "format": "markdown|json"}},
            {"name": "get-chunks", "input": {"ids": "string[]", "format": "markdown|json"}},
            {"name": "graph-index", "input": {"files": "string[]", "format": "json|text"}},
            {"name": "graph-symbols", "input": {"query": "string", "limit": "integer", "format": "json|text"}},
            {"name": "graph-impact", "input": {"query": "string", "limit": "integer", "format": "json|text"}},
            {"name": "explore-workflow", "description": "Canonical high-level workflow entrypoint", "input": workflow_input},
            {"name": "explore_workflow", "description": "Compatibility alias for explore-workflow", "input": workflow_input},
            {"name": "doctor", "description": "Diagnose Codex integration", "input": {"agent": "codex", "project": "string", "format": "text|json", "fix": "boolean", "plugin": "boolean", "marketplace": "boolean", "heartbeat_template": "boolean"}},
            {"name": "codex-heartbeat-template", "description": "Render Codex Desktop heartbeat template", "input": {"project": "string", "format": "text|json"}},
            {"name": "session-summary", "input": {"session_id": "string"}},
            {"name": "observe_and_maybe_write", "input": {"task": "string", "session_id": "string", "events": "json", "files": "string[]", "tags": "string[]", "summary": "string", "lookup_query": "string", "feedback_level": "quiet|verbose|off", "lookup_mode": "always|auto|never", "response_mode": "silent|attention|minimal|summary|debug", "auto_end": "boolean"}},
            {"name": "write", "input": {"task": "string", "files": "string[]", "tags": "string[]", "summary": "string", "no_cache": "boolean"}},
            {"name": "status", "input": {"show": "string", "list": "boolean", "rebuild_index": "boolean"}},
            {"name": "maintenance", "input": {"apply": "boolean", "prune_sessions": "boolean", "max_session_age_seconds": "integer", "missing_only": "boolean", "format": "text|json"}},
            {"name": "stats", "input": {"format": "text|json"}},
            {"name": "report", "input": {"format": "markdown|json", "deepseek_api_key": "string", "deepseek_model": "string"}},
            {"name": "quality", "input": {"action": "plan|apply", "kinds": "string", "max_actions": "integer", "format": "json|text"}},
            {"name": "ledger", "input": {"limit": "integer", "format": "json|text"}},
            {"name": "invalidate", "input": {"all": "boolean", "dir": "string", "tag": "string", "chunk": "string", "delete": "boolean"}},
            {"name": "session-start", "input": {"task": "string", "agent_role": "string", "parent_session_id": "string", "source": "string"}},
            {"name": "session-event", "input": {"session_id": "string", "type": "string", "payload": "json"}},
            {"name": "session-end", "input": {"session_id": "string", "files": "string[]", "tags": "string[]", "summary": "string", "no_cache": "boolean"}},
            {"name": "session-show", "input": {"session_id": "string"}},
        ]
    }


def format_maintenance(payload: dict) -> str:
    lines = [
        "Repository Experience Layer maintenance",
        f"project: {payload['project']}",
        f"apply: {payload['apply']}",
        f"status_counts: {json.dumps(payload['status_counts'], ensure_ascii=False, sort_keys=True)}",
        f"missing_chunks: {len(payload['missing_chunks'])}",
        f"dirty_chunks: {len(payload['dirty_chunks'])}",
        f"session_counts: {json.dumps(payload.get('session_counts', {}), ensure_ascii=False, sort_keys=True)}",
        f"sessions_pruned: {payload.get('sessions_pruned', 0)}",
    ]
    if payload.get("actions"):
        lines.append("actions:")
        for action in payload["actions"]:
            lines.append(f"- {action['action']}: {action['count']}")
    lines.append("recommendations:")
    for item in payload.get("recommendations", []):
        lines.append(f"- {item}")
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    raise SystemExit(main())
