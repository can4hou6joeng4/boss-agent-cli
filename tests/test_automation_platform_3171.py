"""pending-actions / human-review 队列缺或空 platform 的 fail-closed（Issue #3171）。

平台字段是队列的归属键：缺键或空串的行既不属于任何 `--platform`，也就无法
参与在途认领。解析层默认成 `""` 会让结果未知的 executing 行对所有平台都
不可见，同候选人 pending 仍会在同一轮派发（Issue #3171）。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from boss_agent_cli.automation.config import AutomationConfig
from boss_agent_cli.automation.models import ActionResult, ConversationRef, PlatformAction
from boss_agent_cli.automation.runner import run_automation_cycle
from boss_agent_cli.automation.storage import AutomationStateError, AutomationStore

_TS = "2026-11-28T00:00:00+00:00"
_MISSING = object()
_DRIFTS = [
	pytest.param(_MISSING, id="missing"),
	pytest.param("", id="empty"),
	pytest.param(" \t", id="blank"),
]


class _Adapter:
	name = "zhipin"

	def __init__(self) -> None:
		self.sent: list[str] = []

	def ensure_session(self) -> None:
		pass

	def detect_safety_warning(self) -> None:
		return None

	def scan_conversations(self, tabs: list[str], max_per_tab: int) -> list[ConversationRef]:
		return []

	def execute_action(
		self, action: PlatformAction, message: str, ref: ConversationRef
	) -> ActionResult:
		self.sent.append(message)
		return ActionResult(status="executed")


def _row(
	row_id: str,
	*,
	status: str = "pending",
	candidate: str = "C",
	platform: str = "zhipin",
) -> dict:
	return {
		"id": row_id,
		"ts": _TS,
		"platform": platform,
		"candidate_key": candidate,
		"action": PlatformAction.SEND_QUESTIONNAIRE.value,
		"status": status,
		"confidence": 0.9,
		"reason": "approved",
		"message": f"MESSAGE-{row_id}",
		"approved_review_id": "",
		"updated_at": _TS,
	}


def _seed_pending(store: AutomationStore, rows: list[dict]) -> bytes:
	payload = "".join(json.dumps(row, ensure_ascii=True) + "\n" for row in rows).encode("utf-8")
	store.pending_path.write_bytes(payload)
	return payload


def _seed_review(store: AutomationStore, rows: list[dict]) -> bytes:
	payload = "".join(json.dumps(row, ensure_ascii=True) + "\n" for row in rows).encode("utf-8")
	store.reviews_path.write_bytes(payload)
	return payload


def _drift_platform(row: dict, drift: object) -> dict:
	if drift is _MISSING:
		row.pop("platform")
	else:
		row["platform"] = drift
	return row


@pytest.mark.parametrize("drift", _DRIFTS)
def test_pending_row_platform_must_be_attributable(tmp_path: Path, drift: object) -> None:
	store = AutomationStore(tmp_path)
	_seed_pending(store, [_drift_platform(_row("pending-1"), drift)])

	with pytest.raises(AutomationStateError, match="platform") as exc_info:
		store.read_pending()

	assert exc_info.value.path == store.pending_path


@pytest.mark.parametrize("drift", _DRIFTS)
def test_review_row_platform_must_be_attributable(tmp_path: Path, drift: object) -> None:
	store = AutomationStore(tmp_path)
	_seed_review(store, [_drift_platform(_row("review-1", status="review"), drift)])

	with pytest.raises(AutomationStateError, match="platform") as exc_info:
		store.read_reviews()

	assert exc_info.value.path == store.reviews_path


def test_unattributable_executing_row_blocks_same_candidate_dispatch(tmp_path: Path) -> None:
	"""结果未知的行即使 platform 缺失也要先于同候选人 pending 被识别（Issue #3171）。"""
	store = AutomationStore(tmp_path)
	executing = _drift_platform(_row("exec-1", status="executing"), _MISSING)
	payload = _seed_pending(store, [_row("pending-1"), executing])
	adapter = _Adapter()

	with pytest.raises(AutomationStateError, match="platform"):
		run_automation_cycle(adapter, store, AutomationConfig(), platform="zhipin", dry_run=False)

	assert adapter.sent == []
	assert store.pending_path.read_bytes() == payload


def test_stats_fails_closed_instead_of_counting_unattributable_pending(tmp_path: Path) -> None:
	"""stats 与 agent run 同口径：缺 platform 的 pending 不能只被计数（Issue #3171）。"""
	store = AutomationStore(tmp_path)
	_seed_pending(store, [_drift_platform(_row("pending-2"), _MISSING)])

	with pytest.raises(AutomationStateError, match="platform"):
		store.stats()


def test_approve_review_cannot_create_unattributable_pending_row(tmp_path: Path) -> None:
	"""复核项缺 platform 时 approve 必须在写任何队列之前拒绝（Issue #3171）。"""
	store = AutomationStore(tmp_path)
	_seed_review(store, [_drift_platform(_row("review-1", status="review"), _MISSING)])

	with pytest.raises(AutomationStateError, match="platform"):
		store.approve_review("review-1", "2026-11-28T00:05:00+00:00")

	assert not store.pending_path.exists() or store.read_jsonl(store.pending_path.name) == []
