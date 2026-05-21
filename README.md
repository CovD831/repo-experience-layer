# Explore Cache

Local persistent exploration cache for coding agents.

It stores code-exploration results on disk, reuses them across sessions, and uses git-aware freshness checks to avoid rereading the same parts of a repo.

Explore Cache is designed as a stable external memory layer for agents: keep the lower layer simple and non-intrusive, and make the upper layer as automatic and invisible as possible. It helps agents look up prior exploration, record useful discoveries, and reuse context without forcing a rigid thinking flow.

Automatic capture is the default direction: when useful code exploration is detected, Explore Cache should try to persist it without requiring the user to explicitly ask for `explore_cache`. Manual `write` remains the fallback and the high-quality override when the agent has a better summary to save.

## Features

- **Core**: Persist exploration chunks, reuse across sessions, git-aware freshness
- **Conflict Detection** (new): Automatically detect conflicting or duplicate exploration results
- **FTS5 Search** (new): SQLite full-text search with BM25 ranking for better query matching
- **Git Sync** (new): Export/import cache chunks between machines via compressed JSONL + manifest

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

`lookup` now supports `--inject-policy` to control which matches are safe to
inject into model context. Default is `fresh_warm_only`, which injects only
`fresh`/`warm` chunks and surfaces stale matches as suppressed candidates.
V2 also makes lookup progressively reveal chunk sections/leaves so the model
can receive only the most relevant sub-parts instead of the full body.

## Conflict detection

When writing a chunk that overlaps with existing ones, `write` returns a `candidates[]` list with potential conflicts or duplicates.

```bash
# Scan for all potential conflicts
explore-cache conflicts scan --project . --apply

# List pending conflicts
explore-cache conflicts list --project .

# Judge a specific conflict
explore-cache conflicts judge --project . \
  --relation-id rel-abc123 \
  --verdict conflicts \
  --reason "Contradictory conclusions"

# View conflict statistics
explore-cache conflicts stats --project .
```

Supported verdicts: `related`, `compatible`, `conflicts`, `duplicate`, `supersedes`, `not_conflict`.

## Git sync

Export and import cache chunks between machines using append-only compressed JSONL files.

```bash
# Export new chunks
explore-cache sync export --project .

# Check sync status
explore-cache sync status --project .

# Import chunks from another machine's sync directory
explore-cache sync import --project . --source-dir /path/to/remote/sync
```

Sync data is stored under `explore-cache/sync/`:
```
explore-cache/sync/
├── manifest.json          # Chunk index (append-only)
├── chunks/
│   ├── a3f8c1d2.jsonl.gz # Compressed chunk (content-addressed ID)
│   └── ...
└── synced.json            # Imported chunk tracking
```

## Multi-agent setup

### Installation guides

Step-by-step guides for each supported agent are in `docs/`:

| Agent | Guide |
|-------|-------|
| Claude Code | [docs/install-claude-code.md](docs/install-claude-code.md) |
| Cursor | [docs/install-cursor.md](docs/install-cursor.md) |
| Codex CLI | [docs/install-codex.md](docs/install-codex.md) |
| VS Code + Copilot | [docs/install-vscode-copilot.md](docs/install-vscode-copilot.md) |
| Windsurf | [docs/install-windsurf.md](docs/install-windsurf.md) |
| Cline / Roo Code | [docs/install-cline-roo.md](docs/install-cline-roo.md) |

### Global setup (Recommended — works in all projects)

Configure explore-cache once, use it everywhere:

```bash
# For all supported agents at once
explore-cache config --agent all --global

# Or for a specific agent
explore-cache config --agent claude-code --global
explore-cache config --agent cursor --global
```

This writes global MCP config using dynamic workspace variables
(e.g. `${CLAUDE_PROJECT_DIR}`, `${workspaceFolder}`) so the server
automatically targets whichever project you're working in.

### Per-project setup (Alternative)

If you prefer project-specific config:

```bash
explore-cache config --agent claude-code   # creates .mcp.json + .claude/settings.json
explore-cache config --agent cursor         # creates .cursor/mcp.json
# ... etc
```

### Supported agents

| Agent | Global config file | Project config file |
|-------|-------------------|---------------------|
| Claude Code | `~/.claude/settings.json` | `.mcp.json` + `.claude/settings.json` |
| Cursor | `~/.cursor/mcp.json` | `.cursor/mcp.json` |
| Windsurf | `~/.codeium/windsurf/mcp_config.json` | `.codeium/mcp_config.json` |
| GitHub Copilot / VS Code | VS Code settings.json | `.github/copilot/mcp.json` |
| Cline | VS Code globalStorage | `.cline/mcp_config.json` |
| Roo Code | VS Code globalStorage | `.roo/mcp_config.json` |
| Continue | `~/.continue/config.json` | — |
| Codex CLI | `~/.codex/mcp.json` | — |

