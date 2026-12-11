"""招聘者收藏推荐牛人：只覆盖已核实的加入收藏协议。

写响应内嵌 5xx 与 HTTP 503 都按结果未知处理：不可重试，也不把聊天记录当成
收藏是否生效的证据。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import httpx
import pytest
from click.testing import CliRunner

from boss_agent_cli.api.recruiter_endpoints import BOSS_USER_MARK_ADD_URL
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
	assert error["details"]["replay_safe"] is False
	assert error["details"]["outcome_unknown"] is True
	assert "收藏星标" in error["recovery_action"]
	text = json.dumps(payload, ensure_ascii=False)
	assert "chatmsg" not in text
	assert "重试" not in error["recovery_action"].replace("不要直接重试", "")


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
