"""CDP code 37 风控锁覆盖到聊天页动作与 login --cdp（全部离线：CDP、浏览器、平台都是替身）。"""

from __future__ import annotations

import base64
import json
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from click.testing import CliRunner

from boss_agent_cli.api import browser_client, cdp_risk_lock
from boss_agent_cli.api.browser_client import _PageRiskResponseTracker, read_cdp_stoken_hash
from boss_agent_cli.api.client import AccountRiskError, EnvironmentRiskError, EnvironmentRiskLockedError
from boss_agent_cli.api.recruiter_client import BossRecruiterClient
from boss_agent_cli.api.request_budget import RequestBudgetExceeded
from boss_agent_cli.auth.manager import AuthManager
from boss_agent_cli.automation.boss_adapter import BossRecruiterAutomationPlatform
from boss_agent_cli.automation.models import ConversationRef, PlatformAction
from boss_agent_cli.main import cli
from boss_agent_cli.output import Logger
from boss_agent_cli.platforms.zhipin_recruiter import BossRecruiterPlatform
from boss_agent_cli.wizard import actions
from boss_agent_cli.wizard.runner import WorkflowActionError

OLD_HASH = cdp_risk_lock.hash_stoken("blocked-stoken")
NEW_HASH = cdp_risk_lock.hash_stoken("fresh-stoken")
FRIEND_DETAIL = {
	"code": 0,
	"zpData": {"friendList": [{"uid": 1, "encryptUid": "u", "encryptJobId": "j", "securityId": "s", "name": "T", "friendSource": 0}]},
}
HISTORY = {"code": 0, "zpData": {"messages": [{"mid": 1, "time": 1, "from": {"uid": 9}, "body": {"text": "hi"}}]}}


class FakeAuth:
	def __init__(self, data_dir: Path) -> None:
		self.data_dir = data_dir


def _lock(tmp_path: Path) -> None:
	cdp_risk_lock.write_lock(tmp_path, OLD_HASH)


def _client(tmp_path: Path, *, events: list[dict[str, Any]] | None = None, page: dict[str, Any] | None = None):
	client = BossRecruiterClient(FakeAuth(tmp_path), cdp_url="http://127.0.0.1:9222")  # type: ignore[arg-type]
	client.friend_detail = MagicMock(return_value=FRIEND_DETAIL)  # type: ignore[method-assign]
	client.chat_history = MagicMock(return_value=HISTORY)  # type: ignore[method-assign]
	browser = MagicMock()
	browser.evaluate_js_with_chat_events.return_value = {
		"value": page or {"ok": True, "componentName": "ExchangeWx", "confirmed": True, "log": []},
		"events": events or [],
	}
	client._get_browser = MagicMock(return_value=browser)  # type: ignore[method-assign]
	return client, browser


@pytest.fixture(autouse=True)
def _no_sleep(monkeypatch):
	from boss_agent_cli.api import recruiter_client

	monkeypatch.setattr(recruiter_client.time, "sleep", lambda _s: None)


# ── 页面响应风控跟踪 ─────────────────────────────────────────────


def _feed(
	tracker: _PageRiskResponseTracker,
	url: str,
	body: str,
	*,
	mime="application/json",
	b64=False,
	status=200,
	headers: dict[str, str] | None = None,
):
	assert tracker.on_message(
		{
			"method": "Network.responseReceived",
			"params": {
				"requestId": "r1",
				"response": {
					"url": url,
					"mimeType": mime,
					"status": status,
					"headers": headers or {},
				},
			},
		}
	) is None
	command = tracker.on_message({"method": "Network.loadingFinished", "params": {"requestId": "r1"}})
	if command is None:
		return None
	assert command["method"] == "Network.getResponseBody"
	assert tracker.handles({"id": command["id"]})
	payload = base64.b64encode(body.encode()).decode() if b64 else body
	tracker.on_message({"id": command["id"], "result": {"body": payload, "base64Encoded": b64}})
	return command


def test_tracker_keeps_only_risk_codes_and_minimal_fields():
	tracker = _PageRiskResponseTracker()
	_feed(tracker, "https://www.zhipin.com/wapi/zpchat/exchange/test?x=secret", json.dumps({"code": 37, "message": "您的访问环境存在异常"}))
	_feed(tracker, "https://www.zhipin.com/wapi/zpchat/ok", json.dumps({"code": 0, "zpData": {"phone": "138"}}))
	_feed(tracker, "https://www.zhipin.com/wapi/zpchat/b64", json.dumps({"code": 36, "message": "账户异常"}), b64=True)
	assert tracker.events == [
		{"kind": "http_risk", "path": "/wapi/zpchat/exchange/test", "code": 37, "message": "您的访问环境存在异常"},
		{"kind": "http_risk", "path": "/wapi/zpchat/b64", "code": 36, "message": "账户异常"},
	]


