"""Issue #3594：文本脱敏名单补招聘者会话 Cookie bst / wbg / zp_at。

#2337 只把求职侧 wt2 / __zp_stoken__ 收进 ``_SENSITIVE_TEXT_PATTERNS``，招聘者
链路真实使用的 bst / wbg / zp_at（``auth/curl_import.py`` 存进 TokenStore，
``api/recruiter_client.py`` 用 bst 派生 zp_token）无任何规则，裸 key=value /
key: value / URL query / dict repr 全部明文穿过。招聘者登录错误经
``commands/_login_errors.py`` 统一脱敏后仍带出这些 Cookie。

修复口径与 wt2 / at 一致：键后必须紧跟 ``:`` / ``=``，用边界锚定避免误伤。
zp_at 与 wt2 同用 ``_ASCII_KEY_BOUNDARY``（``_`` 前导使其与 at 规则互不冲突）；
bst / wbg 是短键名，用全 ASCII 边界 ``(?<![A-Za-z0-9_])``（同 at），避免误伤
boost / debug / weight / best / robust / xBst / my_wbg 等常用词（#3559 同类回归）。

全部离线：纯函数与 mock 渲染，不发平台请求。假值按段拼接，避免扫描器误报。
"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

import click
import pytest

from boss_agent_cli.commands._login_errors import classify_login_error
from boss_agent_cli.output import redact_sensitive_text

# 假 Cookie 值按段拼接：连续字面量会被 GitGuardian 等扫描器误报为真实凭据。
_FAKE_BST = "FAKE_" + "BST" + "_VALUE_abcdefghijklmnop"
_FAKE_WBG = "FAKE_" + "WBG" + "_VALUE_QRSTUV"
_FAKE_ZPAT = "FAKE_" + "ZPAT" + "_VALUE_MNOPQR"
_FAKE_WT2 = "FAKE_" + "WT2" + "_VALUE_abcdef"
_FAKE_STK = "FAKE_" + "STK" + "_VALUE_123456"


def _classify(exc: Exception) -> dict:
	ctx = click.Context(click.Command("login"), obj={"platform": "zhipin", "data_dir": Path("/tmp/fake")})
	return classify_login_error(exc, ctx)


# ── 穿透：招聘者三 Cookie 各形态必须被遮 ──────────────────────────


@pytest.mark.parametrize(
	("label", "text", "secret"),
	[
		(
			"裸 key=value",
			f"Cookie header was bst={_FAKE_BST}; wbg={_FAKE_WBG}; zp_at={_FAKE_ZPAT}",
			_FAKE_BST,
		),
		(
			"key: value",
			f"InvalidOrMissingCookie: bst: {_FAKE_BST}, wbg: {_FAKE_WBG}, zp_at: {_FAKE_ZPAT}",
			_FAKE_BST,
		),
		(
			"URL query",
			f"https://www.zhipin.com/wapi/x?bst={_FAKE_BST}&zp_at={_FAKE_ZPAT}&wbg={_FAKE_WBG}",
			_FAKE_BST,
		),
		(
			"dict repr",
			f"{{'bst': '{_FAKE_BST}', 'zp_at': '{_FAKE_ZPAT}', 'wbg': '{_FAKE_WBG}'}}",
			_FAKE_BST,
		),
	],
)
def test_recruiter_cookies_are_redacted(label: str, text: str, secret: str) -> None:
	"""三种 Cookie 的裸值 / key: value / query / dict repr 均被遮（#3594）。"""
	redacted = redact_sensitive_text(text)

	assert secret not in redacted
	assert "[REDACTED]" in redacted


@pytest.mark.parametrize(
	("key", "secret"),
	[
		("bst", _FAKE_BST),
		("wbg", _FAKE_WBG),
		("zp_at", _FAKE_ZPAT),
	],
)
def test_each_recruiter_cookie_redacted_independently(key: str, secret: str) -> None:
	"""单个 Cookie 键在各形态都被独立遮掉，不依赖同串其它键。"""
	for text in (
		f"{key}={secret}",
		f"{key}: {secret}",
		f"https://www.zhipin.com/wapi/x?{key}={secret}&z=1",
		f"{{{key!r}: {secret!r}}}",
	):
		redacted = redact_sensitive_text(text)

		assert secret not in redacted, text
		assert "[REDACTED]" in redacted, text


