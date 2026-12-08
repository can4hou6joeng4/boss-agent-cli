"""Issue #3326：MCP 条件必填参数必须在启动 CLI 前拒绝。"""

import asyncio
import json
from types import SimpleNamespace

import pytest
from mcp.types import CallToolRequestParams

from boss_agent_cli import mcp_server
from boss_agent_cli.mcp_args import _build_args


def test_config_set_without_value_is_rejected_before_cli() -> None:
	with pytest.raises(KeyError) as exc:
		_build_args("boss_config", {"action": "set", "key": "k"})

	assert exc.value.args == ("value",)


@pytest.mark.parametrize(
	("tool", "arguments"),
	[
		("boss_chat", {"output_file": "out.md"}),
		("boss_digest", {"output": "out.md"}),
		("boss_stats", {"output_file": "out.html"}),
	],
)
def test_output_without_format_is_rejected_before_cli(tool: str, arguments: dict[str, str]) -> None:
	with pytest.raises(ValueError, match="format"):
		_build_args(tool, arguments)


@pytest.mark.parametrize(
	("tool", "arguments", "expected"),
	[
		("boss_config", {"action": "set", "key": "k"}, "value"),
		("boss_chat", {"output_file": "out.md"}, "format"),
		("boss_digest", {"output": "out.md"}, "format"),
		("boss_stats", {"output_file": "out.html"}, "format"),
	],
)
def test_call_tool_rejects_conditionally_required_without_subprocess(
	monkeypatch: pytest.MonkeyPatch,
	tool: str,
	arguments: dict[str, str],
	expected: str,
) -> None:
	monkeypatch.setattr(mcp_server, "TextContent", SimpleNamespace)
	monkeypatch.setattr(mcp_server, "CallToolResult", SimpleNamespace)

	async def fail_if_called(*args: object, **kwargs: object) -> None:
		raise AssertionError("条件必填缺失不应触达 CLI 子进程")

	monkeypatch.setattr(mcp_server, "_run_boss_async", fail_if_called)
	result = asyncio.run(
		mcp_server.call_tool(None, CallToolRequestParams(name=tool, arguments=arguments))
	)

	payload = json.loads(result.content[0].text)
	assert result.is_error is True
	assert payload["error"]["code"] == "INVALID_PARAM"
	assert expected in payload["error"]["message"]