def test_tracker_ignores_non_wapi_and_non_json():
	tracker = _PageRiskResponseTracker()
	assert _feed(tracker, "https://www.zhipin.com/web/chat/index", "{}") is None
	assert _feed(tracker, "https://example.test/wapi/x", "{}", mime="text/html") is None
	_feed(tracker, "https://www.zhipin.com/wapi/x", "<html><title>工作页面</title></html>", mime="text/html")
	assert tracker.events == []


@pytest.mark.parametrize("code", [35, "35"])
def test_tracker_keeps_code35_as_minimal_integer_risk_event(code):
	tracker = _PageRiskResponseTracker()
	_feed(tracker, "https://www.zhipin.com/wapi/zpchat/x?fixture=sensitive", json.dumps({"code": code}))
	assert tracker.events == [{"kind": "http_risk", "path": "/wapi/zpchat/x", "code": 35, "message": ""}]


def test_tracker_records_http_429_as_rate_limit_not_risk():
	tracker = _PageRiskResponseTracker()
	_feed(
		tracker,
		"https://www.zhipin.com/wapi/zpchat/exchange/test?fixture=sensitive",
		"",
		status=429,
		headers={"Retry-After": "17"},
	)
	assert tracker.events == [
		{
			"kind": "http_rate_limit",
			"path": "/wapi/zpchat/exchange/test",
			"code": 9,
			"message": "HTTP 429 rate limited",
			"retry_after": "17",
		}
	]


def test_tracker_records_business_code9_as_rate_limit_not_risk():
	tracker = _PageRiskResponseTracker()
	_feed(
		tracker,
		"https://www.zhipin.com/wapi/zpchat/message/send?fixture=sensitive",
		json.dumps({"code": "9", "message": "请求过于频繁"}),
		headers={"retry-after": "12"},
	)
	assert tracker.events == [
		{
			"kind": "http_rate_limit",
			"path": "/wapi/zpchat/message/send",
			"code": 9,
			"message": "请求过于频繁",
			"retry_after": "12",
		}
	]


def test_tracker_ignores_plain_http_zhipin_responses():
	"""HTTP 降级的 BOSS 响应不得进入风控分类与冷却反馈：明文中间人响应可伪造风险。"""
	tracker = _PageRiskResponseTracker()
	assert _feed(tracker, "http://www.zhipin.com/wapi/zpchat/x", json.dumps({"code": 37, "message": "环境异常"})) is None
	assert _feed(tracker, "http://www.zhipin.com/wapi/zpchat/x", "", status=429, headers={"Retry-After": "9"}) is None
	assert _feed(tracker, "http://www.zhipin.com/wapi/zpchat/x", "", status=403) is None
	assert tracker.events == []


def test_tracker_ignores_plain_http_zhipin_risk_page():
	"""HTTP 的 /wapi/ 响应同样不算平台风险证据；官方风险页 URL 分类只认 HTTPS 最终地址。"""
	tracker = _PageRiskResponseTracker()
	assert _feed(tracker, "http://www.zhipin.com/wapi/zpchat/x", "", status=403, mime="text/html") is None
	assert tracker.events == []


def test_tracker_still_records_https_risk_after_https_gating():
	"""HTTPS 收口不把功能改死：同路径 HTTPS 风控码、官方限制页与 429 冷却仍按既有口径记录。"""
	tracker = _PageRiskResponseTracker()
	_feed(tracker, "https://www.zhipin.com/wapi/zpchat/x", json.dumps({"code": 37, "message": "环境异常"}))
	_feed(tracker, "https://www.zhipin.com/web/passport/zp/403.html?code=31", "", mime="text/html")
	_feed(tracker, "https://www.zhipin.com/wapi/zpchat/x", "", status=429, headers={"Retry-After": "9"})
	assert tracker.events == [
		{"kind": "http_risk", "path": "/wapi/zpchat/x", "code": 37, "message": "环境异常"},
		{"kind": "http_risk", "path": "/web/passport/zp/403.html", "code": 31,
		 "message": "平台限制当前访问环境 (code 31)，请在官方页面核实后显式恢复",
		 "__cli_platform_code__": 31, "__cli_risk_source__": "access_restricted_page"},
		{"kind": "http_rate_limit", "path": "/wapi/zpchat/x", "code": 9, "message": "HTTP 429 rate limited",
		 "retry_after": "9"},
	]


