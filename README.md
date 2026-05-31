# Repository Experience Layer

Repository Experience Layer 是为 coding agent 设计的本地仓库经验层（repo experience layer）。

它无感记录 agent 真实探索过的代码关系、局部线索、坑点、失败尝试和验证路径，并在下一次任务开始时按 git freshness 召回低噪声上下文信号。它不是替模型思考的 planner，也不是把上次上下文原样塞回去的 token cache；它只做被动、克制、可验证的探索压缩，帮助模型少读、少重复推理、尽快锁定局部。

长期定位上，Repository Experience Layer 假设模型、长上下文和厂商 coding tools 会持续变强，所以项目不和它们争夺任务决策权。它保留模型和平台不稳定拥有的本地经验：当前工作区的新鲜度、跨 agent 的连续性、项目特定坑点、历史失败路径、可审计的本地知识资产，以及上下文预算/噪声控制。

## 快速开始

```bash
python3 -m pip install -e .

explore-cache init --project /path/to/repo
explore-cache lookup --project /path/to/repo --query "登录重定向 bug"
explore-cache write --project /path/to/repo \
  --task "修复登录流程" \
  --files src/auth/login.ts src/auth/session.ts \
  --tags auth login \
  --summary "Auth 逻辑集中在 src/auth"
```

`lookup` 默认只注入 `fresh` / `warm` 结果。需要检查过期候选时，可使用 `--inject-policy include_stale`。

## 文档入口

| 入口 | 用途 |
|------|------|
| [llms.txt](llms.txt) | Agent / LLM 的稳定入口 |
| [docs/index.md](docs/index.md) | 人类可读的文档目录 |
| [docs/agent-usage.md](docs/agent-usage.md) | 各类编码代理如何使用 `explore-workflow` |
| [docs/architecture.md](docs/architecture.md) | chunk、session、freshness、MCP、Desktop lifecycle 等核心设计 |
| [docs/roadmap.md](docs/roadmap.md) | 最终形态和大更新路线 |
| [docs/release-checklist.md](docs/release-checklist.md) | 阶段收口和 release candidate 验收 |
| [docs/documentation-governance.md](docs/documentation-governance.md) | 文档治理和 freshness 规则 |
| [context7.json](context7.json) | Context7 风格的文档 manifest |

文档结构变化时，运行 `explore-cache docs check --project . --format text` 验证入口和 manifest 是否仍然同步。阶段收口和 release candidate 验收以 [docs/release-checklist.md](docs/release-checklist.md) 为准，README 不复制完整 gate。

## 核心能力

- **仓库经验层**：记录任务、文件、标签、摘要、坑点、边界和验证线索，作为跨会话、跨 agent 的本地经验。
- **探索压缩而非源码回放**：默认注入短 leaf、引用、新鲜度和 read_plan，避免用大段源码污染上下文。
- **多语言 code graph**：用标准库解析 Python，并用轻量启发式索引 JavaScript / TypeScript / JSX / TSX 的 symbols、imports 和 references，作为结构事实层辅助自动读。
- **细粒度 knowledge leaves**：chunk 是持久化文档，leaf 是可检索/可注入的最小知识单元；lookup/search 会返回 `leaf_hits` 和 `#leaf/` citation。
- **自动读计划**：`explore-workflow` 在 task_start 会基于 leaf 命中生成 `read_plan`，提示缓存可信度、建议展开项和必要时要真实读取的文件。
- **自动写语义 leaf**：auto-write 会确定性生成 summary/file/module/test/decision leaves；对已读且可索引的 Python / JS / TS 文件懒索引 code graph，并把 symbols/imports/references 作为 graph-aware evidence 挂到 file/module leaves。
- **Git freshness**：根据文件和目录变更判断缓存是否仍然适合注入。
- **自动捕获**：Claude Code hooks、MCP workflow、Codex Desktop lifecycle 可在合适时机沉淀探索结果。
- **MCP 工作流**：`explore-workflow` / `explore_workflow` 统一 lookup、会话跟踪、事件观察和可选 auto-write。
- **渐进式检索**：`search -> timeline -> get-chunks` 先看紧凑索引，再按 ID 拉取详情。
- **冲突检测**：扫描并裁决相互冲突、重复或相关的缓存块。
- **Git sync / reference context**：通过压缩 JSONL + manifest 在机器间导出、导入缓存；导入 reference repo 时保留 `source_kind/source_root`，lookup 会标明来源边界。
- **可观测性报告**：`report` / `stats` 汇总 auto-read、auto-write、leaf quality、graph health、relations 和 session health。
- **效果评估**：`report` / `stats` 暴露 effectiveness，估算 read_plan 可采纳率、重复读减少、saved token 质量和当前缓存可信度。
- **质量维护建议**：`quality plan` 生成更精确的 graph refresh、relation、stale chunk、session cleanup 建议；`quality apply` 只执行 graph refresh、pending relation creation 和 session cleanup preview 等低风险动作。
- **只读 Viewer**：手动启动本地 viewer 查看 observability cards、status、chunks、sessions、relations。
- **文档 freshness**：`explore-cache docs check` 检查 agent 入口、manifest 和关键安装文档是否同步。

