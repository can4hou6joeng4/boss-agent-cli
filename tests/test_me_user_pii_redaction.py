"""`me --section user` 的个人信息出口掩码（Issue #3562）。

出口脱敏只按凭据键名匹配，``name`` / ``phone`` / ``email`` 会原样进入成功
信封与终端。这里确认两条出口都只输出 [REDACTED]，且不把 ``identity`` 这类
正常身份字段一并遮掉。
"""

import io
import json
from pathlib import Path
from unittest.mock import patch

import pytest
from click.testing import CliRunner, Result
from rich.console import Console

from boss_agent_cli import display
from boss_agent_cli.main import cli

_USER = {
	"name": "合成姓名",
	"email": "synthetic@example.invalid",
	"phone": "13800000000",
	"identity": 0,
	"tinyAvatar": "https://example.invalid/avatar/42.png",
}


def _invoke(data_dir: Path, *args: str) -> Result:
	with patch("boss_agent_cli.commands.me.AuthManager"), patch(
		"boss_agent_cli.commands.me.get_platform_instance",
	) as platform_cls:
		platform = platform_cls.return_value
		platform.__enter__ = lambda self: self
		platform.__exit__ = lambda self, *exc: None
		platform.user_info.return_value = {"code": 0, "zpData": _USER}
		platform.is_success.side_effect = lambda response: response["code"] == 0
		platform.unwrap_data.side_effect = lambda response: response["zpData"]
		return CliRunner().invoke(cli, ["--data-dir", str(data_dir), *args])


def _tty(monkeypatch: pytest.MonkeyPatch) -> io.StringIO:
	stream = io.StringIO()
	monkeypatch.setattr(display, "console", Console(file=stream, width=160, emoji=False))
	monkeypatch.setattr(display, "is_json_mode", display.json_forced)
	return stream


def test_me_user_json_redacts_pii_and_keeps_identity(tmp_path: Path) -> None:
	result = _invoke(tmp_path, "--json", "me", "--section", "user")

	assert result.exit_code == 0, result.output
	user = json.loads(result.stdout)["data"]["user"]
	assert user["name"] == "[REDACTED]"
	assert user["email"] == "[REDACTED]"
	assert user["phone"] == "[REDACTED]"
	assert user["avatar"] == "[REDACTED]"
	# identity 是平台身份枚举，不参与个人信息掩码。
	assert user["identity"] == 0
	for value in ("合成姓名", "synthetic@example.invalid", "13800000000", "avatar/42.png"):
		assert value not in result.stdout


def test_me_user_tty_redacts_pii(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
	stream = _tty(monkeypatch)
	result = _invoke(tmp_path, "me", "--section", "user")

	assert result.exit_code == 0, result.output or repr(result.exception)
	assert result.stdout == ""
	out = stream.getvalue()
	assert "user" in out
	assert out.count("[REDACTED]") >= 4
	for value in ("合成姓名", "synthetic@example.invalid", "13800000000", "avatar/42.png"):
		assert value not in out


@pytest.mark.parametrize(
	("field", "value"),
	[("name", ""), ("email", None), ("phone", "   "), ("avatar", "")],
	ids=["empty-name", "null-email", "blank-phone", "empty-avatar"],
)
def test_me_user_empty_pii_does_not_claim_hidden_value(
	tmp_path: Path, field: str, value: str | None,
) -> None:
	with patch("boss_agent_cli.commands.me.AuthManager"), patch(
		"boss_agent_cli.commands.me.get_platform_instance",
	) as platform_cls:
		platform = platform_cls.return_value
		platform.__enter__ = lambda self: self
		platform.__exit__ = lambda self, *exc: None
		platform.user_info.return_value = {"code": 0, "zpData": {field: value}}
		platform.is_success.side_effect = lambda response: response["code"] == 0
		platform.unwrap_data.side_effect = lambda response: response["zpData"]
		result = CliRunner().invoke(
			cli, ["--data-dir", str(tmp_path), "--json", "me", "--section", "user"],
		)

	assert result.exit_code == 0, result.output
	user = json.loads(result.stdout)["data"]["user"]
	# 平台没给值 / 给了空串时保持原样，不伪造成「有值但被隐藏」。
	assert user[field] == value
