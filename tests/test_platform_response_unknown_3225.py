"""平台响应无法判定时按结果未知处理（Issue #3225）。

布尔 ``code`` 的响应在平台层被描述为「无法判定操作结果」并按不可恢复的
``INTERNAL_ERROR`` 上报。预约与重放两层都必须与 ``UNKNOWN`` / ``NETWORK_ERROR``
同口径：保留 pending、禁止 ``--resume`` 重放写步骤。
"""

import json
from contextlib import contextmanager
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from click.testing import CliRunner

from boss_agent_cli.cache.store import CacheStore
from boss_agent_cli.main import cli
from boss_agent_cli.services.candidate_actions import (
	classify_platform_response,
	run_candidate_action,
	was_provably_unsent,
)
from boss_agent_cli.wizard.actions import _unwrap
from boss_agent_cli.wizard.runner import WorkflowActionError


def _db(tmp_path) -> Any:
	return tmp_path / "cache" / "boss_agent.db"


def _platform(*, code: Any, message: str = "") -> MagicMock:
	platform = MagicMock()
	platform.is_success.side_effect = lambda response: response.get("code") == 0
	platform.parse_error.side_effect = lambda response: (
		("INTERNAL_ERROR", "平台响应的 code 不是状态码（布尔值），无法判定操作结果")
		if response.get("code") is True
		else ("INVALID_PARAM", message or "参数错误")
	)
	platform.unwrap_data.side_effect = lambda response: response.get("zpData")
	platform.__enter__ = lambda self: self
	platform.__exit__ = lambda self, *args: None
	return platform


def test_classify_bool_code_response_is_unknown() -> None:
	platform = _platform(code=True)
	assert classify_platform_response(platform, {"code": True, "message": ""}) == "unknown"


def test_classify_deterministic_rejection_stays_retryable() -> None:
	platform = _platform(code=4001)
	assert classify_platform_response(platform, {"code": 4001}) == "retryable"


def test_run_candidate_action_keeps_pending_on_bool_code(tmp_path) -> None:
	"""平台已说「无法判定」，预约必须保留：同职位下一次调用按结果未知拦下。"""
	platform = _platform(code=True)
	with CacheStore(_db(tmp_path)) as cache:
		result = run_candidate_action(
			cache,
			security_id="sec-1",
			job_id="job-1",
			action="greet",
			send=lambda: {"code": True},
			classify=lambda response: classify_platform_response(platform, response),
		)
		assert result == {"code": True}
		assert cache.claim_candidate_action("sec-1", "job-1", "greet") == "pending"


def test_run_candidate_action_releases_on_deterministic_rejection(tmp_path) -> None:
	platform = _platform(code=4001)
	with CacheStore(_db(tmp_path)) as cache:
		run_candidate_action(
			cache,
			security_id="sec-1",
			job_id="job-1",
			action="greet",
			send=lambda: {"code": 4001},
			classify=lambda response: classify_platform_response(platform, response),
		)
		assert cache.claim_candidate_action("sec-1", "job-1", "greet") is None


def test_was_provably_unsent_rejects_internal_error() -> None:
	"""INTERNAL_ERROR 的结果未知：即使 replay_safe=True 也不能当成未发出。"""
	exc = WorkflowActionError("INTERNAL_ERROR", "无法判定操作结果", replay_safe=True)
	assert was_provably_unsent(exc) is False


def test_was_provably_unsent_keeps_existing_typed_rejection_contract() -> None:
	exc = WorkflowActionError("INVALID_PARAM", "参数错误", replay_safe=True)
	assert was_provably_unsent(exc) is True


@pytest.mark.parametrize(("write", "expected"), [(True, False), (False, True)])
def test_unwrap_write_with_bool_code_is_not_replay_safe(write: bool, expected: bool) -> None:
	platform = _platform(code=True)
	with pytest.raises(WorkflowActionError) as caught:
		_unwrap(platform, {"code": True}, "打招呼失败", write=write)
	assert caught.value.code == "INTERNAL_ERROR"
	assert caught.value.replay_safe is expected


def _greet_platform() -> MagicMock:
	platform = _platform(code=True)
	platform.greet.return_value = {"code": True}
	return platform


@contextmanager
def _patched(module: str, platform: MagicMock):
	with (
		patch(f"boss_agent_cli.commands.{module}.AuthManager"),
		patch(f"boss_agent_cli.commands.{module}.get_platform_instance") as factory,
	):
		factory.return_value.__enter__ = lambda self: platform
		factory.return_value.__exit__ = lambda self, *args: None
		yield


def _invoke(module: str, platform: MagicMock, tmp_path, args: list[str]):
	with _patched(module, platform):
		return CliRunner().invoke(cli, ["--data-dir", str(tmp_path), "--json", *args])


def test_cli_greet_bool_code_reports_internal_error_and_keeps_claim(tmp_path) -> None:
	platform = _greet_platform()

	first = _invoke("greet", platform, tmp_path, ["greet", "sec-1", "job-1"])

	assert first.exit_code == 1, first.output
	body = json.loads(first.stdout)
	assert body["error"]["code"] == "INTERNAL_ERROR"
	assert body["error"]["recoverable"] is False
	platform.greet.assert_called_once_with("sec-1", "job-1", "")

	second = _invoke("greet", platform, tmp_path, ["greet", "sec-1", "job-1"])

	assert second.exit_code == 1, second.output
	assert json.loads(second.stdout)["error"]["code"] == "ACTION_UNCONFIRMED"
	assert platform.greet.call_count == 1
