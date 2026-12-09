"""平台错误 details 不得覆盖写操作的结果未知契约（Issue #3319–#3320）。"""

from __future__ import annotations

import json

import click
import pytest
from click.testing import CliRunner

from boss_agent_cli.display import handle_platform_error_output
from boss_agent_cli.output import envelope_error


class _Platform:
	def __init__(self, code: str) -> None:
		self.code = code

	def parse_error(self, response):
		return self.code, "平台错误原因"


def _platform_envelope(code: str, details: dict, *, command: str = "hr reply") -> dict:
	def callback() -> None:
		handle_platform_error_output(
			None,
			command,
			_Platform(code),
			{"error": {"details": details}},
			fallback_message="兜底原因",
		)

	result = CliRunner().invoke(click.Command("probe", callback=callback))
	assert result.exit_code == 1, result.output
	return json.loads(result.output)


def test_platform_details_cannot_mark_action_unconfirmed_replayable() -> None:
	payload = _platform_envelope("ACTION_UNCONFIRMED", {"replay_safe": True})

	error = payload["error"]
	assert error["code"] == "ACTION_UNCONFIRMED"
	assert error["recoverable"] is False
	assert error["details"]["replay_safe"] is False
	assert error["details"]["outcome_unknown"] is True
	assert "核对" in error["recovery_action"]


def test_write_network_error_with_unknown_outcome_is_not_retryable() -> None:
	payload = _platform_envelope("NETWORK_ERROR", {"outcome_unknown": True})

	error = payload["error"]
	assert error["code"] == "ACTION_UNCONFIRMED"
	assert error["recoverable"] is False
	assert error["details"]["replay_safe"] is False
	assert error["details"]["outcome_unknown"] is True
	assert "核对" in error["recovery_action"]


def test_explicit_caller_override_still_wins() -> None:
	payload = json.loads(
		envelope_error(
			"hr",
			code="ACTION_UNCONFIRMED",
			message="读取被中断",
			details={"replay_safe": True, "outcome_unknown": False},
		)
	)

	assert payload["error"]["details"]["replay_safe"] is True
	assert payload["error"]["details"]["outcome_unknown"] is False


@pytest.mark.parametrize("degraded", [False, True])
@pytest.mark.parametrize(("remote", "local", "expected"), [
	({}, {}, {"outcome_unknown": True, "replay_safe": False}),
	({"request_sent": False, "outcome": "not_sent", "outcome_unknown": False, "replay_safe": True},
	 {}, {"outcome_unknown": True, "replay_safe": False}),
	({"request_sent": False, "replay_safe": True}, {"request_sent": True},
	 {"request_sent": True, "outcome_unknown": True, "replay_safe": False}),
	({"request_sent": True, "outcome_unknown": True, "replay_safe": False},
	 {"request_sent": False, "replay_safe": True}, {"request_sent": False, "replay_safe": True}),
])
def test_write_error_evidence_sources(degraded, remote, local, expected) -> None:
	response = {"error": {"details": {**remote, "stage": "test"}}, "__cli_error_details__": local}

	def callback() -> None:
		handle_platform_error_output(
			None, "hr reply", _Platform("NETWORK_ERROR"), response, write_response=True,
			fallback_message="错误", extra_hints={"bad": b"x"} if degraded else None,
		)

	result = CliRunner().invoke(click.Command("probe", callback=callback))
	assert result.exit_code == 1
	error = json.loads(result.output)["error"]
	if degraded:
		assert error["code"] == "INTERNAL_ERROR"
		assert error["details"] == expected
	else:
		assert error["code"] == ("NETWORK_ERROR" if local.get("request_sent") is False else "ACTION_UNCONFIRMED")
		assert error["details"] == {**expected, "stage": "test"}
