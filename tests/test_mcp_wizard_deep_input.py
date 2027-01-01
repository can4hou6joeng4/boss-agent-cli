"""MCP boss_wizard 极深嵌套输入不得漏出裸 RecursionError。"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest
from mcp.types import CallToolRequestParams

from boss_agent_cli import mcp_args, mcp_server
from boss_agent_cli.mcp_args import _build_args


def _deep_inputs(depth: int = 30_000) -> dict:
	node: dict = {}
	cur = node
	for _ in range(depth):
		nxt: dict = {}
		cur["a"] = nxt
		cur = nxt
	return node


@pytest.fixture
def tool_result(monkeypatch):
	monkeypatch.setattr(mcp_server, "TextContent", SimpleNamespace)
	monkeypatch.setattr(mcp_server, "CallToolResult", SimpleNamespace)

	async def forbidden(*args, **kwargs):
		raise AssertionError("序列化失败不应启动 CLI 子进程")

	monkeypatch.setattr(mcp_server, "_run_boss_async", forbidden)
	return mcp_server.call_tool


def test_build_args_converts_recursion_error_to_value_error(monkeypatch):
	def boom(*args, **kwargs):
		raise RecursionError("maximum recursion depth exceeded while encoding a JSON object")

	monkeypatch.setattr(mcp_args.json, "dumps", boom)

	with pytest.raises(ValueError) as excinfo:
		_build_args(
			"boss_wizard",
			{"action": "run", "role": "candidate", "platform": "zhipin", "goal": "ai_assist", "inputs": {"x": 1}},
		)

	message = str(excinfo.value)
	assert "boss_wizard" in message
	assert "嵌套" in message


def test_build_args_rejects_deeply_nested_real_inputs():
	with pytest.raises(ValueError) as excinfo:
		_build_args(
			"boss_wizard",
			{"action": "run", "role": "candidate", "platform": "zhipin", "goal": "ai_assist", "inputs": _deep_inputs()},
		)

	assert "嵌套" in str(excinfo.value)


def test_call_tool_returns_invalid_param_for_deeply_nested_inputs(tool_result):
	result = asyncio.run(
		tool_result(
			None,
			CallToolRequestParams(
				name="boss_wizard",
				arguments={
					"action": "run",
					"role": "candidate",
					"platform": "zhipin",
					"goal": "ai_assist",
					"inputs": _deep_inputs(),
				},
			),
		)
	)

	payload = json.loads(result.content[0].text)
	assert result.is_error is True
	assert payload["ok"] is False
	assert payload["error"]["code"] == "INVALID_PARAM"
	assert "嵌套" in payload["error"]["message"]
