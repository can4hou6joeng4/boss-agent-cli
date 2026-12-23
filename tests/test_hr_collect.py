"""招聘者收藏推荐牛人：只覆盖已核实的加入收藏协议。

写响应内嵌 5xx 与 HTTP 503 都按结果未知处理：不可重试，也不把聊天记录当成
收藏是否生效的证据。
"""

from __future__ import annotations

import json
import shlex
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import httpx
import pytest
from click.testing import CliRunner

from boss_agent_cli.api.client import AccountRiskError, EnvironmentRiskError, EnvironmentRiskLockedError
from boss_agent_cli.api.recruiter_endpoints import BOSS_USER_MARK_ADD_URL
from boss_agent_cli.api.recruiter_client import RecruiterAuthError
from boss_agent_cli.main import cli
from boss_agent_cli.platforms.zhipin_recruiter import BossRecruiterPlatform


def _invoke(data_dir: Path, *args: str):
	return CliRunner().invoke(cli, ["--data-dir", str(data_dir), "--json", *args])


def test_collect_dry_run_does_not_touch_platform(tmp_path: Path) -> None:
	with patch("boss_agent_cli.commands.recruiter.collect.AuthManager") as auth, patch(
		"boss_agent_cli.commands.recruiter.collect.get_recruiter_platform_instance"
	) as factory:
		result = _invoke(
			tmp_path,
			"hr", "collect", "--geek-id", "geek-1", "--security-id", "security-1", "--dry-run",
		)

	assert result.exit_code == 0, result.output
	payload = json.loads(result.output)
	assert payload["command"] == "hr.collect"
	assert payload["data"]["dry_run"] is True
	assert payload["data"]["collected"] is False
	assert payload["data"]["mark_type"] == 5
	assert "security_id" not in payload["data"]
	auth.assert_not_called()
	factory.assert_not_called()


def test_collect_requires_explicit_approval(tmp_path: Path) -> None:
	with patch("boss_agent_cli.commands.recruiter.collect.AuthManager") as auth:
		result = _invoke(tmp_path, "hr", "collect", "--geek-id", "geek-1", "--security-id", "security-1")

	assert result.exit_code == 1, result.output
	payload = json.loads(result.output)
	assert payload["error"]["code"] == "CONFIRMATION_REQUIRED"
	auth.assert_not_called()


def test_collect_rejects_blank_ids_before_login(tmp_path: Path) -> None:
	with patch("boss_agent_cli.commands.recruiter.collect.AuthManager") as auth:
		result = _invoke(tmp_path, "hr", "collect", "--geek-id", "  ", "--security-id", "security-1", "--yes")

	assert result.exit_code == 1, result.output
	assert json.loads(result.output)["error"]["code"] == "INVALID_PARAM"
	auth.assert_not_called()


def test_collect_posts_verified_form_once(tmp_path: Path) -> None:
	platform = MagicMock()
	platform.is_success.return_value = True
	factory = MagicMock()
	factory.return_value.__enter__.return_value = platform
	client = MagicMock()
	client.collect_geek.return_value = {"code": 0, "zpData": {}}

	with patch("boss_agent_cli.commands.recruiter.collect.AuthManager"), patch(
		"boss_agent_cli.commands.recruiter.collect.get_recruiter_platform_instance", factory
	):
		from boss_agent_cli.platforms.zhipin_recruiter import BossRecruiterPlatform

		platform.collect_geek.side_effect = lambda geek_id, security_id: BossRecruiterPlatform(client).collect_geek(
			geek_id, security_id
		)
		result = _invoke(
			tmp_path,
			"hr", "collect", "--geek-id", " geek-1 ", "--security-id", " security-1 ", "--yes",
		)

	assert result.exit_code == 0, result.output
	payload = json.loads(result.output)
	assert payload["data"]["collected"] is True
	assert "security-1" not in result.output
	client.collect_geek.assert_called_once_with("geek-1", "security-1")


