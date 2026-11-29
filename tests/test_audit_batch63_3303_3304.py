"""Issue #3303–#3304：采集停止终态与 TTY 结果未知渲染。"""

from __future__ import annotations

import io
from pathlib import Path
from typing import Any

from rich.console import Console

from boss_agent_cli.wizard import renderer
from boss_agent_cli.wizard.actions import _crawl_outcome_result
from boss_agent_cli.wizard.models import WorkflowPlan
from boss_agent_cli.wizard.runner import WorkflowRunner, has_blocked_step
from boss_agent_cli.wizard.store import WorkflowStore


class _StoppedOutcome:
	run_id = "crawl_stopped_1"
	status = "stopped"
	error = "本地 stop_requested；用户已请求停止"
	output_paths: dict[str, Any] = {}
	data_dir: Path

	def __init__(self, data_dir: Path) -> None:
		self.data_dir = data_dir

	def as_dict(self) -> dict[str, Any]:
		return {
			"run_id": self.run_id,
			"status": self.status,
			"error": self.error,
			"checkpoint": {"resume_command": f"boss --data-dir {self.data_dir} crawl resume {self.run_id}"},
		}


def test_stopped_crawl_outcome_is_terminal_and_does_not_clear_stop(tmp_path: Path) -> None:
	store = WorkflowStore(tmp_path)
	calls: list[int] = []
	events: list[list[Any]] = []

	def fake_action(ctx: Any, inputs: Any, prior: Any) -> Any:
		calls.append(1)
		return _crawl_outcome_result(_StoppedOutcome(tmp_path))

	plan = WorkflowPlan(
		role="jobseeker",
		platform="zhipin",
		goal="crawl",
		inputs={},
		requested_steps=("crawl_resume",),
		mode="assisted",
	)
	runner = WorkflowRunner(store, {"crawl_resume": fake_action})
	try:
		result = runner.run(
			plan,
			object(),
			run_id="wr_crawl_stopped",
			max_retries=1,
			on_event=lambda kind, step, data: events.append([kind, step, data]),
		)
	finally:
		store.close()

	assert len(calls) == 1
	assert not any(event[0] == "step_retrying" for event in events)
	assert result["error"]["code"] == "WORKFLOW_STOPPED"
	assert result["error"]["recoverable"] is False
	assert "crawl status" in result["error"]["recovery_action"]
	assert "crawl resume" not in result["error"]["recovery_action"]


def test_unknown_write_without_replay_safe_renders_verification_guidance(tmp_path: Path) -> None:
	run = {
		"run_id": "wr_drift",
		"role": "jobseeker",
		"goal": "candidate_greet",
		"status": "stopped",
		"error": {
			"code": "WORKFLOW_STOPPED",
			"message": "已按 stop 请求停止 workflow",
			"recoverable": True,
			"recovery_action": f"boss --data-dir {tmp_path} wizard --resume wr_drift",
		},
		"steps": [{
			"step_name": "candidate_greet",
			"status": "failed",
			"error": {
				"code": "ACTION_UNCONFIRMED",
				"message": "写请求在途，结果尚未确认",
				"recoverable": False,
				"recovery_action": f"操作可能已生效：先用 boss --data-dir {tmp_path} chat 核对平台记录，不要自动重试",
			},
		}],
		"last_result": {"data": {"result": "已打招呼"}},
	}
	assert has_blocked_step(run) is True

	buffer = io.StringIO()
	original_console = renderer.display.console
	renderer.display.console = Console(file=buffer, width=120, force_terminal=False)
	try:
		renderer.render_run(run, command_for=lambda command: f"boss --data-dir {tmp_path} {command}")
	finally:
		renderer.display.console = original_console

	output = buffer.getvalue()
	assert "操作未完成" in output or "ACTION_UNCONFIRMED" in output
	assert "核对平台记录" in output
	assert "已打招呼" not in output
