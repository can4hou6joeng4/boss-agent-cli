"""写请求派发后命中限流（HTTP 429 / code 9）必须按结果未知收口，不能提示重放。

4.2.1 只收紧了招聘者聊天页三条写路径。本文件覆盖其余同类派发面：走通用
``_request`` / ``_browser_request`` 传输的招聘者写（collect / accept-resume）与
候选人写（greet / apply / exchange / mark）。根因是写请求已送达平台、平台在响应
体里回传 429 / code 9 时，``parse_error`` 把它映射成可重试的 ``RATE_LIMITED``，
Agent 据错误码重放就是重复写入。修复在传输层给「已派发的写响应」挂
``__cli_error_code__ = ACTION_UNCONFIRMED``，并让候选人侧 ``parse_error`` 也认该标记。

全部离线：CDP、浏览器、平台、httpx 都是替身，不访问招聘平台。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from click.testing import CliRunner

from boss_agent_cli.api import recruiter_endpoints as ep
from boss_agent_cli.api.browser_client import BrowserSession
from boss_agent_cli.api.endpoints_loader import EndpointSpec
from boss_agent_cli.api.recruiter_client import BossRecruiterClient
from boss_agent_cli.main import cli
from boss_agent_cli.platforms.zhipin import BossPlatform
from boss_agent_cli.platforms.zhipin_recruiter import BossRecruiterPlatform
from boss_agent_cli.services.candidate_actions import classify_platform_response

RATE_BODY = {"code": ep.CODE_RATE_LIMITED, "message": "HTTP 429 rate limited", "zpData": {}}


def _marked_response(code: int = ep.CODE_RATE_LIMITED) -> dict[str, Any]:
	"""传输层给「已派发的写响应」打的标记形态（保留平台码，另挂结果未知）。"""
	return {
		**RATE_BODY,
		"code": code,
		"__cli_error_code__": "ACTION_UNCONFIRMED",
		"__cli_error_details__": {"outcome_unknown": True, "replay_safe": False, "platform_code": code},
	}


# ── 传输层：httpx 通道（_request）只对写请求打标记 ─────────────────────


class _FakeCookieJar:
	def __init__(self, data: dict[str, str] | None = None):
		self._data = dict(data or {})

	def items(self):
		return self._data.items()

	def set(self, name: str, value: str):
		self._data[name] = value

	def get(self, name: str):
		return self._data.get(name)


class _FakeResponse:
	def __init__(self, *, url: str, status_code: int = 200, payload: dict[str, Any] | None = None):
		self.url = url
		self.status_code = status_code
		self._payload = payload if payload is not None else {"code": 0}
		self.text = json.dumps(self._payload)
		self.headers: dict[str, str] = {}
		self.cookies = _FakeCookieJar()

	def json(self):
		return self._payload

	def raise_for_status(self):
		if self.status_code >= 400:
			raise RuntimeError(f"HTTP {self.status_code}")


class _FakeHttpxClient:
	def __init__(self, response: _FakeResponse):
		self._response = response
		self.calls: list[dict[str, Any]] = []
		self.cookies = _FakeCookieJar()

	def request(self, method: str, url: str, headers: dict[str, Any] | None = None, **kwargs):
		self.calls.append({"method": method, "url": url})
		return self._response

	def close(self):
		pass


class _FakeAuth:
	def __init__(self):
		self.token = {"cookies": {"wt2": "cookie"}, "stoken": "st", "user_agent": "ua"}

	def get_token(self):
		return self.token

	def force_refresh(self, cdp_url: str | None = None, browser_source: str | None = None):
		return None


def _httpx_client(response: _FakeResponse) -> BossRecruiterClient:
	client = BossRecruiterClient(_FakeAuth())  # type: ignore[arg-type]
	client._client = _FakeHttpxClient(response)
	client._throttle.wait = lambda: None
	client._throttle.mark = lambda: None
	return client


@pytest.mark.parametrize("url", [ep.BOSS_USER_MARK_ADD_URL, ep.BOSS_CHAT_START_URL])
def test_httpx_write_rate_limit_is_marked_unconfirmed(url: str) -> None:
	client = _httpx_client(_FakeResponse(url=url, status_code=429, payload={"code": ep.CODE_RATE_LIMITED}))
	result = client._request("POST", url, retry=False, data={"x": "1"})
	assert result["code"] == ep.CODE_RATE_LIMITED
	assert result["__cli_error_code__"] == "ACTION_UNCONFIRMED"
	assert result["__cli_error_details__"]["outcome_unknown"] is True
	assert result["__cli_error_details__"]["replay_safe"] is False


def test_httpx_read_rate_limit_stays_retryable() -> None:
	url = ep.BOSS_FRIEND_LABELS_URL
	client = _httpx_client(_FakeResponse(url=url, status_code=429, payload={"code": ep.CODE_RATE_LIMITED}))
	result = client._request("GET", url, retry=False)
	assert result["code"] == ep.CODE_RATE_LIMITED
	assert "__cli_error_code__" not in result


# ── 传输层：浏览器通道（_send_fetch）只对写端点打标记 ──────────────────


_WRITE_ENDPOINT = EndpointSpec(
	name="boss_friend_add",
	method="POST",
	url="https://www.zhipin.com/wapi/zpgeek/friend/add.json",
	referer="https://www.zhipin.com/web/geek/chat",
	effect="write",
)
_READ_ENDPOINT = EndpointSpec(
	name="boss_friend_labels",
	method="GET",
	url="https://www.zhipin.com/wapi/zpgeek/friend/friendList/v2.json",
	referer="https://www.zhipin.com/web/geek/chat",
	effect="read",
)


def _browser_session() -> BrowserSession:
	session = BrowserSession(cookies={}, user_agent="")
	session._is_cdp = True
	session._started = True
	session._page_ready = True
	session._page = MagicMock()
	session._page.url = "https://www.zhipin.com/web/geek/chat"
	session._throttle = MagicMock()
	return session


def _fetch_response(session: BrowserSession) -> dict[str, Any]:
	session._evaluate_fetch = lambda payload: {**RATE_BODY, "__cli_rate_limit__": {"retry_after": "17"}}
	return session


def test_browser_write_rate_limit_is_marked_unconfirmed() -> None:
	session = _fetch_response(_browser_session())
	result = session._send_fetch({"method": "POST", "url": _WRITE_ENDPOINT.url}, _WRITE_ENDPOINT)
	assert result["code"] == ep.CODE_RATE_LIMITED
	assert result["__cli_error_code__"] == "ACTION_UNCONFIRMED"
	assert result["__cli_error_details__"]["replay_safe"] is False


def test_browser_read_rate_limit_stays_retryable() -> None:
	session = _fetch_response(_browser_session())
	result = session._send_fetch({"method": "GET", "url": _READ_ENDPOINT.url}, _READ_ENDPOINT)
	assert result["code"] == ep.CODE_RATE_LIMITED
	assert "__cli_error_code__" not in result


# ── 平台分类：候选人 parse_error 认标记，读路径仍 RATE_LIMITED ─────────


def _candidate() -> BossPlatform:
	platform = BossPlatform.__new__(BossPlatform)
	platform._client = MagicMock()
	return platform


def _recruiter() -> BossRecruiterPlatform:
	platform = BossRecruiterPlatform.__new__(BossRecruiterPlatform)
	platform._client = MagicMock()
	return platform


@pytest.mark.parametrize("make", [_candidate, _recruiter])
def test_marked_write_response_classifies_unknown(make) -> None:
	platform = make()
	assert platform.parse_error(_marked_response())[0] == "ACTION_UNCONFIRMED"
	assert classify_platform_response(platform, _marked_response()) == "unknown"


@pytest.mark.parametrize("make", [_candidate, _recruiter])
def test_bare_rate_limit_response_stays_retryable(make) -> None:
	# 裸 code 9（无标记，例如测试直接 mock client 方法）仍是可重试的 RATE_LIMITED：
	# 只有经过传输层派发证据的写响应才升级。
	platform = make()
	assert platform.parse_error(RATE_BODY)[0] == "RATE_LIMITED"
	assert classify_platform_response(platform, RATE_BODY) == "retryable"


# ── 命令信封：招聘者写（collect）命中限流 → ACTION_UNCONFIRMED ─────────


def _collect(tmp_path: Path, platform: MagicMock):
	with (
		patch("boss_agent_cli.commands.recruiter.collect.AuthManager"),
		patch("boss_agent_cli.commands.recruiter.collect.get_recruiter_platform_instance") as factory,
	):
		factory.return_value.__enter__.return_value = platform
		return CliRunner().invoke(
			cli,
			["--data-dir", str(tmp_path), "--json", "hr", "collect", "--geek-id", "g", "--security-id", "s", "--yes"],
		)


def test_collect_dispatched_write_rate_limit_is_unconfirmed(tmp_path: Path) -> None:
	platform = MagicMock()
	real = BossRecruiterPlatform(MagicMock())
	platform.is_success.side_effect = real.is_success
	platform.parse_error.side_effect = real.parse_error
	platform.collect_geek.return_value = _marked_response()

	result = _collect(tmp_path, platform)
	assert result.exit_code == 1, result.output
	error = json.loads(result.output)["error"]
	assert error["code"] == "ACTION_UNCONFIRMED"
	assert error["recoverable"] is False
	assert error["details"]["replay_safe"] is False
	assert error["details"]["outcome_unknown"] is True
	assert error["details"]["collected"] is None
	assert platform.collect_geek.call_count == 1


def test_accept_resume_dispatched_write_rate_limit_is_unconfirmed(tmp_path: Path) -> None:
	platform = MagicMock()
	real = BossRecruiterPlatform(MagicMock())
	platform.is_success.side_effect = real.is_success
	platform.parse_error.side_effect = real.parse_error
	platform.accept_resume_by_friend.return_value = _marked_response()
	with (
		patch("boss_agent_cli.commands.recruiter.accept_resume.AuthManager"),
		patch("boss_agent_cli.commands.recruiter.accept_resume.get_recruiter_platform_instance") as factory,
		patch("boss_agent_cli.commands.recruiter.accept_resume.blocked_by_recruiter_stop", return_value=False),
	):
		factory.return_value.__enter__.return_value = platform
		result = CliRunner().invoke(
			cli,
			["--data-dir", str(tmp_path), "--json", "hr", "accept-resume", "1", "--message-id", "1", "--yes"],
		)
	assert result.exit_code == 1, result.output
	error = json.loads(result.output)["error"]
	assert error["code"] == "ACTION_UNCONFIRMED"
	assert error["recoverable"] is False
	assert error["details"]["replay_safe"] is False
	assert error["details"]["accepted"] is None


def test_accept_resume_precheck_rate_limit_stays_retryable(tmp_path: Path) -> None:
	# 写前只读预检命中限流：没有发出写请求，必须保持可重试的 RATE_LIMITED。
	platform = MagicMock()
	real = BossRecruiterPlatform(MagicMock())
	platform.is_success.side_effect = real.is_success
	platform.parse_error.side_effect = real.parse_error
	platform.accept_resume_by_friend.return_value = {
		"code": ep.CODE_RATE_LIMITED,
		"message": "HTTP 429",
		"zpData": {},
		"__cli_error_stage__": "precheck",
	}
	with (
		patch("boss_agent_cli.commands.recruiter.accept_resume.AuthManager"),
		patch("boss_agent_cli.commands.recruiter.accept_resume.get_recruiter_platform_instance") as factory,
		patch("boss_agent_cli.commands.recruiter.accept_resume.blocked_by_recruiter_stop", return_value=False),
	):
		factory.return_value.__enter__.return_value = platform
		result = CliRunner().invoke(
			cli,
			["--data-dir", str(tmp_path), "--json", "hr", "accept-resume", "1", "--message-id", "1", "--yes"],
		)
	assert result.exit_code == 1, result.output
	error = json.loads(result.output)["error"]
	assert error["code"] == "RATE_LIMITED"
	assert error["recoverable"] is True


# ── 命令信封：候选人写（mark）命中限流 → ACTION_UNCONFIRMED ────────────


def _candidate_platform() -> MagicMock:
	"""候选人命令测试用的替身平台：写方法可赋值，成功判定 / 错误解析走真实实现。"""
	platform = MagicMock()
	real = BossPlatform(MagicMock())
	platform.is_success.side_effect = real.is_success
	platform.parse_error.side_effect = real.parse_error
	return platform


def test_mark_dispatched_write_rate_limit_is_unconfirmed(tmp_path: Path) -> None:
	platform = _candidate_platform()
	platform.friend_label.return_value = _marked_response()
	with (
		patch("boss_agent_cli.commands.mark.AuthManager"),
		patch("boss_agent_cli.commands.mark.get_platform_instance") as factory,
		patch("boss_agent_cli.commands.mark.resolve_friend_or_emit", return_value={"friendSource": 0, "name": "T"}),
		patch("boss_agent_cli.commands.mark.current_friend_uid_or_emit", return_value=1),
	):
		factory.return_value.__enter__.return_value = platform
		result = CliRunner().invoke(cli, ["--data-dir", str(tmp_path), "--json", "mark", "u1", "--label", "新招呼"])
	assert result.exit_code == 1, result.output
	error = json.loads(result.output)["error"]
	assert error["code"] == "ACTION_UNCONFIRMED"
	assert error["recoverable"] is False
	assert error["details"]["replay_safe"] is False
	assert platform.friend_label.call_count == 1


# ── 命令信封：候选人写（greet / apply）命中限流 → 保留预约 + 结果未知 ──


def _candidate_write(tmp_path: Path, module: str, argv: list[str], platform: MagicMock):
	with (
		patch(f"boss_agent_cli.commands.{module}.AuthManager") as auth,
		patch(f"boss_agent_cli.commands.{module}.get_platform_instance") as factory,
	):
		auth.return_value = MagicMock()
		factory.return_value.__enter__.return_value = platform
		return CliRunner().invoke(cli, ["--data-dir", str(tmp_path), "--json", *argv])


@pytest.mark.parametrize(
	("module", "argv", "method"),
	[
		("greet", ["greet", "S1", "J1"], "greet"),
		("apply", ["apply", "S1", "J1"], "apply"),
	],
)
def test_candidate_write_dispatched_rate_limit_is_unconfirmed(tmp_path: Path, module: str, argv: list[str], method: str) -> None:
	platform = _candidate_platform()
	getattr(platform, method).return_value = _marked_response()
	result = _candidate_write(tmp_path, module, argv, platform)
	assert result.exit_code == 1, result.output
	error = json.loads(result.output)["error"]
	assert error["code"] == "ACTION_UNCONFIRMED"
	assert error["recoverable"] is False
	assert error["details"]["replay_safe"] is False
	assert getattr(platform, method).call_count == 1


def test_candidate_exchange_dispatched_rate_limit_is_unconfirmed(tmp_path: Path) -> None:
	platform = _candidate_platform()
	platform.exchange_contact.return_value = _marked_response()
	with (
		patch("boss_agent_cli.commands.exchange.AuthManager") as auth,
		patch("boss_agent_cli.commands.exchange.get_platform_instance") as factory,
		patch("boss_agent_cli.commands.exchange.resolve_friend_or_emit", return_value={"friendSource": 0, "name": "T"}),
		patch("boss_agent_cli.commands.exchange.current_friend_uid_or_emit", return_value=1),
		patch("boss_agent_cli.commands.exchange.current_friend_security_id_or_emit", return_value="s"),
	):
		auth.return_value = MagicMock()
		factory.return_value.__enter__.return_value = platform
		result = CliRunner().invoke(cli, ["--data-dir", str(tmp_path), "--json", "exchange", "s1", "--type", "phone"])
	assert result.exit_code == 1, result.output
	error = json.loads(result.output)["error"]
	assert error["code"] == "ACTION_UNCONFIRMED"
	assert error["recoverable"] is False
	assert error["details"]["replay_safe"] is False
