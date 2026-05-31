# Repository Experience Layer 架构

Repository Experience Layer 的核心定位是“本地、被动、可验证的仓库经验层”。它保存 agent 已经读过并理解过的代码关系、局部线索、坑点、失败尝试和验证路径，下次任务开始时先召回低噪声上下文信号，减少重复探索和上下文污染。

它刻意不做上层 planner，不替模型决定怎么改代码。随着模型上下文、厂商 IDE 索引和内置 memory 继续增强，Repository Experience Layer 的长期价值不在“记住更多内容”，而在保存模型/平台不稳定拥有的本地经验：工作区 freshness、跨 agent 连续性、项目特定坑点、历史失败路径、可审计本地知识资产，以及上下文预算/噪声控制。

## 核心模型

- **Chunk**：一次可复用探索结果的持久化文档，包含任务、文件列表、标签、摘要、freshness metadata。
- **Code Graph**：从项目源码提取的结构事实层，保存 language、symbols、imports、references/calls 和文件级 freshness。它偏向“足够可靠的导航事实”，不是完整编译器语义。
- **Knowledge Leaf**：chunk 内的细粒度可检索单元，可表示 summary、file、module、pattern、decision，以及逐步演进出的 orientation、scope_hint、negative_hint、pitfall、invariant、test_hint 等专家笔记形态。每个 leaf 有稳定 ID、anchor、source_kind/source_root、files/symbols/tags 和 citation。
- **Session**：一次 agent 工作过程，用于收集事件、文件和摘要，并在收尾时判断是否写入 chunk。
- **Freshness**：根据 git 状态、文件变更和目录关系判断 chunk 是否仍可安全注入。
- **Relation**：chunk 之间的相关、重复、冲突或 supersedes 关系。

## AI-native 原则

- **用户无感**：普通用户不需要学会专家提示词，也不需要手工维护笔记。
- **模型自治**：Repository Experience Layer 只提供 evidence-backed hints，不给“必须改哪里”的强指令。
- **探索压缩**：保存 mental model、边界、坑点、测试和失败路径，不回放大段源码或 transcript。
- **可质疑记忆**：每条记忆都应能被 source files、freshness、置信度和验证建议挑战。
- **越强越薄**：模型越强、上下文越长，注入越应该薄，只保留定位、坑点、新鲜度和引用。
- **跨 agent 连续**：Codex、Claude Code、Cursor、Copilot 等工具可以共享同一套本地经验，但不共享任务决策权。

## 存储

权威数据存储在项目本地的 `explore-cache/` 目录。SQLite FTS5 是可选搜索加速层，可从文件索引重建；如果 SQLite 不可用，lookup 会降级到 token / tag / path 评分。

chunk 与数据库是双层对应关系：

- `explore-cache/chunks/<chunk-id>.md` ↔ SQLite `chunks` 行。
- chunk frontmatter / body 中的 leaf anchor ↔ SQLite `chunk_leaves` 行。
- `chunk_leaves_fts` 负责 leaf 级全文检索，citation 形如 `explore-cache://chunk/<chunk-id>#leaf/<leaf-id>`。
- code graph 存在同一个 SQLite 中，可从源码重建；当前支持 Python AST 与 JavaScript / TypeScript / JSX / TSX 轻量启发式索引，不替代 chunks/leaves 的探索记忆。
- Python graph 记录 class、function、method、test function、decorator、imports 和 calls。JS/TS graph 记录 import/re-export、default export、function/class/component、object method、type/interface 和常见 call references。解析失败或无法识别的语法会降级为空 facts，而不是阻塞 workflow。

`source_kind` 是统一维度而不是另一套存储。workspace、本项目文档、reference repo、vendor 代码都进入同一套 leaf/graph 模型，只通过 `source_kind` / `source_root` 区分来源。

缓存目录是运行数据，不是项目文档。文档入口由 `README.md`、`llms.txt`、`docs/index.md` 和 `context7.json` 管理。

## Lookup 和注入

`lookup` 根据 query、tag、路径、访问历史和全文搜索分数排序候选。默认 `inject_policy=fresh_warm_only`，只把 fresh / warm 结果作为安全上下文注入；stale 结果可以作为被抑制候选展示。召回目标不是把历史上下文塞满，而是用尽量少的 leaf、citation、freshness 和 read_plan 帮 agent 锁定局部。

高级检索采用渐进式接口：`search` 返回带 `citation_uri` 的紧凑索引和 `leaf_hits`，`timeline` 返回相关 chunk/session 的时间线，`get-chunks` 按 ID 批量读取完整 chunk 与 leaves。`graph-index` / `graph-symbols` / `graph-impact` 提供 Python / JS / TS code graph 的结构查询，并可用 `language` 过滤。`explore-workflow(task_start)` 会在 lookup + graph 基础上生成 `read_plan`：memory_confidence、graph_confidence、freshness_notes、next_action、推荐 leaf/symbol、下一步展开项，以及缓存不足时建议真实读取的文件。

Auto-read v2 不在 task_start 全量扫描 graph。它只对 read_plan 能推断出的候选可索引文件做懒刷新：graph 缺失或 file_hash 过期时重建这些文件的 symbols/imports/references；无法推断候选文件时返回 no_match，不主动全仓索引。Graph query 会优先符号形态的 token，并过滤 `src`、`components`、`utils` 等常见路径词，避免宽泛路径 query 把同目录无关文件推到 read_plan 前面。

## 自动捕获

自动捕获不直接按“读了几个文件”写入，而是通过统一决策门综合判断：

