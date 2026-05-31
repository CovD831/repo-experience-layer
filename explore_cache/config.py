"""Generate agent-specific MCP configuration files (project-level and global)."""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from importlib import resources
import shutil
from typing import Any

try:
    import tomllib
except ModuleNotFoundError:  # pragma: no cover - Python < 3.11
    tomllib = None




def _asset_text(*parts: str) -> str:
    """Read bundled text assets used by config generators."""
    return resources.files("explore_cache").joinpath("assets", *parts).read_text(encoding="utf-8")


def _codex_skill_files() -> dict[str, Any]:
    return {
        ".codex/skills/explore-cache/SKILL.md": lambda: _asset_text("skills", "explore-cache", "SKILL.md"),
    }


def _write_config_payload(abs_path: Path, config_data: Any) -> None:
    if isinstance(config_data, str):
        abs_path.write_text(config_data, encoding="utf-8")
        if not config_data.endswith("\n"):
            with abs_path.open("a", encoding="utf-8") as f:
                f.write("\n")
        return
    with open(abs_path, "w", encoding="utf-8") as f:
        json.dump(config_data, f, indent=2, ensure_ascii=False)
        f.write("\n")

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
        "files": _codex_skill_files(),
        "instructions": [
            "✅ Generated `.codex/skills/explore-cache/SKILL.md` — Codex Skill behavior guide",
            "✅ Codex CLI/Desktop still uses global MCP config for the server",
            "",
            "Next steps:",
            "  1. Run `explore-cache config --agent codex --global` to install the MCP server",
            "  2. Restart Codex CLI or Codex Desktop",
            "  3. Run `codex mcp list` to verify connection",
            "  4. The generated Skill guides Codex to prefer `explore-workflow` at task start and wrap-up",
            "  5. For Desktop lifecycle calls, pass explicit `thread_id` and `lifecycle_phase` when available",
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
    "codex-plugin": {
        "files": {},
        "instructions": [
            "✅ Codex plugin bundle can be generated with `explore-cache config --agent codex-plugin`",
            "",
            "Next steps:",
            "  1. Enable `plugins/explore-cache` in Codex",
            "  2. Keep global MCP installed with `explore-cache config --agent codex --global`",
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



def _copy_asset_tree(asset_dir: str, destination: Path) -> list[str]:
    """Copy a bundled asset directory and return written relative paths."""
    src = resources.files("explore_cache").joinpath("assets", asset_dir)
    if destination.exists():
        shutil.rmtree(destination)
    shutil.copytree(src, destination)
    return sorted(str(path.relative_to(destination)) for path in destination.rglob("*") if path.is_file())


def _codex_marketplace_entry() -> dict[str, Any]:
    return {
        "name": "explore-cache",
        "source": {
            "source": "local",
            "path": "./plugins/explore-cache",
        },
        "policy": {
            "installation": "AVAILABLE",
            "authentication": "ON_INSTALL",
        },
        "category": "Productivity",
    }


def generate_codex_marketplace(project_dir: str = ".") -> list[str]:
    """Generate or update a repo-local Codex marketplace entry."""
    project_path = Path(project_dir).resolve()
    marketplace_path = project_path / ".agents" / "plugins" / "marketplace.json"
    marketplace_path.parent.mkdir(parents=True, exist_ok=True)

    payload: dict[str, Any] = {
        "name": "explore-cache-local",
        "interface": {"displayName": "Repository Experience Layer Local"},
        "plugins": [],
    }
    if marketplace_path.exists():
        try:
            existing = json.loads(marketplace_path.read_text(encoding="utf-8"))
            if isinstance(existing, dict):
                payload.update(existing)
        except (OSError, json.JSONDecodeError):
            pass
    payload.setdefault("name", "explore-cache-local")
    payload.setdefault("interface", {"displayName": "Repository Experience Layer Local"})
    if not isinstance(payload.get("plugins"), list):
        payload["plugins"] = []

    entry = _codex_marketplace_entry()
    replaced = False
    for index, item in enumerate(payload["plugins"]):
        if isinstance(item, dict) and item.get("name") == entry["name"]:
            payload["plugins"][index] = entry
            replaced = True
            break
    if not replaced:
        payload["plugins"].append(entry)

    marketplace_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    action = "Updated" if replaced else "Generated"
    return [
        f"✅ {action} `.agents/plugins/marketplace.json`",
        "✅ Added repo-local `explore-cache` marketplace entry",
    ]


def codex_heartbeat_template(project_dir: str = ".", output_format: str = "text") -> str:
    """Return a Codex Desktop heartbeat template without creating an automation."""
    project_path = Path(project_dir).resolve()
    payload = {
        "name": "Repository Experience Layer silent wrap-up",
        "frequency": "Every 30 minutes while the thread is active",
        "project": str(project_path),
        "prompt": (
            "Silently wrap up explore-cache for this Codex thread. If the explore-cache MCP tool is available, "
            "call `explore_workflow` (or canonical `explore-workflow`) with `lifecycle_phase=wrap_up` and "
            "`auto_end=true`, `lookup_mode=auto`, and `response_mode=silent` for the current thread. "
            "Preserve thread context, do not create user-facing output "
            "unless a useful cache hit or write needs a brief note, and continue quietly if the tool is unavailable."
        ),
        "note": "Template only; this does not create a Codex app automation.",
    }
    if output_format == "json":
        return json.dumps(payload, indent=2, ensure_ascii=False) + "\n"
    return "\n".join(
        [
            "# Repository Experience Layer Codex Heartbeat Template",
            "",
            f"Name: {payload['name']}",
            f"Frequency: {payload['frequency']}",
            "",
            "Prompt:",
            payload["prompt"],
            "",
            payload["note"],
        ]
    ) + "\n"


def generate_codex_heartbeat_template(project_dir: str = ".") -> list[str]:
    project_path = Path(project_dir).resolve()
    heartbeat_path = project_path / ".codex" / "repo-experience-layer-heartbeat.md"
    heartbeat_path.parent.mkdir(parents=True, exist_ok=True)
    heartbeat_path.write_text(codex_heartbeat_template(project_dir, "text"), encoding="utf-8")
    return [
        "✅ Generated `.codex/repo-experience-layer-heartbeat.md`",
        "✅ Heartbeat template only; no Codex app automation was created",
    ]


def generate_codex_plugin(project_dir: str = ".", *, marketplace: bool = False) -> list[str]:
    """Generate a repo-local Codex plugin bundle for explore-cache."""
    project_path = Path(project_dir).resolve()
    plugin_path = project_path / "plugins" / "explore-cache"
    files = _copy_asset_tree("plugins/explore-cache", plugin_path)
    output = [
        "✅ Generated `plugins/explore-cache` Codex plugin bundle",
    ]
    output.extend(f"✅ plugins/explore-cache/{file}" for file in files)
    output.extend([
        "",
        "Next steps:",
        "  1. Install or enable the repo-local `explore-cache` plugin in Codex",
        "  2. Keep the MCP server installed with `explore-cache config --agent codex --global`",
        "  3. The plugin packages the Skill behavior guide plus an MCP config template",
    ])
    if marketplace:
        output.extend([""])
        output.extend(generate_codex_marketplace(project_dir))
    return output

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




def _status(ok: bool, warning: bool = False) -> str:
    if ok:
        return "ok"
    return "warning" if warning else "missing"


def _codex_approval_locations(paths: list[Path]) -> list[dict[str, Any]]:
    locations: list[dict[str, Any]] = []
    for path in paths:
        if not path.exists():
            continue
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except OSError:
            continue
        for index, line in enumerate(lines, start=1):
            stripped = line.strip()
            if "explore-workflow" in stripped or "explore_workflow" in stripped or (
                "approval_mode" in stripped and "approve" in stripped
            ):
                locations.append({"path": str(path), "line": index, "text": stripped})
    return locations


def _codex_runtime_checks(project_path: Path, timeout: float = 3.0) -> dict[str, Any]:
    command_path = shutil.which("explore-cache-mcp")
    command_check = {
        "status": _status(command_path is not None),
        "command": "explore-cache-mcp",
        "path": command_path,
    }
    handshake_check: dict[str, Any] = {
        "status": "missing" if command_path is None else "warning",
        "command": "explore-cache-mcp --project <project>",
    }
    if command_path is None:
        handshake_check["reason"] = "command_not_found"
        return {
            "command_path": command_check,
            "stdio_handshake": handshake_check,
        }

    requests = [
        {"jsonrpc": "2.0", "method": "initialize", "id": 1},
        {"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}},
        {"jsonrpc": "2.0", "method": "tools/list", "id": 2},
    ]
    stdin = "\n".join(json.dumps(item) for item in requests) + "\n"
    try:
        proc = subprocess.run(
            [command_path, "--project", str(project_path)],
            input=stdin,
            text=True,
            capture_output=True,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        handshake_check.update({"status": "warning", "reason": type(exc).__name__, "error": str(exc)})
        return {
            "command_path": command_check,
            "stdio_handshake": handshake_check,
        }

    stdout_lines = [line for line in proc.stdout.splitlines() if line.strip()]
    tool_names: list[str] = []
    protocol_ok = False
    for line in stdout_lines:
        try:
            payload = json.loads(line)
        except json.JSONDecodeError:
            continue
        result = payload.get("result") if isinstance(payload, dict) else None
        if isinstance(result, dict) and result.get("protocolVersion"):
            protocol_ok = True
        tools = result.get("tools") if isinstance(result, dict) else None
        if isinstance(tools, list):
            tool_names = [tool.get("name", "") for tool in tools if isinstance(tool, dict)]

    has_workflow = "explore-workflow" in tool_names or "explore_workflow" in tool_names
    handshake_check.update(
        {
            "status": _status(proc.returncode == 0 and protocol_ok and has_workflow, warning=True),
            "returncode": proc.returncode,
            "protocol_ok": protocol_ok,
            "workflow_tool_present": has_workflow,
            "tool_count": len(tool_names),
        }
    )
    if proc.stderr.strip():
        handshake_check["stderr"] = proc.stderr.strip()[:500]
    return {
        "command_path": command_check,
        "stdio_handshake": handshake_check,
    }


def _codex_config_has_explore_cache(config_text: str) -> bool:
    if tomllib is not None and config_text.strip():
        try:
            parsed = tomllib.loads(config_text)
            server = parsed.get("mcp_servers", {}).get("explore-cache", {})
            if isinstance(server, dict):
                return server.get("command") == "explore-cache-mcp"
        except ValueError:
            pass
    return "mcp_servers" in config_text and "explore-cache" in config_text and "explore-cache-mcp" in config_text


def _doctor_diagnostic(
    area: str,
    status: str,
    reason: str,
    detail: str,
    action_id: str | None = None,
    severity: str | None = None,
) -> dict[str, Any]:
    payload = {
        "area": area,
        "status": status,
        "reason": reason,
        "detail": detail,
        "severity": severity or ("ok" if status == "ok" else "warning"),
    }
    if action_id:
        payload["action_id"] = action_id
    return payload


def _doctor_severity_summary(diagnostics: list[dict[str, Any]]) -> dict[str, Any]:
    counts = {"blocking": 0, "warning": 0, "advisory": 0, "ok": 0}
    blocking: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []
    advisory: list[dict[str, Any]] = []
    for item in diagnostics:
        severity = str(item.get("severity") or "warning")
        if severity not in counts:
            severity = "warning"
        counts[severity] += 1
        compact = {
            "area": item.get("area"),
            "reason": item.get("reason"),
            "action_id": item.get("action_id"),
        }
        if severity == "blocking":
            blocking.append(compact)
        elif severity == "warning":
            warnings.append(compact)
        elif severity == "advisory":
            advisory.append(compact)
    if counts["blocking"]:
        highest = "blocking"
    elif counts["warning"]:
        highest = "warning"
    elif counts["advisory"]:
        highest = "advisory"
    else:
        highest = "ok"
    return {
        "highest": highest,
        "counts": counts,
        "release_blocking": bool(counts["blocking"]),
        "blocking": blocking,
        "warnings": warnings,
        "advisory": advisory,
    }


def _doctor_action(action_id: str, priority: str, title: str, command: str | None, reason: str) -> dict[str, Any]:
    payload = {
        "id": action_id,
        "priority": priority,
        "title": title,
        "reason": reason,
    }
    if command:
        payload["command"] = command
    return payload


def _parse_doctor_time(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _codex_session_lifecycle_signals(session_payloads: list[dict[str, Any]]) -> dict[str, Any]:
    task_start_events = 0
    wrap_up_events = 0
    auto_end_events = 0
    workflow_lifecycle_events = 0
    thread_bound_sessions = 0
    stale_thread_bound_active = 0
    binding_states: dict[str, int] = {}
    now = datetime.now(timezone.utc)
    for payload in session_payloads:
        metadata = payload.get("metadata") or {}
        thread_bound = isinstance(metadata, dict) and bool(metadata.get("thread_id"))
        for event in payload.get("events") or []:
            if not isinstance(event, dict) or event.get("type") != "workflow_lifecycle":
                continue
            event_payload = event.get("payload") or {}
            if not isinstance(event_payload, dict):
                continue
            workflow_lifecycle_events += 1
            phase = str(event_payload.get("lifecycle_phase") or "")
            if phase == "task_start":
                task_start_events += 1
            if phase == "wrap_up":
                wrap_up_events += 1
            if event_payload.get("auto_end"):
                auto_end_events += 1
            binding = event_payload.get("thread_binding") or {}
            if isinstance(binding, dict):
                state = str(binding.get("state") or "unknown")
                binding_states[state] = binding_states.get(state, 0) + 1
                if state != "unbound":
                    thread_bound = True
            elif event_payload.get("thread_id"):
                thread_bound = True
        if thread_bound:
            thread_bound_sessions += 1
            if payload.get("status") == "active":
                updated_at = _parse_doctor_time(str(payload.get("updated_at") or payload.get("created_at") or ""))
                if updated_at and (now - updated_at).total_seconds() > 86400:
                    stale_thread_bound_active += 1
    desktop_ready = bool(thread_bound_sessions and task_start_events and wrap_up_events and auto_end_events and stale_thread_bound_active == 0)
    if not thread_bound_sessions:
        judgment = "missing"
    elif not task_start_events:
        judgment = "partial"
    elif not wrap_up_events or not auto_end_events or stale_thread_bound_active:
        judgment = "attention"
    else:
        judgment = "healthy"
    return {
        "workflow_lifecycle_events": workflow_lifecycle_events,
        "desktop_task_start_count": task_start_events,
        "desktop_wrap_up_count": wrap_up_events,
        "desktop_auto_end_count": auto_end_events,
        "thread_bound_sessions": thread_bound_sessions,
        "stale_thread_bound_active": stale_thread_bound_active,
        "thread_binding_states": binding_states,
        "thread_binding_created_count": binding_states.get("created", 0),
        "thread_binding_reused_count": binding_states.get("reused", 0),
        "thread_binding_reset_count": binding_states.get("reset", 0),
        "desktop_workflow_ready": desktop_ready,
        "desktop_health_judgment": judgment,
    }


def _codex_doctor_diagnostics(
    *,
    has_mcp: bool,
    runtime_checks: dict[str, Any],
    runtime_ready: bool,
    approval_warning: bool,
    skill_path: Path,
    plugin_manifest: Path,
    marketplace_path: Path,
    heartbeat_path: Path,
    total_sessions: int,
    active_sessions: int,
    ended_sessions: int,
    workflow_like_sessions: int,
    wrap_up_rate: float,
    workflow_adoption_rate: float,
    lifecycle_signals: dict[str, Any],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    diagnostics: list[dict[str, Any]] = []
    actions: list[dict[str, Any]] = []

    if has_mcp and runtime_ready:
        diagnostics.append(_doctor_diagnostic("runtime", "ok", "mcp_ready", "Global Codex config and stdio MCP handshake both look ready."))
    elif runtime_ready:
        diagnostics.append(_doctor_diagnostic("runtime", "warning", "runtime_without_persistent_config", "The MCP command works now, but global Codex config does not persist the explore-cache server.", "install_global_mcp", severity="warning"))
        actions.append(_doctor_action("install_global_mcp", "high", "Install persistent Codex MCP config", "explore-cache config --agent codex --global", "Codex may lose explore-cache after restart without ~/.codex/config.toml."))
    else:
        reason = runtime_checks.get("stdio_handshake", {}).get("reason") or runtime_checks.get("command_path", {}).get("status") or "runtime_not_ready"
        diagnostics.append(_doctor_diagnostic("runtime", "missing", str(reason), "Codex cannot reliably call explore-cache until the MCP command and stdio handshake work.", "install_global_mcp", severity="blocking"))
        actions.append(_doctor_action("install_global_mcp", "high", "Install or repair Codex MCP config", "explore-cache config --agent codex --global", "This writes the global MCP server entry used by Codex CLI/Desktop."))

    if approval_warning:
        diagnostics.append(_doctor_diagnostic("approval", "warning", "workflow_requires_approval", "Config mentions approval for explore-workflow or broad approval mode, which can make passive cache calls easy to skip.", "relax_workflow_approval"))
        actions.append(_doctor_action("relax_workflow_approval", "medium", "Reduce approval friction for trusted explore-cache calls", None, "No-touch adoption depends on task_start and wrap_up being cheap enough to call routinely."))
    else:
        diagnostics.append(_doctor_diagnostic("approval", "ok", "no_known_approval_friction", "No explicit explore-workflow approval friction was found in global or project Codex config."))

    if skill_path.exists():
        diagnostics.append(_doctor_diagnostic("skill", "ok", "project_skill_present", "The project Skill exists and can teach Codex when to call explore-workflow."))
    else:
        diagnostics.append(_doctor_diagnostic("skill", "missing", "project_skill_missing", "Codex has no repo-local Skill guidance for task_start and wrap_up behavior.", "install_project_skill"))
        actions.append(_doctor_action("install_project_skill", "high", "Install project Codex Skill", "explore-cache install-codex --project .", "The Skill is the main behavior layer for consistent workflow calls."))

    if plugin_manifest.exists() and marketplace_path.exists():
        diagnostics.append(_doctor_diagnostic("plugin", "ok", "plugin_discoverable", "Repo-local plugin and marketplace entry are present."))
    elif plugin_manifest.exists():
        diagnostics.append(_doctor_diagnostic("plugin", "warning", "plugin_without_marketplace", "The plugin exists but marketplace discovery is not configured.", "install_marketplace", severity="advisory"))
        actions.append(_doctor_action("install_marketplace", "low", "Add repo-local marketplace entry", "explore-cache install-codex --project . --marketplace", "Marketplace metadata makes the local plugin easier to discover in Codex."))
    else:
        diagnostics.append(_doctor_diagnostic("plugin", "warning", "plugin_missing", "The optional repo-local Codex plugin bundle is missing.", "install_plugin", severity="advisory"))
        actions.append(_doctor_action("install_plugin", "low", "Generate repo-local Codex plugin", "explore-cache install-codex --project . --plugin --marketplace", "The plugin packages the Skill and MCP template for Codex discovery."))

    if heartbeat_path.exists():
        diagnostics.append(_doctor_diagnostic("heartbeat", "ok", "heartbeat_template_present", "The project has a heartbeat template for silent Desktop wrap-up."))
    else:
        diagnostics.append(_doctor_diagnostic("heartbeat", "warning", "heartbeat_template_missing", "No heartbeat template was found, so Desktop wrap-up still depends on agent discipline.", "install_heartbeat_template", severity="advisory"))
        actions.append(_doctor_action("install_heartbeat_template", "medium", "Generate Desktop heartbeat template", "explore-cache install-codex --project . --heartbeat-template", "The template gives Codex Desktop a low-noise wrap-up path."))

    if total_sessions == 0:
        diagnostics.append(_doctor_diagnostic("workflow_adoption", "warning", "no_sessions_seen", "No explore-cache sessions exist yet, so doctor cannot measure task_start/wrap_up adoption.", "verify_workflow_smoke"))
        actions.append(_doctor_action("verify_workflow_smoke", "medium", "Verify task_start and wrap_up workflow", None, "Run a real task_start and silent auto_end wrap_up through the MCP tool after installation."))
    elif workflow_adoption_rate < 0.5:
        diagnostics.append(_doctor_diagnostic("workflow_adoption", "warning", "workflow_adoption_low", f"Only {workflow_like_sessions}/{total_sessions} sessions look workflow-driven.", "verify_workflow_smoke"))
        actions.append(_doctor_action("verify_workflow_smoke", "medium", "Verify task_start and wrap_up workflow", None, "Low workflow adoption usually means the Skill is missing, ignored, or too costly due to approval prompts."))
    else:
        diagnostics.append(_doctor_diagnostic("workflow_adoption", "ok", "workflow_adoption_observed", f"{workflow_like_sessions}/{total_sessions} sessions look workflow-driven."))

    if total_sessions and wrap_up_rate <= 0.5:
        diagnostics.append(_doctor_diagnostic("wrap_up", "warning", "wrap_up_missing_or_inconsistent", f"{active_sessions} active sessions remain and only {ended_sessions}/{total_sessions} sessions are ended.", "install_heartbeat_template"))
    elif total_sessions:
        diagnostics.append(_doctor_diagnostic("wrap_up", "ok", "wrap_up_observed", f"{ended_sessions}/{total_sessions} sessions are ended."))

    if lifecycle_signals["desktop_workflow_ready"]:
        diagnostics.append(
            _doctor_diagnostic(
                "desktop_lifecycle",
                "ok",
                "desktop_lifecycle_closed",
                f"Desktop lifecycle has task_start={lifecycle_signals['desktop_task_start_count']} wrap_up={lifecycle_signals['desktop_wrap_up_count']} auto_end={lifecycle_signals['desktop_auto_end_count']} across {lifecycle_signals['thread_bound_sessions']} thread-bound sessions.",
            )
        )
    elif lifecycle_signals["thread_bound_sessions"] and lifecycle_signals["stale_thread_bound_active"]:
        diagnostics.append(
            _doctor_diagnostic(
                "desktop_lifecycle",
                "warning",
                "desktop_stale_thread_sessions",
                f"{lifecycle_signals['stale_thread_bound_active']} thread-bound active sessions look stale; Desktop wrap-up may be missing or blocked.",
                "verify_desktop_lifecycle",
                severity="warning",
            )
        )
        actions.append(_doctor_action("verify_desktop_lifecycle", "medium", "Verify Desktop task_start and silent auto_end wrap_up", None, "Use the MCP explore-workflow tool with a stable thread_id, lifecycle_phase=task_start, then lifecycle_phase=wrap_up and auto_end=true."))
    elif lifecycle_signals["thread_bound_sessions"] and (not lifecycle_signals["desktop_wrap_up_count"] or not lifecycle_signals["desktop_auto_end_count"]):
        diagnostics.append(
            _doctor_diagnostic(
                "desktop_lifecycle",
                "warning",
                "desktop_wrap_up_missing",
                f"Desktop task_start is visible, but wrap_up/auto_end is incomplete: wrap_up={lifecycle_signals['desktop_wrap_up_count']} auto_end={lifecycle_signals['desktop_auto_end_count']}.",
                "verify_desktop_lifecycle",
                severity="warning",
            )
        )
        actions.append(_doctor_action("verify_desktop_lifecycle", "medium", "Verify Desktop task_start and silent auto_end wrap_up", None, "A no-touch Desktop path needs both task_start and silent auto_end wrap_up on the same thread."))
    elif total_sessions:
        diagnostics.append(
            _doctor_diagnostic(
                "desktop_lifecycle",
                "warning",
                "desktop_thread_binding_not_seen",
                "Sessions exist, but doctor has not seen thread-bound Desktop lifecycle events yet.",
                "verify_desktop_lifecycle",
                severity="advisory",
            )
        )
        actions.append(_doctor_action("verify_desktop_lifecycle", "low", "Verify Desktop thread-bound workflow", None, "Pass thread_id and lifecycle_phase to explore-workflow from Codex Desktop to make lifecycle health measurable."))

    install_ids = {"install_global_mcp", "install_project_skill", "install_plugin", "install_marketplace", "install_heartbeat_template"}
    if any(action["id"] in install_ids for action in actions):
        actions.insert(
            0,
            _doctor_action(
                "install_codex_full",
                "high",
                "Install the full Codex Desktop adoption bundle",
                "explore-cache install-codex --project . --global --plugin --marketplace --heartbeat-template",
                "This installs the persistent MCP entry, project Skill, repo plugin, marketplace entry, and heartbeat template in one pass.",
            ),
        )

    return diagnostics, actions


def doctor_codex(project_dir: str = ".") -> dict[str, Any]:
    """Inspect Codex explore-cache integration and adoption signals."""
    project_path = Path(project_dir).resolve()
    config_path = Path.home() / ".codex" / "config.toml"
    config_text = ""
    if config_path.exists():
        try:
            config_text = config_path.read_text(encoding="utf-8")
        except OSError:
            config_text = ""

    has_mcp = _codex_config_has_explore_cache(config_text)
    project_config_path = project_path / ".codex" / "config.toml"
    approval_locations = _codex_approval_locations([config_path, project_config_path])
    approval_mentions = [location["text"] for location in approval_locations]
    approval_warning = any("approval_mode" in location["text"] and "approve" in location["text"] for location in approval_locations)
    runtime_checks = _codex_runtime_checks(project_path)

    skill_path = project_path / ".codex" / "skills" / "explore-cache" / "SKILL.md"
    plugin_manifest = project_path / "plugins" / "explore-cache" / ".codex-plugin" / "plugin.json"
    marketplace_path = project_path / ".agents" / "plugins" / "marketplace.json"
    heartbeat_path = project_path / ".codex" / "repo-experience-layer-heartbeat.md"

    cache_dir = project_path / "explore-cache"
    sessions_dir = cache_dir / "sessions"
    session_files = sorted(sessions_dir.glob("*.json")) if sessions_dir.exists() else []
    total_sessions = 0
    active_sessions = 0
    ended_sessions = 0
    lookup_events = 0
    workflow_like_sessions = 0
    written_sessions = 0
    skipped_sessions = 0
    session_payloads: list[dict[str, Any]] = []
    for session_file in session_files:
        try:
            payload = json.loads(session_file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        session_payloads.append(payload)
        total_sessions += 1
        status = payload.get("status")
        if status == "active":
            active_sessions += 1
        if status == "ended":
            ended_sessions += 1
        events = payload.get("events") or []
        if any((event.get("type") == "lookup") for event in events if isinstance(event, dict)):
            lookup_events += 1
        if payload.get("source") in {"auto", "mcp", "event-derived"} and (events or payload.get("files")):
            workflow_like_sessions += 1
        write_result = payload.get("write_result") or {}
        decision = write_result.get("decision")
        if decision in {"written", "updated"}:
            written_sessions += 1
        elif decision == "skipped":
            skipped_sessions += 1

    wrap_up_rate = round(ended_sessions / total_sessions, 3) if total_sessions else 0.0
    write_rate = round(written_sessions / ended_sessions, 3) if ended_sessions else 0.0
    workflow_adoption_rate = round(workflow_like_sessions / total_sessions, 3) if total_sessions else 0.0
    lifecycle_signals = _codex_session_lifecycle_signals(session_payloads)
    desktop_workflow_rate = round(lifecycle_signals["desktop_wrap_up_count"] / lifecycle_signals["desktop_task_start_count"], 3) if lifecycle_signals["desktop_task_start_count"] else 0.0
    runtime_ready = runtime_checks["command_path"]["status"] == "ok" and runtime_checks["stdio_handshake"]["status"] == "ok"
    diagnostics, actions = _codex_doctor_diagnostics(
        has_mcp=has_mcp,
        runtime_checks=runtime_checks,
        runtime_ready=runtime_ready,
        approval_warning=approval_warning,
        skill_path=skill_path,
        plugin_manifest=plugin_manifest,
        marketplace_path=marketplace_path,
        heartbeat_path=heartbeat_path,
        total_sessions=total_sessions,
        active_sessions=active_sessions,
        ended_sessions=ended_sessions,
        workflow_like_sessions=workflow_like_sessions,
        wrap_up_rate=wrap_up_rate,
        workflow_adoption_rate=workflow_adoption_rate,
        lifecycle_signals=lifecycle_signals,
    )
    integration_score = 0
    integration_score += 25 if has_mcp else 0
    integration_score += 10 if runtime_checks["command_path"]["status"] == "ok" else 0
    integration_score += 10 if runtime_checks["stdio_handshake"]["status"] == "ok" else 0
    integration_score += 25 if skill_path.exists() else 0
    integration_score += 10 if plugin_manifest.exists() else 0
    integration_score += 15 if not approval_warning else 0
    integration_score += round(15 * wrap_up_rate) if total_sessions else 0
    integration_score += round(10 * workflow_adoption_rate) if total_sessions else 0
    integration_score = min(100, integration_score)

    recommendations: list[str] = []
    if not has_mcp:
        if runtime_ready:
            recommendations.append(
                "Runtime MCP is available now, but global Codex config is missing a persistent `explore-cache` server entry; run `explore-cache config --agent codex --global` if you want it available after restart."
            )
        else:
            recommendations.append("Run `explore-cache config --agent codex --global` to install the MCP server.")
    if runtime_checks["command_path"]["status"] != "ok":
        recommendations.append("Install the package or fix PATH so `explore-cache-mcp` is available to Codex.")
    elif runtime_checks["stdio_handshake"]["status"] != "ok":
        recommendations.append("Run a direct stdio handshake against `explore-cache-mcp --project .` to diagnose MCP startup.")
    if approval_warning:
        recommendations.append("Remove or relax approval friction for explore-workflow if your Codex client supports trusted MCP calls.")
    if not skill_path.exists():
        recommendations.append("Run `explore-cache install-codex --project .` to generate the Codex Skill guide.")
    if not plugin_manifest.exists():
        recommendations.append("Optionally run `explore-cache install-codex --project . --plugin --marketplace` to create a repo-local plugin bundle and marketplace entry.")
    if total_sessions and ended_sessions < max(1, total_sessions // 3):
        recommendations.append("Many sessions are not wrapped up; prefer Skill/heartbeat guidance to call explore-workflow with auto_end=true.")
    for action in actions:
        title = action.get("title")
        command = action.get("command")
        if title and command:
            recommendations.append(f"{title}: `{command}`")
        elif title:
            recommendations.append(str(title))
    if not recommendations:
        recommendations.append("Codex integration looks ready; monitor explore-workflow calls and cache hit/write rates over time.")

    severity = _doctor_severity_summary(diagnostics)
    return {
        "agent": "codex",
        "project": str(project_path),
        "metrics": {
            "integration_score": integration_score,
            "wrap_up_rate": wrap_up_rate,
            "write_rate": write_rate,
            "workflow_adoption_rate": workflow_adoption_rate,
            "desktop_workflow_rate": desktop_workflow_rate,
            "desktop_task_start_count": lifecycle_signals["desktop_task_start_count"],
            "desktop_wrap_up_count": lifecycle_signals["desktop_wrap_up_count"],
            "desktop_auto_end_count": lifecycle_signals["desktop_auto_end_count"],
            "thread_bound_sessions": lifecycle_signals["thread_bound_sessions"],
            "stale_thread_bound_active": lifecycle_signals["stale_thread_bound_active"],
            "desktop_workflow_ready": lifecycle_signals["desktop_workflow_ready"],
            "desktop_health_judgment": lifecycle_signals["desktop_health_judgment"],
            "marketplace_ready": marketplace_path.exists(),
            "heartbeat_template_ready": heartbeat_path.exists(),
            "approval_locations_count": len(approval_locations),
            "mcp_command_ready": runtime_checks["command_path"]["status"] == "ok",
            "mcp_stdio_ready": runtime_checks["stdio_handshake"]["status"] == "ok",
            "runtime_ready": runtime_ready,
        },
        "checks": {
            "global_codex_config": {"status": _status(config_path.exists()), "path": str(config_path)},
            "mcp_server": {"status": _status(has_mcp), "expected": "[mcp_servers.explore-cache] command=explore-cache-mcp"},
            "mcp_command_path": runtime_checks["command_path"],
            "mcp_stdio_handshake": runtime_checks["stdio_handshake"],
            "approval_friction": {"status": "warning" if approval_warning else "ok", "mentions": approval_mentions, "locations": approval_locations},
            "project_skill": {"status": _status(skill_path.exists()), "path": str(skill_path)},
            "repo_plugin": {"status": _status(plugin_manifest.exists(), warning=True), "path": str(plugin_manifest)},
            "marketplace": {"status": _status(marketplace_path.exists(), warning=True), "path": str(marketplace_path)},
            "heartbeat_template": {"status": _status(heartbeat_path.exists(), warning=True), "path": str(heartbeat_path)},
        },
        "signals": {
            "sessions": total_sessions,
            "active_sessions": active_sessions,
            "ended_sessions": ended_sessions,
            "lookup_events": lookup_events,
            "workflow_like_sessions": workflow_like_sessions,
            "written_sessions": written_sessions,
            "skipped_sessions": skipped_sessions,
            "workflow_lifecycle_events": lifecycle_signals["workflow_lifecycle_events"],
            "thread_bound_sessions": lifecycle_signals["thread_bound_sessions"],
            "desktop_task_start_count": lifecycle_signals["desktop_task_start_count"],
            "desktop_wrap_up_count": lifecycle_signals["desktop_wrap_up_count"],
            "desktop_auto_end_count": lifecycle_signals["desktop_auto_end_count"],
        },
        "severity": severity,
        "diagnostics": diagnostics,
        "actions": actions,
        "recommendations": recommendations,
    }


def fix_codex(
    project_dir: str = ".",
    *,
    plugin: bool = False,
    marketplace: bool = False,
    heartbeat_template: bool = False,
) -> list[str]:
    """Apply safe project-local Codex fixes without touching global user config."""
    output = generate_config("codex", project_dir, global_mode=False)
    if plugin:
        output.extend([""])
        output.extend(generate_codex_plugin(project_dir, marketplace=marketplace))
    elif marketplace:
        output.extend([""])
        output.extend(generate_codex_marketplace(project_dir))
    if heartbeat_template:
        output.extend([""])
        output.extend(generate_codex_heartbeat_template(project_dir))
    output.extend(["", "Note: global MCP config is not modified by doctor --fix; run `explore-cache config --agent codex --global` if needed."])
    return output


def install_codex(
    project_dir: str = ".",
    *,
    global_mode: bool = False,
    plugin: bool = False,
    marketplace: bool = False,
    heartbeat_template: bool = False,
) -> str:
    """Install recommended Codex integration and return a human-readable report."""
    sections: list[str] = ["Repository Experience Layer Codex install"]
    if global_mode:
        sections.extend(["", "Global MCP config:"])
        sections.extend(generate_global_config("codex"))
    else:
        sections.extend(["", "Global MCP config:", "- skipped; pass --global to write ~/.codex/config.toml"] )

    sections.extend(["", "Project Skill:"])
    sections.extend(generate_config("codex", project_dir, global_mode=False))

    sections.extend(["", "Repo Plugin:"])
    if plugin:
        sections.extend(generate_codex_plugin(project_dir))
    else:
        sections.append("- skipped; pass --plugin to write plugins/explore-cache")

    sections.extend(["", "Marketplace:"])
    if marketplace:
        sections.extend(generate_codex_marketplace(project_dir))
    else:
        sections.append("- skipped; pass --marketplace to write .agents/plugins/marketplace.json")

    sections.extend(["", "Heartbeat Template:"])
    if heartbeat_template:
        sections.extend(generate_codex_heartbeat_template(project_dir))
    else:
        sections.append("- skipped; pass --heartbeat-template to write .codex/repo-experience-layer-heartbeat.md")

    sections.extend(["", "Doctor Summary:"])
    sections.append(format_doctor(doctor_codex(project_dir), "text").rstrip())
    return "\n".join(sections) + "\n"


def format_doctor(payload: dict[str, Any], output_format: str = "text") -> str:
    if output_format == "json":
        return json.dumps(payload, indent=2, ensure_ascii=False) + "\n"
    metrics = payload.get("metrics", {})
    lines = [
        f"Repository Experience Layer doctor ({payload['agent']})",
        f"Project: {payload['project']}",
        f"Integration score: {metrics.get('integration_score', 0)}/100",
        "",
        "Severity:",
        f"- highest: {payload.get('severity', {}).get('highest', 'unknown')}",
        f"- release_blocking: {payload.get('severity', {}).get('release_blocking', False)}",
        f"- counts: {json.dumps(payload.get('severity', {}).get('counts', {}), ensure_ascii=False, sort_keys=True)}",
        "",
        "Checks:",
    ]
    for name, check in payload["checks"].items():
        lines.append(f"- {name}: {check['status']}")
        if check.get("path"):
            lines.append(f"  path: {check['path']}")
        if check.get("expected"):
            lines.append(f"  expected: {check['expected']}")
        if check.get("mentions"):
            lines.append(f"  mentions: {', '.join(check['mentions'])}")
        for location in check.get("locations", []):
            lines.append(f"  location: {location['path']}:{location['line']}: {location['text']}")
    lines.extend(["", "Metrics:"])
    for key, value in metrics.items():
        lines.append(f"- {key}: {value}")
    runtime_command = payload["checks"].get("mcp_command_path", {})
    runtime_handshake = payload["checks"].get("mcp_stdio_handshake", {})
    lines.extend(
        [
            "",
            "Runtime:",
            f"- command_path: {runtime_command.get('status')} {runtime_command.get('path') or ''}".rstrip(),
            f"- stdio_handshake: {runtime_handshake.get('status')} tool_count={runtime_handshake.get('tool_count', 0)}",
            f"- global_config: {payload['checks'].get('mcp_server', {}).get('status')}",
        ]
    )
    lines.extend(["", "Signals:"])
    for key, value in payload["signals"].items():
        lines.append(f"- {key}: {value}")
    lines.extend(["", "Diagnostics:"])
    for item in payload.get("diagnostics", []):
        line = f"- {item.get('area')}: {item.get('status')} [{item.get('severity', 'warning')}] ({item.get('reason')})"
        if item.get("action_id"):
            line += f" -> {item.get('action_id')}"
        lines.append(line)
        if item.get("detail"):
            lines.append(f"  {item['detail']}")
    lines.extend(["", "Action plan:"])
    actions = payload.get("actions", [])
    if actions:
        for item in actions:
            lines.append(f"- [{item.get('priority')}] {item.get('id')}: {item.get('title')}")
            if item.get("command"):
                lines.append(f"  command: {item['command']}")
            if item.get("reason"):
                lines.append(f"  reason: {item['reason']}")
    else:
        lines.append("- No immediate setup actions.")
    lines.extend(["", "Top recommendations:"])
    for item in payload["recommendations"][:4]:
        lines.append(f"- {item}")
    return "\n".join(lines) + "\n"

# ── Project-level config generation ────────────────────────────────────

def generate_config(agent: str, project_dir: str = ".", global_mode: bool = False, marketplace: bool = False) -> list[str]:
    """Generate configuration files for the specified agent.

    If global_mode is True, also generates global config after project-level.
    """
    output_lines: list[str] = []
    project_path = Path(project_dir).resolve()

    if agent == "codex-plugin":
        return generate_codex_plugin(project_dir, marketplace=marketplace)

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

        _write_config_payload(abs_path, config_data)

        output_lines.append(f"✅ {rel_path}")

    output_lines.append("")
    output_lines.extend(config["instructions"])

    if global_mode and agent in GLOBAL_AGENT_CONFIGS:
        output_lines.append("")
        output_lines.extend(generate_global_config(agent))

    return output_lines
