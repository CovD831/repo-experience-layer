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

## Auto-capture
Claude Code hooks are configured in `.claude/settings.json`. At session end, the Stop/SessionEnd hooks automatically scan your transcript for files read and write cache chunks when you read 3+ files with useful findings. No manual action needed.

## Troubleshooting
- **Server not connecting**: Run `explore-cache-mcp --project .` manually to check for errors
- **Hooks not firing**: Check `.claude/settings.json` has SessionStart, Stop, SessionEnd hooks
