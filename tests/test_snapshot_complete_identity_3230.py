"""Issue #3230：完整性标记与跨天 diff 身份必须同口径。

显式写了 uid 却为空的记录可以留在快照里供同日分页合并（Issue #1791），
但它没有跨天身份：带着这样的行宣称 ``complete=true``，次日完整导出会把
它对应的联系人误报「新增」（与 Issue #2179 的丢弃行同口径）。
"""

from __future__ import annotations

import datetime
import json
from pathlib import Path

from boss_agent_cli.services import chat_snapshot
from boss_agent_cli.services.chat_snapshot import save_snapshot_and_diff


class _Logger:
	def warning(self, message: str) -> None:
		pass


def _snapshot_path(snapshot_dir: Path, days_ago: int) -> Path:
	day = (datetime.date.today() - datetime.timedelta(days=days_ago)).isoformat()
	return snapshot_dir / f"{day}.json"


def _meta(path: Path) -> Path:
	return Path(chat_snapshot._meta_path(str(path)))


def _write_previous(snapshot_dir: Path, payload: list[dict]) -> Path:
	snapshot_dir.mkdir(parents=True, exist_ok=True)
	previous = _snapshot_path(snapshot_dir, 1)
	previous.write_text(json.dumps(payload), encoding="utf-8")
	_meta(previous).write_text(json.dumps({"complete": True}), encoding="utf-8")
	return previous


def test_incomplete_merge_with_empty_uid_row_writes_incomplete_marker(tmp_path: Path) -> None:
	snapshot_dir = tmp_path / "snapshots"
	save_snapshot_and_diff(
		str(snapshot_dir),
		[{"uid": "u1", "security_id": "s1", "name": "演示用户"}],
		_Logger(),
		complete=True,
	)
	save_snapshot_and_diff(
		str(snapshot_dir),
		[{"uid": "", "security_id": "s-rot", "name": "演示用户"}],
		_Logger(),
		complete=False,
	)

	today = _snapshot_path(snapshot_dir, 0)
	assert json.loads(_meta(today).read_text(encoding="utf-8")) == {"complete": False}
	# 观察行仍按 #1791 留在当日快照里，只是不能再宣称完整。
	security_ids = {row["security_id"] for row in json.loads(today.read_text(encoding="utf-8"))}
	assert security_ids == {"s1", "s-rot"}


def test_partial_page_with_diff_identities_keeps_complete_marker(tmp_path: Path) -> None:
	snapshot_dir = tmp_path / "snapshots"
	save_snapshot_and_diff(
		str(snapshot_dir),
		[{"uid": "u1", "security_id": "s1", "name": "演示用户"}],
		_Logger(),
		complete=True,
	)
	save_snapshot_and_diff(
		str(snapshot_dir),
		[{"uid": "u2", "security_id": "s2", "name": "演示用户"}],
		_Logger(),
		complete=False,
	)

	# 当日已有完整快照时，不完整页仍可并入并保持完整标记（Issue #1852）。
	today = _snapshot_path(snapshot_dir, 0)
	assert json.loads(_meta(today).read_text(encoding="utf-8")) == {"complete": True}


def test_baseline_with_empty_uid_row_cannot_claim_added(tmp_path: Path) -> None:
	snapshot_dir = tmp_path / "snapshots"
	_write_previous(
		snapshot_dir,
		[
			{"uid": "u1", "security_id": "s1", "name": "演示用户"},
			{"uid": "", "security_id": "s-rot", "name": "演示用户"},
		],
	)

	result = save_snapshot_and_diff(
		str(snapshot_dir),
		[
			{"uid": "u1", "security_id": "s1b", "name": "演示用户"},
			{"uid": "u2", "security_id": "s2", "name": "演示用户"},
		],
		_Logger(),
		complete=True,
	)

	# 空 uid 行可能正是补齐身份后的 u2：不能宣称 u2 是新增。
	assert result["baseline_complete"] is False
	assert result["added"] == []
	# 当前采集自身完整，仍可判断消失。
	assert result["complete"] is True


def test_legacy_baseline_without_uid_key_is_incomplete_for_new_format_current(tmp_path: Path) -> None:
	snapshot_dir = tmp_path / "snapshots"
	_write_previous(snapshot_dir, [{"security_id": "legacy-token", "name": "历史用户"}])

	result = save_snapshot_and_diff(
		str(snapshot_dir),
		[
			{"security_id": "legacy-token", "name": "历史用户"},
			{"uid": "u2", "security_id": "s2", "name": "演示用户"},
		],
		_Logger(),
		complete=True,
	)

	# 旧基线只能靠轮换的 security_id 做身份，与新格式的 uid 没有可靠映射：
	# 不能把同一个人同时报成新增与消失（Issue #3288）。两侧都是旧格式时
	# 仍沿用 security_id 回退兼容。
	assert result["baseline_complete"] is False
	assert result["added"] == []
	assert result["removed"] == []
	assert result["complete"] is True


def test_load_snapshot_detailed_keeps_empty_uid_row_but_reports_incomplete(tmp_path: Path) -> None:
	path = tmp_path / "2026-01-01.json"
	path.write_text(
		json.dumps([{"uid": "", "security_id": "s-rot", "name": "演示用户"}]),
		encoding="utf-8",
	)

	items, dropped = chat_snapshot._load_snapshot_detailed(str(path), _Logger())

	assert dropped is True
	assert [item["security_id"] for item in items] == ["s-rot"]