## Agent 集成

各 agent 的安装指南在 `docs/` 下：

| Agent | Guide |
|------|------|
| Claude Code | [docs/install-claude-code.md](docs/install-claude-code.md) |
| Codex Desktop / CLI | [docs/install-codex.md](docs/install-codex.md) |
| Cursor | [docs/install-cursor.md](docs/install-cursor.md) |
| VS Code + Copilot | [docs/install-vscode-copilot.md](docs/install-vscode-copilot.md) |
| Windsurf | [docs/install-windsurf.md](docs/install-windsurf.md) |
| Cline / Roo Code | [docs/install-cline-roo.md](docs/install-cline-roo.md) |

推荐先读 [docs/agent-usage.md](docs/agent-usage.md)。它说明哪些客户端能自动捕获，哪些需要在任务收尾主动调用 `explore-workflow`。

### Codex 推荐路径

```bash
explore-cache install-codex --project . --global --plugin --marketplace --heartbeat-template
explore-cache doctor --agent codex --project .
```

Codex 高频路径建议传 `lookup_mode=auto` 与 `response_mode=minimal`；heartbeat 或 wrap-up 可用 `response_mode=silent`。如果要更接近后台守护式“无事不打扰”，可用 `response_mode=attention`，它只在命中、写入或需要裁决时返回内容。`explore_workflow` 是 `explore-workflow` 的兼容别名。

`doctor --agent codex` 会给出 `Diagnostics` 和 `Action plan`，解释 runtime、Skill/plugin/marketplace、heartbeat、approval friction、workflow adoption 和 wrap-up 缺口。安装后建议用一次 `task_start` + 同线程 `wrap_up auto_end=true` smoke 验证 Desktop 路径。

## 常用命令

```bash
# 状态和维护
explore-cache status --project . --list
explore-cache maintenance --project .

# 文档 freshness
explore-cache docs check --project . --format text

# 高级检索和只读调试
explore-cache search --project . --query "登录重定向"
explore-cache search --project . --query "登录重定向" --source-kind reference --source-root reference_repos/example
explore-cache timeline --project . --query "登录重定向"
explore-cache get-chunks --project . --ids chunk-id
explore-cache graph index --project . --files explore_cache/core.py
explore-cache graph symbols --project . --query RepoExperienceLayer
explore-cache graph impact --project . --query observe_and_maybe_write
explore-cache verify --project . --scenario warm-cache --format json
explore-cache viewer --project . --host 127.0.0.1 --port 37777

# 质量维护建议
explore-cache quality plan --project .
explore-cache quality apply --project . --kinds graph_refresh

# 冲突检测
explore-cache conflicts scan --project . --apply
explore-cache conflicts list --project .
explore-cache conflicts judge --project . \
  --relation-id rel-abc123 \
  --verdict conflicts \
  --reason "结论矛盾"

# Git sync
explore-cache sync export --project .
explore-cache sync status --project .
explore-cache sync import --project . --source-dir /path/to/remote/sync
explore-cache sync import --project . --source-dir /path/to/reference/sync --source-kind reference --source-root reference_repos/example
```

阶段收口、Codex/MCP、quality/maintenance 和 packaging gate 的完整命令见 [docs/release-checklist.md](docs/release-checklist.md)。

## MCP 能力

| Tool | 用途 |
|------|------|
| `lookup` | 搜索缓存的代码探索结果 |
| `search` / `timeline` / `get-chunks` | 渐进式检索：紧凑索引、时间线、批量详情 |
| `graph-index` / `graph-symbols` / `graph-impact` | Python / JS / TS code graph 索引、symbol 查询和影响文件查询 |
| `write` | 持久化探索发现 |
| `session-start` / `session-end` | 跟踪会话生命周期 |
| `session-summary` / `session-show` | 查看会话摘要或原始记录 |
| `observe_and_maybe_write` | 观察事件并按统一决策门判断是否写入 |
| `explore-workflow` / `explore_workflow` | 高层工作流入口 |
| `status` / `maintenance` / `stats` / `report` | 查看缓存健康度、可观测性和质量报告 |
| `quality-plan` / `quality-apply` | 生成质量维护建议并显式执行低风险动作 |
| `conflicts` | 扫描、列出、裁决冲突关系 |
| `sync` | 导出、导入、检查同步状态 |

## 架构概览

Repository Experience Layer 的权威存储是项目下的 `explore-cache/` 文件数据；SQLite FTS5 是可选搜索加速层。每个 chunk 文件可以包含多个 knowledge leaf，SQLite 中的 `chunk_leaves` / `chunk_leaves_fts` 与 chunk 内 anchor 对应；多语言 code graph 也存入同一个 SQLite，用于 symbols/imports/references 查询、read_plan 推荐，以及 auto-write v2 的 leaf evidence enrichment。MCP server 暴露给各类 agent，Claude hooks 和 Codex Desktop lifecycle 负责尽量无感地触发 lookup 与 wrap-up。

参考项目可拉到本地 `reference_repos/` 下做方向借鉴；该目录是外部资料区，默认不提交，不混同当前仓库事实。

更完整的设计说明见 [docs/architecture.md](docs/architecture.md)。
