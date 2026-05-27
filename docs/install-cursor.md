# Install explore-cache in Cursor

## Prerequisites
- Cursor IDE installed (v0.48.0+)
- Python 3.9+ with `explore-cache` package installed

## Installation

### Project-level
Add this to `.cursor/mcp.json` in your project root:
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

### Global (all projects)
Add this to `~/.cursor/mcp.json`:
```json
{
  "mcpServers": {
    "explore-cache": {
      "command": "explore-cache-mcp",
      "args": ["--project", "${workspaceFolder}"],
      "env": {}
    }
  }
}
```

## Verify
1. Restart Cursor
2. Open Settings → Tools & Integrations → MCP Tools
3. Check for green dot next to "explore-cache"
4. In chat, ask: "What tools are available from explore-cache?"

## Agent docs
Cursor agents should start from `llms.txt`, then use `docs/agent-usage.md` for the required start/wrap-up workflow.

## Notes
- Cursor does not have hook support like Claude Code. It should call `explore-workflow` at task start, then call `explore-workflow` with `auto_end: true` at session end to auto-capture.
- Or call `write` manually when you discover patterns worth preserving.
