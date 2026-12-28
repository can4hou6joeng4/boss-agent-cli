"""未批准的招聘写工具在中断时不得误报结果未知。"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest
from mcp.types import CallToolRequestParams

from boss_agent_cli import mcp_server
from boss_agent_cli.mcp_args import _build_args
from boss_agent_cli.schema.tool_policy import static_read_only


_CONFIRMABLE_TOOLS = (
	"boss_hr_greet",
	"boss_hr_collect",
	"boss_hr_location",
	"boss_hr_accept_resume",
)

_VALID_ARGUMENTS = {
	"boss_hr_greet": {
		"geek_id": "geek",
		"job_id": "job",
		"expect_id": "expect",
		"lid": "lid",
		"security_id": "security",
		"message": "hello",
	},
	"boss_hr_collect": {"geek_id": "geek", "security_id": "security"},
	"boss_hr_location": {"friend_id": 123},
	"boss_hr_accept_resume": {"friend_id": 123, "message_id": 456},
}


def test_confirmation_gate_set_matches_schema_yes_properties() -> None:
	from boss_agent_cli.mcp_tools import TOOLS

	yes_tools = {
		tool.name
		for tool in TOOLS
		if "yes" in tool.input_schema.get("properties", {})
	}
	assert yes_tools == set(mcp_server._CONFIRMATION_REQUIRED_WRITE_TOOLS)


@pytest.mark.parametrize("tool_name", _CONFIRMABLE_TOOLS)
@pytest.mark.parametrize(
	("overrides", "expected"),
	[
		({}, False),
		({"yes": False}, False),
		({"yes": None}, False),
		({"yes": "true"}, False),
		({"dry_run": True}, False),
		({"yes": True}, True),
		({"yes": True, "dry_run": True}, False),
	],
)
def test_confirmation_gate_dynamic_write_classification(tool_name, overrides, expected) -> None:
	arguments = {**_VALID_ARGUMENTS[tool_name], **overrides}
	assert mcp_server._tool_may_write(tool_name, arguments) is expected
	if overrides.get("yes") is True:
		assert "--yes" in _build_args(tool_name, arguments)
	else:
		assert "--yes" not in _build_args(tool_name, arguments)


@pytest.mark.parametrize("tool_name", _CONFIRMABLE_TOOLS)
def test_confirmation_gate_stays_statically_writable(tool_name) -> None:
	tool = next(tool for tool in mcp_server.TOOLS if tool.name == tool_name)
	assert tool_name not in mcp_server._READ_ONLY_TOOL_NAMES
	assert static_read_only(tool_name, tool.input_schema) is False
	annotated = next(tool for tool in mcp_server._annotated_tools() if tool.name == tool_name)
	assert annotated.annotations is not None
	assert annotated.annotations.read_only_hint is False


@pytest.mark.parametrize("tool_name", _CONFIRMABLE_TOOLS)
@pytest.mark.parametrize("context", ["timeout", "stopped", "unparseable"])
def test_unapproved_confirmation_gate_interrupt_is_replay_safe(tool_name, context) -> None:
	arguments = dict(_VALID_ARGUMENTS[tool_name])
	args = tuple(_build_args(tool_name, arguments))
	may_write = mcp_server._tool_may_write(tool_name, arguments)
	assert may_write is False
	if context == "unparseable":
		envelope = mcp_server._parse_cli_output(args, "not json", "boom", returncode=1, may_write=may_write)
	else:
		code = "WORKFLOW_TIMEOUT" if context == "timeout" else "WORKFLOW_STOPPED"
		envelope = mcp_server._interrupted_failure(args, code, b"", may_write=may_write)
	error = envelope["error"]
	assert error["details"]["outcome_unknown"] is False
	assert error["details"]["replay_safe"] is True
	assert "平台实际结果" not in error["recovery_action"]
	assert "本地 checkpoint" not in error["recovery_action"]
	assert "未确认的写操作" not in error["recovery_action"]


@pytest.mark.parametrize("tool_name", _CONFIRMABLE_TOOLS)
@pytest.mark.parametrize("context", ["timeout", "stopped", "unparseable"])
def test_approved_confirmation_gate_interrupt_stays_outcome_unknown(tool_name, context) -> None:
	arguments = {**_VALID_ARGUMENTS[tool_name], "yes": True}
	args = tuple(_build_args(tool_name, arguments))
	may_write = mcp_server._tool_may_write(tool_name, arguments)
	assert may_write is True
	if context == "unparseable":
		envelope = mcp_server._parse_cli_output(args, "not json", "boom", returncode=1, may_write=may_write)
	else:
		code = "WORKFLOW_TIMEOUT" if context == "timeout" else "WORKFLOW_STOPPED"
		envelope = mcp_server._interrupted_failure(args, code, b"", may_write=may_write)
	error = envelope["error"]
	assert error["details"]["outcome_unknown"] is True
	assert error["details"]["replay_safe"] is False
	if tool_name == "boss_hr_collect":
		assert "官方推荐牛人详情页" in error["recovery_action"]
		assert "不要自动重试" in error["recovery_action"]
	else:
		assert "未确认的写操作不要直接重试" in error["recovery_action"]


@pytest.mark.parametrize("tool_name", _CONFIRMABLE_TOOLS)
@pytest.mark.parametrize(
	("overrides", "expected"),
	[
		({}, False),
		({"yes": False}, False),
		({"yes": True}, True),
		({"yes": True, "dry_run": True}, False),
	],
)
def test_call_tool_passes_confirmation_gate_may_write(monkeypatch, tool_name, overrides, expected) -> None:
	monkeypatch.setattr(mcp_server, "TextContent", SimpleNamespace)
	monkeypatch.setattr(mcp_server, "CallToolResult", SimpleNamespace)
	captured: dict[str, bool] = {}

	async def fake_run(*args, **kwargs):
		captured["may_write"] = kwargs["may_write"]
		return {"ok": True, "error": None}

	monkeypatch.setattr(mcp_server, "_run_boss_async", fake_run)
	arguments = {**_VALID_ARGUMENTS[tool_name], **overrides}
	asyncio.run(mcp_server.call_tool(None, CallToolRequestParams(name=tool_name, arguments=arguments)))
	assert captured == {"may_write": expected}


def test_unapproved_confirmation_gate_error_envelope_is_not_reclassified(monkeypatch) -> None:
	"""真实 CLI 返回的 CONFIRMATION_REQUIRED 原样透传，不追加未知写入标记。"""
	monkeypatch.setattr(mcp_server, "TextContent", SimpleNamespace)
	monkeypatch.setattr(mcp_server, "CallToolResult", SimpleNamespace)
	arguments = dict(_VALID_ARGUMENTS["boss_hr_greet"])
	args = tuple(_build_args("boss_hr_greet", arguments))
	confirmation = {
		"ok": False,
		"schema_version": "2.0",
		"command": "hr.greet",
		"data": None,
		"pagination": None,
		"error": {
			"code": "CONFIRMATION_REQUIRED",
			"message": "尚未获得操作者对该候选人和话术的明确批准",
			"recoverable": True,
			"recovery_action": "确认候选人和话术后重新执行并加 --yes",
		},
		"hints": None,
	}

	async def fake_run(*run_args, **kwargs):
		assert tuple(run_args) == args
		assert kwargs["may_write"] is False
		return mcp_server._parse_cli_output(run_args, json.dumps(confirmation), "", returncode=1, may_write=False)

	monkeypatch.setattr(mcp_server, "_run_boss_async", fake_run)
	result = asyncio.run(mcp_server.call_tool(None, CallToolRequestParams(name="boss_hr_greet", arguments=arguments)))
	payload = json.loads(result.content[0].text)
	assert payload == confirmation
	assert "outcome_unknown" not in payload["error"].get("details", {})
