# Agent 使用指南

Repository Experience Layer 是被动仓库经验层。Agent 应该用它减少重复读代码、重复推理和重复踩坑，但不能把任务决策交给它。

## 共同规则

编码任务开始前，优先调用 `explore-workflow`：

```json
{
  "task": "用户任务的一句话描述",
  "query": "关键词 文件名 模块名 错误信息",
  "lookup_mode": "auto",
  "response_mode": "minimal",
  "lifecycle_phase": "task_start"
}
```

当响应包含 `read_plan` 时，先看 `next_action`：`use_cache` 时优先使用 `recommended_leaf_hits` / `expand_next`；`read_suggested_files` 时读取 `read_files_if_needed`；`expand_context` 时展开推荐 chunk/leaf；`no_match` 时按常规方式探索。

如果 `read_plan` 包含 `recommended_symbols`、`impact_files` 或 `graph_confidence`，先把这些当作结构化导航线索：优先读取相关 symbol 所在文件，再根据 leaf 记忆补足背景。Graph 推荐会尽量压低 `src/components/utils` 这类路径词噪音，但它仍只是导航事实；真正改动前仍要读取文件确认上下文。

高价值 leaf 更像专家笔记：orientation、scope_hint、negative_hint、pitfall、invariant、test_hint、failed_attempt。`read_plan` 会把它们分组到 scope、pitfall、failed attempt、negative 和 validation hints 中。Agent 应该把它们当成“少读和避坑的线索”，而不是最终结论。

任务接近收尾时，如果读了有意义的源码、文档或配置，并形成可复用理解，调用：

```json
{
  "auto_end": true,
  "lookup_mode": "auto",
  "response_mode": "silent",
  "lifecycle_phase": "wrap_up",
  "files": ["README.md", "explore_cache/core.py"],
  "summary": "1-3 句可复用发现",
  "tags": ["topic"]
}
```

auto-write 会尽量把本次 session 拆成 summary/file/module/test/decision leaves，并逐步优先沉淀坑点、失败尝试、局部边界和验证线索。对已读且可索引的 Python / JS / TS 文件，它会懒索引 code graph，并把 symbols/imports/references 作为 file/module leaf 的 metadata evidence；解析失败时自动降级，不影响普通写入。`write_result` 会返回 `leaves_written`、`leaves_skipped`、`leaf_kinds`，以及 `graph_files_indexed` / `graph_symbols_attached` / `graph_imports_attached` / `graph_references_attached`。低质量或重复 leaf 会被跳过。

`explore_workflow` 是 `explore-workflow` 的兼容别名。只有在客户端更适合下划线工具名时才优先使用别名。

`response_mode=attention` 可用于更像后台守护的 heartbeat：没有缓存命中、写入或需要裁决的事项时返回空对象；只有出现值得 agent 注意的信号时才返回摘要。

## 高级检索

默认仍然优先用 `explore-workflow`。当一次 lookup 命中较多、需要更省 token 地筛选历史发现时，可使用三步渐进式检索：

- `search`：返回紧凑索引、`leaf_hits` 和 `explore-cache://chunk/<id>#leaf/<leaf-id>` 引用。
- `timeline`：查看某个 chunk 或 query 附近的 session/chunk 时间线。
- `get-chunks`：只对选中的 ID 批量读取完整详情，包括 chunk 内 knowledge leaves。
- `graph symbols` / `graph impact`：查看 Python / JS / TS code graph 的 symbol 和影响文件，可按 `language` 过滤。Python facts 包含 method/test/decorator 线索；JS/TS facts 包含 default export、component、object method、type/interface、re-export 和 call references。

本地调试可手动运行 `explore-cache viewer --project . --host 127.0.0.1 --port 37777`。Viewer 只读，不会自动启动，也不替 agent 做决策。需要诊断缓存质量时，优先读取 `explore-cache report` 的 JSON 输出或 MCP `report`，看 `observability` 中的 auto-read、auto-write、leaf quality、graph health、relations 和 session health，并看 `effectiveness` 判断 cache trust、read_plan 推荐质量、重复读减少和 saved token 估算质量。需要维护建议时先运行 `quality plan`；relation 建议会带 `suggested_relation` 和 evidence，先作为人工裁决线索。只有确认要执行低风险动作时才运行 `quality apply`，它只会刷新 graph、创建 pending relation 或生成 session cleanup preview，不会删除/合并 leaf、删除 chunk、真实清理 session 或裁决 relation。

`explore-cache doctor --agent codex --format json` 会把诊断分成 `blocking`、`warning` 和 `advisory`。Release gate 只把 `severity.release_blocking=true` 当硬阻断；workflow adoption、Desktop heartbeat、plugin/marketplace 这类信号仍应处理，但可以作为 warning/advisory 留到后续稳定性工作。

lookup/search/graph/report 的 JSON 输出会带 performance guardrails。看到 `slow_operation`、`large_chunk_set`、`large_leaf_set` 或 `large_graph_file_set` 时，优先收窄 query、加 `source_kind/source_root`、降低 detail level，或只 index 指定 language/files。

