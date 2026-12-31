from unittest.mock import patch, MagicMock

import errno
import json
import os
import shutil
import subprocess
import threading
from pathlib import Path

import pytest

import httpx

from boss_agent_cli.api.browser_client import (
	HOME_URL,
	_HEADLESS_NETWORKIDLE_GRACE_MS,
	_HOME_NAV_RETRIES,
	_NAV_TIMEOUT_MS,
	_FETCH_SCRIPT,
	BrowserNavigationError,
	BrowserSession,
	RecruiterChatTabRequired,
	_find_reusable_zhipin_page,
	_pick_chat_target_ws,
)
from boss_agent_cli.api._base_client import PlatformResponseInvalid
from boss_agent_cli.api.browser_urls import DEFAULT_CDP_URL, is_zhipin_url
from boss_agent_cli.services.browser_runtime import BrowserStartupError


def test_browser_session_defaults():
	session = BrowserSession(cookies={"wt2": "abc"}, user_agent="test-ua")
	assert session._is_cdp is False
	assert session._started is False
	assert session._cookies == {"wt2": "abc"}


@pytest.mark.parametrize(
	"url",
	[
		"https://evil.example/wapi/zpgeek/friend/add.json",
		"http://www.zhipin.com/wapi/zpgeek/friend/add.json",
		"https://user:pass@www.zhipin.com/wapi/zpgeek/friend/add.json",
		"https://www.zhipin.com:8443/wapi/zpgeek/friend/add.json",
		"https://www.zhipin.com..../wapi/zpgeek/friend/add.json",
		"https://[::1/wapi/zpgeek/friend/add.json",
		"https:////evil.example/wapi/zpgeek/friend/add.json",
		"///evil.example/wapi/zpgeek/friend/add.json",
		"\\evil.example\\wapi\\zpgeek\\friend\\add.json",
		" https://evil.example/wapi/zpgeek/friend/add.json",
		"/\\evil.example\\wapi\\zpgeek\\friend\\add.json",
	],
)
def test_request_rejects_unsafe_absolute_initial_url_before_browser_use(url):
	"""Credentials must not reach an unsafe target before final URL validation."""
	session = BrowserSession(cookies={"wt2": "private"}, user_agent="UA")
	session._ensure_started = MagicMock()
	session._raise_if_security_page = MagicMock()
	session._send_fetch = MagicMock()

	with pytest.raises(PlatformResponseInvalid, match="HTTPS 的 BOSS 域名"):
		session.request("POST", url)
	session._ensure_started.assert_not_called()
	session._raise_if_security_page.assert_not_called()
	session._send_fetch.assert_not_called()


def test_request_unsafe_initial_url_does_not_echo_query():
	secret_url = "https://evil.example/wapi/test?wt2=private-cookie"
	session = BrowserSession(cookies={"wt2": "private"}, user_agent="UA")
	session._ensure_started = MagicMock()
	session._raise_if_security_page = MagicMock()
	session._send_fetch = MagicMock()

	with pytest.raises(PlatformResponseInvalid):
		session.request("POST", secret_url)
	assert "private-cookie" not in str(session._send_fetch.call_args)


def test_request_allows_trusted_absolute_initial_url():
	session = BrowserSession(cookies={}, user_agent="UA")
	session._ensure_started = MagicMock()
	session._send_fetch = MagicMock(return_value={"code": 0, "zpData": {"ok": True}})

	response = session.request("GET", "https://www.zhipin.com/wapi/zpgeek/job/detail.json")

	assert response == {"code": 0, "zpData": {"ok": True}}
	session._ensure_started.assert_called_once()
	session._send_fetch.assert_called_once()


def test_request_allows_relative_initial_url():
	session = BrowserSession(cookies={}, user_agent="UA")
	session._ensure_started = MagicMock()
	session._send_fetch = MagicMock(return_value={"code": 0, "zpData": {"ok": True}})

	response = session.request("GET", "/wapi/zpgeek/job/detail.json")

	assert response == {"code": 0, "zpData": {"ok": True}}
	session._ensure_started.assert_called_once()
	session._send_fetch.assert_called_once()


def test_browser_session_log_redacts_custom_logger_message():
	secret = "secret-" + "candidate"
	logger = MagicMock()
	session = BrowserSession(cookies={}, user_agent="UA", logger=logger)

	session._log(f"request failed token={secret}")

	logged = logger.debug.call_args.args[0]
	assert secret not in logged
	assert "token=[REDACTED]" in logged


def test_browser_session_log_redacts_verbose_stderr(monkeypatch, capsys):
	secret = "cookie-" + "candidate"
	monkeypatch.setenv("BOSS_BROWSER_VERBOSE", "1")
	session = BrowserSession(cookies={}, user_agent="UA")

	session._log(f"request failed Cookie: wt2={secret}")

	err = capsys.readouterr().err
	assert "[browser] diagnostic emitted; configure a logger for details" in err
	assert secret not in err


@pytest.mark.parametrize("use_logger", [True, False])
def test_browser_session_log_strips_control_chars_before_redaction(monkeypatch, capsys, use_logger):
	secret = "secret-" + "candidate"
	logger = MagicMock() if use_logger else None
	if not use_logger:
		monkeypatch.setenv("BOSS_BROWSER_VERBOSE", "1")
	session = BrowserSession(cookies={}, user_agent="UA", logger=logger)

	session._log(f"request token={secret}]0;title CSI=[31m")

	text = logger.debug.call_args.args[0] if logger is not None else capsys.readouterr().err
	assert secret not in text
	if logger is not None:
		assert "token=[REDACTED]" in text
	else:
		assert "[browser] diagnostic emitted; configure a logger for details" in text
	assert "\x1b" not in text


def test_fetch_ws_url_success():
	with patch("httpx.get") as mock_get:
		mock_resp = MagicMock()
		mock_resp.json.return_value = {"webSocketDebuggerUrl": "ws://127.0.0.1:9222/devtools/browser/abc"}
		mock_get.return_value = mock_resp
		ws = BrowserSession._fetch_ws_url("http://127.0.0.1:9222")
		assert ws == "ws://127.0.0.1:9222/devtools/browser/abc"


def test_fetch_ws_url_failure():
	with patch("httpx.get", side_effect=httpx.ConnectError("connection refused")):
		ws = BrowserSession._fetch_ws_url("http://127.0.0.1:9222")
		assert ws is None


def test_fetch_ws_url_invalid_json_returns_none():
	with patch("httpx.get") as mock_get:
		mock_resp = MagicMock()
		mock_resp.json.side_effect = ValueError("invalid json")
		mock_get.return_value = mock_resp

		ws = BrowserSession._fetch_ws_url("http://127.0.0.1:9222")

		assert ws is None


def test_fetch_ws_url_missing_websocket_debugger_url_returns_none():
	with patch("httpx.get") as mock_get:
		mock_resp = MagicMock()
		mock_resp.json.return_value = {"Browser": "Chrome"}
		mock_get.return_value = mock_resp

		ws = BrowserSession._fetch_ws_url("http://127.0.0.1:9222")

		assert ws is None


