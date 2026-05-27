# Install explore-cache in Cline / Roo Code

## Prerequisites
- VS Code with Cline or Roo Code extension installed
- Python 3.9+ with `explore-cache` package installed

## Installation

### Cline
Add to `.cline/mcp_config.json` (project) or global settings:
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

### Roo Code
Add to `.roo/mcp_config.json` (project) or global settings:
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
1. Restart Cline / Roo Code
2. Check MCP settings for "explore-cache" connection

## Agent docs
Cline and Roo Code agents should start from `llms.txt`, then use `docs/agent-usage.md` for the required start/wrap-up workflow.

## Notes
- Neither Cline nor Roo Code has hook support. Call `explore-workflow` at task start, then call it again at session end with `auto_end: true` when reusable understanding was formed.
