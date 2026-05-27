# Explore Cache Roadmap

Explore Cache 的最终形态是本地优先、被动、可验证的 Agent Code Context Layer。它把代码结构事实、探索记忆、自动读写和诊断观测统一到 CLI/MCP 层，但不替 agent 做任务决策。

## 最终形态

- **Code Graph Layer**：保存当前代码事实，例如 Python / JS / TS symbols、imports、call references 和影响范围。
- **Memory Leaf Layer**：保存 agent 探索后的理解，例如 summary、file、module、test、decision 和 pattern leaves。
- **Workflow Layer**：通过 `explore-workflow` 自动读、自动写，并用 `read_plan` 告诉 agent 先复用缓存还是读取真实文件。
- **Observability Layer**：通过 viewer、doctor 和 report 展示 graph freshness、缓存命中、leaf 质量和冲突/重复。

## 大更新路线

### Big Update 1：Roadmap + Python Code Graph Foundation

- 新增 Python AST code graph，优先支持本项目自举。
- 图谱数据写入现有 `explore_cache.db`。
- 暴露 CLI/MCP graph 查询，并让 `read_plan` 融合 graph recommendations。
- 验收：能索引 Python symbols/imports/calls，并在 task_start 推荐相关 symbols/files。

### Big Update 2：Auto-read v2

- [x] `read_plan` 融合 leaf hits、symbols、impact files 和 graph freshness。
- [x] task_start 懒刷新相关可索引源码文件的 graph，不全量扫描。
- [x] 输出 memory_confidence、graph_confidence、freshness_notes 和 next_action。
- 验收：缓存命中弱但图谱命中强时，agent 仍能获得明确读取建议。

### Big Update 3：Auto-write v2

- [x] auto-write 对 session.files 中可索引源码文件做懒 graph index，不扫描目录或全仓。
- [x] file/module leaves 自动挂上 symbols/imports/calls evidence。
- [x] graph evidence 存在 leaf metadata 中，正文只保留紧凑计数说明。
- [x] graph 解析失败时降级为普通 semantic leaves，不阻塞写入。
- [x] `write_result` 返回 graph_files_indexed、graph_symbols_attached、graph_imports_attached、graph_references_attached。
- 验收：重复探索同一模块时优先更新/补强已有 leaf，而不是堆叠浅层 chunk。

### Big Update 4：Observability and Quality

- [x] report/stats 增加 observability：auto-read、auto-write、leaf quality、graph health、relations、session health。
- [x] task_start 记录轻量 read_plan telemetry，用于命中率和 next_action 统计。
- [x] MCP 补齐 stats/report 工具，Viewer 增加 report/quality/graph API 和只读 cards。
- [x] 图谱 freshness、leaf duplicate/evidence 覆盖只诊断，不自动修复。
- 验收：维护者能判断自动读写是否真的减少重复读代码。

### Big Update 5：Quality Actions / Repair Suggestions

- [x] 基于 Big Update 4 的诊断结果生成 `quality plan`，包含 graph refresh、relation suggestions、duplicate leaf review、stale chunk review 和 session cleanup 建议。
- [x] `quality apply` 只执行低风险动作：刷新指定 code graph、创建 pending relation；删除/合并/裁决只给建议。
- [x] CLI/MCP 暴露 quality plan/apply，Viewer 通过 `/api/actions` 只读展示建议。
- 验收：系统能给出可执行维护建议，但仍不自动删除或裁决重要记忆。

### Big Update 6：JS/TS Multi-language Graph

- [x] 在 Python AST graph 之外新增 JavaScript / TypeScript / JSX / TSX 轻量启发式索引。
- [x] graph SQLite facts 增加 language 维度，CLI/MCP graph 查询支持可选 language 过滤。
- [x] read_plan lazy refresh 和 auto-write graph-aware evidence 支持已读 JS/TS 文件。
- 验收：跨语言项目也能获得结构化 read_plan 和 graph-aware evidence。

## Phase 2：Reliable Context Infrastructure

Phase 2 的目标不是继续堆单点能力，而是把 Explore Cache 推进到真实使用闭环：Codex/agent 每天能稳定复用上下文、少重复读代码、少打扰、可诊断、可维护、可跨 repo 使用。

### Big Update 7：Graph Precision & Recommendation Quality

- [x] JS/TS graph 增强 default export、React component、hook call、object method、type/interface、re-export 等轻量结构事实。
- [x] Python graph 增强 method/test function/decorator 元信息，继续基于标准库 AST。
- [x] read_plan graph query 优先符号词并过滤常见路径噪音，降低宽泛 query 带来的无关文件推荐。
- 验收：真实 Python + TSX smoke 中，read_plan 推荐相关文件优先，宽泛路径词不会明显污染结果。

