"""Issue #3361：动作已派发后的状态写失败必须按 `LOCAL_STATE_WRITE_FAILED` 上报。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from click.testing import CliRunner

from boss_agent_cli.automation.config import AutomationConfig
from boss_agent_cli.automation.models import ActionResult, PendingAction, PlatformAction
from boss_agent_cli.automation.runner import run_automation_cycle
from boss_agent_cli.automation.storage import (
	AutomationStateError,
	AutomationStateErrorDispatched,
	AutomationStore,
)
from boss_agent_cli.main import cli


class _Adapter:
	name = "zhipin"

	def __init__(self) -> None:
		self.sent: list[str] = []

	def ensure_session(self) -> None:
		pass

	def detect_safety_warning(self):
		return None

	def scan_conversations(self, tabs, max_per_tab):
		return []

	def execute_action(self, action, message, ref):
		self.sent.append(message)
		return ActionResult(status="executed", details={})


def _store_with_linked_state(tmp_path: Path) -> AutomationStore:
	store = AutomationStore(tmp_path)
	target = tmp_path.parent / (tmp_path.name + "-state-target.json")
	target.write_text(json.dumps({"conversations": {}, "autonomy": {}, "safety": {}}), encoding="utf-8")
	store.state_path.symlink_to(target)
	store.append_pending(PendingAction(
		id="row-1",
		ts="2026-01-01T00:00:00+00:00",
		platform="zhipin",
		candidate_key="cand-A",
		action=PlatformAction.SEND_FOLLOW_UP.value,
		status="pending",
		confidence=0.9,
		reason="approved",
		message="hello",
	))
	return store


def test_post_dispatch_state_failure_is_marked_as_dispatched(tmp_path: Path) -> None:
	store = _store_with_linked_state(tmp_path)
	adapter = _Adapter()

	with pytest.raises(AutomationStateErrorDispatched) as caught:
		run_automation_cycle(adapter, store, AutomationConfig(), platform="zhipin", dry_run=False)

	assert isinstance(caught.value, AutomationStateError)
	assert adapter.sent == ["hello"]
	assert [item.status for item in store.read_pending()] == ["executing"]


def test_agent_run_reports_local_state_write_failure_after_dispatch(tmp_path: Path, monkeypatch) -> None:
	store = _store_with_linked_state(tmp_path)
	adapter = _Adapter()
	monkeypatch.setattr("boss_agent_cli.commands.agent.build_automation_adapter", lambda *a, **k: adapter)

	result = CliRunner().invoke(cli, ["--data-dir", str(tmp_path), "--json", "--role", "recruiter", "agent", "run", "--limit", "1"])

	assert result.exit_code == 1
	payload = json.loads(result.output)
	error = payload["error"]
	assert error["code"] == "LOCAL_STATE_WRITE_FAILED"
	assert error["recoverable"] is False
	assert error["details"]["outcome_unknown"] is True
	assert error["details"]["replay_safe"] is False
	assert "可能已发出" in error["message"]
	assert "核对" in error["recovery_action"]
	assert adapter.sent == ["hello"]
	assert [item.status for item in store.read_pending()] == ["executing"]


def test_dry_run_state_failure_keeps_state_invalid(tmp_path: Path, monkeypatch) -> None:
	store = _store_with_linked_state(tmp_path)
	adapter = _Adapter()
	monkeypatch.setattr("boss_agent_cli.commands.agent.build_automation_adapter", lambda *a, **k: adapter)

	result = CliRunner().invoke(
		cli,
		["--data-dir", str(tmp_path), "--json", "--role", "recruiter", "agent", "run", "--dry-run", "--limit", "1"],
	)

	assert result.exit_code == 1
	assert json.loads(result.output)["error"]["code"] == "AUTOMATION_STATE_INVALID"
	assert adapter.sent == []
	assert [item.status for item in store.read_pending()] == ["pending"]
