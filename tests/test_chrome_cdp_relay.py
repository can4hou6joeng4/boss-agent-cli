"""Chrome 授权导入的回环端点与中继边界（Issue #2276）。"""

from __future__ import annotations

from contextlib import closing
import socket
from threading import Thread
from urllib.parse import urlsplit

import pytest

from boss_agent_cli.auth._chrome_cdp import (
	is_chrome_loopback_endpoint,
	normalize_chrome_loopback_endpoint,
	pin_chrome_cdp,
)

_WS_KEY = b"dGhlIHNhbXBsZSBub25jZQ=="


@pytest.mark.parametrize(
	("endpoint", "expected"),
	[
		("ws://127.0.0.1:9222/devtools/browser", True),
		("ws://127.0.0.1:9222/devtools/browser/abc_DEF-123", True),
		("ws://[::1]:9222/devtools/browser", True),
		("ws://localhost:9222/devtools/browser", False),
		("ws://192.168.1.10:9222/devtools/browser", False),
		("ws://chrome.example:9222/devtools/browser", False),
		("ws://user:pass@127.0.0.1:9222/devtools/browser", False),
		("ws://127.0.0.1:0/devtools/browser", False),
		("ws://127.0.0.1:65536/devtools/browser", False),
		("ws://127.0.0.1:9222/json/version", False),
	],
)
def test_only_literal_loopback_browser_endpoints_are_accepted(endpoint, expected):
	assert is_chrome_loopback_endpoint(endpoint) is expected


@pytest.mark.parametrize(
	"endpoint",
	[
		"ws://localhost:9222/devtools/browser",
		"ws://localhost:9222/devtools/browser/browser-id",
	],
)
def test_literal_localhost_is_normalized_without_dns(endpoint):
	assert normalize_chrome_loopback_endpoint(endpoint) == endpoint.replace("localhost", "127.0.0.1", 1)


@pytest.mark.parametrize(
	"endpoint",
	[
		"ws://localhost.example:9222/devtools/browser",
		"ws://user@localhost:9222/devtools/browser",
		"ws://localhost:9222/json/version",
	],
)
def test_normalization_does_not_widen_hostnames_or_paths(endpoint):
	assert normalize_chrome_loopback_endpoint(endpoint) == endpoint


def test_pin_rejects_non_loopback_without_listening():
	with pytest.raises(OSError):
		with pin_chrome_cdp("ws://192.168.1.10:9222/devtools/browser", timeout=1):
			pass


def test_redirect_is_blocked_and_never_forwarded_to_patchright():
	upstream = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
	upstream.bind(("127.0.0.1", 0))
	upstream.listen(1)
	port = upstream.getsockname()[1]

	def serve_redirect():
		with closing(upstream):
			peer, _ = upstream.accept()
			with closing(peer):
				request = b""
				while b"\r\n\r\n" not in request:
					chunk = peer.recv(4096)
					if not chunk:
						return
					request += chunk
				peer.sendall(
					b"HTTP/1.1 302 Found\r\nLocation: ws://evil.example/devtools/browser\r\n\r\n"
				)

	worker = Thread(target=serve_redirect, daemon=True)
	worker.start()
	endpoint = f"ws://127.0.0.1:{port}/devtools/browser"
	with pin_chrome_cdp(endpoint, timeout=5) as bridge:
		relay = urlsplit(bridge.url)
		with socket.create_connection((relay.hostname, relay.port), timeout=2) as client:
			client.sendall(
				f"GET {relay.path} HTTP/1.1\r\nHost: {relay.netloc}\r\n".encode("ascii")
				+ b"Upgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Version: 13\r\n"
				+ b"Sec-WebSocket-Key: " + _WS_KEY + b"\r\n\r\n"
			)
			# 非 101 的响应体与头都不会转给客户端，连接直接结束。
			assert client.recv(1024) == b""
	assert bridge.redirect_blocked is True
	worker.join(timeout=2)