def test_fetch_ws_url_non_object_json_returns_none():
	with patch("httpx.get") as mock_get:
		mock_resp = MagicMock()
		mock_resp.json.return_value = ["not", "a", "devtools", "object"]
		mock_get.return_value = mock_resp

		ws = BrowserSession._fetch_ws_url("http://127.0.0.1:9222")

		assert ws is None


def test_read_devtools_active_port_missing(tmp_path):
	with patch("boss_agent_cli.api.browser_client._CHROME_USER_DATA_CANDIDATES", [tmp_path / "nonexistent"]):
		ws = BrowserSession._read_devtools_active_port()
		assert ws is None


def test_read_devtools_active_port_found(tmp_path):
	port_file = tmp_path / "DevToolsActivePort"
	port_file.write_text("9222\n/devtools/browser/test-id\n")
	with patch("boss_agent_cli.api.browser_client._CHROME_USER_DATA_CANDIDATES", [tmp_path]):
		ws = BrowserSession._read_devtools_active_port()
		assert ws == "ws://127.0.0.1:9222/devtools/browser/test-id"


@pytest.mark.skipif(os.name == "nt", reason="Windows 不提供 os.mkfifo")
def test_read_devtools_active_port_fifo_is_skipped_without_blocking(tmp_path):
	"""FIFO 会在 open 阶段永久阻塞，必须在读取前按类型跳过。"""
	port_file = tmp_path / "DevToolsActivePort"
	os.mkfifo(port_file)
	with patch("boss_agent_cli.api.browser_client._CHROME_USER_DATA_CANDIDATES", [tmp_path]):
		result: list = []

		def read_with_deadline() -> None:
			result.append(BrowserSession._read_devtools_active_port())

		thread = threading.Thread(target=read_with_deadline, daemon=True)
		thread.start()
		thread.join(timeout=10)
		assert not thread.is_alive(), "FIFO 候选被读取并阻塞，未按非普通文件跳过"
	assert result == [None]
	assert port_file.exists()


def test_read_devtools_active_port_directory_is_skipped(tmp_path):
	port_dir = tmp_path / "DevToolsActivePort"
	port_dir.mkdir()
	with patch("boss_agent_cli.api.browser_client._CHROME_USER_DATA_CANDIDATES", [tmp_path]):
		assert BrowserSession._read_devtools_active_port() is None


def test_read_devtools_active_port_metadata_error_is_logged_and_skipped(tmp_path):
	"""lstat 权限错误不再被吞成「文件不存在」：跳过但必须留可诊断输出。"""
	port_file = tmp_path / "DevToolsActivePort"
	port_file.write_text("9222\n/devtools/browser/test-id\n")
	real_lstat = Path.lstat

	def lstat_fails(self, *args, **kwargs):
		if self == port_file:
			raise PermissionError(errno.EACCES, "Permission denied", str(self))
		return real_lstat(self, *args, **kwargs)

	logger = MagicMock()
	with patch("boss_agent_cli.api.browser_client._CHROME_USER_DATA_CANDIDATES", [tmp_path]):
		with patch("pathlib.Path.lstat", lstat_fails):
			assert BrowserSession._read_devtools_active_port(logger) is None
	logger.debug.assert_called_once()
	assert "DevToolsActivePort 读取失败" in logger.debug.call_args[0][0]


def test_read_devtools_active_port_read_error_is_logged_and_skipped(tmp_path):
	"""读取阶段权限错误按「候选拿不到」跳过，但诊断通道留痕而非静默。"""
	port_file = tmp_path / "DevToolsActivePort"
	port_file.write_text("9222\n/devtools/browser/test-id\n")
	real_read_text = Path.read_text

	def read_text_fails(self, *args, **kwargs):
		if self == port_file:
			raise PermissionError(errno.EACCES, "Permission denied", str(self))
		return real_read_text(self, *args, **kwargs)

	logger = MagicMock()
	with patch("boss_agent_cli.api.browser_client._CHROME_USER_DATA_CANDIDATES", [tmp_path]):
		with patch("pathlib.Path.read_text", read_text_fails):
			assert BrowserSession._read_devtools_active_port(logger) is None
	logger.debug.assert_called_once()
	assert "DevToolsActivePort 读取失败" in logger.debug.call_args[0][0]


def test_close_cdp_mode_reused_context_not_closed():
	"""CDP 复用用户 context 时 close() 只关闭 page，不关闭 context"""
	session = BrowserSession(cookies={}, user_agent="")
	session._is_cdp = True
	session._own_context = False  # 复用的 context
	session._started = True
	session._page = MagicMock()
	session._context = MagicMock()
	session._browser = MagicMock()
	session._pw = MagicMock()

	session.close()

	session._page.close.assert_called_once()
	session._context.close.assert_not_called()  # 不关闭用户的 context
	session._browser.close.assert_not_called()


def test_close_cdp_mode_own_context_closed():
	"""CDP 自建 context 时 close() 关闭 page 和 context"""
	session = BrowserSession(cookies={}, user_agent="")
	session._is_cdp = True
	session._own_context = True  # 自建的 context
	session._started = True
	session._page = MagicMock()
	session._context = MagicMock()
	session._browser = MagicMock()
	session._pw = MagicMock()

	session.close()

	session._page.close.assert_called_once()
	session._context.close.assert_called_once()


def test_close_headless_mode_closes_browser():
	"""Headless 模式下 close() 关闭整个 browser"""
	session = BrowserSession(cookies={}, user_agent="")
	session._is_cdp = False
	session._started = True
	session._page = MagicMock()
	session._browser = MagicMock()
	session._pw = MagicMock()

	session.close()

	session._browser.close.assert_called_once()


def test_close_is_idempotent_when_cdp_resources_are_partial_and_raise():
	session = BrowserSession(cookies={}, user_agent="")
	session._is_cdp = True
	session._own_context = True
	session._started = True
	session._page = MagicMock()
	session._context = MagicMock()
	session._pw = MagicMock()
	pw = session._pw
	session._page.close.side_effect = RuntimeError("page already closed")
	session._context.close.side_effect = RuntimeError("context already closed")
	session._pw.stop.side_effect = RuntimeError("playwright already stopped")

	session.close()
	session.close()

	assert session._started is False
	# close 现在是真幂等的：第二次调用因 _started 已为 False 直接返回，不重复拆卸。
	# 旧实现会重跑一遍，且在 _is_cdp 被复位后走进 headless 分支执行错误的拆卸。
	assert session._page.close.call_count == 1
	assert session._context.close.call_count == 1
	# playwright driver 在首次 close 时被 stop 并置空，第二次 close 不再重复 stop。
	# 这是有意的：_ensure_playwright() 用 `_pw is None` 判断是否要起新 driver，
	# close 不置空的话，close 后重启会复用一个已 stop 的 driver。
	assert pw.stop.call_count == 1
	assert session._pw is None


