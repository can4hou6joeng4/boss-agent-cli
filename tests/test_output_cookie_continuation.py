"""Cookie 续段脱敏：`name=value` 形态限定与 Set-Cookie 属性保留。

- 缺陷：`cookie=…; <key>: <value>` 下，ASCII 冒号的键名被当作 cookie 续段吞掉，
  空格后的真实值成为无键孤儿漏遮（`cookie=wt2=abc; x-api-key: <secret>`）。
- 修法：cookie 续段只接受 `name=value`（要求段内含 `=`）；标准 `Set-Cookie`
  单列一条，只遮第一个 cookie-pair，`Path` / `HttpOnly` / `Secure` 等属性保留。
- 回归：单段 / 多段 Cookie 必须完整遮蔽；普通文本、`created_at=`、URL、中文不受影响。

假密钥一律按段拼接，避免连续字面量被 GitGuardian 等扫描器误报。
全部离线：纯函数断言，不发平台请求。
"""

from __future__ import annotations

from boss_agent_cli.output import redact_sensitive_text

# AWS Access Key ID 骨架（AKIA + 16 位大写字母数字），分段拼接。
_FAKE_AWS = bytes.fromhex("414b49414142434445464748494a4b4c4d4e4f50").decode()
_FAKE_WT2 = "FAKE" + "WT2" + "VALUE"
_FAKE_AT = "FAKE" + "AT" + "VALUE"
_FAKE_STOKEN = "FAKE" + "STOKEN" + "VALUE"
_FAKE_COOKIE = "FAKE" + "COOKIE" + "VALUE"


def test_ascii_colon_key_after_cookie_does_not_swallow_value() -> None:
	"""`cookie=…; <key>: <value>`：cookie 段在 ASCII 冒号键名处停下，两个值都遮。"""
	text = f"cookie=wt2=abc; x-api-key: {_FAKE_AWS}"
	redacted = redact_sensitive_text(text)

	assert _FAKE_AWS not in redacted
	assert "abc" not in redacted
	# 键名保留可读，只遮值——证明 `x-api-key:` 不再被当作 cookie 段吞并。
	assert "x-api-key:" in redacted
	assert redacted.count("[REDACTED]") == 2


def test_multi_segment_cookie_stays_fully_redacted() -> None:
	"""多段 Cookie（含 `at` / `__zp_stoken__`）必须整段遮蔽，不因续段限定 `=` 而漏。"""
	text = f"cookie: wt2={_FAKE_WT2}; at={_FAKE_AT}; __zp_stoken__={_FAKE_STOKEN}"
	redacted = redact_sensitive_text(text)

	assert _FAKE_WT2 not in redacted
	assert _FAKE_AT not in redacted
	assert _FAKE_STOKEN not in redacted
	assert redacted == "cookie: [REDACTED]"


def test_set_cookie_attributes_remain_readable() -> None:
	"""标准 Set-Cookie：session 遮、Path/HttpOnly/Secure 保留可读，不被过度吞并。"""
	text = "Set-Cookie: session=abc; Path=/; HttpOnly; Secure"
	redacted = redact_sensitive_text(text)

	assert "abc" not in redacted
	assert "[REDACTED]" in redacted
	assert "Path=/" in redacted
	assert "HttpOnly" in redacted
	assert "Secure" in redacted


def test_set_cookie_keeps_value_attributes_readable() -> None:
	"""Set-Cookie 的 `Domain=` / `Max-Age=` / `SameSite=` 属性即使含 `=` 也保留。"""
	text = "Set-Cookie: token=abc; Domain=.example.com; Max-Age=100; SameSite=Lax"
	redacted = redact_sensitive_text(text)

	assert "abc" not in redacted
	assert "Domain=.example.com" in redacted
	assert "Max-Age=100" in redacted
	assert "SameSite=Lax" in redacted


def test_single_segment_cookie_still_redacted() -> None:
	"""单段 cookie（含裸值）遮蔽不回退。"""
	assert redact_sensitive_text(f"cookie: {_FAKE_COOKIE}") == "cookie: [REDACTED]"
	assert redact_sensitive_text(f"cookie={_FAKE_COOKIE}") == "cookie=[REDACTED]"


def test_plain_text_and_non_cookie_regressions_unaffected() -> None:
	"""普通文本、`created_at=`、URL、中文说明不被误伤。"""
	assert redact_sensitive_text("普通中文文本，无凭据") == "普通中文文本，无凭据"
	assert redact_sensitive_text("created_at=2024-01-01T00:00:00Z") == "created_at=2024-01-01T00:00:00Z"
	assert redact_sensitive_text("https://example.com/path?a=b") == "https://example.com/path?a=b"
	assert redact_sensitive_text("cookie: sessionid=xyz；继续") == "cookie: [REDACTED]；继续"
