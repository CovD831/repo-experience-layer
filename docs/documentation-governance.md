# 文档治理

Repository Experience Layer 的文档目标是让人类和 agent 都能快速找到当前可信入口。文档本身也是项目上下文资产，需要像代码一样保持 freshness。

## Canonical 文档

- `README.md`：项目定位、快速开始、核心能力和文档路由。
- `llms.txt`：agent / LLM 的最短稳定入口。
- `docs/index.md`：人类可读的文档目录。
- `docs/agent-usage.md`：各编码代理如何调用 `explore-workflow`。
- `docs/architecture.md`：核心设计和边界。
- `docs/release-checklist.md`：阶段收口和 release candidate 验收。
- `context7.json`：Context7 风格的文档 manifest。

安装细节放在 `docs/install-*.md`。README 只保留短入口，避免同一命令在多个地方长期漂移。

## 更新规则

- 新增或移动 canonical 文档时，同步更新 `llms.txt`、`docs/index.md` 和 `context7.json`。
- 改动 Codex / MCP 推荐流程时，同步检查 `README.md`、`docs/agent-usage.md`、`docs/install-codex.md` 和 Codex Skill asset。
- 改动 `explore-workflow` 参数、别名或 response mode 时，同步检查安装文档和测试断言。
- 改动 sync、conflicts、maintenance 或 doctor 行为时，README 只保留入口，细节进入对应文档。
- 改动 release gate、verify 场景或阶段收口规则时，同步检查 `docs/release-checklist.md`、`docs/roadmap.md` 和 `docs/PROGRESS.md`。
- release、Codex/MCP、quality/maintenance、packaging gate 的命令组合只放在 `docs/release-checklist.md`；其他文档只链接它，避免多处漂移。

## Freshness 检查

运行：

```bash
explore-cache docs check --project . --format text
```

该检查只读文件，不会自动修复。它验证 agent 入口、Context7 风格 manifest、关键 Codex 文档和 agent 覆盖范围是否仍然同步。

## Context7 借鉴边界

`context7.json` 用来声明本项目的文档入口和排除规则，方便 agent 和外部文档索引理解项目结构。它不参与 Repository Experience Layer 的运行时缓存、不改变 MCP 行为，也不把项目变成远程文档服务。
