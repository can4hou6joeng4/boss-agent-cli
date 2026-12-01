"""hr resume 查看分支的重放语义与端点声明一致（Issue #3443）。

同一个 ``boss_view_geek`` 请求此前在三个入口给出相反结论：

- 端点声明 ``effect: unknown`` / ``replay_safe: false``；
- 向导 ``_recruiter_resume`` 按写动作派发，``--resume`` 拒绝重放；
- CLI 查看分支按命令名命中只读集合，把未识别响应归一成可重试的
  ``NETWORK_ERROR``；
- MCP ``boss_hr_resume`` 在只读白名单里，超时 / 取消建议「按原参数重新调用」。

重复查看会再次消耗招聘者查看额度，三处必须同口径。
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from unittest.mock import patch

import pytest
from click.testing import CliRunner

from boss_agent_cli import mcp_server
from boss_agent_cli.display import _READ_ONLY_COMMANDS
from boss_agent_cli.main import cli
from boss_agent_cli.schema.tool_policy import READ_ONLY_TOOL_NAMES, static_read_only

RESUME_MODULE = "boss_agent_cli.commands.recruiter.resume"


def _invoke_view(tmp_path: Path, *, code: str = "UNKNOWN"):
	with (
		patch(RESUME_MODULE + ".AuthManager"),
		patch(RESUME_MODULE + ".get_recruiter_platform_instance") as mock_platform,
	):
		instance = mock_platform.return_value
		instance.__enter__ = lambda self: self
		instance.__exit__ = lambda self, *args: None
		instance.view_geek.return_value = {"code": -1, "message": "未知失败"}
		instance.is_success.return_value = False
		instance.parse_error.return_value = (code, "未知失败")
		result = CliRunner().invoke(
			cli,
			[
				"--data-dir", str(tmp_path), "--json", "--role", "recruiter",
				"hr", "resume", "geek-1", "--job-id", "job-1", "--security-id", "sec-1",
			],
		)
	return result


def test_view_resume_unknown_is_not_retryable(tmp_path: Path) -> None:
	"""未识别响应不能归一成可重试 NETWORK_ERROR。"""
	result = _invoke_view(tmp_path)

	assert result.exit_code == 1, result.output
	payload = json.loads(result.output)
	assert payload["error"]["code"] == "UNKNOWN"
	assert payload["error"]["recoverable"] is False
	assert payload["error"]["details"]["replay_safe"] is False
	assert "不要自动重试" in payload["error"]["recovery_action"]


def test_view_resume_risk_code_is_unchanged(tmp_path: Path) -> None:
	"""风控码仍走硬边界契约，不被写语义分支改写。"""
	result = _invoke_view(tmp_path, code="ACCOUNT_RISK")

	assert result.exit_code == 1, result.output
	payload = json.loads(result.output)
	assert payload["error"]["code"] == "ACCOUNT_RISK"
	assert payload["error"]["recoverable"] is False


def test_recruiter_resume_is_not_a_read_only_command() -> None:
	assert "recruiter-resume" not in _READ_ONLY_COMMANDS
	# 同命令的 exchange 分支此前已显式 read_only_operation=False，查看分支现在同口径。
	assert "recruiter-resume" not in _READ_ONLY_COMMANDS


def test_boss_hr_resume_is_not_statically_read_only() -> None:
	assert "boss_hr_resume" not in READ_ONLY_TOOL_NAMES
	assert static_read_only("boss_hr_resume", {"type": "object", "properties": {}}) is False
	# 同命令拆出的 exchange 工具一直按写处理，两者现在一致。
	assert "boss_hr_exchange" not in READ_ONLY_TOOL_NAMES


def test_mcp_tool_may_write_for_hr_resume() -> None:
	assert mcp_server._tool_may_write("boss_hr_resume", {
		"geek_id": "g1", "job_id": "j1", "security_id": "s1",
	}) is True


@pytest.mark.parametrize(
	("argv", "fragment"),
	[
		(("hr", "resume", "geek-1", "--job-id", "job-1", "--security-id", "s-1"), "再次消耗查看额度"),
		(("hr", "resume", "--exchange", "--friend-id", "42"), "交换请求"),
	],
)
def test_write_interrupt_recovery_for_hr_resume(argv: tuple[str, ...], fragment: str) -> None:
	"""超时 / 取消后不能按通用只读文案让 Agent 按原参数重新调用。"""
	message = mcp_server._write_interrupt_recovery(argv)

	assert fragment in message
	assert "按原参数重新调用" not in message


@patch("boss_agent_cli.mcp_server.subprocess.run")
def test_mcp_timeout_for_hr_resume_marks_outcome_unknown(mock_run) -> None:
	mock_run.side_effect = subprocess.TimeoutExpired("boss", 120)

	result = mcp_server._run_boss(
		"hr", "resume", "geek-1", "--job-id", "job-1", "--security-id", "s-1",
		may_write=mcp_server._tool_may_write("boss_hr_resume", {
			"geek_id": "geek-1", "job_id": "job-1", "security_id": "s-1",
		}),
	)

	assert result["ok"] is False
	assert result["error"]["code"] == "WORKFLOW_TIMEOUT"
	assert result["error"]["recoverable"] is False
	assert result["error"]["details"]["outcome_unknown"] is True
	assert result["error"]["details"]["replay_safe"] is False
	assert "再次消耗查看额度" in result["error"]["recovery_action"]
