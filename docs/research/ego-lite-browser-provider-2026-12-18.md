# ego lite 浏览器 provider 评估

> 日期：2026-12-18；2026-12-26 在 v4.2.19 基线上复核。本文记录评估与后续显式 opt-in
> 设计，不代表运行时已经接入 ego lite。本文评估的对象是 `boss` CLI 运行时浏览器通道；
> 维护者 / Agent 在交互式场景使用 ego lite 的日常边界见
> [ego-browser 使用边界](../maintainer/ego-browser-usage.md)，两者不冲突。

## 结论

本版本不修改浏览器运行时。`auto` 仍是 `CDP → headless`，唯一公开的
`--browser-source` 取值仍为 `auto`、`existing-browser`、`stored-cookie` 和
`httpx-only`。本轮没有新增命令、选项、错误码或 MCP 参数。

ego lite 的 TaskSpace 不是 Playwright CDP，CLI 也没有提供与现有
`BrowserSession.request()` 等价、已核实的 Python 传输协议。把 ego lite 插入
默认链，或者先放一个永远不可用的检测占位 provider，都会改变公开默认行为，
却不具备可验证的账号同源、写请求结果边界和风险停止保证，因此不实施。

## 已核对的能力

本机 `ego-browser skill` 输出显示 ego lite `v2.3.1` 提供（2026-12-26 复核：本机
ego-browser `0.6.5.39`，usage guide 仍为 `v2.3.1`，能力描述未过期）：

- `ego-browser nodejs` 的 TaskSpace / Page API；
- `page.goto()`、`page.evaluate()`、`page.fetch()` 与 `page.cdp()`；
- 页面标签、用户控制权、等待和 `task.finish()` 生命周期；
- 明确提示“这不是 Playwright”，不能假设 locator、context 或 Playwright
  CDP 语义存在。

这些能力足以描述未来 transport，但没有证明以下运行时契约：

- 稳定、可版本化地检测 API 与错误形状；
- 在发出任何业务请求前确认 ego 浏览器与本地登录态属于同一账号；
- Node 子进程或 TaskSpace 在写请求期间退出时，能否证明请求是否已发出；
- 安全页、验证码、账号风险与限流响应如何与现有错误分类一一对应；
- 并发请求、checkpoint 和 stop 如何与 TaskSpace 生命周期保持一致。

## 未采用的方案

### 插入 `auto`

未采用。`auto = CDP → headless` 是公开契约，现有 schema、帮助、策略门禁和
调用方恢复动作都以它为前提。未验证的 ego 传输会改变默认运行路径。

### 将 TaskSpace 当作 CDP

未采用。ego lite 的 TaskSpace / Page API 不是 Playwright CDP；
`existing-browser` 的“只复用已有 CDP 目标页”契约不能由它替代。

### 提交 detect-only provider

未采用。一个默认先尝试、但永远返回 unavailable 的 provider 不提供真实能力，
却会改变通道尝试顺序、诊断文案和测试预期，属于无收益的公共行为漂移。

## 未来显式 opt-in 设计

若后续取得可重复验证的接口，应把 ego lite 作为独立 transport 显式启用，
而不是复用 `existing-browser` 或直接替换 `auto` 的默认链。

建议新增独立的 transport 选项，例如 `--browser-transport ego-lite`；登录态来源
仍由现有 `--browser-source` 表达。未显式选择时，运行时保持 `CDP → headless`。
该选项必须先同步 schema、CLI / MCP 帮助、双语文档和测试。

### 启动与账号同源

1. 只通过有版本上限和超时上限的本地子进程调用 ego lite，第一次调用先读取
   `ego-browser skill` 或等价能力声明，不猜测版本差异。
2. 为一个 CLI 会话创建唯一命名的 TaskSpace，只操作 CLI 自有页面；不得接管或
   关闭用户页面。
3. 在发送业务请求前读取 ego 浏览器中的 `wt2`，只在内存中计算 SHA-256，并与
   本地凭据的摘要比较。无法读取、摘要不一致或账号不明时必须 fail-closed，
   不得静默使用另一个账号的会话。
4. 请求载荷通过 stdin 传递，不放进进程参数；日志、错误和测试证据不得包含
   cookie、token、`security_id` 或原始页面正文。

### 请求与风险

1. transport 只返回页面 `fetch` 的结构化结果。请求预算、节流、本地风险锁、
   平台响应码分类、安全页识别和脱敏仍由现有客户端层负责。
2. 业务请求复用现有响应标记语义：HTTP 403、非 JSON 安全页和平台风险码必须
   停止当前 workflow。`ACCOUNT_RISK`、`ENVIRONMENT_RISK` 和
   `ENVIRONMENT_RISK_LOCKED` 不得因换 transport 而重试。`RATE_LIMITED` 是独立
   响应，只有声明可重放的读取可在冷却后恢复；派发后的写请求结果未确认时
   收口为 `ACTION_UNCONFIRMED`，不得自动重放或切换 transport 再发。
3. 每次请求最多一次派发。transport 或子进程在派发后失败时，写请求按
   `ACTION_UNCONFIRMED` 收口，读请求可保留现有的可重放判断；不得自动切回 CDP
   或 headless 再发一次。
4. 验证码、安全校验和账号限制只交给用户在官方页面处理。adapter 不模拟验证码、
   不刷新风控页、不以更换 transport 作为恢复动作。
5. 命中风险后保留当前 workflow / checkpoint 和可供用户核对的页面；
   不在错误路径自动 `task.finish()` 掩盖现场。

### 有限运行与生命周期

- 子进程、单次请求、TaskSpace 启动和页面等待都必须有明确超时；失败后不自动
  重启或无限重试。
- `stop` 必须同时覆盖 Python 等待、Node 子进程和 TaskSpace 清理。
- 成功完成且没有风险时，只结束 CLI 自己创建的 TaskSpace 和页面。
- 结果不确定的写请求必须先由用户核对平台记录，不能通过重新执行 adapter 的
  “清理后重试”来猜测结果。

## 启用前验收

在公开新 transport 前至少需要：

- 固定并记录已验证的 ego lite 版本与能力探测方式；
- 用 fake ego runtime 覆盖成功、不可用、账号不一致、风险页、403 / 429、
  非 JSON、子进程超时和派发后退出；
- 证明 `existing-browser` 仍只走 CDP，`auto` 的既有测试不变；
- 在获得明确授权的真实账号上做一次受控烟测，并记录 date、version、命令类别
  和脱敏结果；
- 同步 schema、CLI / MCP 帮助、中英文文档、错误码与恢复动作。

## 当前状态

- 运行时接入：未完成。
- 默认链：保持 `auto = CDP → headless`。
- `existing-browser`：保持仅 CDP、无凭据读取、无浏览器启动、无降级。
- schema / help / MCP 取值域：未改变。
- 真实 BOSS 账号验证：未执行。
- 2026-12-26 复核（v4.2.19）：上述各项均未变化，`POLICIES` 仍无 `ego-lite` 取值，
  `--browser-source` choices 仍为 `auto` / `existing-browser` / `stored-cookie` / `httpx-only`。
