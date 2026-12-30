# 浏览器受保护请求的 target 独占与逐跳重定向校验

Status: implemented

- 来源：Issue #3832、PR #3869（2026-12-30）
- 相关代码：`src/boss_agent_cli/api/browser_client.py` 的 `_TargetLease`、`_leased_cdp_session`、`_evaluate_fetch`
- 相关测试：`tests/test_browser_target_lease.py`、`tests/test_browser_client.py`

## 决策

浏览器业务 fetch 只在可证明本进程独占的 headless Chromium target 上执行：`_start_headless` 启动的专用浏览器标记为 `_headless_owned`，每次受保护请求先通过 `_TargetLease.acquire` 取得 `(browser, targetId)` 租约，租约覆盖 CDP 请求到 `detach` 的完整生命周期，同 target 的重复请求直接 fail closed。共享 `connect_over_cdp` 复用的用户页面在任何 `Runtime.evaluate` 写出之前返回确定未发出的错误，不执行受保护 fetch。

## 理由与权衡

CDP `Fetch` response-stage 拦截是 target/page 级能力，单个 session 或进程内锁不能证明同一 target 没有被其它 session、DevTools 前端或外部进程同时使用。`connect_over_cdp` 复用的页面无法证明独占，因此不能在其上启用重定向 guard；进程内按 target 的 lease 只补充同进程 `BrowserSession` 之间的协调，不作为跨进程独占证明。

备选方案是在共享 CDP 路径上也启用 Fetch 拦截，但实测表明后续跳转不会重新进入同一 handler，且无法排除外部 DevTools 客户端干扰；另一备选是 `Page.route` + `route.fetch(max_redirects=0)`，同样因为后续跳转不进入 handler 而被否定。

被放弃的收益：headless 之外的浏览器通道（用户已开的 Chrome 页签）不再执行受保护 fetch，调用方会得到明确的 `RequestNotSentError` 而不是平台响应。这牺牲了部分便利性，换取「不谎报平台结果」的边界。

## 影响与推翻条件

- 该机制只覆盖 `_start_headless` 启动的 headless 通道；`existing-browser` / `stored-cookie` 等共享 CDP 来源继续 fail closed。
- 新增浏览器通道或改变通道所有权时，必须重新证明 target 独占性，否则不得在 `_evaluate_fetch` 上放开。
- 逐跳原始 `Location` 校验（Fetch response-stage）尚未实现；本笔记只记录 target 独占边界，不覆盖重定向逐跳校验本身。
- 若平台或 CDP 提供可靠的跨进程 target 独占证明（例如带租约的调试端点），可重新讨论共享 CDP 路径的放开条件。

## 后续修正（2026-12-30）

逐跳原始 `Location` 校验（Fetch response-stage）已由 PR #3873 在 4.2.27 实现，上文「尚未实现」的条款不再成立，按体例保留原文。mock 层覆盖见 `tests/test_browser_redirect_guard_3832.py`；真实 Chromium E2E 覆盖见 `tests/test_browser_redirect_guard_e2e_3832.py`（需设 `BOSS_E2E_CHROMIUM=1` opt-in 启用）。
