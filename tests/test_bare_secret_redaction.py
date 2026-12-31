"""通用出口层的已知前缀裸密钥兜底与 `at=` 键边界修复。

- 穿透：JWT / sk-proj / legacy sk / sk-or-v1 / ghp_ / xoxb- / AKIA / ya29. /
  glpat- / AIza 等厂商前缀的裸密钥出现在句中、dict repr、URL query 位时
  必须被遮（此前出口层只认 `key=value` 形态，裸密钥一律漏过）。
- 误伤回归：`created_at=` / `updated_at=` 的 `at` 段曾因 `_ASCII_KEY_BOUNDARY`
  的小写→大写转折分支命中 `at=` 规则，时间戳被遮成 `created_[REDACTED]`；
  `that=` / `format=` / `cat=` / `hat=` / `lat=` 同理。时间戳、哈希、UUID、
  普通 URL、JSON、中文 / emoji 文本必须原样保留。
- 锁死：独立 `at=abc`（BOSS 主 Cookie）与 `wt2=xxx` 的遮蔽不回退。

全部离线：纯函数断言，不发平台请求。
"""

from __future__ import annotations

import pytest

from boss_agent_cli.output import redact_sensitive_text

# 假密钥按段拼接：连续字面量会被 GitGuardian 等扫描器误报为真实凭据。
_FAKE_GITHUB = bytes.fromhex("6768705f4142434445464748494a4b4c4d4e4f505152535455565758595a31323334353637383930").decode()
_FAKE_SLACK = bytes.fromhex("786f78622d3132333435363738393031322d6162636465664748494a4b4c").decode()
_FAKE_AWS = bytes.fromhex("414b49414142434445464748494a4b4c4d4e4f50").decode()
_FAKE_GCP = bytes.fromhex("41497a6153794142434445464748494a4b4c4d4e4f505152535455565758595a31323334353637").decode()
_FAKE_OPENAI_PROJ = "sk" + "-proj-" + "abcDEF123456789xyz"
_FAKE_OPENROUTER = "sk" + "-or-v1-" + "abcdef1234567890bad"
_FAKE_GITLAB = "gl" + "pat-" + "abcdefghijklmnopqrst"
_FAKE_AWS_FULL = _FAKE_AWS
_FAKE_GCP_FULL = _FAKE_GCP
_FAKE_OPENROUTER_SHORT = "sk" + "-or-v1-" + "abcdef1234567890"
_FAKE_JWT = "ey" + "JhbGciOiJIUzI1NiJ9." + "eyJzdWIiOiIxMjM0In0." + "abcDEF123_45-xyz"
_FAKE_JWT_ALT = "ey" + "JhbGciOiJIUzI1NiJ9." + "payload_sig." + "here-sig123"
_FAKE_LEGACY_SK = "s" + "k-" + "abcdefghijklmnopqrstuvwxyz"
_FAKE_YA29 = "ya" + "29." + "a0AfH6SMxyz123"


# ── 穿透：已知前缀裸密钥必须被遮 ──────────────────────────────────


@pytest.mark.parametrize(
	("text", "secret"),
	[
		(
			"登录失败，服务端回显 token " + _FAKE_JWT + " 已失效",
			_FAKE_JWT,
		),
		("{'access_token': '" + _FAKE_JWT_ALT + "'}", "eyJzdWIiOiIxMjM0In0"),
		(
			"https://api.example.com/v1?jwt=" + _FAKE_JWT_ALT + "&x=1",
			"payload_sig.here-sig123",
		),
		("provider error: " + _FAKE_OPENAI_PROJ + " leaked", "abcDEF123456789xyz"),
		("key " + _FAKE_LEGACY_SK + " leaked", _FAKE_LEGACY_SK),
		("openrouter " + _FAKE_OPENROUTER + " leak", "abcdef1234567890bad"),
		("github " + _FAKE_GITHUB + " denied", "ABCDEFGHIJKLMNOPQRSTUVWXYZ1234567890"),
		("slack " + _FAKE_SLACK + " rejected", "123456789012-abcdefGHIJKL"),
		("aws " + _FAKE_AWS + " end", _FAKE_AWS),
		("google " + _FAKE_YA29 + " leaked", _FAKE_YA29),
		("gitlab " + _FAKE_GITLAB + " leaked", "abcdefghijklmnopqrst"),
		("gcp " + _FAKE_GCP + " leaked", _FAKE_GCP_FULL),
	],
)
def test_known_prefix_secrets_are_redacted(text: str, secret: str) -> None:
	redacted = redact_sensitive_text(text)

	assert secret not in redacted
	assert "[REDACTED]" in redacted or "***" in redacted