def test_wt2_stoken_and_at_regression_unaffected() -> None:
	"""#2337 求职侧口径不回退：wt2 / __zp_stoken__ / at 仍被遮。"""
	assert redact_sensitive_text("cookie read failed: wt2=SECRET-CANDIDATE") == (
		"cookie read failed: wt2=[REDACTED]"
	)
	assert redact_sensitive_text("auth failed at=SECRET-ACCESS") == "auth failed at=[REDACTED]"
	assert "STK" not in redact_sensitive_text(f"__zp_stoken__={_FAKE_STK}")


def test_zp_at_and_at_in_same_string() -> None:
	"""zp_at 与 at 共串：各自独立遮，zp_at 不被 at 规则遮成 zp_[REDACTED] 半截。"""
	redacted = redact_sensitive_text(f"at=ATVAL wt2=WT2VAL zp_at={_FAKE_ZPAT}")

	assert "at=[REDACTED]" in redacted
	assert "zp_at=[REDACTED]" in redacted
	assert "zp_[REDACTED]" not in redacted
	assert _FAKE_ZPAT not in redacted


# ── 误伤回归：以下文本必须原样保留（#3559 同类口径） ────────────────


@pytest.mark.parametrize(
	"text",
	[
		"boost=1",
		"debug=1",
		"weight=2",
		"best=3",
		"robust=4",
		"xBst=1",
		"myBst=2",
		"xWbg=1",
		"my_wbg=2",
		"myWbg=3",
		"myZpAt=SECRET",
		"zp_atx=1",
		"bstx=1",
		"wbgx=1",
		"created_at=2026-12-21T16:33:44Z",
		"updated_at=2026-01-02 03:04:05",
		"that=true",
		"format=json",
		"cat=1",
		"hat=yes",
	],
)
def test_recruiter_cookie_keys_do_not_over_match(text: str) -> None:
	"""bst / wbg / zp_at 短键名不得误伤含其子串的常用词与复合键。"""
	assert redact_sensitive_text(text) == text


# ── 幂等：二次 redact 不产生异常 / 垃圾 ──────────────────────────


@pytest.mark.parametrize(
	"text",
	[
		f"bst: {_FAKE_BST}, zp_at={_FAKE_ZPAT}, wbg='{_FAKE_WBG}'",
		f"https://www.zhipin.com/wapi/x?bst={_FAKE_BST}&zp_at={_FAKE_ZPAT}",
		f"{{'bst': '{_FAKE_BST}', 'zp_at': '{_FAKE_ZPAT}'}}",
	],
)
def test_redaction_is_idempotent(text: str) -> None:
	once = redact_sensitive_text(text)

	assert redact_sensitive_text(once) == once


# ── 端到端：招聘者登录错误信封与 wizard 预检不回显三 Cookie ──────────


def test_classify_redacts_recruiter_session_cookies() -> None:
	text = (
		"InvalidOrMissingCookie: request Cookie header was "
		f"bst={_FAKE_BST}; wbg={_FAKE_WBG}; zp_at={_FAKE_ZPAT}; wt2={_FAKE_WT2}"
	)
	out = _classify(RuntimeError(text))
	message = str(out["message"])

	for secret in (_FAKE_BST, _FAKE_WBG, _FAKE_ZPAT):
		assert secret not in message
	assert "[REDACTED]" in message


def test_wizard_preflight_renders_redacted_recruiter_cookies(monkeypatch) -> None:
	from boss_agent_cli.wizard import preflight

	printed: list[str] = []
	console = MagicMock()
	console.print.side_effect = lambda renderable, **_: printed.append(
		str(getattr(renderable, "renderable", renderable)),
	)
	monkeypatch.setattr(preflight.display, "console", console)
	ctx = click.Context(click.Command("wizard"), obj={"platform": "zhipin", "data_dir": Path("/tmp/fake")})

	preflight._render_login_failure(
		ctx,
		RuntimeError(f"cookie read failed: bst={_FAKE_BST}; zp_at={_FAKE_ZPAT}"),
	)

	joined = "\n".join(printed)
	for secret in (_FAKE_BST, _FAKE_ZPAT):
		assert secret not in joined
	assert "[REDACTED]" in joined
