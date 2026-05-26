# Explore Cache

为编码代理设计的本地持久化探索缓存。

它将代码探索结果存储在磁盘上，跨会话复用，并通过 git 感知的 freshness 检查避免重复阅读代码库的相同部分。

Explore Cache 被设计为代理的稳定外部记忆层：保持底层简单且非侵入，让上层尽可能自动和无感。它帮助代理查找之前的探索结果、记录有用的发现、复用上下文，而无需强制固定的思考流程。

**自动捕获是默认行为**：当检测到有用的代码探索时，Explore Cache 会尝试持久化它，无需用户显式请求 `explore_cache`。手动 `write` 保留为降级路径和高质量覆盖选项。

## 特性

- **核心**：持久化探索块，跨会话复用，git 感知 freshness
- **智能自动捕获**：基于 token 量的写入阈值（而非文件数）、文件级 dirty 检测、统一决策门
- **冲突检测**：自动发现冲突或重复的探索结果
- **FTS5 搜索**：SQLite 全文搜索 + BM25 排序
- **Git 同步**：通过压缩 JSONL + manifest 在机器间导出/导入缓存

## 安装

```bash
python3 -m pip install -e .
```

需要 Python 3.7+。

## 快速开始

```bash
explore-cache init --project /path/to/repo
explore-cache write --project /path/to/repo \
  --task "修复登录流程" \
  --files src/auth/login.ts src/auth/session.ts \
  --tags auth login \
  --summary "Auth 逻辑集中在 src/auth"
explore-cache lookup --project /path/to/repo --query "登录重定向 bug"
explore-cache stats --project /path/to/repo
```

`lookup` 支持 `--inject-policy` 控制哪些匹配可以安全注入到模型上下文。默认 `fresh_warm_only`，仅注入 `fresh`/`warm` 块，将过期匹配作为被抑制候选展示。

## 冲突检测

写入与已有块重叠的内容时，`write` 会返回 `candidates[]` 列出潜在冲突或重复项。

```bash
# 扫描所有潜在冲突
explore-cache conflicts scan --project . --apply

# 列出待处理冲突
explore-cache conflicts list --project .

# 裁决特定冲突
explore-cache conflicts judge --project . \
  --relation-id rel-abc123 \
  --verdict conflicts \
  --reason "结论矛盾"

# 查看冲突统计
explore-cache conflicts stats --project .
```

支持的裁决类型：`related`、`compatible`、`conflicts`、`duplicate`、`supersedes`、`not_conflict`。

## Git 同步

通过仅追加的压缩 JSONL 文件在机器间导出/导入缓存块。

```bash
# 导出新块
explore-cache sync export --project .

# 检查同步状态
explore-cache sync status --project .

# 从另一台机器的同步目录导入
explore-cache sync import --project . --source-dir /path/to/remote/sync
```

同步数据存储在 `explore-cache/sync/`：
```
explore-cache/sync/
├── manifest.json          # 块索引（仅追加）
├── chunks/
│   ├── a3f8c1d2.jsonl.gz # 压缩块（内容寻址 ID）
│   └── ...
└── synced.json            # 已导入块追踪
```

## 多代理配置

### 安装指南

各代理的分步指南在 `docs/` 下：

| 代理 | 指南 |
|------|------|
| Claude Code | [docs/install-claude-code.md](docs/install-claude-code.md) |
| Cursor | [docs/install-cursor.md](docs/install-cursor.md) |
| Codex Desktop / CLI | [docs/install-codex.md](docs/install-codex.md) |
| VS Code + Copilot | [docs/install-vscode-copilot.md](docs/install-vscode-copilot.md) |
| Windsurf | [docs/install-windsurf.md](docs/install-windsurf.md) |
| Cline / Roo Code | [docs/install-cline-roo.md](docs/install-cline-roo.md) |

### 全局配置（推荐 — 所有项目可用）

一次配置，到处使用：

```bash
# 所有支持的代理
explore-cache config --agent all --global

# 或指定单个代理
explore-cache config --agent claude-code --global
explore-cache config --agent cursor --global
```

使用动态工作区变量（如 `${CLAUDE_PROJECT_DIR}`、`${workspaceFolder}`）写入全局 MCP 配置，自动适配当前项目。

### 项目级配置（替代方案）

```bash
explore-cache config --agent claude-code   # 创建 .mcp.json + .claude/settings.json
explore-cache config --agent cursor         # 创建 .cursor/mcp.json
```

### 支持的代理

