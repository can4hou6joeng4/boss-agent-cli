"""本地日历日窗口与今日招呼计数共享逻辑。

``boss stats`` 与本地每日打招呼上限共用同一套零点与计数口径，避免跨时区
（尤其是 UTC+8 等非 UTC 时区）出现两套不同的「今日」定义。
"""

from __future__ import annotations

import sqlite3
from collections.abc import Mapping
from datetime import datetime, timezone, tzinfo
from typing import Any, Protocol


def local_day_start_ts(now: datetime | None = None, tz: tzinfo | None = None) -> float:
	"""返回本地日历日 00:00:00 的 Unix 时间戳。

	``now`` 缺省取当前 UTC 时间；测试可传入 aware datetime 并配合 ``tz`` 固定
	本地时区。先换算到本地时区再取当天零点；未显式给出 ``tz`` 时把零点交给
	本机时区规则解析，避免 DST 切换日按当前偏移换算多出或少掉一小时（不能用
	``now - now % 86400`` 或 UTC 日期截断）。
	"""
	current = now if now is not None else datetime.now(timezone.utc)
	if current.tzinfo is None:
		current = current.replace(tzinfo=tz) if tz is not None else current.astimezone()
	local_now = current.astimezone(tz) if tz is not None else current.astimezone()
	midnight = local_now.replace(hour=0, minute=0, second=0, microsecond=0)
	if tz is None:
		# astimezone() 可能给出当前时刻的固定偏移；去掉 tzinfo 后 timestamp()
		# 按本机时区规则解析该墙上时间，跨 DST 的零点偏移才准确。
		midnight = midnight.replace(tzinfo=None)
	return midnight.timestamp()


def count_greeted_since(conn: sqlite3.Connection, since_ts: float) -> int:
	"""统计 ``greet_records.greeted_at >= since_ts`` 的成功招呼数。

	旧库缺少 ``greet_records`` 表时返回 0；只统计数值存储类的时间戳，文本 /
	BLOB 等畸形漂移行不计入当前窗口且不会让查询崩溃。调用方负责把两次
	SELECT 放进同一事务 / 连接快照（例如 ``BEGIN`` 后查询再回滚）。
	"""
	table_exists = conn.execute(
		"SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'greet_records'"
	).fetchone()
	if table_exists is None:
		return 0
	row = conn.execute(
		"SELECT COUNT(*) FROM greet_records "
		"WHERE greeted_at >= ? AND typeof(greeted_at) IN ('integer', 'real')",
		(since_ts,),
	).fetchone()
	return 0 if row is None else int(row[0])


class GreetCountStore(Protocol):
	def count_greeted_since(self, since_ts: float) -> int: ...


def daily_greet_limit_from_config(config: Mapping[str, Any] | None) -> int:
	"""从运行配置读取本地每日打招呼上限；0（或未配置）表示不限制。"""
	raw = (config or {}).get("daily_greet_limit", 0)
	if isinstance(raw, bool) or not isinstance(raw, int) or raw <= 0:
		return 0
	return raw


def local_greet_limit_usage(
	config: Mapping[str, Any] | None,
	cache: GreetCountStore,
	*,
	now: datetime | None = None,
	tz: tzinfo | None = None,
) -> tuple[int, int]:
	"""返回 ``(limit, used)``；未配置上限时不读取当日计数。"""
	limit = daily_greet_limit_from_config(config)
	if limit <= 0:
		return 0, 0
	return limit, cache.count_greeted_since(local_day_start_ts(now, tz))


def local_greet_limit_details(limit: int, used: int) -> dict[str, Any]:
	"""本地每日上限错误的统一 details；布尔标记必须是严格 bool。"""
	return {
		"limit": limit,
		"used": used,
		"outcome_unknown": False,
		"request_sent": False,
	}
