# Explore Cache — Agent Instructions

This project uses `explore-cache` MCP to passively cache code exploration.

## Auto-capture (no action needed)
On Claude Code, Stop/SessionEnd hooks auto-scan your transcript and write
cache chunks when you read 3+ files with useful findings.

## Before reading code (optional)
Call `lookup` to check if this area was explored before.
Keywords: file names, feature names, directory names.

## At session end (if auto-capture did not fire)
Call `explore-workflow` with `task`, `query`, and `auto_end: true`.
Or call `write` with `task` + `files` if you formed reusable understanding.

## Skip writing for: typos, git-derivable changes, sensitive files.
