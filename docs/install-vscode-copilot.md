# Install explore-cache in VS Code with GitHub Copilot

## Prerequisites
- VS Code 1.101+
- GitHub Copilot extension installed and enabled
- Python 3.9+ with `explore-cache` package installed

## Installation

### Project-level
Add to `.vscode/mcp.json` in your project root:
```json
{
  "mcp": {
    "servers": {
      "explore-cache": {
        "type": "stdio",
        "command": "explore-cache-mcp",
        "args": ["--project", "${workspaceFolder}"],
        "env": {}
      }
    }
  }
}
```

### Global
Add to your VS Code `settings.json`:
```json
{
  "mcp": {
    "servers": {
      "explore-cache": {
        "type": "stdio",
        "command": "explore-cache-mcp",
        "args": ["--project", "${workspaceFolder}"],
        "env": {}
      }
    }
  }
}
```

## Verify
1. Restart VS Code
2. Open Copilot Chat → Agent mode
3. Ask: "What tools does explore-cache provide?"

## Notes
- VS Code Copilot does not have hook support. Call `explore-workflow` at session end with `auto_end: true`.
