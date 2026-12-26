# ego-browser 使用边界（维护者 / Agent）

面向本仓库维护者与接入 Agent：什么时候用 ego-browser（ego lite）、怎么调用、
以及它与平台风控、CLI 运行时浏览器通道的边界。需要单独查看网页时优先使用 ego lite，
同时不放松 [平台风险边界](../platform-risk.md) 的硬约束。

ego-browser（ego lite）是一款人机协作浏览器：Agent 可以复用用户已登录的站点上下文，
并通过浏览器界面与用户协作。它是「人机协作」工具，不是用来对抗平台风控的通道。

## 适用场景

当维护者或 Agent 需要一个真实浏览器上下文来完成交互式核对时使用 ego-browser：

- BOSS 直聘登录 / 扫码：需要人在页面里完成扫码、验证码或二次确认时。
- 抓包 / 请求核对：在真实页面上下文里观察网络请求、响应结构或页面状态。
- 用户人工处理限制：由用户在原账号会话的官方页面查看并处理限制；ego lite 不作为 CLI 风控后的替代会话或恢复通道。
- 需要真实浏览器上下文的只读探测：公开仓库、页面渲染、只读链接核对等。

不适用：把 ego-browser 当成风控重试通道，或在 CLI 运行链路里替代内置浏览器通道。

## 调用方式

本机 ego lite 已随 `ego-browser` 命令提供（skill 在 `~/.agents/skills/ego-browser/`）。

1. 任何浏览器任务前先读指南：

   ```bash
   ego-browser skill
   ```

   它打印与本机 ego lite 版本匹配的用法指南，以 `[ego-browser:skill] end of guide` 结束。
   在 `ego-browser upgrade` 之后、会话被总结 / 压缩之后，或指南提示时重新运行。
2. 按指南用 `ego-browser nodejs` 跑一轮脚本：一个目标一个 TaskSpace，用
   `createTaskSpace()` / `useTaskSpace()` 进入，`page.snapshot()` 观察、
   `page.goto()` / `page.click()` / `page.fill()` 操作。API 细节以指南输出为准，
   不要按 Playwright 习惯臆测。
3. ego lite 复用用户已登录的浏览器上下文：需要人工登录或验证时调用
   `await task.handOff()` 结束本轮，交给用户；用户在界面里主动接管后，
   仅在用户显式交还控制权时回到原空间。目标完成后另起一轮
   `await task.finish({ keep: [] })`，保留用户页面。

只读示例见 [Codex 集成 · Independent browser checks](../integrations/codex.md#independent-browser-checks)。

## 硬边界：人机协作，不绕过平台风控

ego-browser 是人机协作浏览器，不是风控绕过工具。以下口径与
[平台风险边界](../platform-risk.md)、[Agent Quickstart](../agent-quickstart.md) 一致：

- 命中 `ACCOUNT_RISK`、`ENVIRONMENT_RISK` 或安全页时，立即停止当前 workflow
  并保存 checkpoint；不切换浏览器重试，不自行清锁，不用 ego lite 去「过」风控码。
- `RATE_LIMITED` 不等同于账号或环境风控。停止当前自动化动作，不切换浏览器重试；
  BOSS CLI 中只有声明可重放的读取可在冷却后显式恢复，写操作先核对结果，
  结果未确认时按 `ACTION_UNCONFIRMED` 处理并禁止重发。
- 限制解除后由用户显式恢复：先在原页面复位（例如让平台脚本重新生成
  `__zp_stoken__`），再按平台风险页的恢复步骤走。ego lite 里页面能打开，
  不等于原 CLI 会话已恢复。
- 遇到 `ACTION_UNCONFIRMED`，先核对原操作结果，不自动重放。
- 不把 Cookie、Token、`security_id`、联系方式或真实个人信息写入日志、导出
  或公开证据；提交前脱敏。

## 与 CLI 运行时浏览器通道的关系

两者是不同层的通道，不要混用：

- ego-browser（ego lite）：维护者 / Agent 的交互式场景——人工登录、抓包核对、
  公开页面只读探测。登录 ego lite 不会自动同步 CLI 凭据。
- CLI 运行时通道：`boss` 命令的浏览器来源仍由
  [`src/boss_agent_cli/api/browser_source.py`](../../src/boss_agent_cli/api/browser_source.py)
  的策略表决定，默认 `--browser-source auto` 走 CDP → headless，显式来源
  （`existing-browser` / `stored-cookie` / `httpx-only`）各自走白名单通道，
  非 `auto` 来源 fail-closed，不静默降级。

因此：在 ego lite 里核对过页面，不代表可以据此改写 CLI 的通道选择；CLI 该走
哪条通道仍看策略表。跨浏览器恢复、清锁或把某条通道当风控绕过路径，一律禁止。

## 相关文档

- [平台风险边界](../platform-risk.md) — Cookie / CDP / 请求频率 / 风控硬边界
- [Agent Quickstart](../agent-quickstart.md) — 信封契约、错误恢复、风控停止规则
- [Agent 宿主示例](../agent-hosts.md) — 各宿主接入与独立核对网页
- [Codex 集成](../integrations/codex.md) — 独立浏览器只读示例
