"""Standalone entry point for the explore-cache MCP server."""
from __future__ import annotations

import argparse

from .mcp_server import RepoExperienceLayerMCPServer


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="explore-cache-mcp")
    parser.add_argument("--project", default=".", help="Project root directory")
    args = parser.parse_args(argv)
    return RepoExperienceLayerMCPServer(args.project).serve()


if __name__ == "__main__":
    raise SystemExit(main())