def test_read_cdp_stoken_hash_uses_storage_get_cookies_and_fails_closed():
	class FakeWs:
		def __init__(self):
			self.sent = []

		def __enter__(self):
			return self

		def __exit__(self, *a):
			return None

		def send(self, raw):
			self.sent.append(json.loads(raw))

		def recv(self, timeout=None):
			return json.dumps({"id": 1, "result": {"cookies": [{"name": "__zp_stoken__", "value": "fresh-stoken", "domain": ".zhipin.com"}]}})

	ws = FakeWs()
	response = MagicMock()
	response.__enter__ = lambda self: self
	response.__exit__ = lambda self, *a: None
	response.read.return_value = json.dumps({"webSocketDebuggerUrl": "ws://127.0.0.1:9222/devtools/browser/x"}).encode()
	with patch("boss_agent_cli.api.browser_client._open_cdp_json", return_value=response), \
		patch("websockets.sync.client.connect", return_value=ws):
		assert read_cdp_stoken_hash("http://127.0.0.1:9222") == NEW_HASH
	assert ws.sent == [{"id": 1, "method": "Storage.getCookies"}]
	with patch("boss_agent_cli.api.browser_client._open_cdp_json", side_effect=OSError("down")):
		assert read_cdp_stoken_hash("http://127.0.0.1:9222") is None


# ── 聊天页动作 ───────────────────────────────────────────────────


@pytest.mark.parametrize("action", ["exchange", "reply"])
def test_locked_chat_page_action_is_refused_before_page_runs(tmp_path, action):
	_lock(tmp_path)
	client, browser = _client(tmp_path)
	with patch.object(browser_client, "read_cdp_stoken_hash", return_value=OLD_HASH), pytest.raises(EnvironmentRiskLockedError):
		if action == "exchange":
			client.exchange_request_by_friend(1, exchange_type=2)
		else:
			client.send_message_by_friend(1, "你好")
	browser.evaluate_js_with_chat_events.assert_not_called()
	assert (tmp_path / cdp_risk_lock.LOCK_FILENAME).exists()


def test_unreadable_stoken_keeps_chat_page_locked(tmp_path):
	_lock(tmp_path)
	client, browser = _client(tmp_path)
	with patch.object(browser_client, "read_cdp_stoken_hash", return_value=None), pytest.raises(EnvironmentRiskLockedError):
		client.send_message_by_friend(1, "你好")
	browser.evaluate_js_with_chat_events.assert_not_called()


def test_changed_stoken_does_not_unlock_chat_page_action(tmp_path):
	_lock(tmp_path)
	client, browser = _client(tmp_path, events=[{"kind": "ws_send", "bytes": 194, "utf8_bits": ["你好呀"]}])
	client.chat_history.side_effect = [
		HISTORY,
		{
			"code": 0,
			"zpData": {
				"messages": [
					{"mid": 2, "from": {"uid": 9}, "to": {"uid": 1}, "body": {"text": "你好呀"}},
				]
			},
		},
	]
	with patch.object(browser_client, "read_cdp_stoken_hash", return_value=NEW_HASH):
		with pytest.raises(EnvironmentRiskLockedError):
			client.send_message_by_friend(1, "你好呀")
	assert (tmp_path / cdp_risk_lock.LOCK_FILENAME).exists()
	client.friend_detail.assert_not_called()
	client.chat_history.assert_not_called()
	browser.evaluate_js_with_chat_events.assert_not_called()