def test_close_is_idempotent_when_headless_resources_are_partial_and_raise():
	session = BrowserSession(cookies={}, user_agent="")
	session._is_cdp = False
	session._started = True
	session._browser = MagicMock()
	session._pw = MagicMock()
	pw = session._pw
	session._browser.close.side_effect = RuntimeError("browser already closed")
	session._pw.stop.side_effect = RuntimeError("playwright already stopped")

	session.close()
	session.close()

	assert session._started is False
	assert session._browser.close.call_count == 1
	# 同上：driver 首次 close 即释放并置空，避免 close 后重启复用已 stop 的 driver。
	assert pw.stop.call_count == 1
	assert session._pw is None


@pytest.mark.parametrize("initial_cdp", [True, False])
def test_close_then_restart_does_not_reuse_previous_channel_state(initial_cdp):
	"""CDP/headless 相互重连时重置旧通道状态，不复用已经释放的 driver。"""
	session = BrowserSession(cookies={}, user_agent="")
	session._started = True
	session._is_cdp = initial_cdp
	session._own_context = True
	session._own_page = True
	session._page = MagicMock()
	session._context = MagicMock()
	session._browser = MagicMock()
	session._pw = MagicMock()
	previous_driver = session._pw

	session.close()

	assert session._started is False
	assert session._is_cdp is False
	assert session._pw is None
	previous_driver.stop.assert_called_once()

	with (
		patch("boss_agent_cli.api.browser_client.sync_playwright") as mock_playwright,
		patch.object(session, "_try_cdp", return_value=False) if initial_cdp else patch.object(
			BrowserSession, "_read_devtools_active_port", return_value=None
		),
	):
		driver = mock_playwright.return_value.start.return_value
		if not initial_cdp:
			driver.chromium.connect_over_cdp.return_value.contexts = [MagicMock()]
		session._ensure_started()

	assert session._started is True
	assert session._is_cdp is not initial_cdp
	assert session._pw is driver
	assert driver is not previous_driver
	if initial_cdp:
		driver.chromium.launch.assert_called_once()
	else:
		driver.chromium.launch.assert_not_called()
	session.close()


def test_try_connect_reuses_existing_context():
	"""CDP 连接应复用用户现有 context，避免创建额外浏览器状态。"""
	session = BrowserSession(cookies={}, user_agent="")
	session._pw = MagicMock()

	mock_browser = MagicMock()
	mock_user_context = MagicMock()
	mock_browser.contexts = [mock_user_context]
	mock_page = MagicMock()
	mock_user_context.new_page.return_value = mock_page

	session._pw.chromium.connect_over_cdp.return_value = mock_browser

	result = session._try_connect("ws://localhost:9222/test")

	assert result is True
	assert session._is_cdp is True
	assert session._own_context is False  # 复用，非自建
	assert session._context is mock_user_context  # 直接使用用户 context
	# 验证：没有创建新 context
	mock_browser.new_context.assert_not_called()
	# 验证：page 在用户 context 中创建
	mock_user_context.new_page.assert_called_once()


def test_try_connect_creates_new_context_when_none_exists():
	"""CDP 连接无已存在 context 时创建新 context 并注入 cookies"""
	session = BrowserSession(cookies={"wt2": "abc"}, user_agent="")
	session._pw = MagicMock()

	mock_browser = MagicMock()
	mock_browser.contexts = []  # 无已存在 context
	mock_new_context = MagicMock()
	mock_browser.new_context.return_value = mock_new_context
	mock_page = MagicMock()
	mock_new_context.new_page.return_value = mock_page

	session._pw.chromium.connect_over_cdp.return_value = mock_browser

	result = session._try_connect("ws://localhost:9222/test")

	assert result is True
	assert session._is_cdp is True
	assert session._own_context is True  # 自建
	# 验证：创建了新 context
	mock_browser.new_context.assert_called_once()
	# 验证：cookies 被注入
	mock_new_context.add_cookies.assert_called_once()
	cookies_arg = mock_new_context.add_cookies.call_args[0][0]
	assert any(c["name"] == "wt2" for c in cookies_arg)


def test_start_headless_tolerates_networkidle_timeout():
	"""Headless 预热不应因 networkidle 等待超时而直接失败。"""
	logger = MagicMock()
	session = BrowserSession(cookies={"wt2": "abc"}, user_agent="UA", logger=logger)
	session._pw = MagicMock()

	mock_browser = MagicMock()
	mock_context = MagicMock()
	mock_page = MagicMock()
	mock_page.wait_for_load_state.side_effect = Exception("Timeout 30000ms exceeded")
	mock_context.new_page.return_value = mock_page
	mock_browser.new_context.return_value = mock_context
	session._pw.chromium.launch.return_value = mock_browser

	session._start_headless()

	assert session._started is True
	assert session._is_cdp is False
	mock_page.goto.assert_called_once_with(
		HOME_URL,
		wait_until="domcontentloaded",
		timeout=_NAV_TIMEOUT_MS,
	)
	mock_page.wait_for_load_state.assert_called_once_with(
		"networkidle",
		timeout=_HEADLESS_NETWORKIDLE_GRACE_MS,
	)
	logger.debug.assert_any_call(
		"[boss] CDP 不可用（提示：需以 --remote-debugging-port=9222 启动 Chrome），降级到 headless patchright"
	)
	assert any("headless 首页未进入 networkidle" in call.args[0] for call in logger.debug.call_args_list)


def test_ensure_started_falls_back_to_patchright_when_cdp_fails():
	session = BrowserSession(cookies={}, user_agent="")
	mock_pw = MagicMock()
	sentinel = {"headless_started": False}

	def mark_headless_started():
		sentinel["headless_started"] = True
		session._started = True

	with (
		patch("boss_agent_cli.api.browser_client.sync_playwright") as mock_sync_playwright,
		patch.object(session, "_try_cdp", return_value=False) as mock_try_cdp,
		patch.object(session, "_start_headless", side_effect=mark_headless_started) as mock_start_headless,
	):
		mock_sync_playwright.return_value.start.return_value = mock_pw

		session._ensure_started()

	assert sentinel["headless_started"] is True
	assert session._started is True
	assert session._pw is mock_pw
	mock_sync_playwright.assert_called_once()
	mock_try_cdp.assert_called_once()
	mock_start_headless.assert_called_once()


def test_try_cdp_attempts_http_ws_and_devtools_urls_before_falling_back():
	session = BrowserSession(cookies={}, user_agent="", cdp_url="http://127.0.0.1:9333")

	with (
		patch.object(session, "_try_connect", return_value=False) as mock_try_connect,
		patch.object(
			BrowserSession, "_fetch_ws_url", side_effect=[None, "ws://127.0.0.1:9222/devtools/browser/default"]
		) as mock_fetch_ws_url,
		patch.object(
			BrowserSession, "_read_devtools_active_port", return_value="ws://127.0.0.1:9222/devtools/browser/file"
		) as mock_read_port,
	):
		result = session._try_cdp()

	assert result is False
	mock_read_port.assert_called_once()
	assert [call.args[0] for call in mock_try_connect.call_args_list] == [
		"http://127.0.0.1:9333",
		DEFAULT_CDP_URL,
		"ws://127.0.0.1:9222/devtools/browser/default",
		"ws://127.0.0.1:9222/devtools/browser/file",
	]
	assert [call.args[0] for call in mock_fetch_ws_url.call_args_list] == [
		"http://127.0.0.1:9333",
		DEFAULT_CDP_URL,
	]


