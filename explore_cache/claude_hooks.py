from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path
from typing import Any

from .core import ExploreCache


REMINDER_FILE = ".claude/explore-cache-write-reminder.json"
WRITE_TOOL_PATTERN = re.compile(r"(?:^|[._-])write(?:$|[._-])|^Write$")


def _project_dir() -> Path:
    value = os.environ.get("CLAUDE_PROJECT_DIR") or "."
    return Path(value).resolve()


def _reminder_path(project_dir: Path) -> Path:
    return project_dir / REMINDER_FILE


def _load_jsonl(path: Path) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    if not path.exists():
        return items
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict):
            items.append(obj)
    return items


def _collect_strings(value: Any) -> list[str]:
    strings: list[str] = []
    if isinstance(value, str):
        strings.append(value)
    elif isinstance(value, list):
        for item in value:
            strings.extend(_collect_strings(item))
    elif isinstance(value, dict):
        for item in value.values():
            strings.extend(_collect_strings(item))
    return strings


def _looks_like_path(value: str) -> bool:
    if not value or value.startswith(("http://", "https://")):
        return False
    if "/" not in value and "." not in value:
        return False
    return len(value) < 300


def _extract_signals(transcript_path: Path) -> tuple[set[str], bool]:
    read_files: set[str] = set()
    has_cache_write = False

    for event in _load_jsonl(transcript_path):
        event_text = json.dumps(event, ensure_ascii=False).lower()
        if "explore-cache" in event_text and "write" in event_text:
            has_cache_write = True

        tool_name = event.get("tool_name")
        if isinstance(tool_name, str) and tool_name.lower().endswith("write") and "explore-cache" in event_text:
            has_cache_write = True

        for key in ("tool_input", "tool_response", "content", "message", "input", "output", "payload"):
            for candidate in _collect_strings(event.get(key)):
                if _looks_like_path(candidate) and ("/" in candidate or candidate.endswith((".py", ".ts", ".tsx", ".js", ".jsx", ".md", ".json"))):
                    read_files.add(candidate)

        if isinstance(tool_name, str) and tool_name in {"Read", "Grep", "Glob", "LS"}:
            for candidate in _collect_strings(event):
                if _looks_like_path(candidate):
                    read_files.add(candidate)

    return read_files, has_cache_write


def _normalize_project_paths(project_dir: Path, paths: set[str]) -> list[str]:
    normalized: list[str] = []
    seen: set[str] = set()
    for raw in sorted(paths):
        candidate = Path(raw)
        if candidate.is_absolute():
            try:
                rel = candidate.resolve().relative_to(project_dir.resolve())
            except ValueError:
                continue
            value = rel.as_posix()
        else:
            value = candidate.as_posix().lstrip("./")
        if not value or value.startswith(".."):
            continue
        full_path = project_dir / value
        if not full_path.exists() or not full_path.is_file():
            continue
        if value in seen:
            continue
        seen.add(value)
        normalized.append(value)
    return normalized


def _build_transcript_events(project_dir: Path, transcript_path: Path) -> dict[str, Any]:
    read_files, has_cache_write = _extract_signals(transcript_path)
    files = _normalize_project_paths(project_dir, read_files)
    events: list[dict[str, Any]] = []
    if files:
        events.append({"type": "task_start", "payload": {"task": f"{project_dir.name} transcript exploration"}})
        for path in files:
            events.append({"type": "read_file", "payload": {"path": path}})
        events.append({"type": "task_end", "payload": {"source": "transcript"}})
    return {
        "files": files,
        "read_count": len(files),
        "has_cache_write": has_cache_write,
        "events": events,
    }


def _should_remind(transcript_path: Path) -> tuple[bool, dict[str, Any]]:
    read_files, has_cache_write = _extract_signals(transcript_path)
    enough_reads = len(read_files) >= 3
    should_remind = enough_reads and not has_cache_write
    return should_remind, {
        "read_files": sorted(read_files),
        "read_count": len(read_files),
        "has_cache_write": has_cache_write,
    }


