"""MCP HTTP/SSE 传输必须默认启用 DNS rebinding 防护（Issue #3531）。

MCP SDK 在 ``security_settings=None`` 时会为了向后兼容显式关闭防护；本文件
锁住服务端的非默认行为：恶意 Host / Origin 在进入协议处理前被 421 / 403 拒绝，
本机回环仍可正常建链。
"""

from __future__ import annotations

import importlib.util
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from starlette.testclient import TestClient

from boss_agent_cli.mcp_server import (
	_create_sse_app,
	_create_streamable_http_app,
	_parse_cli_args,
	_run_http_server,
	_run_sse_server,
	_transport_security_settings,
	run,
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
			"clientInfo": {"name": "transport-security-test", "version": "0"},
		},
	}


def _post_initialize(client: TestClient, *, host: str, origin: str | None = None) -> Any:
	headers = {
		"host": host,
		"accept": "application/json, text/event-stream",
		"content-type": "application/json",
	}
	if origin is not None:
		headers["origin"] = origin
	return client.post("/mcp", json=_initialize_payload(), headers=headers)


def test_streamable_http_rejects_cross_host_before_protocol_handling() -> None:
	app = _create_streamable_http_app()
	with TestClient(app, base_url=_BASE_URL) as client:
		response = _post_initialize(client, host="evil.example:8765", origin="http://evil.example")

	assert response.status_code == 421


def test_streamable_http_rejects_cross_origin_with_valid_host() -> None:
	app = _create_streamable_http_app()
	with TestClient(app, base_url=_BASE_URL) as client:
		response = _post_initialize(client, host="127.0.0.1:8765", origin="http://evil.example")

	assert response.status_code == 403


def test_streamable_http_allows_loopback_without_origin() -> None:
	app = _create_streamable_http_app()
	with TestClient(app, base_url=_BASE_URL) as client:
		response = _post_initialize(client, host="127.0.0.1:8765")

	assert response.status_code not in (421, 403), response.text


def test_sse_rejects_cross_host_before_opening_stream() -> None:
	app = _create_sse_app()
	with TestClient(app, base_url=_BASE_URL) as client:
		response = client.get("/sse", headers={"host": "evil.example:8765", "origin": "http://evil.example"})

	assert response.status_code == 421


def test_sse_message_endpoint_rejects_cross_origin_with_valid_host() -> None:
	app = _create_sse_app()
	with TestClient(app, base_url=_BASE_URL) as client:
		response = client.post(
			"/messages/?session_id=fixture",
			content=b"{}",
			headers={
				"host": "127.0.0.1:8765",
				"origin": "http://evil.example",
				"content-type": "application/json",
			},
		)

	assert response.status_code == 403


def test_sse_message_endpoint_allows_loopback_without_origin() -> None:
	app = _create_sse_app()
	with TestClient(app, base_url=_BASE_URL) as client:
		response = client.post(
			"/messages/?session_id=fixture",
			content=b"{}",
			headers={"host": "127.0.0.1:8765", "content-type": "application/json"},
		)

	assert response.status_code not in (421, 403), response.text


@pytest.mark.parametrize("host", ["127.0.0.1", "localhost", "[::1]"])
def test_transport_security_allows_each_loopback_form(host: str) -> None:
	settings = _transport_security_settings()

	assert settings.enable_dns_rebinding_protection is True
	assert host in settings.allowed_hosts
	assert f"{host}:*" in settings.allowed_hosts
	assert f"http://{host}:*" in settings.allowed_origins
	assert f"https://{host}:*" in settings.allowed_origins


def test_transport_security_auto_allows_concrete_bind_host() -> None:
	settings = _transport_security_settings("192.168.1.5", 9000)

	assert "192.168.1.5" in settings.allowed_hosts
	assert "192.168.1.5:*" in settings.allowed_hosts
	assert "192.168.1.5:9000" in settings.allowed_hosts
	assert "http://192.168.1.5:9000" in settings.allowed_origins


def test_transport_security_auto_allows_bracketed_ipv6_bind_host() -> None:
	settings = _transport_security_settings("::1", 9000)

	assert "[::1]:*" in settings.allowed_hosts
	assert "http://[::1]:9000" in settings.allowed_origins


@pytest.mark.parametrize("host", ["0.0.0.0", "::"])
def test_transport_security_does_not_auto_allow_wildcard_bind(host: str) -> None:
	settings = _transport_security_settings(host, 8765)

	assert host not in settings.allowed_hosts
	assert f"{host}:*" not in settings.allowed_hosts
	assert "*" not in settings.allowed_hosts
	assert all(origin != "*" for origin in settings.allowed_origins)


