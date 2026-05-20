"""Generate agent-specific MCP configuration files."""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

# Agent configuration templates
AGENT_CONFIGS: dict[str, dict[str, Any]] = {
    "claude-code": {
        "files": {
            ".mcp.json": lambda: {
                "mcpServers": {
                    "explore-cache": {
                        "command": "explore-cache-mcp",
                        "args": ["--project", "."],
                        "env": {},
                        "disabled": False,
                        "autoApprove": [],
                    }
                }
            },
            ".claude/settings.json": lambda: {
                "enabledMcpjsonServers": ["explore-cache"]
            },
        },
        "instructions": [
            "✅ Generated `.mcp.json` — defines the MCP server",
            "✅ Updated `.claude/settings.json` — approved the server",
            "",
            "Next steps:",
            "  1. Restart Claude Code",
            "  2. Run `claude mcp list` to verify connection",
        ],
    },
    "cursor": {
        "files": {
            ".cursor/mcp.json": lambda: {
                "mcpServers": {
                    "explore-cache": {
                        "command": "explore-cache-mcp",
                        "args": ["--project", "."],
                        "env": {},
                    }
                }
            }
        },
        "instructions": [
            "✅ Generated `.cursor/mcp.json`",
            "",
            "Next steps:",
            "  1. Restart Cursor",
            "  2. Open Cursor Settings → MCP → verify 'explore-cache' is connected",
        ],
    },
    "windsurf": {
        "files": {
            ".codeium/mcp_config.json": lambda: {
                "mcpServers": {
                    "explore-cache": {
                        "command": "explore-cache-mcp",
                        "args": ["--project", "."],
                        "env": {},
                    }
                }
            }
        },
        "instructions": [
            "✅ Generated `.codeium/mcp_config.json`",
            "",
            "Next steps:",
            "  1. Restart Windsurf",
            "  2. Check MCP panel for 'explore-cache' connection status",
        ],
    },
    "copilot": {
        "files": {
            ".github/copilot/mcp.json": lambda: {
                "servers": {
                    "explore-cache": {
                        "type": "stdio",
                        "command": "explore-cache-mcp",
                        "args": ["--project", "."],
                    }
                }
            }
        },
        "instructions": [
            "✅ Generated `.github/copilot/mcp.json`",
            "",
            "Next steps:",
            "  1. Restart VS Code with GitHub Copilot",
            "  2. Check Copilot MCP settings for 'explore-cache'",
        ],
    },
    "all": {
        "files": {},  # Populated dynamically
        "instructions": [],  # Populated dynamically
    },
}


def _merge_settings(existing: dict, updates: dict) -> dict:
    """Merge updates into existing settings, preserving user customizations."""
    result = dict(existing)
    for key, value in updates.items():
        if key in result and isinstance(result[key], dict) and isinstance(value, dict):
            result[key] = _merge_settings(result[key], value)
        elif key == "enabledMcpjsonServers" and isinstance(result.get(key), list):
            # Merge server approval lists
            merged = list(result[key])
            for server in value:
                if server not in merged:
                    merged.append(server)
            result[key] = merged
        else:
            result[key] = value
    return result


def generate_config(agent: str, project_dir: str = ".") -> list[str]:
    """Generate configuration files for the specified agent."""
    output_lines: list[str] = []
    project_path = Path(project_dir).resolve()

    if agent == "all":
        # Generate for all supported agents
        for agent_name in AGENT_CONFIGS:
            if agent_name == "all":
                continue
            output_lines.append(f"\n{'='*60}")
            output_lines.append(f"  {agent_name.upper()}")
            output_lines.append(f"{'='*60}")
            output_lines.extend(generate_config(agent_name, project_dir))
        return output_lines

    if agent not in AGENT_CONFIGS:
        supported = ", ".join(AGENT_CONFIGS.keys())
        return [f"❌ Unknown agent: {agent}", f"Supported agents: {supported}"]

    config = AGENT_CONFIGS[agent]

    for rel_path, config_fn in config["files"].items():
        abs_path = project_path / rel_path
        config_data = config_fn()

        # Create parent directories
        abs_path.parent.mkdir(parents=True, exist_ok=True)

        # Merge with existing config if file exists
        if abs_path.exists():
            try:
                with open(abs_path, encoding="utf-8") as f:
                    existing = json.load(f)
                config_data = _merge_settings(existing, config_data)
            except (json.JSONDecodeError, OSError):
                pass  # Use new config if existing is invalid

        # Write config
        with open(abs_path, "w", encoding="utf-8") as f:
            json.dump(config_data, f, indent=2, ensure_ascii=False)
            f.write("\n")

        output_lines.append(f"✅ {rel_path}")

    # Add instructions
    output_lines.append("")
    output_lines.extend(config["instructions"])

    return output_lines