lookup/report 的 JSON 输出也会带 context budget 指标：`injected_tokens_estimate`、`replaced_source_tokens_estimate`、`context_reduction_ratio`、`stale_suppression_count` 和 `noise_score`。如果 reduction 低或 noise 高，优先使用更窄 query、经验 leaf 分组、`suggested_first_reads` 和 `defer_reads`，不要扩大注入内容。

需要做可重复效果 smoke 时，可运行 `explore-cache verify --project . --scenario warm-cache --format json`。可选场景包括 `cold-start`、`warm-cache`、`stale-graph`、`codex-desktop`、`real-use-dogfood`、`new-project-onboarding`、`release-packaging`、`clean-install` 和 `rc-evidence`。`real-use-dogfood` 会模拟真实任务的 task_start、read adoption、observe 和 silent wrap_up；`new-project-onboarding` 会在临时新项目中验证 init、首轮 wrap 写入、二轮 lookup 复用和 doctor readiness；`release-packaging` 会验证 CLI help、MCP entry help 和 MCP tools manifest；`clean-install` 会在临时 venv 中离线安装 editable 包并验证 console scripts、MCP manifest、init 和 doctor JSON；`rc-evidence` 汇总 release smoke、docs check 和 doctor readiness，但全量 `pytest -q` 仍单独运行；阶段收口时按 [Release Checklist](release-checklist.md) 跑完整 gate。

跨 repo 参考上下文走 sync import，不直接混入当前 repo 代码事实：`explore-cache sync import --project . --source-dir /path/to/reference/sync --source-kind reference --source-root reference_repos/name`。之后 lookup 的 leaf hit / result 会显示 `source_kind=reference` 和对应 `source_root`；如果导入路径与本地 chunk 内容冲突，import 只报告 conflict，不覆盖本地缓存。

`explore-cache sync status --project .` 会列出 imported source roots、reference sources、recent conflicts 和可复制的 import command。`report` / viewer 也会展示 source summary，用来快速判断当前项目引用了哪些 reference repo。

需要限定来源时，lookup/search 可传 `source_kind` / `source_root`：例如只查参考上下文用 `--source-kind reference --source-root reference_repos/name`，只查当前项目用 `--source-kind workspace`。不传时保持跨来源默认检索。

维护审计可用 `explore-cache ledger` 查看。它记录 quality apply、sync import、maintenance preview/apply 的最近动作，只保存精简 metadata，不保存源码正文或 transcript。

## Claude Code

Claude Code 是最自动的路径。SessionStart、Stop、SessionEnd hooks 可以从 transcript 中提取读过的文件，并在探索足够有价值时自动写入缓存。

Agent 正常工作即可；手动 `write` 只作为高质量覆盖或 hook 不可用时的降级路径。

## Codex Desktop

Codex Desktop 推荐使用 MCP + Skill + 可选 plugin / heartbeat。

- 推荐安装：`explore-cache install-codex --project . --global --plugin --marketplace --heartbeat-template`。
- 推荐诊断：`explore-cache doctor --agent codex --project .`，优先查看 `Diagnostics` 和 `Action plan`。
- 任务开始：调用 `explore-workflow`，带 `lifecycle_phase=task_start`。
- 工作中：记录 meaningful files 和关键事件。
- 收尾或 heartbeat：调用 `explore-workflow`，带 `auto_end=true`、`lifecycle_phase=wrap_up`、`response_mode=silent`。如果希望无事不打扰，可改用 `response_mode=attention`。

Desktop 不需要手工维护 `thread_index.json`。线程绑定、session 复用、失效恢复和静默收尾由 MCP server 处理。
report 会在 session health 中展示 Desktop lifecycle judgment，以及 task_start、wrap_up、auto_end 和 thread binding 统计。如果 doctor 报告 workflow adoption 低、Desktop lifecycle 不完整、wrap-up 缺失或 approval friction，先按 Action plan 修复 Skill/MCP/heartbeat/approval，再用一次同 thread 的 task_start + silent auto_end wrap_up smoke 验证。

## Codex CLI

Codex CLI 使用同一套 MCP 能力，但没有 Desktop heartbeat 兜底。CLI agent 需要在任务开始和收尾主动调用 `explore-workflow`。

## Cursor

Cursor 通过 MCP 接入。它没有 Claude Code 那种 transcript hook，因此推荐：

- 开始任务时 lookup。
- 读了 2+ 个有意义文件并形成可复用理解时，收尾调用 `explore-workflow` + `auto_end=true`。

## VS Code + Copilot

GitHub Copilot / VS Code 使用 MCP 配置接入。它依赖 agent 主动调用 workflow；如果客户端没有自动收尾机制，优先在最终回复前调用 `explore-workflow`。

## Windsurf

Windsurf 使用 MCP 配置接入。没有 hook 支持时，按通用规则在任务开始 lookup、收尾 auto_end。

## Cline / Roo Code

Cline 和 Roo Code 通过 VS Code 扩展的 MCP 配置接入。它们需要 agent 在任务收尾主动调用 `explore-workflow`，或在确有高质量摘要时手动调用 `write`。

## 不应缓存

- secrets、credentials、private keys、`.env` 内容。
- `<private>...</private>` 标记内的内容。
- 大型生成文件、vendor 文件、构建产物。
- 只从小型 git diff 就能看出的结论。
- 未验证的猜测或临时计划。
