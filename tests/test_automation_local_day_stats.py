"""agent stats 的 today_executed 按本地日历日统计。"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

from boss_agent_cli.automation.storage import AutomationStore, _local_date_for_ts, _local_today


def _write_events(store: AutomationStore, rows: list[dict[str, object]]) -> None:
	store.root.joinpath("action-log.jsonl").write_text(
		"".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows),
		encoding="utf-8",
	)


def test_today_executed_uses_local_calendar_day(tmp_path: Path) -> None:
	"""UTC 16:00 起才算 UTC+8 的次日；边界前后的 AUTO_EXECUTED 各归其日。"""
	store = AutomationStore(tmp_path)
	cst = timezone(timedelta(hours=8))
	now = datetime(2026, 12, 30, 17, 0, tzinfo=timezone.utc)  # 本地 2026-12-31 01:00
	_write_events(
		store,
		[
			# UTC 2026-12-30 15:59:59 → 本地 2026-12-30 23:59:59，不计入
			{"ts": "2026-12-30T15:59:59+00:00", "status": "AUTO_EXECUTED"},
			# UTC 2026-12-30 16:00:00 → 本地 2026-12-31 00:00:00（整点边界计入）
			{"ts": "2026-12-30T16:00:00+00:00", "status": "AUTO_EXECUTED"},
			# 题目要求覆盖的 16:30 事件，本地 2026-12-31 00:30
			{"ts": "2026-12-30T16:30:00+00:00", "status": "AUTO_EXECUTED"},
			# Z 后缀的 UTC 时间同样换算到本地日期
			{"ts": "2026-12-30T16:50:00Z", "status": "AUTO_EXECUTED"},
			# 历史无时区时间戳按本地墙上时间处理，2026-12-31 属于本地今日
			{"ts": "2026-12-31T01:00:00", "status": "AUTO_EXECUTED"},
			# 非 AUTO_EXECUTED 不计入
			{"ts": "2026-12-30T16:40:00+00:00", "status": "DRY_RUN"},
			# 畸形 / 非字符串时间戳不崩溃，也不计入
			{"ts": "not-a-timestamp", "status": "AUTO_EXECUTED"},
			{"ts": 123, "status": "AUTO_EXECUTED"},
			{"ts": "", "status": "AUTO_EXECUTED"},
		],
	)

	stats = store.stats(now=now, tz=cst)

	assert stats["today_executed"] == 4
	# 其他计数不受本地归日改动影响
	assert stats["events"] == 9
	assert stats["auto_executed"] == 8
	assert stats["dry_run"] == 1


def test_today_executed_excludes_previous_local_day_utc_same_date(tmp_path: Path) -> None:
	"""UTC 日期同为 12-30 但本地为 12-30 的事件，不能计入本地 12-31 今日。"""
	store = AutomationStore(tmp_path)
	cst = timezone(timedelta(hours=8))
	now = datetime(2026, 12, 30, 17, 0, tzinfo=timezone.utc)
	_write_events(
		store,
		[
			{"ts": "2026-12-30T00:00:00+00:00", "status": "AUTO_EXECUTED"},
			{"ts": "2026-12-30T15:00:00+00:00", "status": "AUTO_EXECUTED"},
			{"ts": "2026-12-30T16:30:00+00:00", "status": "AUTO_EXECUTED"},
		],
	)

	stats = store.stats(now=now, tz=cst)

	assert stats["today_executed"] == 1
	assert stats["auto_executed"] == 3


def test_local_date_helpers_handle_malformed_and_non_string_values() -> None:
	cst = timezone(timedelta(hours=8))
	now = datetime(2026, 12, 30, 16, 30, tzinfo=timezone.utc)

	assert _local_today(now, tz=cst).isoformat() == "2026-12-31"
	assert _local_date_for_ts("2026-12-30T16:30:00+00:00", tz=cst).isoformat() == "2026-12-31"
	assert _local_date_for_ts("2026-12-30T15:59:59+00:00", tz=cst).isoformat() == "2026-12-30"
	assert _local_date_for_ts("2026-12-31T00:00:00", tz=cst).isoformat() == "2026-12-31"
	assert _local_date_for_ts("bad", tz=cst) is None
	assert _local_date_for_ts(None, tz=cst) is None
	assert _local_date_for_ts(["2026-12-31"], tz=cst) is None
