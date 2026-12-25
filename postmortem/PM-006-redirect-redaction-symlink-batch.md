# PM-006：4.2.15 边界批次——重定向终址、userinfo 脱敏与发布回执符号链接

- 严重级别：高
- 关联 PR：#3681（提交 eb717fe0）、#3696（提交 130c84e6）、#3699（提交 b5edf6bc）、
  #3701（提交 bcff1132）、#3704（提交 0a12dbaa）
- 影响版本：4.2.15

4.2.15 周期内合入的一组独立边界修复，共同点是「表面成功 ≠ 可信成功」：
判定条件都只看了一层（首跳 URL、单一主机形态、单一路径类型），攻击面
藏在被忽略的那一维。合篇记录，逐条对应各自 PR。

## 现象

1. **doctor 网络探测**（#3681）：`httpx.get(..., follow_redirects=True)`
   后只看最终状态码，跨域重定向或 HTTPS 降级到非官方域名时，仍被报告为
   「BOSS 网络可用」。
2. **浏览器请求终址**（#3701）：CDP fetch 跟随重定向后不校验最终 URL，
   外域或明文 JSON 响应被当作平台成功；复用登录态探测同样只看状态。
3. **URL userinfo 脱敏**（#3696、#3704）：输出脱敏的 userinfo 规则只覆盖
   ASCII 主机——带端口 / RFC 6874 zone-id / IPv4 映射的 bracketed IPv6、
   Unicode/IDNA 域名的凭据会原样漏进日志与终端输出。
4. **发布回执与构建约束**（#3699）：`release_receipt.py` 与
   `build_accepted_dist.sh` 直接按路径读取回执 / 约束文件，符号链接可把
   读取指向仓库外文件，污染发布证据。

## 根因

三处判定各缺一维：doctor 缺「最终地址是不是官方 HTTPS 域名」，浏览器
通道缺「重定向后的协议与主机」，脱敏正则缺「非 ASCII / IPv6 主机形态」，
发布脚本缺「目标必须是普通文件」。共同模式：信任了输入的第一层表象。

## 修复

- doctor（#3681）：`follow_redirects=False`，用 `is_secure_zhipin_url`
  校验响应 URL，非 HTTPS 官方域名降级为 warn 并提示检查网络 / 代理 / 风控。
- 浏览器（#3701）：`_FETCH_SCRIPT` 在 JS 侧计算 `secureFinalUrl`
  （https + zhipin.com 后缀），不安全终址返回
  `__cli_unsafe_final_url__` 标记；Python 侧据此走中断响应而不是解析 JSON；
  `auth/browser.py` 的复用探测同样用 `is_secure_zhipin_url` 校验响应地址，
  并兼容缺失地址元数据的旧 fixture。
- 脱敏（#3696、#3704）：`_HOST_AFTER_USERINFO` /
  `_LOOSE_HOST_AFTER_USERINFO` 扩展 bracketed IPv6（含 `%25` zone-id）；
  新增 IDNA authority 校验（`_loose_host_after_userinfo_matches`），Unicode
  主机 userinfo 遮蔽的同时保留 URL 路径中的 `@`（Issue #3265 口径不回退）。
- 发布（#3699）：`release_receipt.py` 与 `build_accepted_dist.sh` 用
  `lstat` + `S_ISREG` 校验目标必须是普通文件，否则拒绝。

## 预防

- `tests/test_doctor_extended.py`：重定向边界用例（#3681）。
- `tests/test_browser_client.py` / `tests/test_auth_browser.py`：不安全
  终址与旧回执兼容用例（#3701）。
- `tests/test_output.py`、`tests/test_url_userinfo_redaction_3265.py`：
  IPv6 / zone-id / IDNA userinfo 脱敏与路径 `@` 保留（#3696、#3704）。
- `tests/test_release_receipt.py`：符号链接拒绝用例（#3699）。

## 后续（超出本批 PR 范围）

CDP 页面事件追踪这条平行通道当时仍用宽口径判定，同类 302 明文降级问题
在 4.2.16 由 #3716 单独收口，见 PM-005。
