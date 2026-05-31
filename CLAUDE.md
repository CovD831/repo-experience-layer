# Repository Experience Layer

被动缓存代码探索结果，避免跨会话重复读代码。

## 工作方式

- **Claude Code**: Stop/SessionEnd hooks 自动从 transcript 扫描你读过的文件。如果读了 3+ 文件且有有价值的发现，自动写入缓存。无需手动操作。
- **Codex Desktop**: 开始任务前优先调用 `explore-workflow`。接近收尾时优先再调用一次 `explore-workflow`，并带上 `auto_end: true`，让 heartbeat 或线程收口逻辑静默补做写入判断。
- **Codex Desktop lifecycle**: Desktop 路径会自动处理 thread-scoped session 的复用、失效恢复和静默收尾，不需要手工维护 thread index。
- **其他客户端 / Codex CLI**: 调用 `explore-workflow` MCP 工具（推荐）或单独调用 `lookup` + `write`。这是弱自动化降级路径，不承诺 Claude / Codex Desktop 那种无感收口。

## Codex 默认约束

- **Codex Desktop**: 先 `explore-workflow(task/query)`，结束时 `explore-workflow(..., auto_end: true)`。
- **Codex CLI**: 同样优先 `explore-workflow`，但没有 heartbeat 兜底时，需要 agent 自己在收尾阶段主动调用。
- **共同原则**: explore-cache 只做被动缓存和流程优化，不替 agent 或 LLM 做任务决策。

## 可选手动控制

```bash
# 查找缓存（读代码前）
explore-cache lookup --project . --query "关键词"

# 写入缓存（手动触发）
explore-cache write --project . --task "任务" --files 文件1 文件2 --tags 标签 --summary "摘要"

# 查看状态
explore-cache status --project . --list
```

## 何时写入 / 何时跳过

**写入**: 读了 3+ 文件、发现非显式模式/关系、对未来 agent 有价值
**跳过**: 简单修复、可从 git diff 推导、涉及敏感文件

## 详细功能

### 冲突检测
```bash
explore-cache conflicts scan --project . --apply
explore-cache conflicts list --project .
explore-cache conflicts judge --project . --relation-id rel-xxx --verdict conflicts --reason "..."
```

### Git Sync
```bash
explore-cache sync export --project .
explore-cache sync import --project . --source-dir /path/to/sync
explore-cache sync status --project .
```
