# Release Checklist

This checklist is the Phase 4 release gate for Repository Experience Layer. It proves the passive cache still works as a real workflow layer, not just as isolated commands.

Run it before closing a Big Update, before tagging a release candidate, and after changes to workflow, MCP, docs, install, sync, quality, or performance behavior.

## Required Gate

```bash
python -m explore_cache.cli verify --project . --scenario rc-evidence --format text
python -m explore_cache.cli verify --project . --scenario real-use-dogfood --format text
python -m explore_cache.cli verify --project . --scenario new-project-onboarding --format text
python -m explore_cache.cli verify --project . --scenario release-packaging --format text
python -m explore_cache.cli verify --project . --scenario clean-install --format text
python -m explore_cache.cli docs check --project . --format text
pytest -q
```

Pass criteria:

- `rc-evidence` reports `ready_without_pytest: true`, `doctor_no_release_blockers: true`, and lists `pytest -q` as the remaining explicit test gate.
- `real-use-dogfood` reports a non-error scenario result and positive saved-token or adoption signal.
- `new-project-onboarding` reports init success, first wrap-up write/update, warm lookup hit, and same-session warm wrap-up close.
- `release-packaging` reports CLI help, MCP entry help, MCP tools manifest, and required tool names are all available.
- `clean-install` reports offline editable install success, console scripts load, MCP manifest parses, init works, and doctor emits JSON.
- `docs check` reports `status: ok`.
- Full test suite passes.
- Any unresolved `warning` or `advisory` item follows [Known Issues Policy](known-issues-policy.md).

## Codex / MCP Gate

Run this gate when changing Codex Desktop, MCP, Skill/plugin, heartbeat, approval, or install behavior.

```bash
python -m explore_cache.cli doctor --agent codex --project . --format text
python -m explore_cache.cli verify --project . --scenario codex-desktop --format text
```

Pass criteria:

- `doctor` does not report missing runtime assets that should exist in this workspace.
- `codex-desktop` proves task start and silent wrap-up can close the same thread-scoped session.
- Any warning is either expected for the local workspace or tracked in the Big Update notes.
- Warnings and advisories use [Known Issues Policy](known-issues-policy.md) when deciding whether they block release.

## Quality / Maintenance Gate

Run this gate when changing graph, lookup/search, relations, maintenance, ledger, sync, or report behavior.

```bash
python -m explore_cache.cli quality plan --project . --format json
python -m explore_cache.cli report --project . --format json
python -m explore_cache.cli ledger --project . --format text
```

Pass criteria:

- Quality actions are recommendations or low-risk supported actions only.
- Report includes observability, effectiveness, source summary, session health, and performance guardrails.
- Ledger output is readable and does not expose sensitive metadata.

## Packaging Gate

Run this gate before external adoption or release packaging work.

```bash
python -m explore_cache.cli --help
python -m explore_cache.cli mcp-tools
python -m explore_cache.mcp_entry --help
python -m explore_cache.cli verify --project . --scenario release-packaging --format text
python -m explore_cache.cli verify --project . --scenario clean-install --format text
```

Pass criteria:

- CLI entrypoints load without import errors.
- MCP tool manifest includes `explore-workflow`, `lookup`, `write`, `report`, `doctor`, `ledger`, and quality tools.
- Install docs still point to the same command names used by the CLI.

## Evidence To Record

For each Big Update closeout, record:

- Commands run and whether they passed.
- Any expected local warning from `doctor`, `report`, or `quality plan`.
- Whether `real-use-dogfood` showed same-session wrap-up and read adoption.
- Whether `new-project-onboarding` proved a new repo can initialize, write, and reuse cache on the second task.
- The RC evidence artifact location, using [RC Evidence Artifact](rc-evidence-artifact.md) as the format.
- The release notes draft, using [Release Notes Template](release-notes-template.md).
- Any unresolved known issue classification, using [Known Issues Policy](known-issues-policy.md).
- Any follow-up moved to the next Big Update.
