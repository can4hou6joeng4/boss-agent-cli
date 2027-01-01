from contextlib import nullcontext, suppress
from http import HTTPStatus
import json
from pathlib import Path
from threading import Thread
import time
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, patch

from click.testing import CliRunner, _NamedTextIOWrapper
from greenlet import getcurrent, greenlet
from patchright.sync_api import Error as PlaywrightError
import pytest
from websockets.exceptions import ConnectionClosed
from websockets.sync.server import serve

from boss_agent_cli.api import cdp_risk_lock, endpoints
from boss_agent_cli.auth import browser as auth_browser
from boss_agent_cli.auth.manager import AuthManager
from boss_agent_cli.main import cli


_BOSS_URL = "https://www.zhipin.com/web/geek/jobs"
_ENDPOINT = "ws://127.0.0.1:9222/devtools/browser/approved-id"
_PINNED_ENDPOINT = "ws://127.0.0.1:56321/private-path"
_RISK_URL = "https://www.zhipin.com/web/passport/zp/security.html"


@pytest.fixture
def chrome(monkeypatch):
	monkeypatch.setattr(_NamedTextIOWrapper, "isatty", lambda _: True)
	page = Mock()
	page.url = _BOSS_URL
	page.is_closed.return_value = False
	page.evaluate.return_value = "test UA"
	context = Mock()
	context.pages = [page]
	context.cookies.return_value = [
		{"domain": ".zhipin.com", "name": "wt2", "value": "fake-wt2"},
		{"domain": "www.zhipin.com", "name": "__zp_stoken__", "value": "fake-stoken"},
		{"domain": "unrelated.example", "name": "unrelated", "value": "never-import"},
	]
	page.context = context
	browser = Mock()
	browser.contexts = [context]
	playwright = Mock()
	playwright.chromium.connect_over_cdp.return_value = browser

	driver = MagicMock()
	driver.__enter__.return_value = playwright
	monkeypatch.setattr(auth_browser, "sync_playwright", Mock(return_value=driver))
	pin = Mock(side_effect=lambda *args, **kwargs: nullcontext(SimpleNamespace(url=_PINNED_ENDPOINT, redirect_blocked=False)))
	monkeypatch.setattr(auth_browser, "pin_chrome_cdp", pin)
	monkeypatch.setattr("boss_agent_cli.auth.manager.login_via_cdp", Mock(side_effect=AssertionError("CDP fallback")))
	monkeypatch.setattr("boss_agent_cli.auth.manager.login_via_browser", Mock(side_effect=AssertionError("QR fallback")))
	monkeypatch.setattr("boss_agent_cli.auth.manager.extract_cookies", Mock(side_effect=AssertionError("disk fallback")))

	def respond(*, url=endpoints.USER_INFO_URL, status=200, payload=None, method="GET", main_frame=True):
		response = Mock()
		response.url = url
		response.status = status
		response.headers = {"content-type": "application/json"}
		response.frame = page.main_frame if main_frame else Mock()
		response.request.method = method
		if isinstance(payload, Exception) or callable(payload):
			response.json.side_effect = payload
		else:
			response.json.return_value = {"code": 0, "zpData": {"name": "fixture"}} if payload is None else payload
		callback = next(call.args[1] for call in page.on.call_args_list if call.args[0] == "response")
		callback(response)
		return response

	page.wait_for_timeout.side_effect = lambda _: respond()
	return SimpleNamespace(page=page, context=context, browser=browser, playwright=playwright, driver=driver, respond=respond)


def run_login(tmp_path, *options, endpoint=_ENDPOINT, confirmation="y\n", json_output=True):
	args = ["--data-dir", str(tmp_path)]
	args.extend(["login", "--existing-chrome"])
	if endpoint is not None:
		args.extend(["--chrome-cdp-url", endpoint])
	# Inspect the envelope without changing how the login gate sees the terminal.
	output_mode = patch("boss_agent_cli.display.is_json_mode", return_value=True) if json_output else nullcontext()
	with output_mode:
		result = CliRunner().invoke(cli, [*args, *options], input=confirmation)
	return (result, json.loads(result.stdout)) if json_output else result


def test_literal_localhost_endpoint_is_normalized_to_loopback(tmp_path, chrome):
	"""Chrome 的 /json/version 会给出 localhost 形式；归一后再固定中继目标。"""
	result, body = run_login(tmp_path, endpoint="ws://localhost:9222/devtools/browser")
	assert result.exit_code == 0, result.output
	assert body["ok"]
	auth_browser.pin_chrome_cdp.assert_called_once_with(
		"ws://127.0.0.1:9222/devtools/browser", timeout=140,
	)


@pytest.mark.parametrize(
	("endpoint", "timeout", "match"),
	[
		("ws://192.168.1.10:9222/devtools/browser", 10, "endpoint"),
		(_ENDPOINT, 0, "timeout"),
		(_ENDPOINT, 10**400, "timeout"),
	],
)
def test_python_api_rejects_invalid_endpoint_or_timeout_before_browser(tmp_path, endpoint, timeout, match):
	"""Python API 不经过 Click 校验，确定性输入错误必须在碰浏览器之前拒绝。"""
	with pytest.raises(ValueError, match=match):
		AuthManager(tmp_path).import_existing_chrome(endpoint=endpoint, timeout=timeout)


