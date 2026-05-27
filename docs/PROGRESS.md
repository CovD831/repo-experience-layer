# Explore Cache 进度追踪

## Phase 1: MVP 核心功能
- [x] Step 1.1: 实现 init（目录创建、index.json 初始化、git exclude）
- [x] Step 1.2: 实现 write 手动模式（--files --tags --summary，含 upsert 语义）
- [x] Step 1.3: 实现 lookup（关键词提取 + 评分匹配 + git 新鲜度）
- [x] Step 1.4: 实现 status（状态展示 + index 重建 + --list + --show）
- [x] Step 1.5: 实现 invalidate（多粒度失效 + --delete）
- [x] Step 1.6: 实现 git 新鲜度检测算法（文件级 + 目录级，五级状态 + 跨分支）
- [x] Step 1.7: 实现 mtime snapshot 存储和 fallback 逻辑
- [x] Step 1.8: 实现原子写入（temp + os.replace，锁文件）
- [x] Step 1.9: 实现敏感文件排除和 summary 敏感信息扫描

## Phase 2: 集成
- [x] Step 2.1: 创建项目级 .claude/settings.json hooks 配置
- [x] Step 2.2: lookup hook 注入到 pre-start
- [x] Step 2.3: 在项目 CLAUDE.md 中写入 write 调用规范

## Phase 3: 验收
- [x] Step 3.1-3.5: 执行可执行验收用例（全部通过）

## 当前工作
仓库已补齐可安装 CLI 骨架、核心缓存引擎、Claude hook 入口和基础测试。

## Phase 4: Claude-Mem 借鉴增强
- [x] Step 4.1: 渐进式检索接口（search / timeline / get-chunks）
- [x] Step 4.2: 稳定 citation_uri、详情输出和 session lookup 摘要
- [x] Step 4.3: `<private>...</private>` 隐私块过滤
- [x] Step 4.4: 标准库只读 viewer
- [x] Step 4.5: README、agent usage、architecture、llms 文档同步

## Big Update 6: JS/TS Multi-language Graph
- [x] 在 Python AST graph 外新增 JavaScript / TypeScript / JSX / TSX 轻量启发式索引
- [x] SQLite graph facts 增加 language 维度，CLI/MCP graph 查询支持可选 language 过滤
- [x] read_plan lazy refresh、auto-write graph evidence 和 quality graph refresh 支持可索引 JS/TS 文件

## Phase 2: Reliable Context Infrastructure
- [x] Big Update 7: Graph Precision & Recommendation Quality
  - [x] JS/TS parser 补齐 default export、React component、object method、type/interface、re-export 和 hook call 相关事实
  - [x] Python graph 标记 method、test function 和 decorator 元信息
  - [x] read_plan graph query 优先符号词并过滤常见路径噪音，降低宽泛 query 的无关推荐
- [x] Big Update 8: Codex Desktop No-Touch Adoption
  - [x] doctor 输出 diagnostics/action plan，解释 runtime、approval、Skill/plugin/marketplace/heartbeat、workflow adoption 和 wrap-up 缺口
  - [x] install-codex 完整 bundle 可生成全局 MCP、项目 Skill、repo plugin、marketplace 和 heartbeat template，并被 doctor 识别
  - [x] MCP smoke 验证 Desktop task_start 与 silent wrap_up 可在同一 thread 上闭环
- [x] Big Update 9: Effectiveness Metrics & Evaluation
  - [x] report/stats 增加 effectiveness summary，覆盖 read_plan 推荐/采纳估算、重复读、saved token 估算质量、auto-write skip 和缓存可信度
  - [x] verify scenarios 增加 cold-start、warm-cache、stale-graph、codex-desktop
  - [x] viewer 增加 `/api/effectiveness` 和 cache trust 展示
- [x] Big Update 10: Cache Quality Governance
  - [x] relation candidates 增加排序、限额、suggested_relation 和 evidence，降低候选堆积
  - [x] stale chunk review 保持人工裁决，session cleanup 只生成 preview
  - [x] quality apply 默认只执行 graph refresh、pending relation creation 和 session cleanup preview
- [x] Big Update 11: Cross-Repo / Reference Context
  - [x] sync manifest/status 记录来源摘要，reference import 会写入 index/SQLite 并保留 `source_kind/source_root`
  - [x] lookup JSON chunk result 增加 `source_scopes`，leaf hits 继续暴露来源边界
  - [x] sync import 遇到目标 chunk 内容冲突只报告 conflict，不覆盖本地缓存
- [x] Big Update 12: Source-Aware Retrieval Controls
  - [x] lookup/search/CLI/MCP 增加 `source_kind` / `source_root` 过滤
  - [x] lookup/search JSON 暴露 `source_filter`
  - [x] reference sync 后可显式只查 reference 或只查 workspace
- [x] Big Update 13: Desktop Workflow Reliability
  - [x] `observe_and_maybe_write` 记录 `workflow_lifecycle`，覆盖 task_start / observe / wrap_up / auto_end
  - [x] report/session health 展示 Desktop lifecycle judgment、thread-bound sessions、binding create/reuse/reset 统计
  - [x] doctor 增加 `desktop_lifecycle` diagnostics/action，能指出 stale thread session 或 wrap-up 漏收
- [x] Big Update 14: Reference Context UX
  - [x] sync import/status 展示 source summary、reference sources、recent conflicts 和可复制 import command
  - [x] report observability 增加 source_summary，统计 workspace/reference source roots、chunks、leaves、files
  - [x] viewer 增加 Source Roots、Sync、Recent sync conflicts 和 `/api/sync`
- [x] Big Update 15: Auditability & Change Ledger
  - [x] quality apply、sync import、maintenance preview/apply 写入轻量 `ledger.jsonl`
  - [x] report、viewer、CLI、MCP 可查看最近 ledger entries
  - [x] ledger metadata 过滤敏感路径和 token/secret/password/credential 字段
- [x] Big Update 16: Scale & Performance Guardrails
  - [x] lookup/search JSON 输出 `performance`，包含 elapsed、chunk/leaf counts、warnings 和 next_actions
  - [x] graph index/symbols/impact 输出 performance，graph index 对大文件集合给出提示
  - [x] report 输出 `performance_guardrails`，大 cache 可见慢查询/规模风险边界