def test_collect_client_uses_mark_add_without_retry() -> None:
	from boss_agent_cli.api.recruiter_client import BossRecruiterClient

	client = BossRecruiterClient.__new__(BossRecruiterClient)
	seen: dict[str, object] = {}

	def _request(method: str, url: str, *, data: dict[str, str], retry: bool) -> dict[str, int]:
		seen.update(method=method, url=url, data=data, retry=retry)
		return {"code": 0}

	client._request = _request  # type: ignore[method-assign]
	assert client.collect_geek("geek-1", "security-1") == {"code": 0}
	assert seen == {
		"method": "POST",
		"url": BOSS_USER_MARK_ADD_URL,
		"data": {"markType": "5", "encryptMarkId": "geek-1", "securityId": "security-1"},
		"retry": False,
	}
	assert BOSS_USER_MARK_ADD_URL.endswith("/wapi/zprelation/userMark/add")


def _failing_platform(response: dict[str, Any]) -> MagicMock:
	platform = MagicMock()
	real = BossRecruiterPlatform(MagicMock())
	platform.is_success.side_effect = real.is_success
	platform.parse_error.side_effect = real.parse_error
	platform.collect_geek.return_value = response
	return platform


def _collect(tmp_path: Path, platform: MagicMock):
	with (
		patch("boss_agent_cli.commands.recruiter.collect.AuthManager"),
		patch("boss_agent_cli.commands.recruiter.collect.get_recruiter_platform_instance") as factory,
	):
		factory.return_value.__enter__.return_value = platform
		return CliRunner().invoke(
			cli,
			[
				"--data-dir", str(tmp_path), "--json",
				"hr", "collect", "--geek-id", "geek-1", "--security-id", "security-1", "--yes",
			],
		)


def _assert_unconfirmed(payload: dict[str, Any]) -> None:
	error = payload["error"]
	assert error["code"] == "ACTION_UNCONFIRMED"
	assert error["recoverable"] is False
	assert error["details"]["collected"] is None
	assert error["details"]["replay_safe"] is False
	assert error["details"]["outcome_unknown"] is True
	assert "收藏星标" in error["recovery_action"]
	text = json.dumps(payload, ensure_ascii=False)
	assert "chatmsg" not in text
	assert "重试" not in error["recovery_action"].replace("不要直接重试", "")


def test_post_dispatch_runtime_error_is_unconfirmed_and_not_retryable(tmp_path: Path) -> None:
	platform = MagicMock()
	platform.collect_geek.side_effect = RuntimeError("fixture-secret")

	result = _collect(tmp_path, platform)

	assert result.exit_code == 1, result.output
	payload = json.loads(result.output)
	_assert_unconfirmed(payload)
	assert "next_actions" not in payload["hints"]
	assert platform.collect_geek.call_count == 1
	assert "fixture-secret" not in result.output


def test_post_dispatch_response_classification_error_is_unconfirmed(tmp_path: Path) -> None:
	"""响应已经返回后，分类函数抛错同样不能再落成可重试的 NETWORK_ERROR。"""
	platform = MagicMock()
	platform.collect_geek.return_value = {"code": 0}
	platform.is_success.side_effect = RuntimeError("fixture-secret")

	result = _collect(tmp_path, platform)

	assert result.exit_code == 1, result.output
	payload = json.loads(result.output)
	_assert_unconfirmed(payload)
	assert "next_actions" not in payload["hints"]
	assert platform.collect_geek.call_count == 1
	assert "fixture-secret" not in result.output


def test_post_dispatch_error_parse_failure_is_unconfirmed(tmp_path: Path) -> None:
	"""平台错误响应解析失败也属于派发后的结果未知，不能提示重试。"""
	platform = MagicMock()
	platform.collect_geek.return_value = {"code": 999, "message": "unknown"}
	platform.is_success.return_value = False
	platform.parse_error.side_effect = RuntimeError("fixture-secret")

	result = _collect(tmp_path, platform)

	assert result.exit_code == 1, result.output
	payload = json.loads(result.output)
	_assert_unconfirmed(payload)
	assert "next_actions" not in payload["hints"]
	assert platform.collect_geek.call_count == 1
	assert "fixture-secret" not in result.output


