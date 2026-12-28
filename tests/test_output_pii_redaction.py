"""通用出口的邮箱 / 大陆手机号兜底脱敏（Issue #3563）。

出口只按凭据键名脱敏，``email`` / ``phone`` 这类正常业务字段会原样进入错误
details、自由文本与 Logger。这里锁定值形态规则，并覆盖误伤矩阵：版本号、
路径、SSH/git 远端、时间戳、UUID、hash、普通 URL 与 JSON 数字都不能被改写。
"""

import json

import pytest
from click.testing import CliRunner

from boss_agent_cli.cli_operation import identity_for_name
from boss_agent_cli.main import cli
from boss_agent_cli.output import (
	Logger,
	envelope_error,
	envelope_success,
	redact_sensitive,
	redact_sensitive_text,
)


@pytest.mark.parametrize(
	("text", "expected"),
	[
		("email=a@b.com", "email=[REDACTED]"),
		("候选邮箱 alice.wang+job@example.co.uk 请查收", "候选邮箱 [REDACTED] 请查收"),
		("邮箱：a@b.com", "邮箱：[REDACTED]"),
		("mailto:someone@example.com", "mailto:[REDACTED]"),
	],
	ids=["key-value", "plus-tag-cjk", "fullwidth-colon", "mailto-uri"],
)
def test_email_addresses_in_free_text_are_redacted(text: str, expected: str) -> None:
	assert redact_sensitive_text(text) == expected


@pytest.mark.parametrize(
	("text", "expected"),
	[
		("/tmp/alice@example.com", "/tmp/[REDACTED]"),
		("file=/home/alice@example.com/resume.json", "file=/home/[REDACTED]/resume.json"),
		("C:\\Users\\alice@example.com\\secret", "C:\\Users\\[REDACTED]\\secret"),
	],
	ids=["posix-directory", "posix-export-path", "windows-path"],
)
def test_email_addresses_in_path_segments_are_redacted(text: str, expected: str) -> None:
	assert redact_sensitive_text(text) == expected


@pytest.mark.parametrize(
	"text",
	[
		"user@host",
		"git@github.com:org/repo.git",
		"git@github.com",
		"hg@host/repo",
		"v1.2.3@latest",
		"package@1.2.3",
		"node@v18.0.0",
		"dist/bundle@2x.png",
		"文件 bundle@2x.png",
		"user@1.2.3.4",
		"https://example.com/users/@me",
		"http://host:8080/a@b",
		"邮箱 a:b@c 不是 URL",
		"a@b@c.com",
		"IP 192.168.1.1 不是邮箱",
		"版本 v1.2.3 发布",
	],
	ids=[
		"ssh-no-dot-host",
		"git-scp-remote",
		"git-service-account",
		"hg-service-account",
		"npm-tag",
		"package-version",
		"semver-tag",
		"retina-asset-path",
		"retina-asset-cjk",
		"ip-domain",
		"url-at-me",
		"path-at-no-tld",
		"non-email-at",
		"double-at",
		"plain-ip",
		"plain-version",
	],
)
def test_email_false_positive_matrix_leaves_text_untouched(text: str) -> None:
	assert redact_sensitive_text(text) == text


@pytest.mark.parametrize(
	("text", "expected"),
	[
		("phone=13800138000", "phone=[REDACTED]"),
		("手机13800138000好的", "手机[REDACTED]好的"),
		("call +86 138 0013 8000 now", "call [REDACTED] now"),
		("tel 138-0013-8000", "tel [REDACTED]"),
		("+8613800138000", "[REDACTED]"),
		("8613800138000", "[REDACTED]"),
	],
	ids=["key-value", "adjacent-cjk", "plus86-spaces", "hyphens", "compact-plus86", "compact-86"],
)
def test_cn_mobile_numbers_in_free_text_are_redacted(text: str, expected: str) -> None:
	assert redact_sensitive_text(text) == expected


@pytest.mark.parametrize(
	"text",
	[
		"1703126024",
		"20261221",
		"1234567890123",
		"1700000000000",
		"125d4fd73a609ba08c6cf770d28d05536dc6e441",
		"123e4567-e89b-12d3-a456-426614174000",
		"9876543210987654",
		"12345678901234567890",
		"18613800138000",
		"price 1380",
		"138",
	],
	ids=[
		"10-digit-timestamp",
		"8-digit-date",
		"13-digit-non-mobile",
		"13-digit-ms-timestamp",
		"git-sha",
		"uuid",
		"16-digit-id",
		"20-digit-order",
		"14-digit-long-number",
		"short-price",
		"short-138",
	],
)
def test_cn_mobile_false_positive_matrix_leaves_text_untouched(text: str) -> None:
	assert redact_sensitive_text(text) == text


def test_structured_string_values_are_redacted() -> None:
	value = {
		"email": "a@b.com",
		"phone": "13800138000",
		"note": "联系 a@b.com 或 +86 138 0013 8000",
		"nested": [{"contact": "138-0013-8000"}],
	}

	assert redact_sensitive(value) == {
		"email": "[REDACTED]",
		"phone": "[REDACTED]",
		"note": "联系 [REDACTED] 或 [REDACTED]",
		"nested": [{"contact": "[REDACTED]"}],
	}