def test_login_imports_verified_full_session_and_keeps_the_browser_open(tmp_path, chrome):
	result, body = run_login(tmp_path, "--timeout", "17")
	assert result.exit_code == 0, result.output
	assert body["ok"] and "常用 Chrome" in body["data"]["message"]
	assert "fake-wt2" not in result.output and "fake-stoken" not in result.output
	auth_browser.pin_chrome_cdp.assert_called_once_with(_ENDPOINT, timeout=37)
	chrome.playwright.chromium.connect_over_cdp.assert_called_once_with(_PINNED_ENDPOINT, no_defaults=True, timeout=17000)
	chrome.page.evaluate.assert_called_once_with("navigator.userAgent")
	chrome.context.cookies.assert_called_once_with([_BOSS_URL, endpoints.USER_INFO_URL])
	chrome.browser.close.assert_not_called()
	chrome.browser.new_context.assert_not_called()
	chrome.context.new_page.assert_not_called()
	chrome.context.clear_cookies.assert_not_called()
	chrome.page.close.assert_not_called()
	chrome.page.goto.assert_not_called()
	chrome.driver.__exit__.assert_called_once()
	token = AuthManager(tmp_path).get_token()
	assert token["cookies"] == {"wt2": "fake-wt2", "__zp_stoken__": "fake-stoken"}
	assert token["stoken"] == "fake-stoken"


def test_login_connector_denial_does_not_leak_endpoint_or_fall_back(tmp_path, chrome):
	chrome.playwright.chromium.connect_over_cdp.side_effect = PlaywrightError(f"Access denied: {_ENDPOINT}")
	result, body = run_login(tmp_path)
	assert result.exit_code == 1
	assert body["error"]["code"] == "CDP_UNAVAILABLE"
	assert _ENDPOINT not in result.output
	chrome.context.cookies.assert_not_called()
	chrome.driver.__exit__.assert_called_once()


@pytest.mark.parametrize("failure", ["missing", "multiple", "wrong_origin"])
def test_no_ambiguous_or_non_boss_tab_is_used(tmp_path, chrome, failure):
	if failure == "missing":
		chrome.context.pages = []
	elif failure == "multiple":
		chrome.context.pages.append(chrome.page)
	else:
		chrome.page.url = "https://www.zhipin.com.evil.invalid/web/geek/jobs"
	result, body = run_login(tmp_path)
	assert result.exit_code == 1
	assert body["error"]["code"] == "BROWSER_SESSION_NOT_FOUND"
	chrome.page.evaluate.assert_not_called()
	chrome.context.cookies.assert_not_called()


@pytest.mark.parametrize(("payload", "http_status", "code"), [
	({"code": 5}, 200, "AUTH_REQUIRED"),
	({"code": 0, "zpData": {"name": "fixture"}}, 500, "AUTH_REQUIRED"),
	({"code": 0, "zpData": {}}, 200, "AUTH_REQUIRED"),
	({"code": -1}, 429, "RATE_LIMITED"),
])
def test_failed_native_response_preserves_existing_session(tmp_path, chrome, payload, http_status, code):
	AuthManager(tmp_path)._store.save({"cookies": {"wt2": "old"}, "stoken": "old-stoken"})

	def observe(_):
		chrome.respond(status=http_status, payload=payload)
		time.sleep(0.01)

	chrome.page.wait_for_timeout.side_effect = observe
	result, body = run_login(tmp_path, "--timeout", "1")
	assert result.exit_code == 1
	assert body["error"]["code"] == code
	if code == "AUTH_REQUIRED":
		assert body["error"]["details"] == {"http_status": http_status, "platform_code": payload["code"]}
	assert AuthManager(tmp_path).get_token()["cookies"] == {"wt2": "old"}
	chrome.context.cookies.assert_not_called()


@pytest.mark.parametrize(("status", "payload"), [
	(429, ValueError("body unavailable")),
	(200, {"code": str(endpoints.CODE_RATE_LIMITED)}),
])
def test_business_rate_limit_blocks_import_even_when_auth_succeeds(tmp_path, chrome, status, payload):
	AuthManager(tmp_path)._store.save({"cookies": {"wt2": "old"}, "stoken": "old-stoken"})

	def observe(_):
		chrome.respond(url=endpoints.SEARCH_URL, status=status, payload=payload, method="POST")
		chrome.respond()

	chrome.page.wait_for_timeout.side_effect = observe
	result, body = run_login(tmp_path)
	assert result.exit_code == 1
	assert body["error"]["code"] == "RATE_LIMITED"
	assert cdp_risk_lock.read_lock(tmp_path) is None
	assert AuthManager(tmp_path).get_token()["cookies"] == {"wt2": "old"}
	chrome.context.cookies.assert_not_called()


