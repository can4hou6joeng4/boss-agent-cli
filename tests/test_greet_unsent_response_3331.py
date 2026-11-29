"""单条 greet 的响应级「确定未发出」证据必须走可重试契约（Issue #3331）。

`classify_platform_response` 已把严格的
`__cli_error_details__.request_sent=False` 判为 retryable，`run_candidate_action`
也随之释放预约；但 `greet` 命令的失败分支只按错误码把 NETWORK_ERROR 统一
升级成 ACTION_UNCONFIRMED，信封与本地状态自相矛盾：本地允许重发，Agent 却
被告知「勿直接重试」。全部离线：平台与登录态都是 mock。
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any
from unittest.mock import patch

from click.testing import CliRunner

from boss_agent_cli.main import cli

_NOT_SENT: dict[str, Any] = {
	"code": -1,
	"message": "浏览器通道在请求发出前中断",
	"zpData": {},
	"__cli_error_code__": "NETWORK_ERROR",
	"__cli_error_details__": {"outcome": "not_sent", "request_sent": False, "replay_safe": True},
}


class _FakePlatform:
	name = "zhipin"

	def __init__(self, responses: list[dict[str, Any]]):
		self.responses = list(responses)
		self.greet_calls = 0

	def __enter__(self):
		return self

	def __exit__(self, *args):
		return None

	def is_success(self, response):
		return response.get("code") in (0, 200)

	def parse_error(self, response):
		return response.get("__cli_error_code__", "UNKNOWN"), response.get("message", "")

	def unwrap_data(self, response):
		return response.get("zpData")

	def greet(self, security_id, job_id, message=""):
		self.greet_calls += 1
		return self.responses.pop(0)


def _invoke(tmp_path: Path, *args: str):
	return CliRunner().invoke(cli, ["--json", "--data-dir", str(tmp_path), *args])


def _claims(tmp_path: Path) -> list[tuple[Any, ...]]:
	db = tmp_path / "cache" / "boss_agent.db"
	with sqlite3.connect(db) as conn:
		return conn.execute("SELECT job_id, action, status FROM candidate_action_claims").fetchall()


@patch("boss_agent_cli.commands.greet.require_compliance_allowed", return_value=True)
@patch("boss_agent_cli.commands.greet.get_platform_instance")
@patch("boss_agent_cli.commands.greet.AuthManager")
def test_greet_provably_unsent_is_retryable_and_releases_claim(
	mock_auth_cls, mock_platform_cls, mock_compliance, tmp_path
) -> None:
	platform = _FakePlatform([dict(_NOT_SENT), {"code": 0, "zpData": {}}])
	mock_platform_cls.return_value.__enter__.return_value = platform

	failed = _invoke(tmp_path, "greet", "sid-x", "job-x")
	assert failed.exit_code == 1, failed.output
	error = json.loads(failed.output)["error"]
	assert error["code"] == "NETWORK_ERROR"
	assert error["recoverable"] is True
	assert error["details"]["request_sent"] is False
	assert not error["details"].get("outcome_unknown")
	assert _claims(tmp_path) == []

	succeeded = _invoke(tmp_path, "greet", "sid-x", "job-x")
	assert succeeded.exit_code == 0, succeeded.output
	assert json.loads(succeeded.output)["ok"] is True
	assert platform.greet_calls == 2
	assert _claims(tmp_path) == [("job-x", "greet", "sent")]
