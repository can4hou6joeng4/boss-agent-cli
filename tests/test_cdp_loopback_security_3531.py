"""CDP 回环边界回归：配置、探测与裸 CDP 连接都不得信任公网主机。"""

import json
from unittest.mock import MagicMock, patch

import pytest

from boss_agent_cli.api import cdp_risk_lock
from boss_agent_cli.api.browser_client import (
	BrowserSession,
	ChatTabCdpUnreachable,
	RecruiterChatTabRequired,
	_CdpNoRedirectHandler,
	_open_cdp_json,
	_pick_chat_target_ws,
	read_cdp_stoken_hash,
)
from boss_agent_cli.api.browser_urls import (
	is_loopback_host,
	is_valid_cdp_http_url,
	is_valid_cdp_ws_url,
)
from boss_agent_cli.auth.browser import probe_cdp
from boss_agent_cli.config import CDP_URL_REQUIREMENT, is_valid_cdp_url


class _FakeJsonResponse:
	def __init__(self, payload):
		self._payload = json.dumps(payload)

	def __enter__(self):
		return self

	def __exit__(self, *args):
		return False

	def read(self, *args):
		return self._payload


class _FakeUrlResponse:
	def __init__(self, final_url):
		self._final_url = final_url
		self.closed = False

	def __enter__(self):
		return self

	def __exit__(self, *args):
		return False

	def geturl(self):
		return self._final_url

	def close(self):
		self.closed = True


def _httpx_response(payload):
	response = MagicMock()
	response.json.return_value = payload
	return response


@pytest.mark.parametrize(
	"host",
	[
		"127.0.0.1",
		"127.0.0.1.",
		"::1",
		"[::1]",
		"0:0:0:0:0:0:0:1",
		"[0:0:0:0:0:0:0:1]",
		"127.0.0.2",
		"localhost",
		"LOCALHOST.",
	],
)
def test_loopback_host_accepts_normalized_literals(host):
	assert is_loopback_host(host) is True


@pytest.mark.parametrize(
	"host",
	[
		"127.0.0.1.evil.example",
		"evil.127.0.0.1",
		"localhost.evil.example",
		"notlocalhost",
		"localhost..",
		"0.0.0.0",
		"192.168.1.10",
		"::2",
		"0:0:0:0:0:0:0:2",
		"[::1].evil.example",
		"[0:0:0:0:0:0:0:1",
	],
)
def test_loopback_host_rejects_substrings_and_non_loopback_literals(host):
	assert is_loopback_host(host) is False


@pytest.mark.parametrize(
	"url",
	[
		"http://example.com:9222",
		"https://chrome.example.com:9222",
		"http://127.0.0.1.evil.example:9222",
		"http://localhost.evil.example:9222",
		"http://user@localhost:9222",
		"http://@localhost:9222",
		"http://localhost:0",
		"http://localhost:65536",
	],
)
def test_config_rejects_non_loopback_cdp_urls(url):
	assert is_valid_cdp_url(url) is False


@pytest.mark.parametrize(
	"url",
	[
		"http://127.0.0.1:9222",
		"http://localhost:9222",
		"http://[::1]:9222",
		"http://[0:0:0:0:0:0:0:1]:9222",
	],
)
def test_config_accepts_loopback_cdp_urls(url):
	assert is_valid_cdp_url(url) is True


def test_cdp_url_requirement_explicitly_requires_loopback():
	assert "本机回环" in CDP_URL_REQUIREMENT
	assert "http(s) 调试地址" in CDP_URL_REQUIREMENT


@pytest.mark.parametrize(
	("base", "ws_url"),
	[
		("http://127.0.0.1:9222", "ws://127.0.0.1:9222/devtools/browser/x"),
		("http://localhost:9222", "ws://LOCALHOST.:9222/devtools/browser/x"),
		("http://[::1]:9222", "ws://[::1]:9222/devtools/browser/x"),
		("https://localhost:9222", "wss://localhost:9222/devtools/browser/x"),
	],
)
def test_valid_cdp_ws_url_accepts_loopback_and_matching_endpoint(base, ws_url):
	assert is_valid_cdp_http_url(base) is True
	assert is_valid_cdp_ws_url(ws_url, expected_http_url=base) is True


@pytest.mark.parametrize(
	("base", "ws_url"),
	[
		("http://127.0.0.1:9222", "ws://127.0.0.1:9223/devtools/browser/x"),
		("http://127.0.0.1:9222", "ws://localhost:9222/devtools/browser/x"),
		("http://localhost:9222", "ws://localhost.evil.example:9222/devtools/browser/x"),
		("http://localhost:9222", "ws://evil.example:9222/devtools/browser/x"),
		("http://localhost:9222", "ws://user@localhost:9222/devtools/browser/x"),
	],
)
def test_valid_cdp_ws_url_rejects_mismatch_non_loopback_or_userinfo(base, ws_url):
	assert is_valid_cdp_ws_url(ws_url, expected_http_url=base) is False


