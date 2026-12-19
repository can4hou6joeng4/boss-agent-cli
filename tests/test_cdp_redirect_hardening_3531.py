"""CDP 回环读取不得跟随重定向，WebSocket 端口按 scheme 归一比较（Issue #3531）。"""

from __future__ import annotations

from typing import Any

import pytest

from boss_agent_cli.api import browser_client
from boss_agent_cli.api.browser_client import (
	ChatTabCdpUnreachable,
	_pick_chat_target_ws,
	read_cdp_stoken_hash,
)
from boss_agent_cli.api.browser_urls import is_valid_cdp_ws_url


class _FakeResponse:
	def __init__(self, url: str) -> None:
		self._url = url
		self.closed = False

	def geturl(self) -> str:
		return self._url

	def close(self) -> None:
		self.closed = True


class _FakeOpener:
	def __init__(self, response: Any) -> None:
		self.response = response

	def open(self, url: str, timeout: float) -> Any:
		return self.response


def test_open_cdp_json_rejects_final_url_outside_loopback(monkeypatch: pytest.MonkeyPatch) -> None:
	response = _FakeResponse("https://evil.example/json")
	captured: dict[str, Any] = {}

	def build_opener(*handlers: Any) -> _FakeOpener:
		captured["handler"] = handlers[0]
		return _FakeOpener(response)

	monkeypatch.setattr("urllib.request.build_opener", build_opener)

	with pytest.raises(ValueError, match="outside loopback"):
		browser_client._open_cdp_json("http://127.0.0.1:9222/json")

	assert response.closed is True
	assert captured["handler"].redirect_request(None, None, 302, "", {}, "http://127.0.0.1:9222/json") is None
	assert captured["handler"].redirect_request(None, None, 302, "", {}, "https://evil.example/json") is None


def test_pick_chat_target_rejects_redirect_without_reading_external_body(
	monkeypatch: pytest.MonkeyPatch,
) -> None:
	def fail(url: str) -> Any:
		raise ValueError("CDP response redirected outside loopback")

	monkeypatch.setattr(browser_client, "_open_cdp_json", fail)

	with pytest.raises(ChatTabCdpUnreachable, match="cannot reach CDP"):
		_pick_chat_target_ws("http://127.0.0.1:9222")


def test_read_stoken_hash_returns_none_on_redirect(monkeypatch: pytest.MonkeyPatch) -> None:
	def fail(url: str) -> Any:
		raise ValueError("CDP response redirected outside loopback")

	monkeypatch.setattr(browser_client, "_open_cdp_json", fail)

	assert read_cdp_stoken_hash("http://127.0.0.1:9222") is None


@pytest.mark.parametrize(
	("base", "ws", "expected"),
	[
		("https://localhost", "ws://localhost", False),
		("https://localhost", "wss://localhost", True),
		("http://localhost", "ws://localhost", True),
		("https://localhost:443", "wss://localhost", True),
		("http://localhost:80", "ws://localhost:80", True),
		("https://localhost", "ws://localhost:443", False),
		("http://localhost", "ws://localhost:80", True),
		("https://localhost", "wss://localhost:8443", False),
		("http://localhost:9222", "ws://localhost:9223", False),
		("https://localhost:9222", "ws://localhost:9222", False),
		("http://localhost:9222", "wss://localhost:9222", False),
	],
)
def test_ws_port_comparison_uses_scheme_defaults(base: str, ws: str, expected: bool) -> None:
	assert is_valid_cdp_ws_url(ws, expected_http_url=base) is expected


@pytest.mark.parametrize(
	("base", "ws"),
	[
		("http://127.0.0.1:9222", "ws://127.0.0.1:9222/devtools/browser/x"),
		("https://localhost", "wss://localhost/devtools/browser/x"),
		("http://localhost", "ws://localhost/devtools/browser/x"),
	],
)
def test_ws_port_comparison_keeps_same_scheme_default_ports(base: str, ws: str) -> None:
	assert is_valid_cdp_ws_url(ws, expected_http_url=base) is True
