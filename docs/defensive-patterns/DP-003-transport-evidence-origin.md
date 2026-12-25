# DP-003：平台证据必须校验传输层的最终地址与协议

- 状态：Accepted（来源 [PM-005](../../postmortem/PM-005-risk-tracker-accepts-http-downgrade.md)、[PM-006](../../postmortem/PM-006-redirect-redaction-symlink-batch.md)）
- 适用范围：所有把「某个 URL 的响应」当作 BOSS 平台证据（成功 JSON、风控码、
  限流信号、网络可用性判定）的代码路径。

## 规则

1. **判定维度必须完整**：「是不是平台响应」= 主机（精确 hostname 或子域后缀）
   **且** 协议（HTTPS）。只看 hostname 不看协议是缺陷形态——302 明文降级后
   的响应可以被中间人伪造，等于让网络位置冒充平台证据。
2. **校验收敛到单一实现**：一律使用
   [`src/boss_agent_cli/api/browser_urls.py`](../../src/boss_agent_cli/api/browser_urls.py)
   的 `is_secure_zhipin_url`（HTTPS + 平台域），不允许各处自写正则或
   `hostname in url` 式判断。`is_zhipin_url` 只允许用于「确实只关心主机」的
   场景（页面对象定位、诊断文本），不允许用于响应可信度判定。
3. **校验的是最终地址，不是首跳**：跟随重定向的路径必须校验重定向完成后的
   最终 URL（浏览器通道在 JS 侧计算 `secureFinalUrl`，HTTPX 通道校验响应
   `url`）；doctor 类探测用 `follow_redirects=False` + 显式校验，或校验最终地址。
4. **不安全终址按证据失效收口，而不是按成功解析**：不满足校验的响应不进入
   正文解析/风控分类/冷却反馈；读路径收口为网络类错误，写路径（结果可能已
   派发）收口为 `ACTION_UNCONFIRMED` + `replay_safe=false`。
5. **保留官方风险页证据**：收口不能把「被引导到官方 HTTPS 风险页」的合法
   路径改死——先做风险页分类，再做安全域校验（见 PM-005 的修复顺序）。

## 评审者如何判定

diff 中出现以下形态即打回：

- 用 `is_zhipin_url` / hostname 比较 / `urlparse(...).hostname` 判定响应可信度。
- 新的出站请求通道（fetch、httpx、CDP listener）没有最终地址校验。
- 平行通道对同一响应的可信度口径与既有通道不一致（PM-005 根因：业务 fetch
  已收口、CDP 事件追踪未收口）。
- 不安全终址的响应正文被继续解析或作为 JSON 返回给调用方。

## 不覆盖什么

- 不覆盖非平台域名的第三方请求（如 AI provider），那些路径有自己的
  provider 配置与脱敏契约。
- 不规定风险页的具体识别码表：风控码与官方限制页口径以
  `docs/platform-risk.md` 与 `tests/test_cdp_risk_lock_coverage.py` 为准。
- 不要求禁用重定向跟随：保留跟随是为了拿到最终地址与官方风险页证据。

## 例外与批准人

诊断/展示用途（如把 URL 打给用户看）可以不过 HTTPS 校验，但不得据此做
任何分支判定。新增「只看主机」的调用点需要维护者批准并注释用途。

## 正误示例

正例一（单一实现 + 事件追踪收口）：
[`src/boss_agent_cli/api/browser_client.py`](../../src/boss_agent_cli/api/browser_client.py)
`_PageRiskResponseTracker` —— 风控页分类与 `/wapi/` 业务判定都用
`is_secure_zhipin_url`，明文降级的 `/wapi/` 响应不进事件流；同路径的 HTTPS
风控码、官方限制页与 429 冷却照常记录（不把功能改死）。

正例二（判定口径的权威定义）：
[`src/boss_agent_cli/api/browser_urls.py`](../../src/boss_agent_cli/api/browser_urls.py)
`is_secure_zhipin_url` —— docstring 明确「携带登录态、会把响应正文当作平台
结果的出站请求与最终响应校验，都必须再要求 HTTPS」。

反例（PM-005 修复前形态）：

```python
# 错误：hostname 对、协议不对，明文降级响应被当作平台风控证据
if is_zhipin_url(response.url):
    classify_risk(response)
```
