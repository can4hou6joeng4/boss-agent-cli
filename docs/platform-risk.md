# 平台风险边界

boss-agent-cli 保留 `assisted|research` 配置兼容性，两种模式均可调用全部已实现能力。项目不控制平台规则、账号风控、接口变更或第三方浏览器环境；开放能力不取消运行预算、checkpoint、停止、脱敏和数据保管要求。

## 0. 开放能力与运行控制

候选者写操作、批量触达、招聘者候选人数据和浏览器采集均可进入各自业务层。调用方必须：

- 使用显式输入、数量、timeout、retry 和 stop 条件；
- 保存并复用 workflow/crawl `run_id`，不得通过扫描“最新任务”隐式恢复；
- 对 Cookie、Token、`security_id`、联系方式、简历和聊天数据持续脱敏；
- 遇到 `ACCOUNT_RISK`、安全页或预算耗尽时 checkpoint 并停止，不无界换通道重试。

平台未实现的能力返回 `NOT_SUPPORTED`，不得为了完成 workflow 伪造成功。`COMPLIANCE_BLOCKED` 只作为历史错误码保留，当前执行路径不主动产生。

## 0.1 历史模式兼容

```bash
boss config set operating_mode research
boss schema --format native
```

两种模式共享以下运行约束：

- 抓取页数、详情请求、重试和运行时间必须有默认上限；不得以 `0` 隐式表达无限运行。
- 命中风险页或风险码时先保存 checkpoint；继续需要新的用户动作。
- **专用 profile 通道**（crawl、research、`boss login --cdp` 的新登录）：必须使用独立 profile，不得关闭或污染用户日常 profile 与原有标签页。
- **现有浏览器只读通道**（显式选择 `--browser-source existing-browser` 的已有 CDP 浏览器）：只复用已打开的目标站点页面，不导航、关闭、写入、读取或注入本地凭据、新建 context/页面或启动浏览器；通道不可用时返回 `BROWSER_SESSION_NOT_FOUND`，不得降级到 headless、临时 profile 或登录流程。复用登录会话不等于授权发送消息、打招呼或投递。
- 两类通道都必须遵守本页其余约束。profile 隔离要求的放宽不构成对第 4 节可见浏览器、RPA 或指纹浏览器约束的豁免。
- `--browser-source httpx-only` 是第三类：它不打开任何浏览器，只读全部走 httpx，需要页面的能力返回 `BROWSER_DISABLED`；它的线上稳定性尚未证实，见 4.2。
- Cookie、Token、`__zp_stoken__`、`security_id` 和真实个人信息不得进入日志、错误、导出、fixture 或公开 PR 证据。
- vendored hook 必须记录上游 repository、commit、license 和内容 hash，并提供逐项开关。
- 输出数据必须有本地清理和 retention 机制；不得默认全量导入 shortlist 或其他工作流。

## 1. 平台接口可能变化

项目依赖 BOSS 直聘等招聘平台的网页、接口、Cookie、登录态和响应结构。平台可能随时调整字段、风控、接口路径或页面行为。

当出现以下现象时，优先按平台漂移处理：

- 之前正常的只读命令突然返回 `NETWORK_ERROR`、`INTERNAL_ERROR`、`AUTH_EXPIRED`、`TOKEN_REFRESH_FAILED` 或结构异常。
- `search` 有结果但 `detail` 失败。
- `boss schema --format native` 正常，但 live 命令失败。
- 同一命令在 mock 测试中通过，在真实账号中失败。

## 2. 登录和 Cookie 边界

登录链路会使用 Cookie 提取、CDP 或浏览器扫码兜底。项目只在本地读取和保存登录态，不要求用户把 Cookie、Token、手机号、微信号、姓名、公司信息或 `security_id` 提交到仓库。任何 adapter 都不得把登录兼容能力升级为风控重试通道，并必须遵守本页 0.1 节约束。