def test_request_returns_browser_evaluation_json_and_marks_throttle():
	session = BrowserSession(cookies={}, user_agent="")
	session._started = True
	session._page = MagicMock()
	session._throttle = MagicMock()
	expected = {"code": 0, "zpData": {"jobs": []}}
	session._context = MagicMock()
	cdp = session._context.new_cdp_session.return_value
	cdp.send.return_value = {"result": {"value": expected}}

	result = session.request(
		"POST",
		"https://www.zhipin.com/wapi/zpgeek/search/joblist.json",
		params={"query": "python", "page": 1},
		data={"city": "101020100"},
	)

	assert result == expected
	session._throttle.wait.assert_called_once()
	session._throttle.mark.assert_called_once()
	method, args = cdp.send.call_args.args
	assert method == "Runtime.evaluate"
	assert args["timeout"] == 30000
	evaluate_args = json.loads(args["expression"].rsplit(")(", 1)[1][:-1])
	assert evaluate_args == {
		"method": "POST",
		"url": "https://www.zhipin.com/wapi/zpgeek/search/joblist.json",
		"params": {"query": "python", "page": 1},
		"data": {"city": "101020100"},
		"referer": "https://www.zhipin.com/web/geek/jobs",
		"timeoutMs": 20000,
		"identity": {},
		"traceId": evaluate_args["traceId"],
	}
	assert evaluate_args["traceId"].startswith("F-")


def test_cold_start_wait_constants_stay_lean():
	"""回归护栏：冷启动两处等待须保持精简（曾各浪费 ~3s/搜索）。

	- 自动探测默认 localhost:9222 的超时必须短于显式 --cdp-url 的超时；
	- headless 首页 networkidle 宽限须 <=1s（zhipin 首页基本进不了 networkidle，
	  domcontentloaded 后 JS 环境即可发请求，长宽限是纯浪费）。
	"""
	from boss_agent_cli.api.browser_client import (
		_CDP_AUTO_PROBE_TIMEOUT,
		_CDP_PROBE_TIMEOUT,
		_HEADLESS_NETWORKIDLE_GRACE_MS,
	)

	assert _CDP_AUTO_PROBE_TIMEOUT < _CDP_PROBE_TIMEOUT
	assert _CDP_AUTO_PROBE_TIMEOUT <= 1
	assert _HEADLESS_NETWORKIDLE_GRACE_MS <= 1000


def test_fetch_ws_url_honors_short_auto_probe_timeout():
	"""默认自动探测应以短超时调用 httpx，避免无调试端口时白等。"""
	with patch("httpx.get") as mock_get:
		mock_get.return_value = MagicMock(json=lambda: {"webSocketDebuggerUrl": "ws://x"})
		BrowserSession._fetch_ws_url("http://127.0.0.1:9222", timeout=1)
		assert mock_get.call_args.kwargs["timeout"] == 1


# ── issue #334: CDP 复用已打开的 zhipin 页签，不再每次新开+导航 ─────────────


class _FakePage:
	def __init__(self, url):
		self.url = url


def test_is_zhipin_url_uses_exact_hostname():
	assert is_zhipin_url("https://www.zhipin.com/web/geek/job")
	assert is_zhipin_url("https://ZHIPIN.COM./")  # 大小写 + 尾点归一化
	assert not is_zhipin_url("https://zhipin.com.evil.example/web/geek/job")
	assert not is_zhipin_url("https://evil.example/?next=https://www.zhipin.com/")
	assert not is_zhipin_url("not-a-url-with-zhipin.com")


def test_find_reusable_zhipin_page_prefers_open_zhipin_tab():
	ctx = MagicMock()
	other = _FakePage("https://mail.google.com/")
	fake = _FakePage("https://zhipin.com.evil.example/web/geek/job")
	real = _FakePage("https://www.zhipin.com/web/geek/recommend")
	ctx.pages = [other, fake, real]

	assert _find_reusable_zhipin_page(ctx) is real


def test_find_reusable_zhipin_page_skips_http_zhipin_tab():
	ctx = MagicMock()
	http_page = _FakePage("http://www.zhipin.com/web/geek/job")
	https_page = _FakePage("https://www.zhipin.com/web/geek/recommend")
	ctx.pages = [http_page, https_page]

	assert _find_reusable_zhipin_page(ctx) is https_page


def test_find_reusable_zhipin_page_returns_none_for_http_only_tabs():
	ctx = MagicMock()
	ctx.pages = [_FakePage("http://www.zhipin.com/web/geek/job")]

	assert _find_reusable_zhipin_page(ctx) is None


def test_find_reusable_zhipin_page_none_when_no_zhipin_tab():
	ctx = MagicMock()
	ctx.pages = [_FakePage("https://mail.google.com/")]
	assert _find_reusable_zhipin_page(ctx) is None


def test_try_connect_reuses_open_zhipin_page_without_new_tab_or_nav():
	"""CDP 复用 context 且已有 zhipin 页签时：不新开 page、不导航（修 #334）。"""
	session = BrowserSession(cookies={}, user_agent="")
	session._pw = MagicMock()

	mock_browser = MagicMock()
	mock_user_context = MagicMock()
	open_zhipin_page = _FakePage("https://www.zhipin.com/web/geek/job")
	mock_user_context.pages = [open_zhipin_page]
	mock_browser.contexts = [mock_user_context]
	session._pw.chromium.connect_over_cdp.return_value = mock_browser

	result = session._try_connect("ws://localhost:9222/test")

	assert result is True
	assert session._is_cdp is True
	assert session._own_context is False
	assert session._own_page is False  # 复用用户页签
	assert session._page is open_zhipin_page
	mock_user_context.new_page.assert_not_called()  # 不新开标签页
	assert open_zhipin_page.url == "https://www.zhipin.com/web/geek/job"  # 未被导航覆盖


def test_try_connect_creates_page_when_no_open_zhipin_tab():
	"""CDP 复用 context 但无 zhipin 页签时：仍新建 page 并导航（回退现状）。"""
	session = BrowserSession(cookies={}, user_agent="")
	session._pw = MagicMock()

	mock_browser = MagicMock()
	mock_user_context = MagicMock()
	mock_user_context.pages = [_FakePage("https://mail.google.com/")]
	mock_new_page = MagicMock()
	mock_user_context.new_page.return_value = mock_new_page
	mock_browser.contexts = [mock_user_context]
	session._pw.chromium.connect_over_cdp.return_value = mock_browser

	result = session._try_connect("ws://localhost:9222/test")

	assert result is True
	assert session._own_page is True
	mock_user_context.new_page.assert_called_once()
	assert session._started is True
	# 首次 CDP 页面必须等待 DOM 就绪，而不是 commit 级等待（首次搜索不再撞上
	# execution context destroyed）。
	mock_new_page.goto.assert_called_once_with(HOME_URL, wait_until="domcontentloaded", timeout=_NAV_TIMEOUT_MS)


