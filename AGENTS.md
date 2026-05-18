# Explore Cache

本项目使用 explore-cache 缓存代码探索结果，避免跨会话重复探索。

## 会话开始

自动通过 pre-start hook 注入相关缓存。无需手动操作。

## 会话结束

如果做了实质性的代码探索（读过 3+ 个相关文件，形成了有用的架构理解），在会话结束前调用：

```bash
python3 /Users/abab/.Codex/scripts/explore-cache.py write \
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
python3 /Users/abab/.Codex/scripts/explore-cache.py status

# 列出所有缓存
python3 /Users/abab/.Codex/scripts/explore-cache.py status --list

# 查看某个缓存内容
python3 /Users/abab/.Codex/scripts/explore-cache.py status --show <chunk_id>

# 使某个目录的缓存失效
python3 /Users/abab/.Codex/scripts/explore-cache.py invalidate --dir src/auth

# 重建索引（index.json 损坏时）
python3 /Users/abab/.Codex/scripts/explore-cache.py status --rebuild-index
```