def _auto_write_task(project_dir: Path, files: list[str]) -> str:
    if files:
        return f"{project_dir.name} transcript exploration: {', '.join(files[:2])}"
    return f"{project_dir.name} transcript exploration"


def _auto_write_from_transcript(project_dir: Path, transcript_path: Path) -> dict[str, Any]:
    signals = _build_transcript_events(project_dir, transcript_path)
    if signals["has_cache_write"]:
        return {"decision": "skipped", "reason": "cache_write_already_present", "evidence": {"read_count": signals["read_count"]}}
    cache = ExploreCache(str(project_dir))
    payload = cache.ingest_exploration_events(
        task=_auto_write_task(project_dir, signals["files"]),
        events=signals["events"],
        files=signals["files"],
        source="claude-hook",
        metadata={"capture_mode": "transcript", "quality_rank": "hook-derived"},
    )
    return payload.get("write_decision") or {
        "decision": "skipped",
        "reason": "no_write_decision",
        "evidence": {"read_count": signals["read_count"]},
    }


def _reminder_message(evidence: dict[str, Any]) -> str:
    files = evidence.get("read_files") or []
    sample = ", ".join(files[:3]) if files else "multiple files"
    return (
        "Explore Cache reminder: useful exploration was detected but auto-capture skipped it. "
        f"Recent files: {sample}. Consider a manual `explore-cache write` if the findings are worth keeping."
    )


def _write_state(project_dir: Path, payload: dict[str, Any]) -> None:
    path = _reminder_path(project_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _read_state(project_dir: Path) -> dict[str, Any] | None:
    path = _reminder_path(project_dir)
    if not path.exists():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return None
    return payload if isinstance(payload, dict) else None


def _clear_state(project_dir: Path) -> None:
    path = _reminder_path(project_dir)
    if path.exists():
        path.unlink()


def _is_write_tool(tool_name: str) -> bool:
    lowered = tool_name.lower()
    return lowered == "write" or lowered.endswith("__write") or WRITE_TOOL_PATTERN.search(tool_name) is not None


def main() -> int:
    try:
        payload = json.load(sys.stdin)
    except json.JSONDecodeError:
        return 0

    if not isinstance(payload, dict):
        return 0

    event_name = payload.get("hook_event_name")
    project_dir = _project_dir()
    transcript_raw = payload.get("transcript_path")
    transcript_path = Path(transcript_raw) if isinstance(transcript_raw, str) and transcript_raw else None

    if event_name in {"Stop", "SessionEnd"} and transcript_path is not None:
        write_result = _auto_write_from_transcript(project_dir, transcript_path)
        if write_result.get("decision") in {"written", "updated"}:
            _clear_state(project_dir)
            return 0
        should_remind, evidence = _should_remind(transcript_path)
        if should_remind and write_result.get("reason") != "cache_write_already_present":
            _write_state(
                project_dir,
                {
                    "pending": True,
                    "evidence": evidence,
                    "message": _reminder_message({**evidence, "auto_write_reason": write_result.get("reason")}),
                },
            )
        else:
            _clear_state(project_dir)
        return 0

    if event_name == "SessionStart":
        state = _read_state(project_dir)
        if isinstance(state, dict) and state.get("pending"):
            sys.stderr.write(state.get("message") or "Explore Cache reminder pending.\n")
            if not str(state.get("message") or "").endswith("\n"):
                sys.stderr.write("\n")
        return 0

    if event_name == "UserPromptSubmit":
        state = _read_state(project_dir)
        if isinstance(state, dict) and state.get("pending"):
            sys.stdout.write((state.get("message") or "") + "\n")
            _clear_state(project_dir)
        return 0

    if event_name == "PreToolUse":
        tool_name = payload.get("tool_name")
        if isinstance(tool_name, str) and _is_write_tool(tool_name):
            output = {
                "hookSpecificOutput": {
                    "hookEventName": "PreToolUse",
                    "permissionDecision": "ask",
                    "permissionDecisionReason": "Explore Cache suggests confirming this write before saving a new cache entry.",
                }
            }
            sys.stdout.write(json.dumps(output, ensure_ascii=False) + "\n")
        return 0

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
