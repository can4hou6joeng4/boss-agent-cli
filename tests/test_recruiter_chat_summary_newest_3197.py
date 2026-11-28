"""招聘者最近消息合并：同一联系人取时间最新的一条（Issue #3197）。

``summaries_by_friend`` 旧实现用 ``setdefault`` 固定取响应第一条，平台按
旧→新返回时 ``hr chat`` 会展示旧消息与旧时间。响应顺序无契约，必须按
同一联系人的时间戳取最新；没有可比时间戳时保持首个，作为稳定兜底。
"""

import datetime

from boss_agent_cli.services.recruiter_chat_summary import (
	merge_last_messages,
	summaries_by_friend,
)

UPDATE_TIME = 1791518413490


def _expected_time(ms: int) -> str:
	return datetime.datetime.fromtimestamp(ms / 1000).strftime("%m-%d %H:%M")


def test_summaries_by_friend_keeps_newest_message() -> None:
	items = [
		{"friendId": 66001, "lastMsg": "older", "lastTS": UPDATE_TIME - 60_000},
		{"friendId": 66001, "lastMsg": "newer", "lastTS": UPDATE_TIME},
	]

	assert summaries_by_friend(items)[66001]["last_msg"] == "newer"


def test_newest_wins_regardless_of_response_order() -> None:
	newer = {"uid": 66001, "lastMsg": "newer", "lastTS": UPDATE_TIME}
	older = {"uid": 66001, "lastMsg": "older", "lastTS": UPDATE_TIME - 60_000}

	rows: list[dict[str, object]] = [{"friendId": 66001, "updateTime": UPDATE_TIME}]
	merge_last_messages(rows, [older, newer])
	assert rows[0]["last_msg"] == "newer"
	assert rows[0]["last_time"] == _expected_time(UPDATE_TIME)

	rows = [{"friendId": 66001, "updateTime": UPDATE_TIME}]
	merge_last_messages(rows, [newer, older])
	assert rows[0]["last_msg"] == "newer"
	assert rows[0]["last_time"] == _expected_time(UPDATE_TIME)


def test_missing_timestamps_keep_first_response_item() -> None:
	items = [
		{"friendId": 66001, "lastMsg": "first"},
		{"friendId": 66001, "lastMsg": "second"},
	]

	assert summaries_by_friend(items)[66001]["last_msg"] == "first"


def test_display_time_strings_are_not_sort_keys() -> None:
	items = [
		{"friendId": 66001, "lastMsg": "first", "last_time": "10-09 11:59"},
		{"friendId": 66001, "lastMsg": "second", "last_time": "10-09 12:00"},
	]

	assert summaries_by_friend(items)[66001]["last_msg"] == "first"
