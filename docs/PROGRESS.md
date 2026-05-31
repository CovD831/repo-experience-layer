# Repository Experience Layer 进度追踪

## Legacy MVP / Integration Phases

### Phase 1: MVP 核心功能
- [x] Step 1.1: 实现 init（目录创建、index.json 初始化、git exclude）
- [x] Step 1.2: 实现 write 手动模式（--files --tags --summary，含 upsert 语义）
- [x] Step 1.3: 实现 lookup（关键词提取 + 评分匹配 + git 新鲜度）
- [x] Step 1.4: 实现 status（状态展示 + index 重建 + --list + --show）
- [x] Step 1.5: 实现 invalidate（多粒度失效 + --delete）
- [x] Step 1.6: 实现 git 新鲜度检测算法（文件级 + 目录级，五级状态 + 跨分支）
- [x] Step 1.7: 实现 mtime snapshot 存储和 fallback 逻辑
- [x] Step 1.8: 实现原子写入（temp + os.replace，锁文件）
- [x] Step 1.9: 实现敏感文件排除和 summary 敏感信息扫描

### Phase 2: 集成
- [x] Step 2.1: 创建项目级 .claude/settings.json hooks 配置
- [x] Step 2.2: lookup hook 注入到 pre-start
- [x] Step 2.3: 在项目 CLAUDE.md 中写入 write 调用规范

### Phase 3: 验收
- [x] Step 3.1-3.5: 执行可执行验收用例（全部通过）

## 当前工作
Phase 4 已切到 Real-Use Adoption & Release Hardening：用真实使用闭环、release 清理、运维手册和外部安装验收来收口 Phase 3 的产品化能力。

### Historical Phase 4: Claude-Mem 借鉴增强
- [x] Step 4.1: 渐进式检索接口（search / timeline / get-chunks）
- [x] Step 4.2: 稳定 citation_uri、详情输出和 session lookup 摘要
- [x] Step 4.3: `<private>...</private>` 隐私块过滤
- [x] Step 4.4: 标准库只读 viewer
- [x] Step 4.5: README、agent usage、architecture、llms 文档同步

## Current Roadmap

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

## Phase 4: Real-Use Adoption & Release Hardening
- [x] Big Update 17: Real Workflow Dogfood
  - [x] 新增 `verify --scenario real-use-dogfood`，覆盖 task_start、read adoption、observe、silent wrap_up 和同 thread session 闭环
  - [x] 用本仓库多轮真实任务记录 dogfood 证据，确认 read_plan、auto-write 和 Desktop lifecycle 在长周期中稳定
  - [x] 将 dogfood 场景纳入阶段收口 checklist
- [x] Big Update 18: Release Candidate Cleanup
  - [x] 统一文档阶段编号、入口和 release 验收说明
  - [x] 新增 `docs/release-checklist.md`，固化 required、Codex/MCP、quality/maintenance 和 packaging gate
  - [x] 清理安装、诊断、verify、quality、sync 文档之间的重复和过期描述，gate 命令组合统一引用 `docs/release-checklist.md`
  - [x] required gate 已通过：`docs check`、`real-use-dogfood`、全量 `pytest -q`
- [x] Big Update 19: Operational Playbook
  - [x] 补齐日常使用、维护动作、失败诊断和边界说明
- [x] Big Update 20: Packaging & External Adoption
  - [x] 从空环境验证安装、MCP、doctor、verify 和多客户端文档

## Phase 5: AI-native Repo Experience Layer
- [x] Big Update 21: Experience Leaf Schema
  - [x] auto-write 可抽取 failed_attempt、negative_hint、invariant、pitfall、scope_hint 和 test_hint，并附带 evidence、applicability、confidence、validation_hint
- [x] Big Update 22: Context Budget & Noise Scoring
  - [x] report/lookup 输出 injected/replaced token、context reduction、stale suppression 和 noise score，read_plan 给出 first/defer reads
- [x] Big Update 23: Pitfall and Failed Attempt Registry
  - [x] session summary/events 中的失败路径和坑点会进入 experience leaves，quality plan 能提示重复或弱证据经验
- [x] Big Update 24: Reference Project Learning
  - [x] `reference_repos/` 为本地 ignored 资料区，reference sync/lookup 保持 `source_kind=reference` 边界

## Phase 6: Release & Trust Hardening
- [x] Big Update 25: New Project Onboarding Smoke
  - [x] 新增 `verify --scenario new-project-onboarding`，覆盖空项目 init、首轮读文件采纳、wrap_up 写入、二轮 warm lookup 和同 thread silent wrap 收口
  - [x] 将新场景纳入 release checklist required gate，并更新 agent usage 场景说明
- [x] Big Update 26: Packaging Entrypoint Smoke
  - [x] 新增 `verify --scenario release-packaging`，覆盖 CLI help、MCP entry help 和 MCP tools manifest
  - [x] 校验 release 必备 MCP tools 未从 manifest 中丢失，并纳入 release checklist
- [x] Big Update 27: RC Evidence Bundle
  - [x] 新增 `verify --scenario rc-evidence`，汇总 dogfood、new-project onboarding、packaging、docs check 和 doctor readiness
  - [x] 明确 `pytest -q` 仍作为独立 gate，避免 evidence 场景递归跑测试套件

## Phase 7: External Adoption & Stability
- [x] Big Update 28: Doctor Severity Model
  - [x] Codex doctor diagnostics 增加 `blocking` / `warning` / `advisory` / `ok` severity 和 `release_blocking` 汇总
  - [x] `rc-evidence` 使用 doctor severity 判断 release blocker，并保留 Desktop workflow/adoption 为 advisory 证据
- [x] Big Update 29: Clean Install Smoke
  - [x] 新增 `verify --scenario clean-install`，用临时 venv 离线 editable install 当前仓库
  - [x] 覆盖 console scripts、MCP manifest、`init` 和 doctor JSON，并纳入 `rc-evidence` / release checklist

## Phase 8: Release Candidate Polish & Cutover
- [x] Big Update 30: Release Notes and Evidence Artifact
  - [x] 新增 `docs/release-notes-template.md` 和 `docs/rc-evidence-artifact.md`
  - [x] 将 release notes / evidence artifact 接入 docs index、Context7 manifest、`llms.txt` 和 docs check required refs
- [x] Big Update 31: Known Issues and Advisory Policy
  - [x] 新增 `docs/known-issues-policy.md`，定义 blocking / warning / advisory / ok 的 release 判断
  - [x] 将 known issues policy 接入 release checklist、RC evidence artifact、release notes template、docs index、Context7 manifest、`llms.txt` 和 docs check required refs
- [x] Big Update 32: RC Evidence Draft
  - [x] 新增 `release-evidence/0.1.0-rc.1/rc-evidence.json` 和 `release-notes.md`
  - [x] 记录 rc-evidence、pytest、docs check、doctor severity 和 known issues policy 分类结果
- [x] Big Update 33: RC Cutover Readiness
  - [x] 移除项目级 `explore-workflow` approval override
  - [x] 关闭历史 stale Desktop thread-bound session，doctor 现在仅保留 accepted global MCP persistence warning
  - [x] 更新 RC evidence / release notes 的 resolved warning 与 accepted warning 记录