@pytest.mark.parametrize(("url", "status", "payload", "reason", "platform_code"), [
	(endpoints.USER_INFO_URL, 403, {"code": 31}, "ENVIRONMENT_RISK", 31),
	(endpoints.SEARCH_URL, 403, {"code": "31"}, "ENVIRONMENT_RISK", 31),
	(endpoints.SEARCH_URL, 200, {"code": 32}, "ACCOUNT_RISK", 32),
	(endpoints.USER_INFO_URL, 403, ValueError("body unavailable"), "ACCOUNT_RISK", None),
	(endpoints.USER_INFO_URL, 403, PlaywrightError("body unavailable"), "ACCOUNT_RISK", None),
	(endpoints.USER_INFO_URL, 403, None, "ACCOUNT_RISK", None),
])
def test_business_restrictions_block_import_and_keep_the_platform_code(
	tmp_path, chrome, url, status, payload, reason, platform_code,
):
	AuthManager(tmp_path)._store.save({"cookies": {"wt2": "old"}, "stoken": "old-stoken"})

	def observe(_):
		chrome.respond(url=url, status=status, payload=payload)
		chrome.respond()

	chrome.page.wait_for_timeout.side_effect = observe
	result, body = run_login(tmp_path)
	assert result.exit_code == 1
	assert body["error"]["code"] == reason
	assert body["error"]["details"]["platform_code"] == platform_code
	lock = cdp_risk_lock.read_lock(tmp_path)
	assert lock is not None
	assert (lock.reason, lock.platform_code) == (reason, platform_code)
	assert AuthManager(tmp_path).get_token()["cookies"] == {"wt2": "old"}
	chrome.context.cookies.assert_not_called()


@pytest.mark.parametrize("body_available", [True, False])
def test_pending_403_body_cannot_be_outrun_by_auth_success(tmp_path, chrome, monkeypatch, body_available):
	monkeypatch.setattr(auth_browser, "time", SimpleNamespace(monotonic=Mock(side_effect=[0, 0, 0, 2])))

	def read_body():
		# Simulate the response callback yielding to the CLI while Patchright reads the body.
		getcurrent().parent.switch()
		return {"code": endpoints.CODE_IP_RESTRICTED}

	pending = greenlet(lambda: chrome.respond(url=endpoints.SEARCH_URL, status=403, payload=read_body))

	def observe(_):
		if chrome.page.wait_for_timeout.call_count == 1:
			pending.switch()
			chrome.respond()
		elif body_available:
			pending.switch()

	chrome.page.wait_for_timeout.side_effect = observe
	try:
		result, body = run_login(tmp_path, "--timeout", "1")
	finally:
		if not pending.dead:
			pending.switch()
	assert result.exit_code == 1
	assert body["error"]["code"] == ("ENVIRONMENT_RISK" if body_available else "ACCOUNT_RISK")
	assert chrome.page.wait_for_timeout.call_count == 2
	chrome.context.cookies.assert_not_called()


@pytest.mark.parametrize(("payload", "code"), [
	({"code": endpoints.CODE_ACCOUNT_RESTRICTED}, "ACCOUNT_RISK"),
	({"code": endpoints.CODE_RATE_LIMITED}, "RATE_LIMITED"),
])
def test_pending_http200_business_body_cannot_be_outrun_by_auth_success(tmp_path, chrome, payload, code):
	"""HTTP 200 的风险 / 限流正文仍在途时，认证成功不能提前提交会话。"""
	AuthManager(tmp_path)._store.save({"cookies": {"wt2": "old"}, "stoken": "old-stoken"})

	def read_body():
		# 与 403 用例同一模型：表头事件已返回，正文读取仍可让出控制权。
		getcurrent().parent.switch()
		return payload

	pending = greenlet(lambda: chrome.respond(url=endpoints.SEARCH_URL, status=200, payload=read_body, method="POST"))

	def observe(_):
		if chrome.page.wait_for_timeout.call_count == 1:
			pending.switch()
			chrome.respond()
		elif not pending.dead:
			pending.switch()

	chrome.page.wait_for_timeout.side_effect = observe
	try:
		result, body = run_login(tmp_path)
	finally:
		if not pending.dead:
			pending.switch()
	assert result.exit_code == 1
	assert body["error"]["code"] == code
	if code == "ACCOUNT_RISK":
		assert body["error"]["details"]["platform_code"] == endpoints.CODE_ACCOUNT_RESTRICTED
	assert AuthManager(tmp_path).get_token()["cookies"] == {"wt2": "old"}
	chrome.context.cookies.assert_not_called()


