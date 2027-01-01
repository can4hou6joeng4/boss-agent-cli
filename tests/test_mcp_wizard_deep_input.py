"""MCP boss_wizard 输入序列化失败不得漏出裸 RecursionError。"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest
from mcp.types import CallToolRequestParams

from boss_agent_cli import mcp_args, mcp_server
from boss_agent_cli.mcp_args import _build_args


@pytest.fixture
def tool_result(monkeypatch):
	monkeypatch.setattr(mcp_server, "TextContent", SimpleNamespace)
	monkeypatch.setattr(mcp_server, "CallToolResult", SimpleNamespace)

	async def forbidden(*args, **kwargs):
		raise AssertionError("序列化失败不应启动 CLI 子进程")

	monkeypatch.setattr(mcp_server, "_run_boss_async", forbidden)
	return mcp_server.call_tool


def _raise_recursion(*args, **kwargs):
	raise RecursionError("maximum recursion depth exceeded while encoding a JSON object")


def test_build_args_converts_recursion_error_to_value_error(monkeypatch):
	# 极深嵌套是否在 json.dumps 抛 RecursionError 随 Python 版本漂移（3.14 不再抛），
	# 直接替换映射层引用的 json 模块注入异常，避免污染 stdlib json 影响信封生成。
	monkeypatch.setattr(mcp_args, "json", SimpleNamespace(dumps=_raise_recursion))

	with pytest.raises(ValueError) as excinfo:
		_build_args(
			"boss_wizard",
			{"action": "run", "role": "candidate", "platform": "zhipin", "goal": "ai_assist", "inputs": {"x": 1}},
		)

	message = str(excinfo.value)
	assert "boss_wizard" in message
	assert "嵌套" in message


def test_call_tool_returns_invalid_param_when_wizard_serialization_recurses(monkeypatch, tool_result):
	monkeypatch.setattr(mcp_args, "json", SimpleNamespace(dumps=_raise_recursion))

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
					"inputs": {"x": 1},
				},
			),
		)
	)

	payload = json.loads(result.content[0].text)
	assert result.is_error is True
	assert payload["ok"] is False
	assert payload["error"]["code"] == "INVALID_PARAM"
	assert "嵌套" in payload["error"]["message"]