def test_page_code37_during_exchange_records_lock_and_maps_to_environment_risk(tmp_path):
	events = [{"kind": "http_risk", "path": "/wapi/zpchat/exchange/test", "code": 37, "message": "您的访问环境存在异常"}]
	client, _ = _client(tmp_path, events=events)
	with patch.object(browser_client, "read_cdp_stoken_hash", return_value=OLD_HASH):
		result = client.exchange_request_by_friend(1, exchange_type=2)
	assert result["code"] == 37
	assert result["__cli_error_details__"]["page_risk"] == {"path": "/wapi/zpchat/exchange/test", "code": 37}
	assert BossRecruiterPlatform(client).parse_error(result)[0] == "ENVIRONMENT_RISK"
	lock = cdp_risk_lock.read_lock(tmp_path)
	assert lock is not None and lock.stoken_sha256 is None
	assert lock.reason == "ENVIRONMENT_RISK" and lock.platform_code == 37
	# 之后任何聊天页动作都被拦下，不追加 CDP Cookie 读取。
	with patch.object(browser_client, "read_cdp_stoken_hash", return_value=OLD_HASH), pytest.raises(EnvironmentRiskLockedError):
		client.send_message_by_friend(1, "x")


def test_page_code36_latches_original_account_risk(tmp_path):
	events = [{"kind": "http_risk", "path": "/wapi/zpchat/x", "code": 36, "message": "账户存在异常行为"}]
	client, _ = _client(tmp_path, events=events)
	result = client.send_message_by_friend(1, "你好")
	assert result["code"] == 36
	assert BossRecruiterPlatform(client).parse_error(result)[0] == "ACCOUNT_RISK"
	lock = cdp_risk_lock.read_lock(tmp_path)
	assert lock is not None and lock.reason == "ACCOUNT_RISK" and lock.platform_code == 36
	with pytest.raises(AccountRiskError) as error:
		client.send_message_by_friend(1, "x")
	assert error.value.details["risk_lock"]["reason"] == "ACCOUNT_RISK"


def test_page_code38_during_send_latches_account_risk(tmp_path):
	"""页面事件 38 与响应体解析同口径：立即停动作并落账号风险锁。"""
	events = [{"kind": "http_risk", "path": "/wapi/zpchat/x", "code": 38, "message": "请完成身份验证"}]
	client, _ = _client(tmp_path, events=events)
	result = client.send_message_by_friend(1, "你好")
	assert result["code"] == 38
	assert BossRecruiterPlatform(client).parse_error(result)[0] == "ACCOUNT_RISK"
	lock = cdp_risk_lock.read_lock(tmp_path)
	assert lock is not None and lock.reason == "ACCOUNT_RISK" and lock.platform_code == 38
	with pytest.raises(AccountRiskError):
		client.send_message_by_friend(1, "x")


@pytest.mark.parametrize("action", ["exchange", "reply"])
def test_chat_page_rate_limit_arms_cooldown_and_skips_history_polling(tmp_path, action):
	events = [
		{
			"kind": "http_rate_limit",
			"path": "/wapi/zpchat/exchange/test",
			"code": 9,
			"message": "请求过于频繁",
			"retry_after": "17",
		}
	]
	client, _ = _client(tmp_path, events=events)
	client._request_budget.cooldown = MagicMock()  # type: ignore[method-assign]

	if action == "exchange":
		result = client.exchange_request_by_friend(1, exchange_type=2)
	else:
		result = client.send_message_by_friend(1, "你好")

	assert result["code"] == 9
	assert result["__cli_error_code__"] == "ACTION_UNCONFIRMED"
	assert BossRecruiterPlatform(client).parse_error(result)[0] == "ACTION_UNCONFIRMED"
	assert result["__cli_error_details__"]["platform_code"] == 9
	assert result["__cli_error_details__"]["outcome_unknown"] is True
	assert result["__cli_error_details__"]["replay_safe"] is False
	assert result["__cli_error_details__"]["action"] == action
	assert result["__cli_error_details__"]["confirmation_stop"] == "RATE_LIMITED"
	assert result["__cli_error_details__"]["rate_limit"] == {
		"path": "/wapi/zpchat/exchange/test",
		"code": 9,
		"retry_after": "17",
	}
	client._request_budget.cooldown.assert_called_once_with(17.0)
	# 只有动作前基线条；命中限流后不得再发动作后历史回读或重试。
	assert client.chat_history.call_count == 1
	assert cdp_risk_lock.read_lock(tmp_path) is None


def _rate_limited_chat(tmp_path: Path):
	tracker = _PageRiskResponseTracker()
	_feed(tracker, "https://www.zhipin.com/wapi/test", "", status=429, headers={"Retry-After": "17"})
	sent = {"kind": "ws_send", "bytes": 194, "utf8_bits": ["你好"]}
	return _client(tmp_path, events=[sent, *tracker.events])


