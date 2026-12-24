import json
import os
import shutil
import socket
import tempfile
from pathlib import Path

import pytest

#: 本次 pytest 会话的隔离家目录。``pytest_configure`` 在测试模块导入前设置 ``HOME``，
#: 所以 ``Path.home()`` 的模块级常量（如 test_commands 的 ``_DEFAULT_DATA_DIR``）
#: 与运行时解析出的默认 ``--data-dir`` 仍然一致，同时不再触碰真实用户目录。
_SESSION_HOME: str | None = None


def pytest_configure(config):
	"""把整个测试会话的家目录隔离到临时目录（Issue #3028）。"""
	global _SESSION_HOME
	if _SESSION_HOME is not None:
		return
	_SESSION_HOME = tempfile.mkdtemp(prefix="boss-test-home-")
	os.environ["HOME"] = _SESSION_HOME
	# Windows 上 ``Path.expanduser`` 读 USERPROFILE；POSIX 读 HOME。
	os.environ["USERPROFILE"] = _SESSION_HOME


def pytest_unconfigure(config):
	"""删除会话隔离家目录，避免临时目录堆积。"""
	global _SESSION_HOME
	if _SESSION_HOME is not None:
		shutil.rmtree(_SESSION_HOME, ignore_errors=True)
		_SESSION_HOME = None


@pytest.fixture(autouse=True)
def _restricted_surface_open_for_existing_contract_tests(request, monkeypatch):
	"""Keep historical command contract tests focused on pre-guard behavior."""
	if request.node.path.name == "test_compliance.py":
		return
	from boss_agent_cli.config import DEFAULTS

	monkeypatch.setitem(DEFAULTS, "operating_mode", "research")


@pytest.fixture
def restricted_surface_data_dir(tmp_path: Path) -> Path:
	"""Data dir for tests that intentionally exercise pre-guard command contracts."""
	(tmp_path / "config.json").write_text(
		json.dumps({"operating_mode": "research"}, ensure_ascii=False),
		encoding="utf-8",
	)
	return tmp_path


@pytest.fixture
def restricted_surface_args(restricted_surface_data_dir: Path) -> list[str]:
	return ["--data-dir", str(restricted_surface_data_dir)]


@pytest.fixture
def legacy_args(restricted_surface_args: list[str]) -> list[str]:
	return restricted_surface_args


#: 守卫放行的回环地址（仅 IP 字面量；域名不归一化，测试里应直接写 IP）。
_OFFLINE_LOOPBACK = frozenset({"127.0.0.1", "::1"})


def _is_loopback_address(address) -> bool:
	"""只认 2 元组的 IPv4 / IPv6 回环地址；FIFO / unix socket 路径原样放行。"""
	if not isinstance(address, tuple) or len(address) != 2:
		return True
	host = address[0]
	return isinstance(host, str) and host in _OFFLINE_LOOPBACK


@pytest.fixture(autouse=True)
def _block_outbound_network(monkeypatch):
	"""测试会话内禁止真实出站连接（Issue #3604）。

	根因回放：认证测试 ``patch("httpx.get")`` 与 ``_verify_cookie`` 的
	``httpx.Client(...).get(...)`` 入口失配时，mock 完全不命中，Cookie 校验
	走真实 ``httpx.Client`` 向平台外发请求；断网环境连接失败被吞成
	``return False``，「风控必须中止登录链」的守护用例长期假红，联网环境则
	产生真实出站。本守卫把 ``socket.socket.connect`` 替换为回环白名单：
	任何非回环 IP 连接在 OS 层直接抛 ``PermissionError``。httpcore 会把该
	异常映射成 ``httpx.ConnectError`` 且保留含目标主机的消息，因此失配不再
	静默外发，而是让测试确定性地失败并可诊断。

	放行项：
	- 回环地址（``127.0.0.1`` / ``::1``）：测试内嵌的本地 WS / HTTP 服务器
	  （如 ``test_auth_existing_chrome`` 的 ``websockets.serve``）仍可用；
	- 非 2 元组地址：FIFO / unix socket 等本地文件路径不受影响。
	"""
	_original_connect = socket.socket.connect

	def _guarded_connect(self, address):
		if _is_loopback_address(address):
			return _original_connect(self, address)
		raise PermissionError(f"测试禁止真实出站连接（Issue #3604 离线守卫）: {address!r}")

	monkeypatch.setattr(socket.socket, "connect", _guarded_connect)
	yield
