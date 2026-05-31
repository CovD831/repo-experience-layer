# Reference Projects

This repo keeps external inspiration in `reference_repos/`. That directory is a local research area, ignored by git, and should not be treated as workspace source facts.

Clone attempts may fail in restricted network environments. If so, keep this document as the source of direction and clone the projects later when network access is available.

## Why Reference Projects Matter

Repository Experience Layer should not compete with stronger models or vendor coding agents as a planner. The durable direction is a passive repo experience layer: source-backed local memory, freshness, pitfalls, failed attempts, cross-agent continuity, and context budget control.

Reference projects help sharpen that direction without copying their product shape.

## Projects To Study

| Project | URL | What To Borrow | Boundary |
|---------|-----|----------------|----------|
| Kage | `https://github.com/kage-core/Kage` | Shared repo memory, source-backed memory packets, stale detection, relevant slices instead of whole-repo rereads. | Do not become a full review system or agent orchestrator. |
| Aictx Memory | `https://github.com/aictx/memory` | Human-editable local wiki, durable decisions, workflows, gotchas, task-focused loading. | Do not require users to manually curate a wiki for normal use. |
| Knowns | `https://github.com/knowns-dev/knowns` | AI-native project knowledge with tasks, specs, acceptance criteria, and structured context. | Do not become a project management OS. |
| codebase-memory-mcp | `https://github.com/DeusData/codebase-memory-mcp` | Token-aware codebase graph and MCP retrieval patterns. | Do not reduce Repository Experience Layer to structural indexing only. |
| MemOS | `https://github.com/MemTensor/MemOS` | General memory operating system ideas: memory lifecycle, scope, governance, and hybrid recall. | Keep repo-specific freshness and source evidence as the core. |

## Local Clone Commands

Run these from the repository root when network access is available:

```bash
mkdir -p reference_repos
git clone --depth 1 https://github.com/kage-core/Kage.git reference_repos/Kage
git clone --depth 1 https://github.com/aictx/memory.git reference_repos/aictx-memory
git clone --depth 1 https://github.com/knowns-dev/knowns.git reference_repos/knowns
git clone --depth 1 https://github.com/DeusData/codebase-memory-mcp.git reference_repos/codebase-memory-mcp
git clone --depth 1 https://github.com/MemTensor/MemOS.git reference_repos/MemOS
```

## Design Principles To Import

- Memory must be reviewable and source-backed.
- Retrieval should return the smallest useful slice.
- Stale memory should be visible and downgraded, not silently trusted.
- Agent-facing context should be structured for use, not written as human documentation.
- Decisions, pitfalls, failed attempts, invariants, and validation hints are more durable than source summaries.

## What Not To Import

- Full task planning or execution control.
- Large context replay as a feature.
- Black-box memory that cannot be inspected or invalidated.
- User workflows that require constant manual note maintenance.
- Product surfaces that duplicate Codex, Claude Code, Cursor, or project management tools.