- 读取内容的估算 token 量。
- 是否跨目录。
- 是否调用 lookup/search。
- 是否读到文档、配置或源码。
- 是否有明确收口摘要。
- 已读文件是否 dirty。

置信度不足时不会强写。手动 `write` 保留为降级路径和高质量覆盖选项。

敏感内容过滤在捕获前执行：敏感路径、secret 行和 `<private>...</private>` 块不会进入 summary 或事件文本。

写入通过确定性 semantic leaf extractor 将 session 拆成 summary/file/module/test/decision leaves。Auto-write v2 在写入前只对 session 已读且可索引的 Python / JS / TS 文件做懒 graph index，不扫描目录或全仓；如果文件语法错误或 graph 索引失败，会降级为普通 semantic leaves。

file/module leaves 会挂载 compact graph-aware evidence：leaf metadata 中保存 `graph_symbols`、`graph_imports`、`graph_references`，leaf evidence 正文只写简短计数，避免 lookup token 膨胀。leaf 需要足够 summary、文件 evidence 或测试命令 evidence；同一 chunk 内按 kind、source_root、files 和标准化 summary 去重。`write_result` 会报告 leaves_written、leaves_skipped、leaf_kinds、read_plan_ready，以及 graph_files_indexed、graph_symbols_attached、graph_imports_attached、graph_references_attached。

## MCP 工作流

`explore-workflow` 是推荐入口，组合了 lookup、session tracking、事件观察和可选 auto-write。`explore_workflow` 是兼容别名，行为相同。

低层工具仍可用：`lookup`、`search`、`timeline`、`get-chunks`、`write`、`session-start`、`session-event`、`session-end`、`status`、`maintenance`、`quality`、`conflicts`、`sync`。

## Viewer

`report` / `stats` 共享 observability 与 effectiveness payload。完整 report 汇总 auto-read 命中率、read_plan confidence、auto-write 决策与 graph-aware 写入统计、leaf quality、graph health、relations、session health，以及 effectiveness：read_plan 推荐/采纳估算、重复读文件、saved token 估算质量、auto-write skip 原因和 cache trust；stats 只暴露紧凑摘要。MCP 同样提供 `stats` / `report`，方便 agent 在不打开 viewer 的情况下读取诊断结果。

`quality plan` 在 observability 基础上生成维护建议；relation candidates 会先排序、限额、附带 suggested relation 与 evidence，减少宽泛 shared tag/dir 噪音。`quality apply` 只执行低风险动作：刷新指定 code graph、创建 pending relation、生成 session cleanup preview。duplicate leaf、stale chunk、真实 session 清理和 relation verdict 都只给建议，不自动删除、合并、清理或裁决。

维护动作会写入轻量 `ledger.jsonl`：`quality apply`、`sync import`、`maintenance` preview/apply 记录 action、status、summary 和精简 metadata。ledger 不保存 chunk 正文或 transcript，metadata 会过滤敏感路径和 token/secret/password/credential 字段。report、viewer、CLI 和 MCP 都可以查看最近 ledger entries。

lookup/search/graph/report 会返回轻量 performance guardrails：elapsed_ms、chunk/leaf/file 规模、warnings 和 next_actions。它们只解释风险和建议收窄 query/source/language，不截断既有结果、不替 agent 决策。

`explore-cache viewer` 是标准库实现的本地只读调试入口，默认绑定 `127.0.0.1:37777`。它展示 observability/effectiveness cards、quality actions、source roots、sync、ledger、status、chunks、sessions 和 relations，并提供 `/api/report`、`/api/effectiveness`、`/api/quality`、`/api/graph`、`/api/actions`、`/api/sync`、`/api/ledger`。Viewer 不作为默认后台服务，也不修改缓存数据。

## Codex Desktop lifecycle

Codex Desktop 路径通过 Skill、MCP、doctor 诊断和可选 heartbeat 接近无感：

- task start：创建或复用 thread-scoped session。
- observe：积累事件、文件和摘要。
- wrap up：用 `auto_end=true` 静默判断是否写入。

MCP server 负责 `thread_index.json` 的绑定、复用、失效恢复和静默收尾。Agent 不需要手工维护 thread index。

每次 workflow 调用都会记录轻量 `workflow_lifecycle` 事件。report 的 session health 会统计 task_start、wrap_up、auto_end、thread-bound sessions、binding create/reuse/reset 和 Desktop health judgment，用来判断 Desktop 路径是否真的闭环。

`doctor --agent codex` 同时检查静态安装和真实 runtime：全局 MCP 配置、stdio handshake、项目 Skill、repo plugin、marketplace、heartbeat template、approval friction、workflow adoption、wrap-up rate 和 Desktop lifecycle。它返回机器可读 `diagnostics` 与 `actions`，text 输出也会展示 Action plan，用于解释“为什么没有自动用起来”。

## Sync 和冲突

Git sync 用压缩 JSONL + manifest 在机器间导出、导入 chunk。manifest 记录导出来源；import 可指定 `source_kind=reference` 和 `source_root`，导入后会把 chunk leaves 写入本地 index / SQLite，但保留 reference 边界。lookup JSON 会在 leaf hit 和 chunk result 中展示来源 scope。

sync import/status 会展示 source summary、reference sources、最近冲突和可复制 import command；report 的 observability 会汇总 source roots、chunks、leaves 和 files；viewer 只读展示 Source Roots、Sync 和 Recent sync conflicts。如果目标 chunk 文件已存在且内容不同，sync import 只记录 conflict 提示，不覆盖本地缓存。冲突检测用于发现重叠、重复或矛盾的探索结果，并让维护者裁决关系。

这两者都不改变 agent 的任务决策，只维护探索记忆的可靠性。
