"""dry-run checkpoint 不能抹掉仍打开的持久化熔断（Issue #3160）。"""

import json
from pathlib import Path

from boss_agent_cli.automation.config import AutomationConfig
from boss_agent_cli.automation.safety import SafetyGuard
from boss_agent_cli.automation.storage import AutomationStore


def _store_with_mixed_latch(tmp_path: Path) -> AutomationStore:
	store = AutomationStore(tmp_path)
	(store.root / "stop.json").write_text(
		json.dumps({"open": False, "reason": "explicit-resume-after-verification"}), encoding="utf-8"
	)
	(store.root / "state.json").write_text(
		json.dumps({
			"autonomy": {"circuit_breaker": {"open": True, "reason": "manual-stop"}},
			"safety": {},
			"conversations": {},
		}),
		encoding="utf-8",
	)
	return store


def test_dry_run_checkpoint_does_not_clear_persisted_open_breaker(tmp_path: Path) -> None:
	store = _store_with_mixed_latch(tmp_path)
	guard = SafetyGuard(AutomationConfig(), store.read_state(), dry_run=True, store=store)
	assert guard.stop_reason() == "manual-stop"

	guard.checkpoint()

	persisted = json.loads(store.state_path.read_text(encoding="utf-8"))
	assert persisted["autonomy"]["circuit_breaker"]["open"] is True
	assert AutomationStore.stop_reason_for(tmp_path) == "manual-stop"


def test_write_state_keeps_open_breaker_against_closed_stop_marker(tmp_path: Path) -> None:
	store = _store_with_mixed_latch(tmp_path)

	store.write_state(store.read_state())

	persisted = json.loads(store.state_path.read_text(encoding="utf-8"))
	assert persisted["autonomy"]["circuit_breaker"]["open"] is True
	assert AutomationStore.stop_reason_for(tmp_path) == "manual-stop"


def test_stale_open_snapshot_after_resume_stays_closed(tmp_path: Path) -> None:
	"""修复写侧优先级不能反过来让显式 resume 后的旧快照复活熔断。"""
	store = _store_with_mixed_latch(tmp_path)
	assert store.resume() is True

	store.write_state({"autonomy": {"circuit_breaker": {"open": True, "reason": "manual-stop"}}})

	persisted = json.loads(store.state_path.read_text(encoding="utf-8"))
	assert persisted["autonomy"]["circuit_breaker"]["open"] is False
	assert AutomationStore.stop_reason_for(tmp_path) is None
