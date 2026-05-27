from __future__ import annotations

import ast
import hashlib
import re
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
    language: str = "python"
    symbols: list[dict[str, Any]] = field(default_factory=list)
    imports: list[dict[str, Any]] = field(default_factory=list)
    references: list[dict[str, Any]] = field(default_factory=list)


GRAPH_LANGUAGE_EXTENSIONS = {
    ".py": "python",
    ".js": "javascript",
    ".jsx": "javascript",
    ".mjs": "javascript",
    ".cjs": "javascript",
    ".ts": "typescript",
    ".tsx": "typescript",
}

JS_CONTROL_WORDS = {
    "if", "for", "while", "switch", "catch", "function", "return", "class",
    "new", "typeof", "void", "delete", "do", "else", "import", "export",
}


def graph_language_for_path(relpath: str) -> str | None:
    path = Path(relpath)
    if path.name.endswith(".d.ts"):
        return "typescript"
    return GRAPH_LANGUAGE_EXTENSIONS.get(path.suffix)


def should_index_graph_path(relpath: str, language: str | None = None) -> bool:
    path = Path(relpath)
    detected = graph_language_for_path(relpath)
    if not detected or is_sensitive_path(relpath):
        return False
    if language and detected != language:
        return False
    return not any(part in GRAPH_IGNORED_PARTS for part in path.parts)


def should_index_python_path(relpath: str) -> bool:
    return should_index_graph_path(relpath, language="python")


def discover_graph_files(project_root: Path, language: str | None = None) -> list[str]:
    files: list[str] = []
    def walk(directory: Path) -> None:
        try:
            entries = sorted(directory.iterdir(), key=lambda item: item.name)
        except OSError:
            return
        for path in entries:
            rel = path.relative_to(project_root).as_posix()
            if path.is_dir():
                if path.name not in GRAPH_IGNORED_PARTS:
                    walk(path)
                continue
            if path.is_file() and should_index_graph_path(rel, language=language):
                files.append(rel)

    walk(project_root)
    return sorted(files)


def discover_python_files(project_root: Path) -> list[str]:
    return discover_graph_files(project_root, language="python")


def index_graph_file(project_root: Path, relpath: str) -> GraphFileFacts:
    language = graph_language_for_path(relpath)
    if language == "python":
        return index_python_file(project_root, relpath)
    if language in {"javascript", "typescript"}:
        return index_javascript_file(project_root, relpath, language=language)
    path = project_root / relpath
    text = path.read_text(encoding="utf-8", errors="replace")
    file_hash = hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]
    return GraphFileFacts(file=relpath, file_hash=file_hash, language=language or "unknown")


def index_python_file(project_root: Path, relpath: str) -> GraphFileFacts:
    path = project_root / relpath
    text = path.read_text(encoding="utf-8", errors="replace")
    file_hash = hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]
    try:
        tree = ast.parse(text, filename=relpath)
    except SyntaxError:
        return GraphFileFacts(file=relpath, file_hash=file_hash, language="python")
    visitor = _PythonGraphVisitor(relpath)
    visitor.visit(tree)
    return GraphFileFacts(
        file=relpath,
        file_hash=file_hash,
        language="python",
        symbols=visitor.symbols,
        imports=visitor.imports,
        references=visitor.references,
    )


def index_javascript_file(project_root: Path, relpath: str, *, language: str | None = None) -> GraphFileFacts:
    path = project_root / relpath
    text = path.read_text(encoding="utf-8", errors="replace")
    file_hash = hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]
    detected_language = language or graph_language_for_path(relpath) or "javascript"
    parser = _JavaScriptGraphParser(relpath)
    parser.parse(text)
    return GraphFileFacts(
        file=relpath,
        file_hash=file_hash,
        language=detected_language,
        symbols=parser.symbols,
        imports=parser.imports,
        references=parser.references,
    )