After running `config`, **restart your agent** and verify the connection (e.g. `claude mcp list` for Claude Code).

### Codex CLI

```bash
# Global setup
explore-cache config --agent codex --global

# Verify
codex mcp list
```

Codex CLI uses the same stdio MCP server as the other agents, so it gets the same `lookup`, `write`, `resources`, and `prompts` capabilities.

## What it does

- Persists exploration chunks under `explore-cache/`
- Reuses prior exploration as cross-session memory, not a model replacement
- Scores matches by query, tags, paths, access history, and freshness
- Marks chunks stale when watched files or directories change
- Exposes `init`, `write`, `lookup`, `status`, and `invalidate`
- Provides `session-start`, `session-end`, `session-summary`, and `observe_and_maybe_write` for lightweight automation
- Automatically captures qualifying exploration from hook-derived transcripts and structured event flows
- Provides `stats` for access counts, freshness, and cache health
- Provides `report` for estimated and optional DeepSeek-validated token savings
- **Conflict detection**: Returns `candidates[]` on write when overlapping chunks exist; scan/judge CLI for managing conflict relations
- **FTS5 search**: SQLite full-text search with BM25 ranking for queries with 2+ words; automatic fallback to token scoring
- **Git sync**: Export/import cache chunks as compressed JSONL with content-addressed IDs for cross-machine sharing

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
# Global setup (recommended — works in all projects)
explore-cache config --agent claude-code --global

# Per-project setup (alternative)
explore-cache config --agent claude-code

# Or for all agents:
explore-cache config --agent all --global
```

**Step 3** — restart your agent and verify:

```bash
claude mcp list
```

After restarting, the following MCP capabilities become available:

| Tool | Purpose |
|------|---------|
| `lookup` | Search cache for code exploration results |
| `write` | Persist exploration findings (returns `candidates[]` on overlap) |
| `session-start` / `session-end` | Track session context |
| `session-summary` | Get session recap |
| `status` | Cache health and chunk count |
| `stats` | Access patterns and freshness |
| `invalidate` | Mark chunks stale or delete |
| `observe_and_maybe_write` | Auto-manage session lifecycle |
| `explore-workflow` | High-level workflow for lookup + session tracking + optional auto-write |
| `conflicts` | Scan, list, judge, and compare conflict relations |
| `sync` | Export/import/cache sync status |

In addition to tools, the server now exposes:

| Capability | Purpose |
|-----------|---------|
| `resources/list` / `resources/read` | Browse chunk, session, and cache status resources |
| `prompts/list` / `prompts/get` | Reuse built-in workflow prompts for startup lookup, wrap-up, and invalidation |
| `notifications/message` / `notifications/progress` | Surface logs and progress updates during longer MCP operations |

### Mode 2: SessionStart hook (lightweight, query on startup)

On each Claude Code session start, automatically lookup cached entries matching your task.

At session stop/end, hook-derived transcript signals can also trigger conservative auto-capture. This path is intentionally high-precision: it prefers skipping weak evidence over creating noisy chunks, and silently degrades back to reminder/manual-write behavior when confidence is low.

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
├── core.py              # Core ExploreCache: read, write, lookup, staleness
├── cli.py               # CLI entry point (explore-cache command)
├── mcp_entry.py         # MCP server entry point (explore-cache-mcp command)
├── mcp_server.py        # Full JSON-RPC 2.0 stdio server
├── mcp_adapter.py       # Thin dataclass wrapper for other frameworks
├── relations.py         # Conflict detection and relation management
├── sync.py              # Git sync: export/import via compressed JSONL
├── storage/
│   ├── __init__.py      # Re-exports from legacy
│   ├── legacy.py        # File-based chunk storage (JSON + markdown)
│   └── sqlite_store.py  # SQLite + FTS5 full-text search layer
├── git_utils.py         # Git-aware freshness checks
├── security.py          # Sanitization helpers
└── deepseek.py          # Optional DeepSeek validation
```

**Storage layers**: The file-based storage (`storage/legacy.py`) remains the source of truth. SQLite (`storage/sqlite_store.py`) is an optional search acceleration layer that syncs from the file index. If SQLite is unavailable, `lookup()` automatically falls back to token-based scoring.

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
