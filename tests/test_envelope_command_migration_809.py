"""Issue #809：真实 callback 与 CLI/MCP 共享输出身份；内部安全键继续独立。"""

from __future__ import annotations

from cli_runner_helpers import separated_cli_runner

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from mcp.types import CallToolRequestParams

from boss_agent_cli import mcp_server
from boss_agent_cli.main import cli
from boss_agent_cli.mcp_tools import _compliance_command_for_tool


def _invoke(tmp_path, *args: str):
	return separated_cli_runner().invoke(cli, ["--data-dir", str(tmp_path), "--json", *args])


def _success_command(tmp_path, *args: str) -> str:
	result = _invoke(tmp_path, *args)
	assert result.exit_code == 0, result.output
	payload = json.loads(result.output)
	assert payload["ok"] is True
	assert payload["schema_version"] == "2.0"
	return payload["command"]


def _mcp_argument_error(monkeypatch, tool_name: str, arguments: dict) -> dict:
	monkeypatch.setattr(mcp_server, "TextContent", SimpleNamespace)
	monkeypatch.setattr(mcp_server, "CallToolResult", SimpleNamespace)
	result = asyncio.run(mcp_server.call_tool(None, CallToolRequestParams(name=tool_name, arguments=arguments)))
	assert result.is_error is True
	return json.loads(result.content[0].text)


def test_mcp_argument_error_uses_same_cli_operation(tmp_path, monkeypatch):
	assert _success_command(tmp_path, "config", "get", "log_level") == "config.get"
	for arguments, expected in (({}, "config"), ({"action": "get", "key": 1}, "config.get")):
		payload = _mcp_argument_error(monkeypatch, "boss_config", arguments)
		assert payload["command"] == expected
		assert payload["error"]["code"] == "INVALID_PARAM"
		assert payload["schema_version"] == "2.0"
		assert payload["error"]["details"]["tool"] == "boss_config"
		assert "replay_safe" not in payload["error"]["details"]
		assert "outcome_unknown" not in payload["error"]["details"]


def test_mcp_subprocess_failure_keeps_complete_registered_path(tmp_path):
	jobs_failure = mcp_server._cli_failure(("hr", "jobs", "list"), "INVALID_PARAM", "probe")
	assert jobs_failure["command"] == "hr.jobs.list"
	assert jobs_failure["command"] != _compliance_command_for_tool("boss_hr_jobs", {"action": "list"})
	assert "details" not in jobs_failure["error"]
	assert _success_command(tmp_path, "ai", "local", "status") == "ai.local.status"
	assert mcp_server._cli_failure(("ai", "local", "status"), "INVALID_PARAM", "probe")["command"] == "ai.local.status"
	assert mcp_server._cli_failure(("hr", "whoami"), "INVALID_PARAM", "probe")["command"] == "hr.whoami"
	unknown = mcp_server._cli_failure(("hr", "jobs", "list"), "CLI_ERROR", "probe", outcome_unknown=True)
	assert unknown["command"] == "hr.jobs.list"
	assert unknown["error"]["details"]["outcome_unknown"] is True
	assert unknown["error"]["details"]["replay_safe"] is False


def test_group_callbacks_emit_distinct_operations(tmp_path):
	commands = {
		"config.list": _success_command(tmp_path, "config", "list"),
		"config.get": _success_command(tmp_path, "config", "get", "log_level"),
		"resume.init": _success_command(tmp_path, "resume", "init", "--name", "demo"),
		"resume.list": _success_command(tmp_path, "resume", "list"),
		"resume.show": _success_command(tmp_path, "resume", "show", "demo"),
	}
	assert commands == {"config.list": "config.list", "config.get": "config.get", "resume.init": "resume.init", "resume.list": "resume.list", "resume.show": "resume.show"}
	assert _success_command(tmp_path, "config") == "config.list"


@pytest.mark.parametrize(
	("args", "command", "code", "recoverable"),
	[
		pytest.param(("ai", "analyze-jd", " ", "--resume", "synthetic"), "ai.analyze-jd", "INVALID_PARAM", False, id="ai-shared-validation"),
		pytest.param(("hr", "jobs", "list", "--page"), "hr.jobs.list", "INVALID_PARAM", False, id="deep-missing-option-value"),
		pytest.param((), "wizard", "WIZARD_INPUT_REQUIRED", True, id="implicit-wizard-without-input"),
		pytest.param(("wizard", "--status", "synthetic-run", "--stop", "synthetic-run"), "wizard", "INVALID_PARAM", False, id="conflicting-wizard-selectors"),
	],
)
def test_shared_error_paths_keep_selected_operation(tmp_path, monkeypatch, args, command, code, recoverable):
	def unexpected_ai_service(*args, **kwargs):
		pytest.fail("非 AI 路径不得创建 AI 服务")

	def unexpected_model_call(*args, **kwargs):
		pytest.fail("空白文本校验不得进入模型调用")

	create_ai_service = Mock(return_value=object()) if command == "ai.analyze-jd" else Mock(side_effect=unexpected_ai_service)
	call_ai = Mock(side_effect=unexpected_model_call)
	monkeypatch.setattr("boss_agent_cli.commands.ai_cmd._create_ai_service", create_ai_service)
	monkeypatch.setattr("boss_agent_cli.commands.ai_cmd._call_ai", call_ai)
	result = _invoke(tmp_path, *args)
	assert result.exit_code == 1, result.output
	payload = json.loads(result.stdout)
	assert set(payload) == {"ok", "schema_version", "command", "data", "pagination", "error", "hints"}
	assert payload["ok"] is False
	assert payload["schema_version"] == "2.0"
	assert payload["command"] == command
	assert payload["error"]["code"] == code
	assert payload["error"]["recoverable"] is recoverable
	assert payload["error"]["recovery_action"]
	if command == "ai.analyze-jd":
		assert payload["error"]["message"] == "职位描述不能为空或只包含空白字符"
		create_ai_service.assert_called_once()
	else:
		create_ai_service.assert_not_called()
	call_ai.assert_not_called()
	assert "outcome_unknown" not in (payload["error"].get("details") or {})
	assert "replay_safe" not in (payload["error"].get("details") or {})
	assert result.stderr == ""


def test_wire_identity_does_not_replace_compliance_keys():
	for tool, actions, expected in (("boss_config", ("list", "get", "set", "reset"), "config"), ("boss_wizard", ("run", "resume", "status", "stop"), "wizard")):
		assert {_compliance_command_for_tool(tool, {"action": action}) for action in actions} == {expected}
	assert _compliance_command_for_tool("boss_hr_resume") == "recruiter-resume"
	assert _compliance_command_for_tool("boss_hr_exchange") == "recruiter-resume"
