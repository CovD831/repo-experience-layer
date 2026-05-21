# Install explore-cache in OpenAI Codex CLI

## Prerequisites
- OpenAI Codex CLI installed
- Python 3.9+ with `explore-cache` package installed

## Installation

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

## Notes
- Codex CLI does not have hook support. The `AGENTS.md` file in this project guides Codex to use `explore-workflow` or `lookup` before reading code.
