# Install explore-cache in OpenAI Codex

## Prerequisites
- OpenAI Codex installed
- Python 3.9+ with `explore-cache` package installed

## Shared MCP setup

### Global
Add to `~/.codex/config.toml`:
```toml
[mcp_servers.explore-cache]
type = "stdio"
command = "explore-cache-mcp"
args = ["--project", "${workspaceFolder}"]
```

## Verify
```bash
codex mcp list
```

## Agent docs
Codex should read `llms.txt` first, then use `docs/agent-usage.md` for workflow behavior and `docs/architecture.md` for implementation context.

## Recommended Codex packaging

For Codex, treat the MCP server as the capability layer and the Skill as the behavior layer:

```bash
# Recommended: install MCP + project Skill in one command, plus discovery and wrap-up helpers
explore-cache install-codex --project . --global --plugin --marketplace --heartbeat-template

# Optional: create only a repo-local plugin bundle and marketplace entry
explore-cache config --agent codex-plugin --project . --marketplace

# Diagnose integration friction later
explore-cache doctor --agent codex --project .
```

Why this split:

- **MCP** provides the real operations (`explore-workflow`, lookup, write, session lifecycle).
- **Skill** teaches Codex when to call `explore-workflow` at task start and wrap-up.
- **Plugin** is a distribution shell for Codex; it is useful for packaging, but the Skill is what most directly improves call consistency.
- **Marketplace** improves Codex UI discoverability for the repo-local plugin.
- **Heartbeat template** helps Codex Desktop remember wrap-up, but it does not create an app automation by itself.
- `explore_workflow` is a compatibility alias for clients or telemetry tools that prefer underscore names.

If `doctor` reports approval friction for `explore-workflow`, consider relaxing that setting in trusted workspaces so passive caching is not skipped due to confirmation overhead.

## Codex Desktop

Codex Desktop is the preferred Codex target for explore-cache. It should call `explore-workflow` with explicit thread context so the MCP server can manage cross-session lookup, thread reuse, and silent wrap-up.

### One-step automation path

After MCP is installed, the preferred one-step path is to create a thread heartbeat automation for the current thread. The automation should stay in the same thread and pass explicit `thread_id` plus a lifecycle phase into `explore-workflow`.
The MCP server owns the thread binding in `explore-cache/thread_index.json`, reuses the bound `session_id` when possible, and silently resets stale, missing, wrapped, corrupt, or project-mismatched bindings.

Recommended behavior:

1. At task start, call `explore-workflow` with `thread_id`, `lifecycle_phase=task_start`, `lookup_mode=auto`, `response_mode=minimal`, and the task or lookup query before reading code.
2. During work, call `explore-workflow` with the same `thread_id`, `lifecycle_phase=observe`, `lookup_mode=auto`, and `response_mode=minimal` while accumulating `events`, `files`, and an optional summary.
3. Near thread idle or wrap-up, let a heartbeat-triggered follow-up in the current thread call `explore-workflow` with the same `thread_id`, `lifecycle_phase=wrap_up`, `lookup_mode=auto`, `response_mode=silent`, and `auto_end=true`. Use `response_mode=attention` when a background heartbeat should return nothing unless there is a cache hit, write, or judgment-required decision.
4. If the cache hit or auto-write is useful, show only a subtle one-line value hint with the estimated token savings for this session.

Codex Desktop should treat heartbeat as a silent best-effort orchestration layer. It should not replace agent judgment or force cache writes when evidence is weak.
Users should not need to maintain `thread_index` manually. Desktop only passes `thread_id` and lifecycle phase; the server handles session reuse, stale-binding recovery, and silent wrap-up.

## Health and diagnostics

`explore-cache doctor --agent codex --project .` checks both static setup and runtime readiness: global Codex config, project Skill, repo plugin, approval friction, `explore-cache-mcp` availability, and a direct stdio handshake when the command is on PATH.

Doctor also explains adoption gaps. In JSON it returns `diagnostics` and `actions`; in text it shows `Diagnostics` and `Action plan`. Use these fields to answer:

- Is runtime available but not persisted in `~/.codex/config.toml`?
- Is the project Skill missing, so Codex has no behavior guide?
- Is the repo plugin present but not discoverable through marketplace metadata?
- Is heartbeat/wrap-up missing, leaving active sessions behind?
- Is approval friction making passive `explore-workflow` calls too easy to skip?

After install, a quick local smoke can use one `explore-workflow` task_start call and one same-thread `wrap_up` call with `auto_end=true` and `response_mode=silent`. For release or Big Update closeout, use the Codex / MCP gate in [Release Checklist](release-checklist.md) instead of copying those commands here.

`explore-cache maintenance --project .` reports cache freshness health. Run `explore-cache maintenance --project . --apply` to remove missing chunk records from the index; dirty chunks are reported but not automatically invalidated.

## Codex CLI

Codex CLI uses the same MCP server, so `lookup`, `write`, `session-*`, and `explore-workflow` all work normally.

Codex CLI is a weaker automation fallback:

- it does not have Claude-style transcript hooks
- it does not promise Desktop-level silent wrap-up
- it should rely on `AGENTS.md` guidance to call `explore-workflow` before reading code and again near task wrap-up

## Notes
- Codex Desktop and Codex CLI share the same MCP capabilities.
- Only Codex Desktop is expected to approximate a no-touch experience through heartbeat orchestration.
- Repository Experience Layer remains a passive memory layer. It helps with lookup, observation, and wrap-up, but it does not make task decisions for the agent.
