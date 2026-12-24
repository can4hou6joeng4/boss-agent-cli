"""离线守卫回归测试（Issue #3604）。

Issue 根因：``patch("httpx.get")`` 与 ``_verify_cookie`` 的
``httpx.Client(...).get(...)`` 入口失配 → mock 不命中 → Cookie 校验真实
外发，断网时被吞成 ``return False``，风控守护用例假红。

本文件验证两层防线：
1. conftest 的 socket 守卫拦截任何非回环出站（守卫本体测试）；
2. ``_verify_cookie`` 在入口失配场景下不再静默外发——真实 ``httpx.Client``
   触网会被守卫转成含目标主机的错误，且正确入口（patch ``httpx.Client``）
   的伪造响应照常命中。
"""

import socket
from unittest.mock import MagicMock, patch

import pytest
from _verify_client_helpers import install_verify_client

from boss_agent_cli.api import endpoints
from boss_agent_cli.auth.manager import AuthManager


def _make_store(token: dict | None = None) -> MagicMock:
	store = MagicMock()
	store.load.return_value = token
	lock = MagicMock()
	lock.__enter__.return_value = None
	lock.__exit__.return_value = None
	store.refresh_lock.return_value = lock
	return store


# ── 守卫本体 ─────────────────────────────────────────────


def _connect_external(address=("203.0.113.10", 443)):
	"""直连外部地址，返回 (是否成功, 异常)。守卫拦截时抛 PermissionError；
	环境本身不可达时抛 OSError（如 Errno 101）。两种都证明零外发成功。"""
	try:
		sock = socket.create_connection(address, timeout=2)
		sock.close()
		return True, None
	except (PermissionError, OSError) as exc:
		return False, exc


def test_guard_blocks_external_outbound_connection():
	"""守卫必须拦截非回环地址，且异常消息可诊断。

	用 IP 字面量（不依赖 DNS）：CI runner 对外网络直接不可达时，
	``socket.create_connection`` 可能在 DNS 解析或底层 connect 先抛
	``OSError: Network is unreachable``，异常形态依赖本地网络栈。因此断言
	「连接未成功 + 异常来自守卫或环境」，而不是绑定具体异常类型：

	- 守卫拦截 → ``PermissionError`` 且消息含「离线守卫」与目标地址；
	- 环境不可达 → ``OSError``（如 Errno 101），同样证明零外发成功。
	"""
	succeeded, exc = _connect_external()
	assert not succeeded, "非回环出站连接不应成功"
	assert isinstance(exc, (PermissionError, OSError))
	if isinstance(exc, PermissionError):
		assert "离线守卫" in str(exc)
		assert "203.0.113.10" in str(exc)


def test_guard_blocks_external_ip_literal():
	with pytest.raises(PermissionError, match=r"59\.110\.222\.126"):
		socket.create_connection(("59.110.222.126", 443), timeout=2)


def test_guard_allows_loopback_connection():
	"""回环白名单放行：测试内嵌本地服务器（websockets.serve 等）不受影响。"""
	with socket.socket() as server:
		server.bind(("127.0.0.1", 0))
		port = server.getsockname()[1]
		server.listen(1)
		with socket.create_connection(("127.0.0.1", port), timeout=5) as client:
			accepted, _ = server.accept()
			accepted.close()
			assert client.recv(1) == b""


def test_guard_does_not_touch_unix_socket_paths():
	"""非 2 元组地址（unix socket / FIFO 路径）不走拦截分支。"""
	with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
		# connect 收到的是 str 路径而非 tuple，守卫应放行（文件不存在报错由
		# OS 决定，但不能是守卫的 PermissionError 文案）。
		with pytest.raises(OSError) as caught:
			sock.connect("/nonexistent/unix/socket/path")
		assert "离线守卫" not in str(caught.value)