class _JavaScriptGraphParser:
    def __init__(self, relpath: str):
        self.relpath = relpath
        self.symbols: list[dict[str, Any]] = []
        self.imports: list[dict[str, Any]] = []
        self.references: list[dict[str, Any]] = []
        self._current_class: str = ""
        self._class_depth: int | None = None
        self._current_object: str = ""
        self._object_depth: int | None = None
        self._brace_depth = 0

    def parse(self, text: str) -> None:
        in_block_comment = False
        for line_no, raw_line in enumerate(text.splitlines(), start=1):
            line, in_block_comment = _strip_js_comments(raw_line, in_block_comment)
            stripped = line.strip()
            if not stripped:
                self._update_scope(line)
                continue
            self._add_imports(stripped, line_no)
            self._add_symbols(stripped, line_no)
            self._add_references(stripped, line_no)
            self._update_scope(line)

    def _add_imports(self, line: str, line_no: int) -> None:
        import_from = re.match(r"import\s+(?:type\s+)?(.+?)\s+from\s+['\"]([^'\"]+)['\"]", line)
        if import_from:
            imported, module = import_from.groups()
            for name, alias in _js_import_names(imported):
                self.imports.append({"module": module, "name": name, "alias": alias, "kind": "import", "line": line_no})
            return
        side_effect = re.match(r"import\s+['\"]([^'\"]+)['\"]", line)
        if side_effect:
            module = side_effect.group(1)
            self.imports.append({"module": module, "name": module, "alias": "", "kind": "import_side_effect", "line": line_no})
            return
        export_from = re.match(r"export\s+(.+?)\s+from\s+['\"]([^'\"]+)['\"]", line)
        if export_from:
            exported, module = export_from.groups()
            if exported.strip() == "*":
                self.imports.append({"module": module, "name": "*", "alias": "", "kind": "export_from", "line": line_no})
                return
            for name, alias in _js_import_names(exported):
                self.imports.append({"module": module, "name": name, "alias": alias, "kind": "re_export", "line": line_no})
            return
        require = re.search(r"(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=\s*require\(['\"]([^'\"]+)['\"]\)", line)
        if require:
            name, module = require.groups()
            self.imports.append({"module": module, "name": name, "alias": "", "kind": "require", "line": line_no})

    def _add_symbols(self, line: str, line_no: int) -> None:
        default_arrow = re.match(
            r"export\s+default\s+(?:async\s+)?(?:\(([^)]*)\)|([A-Za-z_$][\w$]*))\s*=>",
            line,
        )
        if default_arrow:
            name = _js_default_export_name(self.relpath)
            args = default_arrow.group(1) if default_arrow.group(1) is not None else default_arrow.group(2) or ""
            self._add_symbol(name, name, self._js_function_kind(name), line_no, signature=_js_signature(args))
            return
        default_function = re.match(r"export\s+default\s+(?:async\s+)?function\s*\(([^)]*)\)", line)
        if default_function:
            name = _js_default_export_name(self.relpath)
            self._add_symbol(name, name, self._js_function_kind(name), line_no, signature=_js_signature(default_function.group(1)))
            return
        default_class = re.match(r"export\s+default\s+class(?:\s+extends\s+[A-Za-z_$][\w$.]*)?", line)
        if default_class:
            name = _js_default_export_name(self.relpath)
            self._add_symbol(name, name, "class", line_no, signature="")
            self._current_class = name
            self._class_depth = self._brace_depth
            return
        class_match = re.match(r"(?:export\s+default\s+|export\s+)?class\s+([A-Za-z_$][\w$]*)", line)
        if class_match:
            name = class_match.group(1)
            self._add_symbol(name, name, "class", line_no, signature="")
            self._current_class = name
            self._class_depth = self._brace_depth
            return
        function_match = re.match(r"(?:export\s+default\s+|export\s+)?(?:async\s+)?function\s+([A-Za-z_$][\w$]*)\s*\(([^)]*)\)", line)
        if function_match:
            name, args = function_match.groups()
            self._add_symbol(name, name, self._js_function_kind(name), line_no, signature=_js_signature(args))
            return
        arrow_match = re.match(
            r"(?:export\s+)?(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*(?::[^=]+)?=\s*(?:async\s+)?(?:\(([^)]*)\)|([A-Za-z_$][\w$]*))\s*=>",
            line,
        )
        if arrow_match:
            name = arrow_match.group(1)
            args = arrow_match.group(2) if arrow_match.group(2) is not None else arrow_match.group(3) or ""
            self._add_symbol(name, name, self._js_function_kind(name, fallback="arrow_function"), line_no, signature=_js_signature(args))
            return
        assigned_function = re.match(
            r"(?:export\s+)?(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*(?::[^=]+)?=\s*(?:async\s+)?function\s*\(([^)]*)\)",
            line,
        )
        if assigned_function:
            name, args = assigned_function.groups()
            self._add_symbol(name, name, self._js_function_kind(name), line_no, signature=_js_signature(args))
            return
        interface_match = re.match(r"(?:export\s+)?interface\s+([A-Za-z_$][\w$]*)", line)
        if interface_match:
            name = interface_match.group(1)
            self._add_symbol(name, name, "interface", line_no, signature="")
            return
        type_match = re.match(r"(?:export\s+)?type\s+([A-Za-z_$][\w$]*)\s*=", line)
        if type_match:
            name = type_match.group(1)
            self._add_symbol(name, name, "type", line_no, signature="")
            return
        object_match = re.match(r"(?:export\s+)?(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*(?::[^=]+)?=\s*\{", line)
        if object_match:
            self._current_object = object_match.group(1)
            self._object_depth = self._brace_depth
            return
        if self._current_class:
            method = re.match(r"(?:public\s+|private\s+|protected\s+|static\s+|async\s+)*([A-Za-z_$][\w$]*)\s*\(([^)]*)\)\s*(?::[^{]+)?\{?", line)
            if method and method.group(1) not in JS_CONTROL_WORDS:
                name, args = method.groups()
                self._add_symbol(name, f"{self._current_class}.{name}", "method", line_no, signature=_js_signature(args))
                return
        if self._current_object:
            object_method = re.match(r"([A-Za-z_$][\w$]*)\s*\(([^)]*)\)\s*(?::[^{]+)?\{?", line)
            object_arrow = re.match(r"([A-Za-z_$][\w$]*)\s*:\s*(?:async\s+)?(?:\(([^)]*)\)|([A-Za-z_$][\w$]*))\s*=>", line)
            object_function = re.match(r"([A-Za-z_$][\w$]*)\s*:\s*(?:async\s+)?function\s*\(([^)]*)\)", line)
            match = object_method or object_arrow or object_function
            if match and match.group(1) not in JS_CONTROL_WORDS:
                name = match.group(1)
                args = ""
                if object_method or object_function:
                    args = match.group(2) or ""
                else:
                    args = match.group(2) if match.group(2) is not None else match.group(3) or ""
                self._add_symbol(name, f"{self._current_object}.{name}", "object_method", line_no, signature=_js_signature(args))

    def _js_function_kind(self, name: str, *, fallback: str = "function") -> str:
        if Path(self.relpath).suffix in {".jsx", ".tsx"} and name[:1].isupper():
            return "component"
        return fallback

    def _add_references(self, line: str, line_no: int) -> None:
        for match in re.finditer(r"(?<!function\s)(?<!class\s)\b([A-Za-z_$][\w$]*(?:\.[A-Za-z_$][\w$]*)*)\s*\(", line):
            name = match.group(1)
            root = name.split(".", 1)[0]
            if root in JS_CONTROL_WORDS:
                continue
            context = self._current_class or self._current_object
            self.references.append(
                {
                    "symbol_name": context,
                    "reference_name": name,
                    "kind": "call",
                    "line": line_no,
                    "col": match.start(1),
                    "context": context,
                }
            )

    def _add_symbol(self, name: str, qualname: str, kind: str, line_no: int, *, signature: str) -> None:
        self.symbols.append(
            {
                "name": name,
                "qualname": qualname,
                "kind": kind,
                "line_start": line_no,
                "line_end": line_no,
                "col_start": 0,
                "col_end": 0,
                "signature": signature,
            }
        )

    def _update_scope(self, line: str) -> None:
        self._brace_depth += line.count("{") - line.count("}")
        if self._current_class and self._class_depth is not None and self._brace_depth <= self._class_depth:
            self._current_class = ""
            self._class_depth = None
        if self._current_object and self._object_depth is not None and self._brace_depth <= self._object_depth:
            self._current_object = ""
            self._object_depth = None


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
        self._add_symbol(node, self._python_function_kind(node, async_function=False))
        self.scope.append(node.name)
        self.generic_visit(node)
        self.scope.pop()

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self._add_symbol(node, self._python_function_kind(node, async_function=True))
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

    def _python_function_kind(self, node: ast.AST, *, async_function: bool) -> str:
        name = getattr(node, "name", "")
        if name.startswith("test_"):
            return "test_function"
        if self.scope:
            return "async_method" if async_function else "method"
        return "async_function" if async_function else "function"

    def _add_symbol(self, node: ast.AST, kind: str) -> None:
        name = getattr(node, "name", "")
        qualname = ".".join([*self.scope, name]) if self.scope else name
        decorator_items = [
            (decorator, decorator_name)
            for decorator in getattr(node, "decorator_list", [])
            if (decorator_name := _decorator_name(decorator))
        ]
        decorators = [decorator_name for _, decorator_name in decorator_items]
        for decorator, decorator_name in decorator_items:
            self.references.append(
                {
                    "symbol_name": qualname,
                    "reference_name": decorator_name,
                    "kind": "decorator",
                    "line": getattr(decorator, "lineno", getattr(node, "lineno", 0)),
                    "col": getattr(decorator, "col_offset", 0),
                    "context": qualname,
                }
            )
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
                "decorators": decorators,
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