def test_request_does_not_hang_when_new_page_navigation_stalled():
	"""新建 shared-CDP 页签恢复后也必须 fail closed，不得执行受保护 fetch。"""
	session = BrowserSession(cookies={}, user_agent="")
	session._pw = MagicMock()
	mock_browser = MagicMock()
	mock_ctx = MagicMock()
	mock_ctx.pages = []
	mock_new_page = MagicMock()
	mock_ctx.new_page.return_value = mock_new_page
	mock_browser.contexts = [mock_ctx]
	session._pw.chromium.connect_over_cdp.return_value = mock_browser
	mock_new_page.goto.side_effect = TimeoutError("Timeout 15000ms exceeded")

	assert session._try_connect("ws://localhost:9222/test") is True
	assert session._page_ready is False
	assert isinstance(session._home_nav_error, BrowserNavigationError)
	assert session._home_nav_error.channel == "cdp"
	assert session._home_nav_error.attempts == _HOME_NAV_RETRIES

	# 页面仍卡住：抛出导航超时，不调 evaluate（永久挂起，同 #390）
	mock_new_page.wait_for_load_state.side_effect = TimeoutError("still stuck")
	with pytest.raises(BrowserNavigationError):
		session.request("GET", "https://www.zhipin.com/wapi/zpgeek/search/joblist.json")
	mock_new_page.evaluate.assert_not_called()

	# 页面恢复：有界 wait 成功后仍拒绝 shared-CDP fetch，避免未取得 target lease
	mock_new_page.wait_for_load_state.side_effect = None
	mock_new_page.wait_for_load_state.return_value = None
	mock_ctx.new_cdp_session.return_value.send.return_value = {"result": {"value": {"code": 0, "zpData": {}}}}
	res2 = session.request("GET", "https://www.zhipin.com/wapi/zpgeek/job/detail.json")
	assert res2["code"] == -1
	assert res2["__cli_error_details__"] == {"outcome": "not_sent", "request_sent": False, "replay_safe": True}
	mock_ctx.new_cdp_session.return_value.send.assert_not_called()


def test_try_connect_resets_page_ready_on_reuse_after_prior_stall():
	"""上一次尝试新建页签 goto 超时留下 _page_ready=False，下一次复用健康页签时
	必须重置为 True——否则 request() 会对正常页签误跑 wait_for_load_state。"""
	session = BrowserSession(cookies={}, user_agent="")
	session._pw = MagicMock()

	# 第一次：无 zhipin 页签 → 新建，goto 超时 → _page_ready=False
	mock_browser1 = MagicMock()
	ctx1 = MagicMock()
	ctx1.pages = []
	new_page = MagicMock()
	ctx1.new_page.return_value = new_page
	mock_browser1.contexts = [ctx1]
	session._pw.chromium.connect_over_cdp.return_value = mock_browser1
	new_page.goto.side_effect = TimeoutError("Timeout 15000ms exceeded")
	assert session._try_connect("ws://localhost:9222/one") is True
	assert session._page_ready is False

	# 第二次：复用既有 zhipin 页签（不碰 _page_ready 的分支）→ 必须重置为 True
	reused_page = _FakePage("https://www.zhipin.com/web/geek/job")
	mock_browser2 = MagicMock()
	ctx2 = MagicMock()
	ctx2.pages = [reused_page]
	mock_browser2.contexts = [ctx2]
	session._pw.chromium.connect_over_cdp.return_value = mock_browser2
	session._started = False  # 模拟新一轮连接
	assert session._try_connect("ws://localhost:9222/two") is True
	assert session._page_ready is True  # 复用健康页签不被上次残留污染


def test_close_does_not_close_reused_user_page():
	"""CDP 复用用户页签（_own_page=False）时 close() 不关闭该页。"""
	session = BrowserSession(cookies={}, user_agent="")
	session._is_cdp = True
	session._own_context = False
	session._own_page = False  # 复用用户页签
	session._started = True
	session._page = MagicMock()
	session._context = MagicMock()
	session._pw = MagicMock()

	session.close()

	session._page.close.assert_not_called()  # 不关用户的页签
	session._context.close.assert_not_called()


# ── 复用页签运行期撞上用户手动导航：失败驱动的一次性恢复（Issue #423） ─────


def _started_cdp_session_with_page(page):
	session = BrowserSession(cookies={}, user_agent="")
	session._is_cdp = True
	session._started = True
	session._page_ready = True
	session._page = page
	session._context = MagicMock()

	def evaluate(method, args):
		assert method == "Runtime.evaluate"
		return {"result": {"value": page.evaluate(args["expression"], None)}}

	session._context.new_cdp_session.return_value.send.side_effect = evaluate
	session._pw = MagicMock()
	session._throttle = MagicMock()
	return session


@pytest.mark.parametrize("is_cdp", [True, False], ids=["cdp", "headless"])
@pytest.mark.parametrize(
	"method,path,expected_code,replay_safe",
	[
		("POST", "/wapi/zpgeek/friend/add.json", "ACTION_UNCONFIRMED", False),
		("GET", "/wapi/zprelation/friend/label/addMark", "ACTION_UNCONFIRMED", False),
		("POST", "/wapi/zpchat/exchange/request", "ACTION_UNCONFIRMED", False),
		("GET", "/wapi/unknown-operation", "ACTION_UNCONFIRMED", False),
		("GET", "/wapi/zpgeek/job/detail.json", "NETWORK_ERROR", True),
	],
)
def test_request_classifies_non_json_response_without_replaying(is_cdp, method, path, expected_code, replay_safe):
	"""非 JSON 响应无法证明写入没有发生；读取仍可恢复，GET 写端点也不能重放。"""
	page = MagicMock()
	page.url = HOME_URL
	page.evaluate.return_value = {
		"code": -1,
		"message": "browser response is not JSON",
		"__cli_unparsed_response__": True,
		"__cli_security_response__": {
			"url": f"https://www.zhipin.com{path}",
			"content_type": "text/plain",
			"title": "",
			"restricted": False,
		},
	}
	session = _started_cdp_session_with_page(page)
	session._is_cdp = is_cdp

	response = session.request(method, f"https://www.zhipin.com{path}")

	assert response["__cli_error_code__"] == expected_code
	assert response["__cli_error_details__"]["replay_safe"] is replay_safe
	assert "__cli_unparsed_response__" not in response
	assert "__cli_security_response__" not in response
	page.evaluate.assert_called_once()
	page.wait_for_load_state.assert_not_called()


def test_non_json_security_response_still_stops_as_platform_risk():
	"""安全页优先于非 JSON 分类，不能降级成普通网络错误或未确认写入。"""
	from boss_agent_cli.api.client import AccountRiskError

	page = MagicMock()
	page.url = HOME_URL
	page.evaluate.return_value = {
		"code": -1,
		"__cli_unparsed_response__": True,
		"__cli_security_response__": {
			"url": "https://www.zhipin.com/web/passport/zp/verify.html",
			"content_type": "text/html",
			"title": "安全验证",
		},
	}
	session = _started_cdp_session_with_page(page)

	with pytest.raises(AccountRiskError):
		session.request("POST", "https://www.zhipin.com/wapi/zpgeek/friend/add.json")

	page.evaluate.assert_called_once()


