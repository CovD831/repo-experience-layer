# Repository Experience Layer 0.1.0-rc.1 Release Notes

## Release

- Version: 0.1.0-rc.1
- Date: 2026-05-29
- Validated commit: 79def060bc2d661e5ebac3ac306ace695490feb0
- Type: release candidate

## Summary

- One-line release summary: Release candidate for the passive repo experience layer, covering real workflow dogfood, external adoption smoke, RC evidence, doctor severity, clean install, and known issue policy.
- Primary audience: maintainers and agent-client adopters.
- Upgrade risk: medium

## Highlights

- Added release smoke scenarios for real-use dogfood, new-project onboarding, packaging entrypoints, clean install, and RC evidence aggregation.
- Added doctor severity with release-blocking classification for Codex runtime and Desktop adoption diagnostics.
- Added release checklist, RC evidence artifact format, release notes template, and known issues policy.
- Extended documentation and manifest coverage so agents can find release, adoption, and governance docs from `llms.txt` and `context7.json`.

## Validation Evidence

- RC evidence artifact: `release-evidence/0.1.0-rc.1/rc-evidence.json`
- Full test result: `pytest -q` passed, 178 tests in 74.30s.
- Docs check result: `python -m explore_cache.cli docs check --project . --format text` reported `status: ok`.
- Clean install smoke: included in `rc-evidence`, passed.
- Codex Desktop smoke: `verify --scenario codex-desktop` passed with same-session wrap-up.
- Known release blockers: none, classified by `docs/known-issues-policy.md`.

## Doctor Severity

- Highest severity: warning
- Release blocking: false
- Warnings:
  - Runtime MCP command works, but global Codex config does not persist the explore-cache server.
- Resolved warnings:
  - Removed project-level approval friction for `explore-workflow`.
  - Closed a stale historical Desktop thread-bound session; doctor now reports Desktop lifecycle healthy.
- Post-cutover readiness:
  - Integration score: 88/100
  - Approval locations: 0
  - Stale thread-bound active sessions: 0
  - Desktop workflow ready: true
- Advisory items: none

## Compatibility Notes

- Python versions: current local validation used the active project interpreter and clean-install temporary venv with system site packages.
- CLI entrypoints: `explore-cache`, `python -m explore_cache.cli`, and `explore-cache-mcp` validated through release packaging and clean install smoke.
- MCP entrypoints: MCP tools manifest validated and required release tools present.
- Client integrations affected: Codex Desktop / CLI docs and doctor paths; Claude, Cursor, VS Code Copilot, Windsurf, Cline, and Roo docs remain linked from the docs index.

## Known Issues

- Blocking: none.
- Warnings:
  - Accepted: persistent global Codex MCP config is missing on this machine, although runtime command and stdio handshake work.
- Advisory: none.

## Cutover Notes

- Tag: not created yet.
- Push: not pushed yet.
- Follow-up owner: maintainer.
- Next planned milestone: Phase 8 final release cutover or Phase 9 adoption hardening.
