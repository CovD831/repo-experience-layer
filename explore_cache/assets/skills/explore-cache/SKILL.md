---
name: explore-cache
description: Use when working on coding tasks in a repository that has the explore-cache MCP server available. It guides Codex to call explore-workflow before code exploration, track important files during work, and silently wrap up with auto_end so reusable code understanding is cached across sessions.
metadata:
  short-description: Use explore-cache MCP as passive code memory
---

# Repository Experience Layer Workflow

Repository Experience Layer is a passive memory layer. It should not decide the task for you; it only helps avoid re-reading code that was already explored.

When project documentation is needed, read `llms.txt` first. Use `docs/agent-usage.md` for client behavior and `docs/architecture.md` for implementation context.

## Default workflow

1. **Before reading code for a coding task**, call the `explore-workflow` MCP tool first. `explore_workflow` is a compatibility alias with identical behavior when the client exposes underscore names. Use:
   - `task`: the user's task in one sentence
   - `query`: compact search keywords, including feature names, file names, errors, or modules when known
   - `lifecycle_phase`: `task_start` when the client/thread context supports it
   - `lookup_mode`: `auto`
   - `response_mode`: `minimal` unless you need debug details

   Prefer `leaf_hits` when present: they are fine-grained knowledge units inside a chunk and cite `explore-cache://chunk/<chunk-id>#leaf/<leaf-id>`.
   If the response includes `read_plan`, follow `next_action`: use cached leaves for `use_cache`, read `read_files_if_needed` for `read_suggested_files`, expand recommendations for `expand_context`, and explore normally for `no_match`.
   If `read_plan` includes `recommended_symbols` or `impact_files`, use them as code-navigation hints before broad file search.

2. **During work**, keep a concise list of meaningful files read or changed. Do not record secrets, `.env`, credentials, private keys, or large generated/vendor files.

3. **Before the final response**, if you read 2+ meaningful files and formed reusable understanding, you must call `explore-workflow` / `explore_workflow` again with:
   - `auto_end: true`
   - `lookup_mode: auto`
   - `response_mode: silent` for heartbeat or quiet wrap-up; use `attention` when no-op background calls should return nothing; use `minimal` when you need a visible compact result
   - `files`: meaningful source/docs/config files explored
   - `summary`: 1-3 sentences of reusable understanding
   - `tags`: optional compact topic tags
   - `lifecycle_phase`: `wrap_up` when the client/thread context supports it

   Auto-write may return `leaves_written`, `leaves_skipped`, and `leaf_kinds`; for Python files it may also return `graph_files_indexed`, `graph_symbols_attached`, `graph_imports_attached`, and `graph_references_attached` after lazily indexing only the files you provided. Treat these as passive cache telemetry, not task decisions.

4. **Skip wrap-up** for tiny tasks where no reusable understanding was formed, such as typo fixes, formatting-only edits, or tasks with fewer than two meaningful files read.

## Codex Desktop no-touch path

For Codex Desktop, the preferred adoption path is:

1. Install the full bundle with `explore-cache install-codex --project . --global --plugin --marketplace --heartbeat-template`.
2. Verify setup with `explore-cache doctor --agent codex --project .`.
3. On task start, call `explore-workflow` with `lifecycle_phase=task_start`, `lookup_mode=auto`, and `response_mode=minimal`.
4. On quiet thread follow-up or wrap-up, call `explore-workflow` with `lifecycle_phase=wrap_up`, `auto_end=true`, `lookup_mode=auto`, and `response_mode=silent` or `attention`.

If `doctor` reports low workflow adoption, missing wrap-up, or approval friction, treat its `Action plan` as setup guidance. Do not manually edit `thread_index.json`; the MCP server owns same-thread binding, stale binding recovery, and silent no-op heartbeat behavior.

## What to cache

Cache only information useful to a future coding agent:

- module responsibilities and relationships
- non-obvious configuration or integration details
- test patterns and validation commands
- lifecycle, entrypoint, or data-flow findings

Do not cache:

- secrets or sensitive file contents
- conclusions that are obvious from a small git diff
- speculative plans that were not verified
- bulky command output

## Failure behavior

If the MCP tool is unavailable or fails, silently continue the user task normally. Do not block, retry repeatedly, or ask the user about caching.

If the client exposes both low-level tools (`lookup`, `write`, `session-*`) and workflow tools, prefer canonical `explore-workflow`; use alias `explore_workflow` only when that is the available or better-supported client name.

Use `maintenance` only when diagnosing cache health or when `doctor` reports missing chunks; do not run it during normal task flow.

For quality diagnostics, prefer MCP `report` or CLI `explore-cache report --format json` and inspect the `observability` section. Use `quality-plan` / `explore-cache quality plan` for repair suggestions; use `quality-apply` only for explicit low-risk maintenance such as graph refresh, pending relation creation, or session cleanup preview. Treat auto-read/write rates, graph health, leaf quality, and relation warnings as maintenance signals, not task decisions.
