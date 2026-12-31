<!-- mcp-name: io.github.can4hou6joeng4/boss-agent-cli -->
<div align="center">

<img src="docs/assets/logo.png" width="112" alt="boss-agent-cli logo">

# boss-agent-cli

*🤖 BOSS 直聘的 schema-driven CLI + MCP harness —— 真人终端向导 · Agent 能力发现 · 双角色工作流 · 可恢复执行。*

[![Python](https://img.shields.io/badge/Python-≥3.11-3776AB?logo=python&logoColor=white&style=flat-square)](https://python.org)
[![License](https://img.shields.io/badge/License-MIT-green.svg?style=flat-square)](LICENSE)
[![CI](https://github.com/can4hou6joeng4/boss-agent-cli/actions/workflows/ci.yml/badge.svg?branch=master)](https://github.com/can4hou6joeng4/boss-agent-cli/actions/workflows/ci.yml)
[![GitHub Release](https://img.shields.io/github/v/release/can4hou6joeng4/boss-agent-cli?style=flat-square)](https://github.com/can4hou6joeng4/boss-agent-cli/releases)
[![PyPI](https://img.shields.io/pypi/v/boss-agent-cli?style=flat-square)](https://pypi.org/project/boss-agent-cli/)
[![PyPI Downloads](https://img.shields.io/pypi/dm/boss-agent-cli?style=flat-square)](https://pypi.org/project/boss-agent-cli/)
[![PRs Welcome](https://img.shields.io/badge/PRs-welcome-brightgreen.svg?style=flat-square)](https://github.com/can4hou6joeng4/boss-agent-cli/pulls)

[快速上手](docs/getting-started.md) · [全部文档](docs/README.md) · [架构](docs/architecture.md) · [Agent 集成](#-agent-集成) · [命令](#-命令) · [排障](docs/troubleshooting.md) · [更新日志](CHANGELOG.md) · [历史归档](docs/changelog-archive.md) · [路线图](ROADMAP.md) · **中文** | [English](README.en.md)

<a href="demo/showcase/boss-agent-cli-showcase.mp4" title="观看 48 秒产品发布会动画">
  <img src="demo/showcase/boss-agent-cli-showcase.gif?v=keynote-20261008" alt="boss-agent-cli 极光发布会动画：福利筛选、双角色工作流与 Agent 接入" width="100%">
</a>

**[观看 48 秒发布会动画](demo/showcase/boss-agent-cli-showcase.mp4)** · [交互版](https://can4hou6joeng4.github.io/boss-agent-cli/keynote-animation/) · [终端交互演示](demo/demo-zh.gif) · 福利筛选 · 双角色工作流 · Agent 接入

<sub>画面为历史 v3 演示；其中版本与能力数字不代表当前版本，当前能力以 <code>boss schema</code> 为准。</sub>

</div>

## 🧭 为什么

boss-agent-cli 把职位发现、福利筛选、本地简历与 AI、投递沟通、招聘者候选人处理和可恢复采集统一到一个 CLI。真人直接运行 `boss` 进入纯终端向导；Agent 使用 JSON、schema、MCP 或 Python API 调用同一套 workflow 与状态。`boss schema` 始终是能力真源。

对 Agent 而言，它是一个可发现、可约束、可恢复的招聘 harness：`boss schema` 暴露能力，七键信封统一结果，MCP 与 Python API 复用同一套 workflow，长流程受平台风控边界与预算约束。
它不是通用 Agent 运行时：接入方负责规划与工具选择，本项目负责执行招聘领域的命令和有状态流程。

## 🚀 快速开始

使用 [uv](https://docs.astral.sh/uv/getting-started/installation/) 安装 CLI，运行环境需要 Python 3.11 或更高版本。

```bash
uv tool install boss-agent-cli
```

安装后，先离线查看支持的求职城市，无需登录或打开浏览器。

```bash
boss cities
boss --json cities
```

在交互终端里，第一条命令显示城市表。第二条返回 JSON，试着在 `data.cities` 里找到「杭州」。已接入 MCP 的宿主可用空参数 `{}` 调用 `boss_cities`，获取同一份列表。

接入 Agent 前，还可以离线检查命令目录和默认平台。

```bash
boss schema --format native
boss --json platforms
```

两条命令都会返回包含 `"ok": true` 的 JSON。第一条在 `data.commands` 中列出可用命令，第二条的 `data.default` 显示默认平台 `zhipin`。

- **求职者和招聘者**可运行 `boss` 进入终端向导。需要访问平台时，再按[上手指南](docs/getting-started.md)登录。
- **Agent 开发者**可阅读 [Agent Quickstart](docs/agent-quickstart.md)，或复制 [MCP 配置](#-agent-集成)。
- **贡献者**可运行[离线 fixture 评测](evals/README.md)检查预置轨迹和评分规则。详见[贡献指南](CONTRIBUTING.md)。

**升级前**请先确认宿主支持[信封 2.0](docs/agent-quickstart.md)。`--cdp-url` 只接受本机回环地址。各版本说明见 [GitHub Releases](https://github.com/can4hou6joeng4/boss-agent-cli/releases)。

## ⚠️ 运行边界

历史配置 `operating_mode=assisted|research` 继续兼容，但两种模式都可调用全部已实现能力，不再产生模式级 `COMPLIANCE_BLOCKED`。平台尚未实现的能力仍准确返回 `NOT_SUPPORTED`；认证失效、账号风险和网络错误保留结构化错误与恢复动作。长流程仍受 timeout、retry、预算、checkpoint 和 stop 控制。

## ✨ 核心能力

- **职位发现**：关键词搜索 + 8 维筛选，按编号回看缓存结果 —— `search` `show` `detail`
- **福利筛选（核心差异化）**：`--welfare "双休,五险一金"` 自动翻页补抓、按 AND 逻辑做**真实匹配**，并可 `--sort score` 按本地匹配分排序 —— `search --welfare`
- **HR 活跃度筛选**：`--active 3d` 只留最近活跃的 HR，避免把投递次数浪费在长期不上线的岗位上；`online` 只看列表、请求量与普通搜索相同，其余档位可能要逐个查职位详情，更慢、风控风险更高，低风险场景建议用 `--active online` —— `search --active`
- **纯终端向导**：直接运行 `boss` 或 `boss wizard`，选择角色、平台和目标；同一 workflow 也可用 `--input-json`、run ID 或 MCP 推进和恢复
- **本地候选池与统计**：查看详情后本地保存、读取带有效状态的网页职位收藏并仅同步有效项 / 用标签和备注复盘候选岗位、离线对比、查看漏斗统计 —— `shortlist` `stats` `watch` `preset` `favorites`
- **AI 求职增强 + 本地模型**：JD 分析、简历润色、定向优化、关键词建议、候选池匹配、模拟面试、沟通指导、回复建议；本地模型权重外置，支持 Ollama/vLLM OpenAI 兼容接口 —— `ai config` `ai analyze-jd` `ai polish` `ai optimize` `ai suggest` `ai fit` `ai reply` `ai interview-prep` `ai chat-coach` `ai suggest-keywords` `ai resume-optimize` `ai cover-letter` `ai local`
- **Schema 驱动 + JSON 信封**：机器模式输出 `{ok, schema_version, command, data, pagination, error, hints}` 七键信封；`stats` / `export` 的 HTML 与 `digest` 的 Markdown 默认直出是面向人工的阅读例外（显式 `--json` 仍返回信封）。`boss schema` 是能力真源，适合 CLI 编排 / Shell Agent / MCP / Python SDK；MCP server 提供 92 个已实现工具
- **招聘者完整链路**：先确认招聘者身份，再进入候选人搜索、推荐牛人、收藏推荐候选人、首次招呼、工作地点、附件简历接收与下载、简历、聊天/最近消息、回复和职位管理 —— `hr whoami/candidates/recommendations/collect/greet/location/applications/resume/chat/chatmsg/last-messages/reply/request-resume/accept-resume/download-resume/jobs`
- **平台抽象**：`Platform` / `RecruiterPlatform` 双注册表 + `--platform` 全局选项；当前注册平台为 `zhipin`（BOSS 直聘）

## 🔗 合作推广：OpenDesign Go

<a href="https://go.open-design.ai/?utm_source=affiliate&amp;utm_medium=creator&amp;utm_campaign=affiliate_evergreen&amp;utm_content=aff_037&amp;ref=a24f0c25ad944a34a92ab8e8c995b9fb">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/opendesign-go-logo-dark.png">
    <img src="docs/assets/opendesign-go-logo-light.png" alt="OpenDesign Go" width="360">
  </picture>
</a>

OpenDesign Go 提供 OpenAI 兼容 API，可作为可选的第三方模型服务接入 `boss-agent-cli`。模型、价格与权益以 [OpenDesign Go 官网](https://go.open-design.ai/?utm_source=affiliate&utm_medium=creator&utm_campaign=affiliate_evergreen&utm_content=aff_037&ref=a24f0c25ad944a34a92ab8e8c995b9fb) 实时信息为准。

本项目参与 OpenDesign Go 推广合伙人计划。如果你通过本节专属链接注册并付费，项目维护者可能会获得佣金，用于支持项目的开发与维护。请使用你自己注册获取的 API Key。完整配置和可用模型说明见 [AI 模型接入](docs/integrations/ai-models.md)。

```bash
boss ai config \
  --provider opendesign-go \
  --model deepseek-v4.1-flash \
  --api-key <OPENDESIGN_GO_KEY>
```

## 🎭 角色与平台

| 平台 | 求职者 | 招聘者 | 状态 |
|------|:--:|:--:|------|
| BOSS 直聘 (`zhipin`) | ✅ | ✅ | 默认 |

```bash
boss platforms                             # 查看已注册平台与能力状态（当前仅 zhipin）
boss --platform zhipin search "Python"     # --platform 默认即 zhipin，可省略
```

`boss hr ...` 与招聘者侧 `agent` 自动化当前均只支持 `zhipin-recruiter`。设计细节见 [docs/platform-abstraction.md](docs/platform-abstraction.md)。

## 🤖 Agent 集成

推荐先读：[Agent Quickstart](docs/agent-quickstart.md) · [Capability Matrix](docs/capability-matrix.md) · [Host Examples](docs/agent-hosts.md)

**方式一：MCP（推荐）**。支持 `mcpServers` 配置的宿主可直接复制：

```json
{
  "mcpServers": {
    "boss-agent": {
      "command": "uvx",
      "args": ["--from", "boss-agent-cli[mcp]", "boss-mcp"]
    }
  }
}
```

已发布到[官方 MCP Registry](https://registry.modelcontextprotocol.io/v0/servers?search=boss-agent-cli)（`io.github.can4hou6joeng4/boss-agent-cli`），支持 Registry 的宿主可直接发现。

上面的 `uvx` 配置会在隔离环境中安装 MCP 依赖。要在本机直接运行 `boss-mcp`，请用 `uv tool install "boss-agent-cli[mcp]"`。如果还需要采集功能，请安装 `boss-agent-cli[mcp,crawl]` 以保留两组依赖。

用 Docker 体验 MCP 时，可以先启动 stdio 服务，无需挂载宿主机数据。接入 MCP 客户端后，调用 `boss_schema` 查看能力。

```bash
docker run -i --rm ghcr.io/can4hou6joeng4/boss-agent-cli:latest
```

镜像不含浏览器，建议在宿主机上登录并执行需要认证的操作。容器识别的机器标识可能与宿主机不同，挂载的登录态可能无法解密。挂载与本地核验步骤见 [Docker 接入](docs/integrations/docker.md)。

OpenCode 源码项目可直接使用仓库示例：

```bash
cp examples/opencode/opencode.json ./opencode.json
uv sync --all-extras
uv run boss-mcp --data-dir ./.boss-agent --help
```

便携包中另附 `examples/opencode.json`。复制到 OpenCode 项目后，将启动 `boss-mcp --data-dir ./.boss-agent`，让 review、pending 和日志按项目隔离。

**方式二 · 子进程**　运行 `boss schema`，解析 stdout 中的 JSON 信封。

**方式三 · Python**　`uv tool` 安装的 CLI 在独立环境中。请在调用方项目中执行 `uv add boss-agent-cli`，再用该项目的 Python 环境离线运行以下示例，预期输出 `['zhipin']`。

```python
from boss_agent_cli import list_platforms

print(list_platforms())
```

## 📚 命令

`boss schema` 暴露 39 个顶层命令 + 16 个一级招聘者子命令，按工作流分组：

- **认证**：`login` · `logout` · `status` · `doctor`
- **职位发现**：`search` · `recommend` · `detail` · `show` · `cities` · `history`
- **本地整理**：`watch` · `preset add/list/remove` · `shortlist add/list/annotate/compare/remove` · `favorites list/sync` · `stats`
- **可恢复采集**：`crawl configure/run/start/status/results/resume/stop/shortlist`
- **简历 / AI**：`resume` · `me` · `ai config` · `ai analyze-jd` · `ai polish` · `ai optimize` · `ai suggest` · `ai fit` · `ai reply` · `ai suggest-keywords` · `ai resume-optimize` · `ai cover-letter` · `ai interview-prep` · `ai chat-coach` · `ai local`
- **系统 / workflow**：`wizard` · `schema` · `platforms` · `export` · `config` · `clean`
- **候选者动作**：`greet` · `batch-greet` · `apply` · `exchange` · `chat` · `chatmsg` · `chat-summary` · `mark` · `interviews` · `pipeline` · `digest` · `follow-up`
- **招聘自动化**：`agent run` · `agent train` · `agent review list/approve/reject` · `agent pending list` · `agent stats` · `agent history` · `agent control` · `agent stop` · `agent crawl`
- **招聘者**：`hr whoami/applications/candidates/recommendations/collect/greet/location/resume/chat/chatmsg/last-messages/reply/request-resume/accept-resume/download-resume/jobs`

完整命令表、参数与福利筛选原理见 **[命令参考](docs/commands.md)**；能力真源是 `boss schema`（支持 `--format openai-tools` / `anthropic-tools` / `mcp-tools` 导出工具定义）。

批量采集需要额外安装 `pip install "boss-agent-cli[crawl]"`（或 `uv tool install "boss-agent-cli[crawl]"`；源码仓库内为 `uv sync --extra crawl`）。它使用独立的 `<data-dir>/crawl/chrome-profile`，不会接管日常 Chrome profile。默认不注入 Hook；如需使用本地脚本，必须同时显式提供 Hook 档位和包含 `SHA256SUMS` 的目录：

```powershell
boss crawl configure --max-requests 20 --max-details 50 --max-seconds 600 --max-retries 1
boss crawl run "AI" --city 杭州 --pages 3 --with-detail `
  --hook-profile screenshot-full --hook-dir E:\boss-agent-cli-local-hooks\AntiDebug_Breaker
boss crawl resume <run_id>
boss crawl stop <run_id>
boss agent crawl --run-id <run_id> --resume <简历名>
```

`crawl run` 顺序执行并保存 SQLite 断点和 JSON / CSV / XLSX 增量产物；请求数、详情数、墙钟时间和重试均受固定预算约束，默认连续 3 个列表页没有成功落库的新职位时触发饱和保护，保留可恢复断点并由 `boss crawl resume <run_id>` 继续。饱和保护不会把任务标成平台已完成；`boss crawl stop` 可在下一个安全点停止。导出和 `crawl results` 默认不会暴露 `security_id`、职位 ID 或招聘者字段；执行 `boss clean --privacy` 会删除 crawl 状态、预算、导出以及本地 AI API key 文件 `ai/api_key.enc`。细粒度 MCP crawl tools 读取或导入已有 `run_id`；`boss_wizard` 可通过共享 workflow 启动、恢复和停止任务。出现平台风险码或安全页时停止并返回恢复命令。

## 🩺 诊断与排障

```bash
boss doctor             # 包含站点连通性检查
boss status --live      # 可选：一次低频只读探测
boss doctor --live-probe
```

错误信封统一携带 `code` + `recoverable` + `recovery_action`，可程序化恢复。`boss doctor` 检查 CDP 可达性并汇总 `browser_channel` 状态。`chat` / `chatmsg` 在默认 `auto` 来源下使用本地凭据的 httpx；显式选择 `--browser-source existing-browser` 才会通过 CDP 复用已有目标页，且不读取 CLI 保存的 Cookie。现有浏览器候选耗尽返回 `BROWSER_SESSION_NOT_FOUND` + `boss doctor`，普通未登录路径仍返回 `AUTH_REQUIRED` + `boss login`。所有来源命中平台风控时都停止当前 workflow 并保存 checkpoint；适配器必须有限运行、脱敏、可停止，并只在风险状态解除后显式恢复。

**从 v3.0.0 升级**：Browser Bridge daemon、Chrome 扩展与 `[bridge]` extra 已移除，需手动清理旧 daemon 与扩展，步骤见 [诊断与排障](docs/troubleshooting.md#v300从-browser-bridge-迁移)。

完整迁移步骤、CDP 启动示例、错误码与检查项见 **[诊断与排障](docs/troubleshooting.md)**；涉及 Cookie / CDP / patchright / 请求频率 / 接口漂移的问题先读 [平台风险边界](docs/platform-risk.md)。

## ⚙️ 配置

```bash
boss config list                    # 查看所有配置
boss config set log_level debug     # 设置日志级别
boss config reset log_level         # 恢复单个配置项的默认值
```

配置位于 `~/.boss-agent/config.json`：运行模式（`operating_mode=assisted|research`）、请求间隔、批量打招呼间隔、日志级别、CDP 地址、导出目录、平台 / 角色。

## 🏗️ 技术架构

```
CLI (Click)
  └─ Wizard / WorkflowRunner（TTY + headless JSON + 持久化 run 状态）
       ├─ 兼容运行元数据（assisted / research 兼容；无模式门禁）
       ├─ AuthManager ── 用户主动登录态（Fernet + PBKDF2 机器绑定加密）
       ├─ Platform 双注册表 ── BossPlatform / BossRecruiterPlatform
       ├─ BossClient ── httpx + 节流（高斯延迟）；兼容 CDP / patchright 登录与导出
       └─ CacheStore（SQLite WAL） · AIService（OpenAI-compatible / Ollama / vLLM）
            └─ output.py → JSON 信封 → stdout
```

**不变量**：stdout 仅 JSON 信封 · stderr 仅日志 · `exit 0/1`（可选 `--exit-codes sysexits` 语义化退出码） · 错误含 `code/recoverable/recovery_action` · `boss schema` 为能力真源。
**双受众提示**：`hints.next_actions` 是给 Agent 执行的后继命令，`hints.operator_actions` 是给真人操作者的自然语言指引（扫码、在浏览器里调整条件等需要离开终端完成的动作）；TTY 下只渲染后者到 stderr，Agent 应把它转述给操作者。
**命令还是 wizard**：单次、无状态的能力调用走顶层命令；需要跨步骤状态、可恢复、或中途要把指引递给真人的走 `boss wizard`（goal 取值见 `boss schema` 的 `wizard_catalog`）。
**选型**：Python ≥ 3.11 · Click · httpx · patchright / CDP（登录、导出与声明的浏览器 adapter）· cryptography（Fernet）· sqlite3（WAL）· pytest（1.4 万项离线用例）。

## 🔌 本地存储

所有状态在 `~/.boss-agent/`：加密登录态、搜索缓存、候选池、本地简历、AI 配置与外置模型登记。模型权重不进入 Python 包；除显式发起的 API 调用或本地模型下载外，数据不离开本机。

## 🤝 贡献者

欢迎 Issue / PR：`git clone` → `feat/xxx` 分支 → 写测试 → `uv run python scripts/quality_baseline.py`（Windows 中文系统可先 `$env:PYTHONUTF8='1'`）→ PR。详见 [CONTRIBUTING.md](CONTRIBUTING.md)。参与即表示同意遵守 [行为准则](CODE_OF_CONDUCT.md)。

感谢每一位让 boss-agent-cli 变得更好的贡献者，去关注他们！❤️

<a href="https://github.com/can4hou6joeng4/boss-agent-cli/graphs/contributors">
  <img src="./CONTRIBUTORS.svg" alt="贡献者" width="1000" />
</a>

## ❤️ 支持

- 如果它帮到了你，最直接的支持是点一个 [Star ⭐](https://github.com/can4hou6joeng4/boss-agent-cli)，或分享给正在找工作的人。
- 用出问题、有新想法，欢迎提 [Issue](https://github.com/can4hou6joeng4/boss-agent-cli/issues)；想动手就直接上 PR。安全漏洞请按 [SECURITY.md](SECURITY.md) 私密报告，不要公开提 Issue。
- 需要帮助？先看 [获取支持](SUPPORT.md)：文档入口、Discussions、Issue 与私密安全报告的正确去处。
- 想看看船队的其他船，欢迎靠泊母港 [bobochang.cn](https://bobochang.cn) 🧭，航海记录在[掘金专栏](https://juejin.cn/user/1187904004821262)。

本项目受益于 [geekgeekrun](https://github.com/geekgeekrun/geekgeekrun) · [boss-cli](https://github.com/jackwener/boss-cli) · [opencli](https://github.com/jackwener/opencli)，一并致谢。

## ⭐ Star History

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/star-history-dark.svg">
  <img alt="Star History" src="docs/assets/star-history.svg" width="100%">
</picture>

由 [mystarhistory](https://github.com/carsteneu/mystarhistory) 本地生成的静态 SVG，与仓库同源、不依赖第三方服务。

## ⚠️ 免责声明

使用时请遵守适用法律、平台协议和隐私要求。对批量触达、候选人个人数据和浏览器适配设置明确的输入、数量、超时和停止条件，并妥善保护本地凭据与导出产物。因不当使用产生的后果由使用者自行承担，与项目作者无关。

## 📑 许可证 & 友情链接

[MIT](LICENSE) © [can4hou6joeng4](https://github.com/can4hou6joeng4) · 友链 [LINUX DO](https://linux.do/)
