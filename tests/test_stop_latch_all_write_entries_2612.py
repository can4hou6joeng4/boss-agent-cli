"""停止闩锁的持久化熔断与所有写入口共用判定（Issue #2612）。"""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from click.testing import CliRunner

from boss_agent_cli.automation.storage import AutomationStore
from boss_agent_cli.main import cli
from boss_agent_cli.output import Logger
from boss_agent_cli.wizard.actions import ActionContext, DEFAULT_ACTIONS
from boss_agent_cli.wizard.runner import WorkflowActionError

FRIEND_ID = 10001


def _open_state_breaker(data_dir: Path) -> None:
	directory = data_dir / "automation"
	directory.mkdir(parents=True, exist_ok=True)
	(directory / "state.json").write_text(
		json.dumps({"autonomy": {"circuit_breaker": {"open": True, "reason": "ACCOUNT_RISK"}}}),
		encoding="utf-8",
	)


#: 每个招聘写入口对应的模块与 argv：闩锁打开时都必须在取凭据 / 建平台之前返回。
_WRITE_COMMANDS: dict[str, tuple[str, list[str]]] = {
	"location": (
		"boss_agent_cli.commands.recruiter.location",
		["hr", "location", str(FRIEND_ID)],
	),
	"collect": (
		"boss_agent_cli.commands.recruiter.collect",
		["hr", "collect", "--geek-id", "geek-1", "--security-id", "security-1", "--yes"],
	),
	"request-resume": (
		"boss_agent_cli.commands.recruiter.request_resume",
		["hr", "request-resume", str(FRIEND_ID)],
	),
	"reply": (
		"boss_agent_cli.commands.recruiter.reply",
		["hr", "reply", str(FRIEND_ID), "您好"],
	),
	"greet": (
		"boss_agent_cli.commands.recruiter.recommendations",
		[
			"hr", "greet", "--geek-id", "geek-1", "--job-id", "job-1",
			"--expect-id", "expect-1", "--lid", "lid-1", "--security-id", "security-1",
			"--message", "您好", "--yes",
		],
	),
	"accept-resume": (
		"boss_agent_cli.commands.recruiter.accept_resume",
		["hr", "accept-resume", str(FRIEND_ID), "--message-id", "9001", "--yes"],
	),
	"resume": (
		"boss_agent_cli.commands.recruiter.resume",
		["hr", "resume", "geek-1", "--job-id", "job-1", "--security-id", "security-1"],
	),
	"jobs-online": (
		"boss_agent_cli.commands.recruiter.jobs",
		["hr", "jobs", "online", "job-1"],
	),
	"jobs-offline": (
		"boss_agent_cli.commands.recruiter.jobs",
		["hr", "jobs", "offline", "job-1"],
	),
}


def _invoke_cli(data_dir: Path, command: str, extra: list[str] | None = None) -> dict:
	module, args = _WRITE_COMMANDS[command]
	with patch(module + ".AuthManager") as auth, patch(module + ".get_recruiter_platform_instance") as factory:
		result = CliRunner().invoke(
			cli, ["--data-dir", str(data_dir), "--json", *args, *(extra or [])]
		)
	assert result.exit_code == 1, result.output
	auth.assert_not_called()
	factory.assert_not_called()
	return json.loads(result.output)


@pytest.mark.parametrize("command", sorted(_WRITE_COMMANDS))
def test_persisted_breaker_blocks_recruiter_write_commands(tmp_path: Path, command: str) -> None:
	_open_state_breaker(tmp_path)
	assert not (tmp_path / "automation" / "stop.json").exists()

	payload = _invoke_cli(tmp_path, command)

	assert payload["error"]["code"] == "CIRCUIT_BREAKER_OPEN"
	assert "ACCOUNT_RISK" in payload["error"]["message"]
	# 恢复契约与 hr location / request-resume 同口径：机器下一步只读，
	# 会关闭熔断的 --resume 只出现在人工指引里（Issue #1520 / #3058）。
	assert "--role recruiter" in payload["error"]["recovery_action"]
	next_actions = payload["hints"]["next_actions"]
	assert next_actions
	assert any("agent stats" in item for item in next_actions)
	assert not any("agent run --resume" in item for item in next_actions)
	assert any("agent run --resume" in item for item in payload["hints"]["operator_actions"])


@pytest.mark.parametrize("command", ["greet", "accept-resume", "collect"])
def test_stop_switch_blocks_write_preview_too(tmp_path: Path, command: str) -> None:
	"""--dry-run 不发请求，但与 hr location 同口径：停止期间连预览也不放行。"""
	AutomationStore(tmp_path).request_stop("manual-stop")

	payload = _invoke_cli(tmp_path, command, ["--dry-run"])

	assert payload["error"]["code"] == "CIRCUIT_BREAKER_OPEN"
	assert "manual-stop" in payload["error"]["message"]


def test_corrupt_state_is_fail_closed_without_creating_directories(tmp_path: Path) -> None:
	directory = tmp_path / "automation"
	directory.mkdir()
	(directory / "state.json").write_text('{"autonomy": {"circuit_breaker": {"open": "yes"}}}', encoding="utf-8")

	reason = AutomationStore.stop_reason_for(tmp_path)

	assert reason is not None
	assert "state.json" in reason


def test_wizard_write_action_is_blocked_by_stop_latch(tmp_path: Path) -> None:
	AutomationStore(tmp_path).request_stop("manual-stop")
	platform = MagicMock()
	factory = MagicMock()
	factory.return_value.__enter__.return_value = platform
	context = ActionContext(
		data_dir=tmp_path,
		platform="zhipin",
		role="recruiter",
		logger=Logger("error"),
		recruiter_factory=factory,
	)

	with pytest.raises(WorkflowActionError) as caught:
		DEFAULT_ACTIONS["recruiter_request_resume"](context, {"friend_id": FRIEND_ID}, {})

	assert caught.value.code == "CIRCUIT_BREAKER_OPEN"
	assert "manual-stop" in str(caught.value)
	platform.exchange_request_by_friend.assert_not_called()


def test_wizard_write_action_is_blocked_by_persisted_breaker(tmp_path: Path) -> None:
	_open_state_breaker(tmp_path)
	platform = MagicMock()
	factory = MagicMock()
	factory.return_value.__enter__.return_value = platform
	context = ActionContext(
		data_dir=tmp_path,
		platform="zhipin",
		role="recruiter",
		logger=Logger("error"),
		recruiter_factory=factory,
	)

	with pytest.raises(WorkflowActionError) as caught:
		DEFAULT_ACTIONS["recruiter_request_resume"](context, {"friend_id": FRIEND_ID}, {})

	assert caught.value.code == "CIRCUIT_BREAKER_OPEN"
	platform.exchange_request_by_friend.assert_not_called()
