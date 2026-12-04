"""信封 command 迁移准备（Issue #809）：锁住当前出口差异，不改变 3.x 行为。

迁移设计见 ``docs/maintainer/envelope-command-migration.md``。本文件只验证现状：
MCP 参数错误使用工具名、深层 CLI 失败只拼 argv 前两段、命令组旧值无法区分
子操作，以及 action 维度把多个操作折叠到同一个 command。它不是统一命名已经
完成的证据，迁移落地后应随词汇表一起更新。
"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from click.testing import CliRunner
from mcp.types import CallToolRequestParams

from boss_agent_cli import mcp_server
from boss_agent_cli.main import cli
from boss_agent_cli.mcp_tools import _compliance_command_for_tool


def _invoke(tmp_path, *args: str):
	return CliRunner().invoke(cli, ["--data-dir", str(tmp_path), "--json", *args])


def _success_command(tmp_path, *args: str) -> str:
	result = _invoke(tmp_path, *args)
	assert result.exit_code == 0, result.output
	payload = json.loads(result.output)
	assert payload["ok"] is True
	return payload["command"]


def _mcp_argument_error(monkeypatch, tool_name: str, arguments: dict) -> dict:
	# 与 test_mcp_server 的既有做法一致：只替换结果容器，参数校验与错误信封
	# 仍走真实 call_tool 路径。
	monkeypatch.setattr(mcp_server, "TextContent", SimpleNamespace)
	monkeypatch.setattr(mcp_server, "CallToolResult", SimpleNamespace)
	result = asyncio.run(
		mcp_server.call_tool(None, CallToolRequestParams(name=tool_name, arguments=arguments))
	)
	assert result.is_error is True
	return json.loads(result.content[0].text)


def test_mcp_argument_error_uses_tool_name_not_cli_command(tmp_path, monkeypatch):
	"""MCP 参数校验在 CLI 启动前失败，command 仍是工具名，而不是 CLI 标识。

	同一个 config.get 操作：CLI 成功信封是 ``config``，MCP 参数错误是
	``boss_config``。迁移后两者都应变成操作标识；在此之前先锁住差异，避免
	调用方误以为两个出口已经同名。
	"""
	assert _success_command(tmp_path, "config", "get", "log_level") == "config"

	payload = _mcp_argument_error(monkeypatch, "boss_config", {})

	assert payload["command"] == "boss_config"
	assert payload["error"]["code"] == "INVALID_PARAM"
	assert payload["schema_version"] == "1.0"
	# 确定性参数错误不是写操作的结果未知：不得凭空带重放标记。
	details = payload["error"].get("details")
	assert details is None or ("replay_safe" not in details and "outcome_unknown" not in details)


def test_mcp_subprocess_failure_stops_at_first_two_argv_segments(tmp_path):
	"""深层 CLI 失败只拼 argv 前两段，会丢掉子操作；与成功值分别锁住。

	``_cli_failure`` 对 hr / ai 等组取 ``args[0].args[1]``：``hr jobs list``
	变成 ``hr.jobs``、``ai local status`` 变成 ``ai.local``。迁移设计要求从
	完整 argv 解析；本轮不改行为，只记录差异。
	"""
	jobs_failure = mcp_server._cli_failure(("hr", "jobs", "list"), "INVALID_PARAM", "probe")
	assert jobs_failure["command"] == "hr.jobs"
	assert jobs_failure["command"] != _compliance_command_for_tool("boss_hr_jobs", {"action": "list"})
	assert "details" not in jobs_failure["error"]

	ai_status_success = _success_command(tmp_path, "ai", "local", "status")
	ai_status_failure = mcp_server._cli_failure(("ai", "local", "status"), "INVALID_PARAM", "probe")
	assert ai_status_success == "ai.local.status"
	assert ai_status_failure["command"] == "ai.local"
	assert ai_status_failure["command"] != ai_status_success

	whoami_failure = mcp_server._cli_failure(("hr", "whoami"), "INVALID_PARAM", "probe")
	assert whoami_failure["command"] == "hr.whoami"
	assert whoami_failure["command"] != _compliance_command_for_tool("boss_hr_whoami")

	# 命令名归一不能吞掉写操作的结果未知标记。
	unknown = mcp_server._cli_failure(
		("hr", "jobs", "list"), "CLI_ERROR", "probe", outcome_unknown=True,
	)
	assert unknown["command"] == "hr.jobs"
	assert unknown["error"]["details"]["outcome_unknown"] is True
	assert unknown["error"]["details"]["replay_safe"] is False


def test_legacy_group_values_cannot_identify_the_sub_operation(tmp_path):
	"""config / resume 的旧值覆盖多个操作，无法从旧信封唯一还原。

	这是迁移映射必须显式列出一对多的原因；候选操作标识在 major 落地前不得
	出现在实际信封里。
	"""
	commands = {
		"config.list": _success_command(tmp_path, "config", "list"),
		"config.get": _success_command(tmp_path, "config", "get", "log_level"),
		"resume.init": _success_command(tmp_path, "resume", "init", "--name", "demo"),
		"resume.list": _success_command(tmp_path, "resume", "list"),
		"resume.show": _success_command(tmp_path, "resume", "show", "demo"),
	}

	assert commands["config.list"] == commands["config.get"] == "config"
	assert commands["resume.init"] == commands["resume.list"] == commands["resume.show"] == "resume"
	assert {"config.get", "config.list", "resume.show", "resume.list"}.isdisjoint(commands.values())


@pytest.mark.parametrize(
	("tool_name", "actions", "expected"),
	[
		# action 是 MCP 维度的操作判别，但旧 command 只到工具对应的 CLI 组。
		("boss_config", ("list", "get", "set", "reset"), "config"),
		("boss_wizard", ("run", "resume", "status", "stop"), "wizard"),
	],
)
def test_mcp_action_tools_collapse_multiple_operations_to_one_command(tool_name, actions, expected):
	"""同一个 MCP 工具的多个 action 当前折叠到同一个 command。

	迁移后应按 action 拆成 ``config.get`` / ``wizard.status`` 等操作标识；
	本测试锁住折叠现状，不代表这些 action 已经可区分。
	"""
	assert {_compliance_command_for_tool(tool_name, {"action": action}) for action in actions} == {expected}


@pytest.mark.parametrize(
	("args", "command", "code", "recoverable"),
	[
		pytest.param(
			("ai", "analyze-jd", " ", "--resume", "synthetic"),
			"ai", "INVALID_PARAM", False, id="ai-shared-validation",
		),
		pytest.param(("hr", "jobs", "list", "--page"), "hr", "INVALID_PARAM", False, id="deep-missing-option-value"),
		pytest.param((), "wizard", "WIZARD_INPUT_REQUIRED", True, id="implicit-wizard-without-input"),
		pytest.param(
			("wizard", "--status", "synthetic-run", "--stop", "synthetic-run"),
			"wizard", "INVALID_PARAM", False, id="conflicting-wizard-selectors",
		),
	],
)
def test_unresolved_and_shared_error_paths_keep_legacy_namespace(tmp_path, monkeypatch, args, command, code, recoverable):
	"""共享校验、无 ctx 用法错误和隐式入口仍可能只报组名，不是完整操作标识。"""
	def unexpected_ai_service(*args, **kwargs):
		pytest.fail("参数错误应在创建 AI 服务之前返回")

	def unexpected_model_call(*args, **kwargs):
		pytest.fail("空白文本校验不得进入模型调用")

	if command == "ai":
		# 该 callback 先取服务再校验文本；只模拟服务，实际共享校验仍执行。
		create_ai_service = Mock(return_value=object())
	else:
		create_ai_service = Mock(side_effect=unexpected_ai_service)
	call_ai = Mock(side_effect=unexpected_model_call)
	monkeypatch.setattr("boss_agent_cli.commands.ai_cmd._create_ai_service", create_ai_service)
	monkeypatch.setattr("boss_agent_cli.commands.ai_cmd._call_ai", call_ai)
	result = _invoke(tmp_path, *args)

	assert result.exit_code == 1, result.output
	payload = json.loads(result.stdout)
	assert set(payload) == {"ok", "schema_version", "command", "data", "pagination", "error", "hints"}
	assert payload["ok"] is False
	assert payload["schema_version"] == "1.0"
	assert payload["command"] == command
	assert payload["error"]["code"] == code
	assert payload["error"]["recoverable"] is recoverable
	assert payload["error"]["recovery_action"]
	if command == "ai":
		assert payload["error"]["message"] == "职位描述不能为空或只包含空白字符"
		create_ai_service.assert_called_once()
	else:
		create_ai_service.assert_not_called()
	call_ai.assert_not_called()
	details = payload["error"].get("details") or {}
	assert "outcome_unknown" not in details
	assert "replay_safe" not in details
	assert result.stderr == ""


def test_mcp_tools_can_share_one_compliance_command():
	"""两个 MCP 工具可以落到同一个 CLI 操作 / 合规命令。

	``boss_hr_resume`` 与 ``boss_hr_exchange`` 都调用 ``hr resume``：前者查看，
	后者 ``--exchange``。工具名与操作不是一一对应，旧 command 也无法区分。
	"""
	assert _compliance_command_for_tool("boss_hr_resume") == "recruiter-resume"
	assert _compliance_command_for_tool("boss_hr_exchange") == "recruiter-resume"
