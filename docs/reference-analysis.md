# Reference Analysis for Phase 5

This document distills the local reference repos in `reference_repos/` into design guidance for Repository Experience Layer. It is not a feature list to copy. The goal is to sharpen Repository Experience Layer as an AI-native repo experience layer: passive, local, freshness-aware, low-noise, and non-decisional.

## Positioning Takeaway

The reference projects confirm that generic "memory" is too broad and likely to be absorbed by models, IDEs, and vendor coding agents. Repository Experience Layer should not compete as a planner, project manager, or full wiki. Its durable niche is narrower:

> Compress prior repo exploration into source-backed, freshness-aware experience signals that help agents read less, avoid repeated mistakes, and keep task decisions under the model's control.

## Project Notes

### Kage

Kage is the closest directional peer: shared repo memory for coding agents. The strongest ideas to borrow are:

- Memory packets are durable and reviewable; indexes and summaries are derived.
- Retrieval is the product. A memory that is not recalled at the right time is useless.
- Freshness and linked-file fingerprints turn code drift into review/update work.
- Packets can be classified as healthy, hot, cold, stale, disputed, ungrounded, pending, or generated.
- Memory access tracking can identify which memories are actually reused.
- Context reduction is measured explicitly, not assumed.

Repository Experience Layer should not copy Kage's broader collaboration system, human approval flow, or full lifecycle UI. Borrow packet discipline, freshness gates, access telemetry, and context-reduction proof.

### Aictx Memory

Aictx Memory frames memory as a local wiki for AI agents. The strongest ideas to borrow are:

- Durable project knowledge should be human-reviewable, local, and Git-aware.
- Agents should load task-focused packs rather than broad project encyclopedias.
- Saved knowledge has typed objects such as decisions, constraints, workflows, gotchas, sources, synthesis, questions, facts, and concepts.
- The save/no-save discipline is explicit: do not archive every transcript.
- Viewer and diff surfaces are part of trust, not decoration.

Repository Experience Layer should avoid requiring users to curate a wiki manually. Borrow typed memory objects, task-focused loading, reviewability, and save discipline.

### Knowns

Knowns is more of an AI-native project context system. The strongest ideas to borrow are:

- AI should read explicit, structured, versioned project artifacts instead of guessing.
- Files and references are the source of truth.
- Explicit references beat fuzzy memory for deterministic context loading.
- Simple concepts with strong guarantees are easier to trust long term.

Repository Experience Layer should not become a task/spec/acceptance-criteria project OS. Borrow explicit references, deterministic source links, and the principle that AI-native context should be inspectable as files.

### codebase-memory-mcp

codebase-memory-mcp is a structural analysis backend rather than an experience memory system. The strongest ideas to borrow are:

- Token efficiency claims must be backed by measurements.
- Structural queries can replace many file reads when scoped correctly.
- Graph artifacts and incremental indexing can reduce repeated indexing work.
- The LLM should remain the query translator and reasoning layer.

Repository Experience Layer should not compete on maximum language coverage or a deep compiler-grade graph. Borrow metric rigor, graph-assisted localization, and the "agent remains the intelligence layer" boundary.

### MemOS

MemOS is broad memory infrastructure. The strongest ideas to borrow are:

- Memory needs lifecycle operations: add, retrieve, edit, delete, feedback, and correction.
- Memory isolation and composition matter across users, projects, and agents.
- Feedback/correction is a first-class maintenance path.
- Long-term memory value comes from governance and lifecycle, not storage alone.

Repository Experience Layer should not become general personal memory or multi-modal memory infrastructure. Borrow feedback/correction vocabulary, lifecycle thinking, and memory isolation.

## Design Principles for Repository Experience Layer

- **Experience beats content**: prioritize pitfalls, failed attempts, invariants, scope hints, negative hints, and validation hints over broad source summaries.
- **Smallest useful slice**: recall should return the minimum context that lets the agent localize work.
- **Freshness first**: stale memory should be downgraded or shown as suppressed evidence, never silently trusted.
- **Evidence-backed hints**: every high-value leaf should cite files, symbols, tests, commands, or prior sessions.
- **No decision takeover**: read_plan can suggest where to look and what to verify, but not decide the implementation.
- **Reviewable local state**: memory should remain inspectable and portable even if indexes are rebuilt.
- **Context budget is a product metric**: track injected tokens, replaced source tokens, repeated reads avoided, and stale suppression.

## Phase 5 Minimal Slice

Phase 5 should start with a narrow implementation that changes the value shape without rewriting the whole system.

### 1. Experience Leaf Kinds

Add or formalize these leaf kinds:

- `orientation`: what this module/area does and how it fits.
- `scope_hint`: where similar work usually starts.
- `negative_hint`: tempting files/paths that were not relevant last time.
- `pitfall`: project-specific traps or fragile constraints.
- `failed_attempt`: a concrete attempted path that did not work, plus why.
- `invariant`: behavior or boundary future changes must preserve.
- `test_hint`: focused validation command or test path.

Each leaf should carry:

- `applicability`: when this hint applies.
- `evidence`: files, symbols, commands, tests, or session IDs.
- `freshness`: fresh/warm/stale/suppressed.
- `confidence`: low/medium/high.
- `validation_hint`: how an agent should verify it before relying on it.

### 2. Read Plan as Localization

Extend `read_plan` with compact experience sections:

- `orientation_hints`
- `scope_hints`
- `pitfalls`
- `failed_attempts`
- `negative_hints`
- `validation_hints`
- `suggested_first_reads`
- `defer_reads`

The language should be advisory: "historically relevant", "verify before use", "defer unless X appears".

### 3. Context Budget Metrics

Add report/effectiveness fields:

- `injected_tokens_estimate`
- `replaced_source_tokens_estimate`
- `context_reduction_ratio`
- `repeated_reads_avoided`
- `stale_suppression_count`
- `experience_leaf_reuse_count`
- `pitfall_reuse_count`

This should make Repository Experience Layer's value falsifiable. If injected context is not much smaller than replaced exploration, the system should say so.

### 4. Auto-write Extraction Upgrade

Keep the deterministic extractor, but add a second pass over summary/events/files to identify:

- "tried X, failed because Y" -> `failed_attempt`
- "do not edit/read X unless Y" -> `negative_hint`
- "must preserve X" -> `invariant`
- "run X after touching Y" -> `test_hint`
- "start in X for tasks like Y" -> `scope_hint`

The first version can be conservative and pattern-based. It should skip uncertain hints rather than invent them.

### 5. Governance and Review

Do not add a heavy review system yet. Start with:

- report counts by experience leaf kind
- quality plan suggestions for stale or unsupported experience leaves
- relation candidates for conflicting `pitfall` / `failed_attempt` / `invariant` leaves

## Explicit Non-goals

- No project management/task system.
- No autonomous planner or code modifier.
- No hidden black-box memory.
- No large transcript storage.
- No broad personal memory.
- No requirement that users manually maintain a wiki.
- No compiler-grade graph rewrite in Phase 5.

## Suggested Next PR

The next implementation PR should be deliberately small:

1. Add leaf kind constants/tests for `pitfall`, `failed_attempt`, `scope_hint`, `negative_hint`, `invariant`, and `test_hint`.
2. Extend auto-write extraction with conservative pattern detection.
3. Extend lookup/read_plan JSON with grouped experience hints.
4. Add effectiveness counters for injected/replaced token estimates and experience leaf reuse.
5. Add tests using a synthetic session that includes a failed attempt, a pitfall, a test command, and a negative path.

That PR would make the new direction real while preserving the current passive MCP workflow.
