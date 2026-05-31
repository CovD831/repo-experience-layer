# Repository Experience Layer 文档目录

这个目录把 Repository Experience Layer 的文档分成三类：先读入口、agent 接入、维护与设计。

## 先读

- [README](../README.md)：项目定位、快速开始、核心命令。
- [llms.txt](../llms.txt)：给 agent / LLM 的最短入口。
- [Agent 使用指南](agent-usage.md)：不同编码代理如何调用 `explore-workflow`。
- [架构说明](architecture.md)：chunk、session、freshness、MCP 和 Desktop lifecycle 的关系。
- [Roadmap](roadmap.md)：最终形态、大更新路线和验收标准。
- [参考项目](reference-projects.md)：Kage、Aictx Memory、Knowns 等方向借鉴和边界。
- [参考项目分析](reference-analysis.md)：从本地参考 repo 提炼 Phase 5 最小实现切片。
- [Operational Playbook](operational-playbook.md)：日常使用、维护动作、失败诊断和边界处理。
- [Release Checklist](release-checklist.md)：阶段收口和 release candidate 验收命令。
- [RC Evidence Artifact](rc-evidence-artifact.md)：release candidate 证据留档格式。
- [Release Notes Template](release-notes-template.md)：release notes / changelog 填写模板。
- [Known Issues Policy](known-issues-policy.md)：blocking、warning、advisory 和 ok 的发布判断规则。

## Agent 接入

- [Claude Code](install-claude-code.md)：原生 hooks，自动化程度最高。
- [Codex Desktop / CLI](install-codex.md)：MCP + Skill + 可选 plugin / heartbeat。
- [Cursor](install-cursor.md)：MCP 接入，收尾时主动调用 `explore-workflow`。
- [VS Code + Copilot](install-vscode-copilot.md)：MCP 接入，依赖 agent 主动调用。
- [Windsurf](install-windsurf.md)：MCP 接入，依赖 agent 主动调用。
- [Cline / Roo Code](install-cline-roo.md)：MCP 接入，依赖 agent 主动调用。

## 维护与治理

- [文档治理](documentation-governance.md)：canonical 文档、manifest 和 freshness 检查规则。
- [Operational Playbook](operational-playbook.md)：缓存不命中、来源混淆、wrap-up 漏收和性能告警的定位路径。
- [RC Evidence Artifact](rc-evidence-artifact.md)：RC gate 输出、测试摘要和 doctor severity 的留档格式。
- [Release Notes Template](release-notes-template.md)：发版摘要、验证证据、known issues 和 cutover notes 模板。
- [Known Issues Policy](known-issues-policy.md)：known issues、doctor severity 和 release blocker 的分级标准。
- [参考项目](reference-projects.md)：外部 repo memory / AI-native context 项目的本地资料区说明。
- [PRD](PRD_repo-experience-layer.md)：早期产品目标和范围记录。
- [进度追踪](PROGRESS.md)：历史阶段完成情况。
- [context7.json](../context7.json)：Context7 风格的文档 manifest。

## 推荐阅读顺序

新 agent 进入项目时，先读 `llms.txt`，再按任务类型选择 `agent-usage.md` 或 `architecture.md`。人类维护者先读 README 和本目录即可。

文档结构变化时，同步更新 `llms.txt` 和 `context7.json`，并运行 `explore-cache docs check --project . --format text`。
