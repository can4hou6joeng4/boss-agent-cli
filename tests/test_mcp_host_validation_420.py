"""MCP ``--allow-host`` 必须严格解析 host:port（4.2 安全候选）。

SDK 的 ``:*`` 端口通配用前缀匹配，``example.com:80@evil.com`` 等畸形 Host
会被当成 ``example.com:*``。服务端必须在 SDK 之前做严格校验与规范化。
"""

from __future__ import annotations

from typing import Any

import pytest
from starlette.testclient import TestClient

from boss_agent_cli.mcp_server import (
	_create_sse_app,
	_create_streamable_http_app,
	_parse_cli_args,
	_transport_security_settings,
	_validate_allow_host,
	_validate_allow_origin,
)

_BASE_URL = "http://127.0.0.1:8765"


def _initialize_payload() -> dict[str, Any]:
	return {
		"jsonrpc": "2.0",
		"id": 1,
		"method": "initialize",
		"params": {
			"protocolVersion": "2025-06-18",
			"capabilities": {},
			"clientInfo": {"name": "host-validation-test", "version": "0"},
		},
	}


def _wildcard_settings() -> Any:
	return _transport_security_settings(
		"0.0.0.0",
		8765,
		allow_hosts=["mcp.example.com:*", "192.168.1.5:*", "[2001:db8::1]:*"],
		allow_origins=["http://mcp.example.com:*", "http://192.168.1.5:*", "http://[2001:db8::1]:*"],
	)


def _post_initialize(client: TestClient, *, host: str, origin: str | None = None) -> Any:
	headers = {
		"host": host,
		"accept": "application/json, text/event-stream",
		"content-type": "application/json",
	}
	if origin is not None:
		headers["origin"] = origin
	return client.post("/mcp", json=_initialize_payload(), headers=headers)


@pytest.mark.parametrize(
	("value", "expected"),
	[
		("127.0.0.1", "127.0.0.1"),
		("127.0.0.1:8765", "127.0.0.1:8765"),
		("127.0.0.1:*", "127.0.0.1:*"),
		("127.0.0.1:08765", "127.0.0.1:8765"),
		("LOCALHOST:8765", "localhost:8765"),
		("[::1]", "[::1]"),
		("[0:0:0:0:0:0:0:1]:8765", "[::1]:8765"),
		("::1", "[::1]"),
		("MCP.Example.COM:8765", "mcp.example.com:8765"),
		("mcp.example.com.", "mcp.example.com"),
	],
)
def test_allow_host_normalizes_legal_forms(value: str, expected: str) -> None:
	assert _validate_allow_host(value) == expected


@pytest.mark.parametrize(
	"value",
	[
		"mcp.example.com:80@evil.com",
		"user@mcp.example.com:8765",
		"user:pass@mcp.example.com:8765",
		"mcp.example.com:",
		":8765",
		"mcp.example.com:abc",
		"mcp.example.com:0",
		"mcp.example.com:65536",
		"mcp.example.com:8765.evil.com",
		"mcp.example.com:8765/path",
		"mcp.example.com:8765?query",
		"mcp.example.com:8765#fragment",
		"mcp.example.com:8765\\evil",
		"[::1",
		"[::1]evil",
		"[::1]:abc",
		"*.example.com",
	],
)
def test_allow_host_rejects_malformed_host_port(value: str) -> None:
	with pytest.raises(ValueError):
		_validate_allow_host(value)


@pytest.mark.parametrize(
	"value",
	[
		"mcp.example.com:" + "9" * 5000,
		"mcp.example.com:" + "1" * 4301,
	],
)
def test_allow_host_rejects_overlong_port_without_int_limit_error(value: str) -> None:
	"""超长数字端口不能让 int() 触发 4300 位转换上限并抛出无关错误。"""
	with pytest.raises(ValueError) as excinfo:
		_validate_allow_host(value)
	assert "1-65535" in str(excinfo.value)


def test_allow_host_normalizes_overlong_leading_zero_port() -> None:
	"""超长前导零端口剥零后仍按合法端口归一，不触发 int() 转换上限。"""
	assert _validate_allow_host("mcp.example.com:" + "0" * 5000 + "80") == "mcp.example.com:80"


def test_cli_rejects_overlong_allow_host_port() -> None:
	host = "mcp.example.com:" + "9" * 5000
	with pytest.raises(SystemExit) as excinfo:
		_parse_cli_args(["--allow-host", host])
	assert excinfo.value.code == 2


def test_transport_security_settings_rejects_overlong_host_port() -> None:
	"""``--host`` 路径经过 ``_configured_host_entries`` 也不能抛 int() 上限错误。"""
	with pytest.raises(ValueError) as excinfo:
		_transport_security_settings("mcp.example.com:" + "9" * 5000, 8765)
	assert "1-65535" in str(excinfo.value)


@pytest.mark.parametrize(
	("value", "expected"),
	[
		("http://127.0.0.1", "http://127.0.0.1"),
		("http://127.0.0.1:*", "http://127.0.0.1:*"),
		("HTTP://Example.COM:80", "http://example.com"),
		("https://Example.COM:443", "https://example.com"),
		("http://Example.COM:8765", "http://example.com:8765"),
		("http://[::1]", "http://[::1]"),
		("https://[::1]:443", "https://[::1]"),
		("http://[0:0:0:0:0:0:0:1]:8765", "http://[::1]:8765"),
	],
)
def test_allow_origin_normalizes_legal_forms(value: str, expected: str) -> None:
	assert _validate_allow_origin(value) == expected


