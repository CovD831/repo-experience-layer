from __future__ import annotations

import json
import os
import tempfile
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


INDEX_VERSION = 2


@dataclass
class ChunkLeafRecord:
    id: str
    chunk_id: str
    anchor: str
    title: str
    kind: str = "summary"
    source_kind: str = "workspace"
    source_root: str = "."
    files: list[str] = field(default_factory=list)
    symbols: list[str] = field(default_factory=list)
    tags: list[str] = field(default_factory=list)
    summary: str = ""
    evidence: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ChunkLeafRecord":
        return cls(**data)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "chunk_id": self.chunk_id,
            "anchor": self.anchor,
            "title": self.title,
            "kind": self.kind,
            "source_kind": self.source_kind,
            "source_root": self.source_root,
            "files": self.files,
            "symbols": self.symbols,
            "tags": self.tags,
            "summary": self.summary,
            "evidence": self.evidence,
            "metadata": self.metadata,
        }


@dataclass
class ChunkRecord:
    id: str
    path: str
    dirs: list[str] = field(default_factory=list)
    files: list[str] = field(default_factory=list)
    tags: list[str] = field(default_factory=list)
    base_commit: str | None = None
    created_at: str | None = None
    updated_at: str | None = None
    last_accessed_at: str | None = None
    access_count: int = 0
    invalidated: bool = False
    invalidated_at: str | None = None
    invalidated_reason: str | None = None
    file_fingerprints: list[str] = field(default_factory=list)
    dir_snapshots: dict[str, list[str]] = field(default_factory=dict)
    session_id: str | None = None
    parent_session_id: str | None = None
    agent_role: str | None = None
    source: str = "manual"
    metadata: dict[str, Any] = field(default_factory=dict)
    leaves: list[ChunkLeafRecord] = field(default_factory=list)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ChunkRecord":
        payload = dict(data)
        payload["leaves"] = [
            leaf if isinstance(leaf, ChunkLeafRecord) else ChunkLeafRecord.from_dict(leaf)
            for leaf in payload.get("leaves", [])
        ]
        return cls(**payload)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "path": self.path,
            "dirs": self.dirs,
            "files": self.files,
            "tags": self.tags,
            "base_commit": self.base_commit,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "last_accessed_at": self.last_accessed_at,
            "access_count": self.access_count,
            "invalidated": self.invalidated,
            "invalidated_at": self.invalidated_at,
            "invalidated_reason": self.invalidated_reason,
            "file_fingerprints": self.file_fingerprints,
            "dir_snapshots": self.dir_snapshots,
            "session_id": self.session_id,
            "parent_session_id": self.parent_session_id,
            "agent_role": self.agent_role,
            "source": self.source,
            "metadata": self.metadata,
            "leaves": [leaf.to_dict() for leaf in self.leaves],
        }


@dataclass
class IndexData:
    version: int
    project_root: str
    created_at: str
    updated_at: str
    chunks: dict[str, ChunkRecord] = field(default_factory=dict)
    tag_index: dict[str, list[str]] = field(default_factory=dict)
    dir_index: dict[str, list[str]] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "IndexData":
        chunks = {cid: ChunkRecord.from_dict(chunk) for cid, chunk in data.get("chunks", {}).items()}
        return cls(
            version=data.get("version", INDEX_VERSION),
            project_root=data.get("project_root", ""),
            created_at=data.get("created_at", iso_now()),
            updated_at=data.get("updated_at", iso_now()),
            chunks=chunks,
            tag_index={k: list(v) for k, v in data.get("tag_index", {}).items()},
            dir_index={k: list(v) for k, v in data.get("dir_index", {}).items()},
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "project_root": self.project_root,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "chunks": {cid: chunk.to_dict() for cid, chunk in self.chunks.items()},
            "tag_index": self.tag_index,
            "dir_index": self.dir_index,
        }


