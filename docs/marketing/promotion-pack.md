# 推广素材包（内部草稿，禁止未授权外发）

> **状态：草稿（DRAFT）。**
> 本文件仅供维护者在仓库内审阅和打磨措辞。**任何 issue、PR、邮件、社区发帖、私信或其它对外提交，都必须由用户逐次明确授权后再进行**；本文件的存在不构成任何发送授权。默认动作是「只留在仓库里」，而不是「发出去」。
>
> 素材只写可验证事实，不夸大、不臆造 traction、不声称自动化投递或无风控绕过。能力数字以 `boss schema` 为真源，提交前必须重新核对（见下方核对表）。

## 一、可验证事实与核对表

写稿、复制、发送之前，逐项重新核对下面的事实。「当前值」仅反映本文件编写时的仓库状态，平台和版本会变化。

| 事实项 | 当前值 | 核对方式 |
|---|---|---|
| 顶层命令数 | 39 个顶层命令 | 运行 `boss schema --format native`，数 `data.commands` |
| 一级招聘者子命令数 | 16 个一级招聘者子命令 | `boss schema` 中 `hr` 的子命令数量 |
| MCP 工具数 | 92 个 MCP 工具 | `boss schema --format mcp-tools` 或连接 MCP 后 `tools/list` |
| 离线测试规模 | 14,000+ 项离线测试 | 提交前重新运行 `pytest --collect-only`；不要引用历史精确快照 |
| 运行环境 | 需要 Python 3.11 或更高版本 | `pyproject.toml` 的 `requires-python` |
| 许可证 | MIT | 仓库 `LICENSE` |
| 当前注册平台 | 仅 `zhipin`（BOSS 直聘） | `boss --json platforms` |
| 输出契约 | 机器模式输出七键 JSON 信封 `{ok, schema_version, command, data, pagination, error, hints}`；`stats` / `export` 的 HTML 与 `digest` 的 Markdown 为人工直出例外 | `boss schema` 与命令实际输出 |
| 凭据存储 | 本地加密存储，数据默认不离开本机 | 仓库文档与代码 |
| 写操作语义 | 按命令要求显式触发 / 确认；结果未知时不自动重放 | 命令 `--yes` 等相关文档 |

> 计数防漂移：仓库有测试（`tests/test_agent_docs.py::test_docs_capability_counts_match_runtime_source`）会校验对外 Markdown 中写死的命令 / 工具计数与运行时一致。改数字前先确认运行时真值。

## 二、项目简介

### 中文（约 80 字）

> boss-agent-cli 是面向求职者、招聘者和 AI Agent 的开源 BOSS 直聘 CLI/MCP 工具：提供 39 个顶层命令与 92 个 MCP 工具，统一输出 JSON 信封，支持 schema 能力发现、可恢复 workflow 和有界浏览器操作。真人可用终端向导，Agent 可通过 JSON、MCP 或 Python API 调用同一套流程；仓库共包含 14,000+ 项离线测试。

### English（约 80 words）

> boss-agent-cli is an MIT-licensed, open-source BOSS Zhipin CLI and MCP harness for job seekers, recruiters, and AI agents. It exposes 39 top-level commands and 92 MCP tools, emits a consistent seven-key JSON envelope, and supports schema-based capability discovery, resumable workflows, a Python API, and bounded browser operations. It requires Python 3.11+, stores credentials locally with encryption, and registers only the zhipin platform. Write actions use command-specific triggers or confirmations and never auto-replay unknown outcomes. The public repository currently contains 14,000+ offline tests.

## 三、面向 awesome-list / 开源仓库的介绍模板

下面三种模板分别用于不同长度的提交场景。**每条模板都必须先完成其后的「发送前需人工确认」检查项，且只有在用户逐次授权后才能对外提交。** 模板内链接仅指向本项目公开 GitHub 仓库；不要替换成任何内部或私有链接。

### 模板 A：短（一句话 / 列表条目）