@pytest.mark.parametrize(
	"value",
	[
		"http://mcp.example.com:80@evil.com",
		"http://user@mcp.example.com:8765",
		"http://user:pass@mcp.example.com:8765",
		"http://mcp.example.com:",
		"http://mcp.example.com:abc",
		"http://mcp.example.com:0",
		"http://mcp.example.com:65536",
		"http://mcp.example.com:8765.evil.com",
		"http://mcp.example.com:8765/path",
		"http://mcp.example.com:8765?query",
		"http://mcp.example.com:8765#fragment",
		"http://mcp.example.com:8765\\evil",
		"http://mcp.example.com/",
		"http://[::1",
		"http://::1",
	],
)
def test_allow_origin_rejects_malformed_origins(value: str) -> None:
	with pytest.raises(ValueError):
		_validate_allow_origin(value)


@pytest.mark.parametrize(
	"value",
	[
		"mcp.example.com:abc",
		"mcp.example.com:99999",
		"mcp.example.com:8765/path",
		"user@mcp.example.com:8765",
	],
)
def test_cli_rejects_malformed_allow_host(value: str) -> None:
	with pytest.raises(SystemExit):
		_parse_cli_args(["--allow-host", value])


@pytest.mark.parametrize(
	"value",
	[
		"http://mcp.example.com:abc",
		"http://mcp.example.com/path",
		"http://mcp.example.com:80@evil.com",
	],
)
def test_cli_rejects_malformed_allow_origin(value: str) -> None:
	with pytest.raises(SystemExit):
		_parse_cli_args(["--allow-origin", value])


def test_wildcard_allowlist_adds_default_port_forms() -> None:
	settings = _wildcard_settings()
	# 用集合成员判断而非子串 ``in``：断言的是规范化后的精确取值，
	# 也避免 CodeQL 把对 URL 字面量的 ``in`` 误判为子串匹配。
	assert frozenset(settings.allowed_hosts) >= {
		"mcp.example.com",
		"mcp.example.com:*",
	}
	assert frozenset(settings.allowed_origins) >= {
		"http://mcp.example.com",
		"http://mcp.example.com:*",
	}


@pytest.mark.parametrize(
	"host",
	[
		"mcp.example.com:80@evil.com",
		"mcp.example.com:evil",
		"mcp.example.com:8765.evil.com",
		"mcp.example.com:99999",
		"user@mcp.example.com:8765",
		"mcp.example.com:8765/path",
	],
)
def test_streamable_http_rejects_malformed_host_with_port_wildcard(host: str) -> None:
	app = _create_streamable_http_app(security_settings=_wildcard_settings())
	with TestClient(app, base_url=_BASE_URL) as client:
		response = _post_initialize(client, host=host)

	assert response.status_code == 421


@pytest.mark.parametrize(
	"origin",
	[
		"http://mcp.example.com:80@evil.com",
		"http://mcp.example.com:8765.evil.com",
		"http://mcp.example.com:evil",
		"http://mcp.example.com:99999",
		"http://user@mcp.example.com:8765",
		"http://mcp.example.com:8765/path",
	],
)
def test_streamable_http_rejects_malformed_origin_with_port_wildcard(origin: str) -> None:
	app = _create_streamable_http_app(security_settings=_wildcard_settings())
	with TestClient(app, base_url=_BASE_URL) as client:
		response = _post_initialize(client, host="mcp.example.com:8765", origin=origin)

	assert response.status_code == 403


@pytest.mark.parametrize(
	("host", "origin"),
	[
		("127.0.0.1", None),
		("[0:0:0:0:0:0:0:1]:8765", None),
		("mcp.example.com", "http://mcp.example.com"),
		("192.168.1.5:8765", "http://192.168.1.5:8765"),
		("[2001:db8::1]:8765", "http://[2001:db8::1]:8765"),
		("MCP.Example.COM:08765", "HTTP://MCP.Example.COM:08765"),
	],
)
def test_streamable_http_accepts_legal_host_and_origin_forms(host: str, origin: str | None) -> None:
	app = _create_streamable_http_app(security_settings=_wildcard_settings())
	with TestClient(app, base_url=_BASE_URL) as client:
		response = _post_initialize(client, host=host, origin=origin)

	assert response.status_code not in (421, 403), response.text


@pytest.mark.parametrize(
	"host",
	[
		"mcp.example.com:80@evil.com",
		"mcp.example.com:evil",
		"mcp.example.com:8765.evil.com",
	],
)
def test_sse_rejects_malformed_host_with_port_wildcard(host: str) -> None:
	app = _create_sse_app(security_settings=_wildcard_settings())
	with TestClient(app, base_url=_BASE_URL) as client:
		response = client.get("/sse", headers={"host": host})

	assert response.status_code == 421


def test_sse_rejects_malformed_origin_with_port_wildcard() -> None:
	app = _create_sse_app(security_settings=_wildcard_settings())
	with TestClient(app, base_url=_BASE_URL) as client:
		response = client.post(
			"/messages/?session_id=fixture",
			content=b"{}",
			headers={
				"host": "mcp.example.com:8765",
				"origin": "http://mcp.example.com:80@evil.com",
				"content-type": "application/json",
			},
		)

	assert response.status_code == 403


def test_sse_accepts_normalized_host_and_origin() -> None:
	app = _create_sse_app(security_settings=_wildcard_settings())
	with TestClient(app, base_url=_BASE_URL) as client:
		response = client.post(
			"/messages/?session_id=fixture",
			content=b"{}",
			headers={
				"host": "MCP.Example.COM:08765",
				"origin": "HTTP://MCP.Example.COM:08765",
				"content-type": "application/json",
			},
		)

	assert response.status_code not in (421, 403), response.text