@pytest.mark.parametrize(
	("module", "argv"),
	[
		("reply", ["reply", "1", "你好"]),
		("request_resume", ["request-resume", "1"]),
		("resume", ["resume", "--friend-id", "1", "--exchange"]),
	],
)
def test_cli_rate_limit_after_chat_dispatch_is_not_replayable(tmp_path, module, argv):
	client, browser = _rate_limited_chat(tmp_path)
	with patch(
		f"boss_agent_cli.commands.recruiter.{module}.get_recruiter_platform_instance",
		return_value=BossRecruiterPlatform(client),
	):
		result = CliRunner().invoke(cli, ["--data-dir", str(tmp_path), "--json", "hr", *argv])
	assert result.exit_code == 1, result.output
	error = json.loads(result.stdout)["error"]
	assert error["code"] == "ACTION_UNCONFIRMED"
	assert error["recoverable"] is False
	assert "核对" in error["recovery_action"]
	assert error["details"]["confirmation_stop"] == "RATE_LIMITED"
	assert error["details"]["rate_limit"] == {"path": "/wapi/test", "code": 9, "retry_after": "17"}
	assert error["details"]["platform_code"] == 9
	assert error["details"]["outcome_unknown"] is True
	assert error["details"]["replay_safe"] is False
	if module == "reply":
		assert error["details"]["ws_evidence"]["matched_ws_count"] == 1
	assert client.chat_history.call_count == 1
	browser.evaluate_js_with_chat_events.assert_called_once()
	assert cdp_risk_lock.read_lock(tmp_path) is None


@pytest.mark.parametrize("precheck", [True, False])
def test_wizard_only_replays_rate_limited_precheck(tmp_path, precheck):
	client, browser = _rate_limited_chat(tmp_path)
	if precheck:
		client.friend_detail.return_value = {"code": 9}
	control = MagicMock()
	context = actions.ActionContext(
		data_dir=tmp_path,
		platform="zhipin",
		role="recruiter",
		logger=Logger("error"),
		workflow_control=control,
		recruiter_factory=lambda *args: BossRecruiterPlatform(client),
	)
	with pytest.raises(WorkflowActionError) as caught:
		actions._recruiter_reply(context, {"friend_id": 1, "message": "你好"}, {})
	error = caught.value
	assert error.recoverable is precheck
	assert error.replay_safe is precheck
	assert error.platform_rejected is False
	if precheck:
		assert error.code == "RATE_LIMITED"
		control.clear_write.assert_called_once()
		browser.evaluate_js_with_chat_events.assert_not_called()
	else:
		assert error.code == "ACTION_UNCONFIRMED"
		assert error.details["confirmation_stop"] == "RATE_LIMITED"
		assert error.to_dict()["replay_safe"] is False
		control.clear_write.assert_not_called()
		browser.evaluate_js_with_chat_events.assert_called_once()


@pytest.mark.parametrize("write", [True, False])
def test_wizard_respects_explicit_no_replay_even_without_cli_code(tmp_path, write):
	client, browser = _client(tmp_path)
	context = actions.ActionContext(
		data_dir=tmp_path,
		platform="zhipin",
		role="recruiter",
		logger=Logger("error"),
		recruiter_factory=lambda *args: BossRecruiterPlatform(client),
	)
	if write:
		client.send_message_by_friend = MagicMock(return_value={
			"code": 9,
			"__cli_error_details__": {"confirmation_stop": "RATE_LIMITED", "replay_safe": False},
		})
		action = actions._recruiter_reply
	else:
		client.chat_history.return_value = {"code": 9}
		action = actions._recruiter_chat_history
	with pytest.raises(WorkflowActionError) as caught:
		action(context, {"friend_id": 1, "message": "你好"}, {})
	error = caught.value
	assert error.code == "RATE_LIMITED"
	assert error.replay_safe is not write
	assert error.platform_rejected is False
	if write:
		assert error.to_dict()["replay_safe"] is False
		assert "核对" in error.recovery_action
	else:
		assert error.recoverable is True
	browser.evaluate_js_with_chat_events.assert_not_called()


@pytest.mark.parametrize("action", [PlatformAction.SEND_FOLLOW_UP, PlatformAction.EXCHANGE_CONTACT])
def test_automation_requires_verification_after_chat_rate_limit(tmp_path, action):
	client, browser = _rate_limited_chat(tmp_path)
	adapter = BossRecruiterAutomationPlatform(BossRecruiterPlatform(client))
	result = adapter.execute_action(action, "你好", ConversationRef(id="1", tab="未读"))
	assert result.status == "unconfirmed"
	assert result.details["reason"] == "ACTION_UNCONFIRMED"
	browser.evaluate_js_with_chat_events.assert_called_once()


