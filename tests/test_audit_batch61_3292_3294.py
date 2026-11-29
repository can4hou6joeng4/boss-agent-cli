"""Issue #3292–#3294：写后异常与熔断恢复指引边界。"""

from __future__ import annotations

import contextlib
import io
import json
from pathlib import Path
from typing import Any
from unittest.mock import patch

import click
import httpx
import pytest
from click.testing import CliRunner

from boss_agent_cli import display
from boss_agent_cli.api.request_budget import RequestBudgetExceeded
from boss_agent_cli.display import handle_auth_errors
from boss_agent_cli.main import cli


class _WritePlatform:
	def __init__(self, exc: BaseException) -> None:
		self.exc = exc

	def __enter__(self) -> "_WritePlatform":
		return self

	def __exit__(self, *_args: Any) -> bool:
		return False

	def send_message_by_friend(self, *_args: Any, **_kwargs: Any) -> None:
		raise self.exc

	def exchange_contact(self, *_args: Any, **_kwargs: Any) -> None:
		raise self.exc


def _invoke(data_dir: Path, *args: str) -> Any:
	return CliRunner().invoke(cli, ["--json", "--data-dir", str(data_dir), *args])


def test_hr_reply_write_timeout_is_unconfirmed_not_retryable(tmp_path: Path) -> None:
	data_dir = tmp_path / "data"
	timeout = httpx.ReadTimeout("read timed out after send")
	with patch("boss_agent_cli.commands.recruiter.reply.AuthManager"), patch(
		"boss_agent_cli.commands.recruiter.reply.get_recruiter_platform_instance",
		return_value=_WritePlatform(timeout),
	):
		result = _invoke(data_dir, "hr", "reply", "123", "hello")

	assert result.exit_code == 1
	payload = json.loads(result.stdout)
	assert payload["error"]["code"] == "ACTION_UNCONFIRMED"
	assert payload["error"]["recoverable"] is False
	assert payload["error"]["details"]["outcome_unknown"] is True
	assert payload["error"]["details"]["replay_safe"] is False
	assert any("hr chatmsg 123" in action for action in payload["hints"]["next_actions"])
	assert all("--role recruiter" not in action for action in payload["hints"]["next_actions"])


def test_exchange_write_timeout_uses_candidate_side_recovery(tmp_path: Path) -> None:
	data_dir = tmp_path / "data"
	timeout = httpx.ReadTimeout("read timed out after send")
	friend = {"name": "候选人A", "securityId": "sec-001", "uid": "uid-001"}
	with patch("boss_agent_cli.commands.exchange.AuthManager"), patch(
		"boss_agent_cli.commands.exchange.get_platform_instance",
		return_value=_WritePlatform(timeout),
	), patch(
		"boss_agent_cli.commands.exchange.resolve_friend_or_emit", return_value=friend
	), patch(
		"boss_agent_cli.commands.exchange.current_friend_uid_or_emit", return_value="uid-001"
	), patch(
		"boss_agent_cli.commands.exchange.current_friend_security_id_or_emit", return_value="sec-001"
	):
		result = _invoke(data_dir, "exchange", "sec-001", "--type", "phone")

	assert result.exit_code == 1
	payload = json.loads(result.stdout)
	assert payload["error"]["code"] == "ACTION_UNCONFIRMED"
	assert payload["error"]["recoverable"] is False
	assert payload["error"]["details"]["outcome_unknown"] is True
	assert payload["error"]["details"]["replay_safe"] is False
	assert all("hr chatmsg" not in action for action in payload["hints"]["next_actions"])
	assert any(action.endswith(" chat") for action in payload["hints"]["next_actions"])
	assert "先到 BOSS 直聘会话页核对" in payload["hints"]["operator_actions"][0]


@click.command("demo")
@click.pass_context
@handle_auth_errors("chatmsg")
def _budget_demo(ctx: click.Context) -> None:
	raise RequestBudgetExceeded("熔断已打开", code="CIRCUIT_BREAKER_OPEN")


def _run_budget_error(data_dir: Path, role: str, json_mode: bool) -> tuple[str, str]:
	ctx = click.Context(
		_budget_demo,
		obj={"role": role, "data_dir": data_dir, "platform": "zhipin", "json_output": json_mode},
	)
	out, err = io.StringIO(), io.StringIO()
	console = display._SanitizingConsole(file=err, emoji=False)
	with contextlib.redirect_stdout(out), patch.object(display, "console", console), patch.object(
		display, "is_json_mode", return_value=json_mode
	), ctx:
		with pytest.raises(SystemExit):
			_budget_demo.callback()
	return out.getvalue(), err.getvalue()


@pytest.mark.parametrize("role", ["candidate", "recruiter"])
def test_circuit_breaker_recovery_follows_run_role(tmp_path: Path, role: str) -> None:
	data_dir = tmp_path / "data"
	out, _tty = _run_budget_error(data_dir, role, True)
	payload = json.loads(out)
	assert payload["error"]["code"] == "CIRCUIT_BREAKER_OPEN"

	hints = payload["hints"]
	actions = [*hints["next_actions"], *hints["operator_actions"], payload["error"]["recovery_action"]]
	assert all(f"--data-dir {data_dir}" in action for action in actions)
	assert all("agent run --resume" in action or "agent stats" in action for action in actions)
	if role == "recruiter":
		assert all("--role recruiter" in action for action in actions)
	else:
		assert all("--role recruiter" not in action for action in actions)

	_tty_out, tty_err = _run_budget_error(data_dir, role, False)
	assert "recovery:" in tty_err
	assert ("--role recruiter" in tty_err) is (role == "recruiter")
