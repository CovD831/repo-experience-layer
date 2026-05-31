# Repository Experience Layer Roadmap

Repository Experience Layer 的最终形态是本地优先、被动、可验证的 Agent Repo Experience Layer。它把代码结构事实、探索记忆、自动读写和诊断观测统一到 CLI/MCP 层，但不替 agent 做任务决策。

这个方向承认模型上下文、厂商 coding tools 和内置 memory 会持续增强。Repository Experience Layer 不把“普通 memory”当长期护城河，而是专注更难被平台自然内化的仓库经验：本地 freshness、失败尝试、项目坑点、跨 agent 连续性、可审计本地知识资产，以及上下文预算/噪声管理。

## 最终形态

- **Code Graph Layer**：保存当前代码事实，例如 Python / JS / TS symbols、imports、call references 和影响范围。
- **Experience Leaf Layer**：保存 agent 探索后的理解，例如 summary、file、module、test、decision、orientation、scope_hint、negative_hint、pitfall、invariant 和 test_hint leaves。
- **Workflow Layer**：通过 `explore-workflow` 自动读、自动写，并用 `read_plan` 告诉 agent 先复用缓存还是读取真实文件。
- **Observability Layer**：通过 viewer、doctor 和 report 展示 graph freshness、缓存命中、leaf 质量和冲突/重复。
- **Context Budget Layer**：持续衡量 injected tokens、saved tokens、重复读减少、stale suppression 和 read_plan 定位质量，保证项目价值来自少读、少污染、少重复试错。

## AI-native memory 原则

- 用户无感：系统自动捕获和召回，用户不需要维护知识库。
- LLM 不被接管：只提供低噪声线索、引用和 freshness，不替模型裁决任务方案。
- 记忆可过期：所有经验都必须能被文件变更、git 状态和验证建议质疑。
- 缓存越做越薄：长期目标不是注入更多，而是注入更少、更准、更可验证。
- 经验优先于内容：优先保存坑点、失败路径、局部边界、测试线索和 negative hints，而不是源码摘要堆叠。
- 跨工具中立：作为 Codex / Claude Code / Cursor / Copilot 等 agent 的本地经验层，而不是某个单一客户端的 planner。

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

Phase 2 的目标不是继续堆单点能力，而是把 Repository Experience Layer 推进到真实使用闭环：Codex/agent 每天能稳定复用上下文、少重复读代码、少打扰、可诊断、可维护、可跨 repo 使用。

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

## Phase 4：Real-Use Adoption & Release Hardening

Phase 4 的目标是把 Phase 3 的产品化能力放进真实长期使用里验证：不是继续堆单点功能，而是确认 Codex/Claude 每天工作时能自然启动、复用、收尾、诊断，并能从空环境安装到稳定运行。

### Big Update 17：Real Workflow Dogfood

- [x] 增加 `verify --scenario real-use-dogfood`，模拟真实 Desktop 任务的 task_start、read adoption、observe 和 silent wrap_up。
- [x] 用本仓库连续多轮真实任务记录 dogfood 证据，检查 read_plan 是否减少重复读、wrap_up 是否稳定 auto_end、auto-write 是否只在有价值时写入。
- [x] 将 dogfood 结果接入 release checklist，形成每次阶段收口前的必跑验收。
- 验收：`real-use-dogfood` 场景能证明同 thread 生命周期闭环、lookup 命中、读文件采纳被记录，真实任务中无手工维护 thread index。

### Big Update 18：Release Candidate Cleanup

- [x] 统一 PROGRESS、roadmap、README、agent usage 中的阶段编号和命名，旧 MVP/Claude-Mem 阶段保留为历史，不再与当前 Phase 编号冲突。
- [x] 增加 `docs/release-checklist.md` 作为阶段收口和 release candidate 验收入口。
- [x] 清理安装、诊断、verify、quality、sync 文档之间的重复和过期描述，release gate 命令组合只保留在 checklist。
- [x] 验收：`explore-cache docs check --project .`、`real-use-dogfood` 和全量测试通过，维护者能从 README 顺畅跳到细节文档。

### Big Update 19：Operational Playbook

- [x] 补齐日常使用手册：什么时候 lookup/search，什么时候 write/auto_end，什么时候 maintenance、quality apply、invalidate、sync。
- [x] 明确失败诊断路径：doctor、report、ledger、performance guardrails、Desktop lifecycle。
- [x] 验收：遇到缓存不命中、来源混淆、wrap_up 漏收、性能告警时，维护者能按 playbook 定位下一步。

