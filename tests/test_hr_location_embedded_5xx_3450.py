"""`hr location` 发送响应内嵌 5xx 的重放语义（Issue #3450）。

平台在 HTTP 200 的信封里回传 ``{"code": 500}`` / ``{"status": 502}`` 时，
``classify_platform_error`` 归为 ``NETWORK_ERROR``。``hr location`` 的发送分支
此前把数字 5xx 当成「明确业务失败」：释放本地预约 + 登记表给出「重试」，
Agent 跟随即重发一次可能已生效的地点卡。

本文件钉住：

- 内嵌 5xx 保留 pending，返回不可重试的结果未知，指向 ``hr chatmsg`` 核对；
- 真正的业务失败码（含数字串）仍释放预约；
- ``request_sent=False`` 证据（浏览器写出前中断）按可重试并释放预约。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from click.testing import CliRunner

from boss_agent_cli.cache.store import CacheStore
from boss_agent_cli.commands.recruiter.location import _has_explicit_failure_code
from boss_agent_cli.main import cli
from boss_agent_cli.platforms.zhipin_recruiter import BossRecruiterPlatform

FRIEND_ID = 10001
LOCATION_MODULE = "boss_agent_cli.commands.recruiter.location"


def _platform(response: dict[str, Any]) -> MagicMock:
	platform = MagicMock()
	real = BossRecruiterPlatform(MagicMock())
	platform.is_success.side_effect = real.is_success
	platform.parse_error.side_effect = real.parse_error
	platform.unwrap_data.side_effect = real.unwrap_data
	platform.friend_detail.return_value = {
		"code": 0,
		"zpData": {
			"friendList": [
				{
					"uid": FRIEND_ID,
					"securityId": "conversation-security",
					"jobId": 5566,
					"jobName": "后端工程师",
					"name": "测试候选人",
				}
			]
		},
	}
	platform.send_job_location.return_value = response
	return platform


def _invoke(data_dir: Path, platform: MagicMock) -> Any:
	with (
		patch(LOCATION_MODULE + ".AuthManager"),
		patch(LOCATION_MODULE + ".get_recruiter_platform_instance") as factory,
	):
		factory.return_value.__enter__.return_value = platform
		return CliRunner().invoke(
			cli, ["--data-dir", str(data_dir), "--json", "hr", "location", str(FRIEND_ID), "--yes"]
		)


def _pending(data_dir: Path) -> Any:
	with CacheStore(data_dir / "cache" / "boss_agent.db") as cache:
		return cache.location_send_status(FRIEND_ID)


def _assert_unconfirmed(payload: dict[str, Any]) -> dict[str, Any]:
	error = payload["error"]
	assert error["code"] == "LOCATION_RESULT_UNKNOWN"
	assert error["recoverable"] is False
	remaining = error["recovery_action"]
	for negated in ("不要自动重发", "不要直接重试", "勿直接重试", "不要重试", "勿重试"):
		remaining = remaining.replace(negated, "")
	assert "重试" not in remaining, error["recovery_action"]
	return error


# ── 内嵌 5xx：保留 pending、不可重试 ──────────────────────


@pytest.mark.parametrize(
	"response",
	[
		{"code": 500, "message": "服务暂时不可用"},
		{"code": 502, "message": "网关错误"},
		{"code": "500", "message": "服务暂时不可用"},
		{"code": "502", "message": "网关错误"},
		{"code": "error", "status": 502},
		{"code": "error", "status_code": 503},
		{"status": 502, "message": "网关错误"},
		{"status_code": 503, "message": "网关错误"},
		{"code": 1, "status": 502, "message": "发送失败"},
		{"code": "7", "status_code": "503", "message": "发送失败"},
		{"code": 0, "status": 502, "message": "网关错误"},
	],
)
def test_abnormal_status_keeps_pending_and_is_unconfirmed(
	tmp_path: Path, response: dict[str, Any]
) -> None:
	platform = _platform(dict(response))
	result = _invoke(tmp_path, platform)

	assert result.exit_code == 1, result.stdout
	payload = json.loads(result.stdout)
	_assert_unconfirmed(payload)
	assert any("hr chatmsg" in action for action in payload["hints"]["next_actions"])
	assert platform.send_job_location.call_count == 1
	# 预约必须保留：否则下一次调用不会被重复发送守卫拦住。
	assert _pending(tmp_path) == "pending"


@pytest.mark.parametrize(
	"response",
	[
		{"code": "error"},
		{"code": "发送失败"},
		{"code": 429, "message": "请求频率过高"},
		{"code": "429", "message": "请求频率过高"},
		{"code": 9, "message": "请求频率过高"},
		{"code": "9", "message": "请求频率过高"},
		{"code": -1, "message": "未识别失败"},
		{"code": "-1", "message": "未识别失败"},
		{"code": 10**100, "message": "异常超大业务码"},
		{"code": None},
		{"code": ""},
		{"code": "²"},
		{"code": "1" * 5000},
	],
)
def test_unconfirmed_or_rate_limited_response_keeps_pending(
	tmp_path: Path, response: dict[str, Any]
) -> None:
	platform = _platform(dict(response))
	result = _invoke(tmp_path, platform)

	assert result.exit_code == 1, result.stdout
	_assert_unconfirmed(json.loads(result.stdout))
	assert _pending(tmp_path) == "pending"


def test_http_429_with_code_9_keeps_pending(tmp_path: Path) -> None:
	response = {"code": 9, "status": 429, "message": "请求频率过高"}
	platform = _platform(response)
	result = _invoke(tmp_path, platform)

	assert result.exit_code == 1, result.stdout
	_assert_unconfirmed(json.loads(result.stdout))
	assert _pending(tmp_path) == "pending"


@pytest.mark.parametrize(
	"response",
	[
		{"code": 1, "message": "发送失败"},
		{"code": "1", "message": "发送失败"},
		{"code": 1, "status": 200, "message": "发送失败"},
		{"code": 121, "message": "参数错误"},
		{"code": "121", "message": "参数错误"},
	],
)
def test_explicit_business_failure_still_releases_claim(
	tmp_path: Path, response: dict[str, Any]
) -> None:
	platform = _platform(dict(response))
	result = _invoke(tmp_path, platform)

	assert result.exit_code == 1, result.stdout
	# 真正的业务失败：可以再次尝试，预约释放。
	with CacheStore(tmp_path / "cache" / "boss_agent.db") as cache:
		assert cache.claim_location_send(FRIEND_ID) is None


def test_explicit_unsent_evidence_stays_retryable_and_releases(tmp_path: Path) -> None:
	"""浏览器写出前中断：可重试，预约释放（与 #2596 / #3105 同口径）。"""
	response = {
		"code": -1,
		"message": "浏览器通道在请求发出前中断，平台侧未收到请求；可安全重试",
		"zpData": {},
		"__cli_error_code__": "NETWORK_ERROR",
		"__cli_error_details__": {"outcome": "not_sent", "request_sent": False, "replay_safe": True},
	}
	platform = _platform(response)
	result = _invoke(tmp_path, platform)

	assert result.exit_code == 1, result.stdout
	error = json.loads(result.stdout)["error"]
	assert error["code"] == "NETWORK_ERROR"
	assert error["recoverable"] is True
	with CacheStore(tmp_path / "cache" / "boss_agent.db") as cache:
		assert cache.claim_location_send(FRIEND_ID) is None