def test_unfinished_business_body_keeps_the_existing_session_on_timeout(tmp_path, chrome, monkeypatch):
	"""正文在超时前没有读完：不提交、不降级、不给自动重试命令，保留旧登录态。"""
	AuthManager(tmp_path)._store.save({"cookies": {"wt2": "old"}, "stoken": "old-stoken"})
	monkeypatch.setattr(auth_browser, "time", SimpleNamespace(monotonic=Mock(side_effect=[0, 0, 0, 2])))

	def read_body():
		getcurrent().parent.switch()
		return {"code": endpoints.CODE_ACCOUNT_RISK}

	pending = greenlet(lambda: chrome.respond(url=endpoints.SEARCH_URL, status=200, payload=read_body, method="POST"))

	def observe(_):
		if chrome.page.wait_for_timeout.call_count == 1:
			pending.switch()
			chrome.respond()

	chrome.page.wait_for_timeout.side_effect = observe
	try:
		result, body = run_login(tmp_path, "--timeout", "1")
	finally:
		if not pending.dead:
			pending.switch()
	assert result.exit_code == 1
	assert body["error"]["code"] == "AUTH_REQUIRED"
	assert body["error"]["details"] == {"reason": "risk_check_incomplete"}
	assert body["hints"]["next_actions"] == []
	assert AuthManager(tmp_path).get_token()["cookies"] == {"wt2": "old"}
	chrome.context.cookies.assert_not_called()


def test_known_rate_limit_is_reported_when_another_body_stays_in_flight(tmp_path, chrome, monkeypatch):
	"""已经确认限流时，剩余在途正文不能让信封改报「风险判定未完成」。"""
	AuthManager(tmp_path)._store.save({"cookies": {"wt2": "old"}, "stoken": "old-stoken"})
	monkeypatch.setattr(auth_browser, "time", SimpleNamespace(monotonic=Mock(side_effect=[0, 0, 0, 2])))

	def read_body():
		getcurrent().parent.switch()
		return {"code": 0, "zpData": {}}

	pending = greenlet(lambda: chrome.respond(url=endpoints.SEARCH_URL, status=200, payload=read_body, method="POST"))

	def observe(_):
		if chrome.page.wait_for_timeout.call_count == 1:
			pending.switch()
			chrome.respond(status=429, payload={"code": -1})

	chrome.page.wait_for_timeout.side_effect = observe
	try:
		result, body = run_login(tmp_path, "--timeout", "1")
	finally:
		if not pending.dead:
			pending.switch()
	assert result.exit_code == 1
	assert body["error"]["code"] == "RATE_LIMITED"
	assert AuthManager(tmp_path).get_token()["cookies"] == {"wt2": "old"}
	chrome.context.cookies.assert_not_called()


def test_known_rate_limit_does_not_wait_full_timeout_for_other_bodies(tmp_path, chrome, monkeypatch):
	"""已知限流时只给在途正文一个轮询周期，不再等满 --timeout。"""
	AuthManager(tmp_path)._store.save({"cookies": {"wt2": "old"}, "stoken": "old-stoken"})
	monkeypatch.setattr(auth_browser, "time", SimpleNamespace(monotonic=Mock(return_value=0)))

	def read_body():
		getcurrent().parent.switch()
		return {"code": 0, "zpData": {}}

	pending = greenlet(lambda: chrome.respond(url=endpoints.SEARCH_URL, status=200, payload=read_body, method="POST"))

	def observe(_):
		if chrome.page.wait_for_timeout.call_count == 1:
			pending.switch()
			chrome.respond(status=429, payload={"code": -1})
		elif chrome.page.wait_for_timeout.call_count > 3:
			raise AssertionError("已知限流不应继续轮询等待")

	chrome.page.wait_for_timeout.side_effect = observe
	try:
		result, body = run_login(tmp_path, "--timeout", "60")
	finally:
		if not pending.dead:
			pending.switch()
	assert result.exit_code == 1
	assert body["error"]["code"] == "RATE_LIMITED"
	assert chrome.page.wait_for_timeout.call_count == 2
	assert AuthManager(tmp_path).get_token()["cookies"] == {"wt2": "old"}


def test_pending_benign_business_body_completes_before_the_import(tmp_path, chrome):
	"""等待在途正文必须是有界的：正文正常返回后，导入照常成功。"""

	def read_body():
		getcurrent().parent.switch()
		return {"code": 0, "zpData": {"name": "fixture"}}

	pending = greenlet(lambda: chrome.respond(url=endpoints.SEARCH_URL, status=200, payload=read_body, method="POST"))

	def observe(_):
		if chrome.page.wait_for_timeout.call_count == 1:
			pending.switch()
			chrome.respond()
		elif not pending.dead:
			pending.switch()

	chrome.page.wait_for_timeout.side_effect = observe
	try:
		result, body = run_login(tmp_path)
	finally:
		if not pending.dead:
			pending.switch()
	assert result.exit_code == 0, result.output
	assert body["ok"]
	assert AuthManager(tmp_path).get_token()["cookies"] == {"wt2": "fake-wt2", "__zp_stoken__": "fake-stoken"}