@patch("httpx.get")
def test_probe_cdp_rejects_non_loopback_base_without_network(mock_get):
	assert probe_cdp("https://public.example.com:9222") is None
	mock_get.assert_not_called()


@patch("httpx.get")
def test_probe_cdp_rejects_evil_websocket(mock_get):
	mock_get.return_value = _httpx_response(
		{"webSocketDebuggerUrl": "ws://evil.example.com:9222/devtools/browser/x"}
	)

	assert probe_cdp("http://127.0.0.1:9222") is None


@patch("httpx.get")
def test_probe_cdp_rejects_websocket_on_a_different_port(mock_get):
	mock_get.return_value = _httpx_response(
		{"webSocketDebuggerUrl": "ws://127.0.0.1:9223/devtools/browser/x"}
	)

	assert probe_cdp("http://127.0.0.1:9222") is None


@pytest.mark.parametrize(
	("base", "ws_url"),
	[
		("http://127.0.0.1:9222", "ws://127.0.0.1:9222/devtools/browser/x"),
		("http://localhost:9222", "ws://localhost:9222/devtools/browser/x"),
		("http://[::1]:9222", "ws://[::1]:9222/devtools/browser/x"),
	],
)
@patch("httpx.get")
def test_probe_cdp_accepts_matching_loopback_websocket(mock_get, base, ws_url):
	mock_get.return_value = _httpx_response({"webSocketDebuggerUrl": ws_url})

	assert probe_cdp(base) == ws_url


@patch("httpx.get")
def test_fetch_ws_url_rejects_non_loopback_base_without_network(mock_get):
	assert BrowserSession._fetch_ws_url("http://public.example.com:9222") is None
	mock_get.assert_not_called()


@patch("httpx.get")
def test_fetch_ws_url_rejects_evil_websocket(mock_get):
	mock_get.return_value = _httpx_response(
		{"webSocketDebuggerUrl": "ws://evil.example.com:9222/devtools/browser/x"}
	)

	assert BrowserSession._fetch_ws_url("http://127.0.0.1:9222") is None


@patch("httpx.get")
def test_fetch_ws_url_rejects_websocket_on_a_different_port(mock_get):
	mock_get.return_value = _httpx_response(
		{"webSocketDebuggerUrl": "ws://127.0.0.1:9333/devtools/browser/x"}
	)

	assert BrowserSession._fetch_ws_url("http://127.0.0.1:9222") is None


@pytest.mark.parametrize(
	("base", "ws_url"),
	[
		("http://127.0.0.1:9222", "ws://127.0.0.1:9222/devtools/browser/x"),
		("http://localhost:9222", "ws://localhost:9222/devtools/browser/x"),
		("http://[::1]:9222", "ws://[::1]:9222/devtools/browser/x"),
	],
)
@patch("httpx.get")
def test_fetch_ws_url_accepts_matching_loopback_websocket(mock_get, base, ws_url):
	mock_get.return_value = _httpx_response({"webSocketDebuggerUrl": ws_url})

	assert BrowserSession._fetch_ws_url(base) == ws_url


@patch("boss_agent_cli.api.browser_client._open_cdp_json")
def test_pick_chat_target_rejects_non_loopback_base_without_network(mock_urlopen):
	with pytest.raises(ChatTabCdpUnreachable):
		_pick_chat_target_ws("http://public.example.com:9222")
	mock_urlopen.assert_not_called()


def test_pick_chat_target_rejects_evil_websocket_before_connect():
	payload = [
		{
			"type": "page",
			"url": "https://www.zhipin.com/web/chat/index",
			"webSocketDebuggerUrl": "ws://evil.example.com:9222/devtools/page/x",
		}
	]
	with (
		patch("boss_agent_cli.api.browser_client._open_cdp_json", return_value=_FakeJsonResponse(payload)),
		patch("websockets.sync.client.connect") as mock_connect,
		pytest.raises((ChatTabCdpUnreachable, RecruiterChatTabRequired)),
	):
		_pick_chat_target_ws("http://127.0.0.1:9222")
	mock_connect.assert_not_called()


def test_pick_chat_target_rejects_websocket_on_a_different_port():
	payload = [
		{
			"type": "page",
			"url": "https://www.zhipin.com/web/chat/index",
			"webSocketDebuggerUrl": "ws://127.0.0.1:9333/devtools/page/x",
		}
	]
	with (
		patch("boss_agent_cli.api.browser_client._open_cdp_json", return_value=_FakeJsonResponse(payload)),
		patch("websockets.sync.client.connect") as mock_connect,
		pytest.raises((ChatTabCdpUnreachable, RecruiterChatTabRequired)),
	):
		_pick_chat_target_ws("http://127.0.0.1:9222")
	mock_connect.assert_not_called()


