"""自动化读取失败按平台码分类，不再统一兜成可重试 NETWORK_ERROR（Issue #3176）。

- 认证族（401 / 7）→ AuthRequired / TokenRefreshFailed（恢复指引 boss login）；
- 限流（9）→ PlatformRateLimitError；
- 确定性拒绝（121 → INVALID_PARAM、端点迁移）→ 带 code 的自动化读取异常，
  命令层按错误码登记表输出信封；
- 5xx / 未知码保持可重试 RuntimeError（既有语义）。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from click.testing import CliRunner

from boss_agent_cli.api.client import PlatformRateLimitError
from boss_agent_cli.auth.manager import AuthRequired
from boss_agent_cli.automation import boss_adapter as boss_adapter_module
from boss_agent_cli.automation.boss_adapter import BossRecruiterAutomationPlatform
from boss_agent_cli.main import cli


class _Recruiter:
	def __init__(self, payload: dict[str, Any]) -> None:
		self.payload = payload

	def greet_list(self, page: int = 1, job_id: str | None = None) -> dict[str, Any]:
		return dict(self.payload)

	def friend_list(
		self, page: int = 1, label_id: int = 0, job_id: str | None = None
	) -> dict[str, Any]:
		return dict(self.payload)

	def chat_history(
		self, gid: int, *, count: int = 20, max_msg_id: int | None = None
	) -> dict[str, Any]:
		return dict(self.payload)

	def send_message_by_friend(self, friend_id: int, content: str) -> dict[str, Any]:
		return dict(self.payload)

	def exchange_request_by_friend(
		self, friend_id: int, exchange_type: int
	) -> dict[str, Any]:
		return dict(self.payload)


class _ParsingRecruiter(_Recruiter):
	def __init__(self, payload: dict[str, Any], unified: str) -> None:
		super().__init__(payload)
		self.unified = unified

	def parse_error(self, response: dict[str, Any]) -> tuple[str, str]:
		return self.unified, str(response.get("message", ""))


def _payload(code: Any, message: str = "平台错误") -> dict[str, Any]:
	return {"code": code, "message": message, "zpData": {}}


def _read_error(code: Any, unified: str | None = None) -> BaseException:
	recruiter = _ParsingRecruiter(_payload(code), unified) if unified else _Recruiter(_payload(code))
	adapter = BossRecruiterAutomationPlatform(recruiter)
	with pytest.raises(Exception) as exc_info:  # noqa: B017 - 未修复源码抛裸 RuntimeError
		adapter.scan_conversations(["新招呼"], 20)
	return exc_info.value


@pytest.mark.parametrize(
	("code", "unified"),
	[pytest.param(401, None, id="http-401-fallback"), pytest.param(7, "AUTH_REQUIRED", id="code-7")],
)
def test_auth_read_failure_raises_auth_required(code: int, unified: str | None) -> None:
	assert isinstance(_read_error(code, unified), AuthRequired)


def test_token_refresh_failure_raises_token_refresh_failed() -> None:
	from boss_agent_cli.auth.manager import TokenRefreshFailed

	# 37 会先被 raise_platform_risk_response 收口；这里验证分类器返回
	# TOKEN_REFRESH_FAILED 时适配器按登录恢复语义抛类型化异常。
	assert isinstance(_read_error(999, "TOKEN_REFRESH_FAILED"), TokenRefreshFailed)


def test_rate_limited_read_failure_raises_rate_limit() -> None:
	assert isinstance(_read_error(9, "RATE_LIMITED"), PlatformRateLimitError)


def test_deterministic_read_rejection_carries_code() -> None:
	error = _read_error(121, "INVALID_PARAM")

	error_cls = getattr(boss_adapter_module, "AutomationPlatformReadError", None)
	assert error_cls is not None, "缺少带 code 的自动化读取异常"
	assert isinstance(error, error_cls)
	assert error.code == "INVALID_PARAM"


def test_deprecated_endpoint_read_failure_carries_code() -> None:
	error = _read_error(121, "ENDPOINT_DEPRECATED")

	assert getattr(error, "code", None) == "ENDPOINT_DEPRECATED"


def test_unknown_read_failure_stays_retryable_runtime_error() -> None:
	error = _read_error(500)

	assert isinstance(error, RuntimeError)
	assert not isinstance(error, (AuthRequired, PlatformRateLimitError))


def _run_cli(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, adapter) -> dict[str, Any]:
	monkeypatch.setattr(
		"boss_agent_cli.commands.agent.build_automation_adapter",
		lambda *args, **kwargs: adapter,
	)
	result = CliRunner().invoke(
		cli,
		["--data-dir", str(tmp_path), "--json", "--role", "recruiter", "agent", "run"],
	)
	assert result.exit_code == 1, result.output
	return json.loads(result.output)


def test_cli_reports_auth_required_instead_of_network_error(
	tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
	payload = _run_cli(
		tmp_path,
		monkeypatch,
		BossRecruiterAutomationPlatform(_Recruiter(_payload(401, "平台认证已失效，请重新登录"))),
	)

	assert payload["error"]["code"] == "AUTH_REQUIRED"
	assert payload["error"]["recoverable"] is True
	assert "login" in payload["error"]["recovery_action"]
	assert payload["error"]["code"] != "NETWORK_ERROR"


def test_cli_reports_invalid_param_as_not_recoverable(
	tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
	payload = _run_cli(
		tmp_path,
		monkeypatch,
		BossRecruiterAutomationPlatform(_ParsingRecruiter(_payload(121), "INVALID_PARAM")),
	)

	assert payload["error"]["code"] == "INVALID_PARAM"
	assert payload["error"]["recoverable"] is False


def test_cli_reports_rate_limited(
	tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
	payload = _run_cli(
		tmp_path,
		monkeypatch,
		BossRecruiterAutomationPlatform(_ParsingRecruiter(_payload(9), "RATE_LIMITED")),
	)

	assert payload["error"]["code"] == "RATE_LIMITED"
	assert "等待" in payload["error"]["recovery_action"]