### Big Update 20：Packaging & External Adoption

- [x] 从空环境验证 pip/CLI/MCP entry points、Codex install bundle、Claude/Cursor/Cline/Roo/Windsurf/Copilot 配置文档。
- [x] 增加 release smoke：安装、doctor、verify、docs check、MCP tools/list。
- [x] 验收：新项目能按文档完成安装、诊断、真实任务 dogfood 和收尾写入。

## Phase 5：AI-native Repo Experience Layer

Phase 5 的目标是把 Repository Experience Layer 从“探索缓存”升级为更抗模型内化的仓库经验层。普通 memory、长上下文和 IDE 索引会继续被平台吸收；本项目聚焦平台不稳定拥有的本地经验、可验证 freshness、失败尝试、上下文预算和跨 agent 连续性。

### Big Update 21：Experience Leaf Schema

- [x] 扩展 semantic leaf kind：orientation、scope_hint、negative_hint、pitfall、invariant、test_hint、failed_attempt。
- [x] 为每类 leaf 增加适用边界、source evidence、confidence 和 validation hint。
- [x] 更新 auto-write，让高价值坑点/失败路径优先于泛泛 summary。
- 验收：真实任务 wrap_up 能生成短、准、有引用的专家笔记，而不是堆叠源码摘要。

### Big Update 22：Context Budget & Noise Scoring

- [x] report 增加 injected token、saved token、reduction ratio、stale suppression 和 noise score。
- [x] read_plan 对每个建议解释“为什么少读”和“先读/不读哪些文件”。
- [x] lookup 默认预算化输出，优先给 scope hints、pitfalls、freshness 和 citations。
- 验收：warm-cache 场景能证明注入 token 显著小于被替代的源码探索 token。

### Big Update 23：Pitfall and Failed Attempt Registry

- [x] 从 session events / summaries 中抽取失败尝试、反例、易错路径和对应测试证据。
- [x] relation/quality 能提示重复失败路径或冲突坑点。
- [x] read_plan 对类似任务优先召回 pitfall / failed_attempt leaves。
- 验收：重复任务中 agent 能看到“这条路以前试过为什么不行”，减少重复试错。

### Big Update 24：Reference Project Learning

- [x] 将 Kage、Aictx Memory、Knowns、codebase-memory-mcp、memd 等方向项目作为 `reference_repos/` 本地资料区，默认不提交。
- [x] 增加 `docs/reference-projects.md`，记录可借鉴点和明确不做的边界。
- [x] 支持把参考项目总结为 `source_kind=reference` 的经验，而不混同当前仓库事实。
- 验收：维护者能从参考项目获得 schema、UI、governance 灵感，但当前 repo lookup 不误把参考源码当工作区事实。

## Phase 6：Release & Trust Hardening

Phase 6 的目标是把项目从“功能已经能用”推进到“外部采纳时可信、可诊断、可重复验证”：每个关键承诺都要有 smoke、docs、release gate 和失败时的下一步。

### Big Update 25：New Project Onboarding Smoke

- [x] 增加 `verify --scenario new-project-onboarding`，在临时新项目中覆盖 init、首轮 task_start/observe/wrap_up 写入、二轮 lookup 复用和 same-thread wrap 收口。
- [x] 将新项目 onboarding smoke 纳入 release checklist required gate。
- [x] 更新 agent usage，使维护者知道该场景与 `real-use-dogfood` 的覆盖边界不同。
- 验收：新项目场景能证明首次安装后的空 repo 可以初始化、记录读文件、写入经验，并在下一轮任务命中缓存。

### Big Update 26：Packaging Entrypoint Smoke

- [x] 增加 `verify --scenario release-packaging`，自动验证 CLI help、MCP entry help 和 MCP tools manifest。
- [x] 校验 manifest 中存在 `explore-workflow` / `explore_workflow`、lookup、write、report、doctor、ledger 和 quality 等 release 必备工具。
- [x] 将 packaging smoke 纳入 required gate 和 packaging gate。
- 验收：release 前能一条命令证明 CLI/MCP 入口可加载，且 MCP manifest 没丢关键工具。

### Big Update 27：RC Evidence Bundle

- [x] 增加 `verify --scenario rc-evidence`，汇总 real-use dogfood、新项目 onboarding、packaging smoke、docs check 和 doctor readiness。
- [x] 输出 `ready_without_pytest` 与独立 `pytest -q` gate 提示，避免在测试套件中递归运行 pytest。
- [x] 将 RC evidence 纳入 required gate，作为发版前证据入口。
- 验收：维护者能先用一条 verify 命令看到 release smoke / docs / doctor 是否 ready，再单独跑全量测试留档。

