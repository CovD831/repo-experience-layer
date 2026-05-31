from __future__ import annotations

import json
from pathlib import Path
from typing import Any


LLMS_REQUIRED_REFS = [
    "README.md",
    "docs/index.md",
    "docs/agent-usage.md",
    "docs/reference-projects.md",
    "docs/reference-analysis.md",
    "docs/operational-playbook.md",
    "docs/release-checklist.md",
    "docs/rc-evidence-artifact.md",
    "docs/release-notes-template.md",
    "docs/known-issues-policy.md",
]

CODEX_REQUIRED_TERMS = [
    "install-codex",
    "explore-workflow",
    "explore_workflow",
    "lookup_mode=auto",
    "response_mode=silent",
]

AGENT_USAGE_REQUIRED_TERMS = [
    "Claude Code",
    "Codex Desktop",
    "Codex CLI",
    "Cursor",
    "Windsurf",
    "Copilot",
    "Cline",
    "Roo Code",
]

RELEASE_GATE_ONLY_TERMS = [
    "verify --project . --scenario real-use-dogfood --format text",
    "verify --project . --scenario codex-desktop --format text",
    "quality plan --project . --format json",
    "report --project . --format json",
    "ledger --project . --format text",
    "explore_cache.cli mcp-tools",
    "explore_cache.mcp_entry --help",
]


def check_docs(project: str | Path = ".") -> dict[str, Any]:
    root = Path(project).resolve()
    checks: list[dict[str, Any]] = []
    errors: list[str] = []
    warnings: list[str] = []

    def record(name: str, ok: bool, message: str, *, warning: bool = False) -> None:
        checks.append({"name": name, "ok": ok, "message": message})
        if not ok:
            if warning:
                warnings.append(message)
            else:
                errors.append(message)

    llms_path = root / "llms.txt"
    if llms_path.exists():
        llms_text = llms_path.read_text(encoding="utf-8")
        missing_refs = [ref for ref in LLMS_REQUIRED_REFS if ref not in llms_text]
        record(
            "llms-required-refs",
            not missing_refs,
            "llms.txt references required docs" if not missing_refs else f"llms.txt missing refs: {', '.join(missing_refs)}",
        )
    else:
        record("llms-required-refs", False, "llms.txt is missing")

    manifest_path = root / "context7.json"
    manifest: dict[str, Any] | None = None
    if manifest_path.exists():
        try:
            loaded = json.loads(manifest_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                manifest = loaded
                record("context7-json", True, "context7.json is valid JSON object")
            else:
                record("context7-json", False, "context7.json must contain a JSON object")
        except json.JSONDecodeError as exc:
            record("context7-json", False, f"context7.json is invalid JSON: {exc}")
    else:
        record("context7-json", False, "context7.json is missing")

    if manifest is not None:
        docs = manifest.get("docs")
        if isinstance(docs, list):
            missing_docs = [str(item) for item in docs if isinstance(item, str) and not (root / item).exists()]
            invalid_docs = [repr(item) for item in docs if not isinstance(item, str)]
            if invalid_docs:
                record("context7-docs", False, f"context7.json docs contains non-string entries: {', '.join(invalid_docs)}")
            else:
                record(
                    "context7-docs",
                    not missing_docs,
                    "context7.json docs all exist" if not missing_docs else f"context7.json references missing docs: {', '.join(missing_docs)}",
                )
        else:
            record("context7-docs", False, "context7.json docs must be a list")

    for doc_name in ["README.md", "docs/install-codex.md"]:
        doc_path = root / doc_name
        if not doc_path.exists():
            record(f"{doc_name}-codex-terms", False, f"{doc_name} is missing")
            continue
        text = doc_path.read_text(encoding="utf-8")
        missing_terms = [term for term in CODEX_REQUIRED_TERMS if term not in text]
        record(
            f"{doc_name}-codex-terms",
            not missing_terms,
            f"{doc_name} contains required Codex terms" if not missing_terms else f"{doc_name} missing terms: {', '.join(missing_terms)}",
        )

    agent_usage_path = root / "docs" / "agent-usage.md"
    if agent_usage_path.exists():
        agent_usage_text = agent_usage_path.read_text(encoding="utf-8")
        missing_agents = [term for term in AGENT_USAGE_REQUIRED_TERMS if term not in agent_usage_text]
        record(
            "agent-usage-coverage",
            not missing_agents,
            "docs/agent-usage.md covers required agents" if not missing_agents else f"docs/agent-usage.md missing agents: {', '.join(missing_agents)}",
        )
    else:
        record("agent-usage-coverage", False, "docs/agent-usage.md is missing")

    duplicated_gate_terms: list[str] = []
    release_checklist = root / "docs" / "release-checklist.md"
    for doc_path in [root / "README.md", root / "llms.txt", *sorted((root / "docs").glob("*.md"))]:
        if doc_path == release_checklist or not doc_path.exists():
            continue
        text = doc_path.read_text(encoding="utf-8")
        for term in RELEASE_GATE_ONLY_TERMS:
            if term in text:
                duplicated_gate_terms.append(f"{doc_path.relative_to(root).as_posix()}: {term}")
    record(
        "release-gate-single-source",
        not duplicated_gate_terms,
        "release gate commands are centralized in docs/release-checklist.md"
        if not duplicated_gate_terms
        else f"release gate commands duplicated outside checklist: {', '.join(duplicated_gate_terms)}",
    )

    return {
        "ok": not errors,
        "project": str(root),
        "checks": checks,
        "errors": errors,
        "warnings": warnings,
    }


def format_docs_check(payload: dict[str, Any], output_format: str = "text") -> str:
    if output_format == "json":
        return json.dumps(payload, indent=2, ensure_ascii=False) + "\n"

    lines = [
        "Repository Experience Layer docs check",
        f"project: {payload['project']}",
        f"status: {'ok' if payload['ok'] else 'failed'}",
        "checks:",
    ]
    for check in payload.get("checks", []):
        marker = "ok" if check.get("ok") else "fail"
        lines.append(f"- {marker}: {check.get('name')} - {check.get('message')}")
    if payload.get("errors"):
        lines.append("errors:")
        for item in payload["errors"]:
            lines.append(f"- {item}")
    if payload.get("warnings"):
        lines.append("warnings:")
        for item in payload["warnings"]:
            lines.append(f"- {item}")
    return "\n".join(lines) + "\n"
