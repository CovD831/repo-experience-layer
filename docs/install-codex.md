# Install explore-cache in OpenAI Codex

## Prerequisites
- OpenAI Codex installed
- Python 3.9+ with `explore-cache` package installed

## Shared MCP setup

### Global
Add to `~/.codex/mcp.json`:
```json
{
  "mcpServers": {
    "explore-cache": {
      "command": "explore-cache-mcp",
      "args": ["--project", "."],
      "env": {}
    }
  }
}
```

## Verify
```bash
codex mcp list
```

## Codex Desktop

Codex Desktop is the preferred Codex target for explore-cache. It can pair the MCP server with a thread heartbeat so the session quietly wraps up with `explore-workflow` and `auto_end: true`.

### One-step automation path

After MCP is installed, the preferred one-step path is to create a thread heartbeat automation for the current thread. The automation should stay in the same thread, reuse the active `session_id`, and call the heartbeat-safe wrap-up contract instead of inventing a new task flow.
With thread-scoped lifecycle enabled, Codex Desktop keeps reusing the current thread session without remembering `session_id` manually.
That same lifecycle also handles stale, wrapped, missing, or corrupt thread bindings automatically. If the current binding can no longer be reused, Desktop should silently clear it and create a fresh session for the same thread instead of getting stuck on the old one.

Recommended behavior:

1. At task start, call `explore-workflow` with the task or lookup query before reading code.
2. During work, let the agent accumulate `events`, `files`, and an optional summary.
3. Near thread idle or wrap-up, let a heartbeat-triggered follow-up in the current thread call the standardized wrap-up flow.
4. If the cache hit or auto-write is useful, show only a subtle one-line value hint with the estimated token savings for this session.

Codex Desktop should treat heartbeat as a silent best-effort orchestration layer. It should not replace agent judgment or force cache writes when evidence is weak.
Users should not need to maintain `thread_index` manually. Session reuse, stale-binding recovery, and silent wrap-up are all part of the same Desktop lifecycle.

## Codex CLI

Codex CLI uses the same MCP server, so `lookup`, `write`, `session-*`, and `explore-workflow` all work normally.

Codex CLI is a 弱自动化 fallback:

- it does not have Claude-style transcript hooks
- it does not promise Desktop-level silent wrap-up
- it should rely on `AGENTS.md` guidance to call `explore-workflow` before reading code and again with `auto_end: true` near task wrap-up

## Notes
- Codex Desktop and Codex CLI share the same MCP capabilities.
- Only Codex Desktop is expected to approximate a no-touch experience through heartbeat orchestration.
- Explore Cache remains a passive memory layer. It helps with lookup, observation, and wrap-up, but it does not make task decisions for the agent.
