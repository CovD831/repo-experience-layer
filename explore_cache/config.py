"""Generate agent-specific MCP configuration files (project-level and global)."""
from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path
from typing import Any

try:
    import tomllib
except ModuleNotFoundError:  # pragma: no cover - Python < 3.11
    tomllib = None


# ── Project-level configuration templates ──────────────────────────────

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
                        "autoApprove": [
                            "lookup",
                            "status",
                            "session-summary",
                            "session-show",
                            "session-start",
                            "session-event",
                            "explore-workflow",
                            "observe_and_maybe_write",
                            "write",
                        ],
                    }
                }
            },
            ".claude/settings.json": lambda: {
                "enabledMcpjsonServers": ["explore-cache"],
                "hooks": {
                    "SessionStart": [
                        {
                            "matcher": "*",
                            "hooks": [
                                {
                                    "type": "command",
                                    "command": "python3 -m explore_cache.claude_hooks",
                                }
                            ],
                        }
                    ],
                    "UserPromptSubmit": [
                        {
                            "matcher": "*",
                            "hooks": [
                                {
                                    "type": "command",
                                    "command": "python3 -m explore_cache.claude_hooks",
                                }
                            ],
                        }
                    ],
                    "Stop": [
                        {
                            "matcher": "*",
                            "hooks": [
                                {
                                    "type": "command",
                                    "command": "python3 -m explore_cache.claude_hooks",
                                }
                            ],
                        }
                    ],
                    "SessionEnd": [
                        {
                            "matcher": "*",
                            "hooks": [
                                {
                                    "type": "command",
                                    "command": "python3 -m explore_cache.claude_hooks",
                                }
                            ],
                        }
                    ],
                    "PreToolUse": [
                        {
                            "matcher": "write",
                            "hooks": [
                                {
                                    "type": "command",
                                    "command": "python3 -m explore_cache.claude_hooks",
                                }
                            ],
                        }
                    ],
                },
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
    "cline": {
        "files": {
            ".cline/mcp_config.json": lambda: {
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
            "✅ Generated `.cline/mcp_config.json`",
            "",
            "Next steps:",
            "  1. Restart Cline",
            "  2. Verify 'explore-cache' is connected",
        ],
    },
    "roo": {
        "files": {
            ".roo/mcp_config.json": lambda: {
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
            "✅ Generated `.roo/mcp_config.json`",
            "",
            "Next steps:",
            "  1. Restart Roo Code",
            "  2. Verify 'explore-cache' is connected",
        ],
    },
    "all": {
        "files": {},
        "instructions": [],
    },
    "codex": {
        "files": {},
        "instructions": [
            "✅ Codex CLI uses the global config only",
            "",
            "Next steps:",
            "  1. Run `explore-cache config --agent codex --global`",
            "  2. Restart Codex CLI or Codex Desktop",
            "  3. Run `codex mcp list` to verify connection",
            "  4. For Codex/Desktop lifecycle calls, pass explicit `thread_id` and `lifecycle_phase` to `explore-workflow`",
            "  5. Use `lifecycle_phase=task_start` for new threads and `lifecycle_phase=wrap_up` for silent wrap-up",
        ],
    },
    "codex-desktop": {
        "files": {},
        "instructions": [
            "✅ Codex Desktop uses the same global MCP config as Codex CLI",
            "",
            "Next steps:",
            "  1. Run `explore-cache config --agent codex --global` if MCP is not installed yet",
            "  2. Call `explore-workflow` with explicit `thread_id` and `lifecycle_phase=task_start` before reading code",
            "  3. Continue same-thread work with `lifecycle_phase=observe`; the server will reuse the bound `session_id`",
            "  4. Trigger silent wrap-up with `thread_id` and `lifecycle_phase=wrap_up` instead of relying on hidden metadata",
            "  5. Treat heartbeat/follow-up as orchestration only; the MCP server owns session reuse and reset",
        ],
    },
    "codex-desktop-automation": {
        "files": {},
        "instructions": [
            "✅ Codex Desktop automation install path is ready",
            "",
            "Next steps:",
            "  1. Make sure MCP is already installed with `explore-cache config --agent codex --global`",
            "  2. Create a thread heartbeat automation for the current thread",
            "  3. Keep the automation in the same thread so it can reuse the active session_id",
            "  4. Use the heartbeat as a one-step follow-up install path for silent wrap-up",
            "  5. Re-run this installer to refresh the automation instead of creating duplicates",
        ],
    },
}

# ── Global configuration definitions ───────────────────────────────────

def _vscode_settings_path() -> Path:
    """VS Code global settings.json (platform-specific)."""
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "Code" / "User" / "settings.json"
    elif sys.platform == "linux":
        return Path.home() / ".config" / "Code" / "User" / "settings.json"
    else:
        return Path(os.environ.get("APPDATA", "")) / "Code" / "User" / "settings.json"


def _cline_global_path() -> Path:
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "Code" / "User" / "globalStorage" / "saoudrizwan.claude-dev" / "settings" / "cline_mcp_settings.json"
    return Path.home() / ".config" / "Code" / "User" / "globalStorage" / "saoudrizwan.claude-dev" / "settings" / "cline_mcp_settings.json"


def _roo_global_path() -> Path:
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "Code" / "User" / "globalStorage" / "rooveterinaryinc.roo-cline" / "settings" / "mcp_settings.json"
    return Path.home() / ".config" / "Code" / "User" / "globalStorage" / "rooveterinaryinc.roo-cline" / "settings" / "mcp_settings.json"


def _mcp_server_entry(variable: str) -> dict:
    """Standard mcpServers format entry."""
    return {
        "mcpServers": {
            "explore-cache": {
                "command": "explore-cache-mcp",
                "args": ["--project", variable],
                "env": {},
                "disabled": False,
                "autoApprove": [],
            }
        }
    }


def _vscode_mcp_entry(variable: str) -> dict:
    """VS Code mcp.servers format (nested inside settings.json)."""
    return {
        "mcp": {
            "servers": {
                "explore-cache": {
                    "type": "stdio",
                    "command": "explore-cache-mcp",
                    "args": ["--project", variable],
                    "env": {},
                }
            }
        }
    }


def _continue_mcp_entry(variable: str) -> dict:
    """Continue.dev format with transport wrapper."""
    return {
        "mcpServers": {
            "explore-cache": {
                "transport": {
                    "type": "stdio",
                    "command": "explore-cache-mcp",
                    "args": ["--project", variable],
                },
                "env": {},
            }
        }
    }


def _codex_mcp_entry(variable: str) -> dict:
    """Codex config.toml format."""
    return {
        "mcp_servers": {
            "explore-cache": {
                "type": "stdio",
                "command": "explore-cache-mcp",
                "args": ["--project", variable],
            }
        }
    }


GLOBAL_AGENT_CONFIGS: dict[str, dict] = {
    "claude-code": {
        "path": lambda: Path.home() / ".claude" / "settings.json",
        "format": "mcpServers",
        "variable": "${CLAUDE_PROJECT_DIR}",
        "restart_hint": "Restart Claude Code",
        "verify_cmd": "claude mcp list",
    },
    "cursor": {
        "path": lambda: Path.home() / ".cursor" / "mcp.json",
        "format": "mcpServers",
        "variable": "${workspaceFolder}",
        "restart_hint": "Restart Cursor",
        "verify_cmd": "Cursor Settings → MCP",
    },
    "windsurf": {
        "path": lambda: Path.home() / ".codeium" / "windsurf" / "mcp_config.json",
        "format": "mcpServers",
        "variable": "${workspaceFolder}",
        "restart_hint": "Restart Windsurf",
        "verify_cmd": "MCP panel",
    },
    "copilot": {
        "path": _vscode_settings_path,
        "format": "mcp.servers",
        "variable": "${workspaceFolder}",
        "restart_hint": "Restart VS Code",
        "verify_cmd": "Copilot MCP settings",
    },
    "cline": {
        "path": _cline_global_path,
        "format": "mcpServers",
        "variable": "${workspaceFolder}",
        "restart_hint": "Restart Cline",
        "verify_cmd": "Cline MCP settings",
    },
    "roo": {
        "path": _roo_global_path,
        "format": "mcpServers",
        "variable": "${workspaceFolder}",
        "restart_hint": "Restart Roo Code",
        "verify_cmd": "Roo MCP settings",
    },
    "continue": {
        "path": lambda: Path.home() / ".continue" / "config.json",
        "format": "continue",
        "variable": "${workspaceFolder}",
        "restart_hint": "Restart Continue",
        "verify_cmd": "Continue MCP settings",
    },
    "codex": {
        "path": lambda: Path.home() / ".codex" / "config.toml",
        "format": "codex.toml",
        "variable": "${workspaceFolder}",
        "restart_hint": "Restart Codex CLI",
        "verify_cmd": "codex mcp list",
    },
}


# ── Merge helper ───────────────────────────────────────────────────────

def _merge_settings(existing: dict, updates: dict) -> dict:
    """Merge updates into existing settings, preserving user customizations."""
    result = dict(existing)
    for key, value in updates.items():
        if key == "hooks" and isinstance(result.get(key), dict) and isinstance(value, dict):
            result[key] = _merge_hooks(result[key], value)
        elif key in result and isinstance(result[key], dict) and isinstance(value, dict):
            result[key] = _merge_settings(result[key], value)
        elif key == "enabledMcpjsonServers" and isinstance(result.get(key), list):
            merged = list(result[key])
            for server in value:
                if server not in merged:
                    merged.append(server)
            result[key] = merged
        else:
            result[key] = value
    return result


def _merge_hooks(existing: dict[str, Any], updates: dict[str, Any]) -> dict[str, Any]:
    """Append hook definitions by event while avoiding duplicates."""
    merged: dict[str, Any] = {}
    for event_name, entries in existing.items():
        merged[event_name] = list(entries) if isinstance(entries, list) else entries

    for event_name, entries in updates.items():
        current = merged.get(event_name, [])
        if not isinstance(current, list):
            current = []
        incoming = list(entries) if isinstance(entries, list) else []
        combined = current[:]
        for entry in incoming:
            if entry not in combined:
                combined.append(entry)
        merged[event_name] = combined

    return merged


# ── Global config generation ───────────────────────────────────────────

def _write_mcp_servers_file(config_path: Path, server_entry: dict) -> tuple[bool, str]:
    """Write or merge mcpServers into a standalone JSON file.

    Returns (success, message).
    """
    config_path.parent.mkdir(parents=True, exist_ok=True)

    existing: dict[str, Any] = {}
    if config_path.exists():
        try:
            with open(config_path, encoding="utf-8") as f:
                existing = json.load(f)
        except (json.JSONDecodeError, OSError):
            pass

    merged_mcp = dict(existing.get("mcpServers", {}))
    for name, cfg in server_entry["mcpServers"].items():
        merged_mcp[name] = cfg

    merged = dict(existing)
    merged["mcpServers"] = merged_mcp

    with open(config_path, "w", encoding="utf-8") as f:
        json.dump(merged, f, indent=2, ensure_ascii=False)
        f.write("\n")

    return True, ""


def _write_vscode_settings(config_path: Path, server_entry: dict) -> tuple[bool, str]:
    """Write or merge into VS Code settings.json (mcp.servers nested format)."""
    config_path.parent.mkdir(parents=True, exist_ok=True)

    existing: dict[str, Any] = {}
    if config_path.exists():
        try:
            with open(config_path, encoding="utf-8") as f:
                existing = json.load(f)
        except (json.JSONDecodeError, OSError):
            pass

    existing_mcp = existing.get("mcp", {}).get("servers", {})
    for name, cfg in server_entry["mcp"]["servers"].items():
        existing_mcp[name] = cfg

    if "mcp" not in existing:
        existing["mcp"] = {}
    existing["mcp"]["servers"] = existing_mcp

    with open(config_path, "w", encoding="utf-8") as f:
        json.dump(existing, f, indent=2, ensure_ascii=False)
        f.write("\n")

    return True, ""


def _write_continue_config(config_path: Path, server_entry: dict) -> tuple[bool, str]:
    """Write or merge into Continue.dev config.json (transport wrapper format)."""
    config_path.parent.mkdir(parents=True, exist_ok=True)

    existing: dict[str, Any] = {}
    if config_path.exists():
        try:
            with open(config_path, encoding="utf-8") as f:
                existing = json.load(f)
        except (json.JSONDecodeError, OSError):
            pass

    existing_mcp = existing.get("mcpServers", {})
    for name, cfg in server_entry["mcpServers"].items():
        existing_mcp[name] = cfg

    existing["mcpServers"] = existing_mcp

    with open(config_path, "w", encoding="utf-8") as f:
        json.dump(existing, f, indent=2, ensure_ascii=False)
        f.write("\n")

    return True, ""


def _toml_value(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        return repr(value)
    if isinstance(value, str):
        escaped = value.replace("\\", "\\\\").replace('"', '\\"')
        return f'"{escaped}"'
    if isinstance(value, list):
        return "[" + ", ".join(_toml_value(item) for item in value) + "]"
    raise TypeError(f"Unsupported TOML value: {value!r}")


_TOML_BARE_KEY_RE = re.compile(r"^[A-Za-z0-9_-]+$")


def _toml_key(key: str) -> str:
    if _TOML_BARE_KEY_RE.match(key):
        return key
    escaped = key.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def _merge_codex_toml(existing: dict[str, Any], server_entry: dict[str, Any]) -> dict[str, Any]:
    result = dict(existing)
    mcp_servers = dict(result.get("mcp_servers", {}))
    for name, cfg in server_entry["mcp_servers"].items():
        merged_cfg = dict(mcp_servers.get(name, {}))
        merged_cfg.update(cfg)
        mcp_servers[name] = merged_cfg
    result["mcp_servers"] = mcp_servers
    return result


def _render_codex_toml(data: dict[str, Any]) -> str:
    lines: list[str] = []

    for key, value in data.items():
        if key == "mcp_servers" or isinstance(value, dict):
            continue
        lines.append(f"{key} = {_toml_value(value)}")

    if lines:
        lines.append("")

    for key, value in data.items():
        if not isinstance(value, dict):
            continue
        if key == "mcp_servers":
            continue
        for child_key, child_value in value.items():
            if not isinstance(child_value, dict):
                continue
            lines.append(f"[{_toml_key(key)}.{_toml_key(child_key)}]")
            for item_key, item_value in child_value.items():
                if isinstance(item_value, dict):
                    continue
                lines.append(f"{item_key} = {_toml_value(item_value)}")
            lines.append("")

    mcp_servers = data.get("mcp_servers", {})
    if isinstance(mcp_servers, dict):
        for server_name, server_cfg in mcp_servers.items():
            if not isinstance(server_cfg, dict):
                continue
            lines.append(f"[mcp_servers.{_toml_key(server_name)}]")
            for item_key, item_value in server_cfg.items():
                if isinstance(item_value, dict):
                    continue
                lines.append(f"{item_key} = {_toml_value(item_value)}")
            lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def _write_codex_toml(config_path: Path, server_entry: dict) -> tuple[bool, str]:
    """Write or merge Codex MCP config into config.toml."""
    config_path.parent.mkdir(parents=True, exist_ok=True)

    existing: dict[str, Any] = {}
    if config_path.exists() and tomllib is not None:
        try:
            existing = tomllib.loads(config_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            existing = {}

    merged = _merge_codex_toml(existing, server_entry)
    config_path.write_text(_render_codex_toml(merged), encoding="utf-8")
    return True, ""


def generate_global_config(agent: str) -> list[str]:
    """Generate global MCP configuration for the specified agent(s).

    Writes to the agent's global config file, merging with existing settings.
    """
    output_lines: list[str] = []

    agents_to_process: list[str]
    if agent == "all":
        agents_to_process = list(GLOBAL_AGENT_CONFIGS.keys())
    elif agent in GLOBAL_AGENT_CONFIGS:
        agents_to_process = [agent]
    else:
        supported = ", ".join(GLOBAL_AGENT_CONFIGS.keys())
        return [f"❌ Unknown agent: {agent}", f"Supported agents: {supported}"]

    for agent_name in agents_to_process:
        cfg = GLOBAL_AGENT_CONFIGS[agent_name]
        config_path = cfg["path"]()
        variable = cfg["variable"]

        # Generate server entry based on format
        if cfg["format"] == "mcp.servers":
            server_entry = _vscode_mcp_entry(variable)
        elif cfg["format"] == "continue":
            server_entry = _continue_mcp_entry(variable)
        elif cfg["format"] == "codex.toml":
            server_entry = _codex_mcp_entry(variable)
        else:
            server_entry = _mcp_server_entry(variable)

        # Write config based on format
        if cfg["format"] == "mcp.servers":
            success, msg = _write_vscode_settings(config_path, server_entry)
        elif cfg["format"] == "continue":
            success, msg = _write_continue_config(config_path, server_entry)
        elif cfg["format"] == "codex.toml":
            success, msg = _write_codex_toml(config_path, server_entry)
        elif cfg["format"] == "mcpServers":
            success, msg = _write_mcp_servers_file(config_path, server_entry)
        else:
            output_lines.append(f"❌ {agent_name}: unknown format '{cfg['format']}'")
            continue

        if success:
            rel_display = str(config_path).replace(str(Path.home()), "~")
            output_lines.append(f"✅ {agent_name}: {rel_display}")
        else:
            output_lines.append(f"❌ {agent_name}: {msg}")

    # Add summary instructions
    output_lines.append("")
    output_lines.append("Next steps:")
    output_lines.append(f"  1. Restart your agent(s)")
    output_lines.append(f"  2. Verify MCP connection")
    output_lines.append(f"  3. The server works in every project via dynamic workspace variables")
    if agent == "codex":
        output_lines.append(f"  4. Codex/Desktop should pass explicit `thread_id` and `lifecycle_phase` to `explore-workflow`")
        output_lines.append(f"  5. Use `lifecycle_phase=task_start` for lookup and `lifecycle_phase=wrap_up` for silent wrap-up")

    return output_lines


# ── Project-level config generation ────────────────────────────────────

def generate_config(agent: str, project_dir: str = ".", global_mode: bool = False) -> list[str]:
    """Generate configuration files for the specified agent.

    If global_mode is True, also generates global config after project-level.
    """
    output_lines: list[str] = []
    project_path = Path(project_dir).resolve()

    if agent == "all":
        for agent_name in AGENT_CONFIGS:
            if agent_name == "all":
                continue
            output_lines.append(f"\n{'='*60}")
            output_lines.append(f"  {agent_name.upper()}")
            output_lines.append(f"{'='*60}")
            output_lines.extend(generate_config(agent_name, project_dir, global_mode=False))

        if global_mode:
            output_lines.append("")
            output_lines.append("=" * 60)
            output_lines.append("  GLOBAL CONFIG")
            output_lines.append("=" * 60)
            output_lines.extend(generate_global_config("all"))

        return output_lines

    if agent not in AGENT_CONFIGS:
        supported = ", ".join(AGENT_CONFIGS.keys())
        return [f"❌ Unknown agent: {agent}", f"Supported agents: {supported}"]

    config = AGENT_CONFIGS[agent]

    for rel_path, config_fn in config["files"].items():
        abs_path = project_path / rel_path
        config_data = config_fn()

        abs_path.parent.mkdir(parents=True, exist_ok=True)

        if abs_path.exists():
            try:
                with open(abs_path, encoding="utf-8") as f:
                    existing = json.load(f)
                config_data = _merge_settings(existing, config_data)
            except (json.JSONDecodeError, OSError):
                pass

        with open(abs_path, "w", encoding="utf-8") as f:
            json.dump(config_data, f, indent=2, ensure_ascii=False)
            f.write("\n")

        output_lines.append(f"✅ {rel_path}")

    output_lines.append("")
    output_lines.extend(config["instructions"])

    if global_mode and agent in GLOBAL_AGENT_CONFIGS:
        output_lines.append("")
        output_lines.extend(generate_global_config(agent))

    return output_lines