def _browser_navigation_error() -> Exception:
	from boss_agent_cli.api.browser_client import BrowserNavigationError

	return BrowserNavigationError(
		"https://www.zhipin.com/",
		attempts=2,
		timeout_ms=1000,
		channel="headless",
	)


def _browser_source_unavailable() -> Exception:
	from boss_agent_cli.api.browser_source import POLICIES, BrowserSourceUnavailable

	return BrowserSourceUnavailable(POLICIES["stored-cookie"], attempted=("cdp",))


def _proxy_configuration_error() -> Exception:
	from boss_agent_cli.api.proxy import ProxyConfigurationError

	return ProxyConfigurationError("HTTPS_PROXY")


def _browser_kernel_missing() -> Exception:
	return RuntimeError("Executable doesn't exist at /fixture/chromium")


@pytest.mark.parametrize(
	("factory", "expected_code"),
	[
		(_browser_source_unavailable, "CDP_UNAVAILABLE"),
		(_proxy_configuration_error, "INVALID_PARAM"),
		(_browser_navigation_error, "BROWSER_NAV_TIMEOUT"),
		(_browser_kernel_missing, "BROWSER_KERNEL_MISSING"),
	],
	ids=["source-unavailable", "proxy-config", "navigation", "kernel-missing"],
)
def test_predispatch_failures_are_not_misreported_as_unconfirmed(
	tmp_path: Path, factory: Any, expected_code: str
) -> None:
	"""收藏请求确定未发出时，必须输出真实错误码而不是 ACTION_UNCONFIRMED。"""
	platform = MagicMock()
	platform.collect_geek.side_effect = factory()

	result = _collect(tmp_path, platform)

	assert result.exit_code == 1, result.output
	error = json.loads(result.output)["error"]
	assert error["code"] == expected_code
	assert error["code"] != "ACTION_UNCONFIRMED"
	assert platform.collect_geek.call_count == 1


@pytest.mark.parametrize(
	("error", "expected_code"),
	[
		(AccountRiskError("fixture-secret"), "ACCOUNT_RISK"),
		(EnvironmentRiskError("fixture-secret"), "ENVIRONMENT_RISK"),
	],
	ids=["account-risk", "environment-risk"],
)
def test_risk_error_after_dispatch_marks_outcome_unknown(
	tmp_path: Path, error: Exception, expected_code: str
) -> None:
	"""平台响应已发出后命中风控：结果未知、不可重放。"""
	platform = MagicMock()
	platform.collect_geek.side_effect = error

	result = _collect(tmp_path, platform)

	assert result.exit_code == 1, result.output
	payload = json.loads(result.output)
	envelope = payload["error"]
	assert envelope["code"] == expected_code
	assert envelope["recoverable"] is False
	assert envelope["details"]["collected"] is None
	assert envelope["details"]["outcome_unknown"] is True
	assert envelope["details"]["replay_safe"] is False
	assert "停止" in envelope["recovery_action"]
	assert "重试" not in envelope["recovery_action"]
	assert any(
		"收藏星标" in action and "不要自动重试" in action
		for action in payload["hints"]["operator_actions"]
	)
	assert "fixture-secret" not in result.output


def test_local_risk_lock_preserves_request_sent_evidence(tmp_path: Path) -> None:
	"""本地风险锁在发送前拒绝时不能被伪造成结果未知。"""
	platform = MagicMock()
	platform.collect_geek.side_effect = EnvironmentRiskLockedError(details={"request_sent": False})

	result = _collect(tmp_path, platform)

	assert result.exit_code == 1, result.output
	payload = json.loads(result.output)
	envelope = payload["error"]
	assert envelope["code"] == "ENVIRONMENT_RISK_LOCKED"
	assert envelope["details"]["request_sent"] is False
	assert "outcome_unknown" not in envelope["details"]
	assert "replay_safe" not in envelope["details"]