@pytest.mark.parametrize(("module", "argv"), [("chat", ["chatmsg", "1"]), ("reply", ["reply", "1", "你好"])])
def test_cli_chat_read_and_friend_precheck_rate_limit_remain_retryable(tmp_path, module, argv):
	client, browser = _client(tmp_path)
	client.chat_history.return_value = {"code": 9}
	client.friend_detail.return_value = {"code": 9}
	with patch(
		f"boss_agent_cli.commands.recruiter.{module}.get_recruiter_platform_instance",
		return_value=BossRecruiterPlatform(client),
	):
		result = CliRunner().invoke(cli, ["--data-dir", str(tmp_path), "--json", "hr", *argv])
	assert result.exit_code == 1, result.output
	error = json.loads(result.stdout)["error"]
	assert error["code"] == "RATE_LIMITED"
	assert error["recoverable"] is True
	assert (error.get("details") or {}).get("replay_safe") is not False
	browser.evaluate_js_with_chat_events.assert_not_called()
	assert cdp_risk_lock.read_lock(tmp_path) is None


def test_history_rate_limit_arms_cooldown_and_stops_retry_loop(tmp_path):
	client, _ = _client(tmp_path, events=[{"kind": "ws_send", "bytes": 194, "utf8_bits": ["你好"]}])
	client.chat_history.side_effect = [
		HISTORY,
		{"code": 9, "message": "请求过于频繁"},
	]
	client._request_budget.cooldown = MagicMock()  # type: ignore[method-assign]

	result = client.send_message_by_friend(1, "你好")

	assert result["__cli_error_code__"] == "ACTION_UNCONFIRMED"
	assert result["__cli_error_details__"]["history_attempts"] == 1
	assert result["__cli_error_details__"]["confirmation_stop"] == "RATE_LIMITED"
	assert result["__cli_error_details__"]["history_error"] == "chat_history code=9"
	client._request_budget.cooldown.assert_called_once_with(10.0)
	assert client.chat_history.call_count == 2
	assert cdp_risk_lock.read_lock(tmp_path) is None


def test_chat_page_rate_limit_blocks_next_action_during_cooldown(tmp_path):
	events = [{"kind": "http_rate_limit", "path": "/wapi/zpchat/message/send", "code": 9, "retry_after": "17"}]
	client, browser = _client(tmp_path, events=events)

	assert client.send_message_by_friend(1, "你好")["code"] == 9
	client._request_budget.wait_timeout = 0.01
	with pytest.raises(RequestBudgetExceeded):
		client.send_message_by_friend(1, "你好")

	assert browser.evaluate_js_with_chat_events.call_count == 1


@pytest.mark.parametrize("code", [35, "35"])
def test_page_code35_stops_history_polls_and_latches_original_code(tmp_path, code):
	client, browser = _client(tmp_path, events=[{"kind": "http_risk", "path": "/wapi/zpchat/x", "code": code}])
	with patch.object(browser_client, "read_cdp_stoken_hash", side_effect=AssertionError("风险后不能追加 CDP 读取")):
		result = client.send_message_by_friend(1, "fixture")
	assert result["code"] == 35
	assert client.chat_history.call_count == 1
	assert browser.evaluate_js_with_chat_events.call_count == 1
	lock = cdp_risk_lock.read_lock(tmp_path)
	assert lock is not None and lock.reason == "ACCOUNT_RISK" and lock.platform_code == 35
	assert result["__cli_error_details__"]["risk_lock"]["platform_code"] == 35


def test_no_lock_means_no_cdp_cookie_read(tmp_path):
	client, _ = _client(tmp_path, events=[{"kind": "ws_send", "bytes": 194, "utf8_bits": ["你好呀"]}])
	client.chat_history.side_effect = [
		HISTORY,
		{
			"code": 0,
			"zpData": {
				"messages": [
					{"mid": 2, "from": {"uid": 9}, "to": {"uid": 1}, "body": {"text": "你好呀"}},
				]
			},
		},
	]
	with patch.object(browser_client, "read_cdp_stoken_hash", side_effect=AssertionError("不应读取")):
		assert client.send_message_by_friend(1, "你好呀")["code"] == 0