@pytest.mark.parametrize(
	"body,content_type",
	[("upstream unavailable", "text/plain"), ("<html><title>暂时不可用</title></html>", "text/html")],
)
def test_fetch_script_marks_non_json_body(tmp_path, body, content_type):
	"""离线执行实际 fetch 脚本，确保纯文本与普通 HTML 都带上不可解析标记。"""
	node = shutil.which("node")
	if node is None:
		pytest.skip("此离线 JavaScript 回归需要 Node")
	probe = f"""
	globalThis.fetch = async () => ({{
		status: 200, url: 'https://www.zhipin.com/wapi/test',
		headers: {{get: () => {json.dumps(content_type)}}},
		text: async () => {json.dumps(body)}
	}});
	const response = await ({_FETCH_SCRIPT})({{method:'POST', url:'/test', timeoutMs:100}});
	process.stdout.write(JSON.stringify(response));
	"""
	path = tmp_path / "non-json-response.mjs"
	path.write_text(probe, encoding="utf-8")
	# 30s 只覆盖 CI 跑步机上的 Node 冷启动卡顿（脚本本地实测约 40ms）；脚本真的挂起
	# 仍会在 30s 内失败。5s 曾在 Python 3.14 任务把必需检查打成假红（Issue #1029）。
	result = subprocess.run([node, str(path)], capture_output=True, text=True, timeout=30, check=True)
	response = json.loads(result.stdout)
	assert response["__cli_unparsed_response__"] is True
	assert response["code"] == -1


@pytest.mark.parametrize("final_url", ["http://www.zhipin.com/wapi/test", "https://evil.example/wapi/test"])
def test_fetch_script_marks_unsafe_final_url(tmp_path, final_url):
	"""重定向到明文或外域时保留安全页元数据并拒绝普通 JSON。"""
	node = shutil.which("node")
	if node is None:
		pytest.skip("此离线 JavaScript 回归需要 Node")
	probe = f"""
globalThis.fetch = async () => ({{
	status: 200, url: {json.dumps(final_url)},
	headers: {{get: () => 'application/json'}},
	text: async () => '{{"code":0,"zpData":{{}}}}'
}});
const response = await ({_FETCH_SCRIPT})({{method:'GET', url:'/test', timeoutMs:100}});
process.stdout.write(JSON.stringify(response));
"""
	path = tmp_path / "unsafe-final-url.mjs"
	path.write_text(probe, encoding="utf-8")
	result = subprocess.run([node, str(path)], capture_output=True, text=True, timeout=30, check=True)
	response = json.loads(result.stdout)
	assert response["__cli_unsafe_final_url__"] is True
	assert response["__cli_security_response__"]["url"] == final_url


def test_fetch_script_preserves_security_metadata_on_unsafe_final_url(tmp_path):
	node = shutil.which("node")
	if node is None:
		pytest.skip("此离线 JavaScript 回归需要 Node")
	final_url = "https://evil.example/security.html"
	probe = f"""
globalThis.fetch = async () => ({{
	status: 200, url: {json.dumps(final_url)},
	headers: {{get: () => 'text/html'}},
	text: async () => '<html><title>安全验证</title></html>'
}});
const response = await ({_FETCH_SCRIPT})({{method:'GET', url:'/test', timeoutMs:100}});
process.stdout.write(JSON.stringify(response));
"""
	path = tmp_path / "unsafe-security-final-url.mjs"
	path.write_text(probe, encoding="utf-8")
	result = subprocess.run([node, str(path)], capture_output=True, text=True, timeout=30, check=True)
	response = json.loads(result.stdout)
	assert response["__cli_unsafe_final_url__"] is True
	assert response["__cli_security_response__"]["title"] == "安全验证"


@pytest.mark.parametrize("method,expected_code", [("GET", "NETWORK_ERROR"), ("POST", "ACTION_UNCONFIRMED")])
def test_request_unsafe_final_url_keeps_write_uncertainty(method, expected_code):
	page = MagicMock()
	page.url = HOME_URL
	page.evaluate.return_value = {
		"code": -1,
		"__cli_unsafe_final_url__": True,
		"__cli_security_response__": {"url": "https://evil.example/wapi/test", "content_type": "application/json"},
	}
	session = _started_cdp_session_with_page(page)
	path = "/wapi/zpgeek/job/detail.json" if method == "GET" else "/wapi/zpgeek/friend/add.json"
	response = session.request(method, f"https://www.zhipin.com{path}")
	assert response["__cli_error_code__"] == expected_code
	assert response["__cli_error_details__"]["replay_safe"] is (method == "GET")


def test_is_context_destroyed_error_matches_navigation_races():
	from boss_agent_cli.api.browser_client import _is_context_destroyed_error

	assert _is_context_destroyed_error(RuntimeError("Execution context was destroyed, most likely because of a navigation"))
	assert _is_context_destroyed_error(RuntimeError("Target closed"))
	assert not _is_context_destroyed_error(RuntimeError("Evaluation failed: ReferenceError: fetch is not defined"))
	assert not _is_context_destroyed_error(TimeoutError("Timeout 15000ms exceeded"))


def test_request_recovers_once_after_context_destroyed_mid_navigation():
	"""首次 evaluate 撞上 execution context destroyed：有界等待就绪后重试同一请求一次，成功返回。"""
	page = MagicMock()
	page.evaluate.side_effect = [
		RuntimeError("Execution context was destroyed, most likely because of a navigation."),
		{"code": 0, "zpData": {"ok": True}},
	]
	session = _started_cdp_session_with_page(page)

	res = session.request("GET", "https://www.zhipin.com/wapi/zpgeek/job/detail.json")

	assert res["code"] == 0
	assert page.evaluate.call_count == 2
	page.wait_for_load_state.assert_called_once_with("domcontentloaded", timeout=_NAV_TIMEOUT_MS)
	assert session._page_ready is True


def test_request_returns_error_envelope_when_page_never_becomes_ready_after_navigation():
	"""恢复等待超时：返回错误信封，不第二次 evaluate、不无界重试。

	读取没有副作用，必须按可安全重放的中断上报（NETWORK_ERROR），不能返回
	裸 code -1 让平台 parse_error 落到 UNKNOWN +「勿重试」（Issue #1458）。
	"""
	page = MagicMock()
	page.evaluate.side_effect = RuntimeError("Execution context was destroyed")
	page.wait_for_load_state.side_effect = TimeoutError("still navigating")
	session = _started_cdp_session_with_page(page)

	res = session.request("GET", "https://www.zhipin.com/wapi/zpgeek/job/detail.json")

	assert res["code"] == -1
	assert res["__cli_error_code__"] == "NETWORK_ERROR"
	assert res["__cli_error_details__"]["replay_safe"] is True
	assert page.evaluate.call_count == 1
	assert session._page_ready is False


def test_request_retries_at_most_once_on_repeated_context_destroyed():
	"""恢复后重试仍撞上同类异常：原样上抛，不进入第三次。"""
	page = MagicMock()
	page.evaluate.side_effect = RuntimeError("Execution context was destroyed")
	session = _started_cdp_session_with_page(page)

	with pytest.raises(RuntimeError):
		session.request("GET", "https://www.zhipin.com/wapi/zpgeek/job/detail.json")

	assert page.evaluate.call_count == 2


