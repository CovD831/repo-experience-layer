from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path
from typing import Any

from .core import RepoExperienceLayer
from .security import strip_private_blocks


REMINDER_FILE = ".claude/explore-cache-write-reminder.json"
EXPLORE_CACHE_WRITE_PATTERN = re.compile(r"explore[_-]?cache.*write|explore-cache__write", re.IGNORECASE)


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


def _extract_paths_from_command(command: str) -> list[str]:
    candidates: list[str] = []
    for raw in re.findall(r"`([^`]+)`", command):
        candidates.extend(_split_path_like_tokens(raw))
    for raw in re.findall(r"(?<![\w./-])([A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)+)", command):
        candidates.append(raw)
    for raw in re.findall(r"(?<![\w./-])([A-Za-z0-9_.-]+\.[A-Za-z0-9_.-]+)", command):
        candidates.append(raw)
    return candidates


def _split_path_like_tokens(value: str) -> list[str]:
    tokens = re.split(r"[\s,]+", value.strip())
    return [token.strip("'\"") for token in tokens if token.strip("'\"")]


def _looks_like_path(value: str) -> bool:
    if not value or value.startswith(("http://", "https://")):
        return False
    if "/" not in value and "." not in value:
        return False
    if "/" not in value and value.count(".") == 1:
        return False
    return len(value) < 300


def _extract_signals(transcript_path: Path) -> tuple[set[str], bool]:
    read_files: set[str] = set()
    has_cache_write = False

    for event in _load_jsonl(transcript_path):
        tool_name = event.get("tool_name")

        # Precise cache write detection: actual MCP tool call names
        if tool_name and isinstance(tool_name, str):
            tool_lower = tool_name.lower()
            if "explore" in tool_lower and "cache" in tool_lower and "write" in tool_lower:
                has_cache_write = True
            if "explore" in tool_lower and "write" in tool_lower:
                has_cache_write = True

        # Path extraction from read-like tools via tool_input
        if isinstance(tool_name, str) and tool_name in {"Read", "Grep", "Glob", "LS", "Edit", "Write", "Bash"}:
            tool_input = event.get("tool_input")
            if isinstance(tool_input, dict):
                for key in ("path", "file", "target", "pattern"):
                    val = tool_input.get(key)
                    if isinstance(val, str) and _looks_like_path(val):
                        read_files.add(val)

        # Fallback: extract from command/shell/patch fields
        for key in ("command", "shell", "patch"):
            val = event.get(key)
            if isinstance(val, str):
                for candidate in _extract_paths_from_command(strip_private_blocks(val, "")):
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
    cache = RepoExperienceLayer(str(project_dir))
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
        "Repository Experience Layer reminder: useful exploration was detected but auto-capture skipped it. "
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


def _count_transcript_events(transcript_path: Path, event_type: str) -> int:
    """Count events of a given type in the transcript."""
    count = 0
    for event in _load_jsonl(transcript_path):
        tool_name = event.get("tool_name")
        if isinstance(tool_name, str) and tool_name.lower() == event_type.lower():
            count += 1
    return count


def _emit_session_report(project_dir: Path, transcript_path: Path, write_result: dict) -> None:
    """Emit a one-line session summary to stderr."""
    files_explored = len(write_result.get("files", []))
    lookup_count = _count_transcript_events(transcript_path, "lookup")
    decision = write_result.get("decision", "unknown")
    chunk_id = write_result.get("id", "none")
    sys.stderr.write(
        f"[explore-cache] session end: {files_explored} files explored, "
        f"{lookup_count} cache lookup(s), write={decision} ({chunk_id})\n"
    )


def _is_explore_cache_write_tool(tool_name: str) -> bool:
    return EXPLORE_CACHE_WRITE_PATTERN.search(tool_name) is not None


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
            chunk_id = write_result.get("id", "?")
            file_count = len(write_result.get("files", []))
            _emit_session_report(project_dir, transcript_path, write_result)
            sys.stderr.write(
                f"[explore-cache] auto-captured: {file_count} files -> chunk {chunk_id}\n"
            )
            return 0
        reason = write_result.get("reason", "unknown")
        read_count = write_result.get("evidence", {}).get("read_count", 0)
        if reason != "cache_write_already_present":
            should_remind, evidence = _should_remind(transcript_path)
            if should_remind:
                _write_state(
                    project_dir,
                    {
                        "pending": True,
                        "evidence": evidence,
                        "message": _reminder_message({**evidence, "auto_write_reason": reason}),
                    },
                )
            else:
                _clear_state(project_dir)
            sys.stderr.write(
                f"[explore-cache] skip auto-capture: {reason} ({read_count} files)\n"
            )
        else:
            sys.stderr.write(
                f"[explore-cache] cache write already present ({read_count} files explored)\n"
            )
        return 0

    if event_name == "SessionStart":
        # Show pending reminders from previous failed auto-capture
        state = _read_state(project_dir)
        if isinstance(state, dict) and state.get("pending"):
            sys.stderr.write(state.get("message") or "Repository Experience Layer reminder pending.\n")
            if not str(state.get("message") or "").endswith("\n"):
                sys.stderr.write("\n")

        # Auto-lookup: search cache for prior exploration based on user's prompt
        prompt = payload.get("prompt") or payload.get("first_user_message") or ""
        if isinstance(prompt, str) and len(prompt.strip()) >= 3:
            try:
                cache = RepoExperienceLayer(str(project_dir))
                result_text = cache.lookup(
                    prompt.strip(),
                    max_chunks=2,
                    output_format="json",
                    detail_level=1,
                    feedback_level="off",
                )
                result = json.loads(result_text)
                hit = result.get("lookup_hit", {})
                matched = hit.get("matched_chunks", 0)
                if matched > 0:
                    top_id = hit.get("top_chunk_id", "?")
                    sys.stderr.write(
                        f"[explore-cache] found {matched} prior exploration(s) "
                        f"matching your task (top: {top_id}). "
                        f"Call `lookup` for details.\n"
                    )
            except Exception:
                # Lookup failure should never block session start
                pass

        return 0

    if event_name == "UserPromptSubmit":
        state = _read_state(project_dir)
        if isinstance(state, dict) and state.get("pending"):
            sys.stdout.write((state.get("message") or "") + "\n")
            _clear_state(project_dir)
        return 0

    if event_name == "PreToolUse":
        # PreToolUse hook disabled for write tools since they are autoApproved
        # in .mcp.json. No extra permission prompt needed.
        return 0

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