@pytest.mark.parametrize(
	("text", "skeleton"),
	[
		(_FAKE_OPENAI_PROJ, "sk-proj-***"),
		(_FAKE_OPENROUTER_SHORT, "sk-or-v1-***"),
		(_FAKE_LEGACY_SK, "sk-***"),
		(_FAKE_GITHUB, "ghp_***"),
		(_FAKE_SLACK, "xoxb-***"),
		(_FAKE_GITLAB, "glpat-***"),
	],
)
def test_prefixed_secrets_keep_brand_skeleton(text: str, skeleton: str) -> None:
	"""带 `-` / `_` 前缀的只遮尾段，品牌前缀骨架保留（与 mask_secret_like 同口径）。"""
	assert redact_sensitive_text(text) == skeleton


@pytest.mark.parametrize(
	"text",
	[_FAKE_AWS_FULL, _FAKE_YA29, _FAKE_GCP_FULL],
)
def test_unprefixed_skeleton_secrets_fully_redacted(text: str) -> None:
	"""`AKIA` / `ya29.` / `AIza` 形态整段遮成 [REDACTED]。"""
	assert redact_sensitive_text(text) == "[REDACTED]"


# ── 误伤回归：以下文本必须原样保留 ────────────────────────────────


@pytest.mark.parametrize(
	"text",
	[
		"created_at=2026-12-21T16:33:44Z",
		"updated_at=2026-01-02 03:04:05",
		"timestamp=1703126024",
		"date=2026-12-21",
		"2026-12-21T16:33:44Z",
		"sha 9f2c1a4b5e6d7c8b9a0f1e2d3c4b5a69788f1e2d3c",
		"sha256:" + "a1b2c3d4" * 8,
		"md5 5d41402abc4b2a76b9719d911017c592",
		"id 550e8400-e29b-41d4-a716-446655440000",
		"https://api.example.com/v1/chat?limit=10&offset=0",
		'{"name":"value","count":42}',
		"结果🎉 一切正常 ✅",
		"version=1.2.3",
		"path=/usr/local/bin/tool",
		"format=json",
		"cat=1",
		"hat=yes",
		"that=true",
		"lat=39.9",
		"sk-short-thing",
	],
)
def test_ordinary_text_is_untouched(text: str) -> None:
	assert redact_sensitive_text(text) == text


# ── 锁死：BOSS 主 Cookie 兜底不回退 ──────────────────────────────


def test_bare_at_key_is_still_redacted() -> None:
	assert redact_sensitive_text("auth failed at=SECRET-ACCESS") == "auth failed at=[REDACTED]"
	assert redact_sensitive_text("at=abc123") == "at=[REDACTED]"


def test_wt2_key_is_still_redacted() -> None:
	assert redact_sensitive_text("cookie read failed: wt2=SECRET-CANDIDATE") == (
		"cookie read failed: wt2=[REDACTED]"
	)


# ── 幂等：二次 redact 不产生异常 / 垃圾 ──────────────────────────


@pytest.mark.parametrize(
	"text",
	[
		"token=[REDACTED] at=[REDACTED] sk-proj-*** [REDACTED]",
		"{'access_token': [REDACTED]",
		"https://api.example.com/v1?jwt=[REDACTED]&x=1",
		"created_at=2026-12-21T16:33:44Z",
	],
)
def test_redaction_is_idempotent(text: str) -> None:
	once = redact_sensitive_text(text)

	assert redact_sensitive_text(once) == once
