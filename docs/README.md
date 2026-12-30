# 文档索引

boss-agent-cli 的公开文档都收在这里。第一次接触先从「入门」开始；要接 Agent 或写代码，再看「核心参考」与「Agent 接入」。能力真源始终是 `boss schema`。

## 入门

- [快速上手](getting-started.md) — 安装、登录、第一条命令
- [诊断与排障](troubleshooting.md) — 常见错误、CDP / patchright、错误码与恢复动作

## 核心参考

- [命令参考](commands.md) — 全部命令、参数与 JSON 信封
- [能力矩阵](capability-matrix.md) — CLI / JSON / MCP / Python API 的能力对照
- [架构](architecture.md) — 模块分层、平台抽象、workflow 与状态
- [平台抽象](platform-abstraction.md) — Platform / RecruiterPlatform 双注册表
- 发布说明 — 各版本变更与迁移细节：[4.0.0](releases/4.0.0.md) · [4.1.0](releases/4.1.0.md) · [4.2.0](releases/4.2.0.md) · [4.2.1](releases/4.2.1.md) · [4.2.2](releases/4.2.2.md) · [4.2.3](releases/4.2.3.md) · [4.2.4](releases/4.2.4.md) · [4.2.5](releases/4.2.5.md) · [4.2.6](releases/4.2.6.md) · [4.2.7](releases/4.2.7.md) · [4.2.8](releases/4.2.8.md) · [4.2.9](releases/4.2.9.md) · [4.2.10](releases/4.2.10.md) · [4.2.11](releases/4.2.11.md) · [4.2.12](releases/4.2.12.md) · [4.2.13](releases/4.2.13.md) · [4.2.14](releases/4.2.14.md) · [4.2.18](releases/4.2.18.md) · [4.2.19](releases/4.2.19.md) · [4.2.20](releases/4.2.20.md) · [4.2.21](releases/4.2.21.md) · [4.2.22](releases/4.2.22.md) · [4.2.23](releases/4.2.23.md) · [4.2.24](releases/4.2.24.md) · [4.2.25](releases/4.2.25.md) · [4.2.26](releases/4.2.26.md) · [4.2.27](releases/4.2.27.md)

未公开候选记录：[4.2.15](release-candidates/4.2.15.md) · [4.2.16](release-candidates/4.2.16.md) · [4.2.17](release-candidates/4.2.17.md)（不提供安装指令）

## Agent 接入

- [Agent Quickstart](agent-quickstart.md) — 信封契约、错误恢复、风控停止规则
- [Agent 宿主示例](agent-hosts.md) — Claude Code / Cursor / Codex 等接入方式

## 边界与安全

- [平台风险边界](platform-risk.md) — Cookie / CDP / 请求频率 / 风控硬边界

## 集成

- [AI 模型](integrations/ai-models.md) — provider 能力边界
- [Claude Code](integrations/claude-code.md)
- [Cursor](integrations/cursor.md)
- [Codex](integrations/codex.md)
- [Windsurf](integrations/windsurf.md)
- [Docker](integrations/docker.md)
- [Python SDK](integrations/python-sdk.md)
- [Shell / Agent 编排](integrations/shell-agent.md)

## 架构决策（ADR）

- [ADR 索引](adr/README.md) — 已记录的关键架构决策
- [局部决策笔记](notes/README.md) — ADR 之外的实现取舍留痕，按日期命名
- [防御性模式](defensive-patterns/README.md) — 缺陷类别级评审规则，从 postmortem 提炼

## 维护者

- [发布清单](maintainer/release-checklist.md)
- [分支保护](maintainer/branch-protection.md)
- [标签规范](maintainer/labels.md)
- [README badge 政策](maintainer/readme-badge-policy.md)
- [冒烟测试](maintainer/smoke-testing.md)
- [信封 command 迁移设计](maintainer/envelope-command-migration.md)
- [破坏性变更与升级指南约定](maintainer/upgrade-guide.md)
- [ego-browser 使用边界](maintainer/ego-browser-usage.md) — 何时用 ego lite、怎么调用、不绕过风控
- [本地状态目录布局](maintainer/state-layout.md) — 数据目录下各文件的位置与写入方

## 研究记录

- [平台研究索引](research/platforms/README.md) — 拉勾 / 猎聘 / BOSS 直聘早期 API 调研
- [ego lite 浏览器 provider 评估（2026-12-18）](research/ego-lite-browser-provider-2026-12-18.md) — 默认链不变，记录未来显式 opt-in 的安全门槛
- [上游反检测评估（2026-10-29）](research/upstream-antidetection-evaluation-2026-10-29.md)
- [BOSS 直聘 CDP 只读路径（2026-10-29）](research/zhipin-cdp-free-read-path-2026-10-29.md)
- [BOSS 直聘请求身份（2026-10-29）](research/zhipin-request-identity-2026-10-29.md)
