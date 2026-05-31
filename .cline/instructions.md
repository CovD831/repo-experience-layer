# Repository Experience Layer

This project uses `explore-cache` MCP to passively cache code exploration.

## Before reading code
Call `lookup` to check if this area was explored before. Keywords: file names, features.

## At session end
Call `explore-workflow` with `task`, `query`, and `auto_end: true`.
Or call `write` with `task` + `files` if you formed reusable understanding.

## Skip writing for: typos, git-derivable changes, sensitive files.
