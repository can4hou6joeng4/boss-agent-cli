"""MCP stdio 协议回归测试。"""

import json
import subprocess
import sys

import pytest


@pytest.mark.parametrize("entry_module", ["boss_agent_cli.mcp_server", "boss_agent_cli.mcp_entrypoint"])
def test_tools_list_is_registered_over_stdio(entry_module: str) -> None:
	probe = """
import asyncio
import json
import sys

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


async def main():
	server = StdioServerParameters(command=sys.executable, args=["-m", sys.argv[1]])
	async with stdio_client(server) as (read_stream, write_stream):
		async with ClientSession(read_stream, write_stream) as session:
			initialization = await session.initialize()
			tool_list = await session.list_tools()
			print(json.dumps({
				"server_name": initialization.server_info.name,
				"tool_names": [tool.name for tool in tool_list.tools],
				"output_schemas": [tool.output_schema for tool in tool_list.tools],
			}))


asyncio.run(main())
"""
	result = subprocess.run(
		[sys.executable, "-c", probe, entry_module],
		capture_output=True,
		text=True,
		encoding="utf-8",
		timeout=30,
	)

	assert result.returncode == 0, result.stderr
	response = json.loads(result.stdout)
	assert response["server_name"] == "boss-agent-cli"
	from boss_agent_cli.mcp_tools import TOOLS
	from boss_agent_cli.schema.tool_policy import MCP_TOOL_OUTPUT_SCHEMA

	assert response["tool_names"] == [tool.name for tool in TOOLS]
	assert response["output_schemas"] == [MCP_TOOL_OUTPUT_SCHEMA for _ in TOOLS]


def test_recruiter_preview_and_confirmation_over_stdio(tmp_path) -> None:
	probe = """
import asyncio
import json
import sys
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

async def main():
	server = StdioServerParameters(command=sys.executable, args=[
		"-m", "boss_agent_cli.mcp_server", "--data-dir", sys.argv[1],
	])
	arguments = dict(geek_id="geek", job_id="job", expect_id="expect", lid="lid", security_id="security", message="hello")
	async with stdio_client(server) as streams:
		async with ClientSession(*streams) as session:
			await session.initialize()
			preview = await session.call_tool("boss_hr_greet", {**arguments, "dry_run": True})
			unapproved = await session.call_tool("boss_hr_greet", arguments)
			print(json.dumps([
				{"text": json.loads(preview.content[0].text), "structured": preview.structured_content},
				{"text": json.loads(unapproved.content[0].text), "structured": unapproved.structured_content},
			]))

asyncio.run(main())
"""
	result = subprocess.run([sys.executable, "-c", probe, str(tmp_path)], capture_output=True, text=True, timeout=90)
	assert result.returncode == 0, result.stderr
	preview, unapproved = json.loads(result.stdout)
	assert preview["text"] == preview["structured"]
	assert preview["text"]["data"]["dry_run"] is True
	assert preview["text"]["data"]["sent"] is False
	assert unapproved["text"] == unapproved["structured"]
	assert unapproved["text"]["error"]["code"] == "CONFIRMATION_REQUIRED"
	assert "outcome_unknown" not in (unapproved["text"]["error"].get("details") or {})
	assert "replay_safe" not in (unapproved["text"]["error"].get("details") or {})
	assert not (tmp_path / "cache" / "boss_agent.db").exists()
