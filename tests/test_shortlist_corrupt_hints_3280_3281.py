"""候选池只剩损坏行时，JSON 指引不能与真人指引矛盾（Issue #3280、#3281）。"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

from click.testing import CliRunner

from boss_agent_cli.main import cli


def _corrupt_only_pool(tmp_path: Path) -> None:
	runner = CliRunner()
	result = runner.invoke(
		cli,
		["--json", "--data-dir", str(tmp_path), "shortlist", "add", "sec_demo", "job_demo", "--title", "示例"],
	)
	assert result.exit_code == 0, result.stdout
	db = tmp_path / "cache" / "boss_agent.db"
	with sqlite3.connect(db) as conn:
		conn.execute(
			"UPDATE shortlist_records SET title = X'FF' WHERE security_id = ? AND job_id = ?",
			("sec_demo", "job_demo"),
		)


def _invoke(tmp_path: Path, *args: str) -> dict[str, Any]:
	result = CliRunner().invoke(
		cli, ["--json", "--data-dir", str(tmp_path), "shortlist", *args]
	)
	assert result.exit_code == 0, result.stdout
	return json.loads(result.stdout)


def test_list_does_not_offer_add_when_only_corrupt_rows_exist(tmp_path: Path) -> None:
	_corrupt_only_pool(tmp_path)
	envelope = _invoke(tmp_path, "list")
	hints = envelope["hints"]
	assert hints["corrupt"] == ["job_demo"]
	assert all("shortlist add" not in action for action in hints["next_actions"])
	assert any("shortlist remove" in action for action in hints["next_actions"])
	assert any("先执行" in action for action in hints["operator_actions"])


def test_compare_exposes_corrupt_rows_and_does_not_offer_add(tmp_path: Path) -> None:
	_corrupt_only_pool(tmp_path)
	for args in (["compare"], ["compare", "--tag", "x"]):
		envelope = _invoke(tmp_path, *args)
		assert envelope["data"]["count"] == 0
		hints = envelope["hints"]
		assert hints["corrupt"] == ["job_demo"]
		assert hints["operator_actions"]
		assert all("shortlist add" not in action for action in hints["next_actions"])
