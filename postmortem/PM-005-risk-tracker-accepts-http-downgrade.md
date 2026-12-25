# PM-005：风控事件追踪接受 302 明文降级响应

- 严重级别：高
- 关联 PR：#3716（提交 a9381b29）
- 影响版本：4.2.16 修复

## 现象

聊天页风控事件追踪（`_PageRiskResponseTracker`）按 URL 判断「是不是 BOSS
平台的响应」时只用 `is_zhipin_url`（精确 hostname，不校验协议）。
一个 302 明文降级到 `http://www.zhipin.com/wapi/...` 的响应，其 403 / 429 /
风控码会照常进入风控分类与冷却反馈——而明文链路上的响应可以被中间人
伪造，等于让网络位置冒充平台风险证据。

## 根因

「平台证据」的判定漏了传输层这一维：hostname 对，协议不对。业务 fetch
通道在 #3701 已收口为「只认 HTTPS 最终地址」，但 CDP 页面事件追踪这条
平行通道仍用旧的宽口径，两条通道对同一响应的可信度判定分叉。

## 修复

`src/boss_agent_cli/api/browser_client.py`：

- `_PageRiskResponseTracker` 的两处判定从 `is_zhipin_url` 改为
  `is_secure_zhipin_url`（精确 hostname + HTTPS，单一实现来自
  `api/browser_urls.py`，避免多处漂移）：风控页分类、`/wapi/` 业务 API
  的 403 / 429 事件全部只认 HTTPS 响应。
- 明文降级的 `/wapi/` 响应不再进入风控分类与冷却反馈；同路径的 HTTPS
  风控码、官方限制页与 429 冷却按既有口径照常记录，收口不把功能改死。

## 预防

`tests/test_cdp_risk_lock_coverage.py` 固化守卫：

- `test_tracker_ignores_plain_http_zhipin_responses`：HTTP 的 `/wapi/`
  风控码、429、403 一律不产生事件；
- `test_tracker_ignores_plain_http_zhipin_risk_page`：HTTP 官方风险页
  同样不算平台证据；
- `test_tracker_still_records_https_risk_after_https_gating`：HTTPS 侧
  风控码 37、官方限制页 code 31、429 冷却仍按既有口径记录。