`chat` / `chatmsg` 在默认 `auto` 来源下保留 httpx 路径，本地没有凭据则返回 `AUTH_REQUIRED` + `boss login`。只有显式选择 `--browser-source existing-browser` 才会通过 CDP 复用已有目标页，不读取或导出 CLI 保存的 Cookie。CDP 可连接不等于已验证目标页面登录，平台返回的未登录响应仍按平台错误解析；CDP 会话或已有目标页不可用时返回 `BROWSER_SESSION_NOT_FOUND` + `boss doctor`，不会启动 headless 或登录流程。`stored-cookie` 只连接显式 `--cdp-url`，不自动探测或降级。浏览器通道不继承 httpx 的 stoken 刷新和限流重试语义。

`boss login --existing-chrome` 要求用户明确指定本机 Chrome 地址并在连接前于终端确认。CLI 只在唯一的 BOSS 官网标签页等待由页面发出的认证请求成功，随后加密保存凭据；需要读取正文才能判定风险或限流的业务响应（含 HTTP 200）未读完或读取失败时不会提交会话，风险判定未完成则保留旧登录态且不自动重试；驱动退出期间才确认的风险同样会落锁，后续明确未登录的认证响应会撤销先前的成功。已有风险锁会在连接前阻止导入；风险锁文件无法读取或内容损坏时按锁定状态 fail-closed（`ENVIRONMENT_RISK_LOCKED`），不要删除风险锁来绕过。本地状态检查中的文件错误返回 `LOCAL_IO_ERROR`（配置文件链接到目录外也一样），不改写成连接失败；驱动 / 连接异常仍按浏览器故障分类。出现账号或环境风险时立即停止并沿用本地风险锁，用户原有的 Chrome 窗口和标签页保持打开。 `--keep-open-on-risk` 仅用于 CLI 自建的扫码窗口。

Browser Bridge daemon 与扩展已在 v3.0.0 移除；升级 CLI 不会停止旧 daemon 或卸载旧扩展，需由用户手动清理。CDP 调试端口仅用于本机可信环境，不应暴露到公网；在官方页面手动完成登录，不得把迁移到 CDP 当成风控绕过路径。

`boss status` 默认只检查本地加密凭据和分层健康状态，不请求真实平台；需要确认在线只读接口是否可用时，必须显式运行 `boss status --live` 或 `boss doctor --live-probe`。命中风控时停止当前 workflow 并保留 checkpoint。`wt2` 存在但 `__zp_stoken__` 缺失时属于部分登录态，通常需要通过真实页面 JS 生成；可在用户主动操作下以 Chrome CDP 远程调试端口启动浏览器后运行 `boss login --cdp`，但不得把 CDP 当成风控绕过通道。

提交 Issue 前必须脱敏：

```json
{
	"security_id": "<redacted>",
	"cookie": "<redacted>",
	"token": "<redacted>"
}
```

## 3. 请求频率和账号责任

默认请求间隔由 `--delay` 控制。采集、写操作和批量触达必须使用有限预算、显式用户输入与停止条件；不得把模式配置解释为取消账号、数据和运行责任。

BOSS 职位列表请求还共享 SQLite 中的持久预算：普通 `boss search` 与 crawler
跨 CLI 进程串行预留 5–10 秒请求窗口。搜索缓存命中不会占用请求窗口；删除
本地缓存或并行启动多个进程不得用于绕过该预算。

### 3.1 请求节奏的实测边界

2026-10-29 在本机对真实账号做过一次受控对照（单变量、足冷却、每档至多 3 次）：

| 间隔 | 结果 |
|---|---|
| 15 秒 | 连续第 3 次 `search` 命中 code 37「您的环境存在异常」 |
| 30 秒 | 两轮共 6 次通过 |
| 60 秒 / 90 秒 | 各 3 次通过 |

因此默认值已是 `--delay 30-60`（`config.DEFAULT_REQUEST_DELAY`）。单条只读命令
只发一次请求、首次调用不等待，实测 `boss status` 仍是 0.3 秒左右；受影响的是
分页、批量详情、crawl 这类多请求流程。

`boss doctor` 会在间隔下限低于 30 秒时给出 warn 与建议值。这个下限来自上面那一组
观测，**不是平台公布的安全阈值**：样本每档只有一条序列，真实阈值可能随账号、出口
和时段变化。完整数据见 [只读链路能否不碰 CDP](research/zhipin-cdp-free-read-path-2026-10-29.md)。

