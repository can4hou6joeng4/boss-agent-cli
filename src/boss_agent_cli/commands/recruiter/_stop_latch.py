"""招聘写命令共用的停止闩锁拦截（Issue #2612）。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import click

from boss_agent_cli.automation.storage import AutomationStore
from boss_agent_cli.commands.recruiter._hints import hint_command
from boss_agent_cli.display import error_contract_for_code, handle_error_output


def blocked_by_recruiter_stop(
	ctx: click.Context,
	command: str,
	*,
	action: str,
	operator_note: str,
	retry_note: str = "不要自动重试",
	details: dict[str, Any] | None = None,
) -> bool:
	"""停止闩锁打开时输出 CIRCUIT_BREAKER_OPEN 信封并返回 True。

	与 ``wizard/actions.py`` 的 ``_write_call`` 同一判定：顶层招聘写命令和
	向导 / MCP 写动作都必须在派发前读取 ``stop.json`` 与 ``state.json`` 的
	熔断快照，任一打开都不发请求（Issue #2612）。``next_actions`` 只给只读的
	``agent stats``；会关闭熔断的 ``agent run --resume`` 只作为
	``operator_actions`` 的人工指引（Issue #1520 / #3058）。
	"""
	stop = AutomationStore.stop_reason_for(Path(ctx.obj["data_dir"]))
	if stop is None:
		return False
	recoverable, _registered = error_contract_for_code("CIRCUIT_BREAKER_OPEN")
	resume_cmd = hint_command(ctx, "agent run --resume", role="recruiter")
	stats_cmd = hint_command(ctx, "agent stats", role="recruiter")
	handle_error_output(
		ctx,
		command,
		code="CIRCUIT_BREAKER_OPEN",
		message=f"停止开关已打开（{stop}），{action}",
		recoverable=recoverable,
		recovery_action=f"核对未确认动作后执行 {resume_cmd} 关闭熔断，再由操作者显式重试；{retry_note}",
		details=details,
		hints={
			"next_actions": [stats_cmd],
			"operator_actions": [
				operator_note,
				f"先到官方页面核实未确认动作；确认后执行 {resume_cmd} 显式恢复",
			],
		},
	)
	return True