@pytest.mark.parametrize("shared_config", [False, True])
def test_local_config_io_error_is_not_masked_as_a_browser_failure(tmp_path, chrome, monkeypatch, shared_config):
	"""真实配置读取失败保留本地 IO 分类，配置链接到目录外也一样。"""
	data_dir = tmp_path / "data"
	data_dir.mkdir()
	AuthManager(data_dir)._store.save({"cookies": {"wt2": "old"}, "stoken": "old-stoken"})
	state_path = data_dir / "config.json"
	if shared_config:
		shared_path = tmp_path / "shared-config.json"
		shared_path.write_text("{}", encoding="utf-8")
		state_path.symlink_to(shared_path)
	else:
		state_path.write_text("{}", encoding="utf-8")
	real_read = Path.read_bytes

	def read_config(path):
		if path == state_path and chrome.playwright.chromium.connect_over_cdp.called:
			raise PermissionError(13, "Permission denied", str(path))
		return real_read(path)

	monkeypatch.setattr(Path, "read_bytes", read_config)
	result, body = run_login(data_dir)
	assert result.exit_code == 1
	assert body["error"]["code"] == "LOCAL_IO_ERROR"
	assert body["error"]["recoverable"] is False
	assert body["error"].get("details") is None
	assert _ENDPOINT not in result.output and _PINNED_ENDPOINT not in result.output
	assert "fake-wt2" not in result.output
	assert AuthManager(data_dir).get_token()["cookies"] == {"wt2": "old"}
	chrome.page.evaluate.assert_not_called()
	chrome.context.cookies.assert_not_called()


def test_unreadable_risk_lock_fails_closed_before_connecting(tmp_path, chrome, monkeypatch):
	"""从真实锁文件读取边界注入 EACCES，确认硬停错误码与文档一致。"""
	AuthManager(tmp_path)._store.save({"cookies": {"wt2": "old"}, "stoken": "old-stoken"})
	lock_path = cdp_risk_lock.lock_paths(tmp_path)[0]
	lock_path.write_text("{}", encoding="utf-8")
	real_read = Path.read_text

	def read_lock(path, *args, **kwargs):
		if path == lock_path:
			raise PermissionError(13, "Permission denied", str(path))
		return real_read(path, *args, **kwargs)

	monkeypatch.setattr(Path, "read_text", read_lock)
	result, body = run_login(tmp_path, "--ignore-risk-lock")
	assert result.exit_code == 1
	assert body["error"]["code"] == "ENVIRONMENT_RISK_LOCKED"
	assert body["error"]["recoverable"] is False
	assert body["error"]["details"]["request_sent"] is False
	assert body["error"]["details"]["risk_lock"]["corrupt"] is True
	assert AuthManager(tmp_path).get_token()["cookies"] == {"wt2": "old"}
	auth_browser.pin_chrome_cdp.assert_not_called()
	chrome.context.cookies.assert_not_called()


def test_driver_missing_outside_data_dir_is_not_reported_as_local_io(tmp_path, chrome):
	"""驱动缺失是浏览器安装问题，不能被误报成数据目录权限 / 磁盘故障。"""
	chrome.driver.__enter__.side_effect = FileNotFoundError(
		2, "No such file or directory", "/opt/patchright/driver/node",
	)
	result, body = run_login(tmp_path)
	assert result.exit_code == 1
	assert body["error"]["code"] == "CDP_UNAVAILABLE"
	assert body["error"]["details"] == {"stage": "start_driver"}
	assert "/opt/patchright" not in result.output
	chrome.context.cookies.assert_not_called()


def test_failed_business_body_read_prevents_import_after_auth_success(tmp_path, chrome):
	"""正文读取失败也意味着风险判定未完成，不能因另一条认证成功覆盖旧会话。"""
	AuthManager(tmp_path)._store.save({"cookies": {"wt2": "old"}, "stoken": "old-stoken"})

	def observe(_):
		chrome.respond(url=endpoints.SEARCH_URL, payload=PlaywrightError("body unavailable"))
		chrome.respond()

	chrome.page.wait_for_timeout.side_effect = observe
	result, body = run_login(tmp_path)
	assert result.exit_code == 1
	assert body["error"]["code"] == "AUTH_REQUIRED"
	assert body["error"]["details"] == {"reason": "risk_check_incomplete"}
	assert AuthManager(tmp_path).get_token()["cookies"] == {"wt2": "old"}
	chrome.context.cookies.assert_not_called()


def test_recursive_json_body_marks_cdp_inspection_incomplete(tmp_path, chrome):
	"""深嵌套 JSON 在 3.11–3.13 解析抛 RecursionError，不能逃出回调中止导入判定。"""
	AuthManager(tmp_path)._store.save({"cookies": {"wt2": "old"}, "stoken": "old-stoken"})

	def observe(_):
		chrome.respond(url=endpoints.SEARCH_URL, payload=RecursionError("deep json"))
		chrome.respond()

	chrome.page.wait_for_timeout.side_effect = observe
	result, body = run_login(tmp_path)
	assert result.exit_code == 1
	assert body["error"]["code"] == "AUTH_REQUIRED"
	assert body["error"]["details"] == {"reason": "risk_check_incomplete"}
	assert AuthManager(tmp_path).get_token()["cookies"] == {"wt2": "old"}
	chrome.context.cookies.assert_not_called()