> - [boss-agent-cli](https://github.com/can4hou6joeng4/boss-agent-cli) - 面向真人与 AI Agent 的 BOSS 直聘求职 / 招聘 CLI，39 个顶层命令 + 16 个一级招聘者子命令 + 92 个 MCP 工具，统一 JSON 信封，写操作按命令要求显式触发 / 确认。

发送前需人工确认：

- [ ] 目标列表的收录规则、分类与格式要求已读过，且允许此类工具入选。
- [ ] 命令 / 子命令 / 工具计数已用 `boss schema` 重新核对，与文本一致。
- [ ] 项目公开 GitHub 地址正确，无内部链接、无私有仓库地址。
- [ ] 措辞未暗示自动投递、自动沟通或风控绕过。
- [ ] **用户已针对这一条具体提交逐次授权**（渠道、账号、时间点都明确）。

### 模板 B：中（2–3 句）

> **boss-agent-cli** 把 BOSS 直聘的职位发现、福利筛选、本地候选池整理、AI 求职辅助和招聘者流程收敛到一个 CLI，并为 AI Agent 暴露 92 个 MCP 工具（另有 39 个顶层命令、16 个一级招聘者子命令）。机器模式使用统一的七键 JSON 信封，`boss schema` 是能力真源，长流程受预算与 checkpoint 约束，写操作按命令要求显式触发或确认，结果未知时不自动重放。运行需要 Python 3.11 或更高版本，凭据本地加密存储，当前仅注册 `zhipin` 平台。

发送前需人工确认：

- [ ] 命令 / 工具计数与 `boss schema` 实时结果一致。
- [ ] 「受预算与 checkpoint 约束」「写操作按命令要求显式触发 / 确认」等表述与当前实现一致，未夸大。
- [ ] 平台范围表述为「仅 zhipin」，没有暗示多平台已上线。
- [ ] 未使用任何真实用户数据、邮箱、token 或内部链接。
- [ ] 目标仓库是否要求特定段落结构 / 语言，已按其要求裁剪。
- [ ] **用户已逐次授权该次提交**。

### 模板 C：长（段落 + 要点）

> **boss-agent-cli** 是一个面向求职者、招聘者和 AI Agent 的开源（MIT）BOSS 直聘 CLI + MCP harness。它把职位搜索与福利筛选、本地候选池与统计、简历与 AI 辅助、投递沟通以及招聘者候选人处理等流程统一到一套命令中：真人可以直接运行终端向导，Agent 则通过 JSON、schema、MCP 或 Python API 复用同一套 workflow 与状态。
>
> - **能力面**：39 个顶层命令、16 个一级招聘者子命令、92 个 MCP 工具，均可通过 `boss schema` / `tools/list` 自检。
> - **契约**：机器模式输出七键 JSON 信封 `{ok, schema_version, command, data, pagination, error, hints}`，错误带 `code` / `recoverable` / `recovery_action`；`stats` / `export` 的 HTML 与 `digest` 的 Markdown 直出是面向人工的文档例外。
> - **边界**：长流程受 timeout / retry / 预算 / checkpoint / stop 约束；命中平台风控或安全页即停止并保存 checkpoint，不做无界重试。
> - **写操作**：按命令要求显式触发或确认；结果未知时明确标记并不自动重放。
> - **运行环境**：Python 3.11+，MIT 许可，凭据本地加密存储，当前仅注册 `zhipin` 平台。
> - **工程**：仓库包含 14,000+ 项离线测试，CI 覆盖多 Python 版本、ruff、mypy 与文档一致性检查。

发送前需人工确认：

- [ ] 所有数字（命令、子命令、工具、离线测试规模）都已现场核对，无一处夸大或过时。
- [ ] 「不做无界重试」「写操作按命令要求显式触发 / 确认」等边界表述与 `docs/platform-risk.md` 及实现一致。
- [ ] 未出现任何真实用户数据、邮箱、token、cookie 或内部 / 私有链接。
- [ ] 「CI 覆盖多 Python 版本」与当前工作流一致（当前为 3.11 / 3.12 / 3.13 / 3.14），如需精确请在提交前复查。
- [ ] 长文案已按目标渠道的长度与格式要求裁剪，无残留占位符。
- [ ] **用户已逐次授权该次提交，且授权范围覆盖该具体渠道与内容**。

## 四、通用「发送前」检查清单

适用于任何渠道（awesome-list PR、Issue、邮件、论坛、社交媒体、私信）：

- [ ] **授权**：用户已对这一次、这一个渠道、这一份内容明确授权；没有「默认可以发」。
- [ ] **事实**：命令 / 工具 / 测试计数来自 `boss schema` 与实测，不引用过期快照。
- [ ] **隐私**：不含真实用户数据、邮箱、token、cookie、手机号、微信号、内部链接。
- [ ] **口径**：不声称自动投递、批量骚扰、风控绕过或未经验证的覆盖率 / traction。
- [ ] **格式**：符合目标仓库的投稿模板、分类与长度要求；通过目标仓库的 lint / 预览。
- [ ] **留痕**：记录本次提交的渠道、时间、文案版本与结果，便于下次核对（记录本身不入库真实隐私）。

## 五、禁止项

- 禁止把本文件内容未经用户逐次授权就发往任何外部服务（issue、PR、邮件、论坛、社交平台、IM）。
- 禁止把真实的用户数据、凭据或内部链接填入模板后外发。
- 禁止把「草稿」当作「已批准」；文件里的检查项默认未勾选。
