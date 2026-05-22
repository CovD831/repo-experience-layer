from __future__ import annotations

import os
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable


@dataclass
class GitContext:
    repo_root: str | None
    head_commit: str | None
    branch: str | None


def _run_git(args: list[str], cwd: str) -> str:
    result = subprocess.run(
        ["git", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
        text=True,
    )
    return result.stdout.strip()


def repo_root(project: str) -> str | None:
    try:
        return _run_git(["rev-parse", "--show-toplevel"], project)
    except Exception:
        return None


def git_context(project: str) -> GitContext:
    root = repo_root(project)
    if not root:
        return GitContext(None, None, None)
    try:
        head = _run_git(["rev-parse", "HEAD"], root)
    except Exception:
        head = None
    try:
        branch = _run_git(["rev-parse", "--abbrev-ref", "HEAD"], root)
    except Exception:
        branch = None
    return GitContext(root, head, branch)


def tracked_changes_since(base_commit: str | None, project_root: str) -> list[str]:
    if not base_commit:
        return []
    try:
        out = _run_git(["diff", "--name-only", f"{base_commit}..HEAD"], project_root)
        return [line.strip() for line in out.splitlines() if line.strip()]
    except Exception:
        return []


def uncommitted_changes(project_root: str) -> list[str]:
    try:
        out = _run_git(["status", "--porcelain"], project_root)
    except Exception:
        return []
    paths: list[str] = []
    for line in out.splitlines():
        if len(line) >= 3:
            candidate = line[2:].strip()
            if " -> " in candidate:
                candidate = candidate.split(" -> ", 1)[1]
            paths.append(candidate)
    return paths


def merge_base(base_commit: str | None, head_commit: str | None, project_root: str) -> str | None:
    if not base_commit or not head_commit:
        return None
    try:
        return _run_git(["merge-base", base_commit, head_commit], project_root)
    except Exception:
        return None


def path_is_under_dir(path: str, directory: str) -> bool:
    normalized_path = Path(path).as_posix().lstrip("./")
    normalized_dir = Path(directory).as_posix().rstrip("/")
    return normalized_path == normalized_dir or normalized_path.startswith(normalized_dir + "/")


def any_path_matches(paths: Iterable[str], watched_files: Iterable[str], watched_dirs: Iterable[str]) -> bool:
    watched_files_set = {Path(p).as_posix().lstrip("./") for p in watched_files}
    watched_dirs_list = [Path(d).as_posix().rstrip("/") for d in watched_dirs]
    for path in paths:
        normalized = Path(path).as_posix().lstrip("./")
        if normalized in watched_files_set:
            return True
        if any(path_is_under_dir(normalized, watched_dir) for watched_dir in watched_dirs_list):
            return True
    return False


def watched_dirs_from_files(files: Iterable[str]) -> list[str]:
    dirs = sorted({Path(f).parent.as_posix().lstrip("./") or "." for f in files})
    return dirs


def file_exact_match(dirty_paths: Iterable[str], watched_files: Iterable[str]) -> bool:
    """Check if any dirty file exactly matches a watched file."""
    dirty_set = {Path(p).as_posix().lstrip("./") for p in dirty_paths}
    watched_set = {Path(p).as_posix().lstrip("./") for p in watched_files}
    return bool(dirty_set & watched_set)


def is_ancestor(ancestor: str, descendant: str, project_root: str) -> bool:
    """Check if ancestor commit is an ancestor of descendant."""
    try:
        result = subprocess.run(
            ["git", "merge-base", "--is-ancestor", ancestor, descendant],
            cwd=project_root,
            capture_output=True,
        )
        return result.returncode == 0
    except Exception:
        return False