# ── login --cdp ──────────────────────────────────────────────────


def _auth(tmp_path: Path) -> AuthManager:
	return AuthManager(tmp_path, platform="zhipin")


TOKEN = {"cookies": {"wt2": "w"}, "stoken": "s", "user_agent": "ua"}


def test_login_cdp_blocked_while_locked(tmp_path):
	_lock(tmp_path)
	with patch("boss_agent_cli.auth.manager.probe_cdp", return_value="ws://x"), \
		patch.object(browser_client, "read_cdp_stoken_hash", return_value=OLD_HASH), \
		patch("boss_agent_cli.auth.manager.login_via_cdp") as login_via_cdp:
		with pytest.raises(EnvironmentRiskLockedError) as exc_info:
			_auth(tmp_path).login(force_cdp=True)
	login_via_cdp.assert_not_called()
	assert "boss clean --risk-lock" in str(exc_info.value)
	assert exc_info.value.details["risk_lock"]["explicit_resume_required"] is True


def test_login_auto_path_blocked_before_cdp_login(tmp_path):
	_lock(tmp_path)
	with patch("boss_agent_cli.auth.manager.extract_cookies", return_value=None), \
		patch("boss_agent_cli.auth.manager.probe_cdp", return_value="ws://x"), \
		patch.object(browser_client, "read_cdp_stoken_hash", return_value=OLD_HASH), \
		patch("boss_agent_cli.auth.manager.login_via_cdp") as login_via_cdp:
		with pytest.raises(EnvironmentRiskLockedError):
			_auth(tmp_path).login()
	login_via_cdp.assert_not_called()


def test_login_cdp_keeps_lock_when_stoken_changed(tmp_path):
	_lock(tmp_path)
	with patch("boss_agent_cli.auth.manager.probe_cdp", return_value="ws://x"), \
		patch.object(browser_client, "read_cdp_stoken_hash", return_value=NEW_HASH), \
		patch("boss_agent_cli.auth.manager.login_via_cdp", return_value=dict(TOKEN)):
		with pytest.raises(EnvironmentRiskLockedError):
			_auth(tmp_path).login(force_cdp=True)
	assert (tmp_path / cdp_risk_lock.LOCK_FILENAME).exists()


def test_login_cdp_ignore_flag_cannot_bypass_lock(tmp_path):
	_lock(tmp_path)
	with patch("boss_agent_cli.auth.manager.probe_cdp", return_value="ws://x"), \
		patch.object(browser_client, "read_cdp_stoken_hash", side_effect=AssertionError("不应读取")), \
		patch("boss_agent_cli.auth.manager.login_via_cdp", return_value=dict(TOKEN)) as login_via_cdp:
		with pytest.raises(EnvironmentRiskLockedError):
			_auth(tmp_path).login(force_cdp=True, ignore_risk_lock=True)
	login_via_cdp.assert_not_called()
	assert (tmp_path / cdp_risk_lock.LOCK_FILENAME).exists()


def test_login_probe_code37_records_lock(tmp_path):
	with patch("boss_agent_cli.auth.manager.probe_cdp", return_value="ws://x"), \
		patch.object(browser_client, "read_cdp_stoken_hash", return_value=OLD_HASH), \
		patch("boss_agent_cli.auth.manager.login_via_cdp", side_effect=EnvironmentRiskError("code 37", is_cdp=True, details={"platform_code": 37})):
		with pytest.raises(EnvironmentRiskError):
			_auth(tmp_path).login(force_cdp=True)
	lock = cdp_risk_lock.read_lock(tmp_path)
	assert lock is not None and lock.stoken_sha256 is None
	assert lock.reason == "ENVIRONMENT_RISK" and lock.platform_code == 37


def test_login_cli_envelope_while_locked(tmp_path):
	_lock(tmp_path)
	with patch("boss_agent_cli.auth.manager.probe_cdp", return_value="ws://x"), \
		patch.object(browser_client, "read_cdp_stoken_hash", return_value=OLD_HASH), \
		patch("boss_agent_cli.auth.manager.login_via_cdp") as login_via_cdp:
		result = CliRunner().invoke(cli, ["--data-dir", str(tmp_path), "--json", "login", "--cdp"])
	payload = json.loads(result.output)
	assert payload["error"]["code"] == "ENVIRONMENT_RISK_LOCKED"
	assert payload["error"]["recoverable"] is False
	login_via_cdp.assert_not_called()