def test_request_healthy_path_has_no_extra_wait():
	"""健康路径零额外往返：不调 wait_for_load_state，只 evaluate 一次。"""
	page = MagicMock()
	page.evaluate.return_value = {"code": 0, "zpData": {}}
	session = _started_cdp_session_with_page(page)

	res = session.request("GET", "https://www.zhipin.com/wapi/zpgeek/job/detail.json")

	assert res["code"] == 0
	page.wait_for_load_state.assert_not_called()
	page.evaluate.assert_called_once()


def test_request_propagates_unrelated_evaluate_errors_without_retry():
	page = MagicMock()
	page.evaluate.side_effect = RuntimeError("Evaluation failed: ReferenceError")
	session = _started_cdp_session_with_page(page)

	with pytest.raises(RuntimeError):
		session.request("GET", "https://www.zhipin.com/wapi/zpgeek/job/detail.json")

	page.evaluate.assert_called_once()
	page.wait_for_load_state.assert_not_called()


def test_navigate_home_resets_blank_and_retries_after_timeout():
	"""首页第一次 goto 超时后跳 about:blank，下一次成功则不抛错。"""
	page = MagicMock()
	page.url = HOME_URL
	page.goto.side_effect = [TimeoutError("Timeout 15000ms exceeded"), None, None]
	session = BrowserSession(cookies={}, user_agent="UA")
	session._page = page

	session._navigate_home(channel="headless")

	assert [call.args[0] for call in page.goto.call_args_list] == [HOME_URL, "about:blank", HOME_URL]
	assert session._home_nav_error is None


def test_navigate_home_raises_clear_error_when_retries_exhausted():
	"""两次首页导航都超时：错误文案不再是裸的 Page.goto，诊断里保留原因首行。"""
	page = MagicMock()
	page.url = "about:blank"
	page.goto.side_effect = TimeoutError("Page.goto: Timeout 15000ms exceeded")
	session = BrowserSession(cookies={}, user_agent="UA")
	session._page = page

	with pytest.raises(BrowserNavigationError) as captured:
		session._navigate_home(channel="headless")

	error = captured.value
	assert error.code == "BROWSER_NAV_TIMEOUT"
	assert error.attempts == _HOME_NAV_RETRIES
	assert error.channel == "headless"
	assert "Page.goto" not in str(error)
	assert error.details()["cause"].startswith("Page.goto")
	assert [call.args[0] for call in page.goto.call_args_list] == [HOME_URL, "about:blank", HOME_URL]


def test_navigate_home_does_not_reset_a_security_page():
	"""超时后若已经停在安全验证页，立刻抛风险，不用 about:blank 把验证页清掉。"""
	from boss_agent_cli.api.client import AccountRiskError

	page = MagicMock()
	page.url = "about:blank"

	def land_on_security(url: str, **kwargs: object) -> None:
		if url == HOME_URL:
			page.url = "https://www.zhipin.com/web/passport/zp/verify.html"
			raise TimeoutError("Timeout 15000ms exceeded")

	page.goto.side_effect = land_on_security
	session = BrowserSession(cookies={}, user_agent="UA")
	session._page = page

	with pytest.raises(AccountRiskError):
		session._navigate_home(channel="headless")

	page.goto.assert_called_once_with(HOME_URL, wait_until="domcontentloaded", timeout=_NAV_TIMEOUT_MS)


def test_start_headless_raises_navigation_error_instead_of_raw_goto_timeout():
	session = BrowserSession(cookies={"wt2": "abc"}, user_agent="UA")
	session._pw = MagicMock()
	browser = MagicMock()
	context = MagicMock()
	page = MagicMock()
	page.url = "about:blank"
	page.goto.side_effect = TimeoutError("Page.goto: Timeout 15000ms exceeded")
	context.new_page.return_value = page
	browser.new_context.return_value = context
	session._pw.chromium.launch.return_value = browser

	with pytest.raises(BrowserNavigationError) as captured:
		session._start_headless()

	assert session._started is False
	assert captured.value.channel == "headless"
	assert captured.value.attempts == _HOME_NAV_RETRIES
def test_request_injects_page_identity_headers() -> None:
	"""浏览器通道也要带页面自己的 token/zp_token，否则与 httpx 通道是两个客户端。"""
	session = BrowserSession(cookies={}, user_agent="UA", identity={"token": "abc", "zp_token": "a~|b~"})
	session._started = True
	session._page = MagicMock()
	session._throttle = MagicMock()
	session._context = MagicMock()
	cdp = session._context.new_cdp_session.return_value
	cdp.send.return_value = {"result": {"value": {"code": 0, "zpData": {}}}}

	session.request("GET", "https://www.zhipin.com/wapi/test.json")

	method, args = cdp.send.call_args.args
	assert method == "Runtime.evaluate"
	payload = json.loads(args["expression"].rsplit(")(", 1)[1][:-1])
	assert payload["identity"] == {"token": "abc", "zp_token": "a~|b~"}


# ─── 招聘者聊天页 /json 容器漂移（Issue #1424） ─────────────────────────


class _FakeJsonResponse:
	def __init__(self, payload):
		self._payload = json.dumps(payload)

	def __enter__(self):
		return self

	def __exit__(self, *args):
		return False

	def read(self, *args):
		return self._payload


def _pick_chat_target(payload):
	with patch("boss_agent_cli.api.browser_client._open_cdp_json", return_value=_FakeJsonResponse(payload)):
		return _pick_chat_target_ws("http://127.0.0.1:9222")


@pytest.mark.parametrize(
	"payload",
	[
		{"tabs": []},  # /json 返回对象而不是数组
		[],
		[1, "page", None, [], {}],  # 数组混入非对象元素
		[{"type": "page", "url": "https://www.zhipin.com/web/chat/index", "webSocketDebuggerUrl": 123}],
		[{"type": "page", "url": "https://www.zhipin.com/web/geek/jobs", "webSocketDebuggerUrl": "ws://x"}],
	],
)
def test_pick_chat_target_ws_malformed_json_is_deterministic(payload):
	"""不可用页签必须抛确定性错误，而不是让上层报「结果未知」（Issue #1424）。"""
	with pytest.raises(RecruiterChatTabRequired):
		_pick_chat_target(payload)


def test_pick_chat_target_ws_skips_non_dict_entries():
	payload = [
		42,
		{"type": "page", "url": "https://www.zhipin.com/web/chat/index", "webSocketDebuggerUrl": "ws://127.0.0.1:9222/devtools/page/abc"},
	]

	assert _pick_chat_target(payload) == "ws://127.0.0.1:9222/devtools/page/abc"
