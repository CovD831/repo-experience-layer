from __future__ import annotations

import ast
import hashlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .security import is_sensitive_path

GRAPH_IGNORED_PARTS = {
    ".git",
    "explore-cache",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    ".venv",
    "venv",
    "node_modules",
    "build",
    "dist",
    "coverage",
}


@dataclass
class GraphFileFacts:
    file: str
    file_hash: str
    symbols: list[dict[str, Any]] = field(default_factory=list)
    imports: list[dict[str, Any]] = field(default_factory=list)
    references: list[dict[str, Any]] = field(default_factory=list)


def should_index_python_path(relpath: str) -> bool:
    path = Path(relpath)
    if path.suffix != ".py" or is_sensitive_path(relpath):
        return False
    return not any(part in GRAPH_IGNORED_PARTS for part in path.parts)


def discover_python_files(project_root: Path) -> list[str]:
    files: list[str] = []
    for path in project_root.rglob("*.py"):
        rel = path.relative_to(project_root).as_posix()
        if should_index_python_path(rel):
            files.append(rel)
    return sorted(files)


def index_python_file(project_root: Path, relpath: str) -> GraphFileFacts:
    path = project_root / relpath
    text = path.read_text(encoding="utf-8", errors="replace")
    file_hash = hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]
    try:
        tree = ast.parse(text, filename=relpath)
    except SyntaxError:
        return GraphFileFacts(file=relpath, file_hash=file_hash)
    visitor = _PythonGraphVisitor(relpath)
    visitor.visit(tree)
    return GraphFileFacts(
        file=relpath,
        file_hash=file_hash,
        symbols=visitor.symbols,
        imports=visitor.imports,
        references=visitor.references,
    )


class _PythonGraphVisitor(ast.NodeVisitor):
    def __init__(self, relpath: str):
        self.relpath = relpath
        self.scope: list[str] = []
        self.symbols: list[dict[str, Any]] = []
        self.imports: list[dict[str, Any]] = []
        self.references: list[dict[str, Any]] = []

    def visit_Import(self, node: ast.Import) -> None:
        for alias in node.names:
            self.imports.append(
                {
                    "module": alias.name,
                    "name": alias.name.split(".")[0],
                    "alias": alias.asname or "",
                    "kind": "import",
                    "line": node.lineno,
                }
            )
        self.generic_visit(node)

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        module = "." * int(node.level or 0) + (node.module or "")
        for alias in node.names:
            self.imports.append(
                {
                    "module": module,
                    "name": alias.name,
                    "alias": alias.asname or "",
                    "kind": "import_from",
                    "line": node.lineno,
                }
            )
        self.generic_visit(node)

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        self._add_symbol(node, "class")
        self.scope.append(node.name)
        self.generic_visit(node)
        self.scope.pop()

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self._add_symbol(node, "function")
        self.scope.append(node.name)
        self.generic_visit(node)
        self.scope.pop()

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self._add_symbol(node, "async_function")
        self.scope.append(node.name)
        self.generic_visit(node)
        self.scope.pop()

    def visit_Call(self, node: ast.Call) -> None:
        reference_name = _call_name(node.func)
        if reference_name:
            self.references.append(
                {
                    "symbol_name": ".".join(self.scope),
                    "reference_name": reference_name,
                    "kind": "call",
                    "line": getattr(node, "lineno", 0),
                    "col": getattr(node, "col_offset", 0),
                    "context": ".".join(self.scope),
                }
            )
        self.generic_visit(node)

    def _add_symbol(self, node: ast.AST, kind: str) -> None:
        name = getattr(node, "name", "")
        qualname = ".".join([*self.scope, name]) if self.scope else name
        self.symbols.append(
            {
                "name": name,
                "qualname": qualname,
                "kind": kind,
                "line_start": getattr(node, "lineno", 0),
                "line_end": getattr(node, "end_lineno", getattr(node, "lineno", 0)),
                "col_start": getattr(node, "col_offset", 0),
                "col_end": getattr(node, "end_col_offset", 0),
                "signature": _signature(node),
            }
        )


def _call_name(node: ast.AST) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        base = _call_name(node.value)
        return f"{base}.{node.attr}" if base else node.attr
    if isinstance(node, ast.Call):
        return _call_name(node.func)
    return ""


def _signature(node: ast.AST) -> str:
    args = getattr(node, "args", None)
    if not args:
        return ""
    names = [arg.arg for arg in getattr(args, "args", [])]
    return f"({', '.join(names)})"
