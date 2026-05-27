# Explore Cache 文档目录

这个目录把 Explore Cache 的文档分成三类：先读入口、agent 接入、维护与设计。

## 先读

- [README](../README.md)：项目定位、快速开始、核心命令。
- [llms.txt](../llms.txt)：给 agent / LLM 的最短入口。
- [Agent 使用指南](agent-usage.md)：不同编码代理如何调用 `explore-workflow`。
- [架构说明](architecture.md)：chunk、session、freshness、MCP 和 Desktop lifecycle 的关系。
- [Roadmap](roadmap.md)：最终形态、大更新路线和验收标准。

## Agent 接入

- [Claude Code](install-claude-code.md)：原生 hooks，自动化程度最高。
- [Codex Desktop / CLI](install-codex.md)：MCP + Skill + 可选 plugin / heartbeat。
- [Cursor](install-cursor.md)：MCP 接入，收尾时主动调用 `explore-workflow`。
- [VS Code + Copilot](install-vscode-copilot.md)：MCP 接入，依赖 agent 主动调用。
- [Windsurf](install-windsurf.md)：MCP 接入，依赖 agent 主动调用。
- [Cline / Roo Code](install-cline-roo.md)：MCP 接入，依赖 agent 主动调用。

## 维护与治理

- [文档治理](documentation-governance.md)：canonical 文档、manifest 和 freshness 检查规则。
- [PRD](PRD_explore-cache.md)：早期产品目标和范围记录。
- [进度追踪](PROGRESS.md)：历史阶段完成情况。
- [context7.json](../context7.json)：Context7 风格的文档 manifest。

## 推荐阅读顺序

新 agent 进入项目时，先读 `llms.txt`，再按任务类型选择 `agent-usage.md` 或 `architecture.md`。人类维护者先读 README 和本目录即可。

文档结构变化时，同步更新 `llms.txt` 和 `context7.json`，并运行 `explore-cache docs check --project . --format text`。