def test_risk_body_completed_during_driver_exit_still_latches_risk(tmp_path, chrome, monkeypatch):
	"""移除监听器不会终止在途回调，驱动退出期间确认的风险也必须落锁。"""
	AuthManager(tmp_path)._store.save({"cookies": {"wt2": "old"}, "stoken": "old-stoken"})
	monkeypatch.setattr(auth_browser, "time", SimpleNamespace(monotonic=Mock(side_effect=[0, 0, 0, 2])))

	def read_body():
		getcurrent().parent.switch()
		return {"code": endpoints.CODE_ACCOUNT_RISK}

	pending = greenlet(lambda: chrome.respond(url=endpoints.SEARCH_URL, payload=read_body))

	def observe(_):
		if chrome.page.wait_for_timeout.call_count == 1:
			pending.switch()
			chrome.respond()

	chrome.page.wait_for_timeout.side_effect = observe
	chrome.driver.__exit__.side_effect = lambda *args: pending.switch()
	try:
		result, body = run_login(tmp_path, "--timeout", "1")
	finally:
		if not pending.dead:
			pending.switch()
	assert result.exit_code == 1
	assert body["error"]["code"] == "ACCOUNT_RISK"
	lock = cdp_risk_lock.read_lock(tmp_path)
	assert lock is not None and lock.reason == "ACCOUNT_RISK"
	assert AuthManager(tmp_path).get_token()["cookies"] == {"wt2": "old"}
	chrome.context.cookies.assert_not_called()


@pytest.mark.parametrize("payload", [{"code": 5}, {"code": "5"}])
def test_auth_rejection_after_success_prevents_saving_credentials(tmp_path, chrome, payload):
	AuthManager(tmp_path)._store.save({"cookies": {"wt2": "old"}, "stoken": "old-stoken"})
	chrome.page.wait_for_load_state.side_effect = lambda *args, **kwargs: chrome.respond(payload=payload)
	result, body = run_login(tmp_path)
	assert result.exit_code == 1
	assert body["error"]["code"] == "AUTH_REQUIRED"
	assert AuthManager(tmp_path).get_token()["cookies"] == {"wt2": "old"}
	chrome.context.cookies.assert_not_called()


def test_security_page_during_cookie_read_failure_still_latches_risk(tmp_path, chrome):
	AuthManager(tmp_path)._store.save({"cookies": {"wt2": "old"}, "stoken": "old-stoken"})

	def read_cookies(*args, **kwargs):
		chrome.page.url = _RISK_URL
		raise PlaywrightError("navigation interrupted cookie read")

	chrome.context.cookies.side_effect = read_cookies
	result, body = run_login(tmp_path)
	assert result.exit_code == 1
	assert body["error"]["code"] == "ACCOUNT_RISK"
	lock = cdp_risk_lock.read_lock(tmp_path)
	assert lock is not None and lock.reason == "ACCOUNT_RISK"
	assert AuthManager(tmp_path).get_token()["cookies"] == {"wt2": "old"}


def test_only_main_frame_business_responses_affect_import(tmp_path, chrome):
	def observe(_):
		chrome.respond(url=endpoints.SEARCH_URL, status=429, main_frame=False)
		chrome.respond(url="https://www.zhipin.com/assets/site.css", status=429)
		chrome.respond(url="https://unrelated.example/wapi/search", status=429)
		chrome.respond()

	chrome.page.wait_for_timeout.side_effect = observe
	result, body = run_login(tmp_path)
	assert result.exit_code == 0, result.output
	assert body["ok"]


def test_import_does_not_replace_the_existing_session_with_a_partial_one(tmp_path, chrome):
	AuthManager(tmp_path)._store.save({"cookies": {"wt2": "old"}, "stoken": "old-stoken"})
	chrome.context.cookies.return_value = chrome.context.cookies.return_value[:1]
	chrome.page.evaluate.side_effect = ["test UA", "", ""]
	result, body = run_login(tmp_path)
	assert result.exit_code == 1
	assert body["error"]["code"] == "LOGIN_CREDENTIAL_EXTRACTION_FAILED"
	assert AuthManager(tmp_path).get_token()["cookies"] == {"wt2": "old"}


def test_navigation_away_from_boss_during_probe_stops_before_reading_cookies(tmp_path, chrome):
	def observe(_):
		chrome.page.url = "https://unrelated.example/"

	chrome.page.wait_for_timeout.side_effect = observe
	result, body = run_login(tmp_path)
	assert result.exit_code == 1
	assert body["error"]["code"] == "BROWSER_SESSION_NOT_FOUND"
	chrome.context.cookies.assert_not_called()