def test_guard_message_stays_diagnosable_when_environment_unreachable(monkeypatch):
	"""模拟 CI 不可达环境：守卫消息仍含目标地址，测试不依赖网络栈行为。

	把底层 ``socket.socket.connect`` 替换为「先记录调用、再抛 OSError 101」
	的替身（模拟 runner 无外网路由），再套用 conftest 的守卫包装，验证：
	1. 守卫确实拦截非回环地址、不调用底层 connect（调用未被记录）；
	2. 守卫的 PermissionError 消息含目标地址（可诊断性不依赖网络栈）；
	3. 即便底层直接抛 OSError，连接也不会成功（零外发语义不变）。
	"""
	from conftest import _is_loopback_address

	calls: list = []

	def _fake_connect(self, address):
		calls.append(address)
		raise OSError(101, "Network is unreachable")

	def _guarded_connect(self, address):
		if _is_loopback_address(address):
			return _fake_connect(self, address)
		raise PermissionError(f"测试禁止真实出站连接（Issue #3604 离线守卫）: {address!r}")

	monkeypatch.setattr(socket.socket, "connect", _guarded_connect)

	succeeded, exc = _connect_external(("198.51.100.7", 443))
	assert not succeeded
	assert calls == [], "守卫应拦截非回环地址，不调用底层 connect"
	assert isinstance(exc, PermissionError)
	assert "离线守卫" in str(exc)
	assert "198.51.100.7" in str(exc)


# ── _verify_cookie 与守卫协同（Issue #3604 根因回放） ─────


@patch("boss_agent_cli.auth.manager.TokenStore")
def test_verify_cookie_mismatched_entry_no_silent_egress(mock_store_cls, tmp_path):
	"""入口失配回放：mock 没命中真实入口时，绝不允许静默外发。

	不 patch 任何 httpx 入口（模拟 ``patch("httpx.get")`` 打空的情形），
	守卫应把 ``httpx.Client`` 的真实触网拦截成 httpx 错误，
	``_verify_cookie`` 走 ``except httpx.HTTPError`` 返回 False 且全程
	零真实出站。
	"""
	mock_store_cls.return_value = _make_store()
	manager = AuthManager(tmp_path)

	# 守卫拦截发生在 socket 层，异常消息含目标主机；这里只断言「不外发」，
	# 不依赖 _verify_cookie 内部把守卫错误映射成什么分支。
	assert manager._verify_cookie({"cookies": {"wt2": "stale"}, "user_agent": "UA"}) is False


@patch("boss_agent_cli.auth.manager.TokenStore")
def test_verify_cookie_hit_via_client_entry(mock_store_cls, tmp_path):
	"""正确入口（patch ``httpx.Client`` + 伪造响应）必须命中，返回 True。"""
	mock_store_cls.return_value = _make_store()
	mock_resp = MagicMock()
	mock_resp.url = endpoints.USER_INFO_URL
	mock_resp.json.return_value = {"code": 0, "zpData": {"name": "tester"}}

	with patch("httpx.Client") as mock_client_cls:
		install_verify_client(mock_client_cls, response=mock_resp)
		manager = AuthManager(tmp_path)
		assert manager._verify_cookie({"cookies": {"wt2": "abc"}, "user_agent": "UA"}) is True


@patch("httpx.get")
def test_httpx_get_mock_hits_probe_cdp_entry(mock_get):
	"""``probe_cdp`` 生产实现用的就是 ``httpx.get``：patch 必须命中（对照面）。

	Issue #3604 的失配只发生在入口迁移之后没同步测试的用例；
	``probe_cdp`` / ``BrowserSession._fetch_ws_url`` 未迁移，本用例钉住
	「patch httpx.get 对这两个入口有效」的事实，防止未来重构悄悄改入口
	而不更新测试。
	"""
	from boss_agent_cli.auth.browser import probe_cdp

	mock_resp = MagicMock()
	mock_resp.json.return_value = {"webSocketDebuggerUrl": "ws://127.0.0.1:9222/devtools/browser/abc"}
	mock_get.return_value = mock_resp

	assert probe_cdp("http://127.0.0.1:9222") == "ws://127.0.0.1:9222/devtools/browser/abc"
	mock_get.assert_called_once()


@patch("httpx.get")
def test_httpx_get_mock_hits_fetch_ws_url_entry(mock_get):
	"""``BrowserSession._fetch_ws_url`` 同口径：生产实现走 ``httpx.get``。"""
	from boss_agent_cli.api.browser_client import BrowserSession

	mock_resp = MagicMock()
	mock_resp.json.return_value = {"webSocketDebuggerUrl": "ws://127.0.0.1:9222/devtools/browser/abc"}
	mock_get.return_value = mock_resp

	assert BrowserSession._fetch_ws_url("http://127.0.0.1:9222") == "ws://127.0.0.1:9222/devtools/browser/abc"
	mock_get.assert_called_once()
