"""自动化 --limit 预算与 dry-run 报告语义（Issue #3182）。

- `--limit` 只应被真正派发的会话占用：被在途门控跳过的行与「已完成、只做
  簿记」的行不得计入预算，否则 `--limit 1` 时后续候选人与扫描路径被饿死；
- dry-run 遇到「真实运行会打开熔断」的状态（遗留 executing 队列行 / 未通知
  的 verification-required 标记）时，报告必须体现会停下，而不是 `status=OK`；
  依旧不落 stop.json、不改队列。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from boss_agent_cli.automation.config import AutomationConfig
from boss_agent_cli.automation.models import (
	ActionResult,
	Conversation,
	ConversationFingerprint,
	ConversationRef,
	EventStatus,
	PendingAction,
	PlatformAction,
)
from boss_agent_cli.automation.runner import run_automation_cycle
from boss_agent_cli.automation.storage import AutomationStore

INFLIGHT_TS = "2026-01-01T00:00:00+00:00"


class _Adapter:
	name = "zhipin"

	def __init__(self, refs: list[ConversationRef] | None = None) -> None:
		self.sent: list[tuple[str, str]] = []
		self.refs = refs or []
		self.scans = 0

	def ensure_session(self) -> None:
		pass

	def detect_safety_warning(self) -> str | None:
		return None

	def scan_conversations(self, tabs: list[str], max_per_tab: int) -> list[ConversationRef]:
		self.scans += 1
		return list(self.refs)

	def read_conversation(self, ref: ConversationRef) -> Conversation:
		return ref.conversation or Conversation(title=f"候选人{ref.id}")

	def execute_action(self, action: Any, message: str, ref: ConversationRef) -> ActionResult:
		self.sent.append((ref.id, message))
		return ActionResult(status="executed", details={})


def _row(rid: str, candidate: str, *, status: str = "pending") -> PendingAction:
	return PendingAction(
		id=rid,
		ts=INFLIGHT_TS,
		platform="zhipin",
		candidate_key=candidate,
		action=PlatformAction.SEND_FOLLOW_UP.value,
		status=status,
		confidence=0.9,
		reason="approved",
		message=f"MESSAGE-{candidate}",
	)


def _seed_inflight(store: AutomationStore, candidate: str, *, notified: bool) -> None:
	store.write_state(
		{
			"conversations": {
				candidate: {
					"inflight_action": {
						"status": "verification-required",
						"notified": notified,
						"action": PlatformAction.SEND_FOLLOW_UP.value,
						"started_at": INFLIGHT_TS,
						"conversation_ref": candidate,
						"message_hash": "",
					}
				}
			},
			"autonomy": {},
			"safety": {},
		}
	)


def _statuses(store: AutomationStore) -> list[tuple[str, str]]:
	return [(item.id, item.status) for item in store.read_pending()]


def test_inflight_blocked_row_does_not_consume_limit_budget(tmp_path: Path) -> None:
	store = AutomationStore(tmp_path)
	store.append_pending(_row("row-a", "A"))
	store.append_pending(_row("row-b", "B"))
	_seed_inflight(store, "A", notified=True)
	adapter = _Adapter()

	run_automation_cycle(
		adapter, store, AutomationConfig(), platform="zhipin", dry_run=False, limit=1
	)

	assert adapter.sent == [("B", "MESSAGE-B")]
	assert adapter.scans == 0, "B 已用满本轮预算，扫描路径不应发起请求"
	assert _statuses(store) == [("row-a", "pending"), ("row-b", "executed")]


def test_bookkeeping_row_does_not_consume_limit_budget(tmp_path: Path) -> None:
	store = AutomationStore(tmp_path)
	store.append_pending(_row("row-a", "A"))
	store.append_pending(_row("row-b", "B"))
	store.write_state(
		{
			"conversations": {"A": {"follow_up_sent_at": INFLIGHT_TS}},
			"autonomy": {},
			"safety": {},
		}
	)
	adapter = _Adapter()

	run_automation_cycle(
		adapter, store, AutomationConfig(), platform="zhipin", dry_run=False, limit=1
	)

	assert adapter.sent == [("B", "MESSAGE-B")]
	assert _statuses(store) == [("row-a", "executed"), ("row-b", "executed")]


def test_blocked_row_leaves_budget_for_scan(tmp_path: Path) -> None:
	store = AutomationStore(tmp_path)
	store.append_pending(_row("row-a", "A"))
	_seed_inflight(store, "A", notified=True)
	scan_conversation = Conversation(
		title="C",
		incoming_messages=("你好",),
		all_messages=("你好",),
		fingerprint=ConversationFingerprint("C"),
	)
	adapter = _Adapter([ConversationRef(id="C", tab="新招呼", conversation=scan_conversation)])

	run_automation_cycle(
		adapter, store, AutomationConfig(), platform="zhipin", dry_run=False, limit=1
	)

	assert adapter.scans == 1, "被在途门控跳过的行不占预算，扫描路径应照常发起请求"
	assert adapter.sent == [], "扫描候选人 C 的文本不足以自动派发，保持人工复核"


def test_dry_run_executing_row_reports_breaker_open(tmp_path: Path) -> None:
	store = AutomationStore(tmp_path)
	store.append_pending(_row("row-a", "A", status="executing"))

	report = run_automation_cycle(
		_Adapter(), store, AutomationConfig(), platform="zhipin", dry_run=True
	)

	assert report.status == EventStatus.CIRCUIT_BREAKER_OPEN.value
	assert [event.status for event in report.events] == [
		EventStatus.CIRCUIT_BREAKER_OPEN.value
	]
	assert not store.stop_path.exists(), "预览不得落盘熔断闩锁"
	assert _statuses(store) == [("row-a", "executing")]


def test_dry_run_queue_inflight_gate_reports_breaker_open(tmp_path: Path) -> None:
	store = AutomationStore(tmp_path)
	store.append_pending(_row("row-a", "A"))
	_seed_inflight(store, "A", notified=False)

	report = run_automation_cycle(
		_Adapter(), store, AutomationConfig(), platform="zhipin", dry_run=True
	)

	assert report.status == EventStatus.CIRCUIT_BREAKER_OPEN.value
	assert [event.status for event in report.events] == [
		EventStatus.CIRCUIT_BREAKER_OPEN.value
	]
	assert not store.stop_path.exists()
	assert _statuses(store) == [("row-a", "pending")]


def test_dry_run_scan_inflight_reports_breaker_open(tmp_path: Path) -> None:
	store = AutomationStore(tmp_path)
	store.write_state(
		{
			"conversations": {
				"C": {
					"inflight_action": {
						"status": "executing",
						"action": PlatformAction.SEND_FOLLOW_UP.value,
						"started_at": INFLIGHT_TS,
						"conversation_ref": "C",
						"message_hash": "",
					}
				}
			},
			"autonomy": {},
			"safety": {},
		}
	)
	scan_conversation = Conversation(
		title="C",
		incoming_messages=("你好",),
		all_messages=("你好",),
		fingerprint=ConversationFingerprint("C"),
	)
	adapter = _Adapter([ConversationRef(id="C", tab="新招呼", conversation=scan_conversation)])

	report = run_automation_cycle(
		adapter, store, AutomationConfig(), platform="zhipin", dry_run=True
	)

	assert report.status == EventStatus.CIRCUIT_BREAKER_OPEN.value
	assert [event.status for event in report.events] == [
		EventStatus.CIRCUIT_BREAKER_OPEN.value
	]
	assert not store.stop_path.exists()
	assert store.read_state()["conversations"]["C"]["inflight_action"]["status"] == "executing"


def test_plain_dry_run_still_reports_ok(tmp_path: Path) -> None:
	store = AutomationStore(tmp_path)
	store.append_pending(_row("row-a", "A"))

	report = run_automation_cycle(
		_Adapter(), store, AutomationConfig(), platform="zhipin", dry_run=True
	)

	assert report.status == "OK"
	assert [event.status for event in report.events] == [EventStatus.DRY_RUN.value]
	assert _statuses(store) == [("row-a", "pending")]