| 代理 | 全局配置文件 | 项目配置文件 |
|------|-------------|-------------|
| Claude Code | `~/.claude/settings.json` | `.mcp.json` + `.claude/settings.json` |
| Cursor | `~/.cursor/mcp.json` | `.cursor/mcp.json` |
| Windsurf | `~/.codeium/windsurf/mcp_config.json` | `.codeium/mcp_config.json` |
| GitHub Copilot / VS Code | VS Code settings.json | `.github/copilot/mcp.json` |
| Cline | VS Code globalStorage | `.cline/mcp_config.json` |
| Roo Code | VS Code globalStorage | `.roo/mcp_config.json` |
| Continue | `~/.continue/config.json` | — |
| Codex CLI / Desktop | `~/.codex/config.toml` | 项目级 `.codex/skills/explore-cache/SKILL.md`；可选 `plugins/explore-cache` |

配置后**重启代理**并验证连接（如 Claude Code 用 `claude mcp list`）。

Codex 推荐优先使用 `explore-cache install-codex --project . --global --plugin --marketplace --heartbeat-template` 一键安装 MCP + Skill，并生成 repo-local Plugin、marketplace entry 和 Desktop heartbeat 模板。Marketplace 只提升 Codex UI discoverability；heartbeat template 只辅助 Desktop wrap-up，不会自动创建 app automation。也可分步运行 `config --agent codex --global`、`config --agent codex --project .`、`config --agent codex-plugin --project . --marketplace`。可用 `explore-cache doctor --agent codex --project .` 诊断调用率低、approval 摩擦、Skill/Plugin 缺失、runtime MCP handshake 和 session wrap-up 缺失；`explore_workflow` 是 `explore-workflow` 的兼容别名。Codex 高频路径建议传 `lookup_mode=auto` 与 `response_mode=minimal`；heartbeat/wrap-up 可用 `response_mode=silent` 进一步降低噪音。

### Codex 平台矩阵

| 平台 | 自动触发方式 | 自动化程度 |
|------|-------------|-----------|
| Claude Code | 原生钩子 | 最自动 |
| Codex Desktop | MCP + Codex Skill + 可选 heartbeat/plugin | 近乎无感 |
| Codex CLI | MCP + Codex Skill 引导调用 | 中等自动化 |

## 功能清单

- 将探索块持久化到 `explore-cache/` 目录下
- 复用之前的探索作为跨会话记忆，而非模型替代
- 按查询、标签、路径、访问历史和 freshness 评分匹配
- 当被监控的文件或目录变更时标记块过期
- 提供 `init`、`write`、`lookup`、`status`、`invalidate` 等命令
- 提供 `session-start`、`session-end`、`session-summary`、`observe_and_maybe_write` 用于轻量自动化
- 自动捕获符合条件的探索（从钩子衍生的转录和结构化事件流）
- 提供 `stats` 查看访问数、freshness 和缓存健康度
- 提供 `report` 查看估算的 token 节省量（支持 DeepSeek 验证）

## 集成模式

Explore-cache 支持三种集成级别：

### 模式 1：MCP 服务器（推荐，完整项目访问）

完整的 stdio MCP 服务器，任何 MCP 客户端（Claude Code、Cursor 等）均可使用。

**第 1 步** — 安装包：

```bash
python3 -m pip install -e .
```

**第 2 步** — 生成配置：

```bash
# 全局配置（推荐）
explore-cache config --agent claude-code --global

# 项目级配置
explore-cache config --agent claude-code

# 所有代理
explore-cache config --agent all --global
```

**第 3 步** — 重启代理并验证：

```bash
claude mcp list
```

可用的 MCP 能力：

| 工具 | 用途 |
|------|------|
| `lookup` | 搜索缓存的代码探索结果 |
| `write` | 持久化探索发现（重叠时返回 `candidates[]`） |
| `session-start` / `session-end` | 跟踪会话上下文 |
| `session-summary` | 获取会话摘要 |
| `status` | 缓存健康度和块数量 |
| `maintenance` | 检查缓存健康度，可选择清理 missing chunk index |
| `stats` | 访问模式和 freshness |
| `invalidate` | 标记块过期或删除 |
| `observe_and_maybe_write` | 自动管理会话生命周期 |
| `explore-workflow` / `explore_workflow` | 高层工作流：lookup + 会话跟踪 + 线程绑定 + 可选自动写入；下划线名是兼容别名 |
| `conflicts` | 扫描、列出、裁决冲突关系 |
| `sync` | 导出/导入/同步状态 |

| 能力 | 用途 |
|-----------|------|
| `resources/list` / `resources/read` | 浏览块、会话和缓存状态资源 |
| `prompts/list` / `prompts/get` | 复用内置工作流提示 |
| `notifications/message` / `notifications/progress` | 输出日志和进度更新 |

