"""自动重试控制信号不得清除写前标记（Issue #3315）。"""

from __future__ import annotations

from types import SimpleNamespace

from boss_agent_cli.output import Logger
from boss_agent_cli.wizard.actions import ActionContext
from boss_agent_cli.wizard.models import StepResult, WorkflowPlan
from boss_agent_cli.wizard.runner import WorkflowRunner
from boss_agent_cli.wizard.store import WorkflowStore


def _plan() -> WorkflowPlan:
	return WorkflowPlan(
		role="candidate",
		platform="zhipin",
		goal="apply",
		inputs={},
		requested_steps=("candidate_apply",),
		mode="headless",
	)


def test_auto_retry_timeout_keeps_write_marker(tmp_path, monkeypatch) -> None:
	clock = [1000.0]
	monkeypatch.setattr("boss_agent_cli.wizard.runner.time", SimpleNamespace(monotonic=lambda: clock[0]))
	calls: list[int] = []

	def action(context, inputs, prior):
		control = context.workflow_control
		assert control is not None
		control.begin_write("先在官方页面核对该操作是否已生效")
		calls.append(1)
		clock[0] = 1002.0
		control.raise_if_requested()
		return StepResult({"written": True})

	with WorkflowStore(tmp_path) as store:
		context = ActionContext(tmp_path, "zhipin", "candidate", Logger("error"))
		runner = WorkflowRunner(store, {"candidate_apply": action})
		first = runner.run(_plan(), context, run_id="repro-timeout", timeout_seconds=1.0, max_retries=1)
		checkpoint = store.get_checkpoint("repro-timeout") or {}
		step_error = next(step.get("error") for step in checkpoint["steps"] if step["step_name"] == "candidate_apply")
		second = runner.run(_plan(), context, run_id="repro-timeout", max_retries=0)

	assert first["error"]["code"] == "WORKFLOW_TIMEOUT"
	assert first["error"].get("replay_safe") is False
	assert step_error["code"] == "WORKFLOW_TIMEOUT"
	assert step_error.get("replay_safe") is False
	assert calls == [1]
	assert second["status"] == "failed"
	assert calls == [1]