def test_pick_chat_target_rejects_plaintext_chat_page():
	payload = [
		{
			"type": "page",
			"url": "http://www.zhipin.com/web/chat/index",
			"webSocketDebuggerUrl": "ws://127.0.0.1:9222/devtools/page/x",
		}
	]
	with (
		patch("boss_agent_cli.api.browser_client._open_cdp_json", return_value=_FakeJsonResponse(payload)),
		patch("websockets.sync.client.connect") as mock_connect,
		pytest.raises(RecruiterChatTabRequired),
	):
		_pick_chat_target_ws("http://127.0.0.1:9222")
	mock_connect.assert_not_called()


@pytest.mark.parametrize(
	("base", "ws_url"),
	[
		("http://127.0.0.1:9222", "ws://127.0.0.1:9222/devtools/page/x"),
		("http://localhost:9222", "ws://localhost:9222/devtools/page/x"),
		("http://[::1]:9222", "ws://[::1]:9222/devtools/page/x"),
	],
)
def test_pick_chat_target_accepts_matching_loopback_websocket(base, ws_url):
	payload = [
		{
			"type": "page",
			"url": "https://www.zhipin.com/web/chat/index",
			"webSocketDebuggerUrl": ws_url,
		}
	]
	with patch(
		"boss_agent_cli.api.browser_client._open_cdp_json", return_value=_FakeJsonResponse(payload)
	):
		assert _pick_chat_target_ws(base) == ws_url


@patch("boss_agent_cli.api.browser_client._open_cdp_json")
def test_read_stoken_rejects_non_loopback_base_without_network(mock_urlopen):
	assert read_cdp_stoken_hash("http://public.example.com:9222") is None
	mock_urlopen.assert_not_called()


@patch("boss_agent_cli.api.browser_client._open_cdp_json")
@patch("websockets.sync.client.connect")
def test_read_stoken_rejects_evil_websocket_before_connect(mock_connect, mock_urlopen):
	mock_urlopen.return_value = _FakeJsonResponse(
		{"webSocketDebuggerUrl": "ws://evil.example.com:9222/devtools/browser/x"}
	)

	assert read_cdp_stoken_hash("http://127.0.0.1:9222") is None
	mock_connect.assert_not_called()


@patch("boss_agent_cli.api.browser_client._open_cdp_json")
@patch("websockets.sync.client.connect")
def test_read_stoken_rejects_websocket_on_a_different_port(mock_connect, mock_urlopen):
	mock_urlopen.return_value = _FakeJsonResponse(
		{"webSocketDebuggerUrl": "ws://127.0.0.1:9333/devtools/browser/x"}
	)

	assert read_cdp_stoken_hash("http://127.0.0.1:9222") is None
	mock_connect.assert_not_called()


def test_read_stoken_accepts_matching_loopback_websocket():
	class _FakeWs:
		def __enter__(self):
			return self

		def __exit__(self, *args):
			return False

		def send(self, raw):
			assert json.loads(raw) == {"id": 1, "method": "Storage.getCookies"}

		def recv(self, timeout=None):
			return json.dumps(
				{
					"id": 1,
					"result": {
						"cookies": [
							{"name": "__zp_stoken__", "value": "fresh-stoken", "domain": ".zhipin.com"}
						]
					},
				}
			)

	with (
		patch(
			"boss_agent_cli.api.browser_client._open_cdp_json",
			return_value=_FakeJsonResponse(
				{"webSocketDebuggerUrl": "ws://127.0.0.1:9222/devtools/browser/x"}
			),
		),
		patch("websockets.sync.client.connect", return_value=_FakeWs()),
	):
		assert read_cdp_stoken_hash("http://127.0.0.1:9222") == cdp_risk_lock.hash_stoken("fresh-stoken")


def test_cdp_no_redirect_handler_refuses_every_redirect():
	handler = _CdpNoRedirectHandler()

	assert handler.redirect_request(None, None, 302, "Found", {}, "http://public.example.com/") is None


def test_open_cdp_json_rejects_final_url_outside_loopback(monkeypatch):
	response = _FakeUrlResponse("http://public.example.com/json")
	opener = MagicMock()
	opener.open.return_value = response
	monkeypatch.setattr("urllib.request.build_opener", lambda *args: opener)

	with pytest.raises(ValueError, match="redirected outside loopback"):
		_open_cdp_json("http://127.0.0.1:9222/json")

	assert response.closed is True


def test_open_cdp_json_accepts_loopback_final_url(monkeypatch):
	response = _FakeUrlResponse("http://127.0.0.1:9222/json")
	opener = MagicMock()
	opener.open.return_value = response
	monkeypatch.setattr("urllib.request.build_opener", lambda *args: opener)

	with _open_cdp_json("http://127.0.0.1:9222/json") as result:
		assert result is response


def test_try_connect_rejects_non_loopback_before_playwright_connect():
	session = BrowserSession(cookies={}, user_agent="")
	session._pw = MagicMock()

	assert session._try_connect("ws://evil.example.com:9222/devtools/browser/x") is False
	session._pw.chromium.connect_over_cdp.assert_not_called()
