# Repository Experience Layer — Agent Instructions

This project uses `explore-cache` MCP to passively cache code exploration.

## How it works
The `explore-cache` MCP server provides self-describing tools via the MCP protocol.
Read the tool descriptions for `lookup`, `write`, and `explore-workflow` for guidance.

## Auto-capture
On Claude Code, Stop/SessionEnd hooks auto-capture from transcript.
Other clients: call `explore-workflow` with `auto_end: true` at session end.

## Before reading code
Call `lookup` to check prior exploration. Keywords: file names, features.

## Skip writing for: typos, git-derivable changes, sensitive files.
