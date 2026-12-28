# Awesome List Submissions

> **Historical snapshot (2026-08-27; last reviewed 2026-12-29):** the submission records retain older history, while the copy has been checked against current facts. Re-check the copy and each release channel before submitting anywhere.
>
> As of 2026-12-29, `boss schema` lists 39 top-level commands, 16 first-level recruiter subcommands, and 92 MCP tools. Look up the [latest stable release](https://github.com/can4hou6joeng4/boss-agent-cli/releases/latest) and verify the same version on each channel before submitting.

这里汇总开源目录投稿模板和历史记录。投稿前重新运行 `boss schema`，并按[最新稳定版](https://github.com/can4hou6joeng4/boss-agent-cli/releases/latest)逐项核对发布渠道。

## 项目一句话介绍

**中文**：面向真人与 AI Agent 的 BOSS 直聘求职 / 招聘 CLI，39 个顶层命令 + 16 个招聘者子命令 + 92 个 MCP 工具；机器接口使用统一七键 JSON 信封，TTY 提供终端向导。支持 Claude Desktop/Cursor/Windsurf/OpenCode 接入，覆盖职位发现、本地候选池整理、AI 辅助与按命令要求显式触发 / 确认的招聘者工作流。

**English**: A BOSS Zhipin job-search and recruiter CLI for people and AI agents. It has 39 top-level commands, 16 recruiter subcommands, and 92 MCP tools; machine interfaces use a seven-key JSON envelope, while TTY users get an interactive terminal wizard. It also offers a typed Python SDK (PEP 561) and MCP integration for Claude Desktop / Cursor / Windsurf / OpenCode.

## 历史投稿文案

以下文案供核对项目描述时参考。投稿前先查本页的实际记录和上游贡献指南，避免向已收录、已关闭或正在评审的渠道重复提交。

### 1. [awesome-mcp-servers](https://github.com/punkpeye/awesome-mcp-servers)

分类：Productivity / Job Search

```markdown
- [boss-agent-cli](https://github.com/can4hou6joeng4/boss-agent-cli) - BOSS Zhipin integration for AI agents, exposing 92 MCP tools for job discovery, job detail inspection, local shortlists, resume helpers, AI interview preparation, and recruiter workflows with command-specific write triggers and confirmations.
```

### 2. [awesome-claude-code](https://github.com/hesreallyhim/awesome-claude-code)

分类：CLI Tools

```markdown
- [boss-agent-cli](https://github.com/can4hou6joeng4/boss-agent-cli) - Job-search and recruiter CLI for BOSS Zhipin agents. 39 top-level commands plus 16 recruiter workflow subcommands, MCP integration, local encrypted storage, OpenCode examples, command-specific write triggers and confirmations, and no automatic replay of unknown outcomes.
```

### 3. [awesome-agents](https://github.com/kyrolabs/awesome-agents)

分类：Specialized Agents

```markdown
- [boss-agent-cli](https://github.com/can4hou6joeng4/boss-agent-cli) ![](https://img.shields.io/github/stars/can4hou6joeng4/boss-agent-cli) - Job-search and recruiter CLI purpose-built for AI agents. BOSS Zhipin integration with 39 top-level commands, 16 recruiter workflow subcommands, 92 MCP tools, JSON envelope output, and local-first encrypted storage.
```

### 4. [awesome-ai-tools](https://github.com/mahseema/awesome-ai-tools)

分类：Agents & Automation

```markdown
- [boss-agent-cli](https://github.com/can4hou6joeng4/boss-agent-cli) - Let your AI agent organize a job search on BOSS Zhipin. 39 top-level CLI commands + 16 recruiter subcommands + 92 MCP tools covering search, detail, local shortlist, interview prep, AI resume coaching, and recruiter workflows with command-specific write triggers and confirmations.
```

## 投稿前 Checklist（2026-08-27 快照，2026-12-29 最近复核；提交前按当前 README / PyPI / GHCR / MCP Registry / `boss schema` 再核）

- [x] README 双语（中文 + 英文）
- [x] MIT License
- [ ] 核对发布提交的 CI 结果（pytest / ruff / mypy、CodeQL / GitGuardian 外部状态）。
- [ ] 确认 GitHub Release 已公开，wheel 和 sdist 都可下载。
- [ ] 从 [PyPI](https://pypi.org/project/boss-agent-cli/) 全新安装并确认 `boss --version`。
- [ ] 核对 GHCR 版本镜像可匿名拉取，摘要与稳定版 `latest` 一致。
- [ ] 按精确版本查询 MCP Registry，确认状态为 `active` 且 `isLatest` 为真。
- [x] CHANGELOG 完整
- [x] Code of Conduct + Security Policy
- [x] Issue / PR 模板
- [x] Dependabot 启用
- [x] **覆盖率工具就位**（`.codecov.yml` + `pytest-cov`，本地 `pytest --cov` 可生成；CI 与 README 首页当前不展示覆盖率 badge，提交前勿声称已挂）
- [x] **Python 类型 SDK（PEP 561）**：`from boss_agent_cli import AuthManager, BossClient, ...`
- [x] **mypy / typecheck 阻塞 CI，核心业务模块严格化持续推进**
- [x] **Cursor / Windsurf / Codex / Claude Code 四个 Agent 宿主集成文档**
- [x] 英文贡献者指南（CONTRIBUTING.en.md）
- [x] GitHub 项目基础资料完整（README、License、Security、贡献指南、release）
- [x] 视频 / 终端录屏 demo（`demo/demo-zh.gif` + `demo/demo-en.gif` + 对应 `.tape` + `demo/demo_showcase.py`）

## 推广平台

| 平台 | 形式 | 最佳投递时间 |
|------|------|------|
| **V2EX `/go/python` 或 `/go/programmer`** | 中文技术文章，讲"给 AI 装上求职能力"的故事 | 参考受众活跃时间与社区规则 |
| **LinuxDo** | 发布到 `开发调优` 类目 | 参考社区规则与受众活跃时间 |
| **掘金 / 思否** | 长文技术博客 | 参考平台投稿规则 |
| **HackerNews "Show HN"** | 英文简介 + live demo | 参考受众活跃时间 |
| **Reddit r/ClaudeAI / r/LocalLLaMA** | 英文，突出 MCP 支持 | 参考版规与社区活跃时间 |
| **Twitter / X** | 发布 release 时带 gif | 参考受众活跃时间 |
| **少数派** | 投稿栏目 | 需要审稿 |

## 一句话钩子（A/B 测试素材）

1. "39 个顶层命令 + 16 个招聘者子命令 + 92 个 MCP 工具，让 AI Agent 帮你完成职位发现、本地整理、招聘者辅助和面试准备"
2. "支持 MCP 与类型化 Python SDK 的 BOSS 直聘 CLI，可接入 Claude Desktop / Cursor / Windsurf"
3. "`boss ai interview-prep` — 把 JD 扔进 AI，秒出 10 道模拟面试题"
4. "你只负责描述期望，AI Agent 负责搜索、筛选、整理候选岗位；风险写操作按命令要求显式触发 / 确认，结果未知不会自动重放"
5. "MIT License，本地加密存储且无遥测；平台与 AI 请求由用户命令触发"
6. "CI 质量门禁、92 个 MCP 工具、提供类型化 Python SDK，方便下游嵌入"

## 实际投稿记录 & 渠道约束（2026-12-29 更新）

| 列表 | 日期 | PR/Issue | 状态 | 接续动作 |
|------|------|---------|------|---------|
| [awesome-job-boards](https://github.com/emredurukn/awesome-job-boards#job-search-tools) | 2026-12-27 | [PR #579](https://github.com/emredurukn/awesome-job-boards/pull/579) | 等待上游评审 | 在 Job Search Tools 分类自荐，介绍职位搜索、福利筛选与本地岗位比较。后续修改沿用该 PR。 |
| [awesome-mcp-servers](https://github.com/punkpeye/awesome-mcp-servers) | 2026-04-17 | PR #4992 | ✅ 已合并（2026-04-26） | 已完成 Glama / introspection 前置并成功并入列表，无需继续跟进此阻塞项 |
| [awesome-claude-code](https://github.com/hesreallyhim/awesome-claude-code) | — | — | ⚠️ 渠道限制 | **必须通过 Web UI issue 表单**（`/issues/new?template=recommend-resource.yml`），**禁止 gh CLI**（违规会被封禁，见 ROADMAP.md 与本文件「实际投稿记录 & 渠道约束」表） |
| [awesome-agents (kyrolabs)](https://github.com/kyrolabs/awesome-agents) | 2026-04-27 | [PR #423](https://github.com/kyrolabs/awesome-agents/pull/423) | ⚠️ 已关闭（2026-04-28） | 由 `botbocks` 直接关闭，**无 review / 无 comment / 无 merge**；同仓库 `Software Development` 分区近期也有多条投稿被静默关闭，暂不建议立刻重投 |
| [awesome-ai-tools (mahseema)](https://github.com/mahseema/awesome-ai-tools) | 2026-04-27 | [PR #1206](https://github.com/mahseema/awesome-ai-tools/pull/1206) | ⚫ 已由本项目作者自行关闭（2026-07-21，无评论） | 作者主动清理未获反馈的投稿；不重投 |
| [awesome-cli-apps-in-a-csv](https://github.com/toolleeo/awesome-cli-apps-in-a-csv) | 2026-05-28 | [PR #276](https://github.com/toolleeo/awesome-cli-apps-in-a-csv/pull/276) | ⚫ 已由本项目作者自行关闭（2026-07-21，无评论） | 按仓库要求改了 `data/apps.csv`，长期无反馈；不重投 |
| [awesome-cli-apps](https://github.com/agarrharr/awesome-cli-apps) | 2026-05-28 | [PR #1107](https://github.com/agarrharr/awesome-cli-apps/pull/1107) | ⚫ 已由维护者 jneidel 关闭（2026-05-28，无评论） | 无理由无评论关单；按本仓库「不强投」策略不再重投 |
| [awesome-chinese-ai-agents](https://github.com/FatBy/awesome-chinese-ai-agents) | 2026-05-28 | [PR #2](https://github.com/FatBy/awesome-chinese-ai-agents/pull/2) | ⚫ 已由本项目作者自行关闭（2026-07-21，无评论） | 长期无反馈；不重投 |
| ~~awesome-python-cli (shinokada)~~ | — | — | ❌ 仓库不存在 | 404，从投稿列表移除 |

### 接续路径

1. 每次发版后核对公开渠道、命令示例和待评审投稿，收到反馈时在原 PR 处理。
2. 只考虑分类匹配、允许项目自荐且有明确贡献规则的新渠道。先查目录、Issue 和 PR，再决定是否提交。
3. 上游合并后记录收录链接。已关闭的投稿保留原结论，不重复提交。

### 投稿渠道约束快查表

| 渠道 | 可用 gh CLI？ | 特殊前置 |
|------|------------|---------|
| awesome-mcp-servers | ✅ | 前置已完成，PR #4992 已合并 |
| awesome-claude-code | ❌ 只能 Web UI 表单 | — |
| awesome-agents (kyrolabs) | ✅ | 明示 traction（star ≥ 50 建议）；近期 `Software Development` 分区存在 bot 静默关单现象 |
| awesome-ai-tools | ✅ | 无明示 |

> 策略总结：**不强投**——对于设有 traction 门槛或维护节奏不透明的列表，宁可先观察真实通过模式，也不要反复提交无效 PR。`awesome-mcp-servers` 的 Glama 阻塞已解除并完成合并；`awesome-ai-tools` / `awesome-cli-apps-in-a-csv` / `awesome-chinese-ai-agents` 于 2026-07-21 由本项目作者自行关闭，`awesome-cli-apps` 于 2026-05-28 被维护者关闭；`awesome-agents` 已出现 bot 静默关单。后续重点是寻找门槛明确的新渠道，而不是对已关闭渠道重复投稿。
