# Explore Cache

Local persistent exploration cache for coding agents.

It stores code-exploration results on disk, reuses them across sessions, and uses git-aware freshness checks to avoid rereading the same parts of a repo.

## Install

```bash
python3 -m pip install -e .
```

## Quick start

```bash
explore-cache init --project /path/to/repo
explore-cache write --project /path/to/repo \
  --task "fix login flow" \
  --files src/auth/login.ts src/auth/session.ts \
  --tags auth login \
  --summary "Auth logic is centered in src/auth"
explore-cache lookup --project /path/to/repo --query "login redirect bug"
explore-cache lookup --project /path/to/repo --query "login redirect bug" --format json
explore-cache stats --project /path/to/repo
explore-cache report --project /path/to/repo
```

## What it does

- Persists exploration chunks under `explore-cache/`
- Scores matches by query, tags, paths, access history, and freshness
- Marks chunks stale when watched files or directories change
- Exposes `init`, `write`, `lookup`, `status`, and `invalidate`
- Provides `stats` for access counts, freshness, and cache health
- Provides `report` for estimated and optional DeepSeek-validated token savings

## Open source shape

- Primary form: CLI
- Integration form: Claude hook
- Compatibility layer: MCP adapter

## Claude hook

After installing the package, a pre-start hook can inject relevant cache entries:

```json
{
  "hooks": {
    "pre-start": "python3 -m explore_cache.cli lookup --project \"$PWD\" --query \"$CLAUDE_USER_INPUT\" 2>/dev/null || true"
  }
}
```

At the end of a useful exploration session, write a chunk:

```bash
python3 -m explore_cache.cli write \
  --project . \
  --task "current task" \
  --files src/auth/login.ts src/auth/session.ts \
  --tags auth login \
  --summary "Short architecture note"
```

## Automatic sessions

```bash
session_id=$(python3 -m explore_cache.cli session-start --project . --task "inspect module" | jq -r .session_id)
python3 -m explore_cache.cli lookup --project . --query "module hello" --session-id "$session_id"
python3 -m explore_cache.cli session-end --project . --session-id "$session_id" --files src/mod.py --summary "Module contains hello"
python3 -m explore_cache.cli session-show --project . --session-id "$session_id"
```

## DeepSeek report

`report` supports an optional DeepSeek check:

```bash
export DEEPSEEK_API_KEY=...
explore-cache report --project . --deepseek-api-key "$DEEPSEEK_API_KEY"
```