@pytest.mark.parametrize(
	("response", "expected_code"),
	[
		({"code": 7, "message": "未登录"}, "NETWORK_ERROR"),
		({"code": 37, "message": "stoken expired"}, "TOKEN_REFRESH_FAILED"),
		({"code": 401, "message": "平台认证已失效，请重新登录"}, "NETWORK_ERROR"),
	],
)
def test_auth_code_with_explicit_unsent_evidence_stays_retryable_and_releases(
	tmp_path: Path, response: dict[str, Any], expected_code: str
) -> None:
	platform = _platform(
		{
			**response,
			"__cli_error_code__": "NETWORK_ERROR",
			"__cli_error_details__": {
				"outcome": "not_sent",
				"request_sent": False,
				"replay_safe": True,
			},
		}
	)
	result = _invoke(tmp_path, platform)

	assert result.exit_code == 1, result.stdout
	error = json.loads(result.stdout)["error"]
	assert error["code"] == expected_code
	assert error["recoverable"] is True
	with CacheStore(tmp_path / "cache" / "boss_agent.db") as cache:
		assert cache.claim_location_send(FRIEND_ID) is None


def test_code_37_environment_risk_keeps_pending_and_risk_code(tmp_path: Path) -> None:
	platform = _platform({"code": 37, "message": "环境存在异常"})
	result = _invoke(tmp_path, platform)

	assert result.exit_code == 1, result.stdout
	error = json.loads(result.stdout)["error"]
	assert error["code"] == "ENVIRONMENT_RISK"
	assert _pending(tmp_path) == "pending"


@pytest.mark.parametrize("status_key", ["status", "status_code"])
def test_abnormal_top_level_status_wins_over_unsent_evidence(
	tmp_path: Path, status_key: str
) -> None:
	platform = _platform(
		{
			"code": -1,
			status_key: 502,
			"__cli_error_details__": {
				"outcome": "not_sent",
				"request_sent": False,
				"replay_safe": True,
			},
		}
	)
	result = _invoke(tmp_path, platform)

	assert result.exit_code == 1, result.stdout
	_assert_unconfirmed(json.loads(result.stdout))
	assert _pending(tmp_path) == "pending"


@pytest.mark.parametrize(
	"response",
	[
		{"code": "error", "status": 502},
		{"code": 9},
		{"code": 429},
		{"code": -1},
		{"code": "-1"},
		{"code": 10**100},
		{"code": "1" * 5000},
		{"code": "²"},
		{"code": 1, "status": 502},
		{"code": 1, "status": None},
		{"code": 1, "status": True},
	],
)
def test_non_business_failure_codes_are_not_explicit(response: dict[str, Any]) -> None:
	assert _has_explicit_failure_code(response) is False


@pytest.mark.parametrize(
	"response",
	[
		{"code": 7},
		{"code": "7"},
		{"code": 37},
		{"code": "37"},
		{"code": 401},
		{"code": "401"},
		{"code": -1},
		{"code": "-1"},
		{"code": 10**100},
	],
)
def test_auth_and_out_of_range_codes_are_not_explicit(response: dict[str, Any]) -> None:
	assert _has_explicit_failure_code(response) is False


@pytest.mark.parametrize(
	"response",
	[
		{"code": 7, "message": "未登录"},
		{"code": "7", "message": "未登录"},
		{"code": 37, "message": "stoken expired"},
		{"code": "37", "message": "stoken expired"},
		{"code": 401, "message": "平台认证已失效，请重新登录"},
		{"code": "401", "message": "平台认证已失效，请重新登录"},
	],
)
def test_auth_failure_codes_keep_pending_and_are_unconfirmed(
	tmp_path: Path, response: dict[str, Any]
) -> None:
	platform = _platform(dict(response))
	result = _invoke(tmp_path, platform)

	assert result.exit_code == 1, result.stdout
	_assert_unconfirmed(json.loads(result.stdout))
	assert platform.send_job_location.call_count == 1
	assert _pending(tmp_path) == "pending"
