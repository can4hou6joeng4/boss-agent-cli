"""Issue #2924：漂移的内部标识不能变成不可执行的 hints.next_actions。"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from boss_agent_cli.commands import wizard
from boss_agent_cli.display import RISK_ERROR_CONTRACTS


def _ctx(tmp_path: Path) -> SimpleNamespace:
	return SimpleNamespace(obj={"platform": "zhipin", "role": "candidate", "data_dir": tmp_path})


def _stopped_run(inner: Any) -> dict[str, Any]:
	return {
		"run_id": "wrn-stopped",
		"status": "stopped",
		"steps": [{
			"step_name": "s",
			"status": "stopped",
			"result": {"inner_run_id": inner, "data": {"run_id": 123}},
			"error": None,
		}],
	}


@pytest.mark.parametrize("current_id", [{"nested": [1, 2]}, [], "", "\ud800", "bad\x00id"])
def test_invalid_inner_run_id_does_not_fall_back_to_legacy_binding(tmp_path: Path, current_id: Any) -> None:
	run = _stopped_run(current_id)
	run["steps"][0]["result"]["data"]["run_id"] = "unbound-legacy-crawl"

	assert wizard._workflow_inner_run_id(run) == ""
	hints = wizard._workflow_hints(_ctx(tmp_path), run)

	assert all("crawl " not in command for command in hints["next_actions"])
	assert any(command.endswith(" wizard") for command in hints["next_actions"])
	assert any(command.endswith("wizard --status wrn-stopped") for command in hints["next_actions"])


def test_string_inner_run_id_produces_crawl_status(tmp_path: Path) -> None:
	run = _stopped_run("crawl-42")

	hints = wizard._workflow_hints(_ctx(tmp_path), run)

	assert any(command.endswith("crawl status crawl-42") for command in hints["next_actions"])
	assert all("crawl resume" not in command for command in hints["next_actions"])


@pytest.mark.parametrize("code", ["ACCOUNT_RISK", "ENVIRONMENT_RISK"])
def test_risk_hint_takes_precedence_over_stopped_child_hint(tmp_path: Path, code: str) -> None:
	run = _stopped_run("crawl-42")
	run["steps"][0]["error"] = {"code": code}

	hints = wizard._workflow_hints(_ctx(tmp_path), run)

	assert len(hints["next_actions"]) == 1
	assert hints["next_actions"][0].endswith(" doctor")
	assert hints["operator_actions"] == RISK_ERROR_CONTRACTS[code]["operator_actions"]


def test_container_busy_run_id_does_not_produce_status_hint(tmp_path: Path) -> None:
	ctx = _ctx(tmp_path)
	error = {
		"code": "WORKFLOW_BUSY",
		"message": "busy",
		"recoverable": True,
		"recovery_action": "wait",
		"details": {"run_id": {"a": 1}},
	}

	assert wizard._busy_hints(ctx, error) is None


def test_string_busy_run_id_still_produces_status_hint(tmp_path: Path) -> None:
	ctx = _ctx(tmp_path)
	error = {
		"code": "CRAWL_BUSY",
		"message": "busy",
		"recoverable": True,
		"recovery_action": "wait",
		"details": {"run_id": "crawl-42"},
	}

	hints = wizard._busy_hints(ctx, error)

	assert hints is not None
	assert any("crawl status crawl-42" in command for command in hints["next_actions"])
