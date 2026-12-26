# boss-agent-cli 推广素材整理

> 核验日期：2026-12-26。当前发布版本为 4.2.20，README release badge / GitHub Releases / PyPI 已核对。图像产物尚未重建，使用这套素材发布前需重建并复核整套素材。
>
> 唯一注册平台：BOSS 直聘（`zhipin`）。

## 一句话定位

面向真人与 AI Agent 的开源招聘 CLI：把职位发现、福利真实匹配、本地整理、AI 辅助、招聘者工作流和可恢复长流程，收进同一套可发现、可约束、可停止的命令契约。

## 适合谁

- 用 Claude、Cursor、Codex 等 Agent 处理求职或招聘重复工作的开发者
- 习惯终端、JSON、脚本和本地数据的技术求职者
- 需要把候选人、职位和沟通流程接入自动化工作流的招聘者
- 想找真实 Agent 工具调用案例的开源项目读者

## 五组核心传播点

### 1. 福利不是关键词，是逐条核对

`boss search "Python" --welfare "双休,五险一金"` 先检查福利标签，标签未命中时再补查职位详情；多个条件按 AND 逻辑全部命中才保留。结果保留 `welfare_match`，并可用 `--with-score` 查看匹配分与原因、用 `--sort score` 排序。

证据：`README.md` 核心能力；`src/boss_agent_cli/search_filters.py` 的 `match_all_welfare`、`compute_match_score`；`boss search --help`。

### 2. 求职者与招聘者，共用一套工作流

- 求职者侧覆盖搜索、福利与活跃度筛选、详情、候选池、简历与 AI、沟通跟进等链路。
- 招聘者侧覆盖身份确认、候选人搜索与推荐、简历、聊天、回复、附件简历和职位上下线等链路。
- 同一套能力通过 `boss` 终端向导、`--json`、`boss-mcp` 和 Python API 暴露。
- 当前仅注册 BOSS 直聘；未实现能力明确返回 `NOT_SUPPORTED`。

证据：`README.md`、`docs/capability-matrix.md`、`boss schema --format native`。

### 3. Agent 需要的是可执行契约

- 当前运行时暴露 39 个顶层命令、16 个一级招聘者子命令、92 个 MCP 工具。
- `boss schema` 是能力真源；stdout 只输出 `{ok, schema_version, command, data, pagination, error, hints}` 七键 JSON 信封。
- 错误带 `code`、`recoverable`、`recovery_action`；`hints.next_actions` 给 Agent，`hints.operator_actions` 给真人。
- 4.2.x 使用信封 2.0，宿主按 `schema_version` 选择解析器；写操作不因超时就盲目重放。

证据：`README.md`、`docs/releases/`、`boss schema --format native`、`boss schema --format mcp-tools`。

### 4. 长流程有边界，也能停下

可恢复采集把 timeout、retry、请求预算、SQLite checkpoint 和 stop 放在同一条流程里。`crawl status` 查进度，`crawl stop` 在安全点停止，中断后可按 checkpoint 继续。命中 `ACCOUNT_RISK`、`ENVIRONMENT_RISK` 或安全页时，立即停止当前 workflow 并保存 checkpoint；风险解除后由用户显式恢复，不做无界重试，也不绕过平台风控。

证据：`README.md` 运行边界与可恢复采集；`docs/capability-matrix.md`；`src/boss_agent_cli/crawler/`；`src/boss_agent_cli/wizard/`。

### 5. 数据默认留在本机

登录态、搜索缓存、候选池、本地简历和 AI 配置位于 `~/.boss-agent/`。登录态使用 Fernet + PBKDF2 机器绑定密钥；不引入运行时遥测或埋点。除用户显式发起的 API 调用和本地模型下载外，数据不离开本机；AI 支持云端，也支持 Ollama / vLLM OpenAI 兼容接口，模型权重不进入 Python 包。

证据：`README.md`、`CLAUDE.md`、`src/boss_agent_cli/auth/token_store.py`。

## 可直接复用的短句

- 主标题：**把求职 CLI 接进 AI Agent**
- 副标题：**重复交给工具，选择留给你。**
- 痛点钩子：双休、五险一金、城市、岗位方向，把期待写成条件。
- 产品钩子：真人跑向导，Agent 读 schema、走 JSON，也能用 MCP 或 Python。
- 证据钩子：39 个顶层命令、16 个招聘者子命令、92 个 MCP 工具。
- 安全钩子：命中风控立即停止并保存 checkpoint；风险解除后由用户显式恢复。
- 行动钩子：先跑 `boss schema --format native`，无需登录，也不会请求招聘平台。

## 安装与核验命令

```bash
# 安装，要求 Python ≥ 3.11
uv tool install boss-agent-cli

# 只读能力自检，无需登录
boss --version
boss schema --format native

# 当前工具数量
boss schema --format mcp-tools | jq '.data.tools | length'

# MCP 接入
uvx --from "boss-agent-cli[mcp]" boss-mcp
```

## 可复用资产

- `assets/kaku-schema-cover.png`：2026-12-17 从本机 `Kaku.app` 捕获的真实终端截图，内容是本地只读能力自检；已裁掉用户名和无关窗口。
- `assets/kaku-schema-shot.png`：同一终端自检的横向裁切，用于截图卡。
- `docs/assets/logo.png`：项目官方 PNG 标志。
- `demo/showcase/boss-agent-cli-showcase.mp4`：48 秒发布会动画。
- `demo/demo-zh.gif`：终端交互演示，历史素材；其中旧命令数量与旧错误恢复文案不要直接当当前事实使用。
- `demo/launch-film-30s-20261018/out/boss-launch-30s.mp4`：30 秒竖屏发布片。

## 不要沿用的旧口径

| 旧文案 | 当前口径 |
|---|---|
| 77 个 MCP 工具 | 当前 92 个 MCP 工具 |
| Python 3.10+ | 当前 `pyproject.toml` 要求 Python ≥ 3.11 |
| 34 个顶层命令 | 当前 39 个顶层命令 |
| 默认低风险阻断、敏感动作全部回官网 | 历史设计；当前 `assisted` / `research` 对已实现能力权限一致，真正边界是平台风控与有界长流程 |
| 多平台已支持 | 当前只注册 `zhipin`（BOSS 直聘）；平台抽象保留 |
| 自动完成全链路求职 | 不要这样写；登录、扫码、确认等真人动作会明确交接，写操作有结果未知与禁止盲目重放语义 |

## 核验命令

```bash
.venv/bin/boss --version
.venv/bin/boss schema --format native | jq '{ok, schema_version, command, top_level: (.data.commands | length), recruiter: (.data.commands.hr.subcommands | length), platforms: .data.supported_platforms}'
.venv/bin/boss schema --format mcp-tools | jq '.data.tools | length'
```

当前结果（2026-12-26 核对）：当前发布版本为 `4.2.20`（release badge / GitHub Releases / PyPI 已核对）、`schema_version=2.0`、`top_level=39`、`recruiter=16`、`mcp_tools=92`、`platforms=["zhipin"]`。使用素材前重新运行上述命令，并重建图像产物。