### 3.2 命中 code 37 之后的恢复

不要换通道重试、不要刷新 Token 或重新登录来绕过；先停，再按顺序恢复：

1. 在 Chrome 里重载目标业务页 —— `__zp_stoken__` 由页面脚本重新生成；
2. `boss clean --risk-lock`（只清本地锁，不解除服务器侧限制）；
3. `boss login --cdp` 重新读取新 stoken；
4. 用单条只读命令确认恢复。

第 1 步不能省：不复位页面时，重登读到的仍是已失效的 stoken，浏览器通道会继续返回 37。

## 4. 浏览器自动化边界


patchright、CDP、Chrome 本地 profile、系统钥匙串、浏览器插件和平台风控都会影响登录与访问稳定性。浏览器能打开不代表 httpx 链路一定可用；httpx 链路可用也不代表浏览器自动化链路一定可用。任何模式命中风控时都停止；声明的 adapter 不能无界切换通道或无限重试。

Windows 客户端、可见浏览器、CloakBrowser、RPA 工具或指纹浏览器都必须遵守相同的预算、脱敏、checkpoint 和停止策略。普通 CI 不得自动运行真实风控研究。

第三方仓库中的 stealth、response interception、自动滚动抓取、批量提取或模拟真实用户指纹实现，只有在来源、license、commit、hash、数据路径和停止行为完成审计后，才能进入声明的 adapter；不得进入真实账号 CI。新平台接入仍必须先通过 [多平台适配器研究模板](research/platforms/README.md) 的准入评估。

### 4.1 两条通道必须是同一个客户端

httpx 通道与浏览器通道对外呈现的身份必须一致，否则同一个 Cookie 在几十秒内交替
出现两种实现形态。2026-10-29 用真实页面抓包对齐了这些项：User-Agent、
`sec-ch-ua*`、Accept-Language、Accept-Encoding、`priority`，以及页面自带的
`token` / `zp_token` / `traceid`。抓包原始产物只留在本地 `.capture/`（已在
.gitignore 内），逐项结论见 [请求身份一致性](research/zhipin-request-identity-2026-10-29.md)。

配套的三条约束：

- **出口唯一**：`resolve_proxy()` 解析环境里的代理，httpx 与每个 Chromium 启动点
  共用同一个出口；Chromium 启动时加禁用非代理 UDP 的参数，避免 WebRTC 泄露真实地址。
- **账号同源**：自动探测到 CDP 浏览器时，先比对 `wt2` 与本地凭据；不同账号则拒绝
  复用其会话，改用本地凭据自建浏览器。把 A 账号的登录态拿去做 B 账号的请求，实测会
  立刻得到 37。
- **只读优先**：低风险只读走 httpx，写操作与需要页面的能力走浏览器。

### 4.2 `--browser-source httpx-only`

一个不打开任何浏览器的来源：通道白名单为空，`search` / `recommend` / `detail` /
`friend_list` / `chat_history` 全部走 httpx；需要页面的能力返回 `BROWSER_DISABLED`。

它的**线上稳定性尚未证实**：同一天内既有成功记录也有 code 37 记录，成因未定性。
因此它只适合作为显式选择，不能充当默认路径或自动降级目标 —— 自动降级正好会造出
半混用状态。失败时命令信封的 `hints.operator_actions` 会提示回退到
`--browser-source auto`。

## 5. 烟测边界

真实流烟测必须显式配置环境变量，不应在普通 CI 中自动访问真实账号：

```bash
BOSS_SMOKE_DRY_RUN=1 uv run python scripts/smoke_p0.py
BOSS_SMOKE_PLATFORM=zhipin BOSS_SMOKE_QUERY=Golang BOSS_SMOKE_SECURITY_ID=<redacted> uv run python scripts/smoke_p0.py
```

`BOSS_SMOKE_DRY_RUN=1` 只验证计划，不验证真实平台可用性。

## 6. 报告安全问题

如果问题涉及 Cookie、Token、账号、联系方式、私有简历、公司内部信息或可利用的自动化绕过路径，不要公开发 Issue。请按 [SECURITY.md](../SECURITY.md) 使用私密渠道报告。
