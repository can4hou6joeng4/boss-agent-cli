"""Issue #3240：浏览器派发前本地错误必须携带 request_sent=False 证据。"""

from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from click.testing import CliRunner

from boss_agent_cli.api.browser_client import BrowserSession
from boss_agent_cli.cache.store import CacheStore
from boss_agent_cli.main import cli
from boss_agent_cli.services.candidate_actions import (
	candidate_action_provably_unsent,
	exception_reports_request_unsent,
	run_candidate_action,
)


def _claim_state(tmp_path: Path, job_id: str) -> str | None:
	connection = sqlite3.connect(tmp_path / "cache" / "boss_agent.db")
	try:
		row = connection.execute(
			"SELECT status FROM candidate_action_claims WHERE job_id = ? AND action = 'greet'", (job_id,)
		).fetchone()
	finally:
		connection.close()
	return str(row[0]) if row is not None else None


def _pre_dispatch_sqlite_error(error: BaseException) -> BaseException:
	"""构造一个在 Runtime.evaluate 之前失败的浏览器会话，返回实际抛出的异常。"""
	session = BrowserSession(cookies={}, user_agent="")
	session._is_cdp = True
	session._started = True
	session._page_ready = True
	session._page = MagicMock()
	session._page.url = "https://www.zhipin.com/web/geek/chat"
	session._throttle = MagicMock()

	@contextmanager
	def failing_window():
		raise error
		yield  # pragma: no cover

	budget = MagicMock()
	budget.attempt.return_value = failing_window()
	session._request_budget = budget

	with pytest.raises(type(error)) as exc_info:
		session.request("POST", "https://www.zhipin.com/wapi/zpgeek/friend/add.json")
	return exc_info.value


def test_browser_local_error_keeps_unsent_evidence() -> None:
	cause = sqlite3.OperationalError("database is locked")

	raised = _pre_dispatch_sqlite_error(cause)

	# #2437 的恢复语义仍在：抛出的还是原始 sqlite3 异常，不是 NETWORK_ERROR。
	assert isinstance(raised, sqlite3.OperationalError)
	assert exception_reports_request_unsent(raised) is True
	assert candidate_action_provably_unsent(raised) is True


def test_provably_unsent_error_releases_claim(tmp_path: Path) -> None:
	raised = _pre_dispatch_sqlite_error(sqlite3.OperationalError("database is locked"))

	with CacheStore(tmp_path / "cache" / "boss_agent.db") as cache:
		with pytest.raises(sqlite3.OperationalError):
			run_candidate_action(
				cache, security_id="sec-1", job_id="job-1", action="greet",
				send=lambda: (_ for _ in ()).throw(raised),
			)

	assert _claim_state(tmp_path, "job-1") is None


def test_unmarked_sqlite_error_after_dispatch_still_blocks(tmp_path: Path) -> None:
	# 派发之后才发生的同类本地异常没有 request_sent 证据，必须保留 pending。
	error: Any = sqlite3.OperationalError("database is locked")

	assert candidate_action_provably_unsent(error) is False
	with CacheStore(tmp_path / "cache" / "boss_agent.db") as cache:
		with pytest.raises(sqlite3.OperationalError):
			run_candidate_action(
				cache, security_id="sec-2", job_id="job-2", action="greet",
				send=lambda: (_ for _ in ()).throw(error),
			)

	assert _claim_state(tmp_path, "job-2") == "pending"


def test_cli_does_not_report_unconfirmed_for_unsent_local_error(tmp_path: Path) -> None:
	raised = _pre_dispatch_sqlite_error(sqlite3.OperationalError("database is locked"))

	with patch("boss_agent_cli.commands.greet.AuthManager"), patch(
		"boss_agent_cli.commands.greet.get_platform_instance"
	) as factory:
		platform = factory.return_value.__enter__.return_value
		platform.greet.side_effect = raised
		result = CliRunner().invoke(cli, ["--json", "--data-dir", str(tmp_path), "greet", "sec-3", "job-3"])

	assert result.exit_code == 1, result.output
	envelope = json.loads(result.stdout)
	assert envelope["ok"] is False
	assert envelope["error"]["code"] != "ACTION_UNCONFIRMED"
	assert envelope["error"].get("details", {}).get("outcome_unknown") is not True
	assert _claim_state(tmp_path, "job-3") is None
