# Explore Cache

本项目使用 explore-cache 缓存代码探索结果，避免跨会话重复探索。

## 新功能

### 冲突检测
```bash
# 写入时自动检测候选冲突（返回 candidates[] 字段）
explore-cache write --task "..." --files ... --tags ...

# 扫描所有潜在冲突
explore-cache conflicts scan --project . --apply

# 查看/判断冲突
explore-cache conflicts list --project .
explore-cache conflicts judge --project . --relation-id rel-xxx --verdict conflicts --reason "..."
explore-cache conflicts stats --project .
```

### Git Sync
```bash
# 导出新 chunk
explore-cache sync export --project .

# 从另一台机器的 sync 目录导入
explore-cache sync import --project . --source-dir /path/to/sync

# 查看同步状态
explore-cache sync status --project .
```

## 会话开始

```bash
python3 -m explore_cache.cli lookup --project . --query "<任务关键词>" 2>/dev/null || true
```

## 会话结束

如果做了实质性的代码探索（读过 3+ 个相关文件，形成了有用的架构理解），在会话结束前调用：

```bash
python3 -m explore_cache.cli write \
  --project . \
  --task "<本次任务>" \
  --files <读过的关键文件路径> \
  --tags <相关标签> \
  --summary "<2-5 句话总结>"
```

判断是否需要写入的标准：
- 读过 3+ 个相关文件
- 形成了有用的架构理解
- 该理解未来可能复用

不需要为每个会话都写。

## 常用命令

```bash
# 查看缓存状态
python3 -m explore_cache.cli status

# 列出所有缓存
python3 -m explore_cache.cli status --list

# 查看某个缓存内容
python3 -m explore_cache.cli status --show <chunk_id>

# 使某个目录的缓存失效
python3 -m explore_cache.cli invalidate --dir src/auth

# 重建索引（index.json 损坏时）
python3 -m explore_cache.cli status --rebuild-index
```