def test_recruiter_auth_error_maps_to_auth_required_with_data_dir_login(tmp_path: Path) -> None:
	platform = MagicMock()
	platform.collect_geek.side_effect = RecruiterAuthError("fixture-secret")

	result = _collect(tmp_path, platform)

	assert result.exit_code == 1, result.output
	payload = json.loads(result.output)
	error = payload["error"]
	assert error["code"] == "AUTH_REQUIRED"
	assert error["recoverable"] is True
	assert shlex.split(error["recovery_action"]) == [
		"boss", "--data-dir", str(tmp_path.resolve()), "login",
	]
	assert payload["hints"]["next_actions"] == [error["recovery_action"]]
	assert platform.collect_geek.call_count == 1
	assert "fixture-secret" not in result.output


@pytest.mark.parametrize(
	("response", "expected_code"),
	[
		({"code": 31, "message": "环境异常"}, "ENVIRONMENT_RISK"),
		({"code": 36, "message": "账号风险"}, "ACCOUNT_RISK"),
		({"code": 999, "message": "未知响应"}, "UNKNOWN"),
	],
)
def test_risk_and_unknown_platform_errors_keep_collect_outcome_unknown(
	tmp_path: Path, response: dict[str, Any], expected_code: str
) -> None:
	platform = _failing_platform(dict(response))
	result = _collect(tmp_path, platform)

	assert result.exit_code == 1, result.output
	error = json.loads(result.output)["error"]
	assert error["code"] == expected_code
	assert error["recoverable"] is False
	assert error["details"]["collected"] is None
	assert error["details"]["outcome_unknown"] is True
	assert error["details"]["replay_safe"] is False
	assert "security-1" not in result.output


@pytest.mark.parametrize(
	"response",
	[
		{"code": 500, "message": "服务暂时不可用"},
		{"code": "500", "message": "服务暂时不可用"},
		{"status": 502, "message": "网关错误"},
	],
)
def test_embedded_5xx_is_unconfirmed_and_not_retryable(tmp_path: Path, response: dict[str, Any]) -> None:
	platform = _failing_platform(dict(response))
	result = _collect(tmp_path, platform)

	assert result.exit_code == 1, result.output
	_assert_unconfirmed(json.loads(result.output))
	assert platform.collect_geek.call_count == 1
	assert "security-1" not in result.output


def test_response_code_503_points_at_the_official_star_not_chat_history(tmp_path: Path) -> None:
	"""响应体里的业务码 503 与下面的 HTTP 状态 503 不是同一条分类路径。"""
	platform = _failing_platform({"code": 503, "message": "服务不可用"})
	result = _collect(tmp_path, platform)

	assert result.exit_code == 1, result.output
	payload = json.loads(result.output)
	_assert_unconfirmed(payload)
	actions = payload["hints"]["operator_actions"]
	assert actions
	assert all("星标" in action for action in actions)
	assert "next_actions" not in payload["hints"]


def test_http_503_uses_status_error_path_and_marks_outcome_unknown(tmp_path: Path) -> None:
	"""真实 HTTP 503 走 raise_for_status，而不是把响应字典里的 code 当业务码。"""
	from boss_agent_cli.api.recruiter_client import BossRecruiterClient

	seen: list[httpx.Request] = []

	def handler(request: httpx.Request) -> httpx.Response:
		seen.append(request)
		return httpx.Response(503, text="unavailable")

	auth = MagicMock()
	auth.get_token.return_value = {"cookies": {}, "stoken": "s", "user_agent": "UA"}
	auth.data_dir = None
	client = BossRecruiterClient(auth, delay=(0, 0))
	client._throttle.wait = lambda: None  # type: ignore[method-assign]
	client._throttle.mark = lambda: None  # type: ignore[method-assign]
	http_client = httpx.Client(
		transport=httpx.MockTransport(handler),
		base_url="https://www.zhipin.com",
	)
	client._get_client = lambda: http_client  # type: ignore[method-assign]
	try:
		result = _collect(tmp_path, BossRecruiterPlatform(client))
	finally:
		http_client.close()

	assert result.exit_code == 1, result.output
	assert len(seen) == 1
	assert seen[0].method == "POST"
	assert seen[0].url.path == "/wapi/zprelation/userMark/add"
	_assert_unconfirmed(json.loads(result.output))
	assert "security-1" not in result.output


