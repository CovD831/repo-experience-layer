from __future__ import annotations

import re
from pathlib import Path

SENSITIVE_PATTERNS = [
    re.compile(r"(^|/)\.env(\..*)?$"),
    re.compile(r"(^|/)[^/]*token[^/]*$", re.I),
    re.compile(r"(^|/)[^/]*secret[^/]*$", re.I),
    re.compile(r"(^|/)[^/]*credential[^/]*$", re.I),
    re.compile(r"(^|/)[^/]*password[^/]*$", re.I),
    re.compile(r"(^|/)[^/]*\.pem$", re.I),
    re.compile(r"(^|/)[^/]*\.key$", re.I),
    re.compile(r"(^|/)[^/]*\.crt$", re.I),
    re.compile(r"(^|/)[^/]*\.p12$", re.I),
    re.compile(r"(^|/)[^/]*\.pfx$", re.I),
    re.compile(r"(^|/)[^/]*id_rsa.*$", re.I),
    re.compile(r"(^|/)\.ssh/.*", re.I),
]

TOKEN_LINE_RE = re.compile(r"(?i)\b(api[_-]?key|token|secret|password|credential)\b\s*[:=]\s*\S+")


def is_sensitive_path(path: str) -> bool:
    normalized = path.replace("\\", "/")
    return any(pattern.search(normalized) for pattern in SENSITIVE_PATTERNS)


def filter_sensitive_paths(paths: list[str]) -> list[str]:
    return [path for path in paths if not is_sensitive_path(path)]


def sanitize_summary(summary: str, max_chars: int = 800) -> str:
    cleaned = TOKEN_LINE_RE.sub("[REDACTED]", summary.strip())
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    if len(cleaned) > max_chars:
        cleaned = cleaned[: max_chars - 3].rstrip() + "..."
    return cleaned


def slugify(text: str, fallback: str = "chunk") -> str:
    text = text.lower().strip()
    text = re.sub(r"[^a-z0-9]+", "-", text)
    text = re.sub(r"-{2,}", "-", text).strip("-")
    return text or fallback


def path_prefix(path: str) -> str:
    return str(Path(path).parent).replace("\\", "/")