### Big Update 8：Codex Desktop No-Touch Adoption

- [x] 强化 `doctor --agent codex`，用 diagnostics/action plan 解释 workflow adoption 低、wrap-up 缺失和 approval friction 的具体原因。
- [x] 补齐 project Skill / plugin / heartbeat / marketplace 的安装与诊断闭环，并提供完整 `install-codex` bundle 路径。
- [x] 明确 Desktop 优先路径，CLI 作为降级路径；MCP smoke 覆盖 task_start 和 silent wrap_up。
- 验收：doctor 能给出“为什么没自动用起来”的可执行诊断，安装后 task_start/wrap_up 路径可验证。

### Big Update 9：Effectiveness Metrics & Evaluation

- [x] 新增 effectiveness report：read_plan 采纳率、重复读文件减少量、saved token 估算质量、auto-write skip 原因拆解。
- [x] 增加可重复 benchmark scenarios：cold start、warm cache、stale graph、Codex Desktop workflow。
- [x] report/stats/viewer 展示“当前项目缓存是否值得信”的健康判断。
- 验收：维护者能用一条 report 判断本项目缓存效果、风险和下一步动作。

### Big Update 10：Cache Quality Governance

- [x] 改进 relation candidates，让 duplicate / related / supersedes / conflicts 建议更少更准。
- [x] 增加 stale chunk review 工作流，但继续保持手动裁决。
- [x] `quality apply` 仍只执行低风险动作：graph refresh、pending relation creation、session cleanup preview。
- 验收：质量维护能批量降噪，但不自动删除重要记忆、不替 agent 做判断。

### Big Update 11：Cross-Repo / Reference Context

- [x] 强化 `source_kind` / `source_root` 在 leaf、lookup、sync 中的展示和过滤。
- [x] 改进 sync import/export 的可理解性和冲突提示。
- [x] 支持 reference repo 作为参考上下文，但不混同当前 repo 代码事实。
- 验收：跨 repo 查询能清楚显示来源、freshness、适用边界，不误注入当前项目。

## Phase 3：Operational Context Productization

Phase 3 的目标是把可靠上下文基础设施推进到真实长期使用：多来源上下文可控、Desktop 自动化更少摩擦、维护动作可审计、团队/多 repo 使用更清晰。

### Big Update 12：Source-Aware Retrieval Controls

- [x] lookup/search/CLI/MCP 增加 `source_kind` / `source_root` 过滤。
- [x] lookup JSON 暴露 source filter，reference context 可显式筛选。
- [x] reference import 后可只查 reference 或只查 workspace，避免把参考 repo 误当当前项目事实。
- 验收：reference sync smoke 中，`source_kind=reference` 返回参考上下文，`source_kind=workspace` 不返回参考 chunk。

### Big Update 13：Desktop Workflow Reliability

- [x] 强化 Codex Desktop thread/session 绑定诊断，减少 stale active session 和 wrap-up 漏收。
- [x] 增加 Desktop workflow smoke report，覆盖 task_start、read adoption、wrap_up、auto_end。
- [x] 验收：doctor/report 能说明 Desktop 生命周期是否真正无感闭环。

### Big Update 14：Reference Context UX

- [x] 增强 sync status/report/viewer 的 reference source 展示。
- [x] 增加 source root summary、冲突列表和可复制 import 命令。
- [x] 验收：维护者能一眼判断当前项目引用了哪些 repo、是否过期、是否有冲突。

### Big Update 15：Auditability & Change Ledger

- [x] 为 quality apply、sync import、maintenance preview 记录轻量操作 ledger。
- [x] report/viewer/CLI/MCP 展示最近维护动作和风险边界。
- [x] 验收：所有自动低风险动作都有可追踪记录，仍不替 agent 做裁决。

### Big Update 16：Scale & Performance Guardrails

- [x] 给 lookup/search/graph/report 增加大仓库防护和慢查询提示。
- [x] lookup/search/report 输出 chunk/leaf 规模 guardrails；graph index 输出 scanned files guardrails。
- [x] 验收：在大量 chunks/leaves 下仍能给出可解释结果和下一步收窄建议。

## 默认策略

- JS/TS 第一阶段不引入 Tree-sitter、Node 或 TypeScript compiler；解析失败降级为空 graph facts。
- 图谱与 chunks/leaves 共用 SQLite。
- 图谱查询只辅助 agent 选择上下文，不做任务决策。
- 外部参考项目与本项目代码使用同一套 source_kind/source_root 模型。