### 模式 2：SessionStart 钩子（轻量，启动时查询）

每次 Claude Code 会话启动时自动查找匹配任务的缓存条目。

在 `~/.claude/settings.json` 或项目 `.claude/settings.json` 中添加：

```json
{
  "hooks": {
    "SessionStart": [
      {
        "matcher": "*",
        "hooks": [
          {
            "type": "command",
            "command": "explore-cache lookup --project \"$PWD\" --query \"$CLAUDE_USER_INPUT\" 2>/dev/null || true",
            "timeout": 10
          }
        ]
      }
    ]
  }
}
```

在有用探索会话结束时手动写入：

```bash
explore-cache write \
  --project . \
  --task "当前任务" \
  --files src/auth/login.ts src/auth/session.ts \
  --tags auth login \
  --summary "简短架构说明"
```

### 模式 3：MCP 适配器（编程式，用于其他框架）

```python
from explore_cache.mcp_adapter import ExploreCacheMCPAdapter

adapter = ExploreCacheMCPAdapter(project="/path/to/repo")
adapter.lookup("登录认证")
adapter.write(task="修复登录", files=["src/auth/login.ts"], summary="...")
```

这不是独立服务器——是一个嵌入到其他 MCP 框架的轻量包装器。

## 架构

```
explore_cache/
├── core.py              # 核心：读写、查找、freshness 检查
├── cli.py               # CLI 入口（explore-cache 命令）
├── mcp_entry.py         # MCP 服务器入口（explore-cache-mcp 命令）
├── mcp_server.py        # 完整 JSON-RPC 2.0 stdio 服务器
├── mcp_adapter.py       # 其他框架用的轻量 dataclass 包装
├── relations.py         # 冲突检测和关系管理
├── sync.py              # Git 同步：压缩 JSONL 导出/导入
├── config.py            # 多代理 MCP 配置生成
├── claude_hooks.py      # Claude Code 钩子：转录解析 + 自动捕获
├── storage/
│   ├── __init__.py      # 从 legacy 重新导出
│   ├── legacy.py        # 基于文件的块存储（JSON + markdown）
│   └── sqlite_store.py  # SQLite + FTS5 全文搜索加速层
├── git_utils.py         # Git 感知 freshness 检查、文件匹配
├── security.py          # 脱敏处理
└── deepseek.py          # 可选 DeepSeek 验证
```

**存储层**：文件存储（`storage/legacy.py`）是权威数据源。SQLite（`storage/sqlite_store.py`）是可选的搜索加速层，从文件索引同步。如果 SQLite 不可用，`lookup()` 自动降级为 token 评分。

## 自动会话

```bash
session_id=$(explore-cache session-start --project . --task "检查模块" | jq -r .session_id)
explore-cache lookup --project . --query "模块 hello" --session-id "$session_id"
explore-cache session-end --project . --session-id "$session_id" --files src/mod.py --summary "模块包含 hello"
explore-cache session-show --project . --session-id "$session_id"
```

## DeepSeek 报告

```bash
export DEEPSEEK_API_KEY=...
explore-cache report --project . --deepseek-api-key "$DEEPSEEK_API_KEY"
```

## 写入决策逻辑

自动捕获写入使用**置信度评分**系统（阈值 0.55）：

| 信号 | 加分 |
|------|------|
| Token ≥ 600 | +0.45 |
| Token ≥ 300 | +0.40 |
| 3+ 文件（降级） | +0.30 |
| 2 文件（降级） | +0.20 |
| 跨目录 | +0.20 |
| 调用 lookup/search | +0.15 / +0.10 |
| 任务收口 | +0.15 |
| 反复读同一文件（3+） | +0.15 |
| 反复读同一文件（1-2） | +0.10 |
| 包含文档文件 | +0.10 |

Token 量按 `字符数 / 4` 粗估，每文件上限 2000。如果置信度不足但会话有手动摘要，可通过 `manual-summary` 标签降级写入。

## 自动捕获改进

最近对转录自动捕获的改进：

- **精确路径提取**：从 `tool_input` 中读取 read 类工具（`Read`、`Grep`、`Glob`、`LS` 等）的文件路径，而非全文搜索事件文本
- **严格路径验证**：拒绝无斜杠的短点号名（如 `version.json`）
- **精确缓存写入检测**：检查实际 MCP 工具调用名，而非子串匹配
- **文件级 dirty 检测**：仅在*已读文件* dirty 时跳过写入，而非整个目录
- **Git 状态缓存**：`lookup()` 缓存一轮查询的 git dirty/changed 状态，避免每个块都启动子进程
