# Install explore-cache in Claude Code

## Prerequisites
- Claude Code CLI installed (v2.1.1+)
- Python 3.9+ with `explore-cache` package installed

## Installation

### Project-level (recommended)
```bash
# The .mcp.json file is already configured in this project.
# Just restart Claude Code — it will auto-connect.
claude mcp list
```

### Global (all projects)
```bash
claude mcp add-json explore-cache '{"command":"explore-cache-mcp","args":["--project","."],"env":{}}' --scope user
```

## Verify
```bash
claude mcp list
```
You should see `explore-cache` with a connected status.

## Agent docs
When Claude Code needs project guidance, start from `llms.txt`, then use `docs/agent-usage.md` for client behavior and `docs/architecture.md` for implementation context.

## Auto-capture
Claude Code is the most automatic Repository Experience Layer path. Hooks configured in `.claude/settings.json` scan transcripts at Stop/SessionEnd and write cache chunks when the exploration is useful. No manual action is usually needed.

Manual `write` remains available for high-quality summaries or hook fallback.

## Troubleshooting
- **Server not connecting**: Run `explore-cache-mcp --project .` manually to check for errors
- **Hooks not firing**: Check `.claude/settings.json` has SessionStart, Stop, SessionEnd hooks