## 默认策略

## Phase 7：External Adoption & Stability

Phase 7 的目标是把 RC gate 继续推进到外部采纳稳定性：诊断结果要能明确区分真正阻断、需要尽快处理的 warning，以及不阻断 release 的 advisory。

### Big Update 28：Doctor Severity Model

- [x] 为 Codex doctor diagnostics 增加 `severity=blocking|warning|advisory|ok` 和汇总 `severity.release_blocking`。
- [x] `format_doctor` 文本输出 Severity 区块，诊断行展示 severity。
- [x] `rc-evidence` 改用 doctor severity 判断 release blocker，Desktop workflow/adoption 继续作为 advisory 证据展示。
- 验收：runtime 不可用时 doctor 标记 blocking；当前仓库 release evidence 没有 doctor release blocker，但仍展示本机 adoption advisory。

### Big Update 29：Clean Install Smoke

- [x] 增加 `verify --scenario clean-install`，在临时 venv 中离线 editable install 当前仓库。
- [x] 验证 console scripts、MCP tools manifest、`init` 和 doctor JSON 输出。
- [x] 将 clean install smoke 纳入 `rc-evidence` 和 release checklist。
- 验收：外部采纳前能确认包入口在临时安装环境中可加载；该 smoke 标记 `system_site_packages=true`，完整隔离联网安装仍可作为发布前额外人工验证。

## Phase 8：Release Candidate Polish & Cutover

Phase 8 的目标是把已经通过 gate 的状态变成可复盘的 release candidate 记录：release notes、RC evidence artifact、known issues 和 cutover notes 都有固定入口。

### Big Update 30：Release Notes and Evidence Artifact

- [x] 增加 `docs/release-notes-template.md`，覆盖 summary、validation evidence、doctor severity、compatibility、known issues 和 cutover notes。
- [x] 增加 `docs/rc-evidence-artifact.md`，定义 RC evidence JSON 结构、最小证据和本地 capture flow。
- [x] 将两个文档接入 docs index、Context7 manifest、`llms.txt` 和 docs check required refs。
- 验收：维护者能从 release checklist 直接跳到证据格式和 release notes 模板，agent 入口不会漏掉 RC 文档。

### Big Update 31：Known Issues and Advisory Policy

- [x] 增加 `docs/known-issues-policy.md`，明确 `blocking`、`warning`、`advisory` 和 `ok` 的发布含义。
- [x] 将 known issues policy 接入 release checklist、RC evidence artifact、release notes template、docs index、Context7 manifest、`llms.txt` 和 docs check required refs。
- [x] 覆盖 doctor severity、本地 setup warning、Desktop stale session 和 optional integration advisory 的分类例子。
- 验收：维护者能用同一套 policy 判断 RC 是否可 tag，并把 unresolved warning/advisory 记录到证据和 release notes。

### Big Update 32：RC Evidence Draft

- [x] 增加 `release-evidence/0.1.0-rc.1/rc-evidence.json`，记录 commit、时间、rc-evidence、pytest、docs check、doctor severity 和 known issues。
- [x] 增加 `release-evidence/0.1.0-rc.1/release-notes.md`，用真实 gate 结果填充 release notes 草稿。
- [x] 将 doctor warning 按 known issues policy 分类为不阻断 release 的 warning，并保留后续 owner/follow-up。
- 验收：维护者能直接 review RC evidence 和 release notes，再决定是否 tag / push / cut final。

### Big Update 33：RC Cutover Readiness

- [x] 移除项目级 `explore-workflow` approval override，降低 Codex Desktop no-touch adoption 摩擦。
- [x] 关闭历史 stale Desktop thread-bound session，使 doctor 的 Desktop lifecycle 恢复 healthy。
- [x] 更新 RC evidence 和 release notes，将 resolved warnings 与 accepted warning 分开记录。
- 验收：doctor 只剩不阻断 release 的 global MCP persistence warning；Codex Desktop same-session smoke 通过。

- JS/TS 第一阶段不引入 Tree-sitter、Node 或 TypeScript compiler；解析失败降级为空 graph facts。
- 图谱与 chunks/leaves 共用 SQLite。
- 图谱查询只辅助 agent 选择上下文，不做任务决策。
- 外部参考项目与本项目代码使用同一套 source_kind/source_root 模型。