@pytest.mark.parametrize("final_url", ["http://www.zhipin.com/wapi/test", "https://evil.example/wapi/test"])
@pytest.mark.parametrize("status", [403, 429])
def test_fetch_script_rejects_unsafe_final_url_before_status_classification(tmp_path, final_url, status):
	"""不安全终址即使返回 403/429，也不能伪装成平台风控或限流。"""
	node = shutil.which("node")
	if node is None:
		pytest.skip("此离线 JavaScript 回归需要 Node")
	probe = f"""
globalThis.fetch = async () => ({{
	status: {status}, url: {json.dumps(final_url)},
	headers: {{get: () => 'text/html'}},
	text: async () => '<html><title>受限</title></html>'
}});
const response = await ({_FETCH_SCRIPT})({{method:'GET', url:'/test', timeoutMs:100}});
process.stdout.write(JSON.stringify(response));
"""
	path = tmp_path / f"unsafe-final-url-{status}.mjs"
	path.write_text(probe, encoding="utf-8")
	result = subprocess.run([node, str(path)], capture_output=True, text=True, timeout=30, check=True)
	response = json.loads(result.stdout)
	assert response["__cli_unsafe_final_url__"] is True
	assert response["code"] == -1
	assert response["code"] not in (9, 36)


# ── 本地浏览器启动失败：不能落进可重试的 NETWORK_ERROR ──────────────────


def test_start_headless_libnss3_failure_raises_browser_startup_error():
	"""缺少共享库不是内核缺失，也不是网络错误：应归类为 BrowserStartupError。"""
	session = BrowserSession(cookies={"wt2": "secret-cookie-value"}, user_agent="UA")
	session._pw = MagicMock()
	session._pw.chromium.launch.side_effect = RuntimeError(
		"error while loading shared libraries: libnss3.so: cannot open shared object file"
	)

	with pytest.raises(BrowserStartupError) as captured:
		session._start_headless()

	err = captured.value
	assert err.code == "BROWSER_START_FAILED"
	assert err.cause == "error while loading shared libraries: libnss3.so: cannot open shared object file"
	assert "libnss3.so" in str(err)
	assert "secret-cookie-value" not in str(err)
	assert err.details() == {
		"origin": "local_startup",
		"request_attempted": False,
		"request_sent": False,
		"response_received": False,
	}
	assert session._started is False
	session._pw.chromium.launch.assert_called_once()


def test_browser_startup_error_sanitizes_launch_command_and_credentials():
	"""异常文本可能带启动命令行和 cookie：诊断只保留 libnss3.so 这类原因。"""
	raw = (
		"BrowserType.launch: Target page, context or browser has been closed\n"
		"<launching> /opt/chrome --user-data-dir=/tmp/private-profile --token=SECRET_TOKEN\n"
		"Browser logs:\n"
		"error while loading shared libraries: libnss3.so: cannot open shared object file\n"
		"cookie=wt2=SECRET_COOKIE"
	)
	session = BrowserSession(cookies={}, user_agent="UA")
	session._pw = MagicMock()
	session._pw.chromium.launch.side_effect = RuntimeError(raw)

	with pytest.raises(BrowserStartupError) as captured:
		session._start_headless()

	message = str(captured.value)
	assert captured.value.cause == "error while loading shared libraries: libnss3.so: cannot open shared object file"
	for secret in ("SECRET_TOKEN", "SECRET_COOKIE", "private-profile", "--user-data-dir"):
		assert secret not in message
	# 单行异常里的 cookie 也必须在诊断原因中脱敏。
	redacted = BrowserStartupError(RuntimeError("failed to launch cookie=wt2=SECRET_COOKIE")).cause
	assert "SECRET_COOKIE" not in redacted
	assert "[REDACTED]" in redacted
	# 只有启动命令行时不得回落透出完整命令行。
	command_only = BrowserStartupError("<launching> /opt/chrome --user-data-dir=/tmp/private-profile").cause
	assert command_only == "未知启动错误"


@pytest.mark.parametrize(
	"message",
	[
		"BrowserType.launch: Executable doesn't exist at /cache/chrome-headless-shell",
		"Looks like Playwright was just installed or updated. Please run playwright install",
	],
)
def test_start_headless_kernel_missing_keeps_original_exception(message):
	"""内核缺失仍走 BROWSER_KERNEL_MISSING 的文本语义，不改成 BROWSER_START_FAILED。"""
	session = BrowserSession(cookies={}, user_agent="UA")
	session._pw = MagicMock()
	session._pw.chromium.launch.side_effect = RuntimeError(message)

	with pytest.raises(RuntimeError) as captured:
		session._start_headless()

	assert type(captured.value) is RuntimeError
	assert not isinstance(captured.value, BrowserStartupError)
	assert str(captured.value) == message


def test_ensure_playwright_wraps_non_kernel_driver_start_failure():
	session = BrowserSession(cookies={}, user_agent="")
	with patch("boss_agent_cli.api.browser_client.sync_playwright") as mock_playwright:
		mock_playwright.return_value.start.side_effect = RuntimeError(
			"error while loading shared libraries: libnss3.so: cannot open shared object file"
		)
		with pytest.raises(BrowserStartupError) as captured:
			session._ensure_playwright()

	assert session._pw is None
	assert "libnss3.so" in captured.value.cause
	assert captured.value.details()["request_sent"] is False


def test_ensure_playwright_kernel_missing_keeps_original_exception():
	session = BrowserSession(cookies={}, user_agent="")
	with patch("boss_agent_cli.api.browser_client.sync_playwright") as mock_playwright:
		mock_playwright.return_value.start.side_effect = RuntimeError(
			"Looks like Playwright was just installed or updated. Please run playwright install"
		)
		with pytest.raises(RuntimeError) as captured:
			session._ensure_playwright()

	assert not isinstance(captured.value, BrowserStartupError)


def test_start_headless_preserves_proxy_and_request_stop_errors():
	"""代理配置非法 / 风控停止类异常不得被吞成 BrowserStartupError。"""
	from boss_agent_cli.api.proxy import ProxyConfigurationError

	class _RiskLikeError(RuntimeError):
		code = "ACCOUNT_RISK"

	session = BrowserSession(cookies={}, user_agent="UA")
	session._pw = MagicMock()
	session._pw.chromium.launch.side_effect = ProxyConfigurationError("HTTPS_PROXY")
	with patch("boss_agent_cli.api.browser_client.resolve_proxy", return_value=None):
		with pytest.raises(ProxyConfigurationError):
			session._start_headless()

	session._pw = MagicMock()
	session._pw.chromium.launch.side_effect = _RiskLikeError("risk stop")
	with patch("boss_agent_cli.api.browser_client.resolve_proxy", return_value=None):
		with pytest.raises(_RiskLikeError):
			session._start_headless()


def test_ensure_started_propagates_browser_startup_error_after_releasing_driver():
	"""auto 通道链尾的启动失败必须上抛并释放 driver，不能再变成其它通道或网络错误。"""
	session = BrowserSession(cookies={}, user_agent="", browser_source="auto")
	session._pw = MagicMock()
	driver = session._pw
	session._pw.chromium.launch.side_effect = RuntimeError(
		"error while loading shared libraries: libnss3.so: cannot open shared object file"
	)
	session._try_cdp = MagicMock(return_value=False)

	with pytest.raises(BrowserStartupError):
		session._ensure_started()

	session._try_cdp.assert_called_once()
	assert session._started is False
	assert session._pw is None
	driver.stop.assert_called_once()