@pytest.mark.parametrize(("url", "code"), [
	(_RISK_URL, "ACCOUNT_RISK"),
	("https://www.zhipin.com/web/passport/zp/403.html?code=31", "ENVIRONMENT_RISK"),
])
def test_login_security_response_stops_and_leaves_the_tab_open(tmp_path, chrome, url, code):
	chrome.page.wait_for_timeout.side_effect = lambda _: chrome.respond(url=url)
	result, body = run_login(tmp_path)
	assert result.exit_code == 1
	assert body["error"]["code"] == code
	assert body["error"]["recoverable"] is False
	assert body["error"]["details"]["login_diagnostic"]["origin"] == "response"
	assert body["error"]["details"]["risk_lock"]["explicit_resume_required"] is True
	assert cdp_risk_lock.read_lock(tmp_path).reason == code
	assert not (tmp_path / "auth" / "session.enc").exists()
	chrome.context.cookies.assert_not_called()
	chrome.page.close.assert_not_called()
	chrome.browser.close.assert_not_called()


def test_existing_risk_lock_stops_before_connecting(tmp_path, chrome):
	cdp_risk_lock.write_lock(tmp_path, None, reason="ACCOUNT_RISK")
	result, body = run_login(tmp_path, "--ignore-risk-lock")
	assert result.exit_code == 1
	assert body["error"]["details"]["risk_lock"]["locked"] is True
	chrome.playwright.chromium.connect_over_cdp.assert_not_called()


def test_lock_created_during_chrome_approval_blocks_the_probe(tmp_path, chrome):
	def connect(*args, **kwargs):
		cdp_risk_lock.write_lock(tmp_path, None, reason="ACCOUNT_RISK", now=1234)
		return chrome.browser

	chrome.playwright.chromium.connect_over_cdp.side_effect = connect
	result, body = run_login(tmp_path)
	assert result.exit_code == 1
	assert body["error"]["code"] == "ACCOUNT_RISK"
	assert cdp_risk_lock.read_lock(tmp_path).locked_at == 1234
	assert "login_diagnostic" not in body["error"]["details"]
	chrome.page.evaluate.assert_not_called()
	chrome.context.cookies.assert_not_called()


@pytest.mark.parametrize("conflict", [["--force"], ["--cookie-source", "chrome"], ["--cdp"], ["--curl-file", "-"], ["--keep-open-on-risk", "1"]])
def test_conflicting_login_options_are_rejected_before_connecting(tmp_path, chrome, conflict):
	result, body = run_login(tmp_path, *conflict)
	assert result.exit_code == 1
	assert body["error"]["code"] == "INVALID_PARAM"
	chrome.playwright.chromium.connect_over_cdp.assert_not_called()


@pytest.mark.parametrize("endpoint", [
	None,
	"http://127.0.0.1:9222",
	"ws://remote.invalid:9222/devtools/browser/secret-id",
	"ws://127.0.0.1:65536/devtools/browser",
	"ws://127.0.0.1:9222/devtools/page/secret-id",
	"ws://127.0.0.1:9222/devtools/browser?key=should-not-print",
])
def test_only_an_explicit_local_browser_endpoint_is_accepted(tmp_path, chrome, endpoint):
	(tmp_path / "config.json").write_text(
		json.dumps({"cdp_url": "http://127.0.0.1:9222"}), encoding="utf-8",
	)
	result, body = run_login(tmp_path, endpoint=endpoint)
	assert result.exit_code == 1
	assert body["error"]["code"] == "INVALID_PARAM"
	if endpoint is not None:
		assert endpoint not in result.output
	chrome.playwright.chromium.connect_over_cdp.assert_not_called()


@pytest.mark.parametrize("answer", ["n\n", "\n", ""])
def test_cli_confirmation_declined_before_browser_connection(tmp_path, chrome, answer):
	result, body = run_login(tmp_path, confirmation=answer)
	assert result.exit_code == 1
	assert body["error"]["code"] == "CONFIRMATION_REQUIRED"
	assert body["hints"]["next_actions"] == []
	assert "允许 boss 连接" in result.stderr
	chrome.playwright.chromium.connect_over_cdp.assert_not_called()
	chrome.driver.__enter__.assert_not_called()


def test_tty_confirmation_uses_the_human_error_output(tmp_path, chrome):
	result = run_login(tmp_path, confirmation="n\n", json_output=False)
	assert result.exit_code == 1
	assert result.stdout == ""
	assert "CONFIRMATION_REQUIRED" in result.stderr
	assert "交互终端重新运行" in result.stderr
	chrome.playwright.chromium.connect_over_cdp.assert_not_called()


def test_json_rejects_chrome_import_even_in_a_tty(tmp_path, chrome, monkeypatch):
	prompt = Mock(side_effect=AssertionError("JSON invocation tried to prompt"))
	monkeypatch.setattr("boss_agent_cli.commands.login.click.confirm", prompt)
	auth = Mock(side_effect=AssertionError("JSON invocation constructed the auth manager"))
	monkeypatch.setattr("boss_agent_cli.commands.login.AuthManager", auth)
	result = CliRunner().invoke(cli, [
		"--data-dir", str(tmp_path), "--json", "login", "--existing-chrome", "--chrome-cdp-url", _ENDPOINT,
	], input="y\n")
	assert result.exit_code == 1, result.output
	body = json.loads(result.stdout)
	assert body["error"]["code"] == "INVALID_PARAM"
	assert body["error"]["recoverable"] is False
	assert body["error"]["details"] == {"reason": "interactive_terminal_required"}
	assert "--json" in body["error"]["recovery_action"]
	assert body["hints"]["next_actions"] == []
	assert result.stderr == ""
	prompt.assert_not_called()
	auth.assert_not_called()
	auth_browser.pin_chrome_cdp.assert_not_called()


