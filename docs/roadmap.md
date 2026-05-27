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

## 默认策略

- JS/TS 第一阶段不引入 Tree-sitter、Node 或 TypeScript compiler；解析失败降级为空 graph facts。
- 图谱与 chunks/leaves 共用 SQLite。
- 图谱查询只辅助 agent 选择上下文，不做任务决策。
- 外部参考项目与本项目代码使用同一套 source_kind/source_root 模型。