def test_transport_security_appends_explicit_allowlists() -> None:
	settings = _transport_security_settings(
		"0.0.0.0",
		8765,
		allow_hosts=["192.168.1.5:8765", "mcp.example.com:*"],
		allow_origins=["http://192.168.1.5:8765", "https://mcp.example.com"],
	)

	assert "192.168.1.5:8765" in settings.allowed_hosts
	assert "mcp.example.com:*" in settings.allowed_hosts
	assert "http://192.168.1.5:8765" in settings.allowed_origins
	assert settings.allowed_origins[-1] == "https://mcp.example.com"


@pytest.mark.parametrize("value", ["", " ", "*", "*:*", "evil host", "http://x", "a/b", "a*b"])
def test_invalid_allow_host_values_are_rejected(value: str) -> None:
	with pytest.raises(ValueError):
		_transport_security_settings(allow_hosts=[value])


@pytest.mark.parametrize("value", ["", " ", "*", "*:*", "http://", "ftp://x", "http://a b", "http://a*b"])
def test_invalid_allow_origin_values_are_rejected(value: str) -> None:
	with pytest.raises(ValueError):
		_transport_security_settings(allow_origins=[value])


def test_cli_accepts_repeatable_allowlists() -> None:
	args = _parse_cli_args([
		"--transport",
		"http",
		"--allow-host",
		"192.168.1.5:8765",
		"--allow-host",
		"mcp.example.com:*",
		"--allow-origin",
		"http://192.168.1.5:8765",
	])

	assert args.allow_host == ["192.168.1.5:8765", "mcp.example.com:*"]
	assert args.allow_origin == ["http://192.168.1.5:8765"]


def test_cli_rejects_open_wildcard_allowlist() -> None:
	with pytest.raises(SystemExit):
		_parse_cli_args(["--allow-host", "*"])


@patch("boss_agent_cli.mcp_server._serve_asgi_app")
@patch("boss_agent_cli.mcp_server._create_streamable_http_app")
def test_run_http_server_passes_security_for_concrete_bind(mock_create: Any, mock_serve: Any) -> None:
	mock_create.return_value = object()

	_run_http_server(host="192.168.1.5", port=8765, path="/mcp")

	settings = mock_create.call_args.kwargs["security_settings"]
	assert settings.enable_dns_rebinding_protection is True
	assert "192.168.1.5:*" in settings.allowed_hosts


@patch("boss_agent_cli.mcp_server._serve_asgi_app")
@patch("boss_agent_cli.mcp_server._create_sse_app")
def test_run_sse_server_passes_security_and_allowlists(mock_create: Any, mock_serve: Any) -> None:
	mock_create.return_value = object()

	_run_sse_server(
		host="192.168.1.5",
		port=9000,
		sse_path="/sse",
		message_path="/messages/",
		allow_hosts=("mcp.example.com:9000",),
		allow_origins=("https://mcp.example.com",),
	)

	settings = mock_create.call_args.kwargs["security_settings"]
	assert settings.enable_dns_rebinding_protection is True
	assert "192.168.1.5:*" in settings.allowed_hosts
	assert settings.allowed_hosts[-1] == "mcp.example.com:9000"
	assert settings.allowed_origins[-1] == "https://mcp.example.com"
	mock_serve.assert_called_once()


@patch("boss_agent_cli.mcp_server._configure_boss_invocation")
@patch("boss_agent_cli.mcp_server._run_http_server")
def test_run_forwards_remote_allowlists(mock_run_http: Any, mock_configure: Any) -> None:
	run([
		"--transport",
		"http",
		"--host",
		"0.0.0.0",
		"--allow-host",
		"192.168.1.5:8765",
		"--allow-origin",
		"http://192.168.1.5:8765",
	])

	assert mock_run_http.call_args.kwargs["allow_hosts"] == ("192.168.1.5:8765",)
	assert mock_run_http.call_args.kwargs["allow_origins"] == ("http://192.168.1.5:8765",)


@patch("boss_agent_cli.mcp_server._configure_boss_invocation")
@patch("boss_agent_cli.mcp_server._run_sse_server")
def test_run_forwards_sse_allowlists(mock_run_sse: Any, mock_configure: Any) -> None:
	run([
		"--transport",
		"sse",
		"--host",
		"0.0.0.0",
		"--allow-host",
		"192.168.1.5:8765",
		"--allow-origin",
		"http://192.168.1.5:8765",
	])

	assert mock_run_sse.call_args.kwargs["allow_hosts"] == ("192.168.1.5:8765",)
	assert mock_run_sse.call_args.kwargs["allow_origins"] == ("http://192.168.1.5:8765",)


def test_wrapper_reexports_transport_factories() -> None:
	root = Path(__file__).resolve().parents[1]
	spec = importlib.util.spec_from_file_location(
		"boss_agent_cli_mcp_wrapper_test",
		root / "mcp-server" / "server.py",
	)
	assert spec is not None and spec.loader is not None
	module = importlib.util.module_from_spec(spec)
	spec.loader.exec_module(module)

	assert module._create_sse_app is _create_sse_app
	assert module._create_streamable_http_app is _create_streamable_http_app
