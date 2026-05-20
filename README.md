# Explore Cache

Local persistent exploration cache for coding agents.

It stores code-exploration results on disk, reuses them across sessions, and uses git-aware freshness checks to avoid rereading the same parts of a repo.

## Install

```bash
python3 -m pip install -e .
```

Requires Python 3.7+.

## Quick start

```bash
explore-cache init --project /path/to/repo
explore-cache write --project /path/to/repo \
  --task "fix login flow" \
  --files src/auth/login.ts src/auth/session.ts \
  --tags auth login \
  --summary "Auth logic is centered in src/auth"
explore-cache lookup --project /path/to/repo --query "login redirect bug"
explore-cache stats --project /path/to/repo
explore-cache report --project /path/to/repo
```

## Multi-agent setup

Generate configuration for your coding agent in one command:

```bash
# For Claude Code
explore-cache config --agent claude-code

# For Cursor
explore-cache config --agent cursor

# For Windsurf
explore-cache config --agent windsurf

# For GitHub Copilot
explore-cache config --agent copilot

# Generate for all supported agents at once
explore-cache config --agent all
```

This creates the correct MCP config file for each agent and updates approval settings where needed.

### Supported agents

| Agent | Config file generated |
|-------|----------------------|
| Claude Code | `.mcp.json` + `.claude/settings.json` |
| Cursor | `.cursor/mcp.json` |
| Windsurf | `.codeium/mcp_config.json` |
| GitHub Copilot | `.github/copilot/mcp.json` |

After running `config`, **restart your agent** and verify the connection (e.g. `claude mcp list` for Claude Code).

## What it does

- Persists exploration chunks under `explore-cache/`
- Scores matches by query, tags, paths, access history, and freshness
- Marks chunks stale when watched files or directories change
- Exposes `init`, `write`, `lookup`, `status`, and `invalidate`
- Provides `stats` for access counts, freshness, and cache health
- Provides `report` for estimated and optional DeepSeek-validated token savings

## Integration modes

Explore-cache supports three integration levels. Use whichever fits your workflow:

### Mode 1: MCP Server (recommended, full project access)

A complete stdio MCP server that any MCP client (Claude Code, Cursor, etc.) can use.

**Step 1** — install the package:

```bash
python3 -m pip install -e .
```

**Step 2** — generate config for your agent:

```bash
# Claude Code
explore-cache config --agent claude-code

# Or for all agents:
explore-cache config --agent all
```

**Step 3** — restart your agent and verify:

```bash
claude mcp list
```

After restarting, the following tools become available:

| Tool | Purpose |
|------|---------|
| `lookup` | Search cache for code exploration results |
| `write` | Persist exploration findings |
| `session-start` / `session-end` | Track session context |
| `session-summary` | Get session recap |
| `status` | Cache health and chunk count |
| `stats` | Access patterns and freshness |
| `invalidate` | Mark chunks stale or delete |
| `observe_and_maybe_write` | Auto-manage session lifecycle |

### Mode 2: SessionStart hook (lightweight, query on startup)

On each Claude Code session start, automatically lookup cached entries matching your task.

Add to `~/.claude/settings.json` or project `.claude/settings.json`:

```json
{
  "hooks": {
    "SessionStart": [
      {
        "matcher": "*",
        "hooks": [
          {
            "type": "command",
            "command": "explore-cache lookup --project \"$PWD\" --query \"$CLAUDE_USER_INPUT\" 2>/dev/null || true",
            "timeout": 10
          }
        ]
      }
    ]
  }
}
```

At the end of a useful exploration session, write a chunk:

```bash
explore-cache write \
  --project . \
  --task "current task" \
  --files src/auth/login.ts src/auth/session.ts \
  --tags auth login \
  --summary "Short architecture note"
```

### Mode 3: MCP Adapter (programmatic, for other frameworks)

If you're building on a different MCP framework (not Claude Code's built-in stdio), `ExploreCacheMCPAdapter` in `explore_cache/mcp_adapter.py` wraps the core `ExploreCache` in a simple dataclass:

```python
from explore_cache.mcp_adapter import ExploreCacheMCPAdapter

adapter = ExploreCacheMCPAdapter(project="/path/to/repo")
adapter.lookup("login authentication")
adapter.write(task="fix login", files=["src/auth/login.ts"], summary="...")
```

This is **not** a standalone server — it's a thin wrapper for embedding into other MCP frameworks or CLI tools.

## Architecture

```
explore_cache/
├── core.py           # Core ExploreCache: read, write, lookup, staleness
├── cli.py            # CLI entry point (explore-cache command)
├── mcp_entry.py      # MCP server entry point (explore-cache-mcp command)
├── mcp_server.py     # Full JSON-RPC 2.0 stdio server
├── mcp_adapter.py    # Thin dataclass wrapper for other frameworks
├── storage.py        # File-based chunk storage
├── git_utils.py      # Git-aware freshness checks
├── security.py       # Sanitization helpers
└── deepseek.py       # Optional DeepSeek validation
```

**MCP server vs adapter relationship**: `mcp_server.py` is the primary integration — it speaks JSON-RPC 2.0 over stdio. `mcp_adapter.py` is a fallback thin wrapper for cases where you need to embed ExploreCache into a non-stdio MCP framework. You typically only need the server.

## Automatic sessions

```bash
session_id=$(explore-cache session-start --project . --task "inspect module" | jq -r .session_id)
explore-cache lookup --project . --query "module hello" --session-id "$session_id"
explore-cache session-end --project . --session-id "$session_id" --files src/mod.py --summary "Module contains hello"
explore-cache session-show --project . --session-id "$session_id"
```

## DeepSeek report

`report` supports an optional DeepSeek check:

```bash
export DEEPSEEK_API_KEY=...
explore-cache report --project . --deepseek-api-key "$DEEPSEEK_API_KEY"
```
