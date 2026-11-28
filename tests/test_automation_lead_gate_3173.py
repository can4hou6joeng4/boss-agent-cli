"""CREATE_INTERVIEW_LEAD 与其它动作共用 allowed_actions / 阈值门控（Issue #3173）。

`_lead_status()` 此前只检查风险标记与 human_review_threshold，`auto_execute_threshold`
与 `allowed_actions` 只存在于 `_action_status()`：收紧配置后面试线索仍被判
AUTO_EXECUTED 并写本地 CSV，队列行还会被消费成 executed。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from boss_agent_cli.automation.config import AutomationConfig
from boss_agent_cli.automation.models import (
	ActionResult,
	CandidateKey,
	CandidateSnapshot,
	Conversation,
	ConversationRef,
	PendingAction,
	PlatformAction,
)
from boss_agent_cli.automation.runner import run_automation_cycle
from boss_agent_cli.automation.storage import AutomationStore

_TS = "2026-11-28T00:00:00+00:00"


class _ScanAdapter:
	name = "zhipin"

	def __init__(self) -> None:
		self.calls: list[tuple[str, str]] = []

	def ensure_session(self) -> None:
		pass

	def detect_safety_warning(self) -> None:
		return None

	def scan_conversations(self, tabs: list[str], max_per_tab: int) -> list[ConversationRef]:
		return [ConversationRef(id="L", tab="新招呼")]

	def read_conversation(self, ref: ConversationRef) -> Conversation:
		return Conversation(
			title="L",
			incoming_messages=("已经交换微信，明天下午3点可以面试",),
			candidate=CandidateSnapshot(
				key=CandidateKey("L"),
				name="候选人L",
				title="销售",
				city="上海",
				resume_text="客服",
				experience_years=3,
				education="本科",
				last_active_at="2026-11-20T00:00:00+00:00",
				intent_signals=("沟通一下",),
			),
		)

	def execute_action(self, action, message, ref) -> ActionResult:
		self.calls.append((action.value, ref.id))
		return ActionResult(status="executed")


class _QueueAdapter(_ScanAdapter):
	def scan_conversations(self, tabs: list[str], max_per_tab: int) -> list[ConversationRef]:
		return []


def _lead_row(confidence: float = 0.9) -> PendingAction:
	return PendingAction(
		id="lead-1",
		ts=_TS,
		platform="zhipin",
		candidate_key="Q",
		action=PlatformAction.CREATE_INTERVIEW_LEAD.value,
		status="pending",
		confidence=confidence,
		reason="approved",
		message="",
	)


def _run_scan(tmp_path: Path, config: AutomationConfig) -> tuple[_ScanAdapter, "object", Path]:
	store = AutomationStore(tmp_path)
	adapter = _ScanAdapter()
	report = run_automation_cycle(adapter, store, config, platform="zhipin", dry_run=False)
	return adapter, report, store.root / "interview-leads.csv"


def test_scan_lead_below_default_threshold_is_skipped(tmp_path: Path) -> None:
	"""0.78 < 默认 auto_execute_threshold 0.82：不得写线索（Issue #3173）。"""
	adapter, report, csv_path = _run_scan(tmp_path, AutomationConfig())

	assert [event.status for event in report.events] == ["SKIPPED"]
	assert adapter.calls == []
	assert not csv_path.exists()


def test_scan_lead_not_in_allowed_actions_is_skipped(tmp_path: Path) -> None:
	"""空白名单与 #2587 契约同口径：每个动作都 SKIPPED（Issue #3173）。"""
	adapter, report, csv_path = _run_scan(
		tmp_path,
		AutomationConfig(allowed_actions=(), auto_execute_threshold=0.7),
	)

	assert [event.status for event in report.events] == ["SKIPPED"]
	assert adapter.calls == []
	assert not csv_path.exists()


def test_queue_lead_below_threshold_stays_pending(tmp_path: Path) -> None:
	store = AutomationStore(tmp_path)
	store.append_pending(_lead_row(confidence=0.72))
	adapter = _QueueAdapter()

	report = run_automation_cycle(
		adapter, store, AutomationConfig(), platform="zhipin", dry_run=False
	)

	assert [event.status for event in report.events] == ["SKIPPED"]
	assert adapter.calls == []
	assert [item.status for item in store.read_pending()] == ["pending"]


def test_queue_lead_not_in_allowed_actions_stays_pending(tmp_path: Path) -> None:
	store = AutomationStore(tmp_path)
	store.append_pending(_lead_row(confidence=0.9))
	adapter = _QueueAdapter()

	report = run_automation_cycle(
		adapter, store, AutomationConfig(allowed_actions=()), platform="zhipin", dry_run=False
	)

	assert [event.status for event in report.events] == ["SKIPPED"]
	assert adapter.calls == []
	assert [item.status for item in store.read_pending()] == ["pending"]


def test_allowed_and_confident_scan_lead_still_records(tmp_path: Path) -> None:
	"""护栏：允许且置信度达标时照常写线索，既有行为不变（Issue #3173）。"""
	adapter, report, csv_path = _run_scan(tmp_path, AutomationConfig(auto_execute_threshold=0.7))

	assert [event.status for event in report.events] == ["AUTO_EXECUTED"]
	assert adapter.calls == []
	assert "明天下午3:00" in csv_path.read_text(encoding="utf-8")


@pytest.mark.parametrize(
	"config",
	[
		AutomationConfig(),
		AutomationConfig(allowed_actions=()),
		AutomationConfig(auto_execute_threshold=0.9),
	],
	ids=["default", "empty-allowed", "high-threshold"],
)
def test_status_for_decision_gates_lead_like_other_actions(
	tmp_path: Path, config: AutomationConfig
) -> None:
	from boss_agent_cli.automation.decision import decide_action
	from boss_agent_cli.automation.execution import status_for_decision

	adapter = _ScanAdapter()
	conversation = adapter.read_conversation(ConversationRef(id="L", tab="新招呼"))
	decision = decide_action(conversation, AutomationConfig(), {})

	assert decision.action is PlatformAction.CREATE_INTERVIEW_LEAD
	assert decision.confidence < config.auto_execute_threshold
	assert status_for_decision(config, decision, False).value == "SKIPPED"
