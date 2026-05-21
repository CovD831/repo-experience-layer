# Explore Cache

被动缓存代码探索结果，避免跨会话重复读代码。

## 工作方式

- **Claude Code**: Stop/SessionEnd hooks 自动从 transcript 扫描你读过的文件。如果读了 3+ 文件且有有价值的发现，自动写入缓存。无需手动操作。
- **其他客户端**: 调用 `explore-workflow` MCP 工具（推荐）或单独调用 `lookup` + `write`。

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
