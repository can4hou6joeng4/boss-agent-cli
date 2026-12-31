"""求职者 greet 响应保守分类：code=0 的额度上限与开聊提醒不能当成功。

覆盖单条 ``greet``、批量 ``batch-greet`` 与向导 ``candidate_greet``：
- 嵌套 toast / chatRemindDialog 的额度上限 → ``GREET_LIMIT``，释放预约并停批；
- ``chatRemindDialog`` /「开聊提醒」且无发送成功证据 → ``ACTION_UNCONFIRMED``，
  保留本地预约，后续调用不重发；
- 普通成功 toast、无这些信号的 code=0 与畸形结构保持原行为且不泄漏结构化载荷。
"""

from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from click.testing import CliRunner

from boss_agent_cli.main import cli
from boss_agent_cli.output import Logger
from boss_agent_cli.platforms.zhipin import BossPlatform
from boss_agent_cli.wizard.actions import ActionContext, DEFAULT_ACTIONS
from boss_agent_cli.wizard.runner import WorkflowActionError

_LIMIT_RESPONSE: dict[str, Any] = {
	"code": 0,
	"zpData": {"bizData": {"toast": "今日主动沟通人数已达上限"}},
}
_DIALOG_RESPONSE: dict[str, Any] = {
	"code": 0,
	"zpData": {"bizData": {"chatRemindDialog": {"title": "开聊提醒", "content": "点击继续"}}},
}
_SUCCESS_RESPONSE: dict[str, Any] = {
	"code": 0,
	"zpData": {"bizData": {"toast": "打招呼成功"}},
}
_RAW_JOB: dict[str, Any] = {
	"encryptJobId": "job-1",
	"securityId": "sec-1",
	"jobName": "后端开发",
	"brandName": "TestCo",
	"salaryDesc": "20K",
	"cityName": "北京",
	"jobExperience": "3-5年",
	"jobDegree": "本科",
	"bossName": "张",
	"bossTitle": "HR",
}


def _platform(
	responses: list[dict[str, Any]] | None = None,
	*,
	greet_response: dict[str, Any] | None = None,
	jobs: list[dict[str, Any]] | None = None,
) -> tuple[BossPlatform, MagicMock]:
	client = MagicMock()
	if responses is not None:
		client.greet.side_effect = [dict(item) for item in responses]
	else:
		client.greet.return_value = dict(greet_response or _SUCCESS_RESPONSE)
	client.search_jobs.return_value = {"code": 0, "zpData": {"jobList": jobs or []}}
	return BossPlatform(client), client


@contextmanager
def _patched_greet():
	with (
		patch("boss_agent_cli.commands.greet.AuthManager"),
		patch("boss_agent_cli.commands.greet.get_platform_instance") as factory,
	):
		yield factory


def _invoke(tmp_path: Path, platform: BossPlatform, *args: str):
	with _patched_greet() as factory:
		factory.return_value.__enter__.return_value = platform
		factory.return_value.__exit__.return_value = None
		return CliRunner().invoke(cli, ["--json", "--data-dir", str(tmp_path), *args])


def _claims(tmp_path: Path) -> list[tuple[Any, ...]]:
	db = tmp_path / "cache" / "boss_agent.db"
	with sqlite3.connect(db) as conn:
		return conn.execute("SELECT job_id, action, status FROM candidate_action_claims").fetchall()


# ── 单条 greet ─────────────────────────────────────────────────────


def test_greet_nested_toast_limit_returns_greet_limit_and_releases_claim(tmp_path: Path) -> None:
	platform, client = _platform(greet_response=_LIMIT_RESPONSE)

	result = _invoke(tmp_path, platform, "greet", "sec-1", "job-1")

	assert result.exit_code == 1, result.output
	error = json.loads(result.stdout)["error"]
	assert error["code"] == "GREET_LIMIT"
	assert error["recoverable"] is False
	assert error["message"] == "今日主动沟通人数已达上限"
	assert "不要自动重发" in error["recovery_action"]
	assert not error.get("details", {}).get("outcome_unknown")
	client.greet.assert_called_once()
	assert _claims(tmp_path) == []


def test_greet_chat_remind_dialog_keeps_pending_and_never_resends(tmp_path: Path) -> None:
	platform, client = _platform(responses=[_DIALOG_RESPONSE, _SUCCESS_RESPONSE])

	first = _invoke(tmp_path, platform, "greet", "sec-1", "job-1")
	assert first.exit_code == 1, first.output
	error = json.loads(first.stdout)["error"]
	assert error["code"] == "ACTION_UNCONFIRMED"
	assert error["recoverable"] is False
	assert error["details"]["outcome_unknown"] is True
	assert error["details"]["replay_safe"] is False
	assert "chat" in error["recovery_action"]
	client.greet.assert_called_once()
	assert _claims(tmp_path) == [("job-1", "greet", "pending")]

	second = _invoke(tmp_path, platform, "greet", "sec-1", "job-1")
	assert second.exit_code == 1, second.output
	assert json.loads(second.stdout)["error"]["code"] == "ACTION_UNCONFIRMED"
	client.greet.assert_called_once()
	assert _claims(tmp_path) == [("job-1", "greet", "pending")]


