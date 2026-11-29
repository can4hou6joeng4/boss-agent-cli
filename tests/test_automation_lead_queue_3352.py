"""Issue #3352：批准队列里的面试线索不得被消费成 executed 却不写 CSV。

`CREATE_INTERVIEW_LEAD` 的真实适配器只返回 `executed/local_only`，写 CSV 的
逻辑只在扫描路径；队列行又没有 interview_time，无法补写正确线索。队列路径
必须 fail-closed：保持 pending 并给出指引，不能静默丢数据。全部离线。
"""

from __future__ import annotations

from pathlib import Path

from boss_agent_cli.automation.config import AutomationConfig
from boss_agent_cli.automation.models import (
	ActionResult,
	ConversationRef,
	EventStatus,
	PendingAction,
	PlatformAction,
)
from boss_agent_cli.automation.runner import run_automation_cycle
from boss_agent_cli.automation.storage import AutomationStore

_TS = "2026-11-29T00:00:00+00:00"


class _QueueAdapter:
	name = "zhipin"

	def __init__(self) -> None:
		self.calls: list[PlatformAction] = []

	def ensure_session(self) -> None:
		pass

	def detect_safety_warning(self) -> None:
		return None

	def scan_conversations(self, tabs: list[str], max_per_tab: int) -> list[ConversationRef]:
		return []

	def read_conversation(self, ref: ConversationRef) -> None:
		raise AssertionError("scan not expected")

	def execute_action(self, action: PlatformAction, message: str, ref: ConversationRef) -> ActionResult:
		self.calls.append(action)
		return ActionResult("executed", {"local_only": True})


def _approved_store(root: Path) -> AutomationStore:
	store = AutomationStore(root / "automation")
	store.append_pending(
		PendingAction(
			id="lead-approved",
			ts=_TS,
			platform="zhipin",
			candidate_key="C",
			action=PlatformAction.CREATE_INTERVIEW_LEAD.value,
			status="pending",
			confidence=0.95,
			reason="operator approved lead",
			message="",
		)
	)
	return store


def test_approved_lead_row_is_not_consumed(tmp_path: Path) -> None:
	store = _approved_store(tmp_path)
	adapter = _QueueAdapter()

	report = run_automation_cycle(adapter, store, AutomationConfig(), platform="zhipin", dry_run=False)

	assert [row.status for row in store.read_pending()] == ["pending"]
	assert not (store.root / "interview-leads.csv").exists()
	assert adapter.calls == []
	assert any(
		event.status == EventStatus.SKIPPED.value and "interview-leads.csv" in event.reason
		for event in report.events
	)


def test_dry_run_lead_row_is_not_consumed(tmp_path: Path) -> None:
	store = _approved_store(tmp_path)
	adapter = _QueueAdapter()

	run_automation_cycle(adapter, store, AutomationConfig(), platform="zhipin", dry_run=True)

	assert [row.status for row in store.read_pending()] == ["pending"]
	assert not (store.root / "interview-leads.csv").exists()
	assert adapter.calls == []
