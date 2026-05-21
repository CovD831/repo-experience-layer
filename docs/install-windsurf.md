# Install explore-cache in Windsurf

## Prerequisites
- Windsurf IDE installed
- Python 3.9+ with `explore-cache` package installed

## Installation

### Project-level
Add to `.codeium/mcp_config.json` in your project root:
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

### Global
Add to `~/.codeium/windsurf/mcp_config.json`:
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
1. Restart Windsurf
2. Check MCP panel for "explore-cache" connection status

## Notes
- Windsurf does not have hook support. Call `explore-workflow` at session end with `auto_end: true`.