def test_structured_json_numbers_are_not_rewritten_to_strings() -> None:
	"""数值型 ID / 时间戳不参与值形态脱敏，保持原类型与原值。"""
	value = {
		"timestamp": 1703126024,
		"epoch_ms": 1700000000000,
		"phone_like_id": 13800138000,
		"date": 20261221,
	}

	redacted = redact_sensitive(value)

	assert redacted == value
	assert all(type(redacted[key]) is int for key in value)


def test_envelope_error_details_redact_pii() -> None:
	"""审计复现：details 里的 email/phone 不再原样进入 JSON stdout。"""
	wire = envelope_error(
		"probe",
		code="NETWORK_ERROR",
		message="请求失败",
		details={"email": "a@b.com", "phone": "13800138000", "note": "call 138-0013-8000"},
	)

	payload = json.loads(wire)
	assert payload["error"]["details"] == {
		"email": "[REDACTED]",
		"phone": "[REDACTED]",
		"note": "call [REDACTED]",
	}
	assert "a@b.com" not in wire
	assert "13800138000" not in wire
	assert "138-0013-8000" not in wire


def test_envelope_error_message_redacts_email_in_posix_path() -> None:
	"""错误文案里的 --data-dir / -o 路径不能把用户名中的邮箱带进 JSON。"""
	wire = envelope_error(
		"probe",
		code="INVALID_PARAM",
		message="必须是目录路径，'/tmp/alice@example.com' 已存在且不是目录",
	)

	assert "alice@example.com" not in wire
	assert "/tmp/[REDACTED]" in json.loads(wire)["error"]["message"]


def test_cli_error_envelope_redacts_email_in_data_dir_path(tmp_path) -> None:
	"""真实 CLI 启动期参数错误同样在 stdout 信封里遮蔽路径邮箱。"""
	occupied = tmp_path / "alice@example.com"
	occupied.write_text("not a directory", encoding="utf-8")

	result = CliRunner().invoke(cli, ["--data-dir", str(occupied), "status"])

	assert result.exit_code == 1
	payload = json.loads(result.output)
	assert payload["ok"] is False
	assert payload["error"]["code"] == "INVALID_PARAM"
	assert "alice@example.com" not in result.output
	assert f"{tmp_path}/[REDACTED]" in payload["error"]["message"]


def test_envelope_success_data_redacts_pii() -> None:
	wire = envelope_success(
		"probe",
		{"email": "a@b.com", "phone": "13800138000"},
		identity=identity_for_name("status"),
	)

	payload = json.loads(wire)
	assert payload["ok"] is True
	assert payload["data"] == {"email": "[REDACTED]", "phone": "[REDACTED]"}


def test_logger_redacts_pii(capsys: pytest.CaptureFixture[str]) -> None:
	"""审计复现：Logger 复用 redact_sensitive_text，stderr 不再出现原值。"""
	Logger("info").info("candidate email=a@b.com phone=13800138000")

	err = capsys.readouterr().err
	assert "candidate email=[REDACTED] phone=[REDACTED]" in err
	assert "a@b.com" not in err
	assert "13800138000" not in err


def test_logger_keeps_vcs_remote_intact(capsys: pytest.CaptureFixture[str]) -> None:
	Logger("info").info("git clone git@github.com:org/repo.git")

	err = capsys.readouterr().err
	assert "git@github.com:org/repo.git" in err


@pytest.mark.parametrize(
	"text",
	[
		"email=a@b.com phone=13800138000",
		"mailto:someone@example.com",
		"call +86 138 0013 8000 now",
		"token=abc123 candidate a@b.com 138-0013-8000",
		"https://example.com/users/@me v1.2.3 125d4fd73a609ba08c6cf770d28d05536dc6e441",
	],
)
def test_redaction_is_idempotent(text: str) -> None:
	once = redact_sensitive_text(text)
	assert redact_sensitive_text(once) == once


def test_combined_with_credential_rules_produces_no_garbage() -> None:
	"""PII 规则与既有凭据规则串联后仍是完整键值对，不留半个占位符。"""
	assert (
		redact_sensitive_text("token=abc123 email=a@b.com phone=13800138000")
		== "token=[REDACTED] email=[REDACTED] phone=[REDACTED]"
	)
	assert (
		redact_sensitive_text("Authorization: Bearer eyJ.payload.sig，然后 email=a@b.com")
		== "Authorization: [REDACTED]，然后 email=[REDACTED]"
	)


def test_redaction_placeholder_is_stable_and_never_reparsed() -> None:
	"""``[REDACTED]`` 自身不含 @/手机号形态，二次处理不会叠加占位符。"""
	assert redact_sensitive_text("[REDACTED]@proxy.example") == "[REDACTED]@proxy.example"
	assert redact_sensitive_text("[REDACTED]") == "[REDACTED]"
	assert "[[REDACTED]]" not in redact_sensitive_text(redact_sensitive_text("email=a@b.com"))


def test_multiline_text_does_not_cross_line_boundaries() -> None:
	"""手机号分隔符不接受换行，避免把相邻行拼成一个号码。"""
	text = "138\n0013\n8000"
	assert redact_sensitive_text(text) == text


def test_no_pii_leaves_text_byte_identical() -> None:
	text = "订单 12345678901234567890 已创建，时间戳 1703126024，commit 125d4fd7"
	assert redact_sensitive_text(text) == text
