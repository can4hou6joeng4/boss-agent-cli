# 诊断与排障

> 遇到问题先跑 `boss doctor` 和 `boss status`——绝大多数故障的恢复动作会直接写在
> 错误信封的 `error.recovery_action` 字段里。英文版见 [troubleshooting.en.md](troubleshooting.en.md)。
> 涉及 Cookie、CDP、patchright、真实账号、请求频率或平台接口漂移的问题，
> 请先阅读 [平台风险边界](platform-risk.md)。

```bash
boss doctor
boss status
# 可选：执行一次低频只读平台验证
boss status --live
boss doctor --live-probe
```

## doctor 检查项

`hints.next_actions` 只提供可执行的后继命令，保留当前数据目录、平台、浏览器来源和已指定的 CDP 地址。扫码、官方页面操作、条件性重建登录态与风控停止提醒放在 `hints.operator_actions`；TTY 将这些真人指引显示到 stderr，Agent 应转述而不是自动执行。

`quality_baseline` 与 `quality_tool_*` 仅在当前 CLI 从本项目源码运行时检查。普通安装包用户不需要源码仓库或 ruff/pytest/mypy，也不会收到运行仓库相对路径脚本的建议。源码维护者指引会明确应进入的仓库根目录；其余浏览器和认证检查的语义不变。

| 检查项 | 说明 |
|--------|------|
| `python` | Python 版本 >= 3.11 |
| `patchright` | CLI 已安装 |
| `patchright_chromium` | patchright 所需的 Chromium 与 headless shell 修订版已安装（目录需带 `INSTALLATION_COMPLETE` 标记）；按驱动优先级只探测当前平台的缓存根（Windows `%LOCALAPPDATA%\ms-playwright`，macOS `~/Library/Caches/ms-playwright`，Linux `$XDG_CACHE_HOME` 或 `~/.cache`） |
| `windows_uv_tool_path` | Windows 全局 `uv tool` 命令目录是否在 PATH 中 |
| `quality_baseline` | 源码仓库内的 P0 本地质量基线入口是否可用 |
| `quality_tool_ruff` / `quality_tool_pytest` / `quality_tool_mypy` | 本机质量工具可用性；缺失时可通过 `uv run` 或 `uv sync --all-extras` 使用项目环境 |
| `cookie_extract` | 本地浏览器 Cookie 可提取 |
| `credential_file` | 登录态文件是否存在且可读取 |
| `auth_session` | 登录态存在且可解密 |
| `cookie_presence` / `wt2_presence` | Cookie 与核心 Cookie 是否存在 |
| `stoken_presence` / `stoken_freshness` | `__zp_stoken__` 是否生成、是否可能过期 |
| `auth_token_quality` | 核心凭据（wt2 / stoken） |
| `cookie_completeness` | 辅助凭据（wbg / zp_at） |
| `cdp` | Chrome 调试端口可连 |
| `cdp_risk_lock` | 是否记录了 CDP code 37 风控锁（只读本地文件，不连浏览器、不访问网络） |
| `browser_channel` | CDP 兼容通道状态；不得用于规避平台风控 |
| `candidate_search_health` / `candidate_detail_health` | 求职者只读能力前置条件 |
| `recruiter_read_health` | 招聘者只读能力前置条件 |
| `network` | zhipin.com 可访问 |

## 登录问题

### 从常用 Chrome 导入登录态

