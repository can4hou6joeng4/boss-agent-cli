"""发布后审计回归：摘要身份、旧快照基线、招聘者写结果边界（Issue #3287–#3290）。"""

from __future__ import annotations

import json
import sqlite3
from datetime import date, timedelta
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import httpx
from click.testing import CliRunner

from boss_agent_cli.main import cli
from boss_agent_cli.output import Logger
from boss_agent_cli.services.chat_snapshot import save_snapshot_and_diff


def test_chat_summary_normalizes_friend_uid_before_sender_comparison(tmp_path: Path) -> None:
	with (
		patch("boss_agent_cli.commands.chat_summary.AuthManager"),
		patch("boss_agent_cli.commands.chat_summary.get_platform_instance") as factory,
	):
		platform = factory.return_value
		platform.__enter__ = lambda self: self
		platform.__exit__ = lambda self, *a: None
		platform.unwrap_data.side_effect = lambda response: response.get("zpData") or {}
		platform.is_success.side_effect = lambda response: response.get("code", 0) in (0, 200)
		platform.friend_list.return_value = {"zpData": {"result": [{
			"name": "张HR", "securityId": "sec-001", "uid": " 7 ", "brandName": "TestCo",
		}]}}
		platform.chat_history.return_value = {"zpData": {"messages": [
			{"from": {"uid": " 7 ", "name": "张HR"}, "text": "你好", "time": 1700000001000},
		]}}
		result = CliRunner().invoke(
			cli, ["--json", "--data-dir", str(tmp_path), "chat-summary", "sec-001"]
		)
	assert result.exit_code == 0, result.stdout
	data = json.loads(result.stdout)["data"]
	assert data["stage"] == "reply_needed"
	assert data["pending_action"] == "reply"
	assert "需要回复对方最新消息" in data["risk_flags"]


def test_old_snapshot_without_uid_is_not_a_complete_baseline(tmp_path: Path) -> None:
	yesterday = (date.today() - timedelta(days=1)).isoformat()
	(tmp_path / f"{yesterday}.json").write_text(json.dumps([
		{"security_id": "s1", "name": "A", "unread": 0},
	], ensure_ascii=False))
	(tmp_path / f"{yesterday}.meta").write_text(json.dumps({"complete": True}))

	result = save_snapshot_and_diff(
		str(tmp_path),
		[{"uid": 1, "security_id": "rot", "name": "A", "unread": 0}],
		Logger("error"),
		complete=True,
	)
	assert result["baseline_complete"] is False
	assert result["added"] == []
	assert result["removed"] == []


def test_hr_resume_exchange_timeout_is_not_auto_retryable(tmp_path: Path) -> None:
	platform = MagicMock()
	platform.exchange_request_by_friend.side_effect = httpx.ReadTimeout("timed out")
	with (
		patch("boss_agent_cli.commands.recruiter.resume.AuthManager"),
		patch("boss_agent_cli.commands.recruiter.resume.get_recruiter_platform_instance") as factory,
	):
		factory.return_value.__enter__.return_value = platform
		result = CliRunner().invoke(
			cli,
			["--json", "--role", "recruiter", "--data-dir", str(tmp_path),
			 "hr", "resume", "--friend-id", "12", "--exchange"],
		)
	assert result.exit_code == 1, result.stdout
	envelope = json.loads(result.stdout)
	error = envelope["error"]
	assert error["code"] == "ACTION_UNCONFIRMED"
	assert error["recoverable"] is False
	assert any("hr chatmsg 12" in action for action in envelope["hints"]["next_actions"])


def _hr_greet_args(tmp_path: Path) -> list[str]:
	return [
		"--data-dir", str(tmp_path), "--json", "hr", "greet",
		"--geek-id", "g", "--job-id", "j", "--expect-id", "e", "--lid", "",
		"--security-id", "s", "--message", "你好", "--yes",
	]


def _invoke_greet(tmp_path: Path, platform: MagicMock) -> tuple[int, dict[str, Any]]:
	with (
		patch("boss_agent_cli.commands.recruiter.recommendations.AuthManager") as auth,
		patch("boss_agent_cli.commands.recruiter.recommendations.get_recruiter_platform_instance") as factory,
	):
		auth.return_value.get_token.return_value = None
		factory.return_value.__enter__.return_value = platform
		result = CliRunner().invoke(cli, _hr_greet_args(tmp_path))
	return result.exit_code, json.loads(result.stdout)


def _greet_status(tmp_path: Path) -> str | None:
	with sqlite3.connect(tmp_path / "cache" / "boss_agent.db") as conn:
		row = conn.execute(
			"SELECT status FROM recruiter_greet_records WHERE geek_id='g' AND job_id='j'"
		).fetchone()
	return None if row is None else str(row[0])


def test_explicit_greet_rejection_releases_claim(tmp_path: Path) -> None:
	failed = MagicMock()
	failed.is_success.return_value = False
	failed.parse_error.return_value = ("AUTH_REQUIRED", "登录态失效")
	failed.start_chat.return_value = {"code": -1, "message": "登录态失效"}
	code, envelope = _invoke_greet(tmp_path, failed)
	assert code == 1
	assert envelope["error"]["code"] == "AUTH_REQUIRED"
	assert _greet_status(tmp_path) is None

	success = MagicMock()
	success.is_success.return_value = True
	success.start_chat.return_value = {"code": 0, "zpData": {}}
	code, envelope = _invoke_greet(tmp_path, success)
	assert code == 0, envelope
	assert envelope["data"]["sent"] is True
	assert success.start_chat.call_count == 1