def _decorator_name(node: ast.AST) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        base = _decorator_name(node.value)
        return f"{base}.{node.attr}" if base else node.attr
    if isinstance(node, ast.Call):
        return _decorator_name(node.func)
    return ""


def _strip_js_comments(line: str, in_block_comment: bool) -> tuple[str, bool]:
    output = ""
    index = 0
    while index < len(line):
        if in_block_comment:
            end = line.find("*/", index)
            if end == -1:
                return output, True
            index = end + 2
            in_block_comment = False
            continue
        block = line.find("/*", index)
        inline = line.find("//", index)
        if inline != -1 and (block == -1 or inline < block):
            output += line[index:inline]
            return output, False
        if block != -1:
            output += line[index:block]
            index = block + 2
            in_block_comment = True
            continue
        output += line[index:]
        break
    return output, in_block_comment


def _js_import_names(imported: str) -> list[tuple[str, str]]:
    imported = imported.strip()
    if imported.startswith("{") and imported.endswith("}"):
        names: list[tuple[str, str]] = []
        for part in imported.strip("{} ").split(","):
            piece = part.strip()
            if not piece:
                continue
            if " as " in piece:
                name, alias = [segment.strip() for segment in piece.split(" as ", 1)]
            else:
                name, alias = piece, ""
            names.append((name, alias))
        return names or [("", "")]
    if "," in imported:
        names = []
        for segment in imported.split(","):
            names.extend(_js_import_names(segment.strip()))
        return [(name, alias) for name, alias in names if name]
    if imported.startswith("* as "):
        return [(imported[len("* as "):].strip(), "")]
    return [(imported, "")] if imported else [("", "")]


def _js_default_export_name(relpath: str) -> str:
    stem = Path(relpath).stem
    cleaned = re.sub(r"[^A-Za-z0-9_$]", "", stem)
    if cleaned and re.match(r"^[A-Za-z_$]", cleaned):
        return cleaned
    return "default"


def _js_signature(args: str) -> str:
    names: list[str] = []
    for arg in args.split(","):
        name = arg.strip()
        if not name:
            continue
        name = name.split(":", 1)[0].split("=", 1)[0].strip()
        if name:
            names.append(name)
    return f"({', '.join(names)})"


def _signature(node: ast.AST) -> str:
    args = getattr(node, "args", None)
    if not args:
        return ""
    names = [arg.arg for arg in getattr(args, "args", [])]
    return f"({', '.join(names)})"