@pytest.mark.parametrize("code", [9, "9"], ids=["int", "str"])
def test_post_dispatch_rate_limit_is_unconfirmed_not_retryable(tmp_path: Path, code: int | str) -> None:
	"""写派发后命中限流（Issue #3573）：即使响应没带传输层标记，也不能报成可重试。

	业务码 9（整数 / 字符串形态）经 parse_error 落成 RATE_LIMITED。收藏是已派发的
	写请求：服务端可能已收到收藏请求，命令层必须按结果未知收口（ACTION_UNCONFIRMED
	+ outcome_unknown / replay_safe=false），不能给出「等待后重试」诱导 Agent 重放。
	"""
	platform = _failing_platform({"code": code, "message": "操作过于频繁，请稍后重试"})
	result = _collect(tmp_path, platform)

	assert result.exit_code == 1, result.output
	_assert_unconfirmed(json.loads(result.output))
	assert platform.collect_geek.call_count == 1
	assert "security-1" not in result.output


@pytest.mark.parametrize("status", [200, 429], ids=["body", "http"])
def test_real_client_rate_limit_after_dispatch_is_unconfirmed(tmp_path: Path, status: int) -> None:
	"""真实 BossRecruiterClient 链路：收藏写派发后命中限流，信封按结果未知收口。

	HTTP 429 与响应体业务码 9 都算派发后限流；两种形态下平台侧都可能已收到收藏
	请求，不能报成可重试的 RATE_LIMITED（Issue #3573 / #3541 同口径）。
	"""
	from boss_agent_cli.api.recruiter_client import BossRecruiterClient

	seen: list[httpx.Request] = []

	def handler(request: httpx.Request) -> httpx.Response:
		seen.append(request)
		return httpx.Response(status, json={"code": 9, "message": "操作过于频繁", "zpData": {}})

	auth = MagicMock()
	auth.get_token.return_value = {"cookies": {}, "stoken": "s", "user_agent": "UA"}
	auth.data_dir = None
	client = BossRecruiterClient(auth, delay=(0, 0))
	client._throttle.wait = lambda: None  # type: ignore[method-assign]
	client._throttle.mark = lambda: None  # type: ignore[method-assign]
	http_client = httpx.Client(
		transport=httpx.MockTransport(handler),
		base_url="https://www.zhipin.com",
	)
	client._get_client = lambda: http_client  # type: ignore[method-assign]
	try:
		result = _collect(tmp_path, BossRecruiterPlatform(client))
	finally:
		http_client.close()

	assert result.exit_code == 1, result.output
	assert len(seen) == 1
	assert seen[0].method == "POST"
	assert seen[0].url.path == "/wapi/zprelation/userMark/add"
	_assert_unconfirmed(json.loads(result.output))
	assert "security-1" not in result.output


@pytest.mark.parametrize(
	("code", "expected_code"),
	[(31, "ENVIRONMENT_RISK"), (36, "ACCOUNT_RISK"), (999, "UNKNOWN")],
	ids=["env", "account", "unknown"],
)
def test_rate_limit_guard_does_not_disturb_risk_and_unknown_outcomes(
	tmp_path: Path, code: int, expected_code: str
) -> None:
	"""限流收口分支不能破坏风控 / 未识别响应的既有结果未知路径（Issue #3573）。"""
	platform = _failing_platform({"code": code, "message": "平台响应"})
	result = _collect(tmp_path, platform)

	assert result.exit_code == 1, result.output
	error = json.loads(result.output)["error"]
	assert error["code"] == expected_code
	assert error["recoverable"] is False
	assert error["details"]["collected"] is None
	assert error["details"]["outcome_unknown"] is True
	assert error["details"]["replay_safe"] is False
	assert platform.collect_geek.call_count == 1