def test_greet_normal_success_toast_is_unchanged(tmp_path: Path) -> None:
	platform, client = _platform(greet_response=_SUCCESS_RESPONSE)

	result = _invoke(tmp_path, platform, "greet", "sec-1", "job-1")

	assert result.exit_code == 0, result.output
	body = json.loads(result.stdout)
	assert body["ok"] is True
	assert body["data"]["message"] == "打招呼成功"
	client.greet.assert_called_once()
	assert _claims(tmp_path) == [("job-1", "greet", "sent")]


def test_greet_structured_toast_dict_is_not_serialized_or_treated_as_signal(tmp_path: Path) -> None:
	response = {
		"code": 0,
		"zpData": {"bizData": {"toast": {"token": "SECRET"}, "unknown": "SECRET"}},
	}
	platform, client = _platform(greet_response=response)

	result = _invoke(tmp_path, platform, "greet", "sec-1", "job-1")

	assert result.exit_code == 0, result.output
	assert "SECRET" not in result.output
	assert json.loads(result.stdout)["ok"] is True
	client.greet.assert_called_once()


# ── batch-greet ───────────────────────────────────────────────────


def test_batch_greet_nested_toast_limit_stops_batch_and_releases_claim(tmp_path: Path) -> None:
	platform, client = _platform(
		greet_response=_LIMIT_RESPONSE,
		jobs=[dict(_RAW_JOB)],
	)

	result = _invoke(tmp_path, platform, "batch-greet", "golang", "--count", "1")

	assert result.exit_code == 1, result.output
	body = json.loads(result.stdout)
	error = body["error"]
	assert error["code"] == "GREET_LIMIT"
	assert error["recoverable"] is False
	assert error["details"]["stopped_reason"] == "GREET_LIMIT"
	assert error["details"]["total_greeted"] == 0
	assert error["details"]["failed"][0]["job_id"] == "job-1"
	assert error["details"]["failed"][0]["error"] == "GREET_LIMIT"
	client.greet.assert_called_once()
	assert _claims(tmp_path) == []


def test_batch_greet_chat_remind_dialog_is_unconfirmed_and_keeps_pending(tmp_path: Path) -> None:
	platform, client = _platform(
		greet_response=_DIALOG_RESPONSE,
		jobs=[dict(_RAW_JOB)],
	)

	result = _invoke(tmp_path, platform, "batch-greet", "golang", "--count", "1")

	assert result.exit_code == 1, result.output
	error = json.loads(result.stdout)["error"]
	assert error["code"] == "ACTION_UNCONFIRMED"
	assert error["recoverable"] is False
	assert error["details"]["outcome_unknown"] is True
	assert error["details"]["replay_safe"] is False
	assert error["details"]["unconfirmed"]["job_id"] == "job-1"
	assert error["details"]["unconfirmed"]["status"] == "unconfirmed"
	client.greet.assert_called_once()
	assert _claims(tmp_path) == [("job-1", "greet", "pending")]


def test_batch_greet_normal_success_toast_is_unchanged(tmp_path: Path) -> None:
	platform, client = _platform(
		greet_response=_SUCCESS_RESPONSE,
		jobs=[dict(_RAW_JOB)],
	)

	result = _invoke(tmp_path, platform, "batch-greet", "golang", "--count", "1")

	assert result.exit_code == 0, result.output
	body = json.loads(result.stdout)
	assert body["ok"] is True
	assert body["data"]["total_greeted"] == 1
	client.greet.assert_called_once()
	assert _claims(tmp_path) == [("job-1", "greet", "sent")]


# ── 向导 candidate_greet ──────────────────────────────────────────


def _action_context(tmp_path: Path, platform: BossPlatform) -> ActionContext:
	return ActionContext(
		data_dir=tmp_path,
		platform="zhipin",
		role="candidate",
		logger=Logger(),
		candidate_factory=lambda *args: platform,
	)


def test_wizard_candidate_greet_chat_remind_dialog_is_unconfirmed(tmp_path: Path) -> None:
	platform, client = _platform(greet_response=_DIALOG_RESPONSE)
	context = _action_context(tmp_path, platform)

	with pytest.raises(WorkflowActionError) as excinfo:
		DEFAULT_ACTIONS["candidate_greet"](context, {"security_id": "sec-1", "job_id": "job-1"}, {})

	assert excinfo.value.code == "ACTION_UNCONFIRMED"
	assert excinfo.value.replay_safe is False
	assert excinfo.value.recoverable is False
	client.greet.assert_called_once()
	assert _claims(tmp_path) == [("job-1", "greet", "pending")]


def test_wizard_candidate_greet_nested_limit_releases_claim(tmp_path: Path) -> None:
	platform, client = _platform(greet_response=_LIMIT_RESPONSE)
	context = _action_context(tmp_path, platform)

	with pytest.raises(WorkflowActionError) as excinfo:
		DEFAULT_ACTIONS["candidate_greet"](context, {"security_id": "sec-1", "job_id": "job-1"}, {})

	assert excinfo.value.code == "GREET_LIMIT"
	assert excinfo.value.recoverable is False
	assert "不要自动重发" in excinfo.value.recovery_action
	client.greet.assert_called_once()
	assert _claims(tmp_path) == []
