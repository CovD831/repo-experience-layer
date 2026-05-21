# Explore Cache

本项目使用 explore-cache 缓存代码探索结果，避免跨会话重复探索。

## 会话开始

自动通过 pre-start hook 注入相关缓存。无需手动操作。

## 会话结束

默认情况下，explore-cache 会尝试自动沉淀有价值的代码探索结果；用户无需显式提到 `explore_cache`。

如果自动沉淀因为证据不足而跳过，但你已经形成了明确、可复用的架构理解，再手动调用：

```bash
python3 -m explore_cache.cli write \
  --project . \
  --task "<本次任务>" \
  --files <读过的关键文件路径> \
  --tags <相关标签> \
  --summary "<2-5 句话总结>"
```

自动沉淀默认偏保守，主要关注：
- 3+ 个项目内有效代码/配置文件
- 不是 README/纯文档/临时文件/缓存文件
- 不只是单目录浅层扫读

手动 write 仍然适用于：
- 你已经形成了比自动摘要更高质量的总结
- 自动沉淀跳过了，但你确认这些发现值得复用
- 你需要明确控制 task / tags / summary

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