Windows 上 Chrome 的 Cookie 磁盘加密可能导致提取失败。Chrome 144 起，已经在常用 Chrome 登录的用户，可以走[浏览器授权连接](getting-started.md#复用常用-chrome-的登录态)。

- `CONFIRMATION_REQUIRED` 表示终端未取得本人确认。需要导入时，请使用交互终端并亲自确认。
- `INVALID_PARAM` 且 `details.reason=interactive_terminal_required` 表示调用使用了 `--json` 或缺少 TTY。请在交互终端直接运行并亲自确认。
- `CDP_UNAVAILABLE` 表示连接未建立。检查 Chrome 的调试开关和显式提供的本机 WebSocket 地址。若 Chrome 显示本次连接的授权弹窗，选择「允许」。
- BROWSER_SESSION_NOT_FOUND：保留一个已打开的 BOSS 直聘官网标签页，方便 CLI 确定导入目标。
- AUTH_REQUIRED 或 LOGIN_CREDENTIAL_EXTRACTION_FAILED：在原标签页核对登录和职位列表的加载情况。CLI 会在拿到完整凭据前保留原有本地会话。其中 `details.reason=risk_check_incomplete` 表示业务响应的正文读取失败或在超时前没有读完，风险判定未完成，本次不导入、也不自动重试。
- ACCOUNT_RISK：保持原标签页打开，按官网提示完成验证。锁未解除时先暂停 CLI 在线操作。
- LOCAL_IO_ERROR：本地状态检查或登录态保存发生文件错误（包括配置文件链接到目录外的情形）。确认相关文件可读写后重新执行；不要删除风险锁来绕过。风险锁文件本身无法读取时按锁定状态 fail-closed 报 `ENVIRONMENT_RISK_LOCKED`，需先核对官网账号状态。

### Cookie 提取失败

```bash
# 强制重新扫码登录
boss logout && boss login
```

**auth_session 显示"损坏"**：登录态来自旧机器指纹或文件损坏 → `boss logout && boss login`

**auth_token_quality 各状态含义**：

- `wt2/stoken 均存在`：完整，可正常使用
- `wt2 存在，stoken 缺失`：部分可用，通常是二维码或 Cookie 提取只拿到部分登录态；建议以 Chrome CDP 远程调试端口启动浏览器后运行 `boss login --cdp`，或重新执行 `boss login`
- `wt2 缺失`：无效 → `boss logout && boss login`

### CDP 登录后仍缺少 `__zp_stoken__`

`wt2` 存在只能证明主 Cookie 已提取；`status` 的 `auth_state: partial` 表示本地会话仍缺少 `stoken`。普通 CDP 登录（显式 `login --cdp` 或自动选择 CDP）会在现有身份头采集结束后重读 Cookie，补上等待期间或临时首页启动后才生成的令牌。最终有效的 `__zp_stoken__` Cookie 优先；没有有效 Cookie 时，才使用本次从就绪页面提取且仍对应同一 `wt2` 的值。不会用 `zp_token` 请求头或 `bst` Cookie 替代 `stoken`。

如果最终仍缺少可用的 `stoken`，返回 `LOGIN_CREDENTIAL_EXTRACTION_FAILED`，不显示登录成功、不覆盖旧登录态，也不自动降级扫码。请在原 Chrome 的官方 BOSS 页面手动确认登录与页面状态；确认正常后，按错误中的恢复命令使用原来的 `--data-dir`、`--role` 和 `--cdp-url` 再导入。不要先删除旧凭据或连续重试；遇到安全验证、访问受限或账号异常时停止自动化。

这修复了离线复现的提取时序遗漏，不证明所有招聘者推荐页都会生成该 Cookie。Windows 或真实页面始终没有 `__zp_stoken__` 的情况仍需单独核实；仅有 `zp_token` / `bst` 不能证明它们与 `stoken` 等价。

### 平台识别到自动化（code 36 / `ACCOUNT_RISK`）

停止当前 workflow，保留 run ID 或 checkpoint。处理登录或安全页状态后，再显式恢复；不要切换多种通道反复重试。

如果平台提示账号异常、受限或封禁，这是平台侧对账号的处置，不属于本工具可以修复的错误：停止所有自动化命令（包括反复执行 `boss login`），按 BOSS 直聘官方客服 / 申诉流程处理。账号恢复前不要通过 CDP、patchright、Cookie 提取或更换网络环境尝试绕过；本工具不提供解封或绕过能力。

扫码登录路径遇到风险时，`error.details.login_diagnostic` 可提供本地诊断上下文：

- `origin` / `stage`：页面检查、会话探测或响应监听，以及当时的登录阶段。
- `top_path` / `open_pages`：白名单顶层路径和可读取的当前 context 页数；未知路径只返回占位符，不包含查询参数或片段。
- 响应事件还可能包含 `status`、`resource_type`、`is_navigation_request`、`frame_scope`（`main_frame` / `child_frame` / `other_page` / `unknown`）。

字段只读取已有页面/响应对象的属性，不发额外请求，也不采集正文、Cookie 或 Token。不可用的信息省略或标记未知；这些字段不能证明响应无害、登录成功或风险已解除，原停止与锁存规则不变。此改动不新增保留失败窗口或自动恢复能力。

### v3.0.0：从 Browser Bridge 迁移

Browser Bridge daemon、Chrome 扩展及 `[bridge]` 安装 extra 已移除。`boss doctor` 不再探测旧 daemon，也不再输出扩展检查项。

**升级 CLI 不会停止旧 daemon，也不会卸载浏览器扩展。** 请手动停止旧 daemon（包括其他 Python 环境中仍运行的副本），并在 `chrome://extensions` 中禁用或移除旧扩展；从安装命令中去掉 `[bridge]`，不要重新启动已移除的服务。迁移不要求删除凭据或日常浏览器 profile。

如果需要不读取本地凭据的只读访问，请先在已运行的本机 CDP 浏览器中手动打开并登录 BOSS 直聘，保留该页签，然后显式选择：

```bash
boss --browser-source existing-browser --cdp-url http://localhost:9222 chat
```

该来源只复用已有目标页，不读本地凭据、不新建 context/页面、不导航或启动浏览器；不可用时返回 `BROWSER_SESSION_NOT_FOUND`，不降级。`chat` / `chatmsg` 在 `auto` 下仍走 httpx，其他显式浏览器来源遵循各自策略。CDP 调试端口仅用于本机可信环境，不应暴露到公网。命中平台风控时停止 workflow 并保存 checkpoint，不要切换通道重试。

### 会话中途 Token 过期

```bash
# stoken（核心会话 token）约 24 小时后过期
# 重新登录，或用 Chrome CDP 复用会话；auth_token_quality 会报告该问题
boss logout && boss login
```

## 浏览器 / patchright 问题

### 浏览器内核安装失败（`BROWSER_KERNEL_MISSING`）

内核安装命令必须使用**运行 boss 的同一个解释器**。`uv tool install` / `pipx install`
只把 `boss`、`boss-mcp` 放进 PATH，patchright 留在工具环境里，裸
`patchright install chromium` 会报 `command not found`（Issue #1060）。信封的
`error.recovery_action` 与 `boss doctor` 给出的都是带解释器路径的可执行命令，
直接照抄即可：

```bash
boss doctor                     # 输出可执行的安装命令与所需修订版
# 形如：/path/to/python -m patchright install chromium

# 安装失败时的补充排查
# macOS / Linux：确认对 ~/Library/Caches（macOS）或 ~/.cache（Linux）有写权限
# Windows：以管理员身份运行一次
<同上的解释器> -m pip install --upgrade patchright
<同上的解释器> -m patchright install chromium --with-deps
# 提示缺 headless shell 时再执行
<同上的解释器> -m patchright install chromium-headless-shell
```

Windows 下的安装指引面向 PowerShell。解释器路径含空格或特殊字符时，完整命令形如 `& 'C:\Program Files\Python\python.exe' -m patchright install chromium`；开头的 `&` 是执行该路径所需的调用运算符，照抄时请保留。正在使用 cmd.exe 时，先打开 PowerShell 再执行这类命令。

设置 `PLAYWRIGHT_BROWSERS_PATH` 后，内核安装、运行 CLI、`boss doctor` 与向导预检需要使用同一环境设置；预检只检查这个指定目录。相对路径以 `INIT_CWD`（未设置时为当前目录）为基准，值为 `0` 时使用 patchright 驱动包内的 `.local-browsers`。

向导的「现在登录」与 `boss login` 使用同一认证链：先尝试复用浏览器登录态，必要时再打开扫码浏览器。缺少 patchright 内核时，仍可通过有效的 Cookie 或已有 CDP 登录；只有实际进入扫码降级并报告内核缺失后，向导才展示内核安装指引。

### 真实平台验证前就报 `AUTH_REQUIRED`

**`AUTH_REQUIRED` 不代表 CLI 故障**：它表示当前数据目录没有可用登录态。真实平台
`search`、`detail`、`status --live` 验证必须先执行 `boss login`；登录前只验证 CLI
本地命令、schema、MCP 和 doctor。

### `boss-mcp` 提示缺少 MCP SDK

默认安装 `boss-agent-cli` 不包含可选的 MCP SDK。`boss-mcp` 在 SDK 缺失时会把安装说明写到 stderr 并以 1 退出；stdout 保持为空，宿主可能只显示连接已关闭。用原安装方式补上依赖后重启 MCP：

```bash
pip install "boss-agent-cli[mcp]"
# 使用 uv tool 安装时
uv tool install "boss-agent-cli[mcp]"
# 源码仓库内
uv sync --extra mcp
```

`uv tool install` 每次按给定的依赖组重建工具环境，不保留之前选过的组：已经装过 `crawl` 时要一次列全（`uv tool install "boss-agent-cli[crawl,mcp]"`），否则补上 MCP 的同时采集依赖会被移除。`boss-mcp` 的启动提示和 `CRAWL_UNAVAILABLE` 的恢复指引会按当前环境给出完整写法；`pip install` 是增量安装，不受影响。

也可直接使用 README 的 `uvx --from "boss-agent-cli[mcp]" boss-mcp` 配置。SDK 内部其他依赖缺失或服务器自身异常仍显示其原始错误，请按具体报错排查。

### MCP 工具返回 `CLI_ERROR`

`CLI_ERROR` 是 MCP server 与底层 `boss` CLI 之间的进程层失败，不是平台响应：

- **底层 CLI 没能启动**（`error.message` 以「无法启动底层 boss CLI」开头）：`boss-mcp` 默认使用与自己同一安装的 `boss` 入口（运行 server 的解释器旁边），不依赖 MCP 主机的 `PATH`；只有该入口不存在时才按 `PATH` 查找。出现这条错误说明同安装入口缺失且 `boss` 不在 MCP server 进程的 `PATH` 中，或 `--boss-bin` 路径有误、文件不可执行。此时没有产生任何平台操作（`error.details.outcome_unknown=false`）。把 `boss` 装进 MCP server 所在环境，或用 `boss-mcp --boss-bin /path/to/boss` 指定路径；README 推荐的 `uvx --from boss-agent-cli[mcp] boss-mcp` 会把同一环境的 `boss` 放进 `PATH`。
- **子进程运行后没有输出 JSON 信封**：只读工具没有平台写入（`outcome_unknown=false`），按 `error.message` 排查，升级到最新版本后重新调用；写工具结果未知（`outcome_unknown=true`），先核对平台实际状态，不要直接重试。

`boss-mcp` 常用启动参数：`--data-dir`、`--platform`、`--role`、`--browser-source`、`--boss-bin`、`--transport stdio|sse|http`；完整默认值见 `boss-mcp --help`。

### Windows PATH 与 UTF-8

**Windows 全局 `boss` 命令找不到**：如果 `uv tool update-shell` 超时，可先临时修复：

```powershell
$env:PATH = "$env:USERPROFILE\.local\bin;$env:PATH"
```

永久修复仍建议在网络稳定时重跑 `uv tool update-shell`，或手动把
`C:\Users\<你>\.local\bin` 加入用户 PATH。

**Windows 中文系统跑测试**：默认 GBK 终端可能导致 UnicodeDecodeError。使用：

```powershell
$env:PYTHONUTF8='1'
uv run python scripts/quality_baseline.py
```

### Chromium 启动后白屏

- 用 `boss doctor` 看 `auth_session`：显示「损坏」说明登录态来自旧机器指纹或文件已损坏 → `boss logout && boss login`，或删除 `~/.boss-agent/auth/` 后重新登录
- 检查 `network`——部分地区需要代理：`HTTPS_PROXY=http://...:port boss login`

### CDP 连接被拒绝

```bash
# 确认 CDP 确实在监听
curl http://localhost:9222/json/version

# 输出为空说明 Chrome 启动时没带 --remote-debugging-port
# macOS 用户先完全退出 Chrome（⌘Q，而不是只关窗口）

# 配好 CDP 后，doctor 会按该端点检查通道
boss --cdp-url http://localhost:9222 doctor
```

`--cdp-url` 只接受本机回环地址（`127.0.0.1`、`::1` 或字面量 `localhost`），返回的 WebSocket 也必须与 HTTP 基址同主机、同端口。CLI 与本机 Chrome 应运行在同一台机器；远程 CDP 地址会被拒绝。

### CDP 启动示例

macOS：

```bash
/Applications/Google\ Chrome.app/Contents/MacOS/Google\ Chrome \
  --remote-debugging-port=9222 \
  --user-data-dir=/tmp/boss-chrome
```

Linux：

```bash
google-chrome \
  --remote-debugging-port=9222 \
  --user-data-dir=/tmp/boss-chrome
```

Windows PowerShell：

```powershell
$chromeCandidates = @(
  "$env:ProgramFiles\Google\Chrome\Application\chrome.exe",
  "${env:ProgramFiles(x86)}\Google\Chrome\Application\chrome.exe",
  "$env:LOCALAPPDATA\Google\Chrome\Application\chrome.exe"
)

$chrome = $chromeCandidates | Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $chrome) { throw "Google Chrome executable was not found" }

& $chrome `
  --remote-debugging-port=9222 `
  --remote-allow-origins=* `
  --user-data-dir="$env:LOCALAPPDATA\boss-agent-cdp-profile"
```

启动后在另一个终端使用 CDP 登录：

```bash
boss --cdp-url http://localhost:9222 login --cdp
```

`login --cdp` 会先扫描 CDP Chrome 中所有浏览器 context：若已存在带 BOSS 登录态
（`wt2`）的 context，则直接复用它和既有 zhipin 页签，不导航登录页、不轮询等待；
只在找不到登录态时才打开登录页扫码。页签清理只作用于本次调用新建的页面，
用户已打开的页签不会被关闭。

复用时会在终端打出选中的 context 序号与「账号指纹」（登录态 cookie 值的不可逆
哈希前缀，不泄露 cookie 本身），例如 `context 2/2，账号指纹 c26a7f01`。同时开多个
浏览器窗口/无痕页或多个 profile 各登不同 BOSS 账号时，复用的是「第一个带登录态的
context」；若指纹对应的账号不是你要的，请关闭多余窗口或只保留目标账号的登录态后重试。

复用命中后会在同一页面里用浏览器自身的会话做**一次**只读探测（用户信息接口，不读本地凭据）：
通过则提示「已通过只读验证」，仍须取得完整 `wt2` + `stoken` 才会落盘；服务端已失效则不落盘，自动改走下面的强制重登路径；探测命中
`ACCOUNT_RISK` / `ENVIRONMENT_RISK` 立即停止，不重试、不换通道。页面未就绪或探测本身失败
（网络 / 超时）时按「未验证」继续检查凭据并在 stderr 提示；最终缺少 `stoken` 仍会拒绝保存。

需要跳过复用时（切换账号、或未验证的复用之后命令仍报 `AUTH_REQUIRED`），用
`boss login --cdp --force` 强制重登——它不扫描、不复用任何已登录 context，先清掉**当前 context
内目标平台域**的 cookie（其他站点与其他 context 不动，但这意味着该 Chrome 里的平台账号会被登出），
再打开登录页重新扫码。

## 锁定浏览器通道：`--browser-source`

`--browser-source stored-cookie --cdp-url <地址>` 是 fail-closed 的严格模式：把浏览器通道锁定为你指定的那个 CDP 端点并禁止降级到 headless，不可用时立即返回 `CDP_UNAVAILABLE`。该端点可以是你日常 Chrome 的调试端口，也可以是长期复用的专用调试 profile——**它只保证「锁定通道」，不保证复用你日常浏览器的登录会话**。若你要的是后者，请用 `--browser-source existing-browser`。

> 注：`CDP_UNAVAILABLE` 的 `recovery_action` 依上下文而定，信封里的值是权威值，`boss schema` 里声明的是默认建议。

三类来源对比：

| 来源 | 通道 | 读本地凭据 | 自动探测 9222 | 启动浏览器 | 失败错误码 |
|---|---|---|---|---|---|
| `auto`（默认） | CDP→headless | 是 | 是 | 允许 | NETWORK_ERROR |
| `existing-browser` | 仅已有 CDP | 否 | 是 | 禁止 | BROWSER_SESSION_NOT_FOUND |
| `stored-cookie` | 仅指定 CDP | 是 | 否 | 禁止 | CDP_UNAVAILABLE |

## 搜索 / 接口错误

### `code 36` / `ACCOUNT_RISK`

风控终止了当前 workflow。保留 run ID / checkpoint，处理账号或安全页状态后再显式恢复，不要循环重试。平台提示账号异常、受限或封禁时按官方申诉流程处理；本工具不提供解封或绕过。

### `RATE_LIMITED`

同一时间窗口内请求过多。先停下等一段时间再重试，不要立刻连续重跑。默认请求间隔已是 30–60 秒，`boss doctor` 在下限低于 30 秒时给出 warn；仍被限流时把间隔调到默认值以上：

```bash
boss --delay 60-120 search "python"
# 或全局配置（数组写法 "[60, 120]" 等价）
boss config set request_delay 60,120
```

不要把间隔调到 30 秒以下：实测 15 秒间隔连续第 3 次 `search` 就命中 code 37，见 [平台风险边界](platform-risk.md) 的「请求节奏的实测边界」。

### `JOB_NOT_FOUND`

- 先到 BOSS 官网确认职位是否已下架
- 有 `encrypt_job_id` 时直接传 `--job-id`，跳过损坏的详情缓存

### 查询有效但搜索结果为空

- 先跑 `boss doctor`——认证问题常常表现为零结果
- 加 `--log-level debug`，在 stderr 看实际发出的请求

### CDP 模式下一直报 code 37（`ENVIRONMENT_RISK` / `ENVIRONMENT_RISK_LOCKED`）

现象：配了 `--cdp-url`（或 `--browser-source existing-browser` / `stored-cookie`）后，CLI 的每个浏览器请求都返回
code 37「访问环境存在异常」，但在同一个 Chrome 里手动浏览 BOSS 直聘一切正常。

原因：Chrome 里的 `__zp_stoken__` 由 BOSS 前端页面的安全脚本维护。旧版本在 CDP 模式下，`job_card` 等读取会先用
httpx 带着从 Chrome 拷出来的 Cookie，把 `__zp_stoken__` 当查询参数发出去，同时浏览器通道也在发请求。同一个 stoken
从两种不同的客户端环境并发出现，平台会把它标成异常；之后用这个 stoken 的请求一律 code 37。手动浏览之所以正常，是因为
页面会重新跑安全校验、换出新的 stoken，而 CLI 自己没有这一步。

现在的行为：

- CDP / 显式浏览器来源下，所有平台读写都只走浏览器通道（页面内 `fetch`，用 Chrome 自己的 Cookie），不再用 httpx
  带着浏览器登录态访问平台；没有浏览器实现的操作（如招聘者附件下载）直接返回 `NOT_SUPPORTED`。
- CDP 模式下详情请求不并发（福利 / 活跃度补详情都改为串行），并按 `CrawlBudget` 间隔。
- 浏览器请求一旦拿到环境类 code 37，会在数据目录写 `cdp_risk_lock.json`，里面只有当前 `__zp_stoken__` 的 SHA-256
  摘要和时间戳，不存原值。该摘要仅用于诊断，不参与自动解锁；之后每次 CDP 浏览器请求前，CLI 只读检查本地锁（不连接浏览器、不比较摘要）：
  - 只要本地锁仍存在（不论摘要是否变化或无法读取）：本地拒绝，返回 `ENVIRONMENT_RISK_LOCKED`（`recoverable=false`），请求不会发出；
  - 用户显式执行 `boss clean --risk-lock` 清除本地锁后，才允许后续请求。
- 锁也覆盖招聘者聊天页动作（`hr reply`、`hr request-resume`、`hr resume --exchange` 这类由页面代发请求的操作）：动作前经
  只读检查本地锁（不建立 CDP 连接、不读取 cookie）；动作期间页面自己发出的 `/wapi/` 请求如果返回 code 37，
  同样记锁并返回 `ENVIRONMENT_RISK`（code 36 返回 `ACCOUNT_RISK`），`error.details.page_risk` 标明是哪个接口。
  `hr chat` 读取聊天页已加载列表只读页面内存、不发请求，不受锁限制（列表接口本身仍受锁限制）。
- `boss login`（`--cdp`、常用 Chrome 导入、cURL 导入或自动探测链路）只要本地锁存在就立即停止，不打开登录页、不做在线探测，返回
  `ENVIRONMENT_RISK_LOCKED`；登录过程中的账号/环境风控也会记锁。`--ignore-risk-lock` 仅为历史兼容参数，不能绕过本地锁。

解除步骤：

1. 在这个 CDP Chrome 里手动打开一个 BOSS 直聘职位列表页（如 `https://www.zhipin.com/web/geek/jobs`），确认能正常加载；
2. 确认目标业务页已经恢复（仅主页可访问不代表目标页已恢复）；`boss doctor` / `boss status` 可离线查看本地锁状态（`cdp_risk_lock`）；
3. 确认风险已解除后，由用户明确执行 `boss clean --risk-lock` 解除本地阻断，再显式恢复原任务；令牌或摘要变化不会自动解锁，
   本地清锁也不解除服务器风险；若再次命中风险立即停止并重新锁存。Agent 不要自行清锁。

## 错误码与自动修复

每个错误信封都带 `code`、`recoverable`、`recovery_action`，Agent 可程序化恢复。

> **Breaking change（code 37 按语境分类）：** 此前所有 code 37 都发 `TOKEN_REFRESH_FAILED`（`recoverable=true`，恢复动作 `boss login`）。
> 现在只有文案明确指向 token/stoken 过期的 code 37 保持该行为；环境风险文案及语义不明确的 code 37 一律发 `ENVIRONMENT_RISK`
> （`recoverable=false`），且不会刷新、重试或提示重新登录。按错误码分支的 Agent 应新增 `ENVIRONMENT_RISK` 终止分支：
> 绝不对其自动登录、刷新 Token 或重试，先停止自动化访问，保留当前专用 profile，在官方页面确认后再由用户手动发起。

| 错误码 | 含义 | Agent 自动修复 |
|--------|------|---------------|
| `AUTH_REQUIRED` | 未登录 | `boss login` |
| `AUTH_EXPIRED` | 登录过期 | `boss login` |
| `BROWSER_SESSION_NOT_FOUND` | 已选择现有浏览器来源，但 CDP 会话或已打开的目标页面不可用 | 运行 `boss doctor`；在目标本机 CDP 浏览器中手动打开并登录 BOSS 直聘，确认端点可连接后重试 |
| `RATE_LIMITED` | 频率过高 | 等待后重试 |
| `TOKEN_REFRESH_FAILED` | Token 刷新失败 | `boss login` |
| `ENVIRONMENT_RISK` | 访问环境存在异常 | 停止自动化访问；保留当前专用 profile，在官方页面确认并降低访问频率 |
| `ENVIRONMENT_RISK_LOCKED` | 本地环境风险锁尚未由用户显式解除，本次请求未发送 | 停止自动化；由用户在原会话的官方目标业务页确认风险已解除后执行 `boss clean --risk-lock`，再显式恢复任务；令牌变化不会自动解锁（见上文） |
| `EGRESS_CONTRADICTION` | 配置 `BOSS_EGRESS_PROBE_URL` 后探测到出口地区与客户端声明的语言/时区矛盾，采集在发起任何平台请求前停止 | 不要原样重试：保持声明的语言/时区不变，换回与之一致的出口；不需要该检查时撤销 `BOSS_EGRESS_PROBE_URL`。程序不会自动改写语言或时区，`error.details.egress` 给出矛盾项 |
| `ACCOUNT_RISK` | 风控拦截 | 停止当前 workflow，保留 run ID/checkpoint；处理登录或安全页后再显式恢复 |
| `COMPLIANCE_BLOCKED` | 历史版本模式策略阻断 | 升级当前版本后重试；当前版本不主动产生此错误 |
| `WIZARD_INPUT_REQUIRED` | headless workflow 缺少 role/platform/goal/inputs | 按 `boss schema` catalog 补齐 `--input-json` |
| `WORKFLOW_TIMEOUT` | workflow 超过显式 timeout | 保留 `run_id`，调整 timeout 后执行 `boss wizard --resume <run_id>` |
| `WORKFLOW_PLAN_MISMATCH` | 现有 `run_id` 与请求 plan 不一致 | 使用原 plan 恢复，或不传 `run_id` 创建新任务 |
| `WORKFLOW_BUSY` | 同一 `run_id` 正在由另一次调用执行（另一个终端、Agent 或 MCP 调用）；本次调用没有执行任何步骤，也没有改动 checkpoint | 用 `boss wizard --status <run_id>` 查看进度，等当前执行结束后再 `--resume`；不要并发恢复同一个 `run_id` |
| `WORKFLOW_NOT_FOUND` | 本地 workflow 任务不存在或 `run_id` 有误（`boss wizard --status` / `--stop` / `--resume`） | 执行 `boss wizard` 新建任务，或先用 `boss wizard --status <run_id>` 核对 ID |
| `WORKFLOW_ALREADY_FINISHED` | 对已完成（completed）的 workflow 请求停止；任务存在且没有修改状态 | 用 `boss wizard --status <run_id>` 查看结果与最终状态，需要时新建 workflow |
| `CRAWL_BUSY` | 同一采集任务正由另一次调用执行；本次调用未发出请求，也未修改采集断点 | 用返回的同一数据目录的 `boss crawl status <run_id>` 查看进度，等当前执行结束后再恢复；不要并发恢复同一任务；`status` / `results` / `stop` 仍可用 |
| `CRAWL_PROFILE_BUSY` | 同一数据目录的采集配置目录正被另一个运行中的采集 Chrome 使用（`SingletonLock` 里的 pid 仍存活）；本次调用未发出请求，也没有删除锁文件 | 用 `boss crawl status <run_id>` 查看正在运行的采集，等它结束后再启动或恢复；不要并发使用同一数据目录的采集浏览器，也不要删除 `SingletonLock` |
| `CRAWL_RUN_NOT_FOUND` | 本地采集任务不存在或 `run_id` 有误（`boss crawl status` / `resume` / `results` 等） | 执行 `boss crawl start <query>` 新建任务，或用真实 `run_id` 执行 `boss crawl status <run_id>` 核对 |
| `CRAWL_RUN_FINISHED` | 对已结束（completed / failed / stopped / risk_stopped）的采集任务请求停止；本次没有修改任务状态 | 用 `boss crawl status <run_id>` 查看最终状态、`boss crawl results <run_id>` 读取已采集结果；需要重新采集时新建任务 |
| `CONTACT_NOT_FOUND` | 沟通列表里没有这个联系人：`security_id` 可能已轮换，或对方已不在列表 | 先 `boss chat` 查看会话；已知 uid 时改用 uid 重试 |
| `SAVED_SEARCH_NOT_FOUND` | 本地预设或 watch 不存在：`boss search --preset` / `boss watch run` 引用了没保存过的名字 | `boss preset list` / `boss watch list` 查看已有条目，需要时用 `boss preset add` / `boss watch add` 重建 |
| `SHORTLIST_ENTRY_NOT_FOUND` | 候选池里没有这个职位（`security_id` / `job_id` 组合），`boss shortlist annotate` 没有可标注的记录 | 先 `boss shortlist add <security_id> <job_id>` 加入候选池，或 `boss shortlist list` 核对已有条目 |
| `RESUME_FILE_INVALID` | 本地简历文件损坏或字段类型不正确，`boss resume show` / `edit` / `export` / `clone` / `diff` 读不出来（`boss resume list` 会把这些文件列在 `hints.corrupt`） | 修正 `resumes/` 下对应的 `.json` 后重试，或 `boss resume delete <name>` 后重新创建；文件只在本机 |
| `JOB_NOT_FOUND` | 职位不存在或已下架 | 用 `boss search <关键词>` 重新搜索，或 `boss recommend` 查看推荐职位 |
| `INVALID_PARAM` | 参数错误 | 修正参数 |
| `CONFIG_INVALID` | 本地配置文件（`config.json` / AI 配置）损坏或取值类型、枚举非法：命令在发起平台请求前停止，同一条命令重跑会复现 | 按信封的 `recovery_action` 用 `boss config reset <项>` / `boss ai config` / `boss ai local configure` 修正后再重试；修复前不要让 Agent 原样重跑 |
| `ALREADY_GREETED` | 已打过招呼 | 跳过 |
| `CONFIRMATION_REQUIRED` | 未确认操作目标与内容 | 先用 `hr greet --dry-run`、`hr accept-resume <friend_id> --message-id <mid> --dry-run`、`hr collect --geek-id <id> --security-id <id> --dry-run` 或 `hr location <friend_id> --dry-run` 预览；操作者明确批准后才加 `--yes`，Agent 不可自行补确认 |
| `RESUME_ACCEPT_RESULT_UNKNOWN` | 同意附件简历请求的结果未确认 | 保留 `accepted=null`，在官方页面核对请求状态；禁止自动重试同意操作 |
| `ACTION_UNCONFIRMED` | 写请求已发出，但响应中断、不是 JSON 或页面动作未确认，结果可能已生效（也包括执行进程在结果确认前被终止，`--resume` 结算出的同码失败） | 禁止自动重发：求职者用 `boss chat` 核对招呼、`boss me --section deliver` 核对投递；招聘者用 `boss hr chatmsg <friend_id>` 核对。信封带 `replay_safe: false` 与 `outcome_unknown: true`，后继命令保留本次数据目录；招聘者页面动作还可能带页面日志、WS 统计（`ws_evidence`，含 `ws_send_without_text`：有发送帧但读不出文本的条数）与历史回读证据（`history_checked` / `history_matched_count` / `history_attempts` / `history_new_count` / `history_self_count` / `history_recipient_count`） |
| `MESSAGE_NOT_SENT` | 聊天页面在调用 `sendText()` 前就确定前置条件不满足（例如会话切换或编辑器仍在加载），本次没有发出消息 | 修复聊天页面状态后可安全重试；信封带 `send_attempted: false`、`request_sent: false`、`outcome_unknown: false`、`replay_safe: true`，无需先核对平台记录 |
| `EXCHANGE_NOT_AVAILABLE` | 换电话/换微信按钮还没解锁（你还没在这个会话里发过消息），本次未发出任何请求 | 先回复候选人（`boss hr reply <friend_id> <消息>` 或 `boss hr request-resume <friend_id>`），再重新交换；`error.details` 里有命中的禁用信号 |
| `GREET_RESULT_UNKNOWN` | 已预约发送，但结果未确认 | 用 `boss hr chat --job-id <id>` 核对会话，禁止自动重发；本地保留预约，必要时在官方页面处理 |
| `LOCATION_ALREADY_SENT` | 同一候选人会话已发送过工作地点卡片，本地记录阻止重复发送 | 用 `boss hr chatmsg <friend_id>` 核对地点卡；不要删除本地记录来重发 |
| `LOCATION_RESULT_UNKNOWN` | 工作地点发送结果未确认 | 保留本地预约，用 `boss hr chatmsg <friend_id>` 核对是否已发出；禁止自动重发 |
| `LOCAL_STATE_WRITE_FAILED` | 本地状态保存失败，平台动作结果需结合 `error.details` 判断：可能已确认成功、已证明未发出或平台明确拒绝，也可能结果未知 | 按 `error.details` 区分：`sent` / `applied` / `greeted` 为 `true` 时平台已确认成功，不要重发，确认磁盘空间与缓存目录权限后跟进；`request_sent` 为 `false` 时请求未发出或平台明确拒绝，按 `recovery_action` 的定向 `clean` 清理本地预约后再决定；`outcome_unknown=true` 或无法证明结果时先在官方页面核对，不要自动重发。`replay_safe` 始终为 `false` |
| `LOCAL_IO_ERROR` | 本地文件读写失败（导出路径、`config.json`、缓存等） | 不要自动重试：确认目标路径是可写目录（而不是同名的已有文件）、权限与磁盘空间正常后再执行 |
| `MODEL_REGISTRY_INVALID` | 本地模型登记表 `models/registry.json` 损坏（写一半被中断、手工编辑写坏） | 修正或删除该文件后重试；删除只会丢失已导入模型的登记，模型文件仍在磁盘上，重新执行 `boss ai local import` 即可重建 |
| `AUTOMATION_BUSY` | 招聘自动化控制锁 `automation/.control-lock.sqlite3` 正被另一条 boss 命令占用（熔断、恢复或写状态时 `database is locked`），本次控制更新没有生效 | 等待占用锁的 boss 命令结束后重试；锁文件本身完好，不需要删除。`agent stats` 可先查看当前状态。这不是缓存库 `cache/boss_agent.db` 的问题 |
| `AUTOMATION_RUN_BUSY` | 招聘自动化正在同一数据目录中由另一进程执行（`automation/.run-lock.sqlite3` 被执行周期持有），本次调用没有发出任何请求 | 等待另一个 `boss agent run` 结束后重试；`agent stats` 可先查看当前状态。不要并发运行同一数据目录 |
| `AUTOMATION_STATE_INVALID` | 招聘自动化状态 `automation/state.json` 损坏或字段类型不对，或队列文件 `pending-actions.jsonl` / `human-review-queue.jsonl` 里有记录的 `confidence`、`action` 读不出来，`boss agent run` / `stats` / `pending` / `review` 无法继续（`stop.json` 损坏时按已熔断处理） | 按 `error.message` 指出的文件与字段修正后重试；删除 `state.json` 会丢失自动化去重与历史进度，建议先备份 |
| `SAVED_SEARCH_INVALID` | 本地预设 / watch 的参数损坏（`saved_searches.params` 不是 JSON 对象），`boss search --preset`、`boss watch run` 无法执行 | 执行 `boss preset remove <名称>`（watch 用 `boss watch remove`）后重新添加；参数只存在本地缓存，删除不影响平台数据 |
| `CACHE_RECORD_INVALID` | 本地 crawl / workflow 任务记录损坏（`crawl_runs`、`crawl_jobs`、`workflow_runs`、`workflow_steps` 的 JSON 列读不出来），断点无法恢复 | 重新创建任务（crawl 用 `boss crawl start`，workflow 用 `boss wizard --input-json`）；记录只存在本地缓存，已导出的文件不会自动删除，`boss wizard` 的任务列表会跳过坏记录并点名 |
| `CACHE_DATABASE_INVALID` | 本地缓存库 `cache/boss_agent.db` 损坏或被别的文件占位（`file is not a database`），几乎所有读写本地状态的命令都受影响 | 先备份该文件，再删除后重试，命令会自动重建空库；库里的候选池、预设、watch 历史与任务断点会一起作废，平台数据不受影响。并发锁等可重试错误不会报这个码 |
| `CACHE_BUSY` | 本地缓存库 `cache/boss_agent.db` 正被其他连接写入（`database is locked`），SQLite busy timeout 内拿不到写锁 | 等待占用缓存的 boss 命令或程序结束写入后重试；库文件本身完好，不需要删除，平台数据不受影响。持续出现时检查是否有残留的 boss 后台任务 |
| `ALREADY_APPLIED` | 已发起过投递 / 立即沟通 | 跳过；用 `boss me --section deliver` 查看投递记录，或用 `boss chat` 跟进 |
| `GREET_LIMIT` | 今日次数用完 | 告知用户 |
| `LOCAL_GREET_LIMIT` | 已达到本地每日打招呼上限（本地配置 `daily_greet_limit`，按本地时区日历日统计今日成功招呼），请求未发出 | 明日再试（按本地日历日），或提高配置 `daily_greet_limit`（如 `boss config set daily_greet_limit 20`；0 表示不限制）；`error.details` 含 `limit` / `used` / `outcome_unknown: false` / `request_sent: false`，`batch-greet` 超出额度的候选在 `skipped`；向导 `greet` goal 会在发送前停止并保存失败检查点 |
| `NETWORK_ERROR` | 网络错误 | 重试 |
| `UNKNOWN` | 平台返回了未识别的错误（无法按登录过期 / 限流 / 风控归类），写操作的响应无法证明动作没有发生 | 不自动重试：先在官方页面核对本次操作是否生效，用 `boss doctor` 检查登录态与网络，确认后再执行一次；仍失败请附上命令与 `error.message` 提交 issue。信封始终带 `replay_safe: false`；浏览器通道对写请求拿到非 JSON 响应时会直接归为 `ACTION_UNCONFIRMED` |
| `INTERNAL_ERROR` | CLI 内部错误或平台返回了未预期的数据结构 | 不要重试；升级到最新版本，仍出现时附上命令与 error.message 提交 issue |
| `AI_NOT_CONFIGURED` | AI 未配置 | `boss ai config` |
| `AI_API_ERROR` | AI 服务调用失败 | 检查网络连接和密钥配置，重试 |
| `AI_TIMEOUT` | AI 服务超过本地超时上限（默认 60 秒）未响应，请求未完成；不是网络不通，原样重试会再次等到同一上限 | `boss ai config --timeout-seconds <更大的值>` 调大等待上限，或调小 `--max-tokens`、换更快的模型后重试 |
| `AI_PARSE_ERROR` | AI 返回结果解析失败 | 重试（模型输出不稳定时可能发生） |
| `PLATFORM_NOT_SUPPORTED` | 当前平台不支持该角色或子命令 | 切换到支持的平台 |
| `BROWSER_KERNEL_MISSING` | patchright 浏览器内核缺失或版本不匹配（含非登录命令：`search` / `detail` / `greet` / `chat` / `me` / `wizard` 等启动浏览器时，以及 `resume export --format pdf`） | `<运行 boss 的解释器> -m patchright install chromium`（信封 `recovery_action` 给出完整命令）；缺 headless shell 时运行同一解释器的 `-m patchright install chromium-headless-shell`。这是确定性失败，重试不会成功 |
| `BROWSER_START_FAILED` | 本地浏览器或系统依赖启动失败（非内核缺失，例如缺少 `libnss3.so` 等共享库、无执行权限或启动器立即退出），命令在发出任何平台请求前就失败 | 不要自动重试：先运行 `boss doctor` 检查浏览器内核与系统依赖，按 `error.details.cause` 修复（如安装缺失共享库或修正权限）后，再手动重新执行原命令 |

## Windows smoke checklist

```powershell
boss --version
boss doctor
boss status
boss login
boss status --live
boss search "Python" --page 1
boss detail <security_id>
```

未登录时 `boss status` 返回 `AUTH_REQUIRED` 属于预期；不要把未登录状态计为真实平台功能失败。

## 术语表

| 术语 | 含义 |
|------|------|
| `stoken` | 会话 token——BOSS 接口的核心认证凭据 |
| `wt2` | 长期有效的 bearer token，与 stoken 配对使用 |
| `wbg` / `zp_at` | wapi 接口使用的辅助 cookie |
| `security_id` | 搜索返回的职位级不透明 ID；`detail` 与本地组织类命令使用 |
| `encrypt_job_id` | httpx 快速通道（跳过浏览器）使用的另一种职位 ID |
| `CDP` | Chrome DevTools Protocol——登录兼容机制，不是风控绕过手段 |
| `wapi` | BOSS 直聘内部 JSON 接口（`www.zhipin.com/wapi/...`） |

这些术语会原样出现在 JSON 响应和错误信息里——刻意不翻译，以与 BOSS 自身的命名保持一致。
