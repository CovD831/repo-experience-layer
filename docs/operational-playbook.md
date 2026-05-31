# Operational Playbook

This playbook is the day-to-day operating guide for Repository Experience Layer. Use it when cache behavior is unclear, a workflow did not close cleanly, reference context looks mixed up, or release hardening needs a repeatable path.

## Daily Use

Use `explore-workflow` at task start. Treat `read_plan.next_action` as the first routing signal:

- `use_cache`: read the returned leaf/chunk citations first, then inspect source only where the task still needs proof.
- `read_suggested_files`: open `read_files_if_needed` in order; graph and memory have localized the likely area.
- `expand_context`: expand the cited chunk/leaf before broad source search.
- `no_match`: explore normally and let wrap-up decide whether anything was worth caching.

Use `lookup` or `search` manually when the workflow response is too broad. Prefer `search` for quick candidate scanning, `lookup --detail-level 2` for compact excerpts, and `get-chunks` only after choosing specific chunk ids.

Use `write` only for deliberate high-quality notes or client fallback. Normal agent sessions should prefer `explore-workflow` with `auto_end=true` at wrap-up.

## Maintenance Actions

Use `report --format json` first. It gives the current trust picture: observability, effectiveness, source summary, session health, performance guardrails, and recent quality action summaries.

Use `quality plan` when report warnings mention stale graph files, duplicate leaves, relation candidates, stale chunks, unsupported experience leaves, or session cleanup. Use `quality apply` only for low-risk supported actions: graph refresh, pending relation creation, and session cleanup preview.

Use `maintenance` for cache health and missing chunk/index repair. It is not a normal task-start command.

Use `invalidate` when a chunk is known wrong or obsolete. Prefer invalidation over deletion unless the user explicitly wants removal.

Use `ledger` after `quality apply`, `sync import`, or maintenance to verify what changed. The ledger is an audit trail, not a source of task decisions.

## Failure Diagnosis

Cache miss:

- Check whether the query is too broad or path-heavy.
- Try `search` with a narrower symbol, file, feature, or error string.
- If graph should know the file, run `quality plan` and look for graph refresh actions.

Source confusion:

- Inspect `source_filter`, `source_scopes`, and `observability.source_summary`.
- Use `source_kind=workspace` for current repo facts.
- Use `source_kind=reference` and a `source_root` for imported reference context.

Wrap-up missing:

- In Codex Desktop, run `doctor --agent codex --project .` and check Desktop lifecycle diagnostics.
- Verify the agent called `explore-workflow` with `lifecycle_phase=wrap_up`, `auto_end=true`, and `response_mode=silent` or `attention`.
- Use `report.observability.session_health` to inspect thread binding, task_start, wrap_up, and auto_end counts.

Performance warnings:

- Narrow the query.
- Lower `detail_level`.
- Add `source_kind` / `source_root`.
- Index only specific files or language when graph guardrails mention large file sets.

Experience leaf doubts:

- Treat `pitfall`, `failed_attempt`, `negative_hint`, `invariant`, and `test_hint` as advisory.
- Re-read cited files before relying on them.
- Use `quality plan` when report shows stale or unsupported experience leaves.

## Reference Context

Keep external projects in `reference_repos/`; the directory is local research material and ignored by git. Summarize reference findings through sync import or explicit `write` calls with `source_kind=reference` / `source_root=reference_repos/name`.

Never treat reference repo files as workspace code facts. A reference hit is inspiration or boundary evidence; current implementation work still needs workspace source reads.

## Release Closeout

Use `docs/release-checklist.md` as the single source for gate command bundles. This playbook explains when and why to use the tools; it does not duplicate the release gate commands.
