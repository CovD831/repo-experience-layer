# Known Issues Policy

Use this policy when closing a Big Update, cutting a release candidate, or deciding whether a local doctor finding can ship. The goal is to make release judgment repeatable: blocking items stop the release, warnings are explicit release notes entries, and advisory items stay visible without creating unnecessary churn.

## Severity Levels

`blocking` means the release cannot be tagged. Fix it before RC or final release. A blocking item breaks a required runtime path, prevents the CLI or MCP entrypoint from loading, corrupts cache state, loses user data, or makes the required gate unable to run.

`warning` means the release may continue only if the item is recorded in the RC evidence artifact and release notes. Warnings should include an owner or follow-up milestone when they are not purely local environment noise.

`advisory` means the release is not blocked. Record it when it affects adoption, ergonomics, optional integrations, or a future hardening pass.

`ok` means no action is required.

## Local State Examples

- Missing runtime assets, an unavailable MCP command, import failures, or a CLI entrypoint that cannot load are `blocking`.
- A missing persistent global MCP configuration is `warning` when the checked workspace runtime still works.
- Approval friction, manual setup friction, or a user prompt that makes no-touch adoption less smooth is `warning` unless it prevents the required workflow from running.
- A stale Codex Desktop thread session is `warning` when it indicates wrap-up did not close the active session. If it is historical noise and the current workflow closes correctly, it can be tracked as `advisory`.
- Optional plugin, marketplace, heartbeat, or discovery polish is `advisory` unless the release specifically promises no-touch Desktop adoption for that path.

## Release Use

Start from the doctor severity summary and the RC evidence result.

- If `severity.release_blocking` is true, do not tag the release.
- Copy unresolved `warning` and meaningful `advisory` items into the RC evidence artifact.
- Copy unresolved `warning` items into release notes under Known Issues.
- Move non-blocking follow-up work into the next Big Update or milestone.
- When in doubt, classify by user impact rather than implementation area: broken core workflow is blocking, degraded local setup is warning, optional polish is advisory.

## Evidence Fields

For each unresolved warning or advisory, record:

- Severity.
- Short description.
- Evidence source, such as doctor, verify scenario, docs check, or manual review.
- Owner or follow-up milestone.
- Why it does or does not block release.
