# 快速上手

这份文档只保留最短可验证路径。完整能力说明见 [README.md](../README.md)，Agent 接入见 [agent-quickstart.md](agent-quickstart.md)。

## 1. 安装与离线验证

使用 [uv](https://docs.astral.sh/uv/getting-started/installation/) 安装 CLI。

```bash
uv tool install boss-agent-cli
```

Windows（PowerShell）与未装 uv 的环境也可以用 pipx：`py -m pip install --user pipx` → `pipx ensurepath`（重开终端）→ `pipx install boss-agent-cli`。中文 Windows 控制台若出现中文乱码，先执行 `$env:PYTHONUTF8='1'`。CI 在 Windows 上验证控制台参数编码（`tests/test_console_argv_809.py`）。

安装后可离线执行以下检查，无需登录或浏览器。

```bash
boss schema --format native
boss --json platforms
```

两条命令返回的 JSON 信封都应包含 `"ok": true`。第一条的 `data.commands` 列出命令，第二条的 `data.default` 应为 `zhipin`。

## 2. 需要访问平台时再登录

只做本地操作可跳过本节。如需诊断，可运行一次 `boss doctor`。它默认检查站点连通性，缺少浏览器内核时会给出安装命令。请查看 `data.summary` 和 `data.checks` 了解诊断结果。

在自己的终端登录，再检查本地保存的会话。

```bash
boss login
boss status
```

`boss status` 默认只检查本地状态。如需在线只读验证，再执行 `boss status --live`。遇到验证码或安全页时请停止操作，按恢复指引处理。

真人直接运行 `boss` 或 `boss wizard` 进入角色、平台和目标向导。非 TTY / Agent 调用使用结构化输入，不会等待交互：

```bash
boss --json wizard --input-json '{"role":"candidate","platform":"zhipin","goal":"shortlist","inputs":{}}'
boss --json wizard --status <run_id>
```

### 复用常用 Chrome 的登录态

如果 BOSS 直聘已经在常用 Chrome 中登录，可以在交互终端导入该会话。`--json` 或非 TTY 调用在连接前返回 `INVALID_PARAM`。

1. 在你自己的 Chrome 144 或更新版本打开 `chrome://inspect/#remote-debugging` 并启用远程调试。保留一个已登录的 BOSS 官网职位列表标签页。
2. 把该 Chrome 的本机浏览器 WebSocket 地址传给 `boss login --existing-chrome --chrome-cdp-url "<WebSocket 地址>"`。地址使用 `ws://127.0.0.1:<端口>/devtools/browser` 或同一路径带浏览器 ID 的形式，也支持 IPv6 回环地址 `[::1]` 与字面量 `localhost`（会归一为 `127.0.0.1`）。如需查看端口和路径，可手动查看该 Chrome 用户数据目录中的 `DevToolsActivePort`。CLI 要求显式输入回环地址，握手遇到重定向时会停止。源码入口为 `uv run --locked boss`。
3. 在终端确认本次连接。若 Chrome 弹出本次调试授权提示，选择「允许」。按终端提示刷新原 BOSS 标签页，或在同一标签页打开个人简历。
4. 执行 `boss status` 查看本地登录态。导入等待该标签页自己的认证响应，通过后加密保存本地凭据。

遇到平台风控时，导入立即停止，保留原有 Chrome 窗口和标签页。 `--keep-open-on-risk` 仅用于 CLI 自建的扫码窗口。排障见[登录问题](troubleshooting.md#登录问题)。

## 3. 第一个平台命令

登录后先用搜索和详情验证平台链路，再继续投递、沟通或招聘者 workflow。

```bash
boss search "Golang" --city 广州 --welfare "双休"
boss detail <security_id>
```

`security_id` 来自 `search` 返回的 JSON 数据。提交 Issue 时必须脱敏，不要粘贴真实 `security_id`、Cookie、Token、手机号、微信号、姓名或公司内部信息。

## 4. JSON 信封契约

所有 Agent 可读输出都应是单个 JSON 信封：

```json
{
	"ok": true,
	"schema_version": "2.0",
	"command": "schema",
	"data": {},
	"pagination": null,
	"error": null,
	"hints": null
}
```

失败时：

```json
{
	"ok": false,
	"schema_version": "2.0",
	"command": "status",
	"data": null,
	"pagination": null,
	"error": {
		"code": "AUTH_REQUIRED",
		"message": "未登录",
		"recoverable": true,
		"recovery_action": "boss login"
	},
	"hints": null
}
```

## 5. 开发者验证

从源码运行时，先安装依赖，再把示例中的 `boss` 换成 `uv run boss`。需要浏览器的流程可按需运行 `uv run patchright install chromium`。

```bash
git clone https://github.com/can4hou6joeng4/boss-agent-cli.git
cd boss-agent-cli
uv sync --all-extras
```

修改代码后，先查看当前改动面会触发哪些分层检查，再按 [贡献指南](../CONTRIBUTING.md#分层检查矩阵) 选择最小相关集合执行：

```bash
uv run python scripts/check_changed.py --list-only
uv run python scripts/check_changed.py
```

需要单步定位或补跑完整门禁时，单独运行：

```bash
uv run ruff check src/ tests/ scripts/ mcp-server/
uv run mypy src/boss_agent_cli
uv run boss --help
uv run boss schema --format native
```

跨多个改动面、需要完整证据或发布前，再跑一键门禁（ruff + 全量离线测试 + mypy）：

```bash
uv run python scripts/quality_baseline.py
BOSS_SMOKE_DRY_RUN=1 uv run python scripts/smoke_p0.py
```

如果只改文档，至少运行：

```bash
uv run pytest tests/test_agent_docs.py tests/test_open_source_docs.py -q
uv run python scripts/check_diff_whitespace.py --base origin/master
```

## 6. 提交问题前

提交 Bug 时请提供：

- `boss --version`
- Python 版本
- 操作系统
- 平台：`zhipin`
- 角色：`candidate` 或 `recruiter`
- 完整 JSON 信封，已脱敏
- `boss doctor` 输出，已脱敏

平台接口变化、登录失效、风控、Cookie/CDP、浏览器自动化问题，先阅读 [platform-risk.md](platform-risk.md)。