@dataclass
class SessionRecord:
    session_id: str
    project_root: str
    task: str
    agent_role: str = "main"
    parent_session_id: str | None = None
    source: str = "auto"
    created_at: str | None = None
    updated_at: str | None = None
    ended_at: str | None = None
    status: str = "active"
    summary: str | None = None
    files: list[str] = field(default_factory=list)
    tags: list[str] = field(default_factory=list)
    events: list[dict[str, Any]] = field(default_factory=list)
    write_result: dict[str, Any] | None = None
    metadata: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "SessionRecord":
        return cls(
            session_id=data["session_id"],
            project_root=data.get("project_root", ""),
            task=data.get("task", ""),
            agent_role=data.get("agent_role", "main"),
            parent_session_id=data.get("parent_session_id"),
            source=data.get("source", "auto"),
            created_at=data.get("created_at"),
            updated_at=data.get("updated_at"),
            ended_at=data.get("ended_at"),
            status=data.get("status", "active"),
            summary=data.get("summary"),
            files=list(data.get("files", [])),
            tags=list(data.get("tags", [])),
            events=list(data.get("events", [])),
            write_result=data.get("write_result"),
            metadata=dict(data.get("metadata", {})),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "session_id": self.session_id,
            "project_root": self.project_root,
            "task": self.task,
            "agent_role": self.agent_role,
            "parent_session_id": self.parent_session_id,
            "source": self.source,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "ended_at": self.ended_at,
            "status": self.status,
            "summary": self.summary,
            "files": self.files,
            "tags": self.tags,
            "events": self.events,
            "write_result": self.write_result,
            "metadata": self.metadata,
        }


def iso_now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