@pytest.mark.parametrize("redirected_stream", ["<stdin>", "<stdout>", "<stderr>"])
def test_redirected_stream_rejects_chrome_import_before_prompt(tmp_path, chrome, monkeypatch, redirected_stream):
	monkeypatch.setattr(_NamedTextIOWrapper, "isatty", lambda stream: stream.name != redirected_stream)
	prompt = Mock(side_effect=AssertionError("Non-TTY invocation tried to prompt"))
	monkeypatch.setattr("boss_agent_cli.commands.login.click.confirm", prompt)
	result = run_login(tmp_path, json_output=False)
	assert result.exit_code == 1, result.output
	assert "INVALID_PARAM" in result.output
	prompt.assert_not_called()
	auth_browser.pin_chrome_cdp.assert_not_called()


def test_no_authentication_request_takes_no_credentials(tmp_path, chrome, monkeypatch):
	monkeypatch.setattr(auth_browser, "time", SimpleNamespace(monotonic=Mock(side_effect=[0, 0, 2])))
	chrome.page.wait_for_timeout.side_effect = lambda _: chrome.respond(url=endpoints.SEARCH_URL)
	result, body = run_login(tmp_path, "--timeout", "1")
	assert result.exit_code == 1
	assert body["error"]["code"] == "AUTH_REQUIRED"
	chrome.context.cookies.assert_not_called()
	chrome.page.goto.assert_not_called()


def test_disconnected_browser_does_not_save_the_session(tmp_path, chrome):
	chrome.browser.is_connected.return_value = False
	result, body = run_login(tmp_path)
	assert result.exit_code == 1
	assert body["error"]["code"] == "BROWSER_SESSION_NOT_FOUND"
	assert not (tmp_path / "auth" / "session.enc").exists()
	chrome.browser.close.assert_not_called()
	chrome.page.close.assert_not_called()


@pytest.mark.parametrize(("status", "code"), [(429, "RATE_LIMITED"), (None, "AUTH_REQUIRED")])
def test_no_credentials_if_verified_page_hits_rate_limit_or_waits_for_navigation(tmp_path, chrome, status, code):
	def load(*args, **kwargs):
		if status is not None:
			chrome.respond(status=status)
		else:
			raise PlaywrightError("page not ready")
	chrome.page.wait_for_load_state.side_effect = load
	result, body = run_login(tmp_path)
	assert result.exit_code == 1
	assert body["error"]["code"] == code
	assert not (tmp_path / "auth" / "session.enc").exists()
	chrome.context.cookies.assert_not_called()
	chrome.page.evaluate.assert_not_called()


@pytest.mark.parametrize("redirect", [False, True])
def test_chrome_cdp_accepts_only_a_direct_upgrade(tmp_path, monkeypatch, redirect):
	monkeypatch.setattr(_NamedTextIOWrapper, "isatty", lambda _: True)
	paths = []
	protocol_messages = []

	def handshake(connection, request):
		paths.append(request.path)
		if redirect:
			response = connection.respond(HTTPStatus.TEMPORARY_REDIRECT, "Redirect fixture")
			response.headers["Location"] = "/unexpected-second-path"
			return response
		return None

	def mock_browser(connection):
		with suppress(ConnectionClosed):
			for wire in connection:
				request = json.loads(wire)
				method = request["method"]
				protocol_messages.append(method)
				info = {"product": "Chrome/158.0.0.0", "userAgent": "Synthetic Chrome"}
				connection.send(json.dumps({
					"id": request["id"],
					"result": info if method == "Browser.getVersion" else {},
				}))

	with serve(mock_browser, "127.0.0.1", 0, process_request=handshake, close_timeout=1) as server:
		thread = Thread(target=server.serve_forever, daemon=True)
		thread.start()
		try:
			port = server.socket.getsockname()[1]
			endpoint = f"ws://127.0.0.1:{port}/devtools/browser"
			result, body = run_login(tmp_path, "--timeout", "10", endpoint=endpoint)
		finally:
			server.shutdown()
			thread.join(2)

	assert result.exit_code == 1
	assert paths == ["/devtools/browser"]
	assert endpoint not in result.output
	assert not (tmp_path / "auth" / "session.enc").exists()
	if redirect:
		assert body["error"]["code"] == "CDP_UNAVAILABLE"
		assert body["error"]["details"] == {"stage": "connect", "reason": "redirect_blocked"}
		assert protocol_messages == []
	else:
		assert body["error"]["code"] == "BROWSER_SESSION_NOT_FOUND"
		assert protocol_messages[0] == "Browser.getVersion"