@contextmanager
def file_lock(lock_path: Path, timeout: float = 10.0):
    deadline = time.time() + timeout
    fd = None
    while time.time() < deadline:
        try:
            fd = os.open(lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.write(fd, str(os.getpid()).encode("utf-8"))
            break
        except FileExistsError:
            time.sleep(0.1)
    if fd is None:
        raise TimeoutError(f"could not acquire lock: {lock_path}")
    try:
        yield
    finally:
        try:
            os.close(fd)
        finally:
            try:
                os.unlink(lock_path)
            except FileNotFoundError:
                pass


def atomic_write_text(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", delete=False, dir=str(path.parent)) as tmp:
        tmp.write(content)
        tmp_path = Path(tmp.name)
    os.replace(tmp_path, path)


def atomic_write_json(path: Path, data: dict[str, Any]) -> None:
    atomic_write_text(path, json.dumps(data, indent=2, ensure_ascii=False, sort_keys=True) + "\n")


def load_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def markdown_frontmatter(data: dict[str, Any], body: str) -> str:
    lines = ["---"]
    for key, value in data.items():
        lines.extend(_dump_yaml_key(key, value, indent=0))
    lines.append("---")
    return "\n".join(lines) + "\n" + body.rstrip() + "\n"


def _dump_yaml_key(key: str, value: Any, indent: int) -> list[str]:
    pad = "  " * indent
    if value is None:
        return [f"{pad}{key}: null"]
    if isinstance(value, bool):
        return [f"{pad}{key}: {'true' if value else 'false'}"]
    if isinstance(value, (int, float)):
        return [f"{pad}{key}: {value}"]
    if isinstance(value, str):
        escaped = value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")
        return [f'{pad}{key}: "{escaped}"']
    if isinstance(value, list):
        if not value:
            return [f"{pad}{key}: []"]
        lines = [f"{pad}{key}:"]
        for item in value:
            if isinstance(item, dict):
                if indent >= 2:
                    escaped = json.dumps(item, ensure_ascii=False, sort_keys=True).replace("\\", "\\\\").replace('"', '\\"')
                    lines.append(f'{pad}  - "{escaped}"')
                    continue
                lines.append(f"{pad}  -")
                for subkey, subvalue in item.items():
                    lines.extend(_dump_yaml_key(subkey, subvalue, indent + 2))
            else:
                lines.append(f"{pad}  - {item}")
        return lines
    if isinstance(value, dict):
        if not value:
            return [f"{pad}{key}: {{}}"]
        lines = [f"{pad}{key}:"]
        for subkey, subvalue in value.items():
            lines.extend(_dump_yaml_key(subkey, subvalue, indent + 1))
        return lines
    return [f"{pad}{key}: {str(value)}"]


def parse_markdown_frontmatter(text: str) -> tuple[dict[str, Any], str]:
    if not text.startswith("---\n"):
        return {}, text
    end = text.find("\n---\n", 4)
    if end == -1:
        return {}, text
    raw = text[4:end]
    body = text[end + 5 :]
    try:
        import yaml  # type: ignore

        parsed = yaml.safe_load(raw) or {}
        if isinstance(parsed, dict):
            return parsed, body
    except Exception:
        pass
    return _parse_yaml_like(raw), body


def _parse_yaml_like(raw: str) -> dict[str, Any]:
    result: dict[str, Any] = {}
    lines = raw.splitlines()
    i = 0
    while i < len(lines):
        line = lines[i]
        if not line.strip():
            i += 1
            continue
        if ": " in line:
            key, value = line.split(": ", 1)
            result[key.strip()] = _parse_scalar(value.strip())
            i += 1
            continue
        if line.endswith(":"):
            key = line[:-1].strip()
            i += 1
            if i < len(lines) and lines[i].lstrip().startswith("-"):
                items: list[Any] = []
                while i < len(lines) and lines[i].lstrip().startswith("-"):
                    item_indent = len(lines[i]) - len(lines[i].lstrip(" "))
                    if item_indent != 2:
                        break
                    item = lines[i].lstrip()[1:].strip()
                    i += 1
                    if item:
                        items.append(_parse_scalar(item))
                        continue
                    nested_item: dict[str, Any] = {}
                    while i < len(lines):
                        nested_indent = len(lines[i]) - len(lines[i].lstrip(" "))
                        if nested_indent <= item_indent:
                            break
                        sub = lines[i].strip()
                        if sub.endswith(":"):
                            subkey = sub[:-1].strip()
                            i += 1
                            nested_list: list[Any] = []
                            while i < len(lines):
                                list_indent = len(lines[i]) - len(lines[i].lstrip(" "))
                                if list_indent <= nested_indent:
                                    break
                                list_item = lines[i].lstrip()
                                if not list_item.startswith("-"):
                                    break
                                nested_list.append(_parse_scalar(list_item[1:].strip()))
                                i += 1
                            nested_item[subkey] = nested_list
                            continue
                        if ": " in sub:
                            subkey, subvalue = sub.split(": ", 1)
                            nested_item[subkey.strip()] = _parse_scalar(subvalue.strip())
                        i += 1
                    items.append(nested_item)
                result[key] = items
            else:
                nested: dict[str, Any] = {}
                while i < len(lines) and lines[i].startswith("  "):
                    sub = lines[i].strip()
                    if ": " in sub:
                        subkey, subvalue = sub.split(": ", 1)
                        nested[subkey.strip()] = _parse_scalar(subvalue.strip())
                    i += 1
                result[key] = nested
            continue
        i += 1
    return result


def _parse_scalar(value: str) -> Any:
    if value in {"null", "~"}:
        return None
    if value in {"true", "false"}:
        return value == "true"
    if value.startswith('"') and value.endswith('"'):
        unescaped = value[1:-1].replace("\\n", "\n").replace('\\"', '"').replace("\\\\", "\\")
        if unescaped.startswith(("{", "[")):
            try:
                return json.loads(unescaped)
            except json.JSONDecodeError:
                pass
        return unescaped
    try:
        if "." in value:
            return float(value)
        return int(value)
    except ValueError:
        return value
