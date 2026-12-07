"""招聘自动化历史查询的本地日志与信封契约（Issue #3504）。"""

from __future__ import annotations

import json
from dataclasses import asdict
from pathlib import Path

import pytest

from click.testing import CliRunner

from boss_agent_cli.automation.models import AutomationEvent, EventStatus
from boss_agent_cli.automation.storage import AutomationStateError, AutomationStore
from boss_agent_cli.main import cli
from boss_agent_cli.schema.data import SCHEMA_DATA
from boss_agent_cli.schema.tool_catalog import build_tool_catalog


def _event(index: int, status: EventStatus = EventStatus.AUTO_EXECUTED) -> AutomationEvent:
	return AutomationEvent(
		ts=f"2026-12-08T00:00:0{index}+00:00",
		platform="zhipin",
		role="recruiter",
		candidate_key=f"candidate-{index}",
		action="send_follow_up",
		status=status.value,
		confidence=0.9,
		reason="synthetic",
	)


def test_read_events_returns_newest_first_with_more_marker(tmp_path: Path) -> None:
	store = AutomationStore(tmp_path)
	for index in range(3):
		store.append_event(_event(index))

	events, has_more = store.read_events(2)

	assert [event["candidate_key"] for event in events] == ["candidate-2", "candidate-1"]
	assert has_more is True


def test_read_events_filters_status_and_skips_bad_rows(tmp_path: Path) -> None:
	store = AutomationStore(tmp_path)
	store.append_event(_event(0, EventStatus.DRY_RUN))
	with store.root.joinpath("action-log.jsonl").open("ab") as handle:
		handle.write(b"not-json\n")
	store.append_event(_event(1, EventStatus.AUTO_EXECUTED))
	store.append_event(_event(2, EventStatus.DRY_RUN))

	events, has_more = store.read_events(1, EventStatus.DRY_RUN.value)

	assert [event["candidate_key"] for event in events] == ["candidate-2"]
	assert has_more is True


def test_history_cli_emits_bounded_envelope(tmp_path: Path) -> None:
	store = AutomationStore(tmp_path)
	for index in range(2):
		store.append_event(_event(index, EventStatus.DRY_RUN))

	result = CliRunner().invoke(
		cli,
		[
			"--data-dir", str(tmp_path), "--json", "agent", "history",
			"--limit", "1", "--status", EventStatus.DRY_RUN.value,
		],
	)

	assert result.exit_code == 0, result.output
	payload = json.loads(result.output)
	assert set(payload) == {"ok", "schema_version", "command", "data", "pagination", "error", "hints"}
	assert payload["command"] == "agent.history"
	assert [event["candidate_key"] for event in payload["data"]["events"]] == ["candidate-1"]
	assert payload["pagination"] == {
		"limit": 1,
		"returned": 1,
		"has_more": True,
		"has_more_source": "action_log",
		"order": "desc",
		"status": EventStatus.DRY_RUN.value,
	}


def test_history_cli_reports_unreadable_log(tmp_path: Path) -> None:
	store = AutomationStore(tmp_path)
	store.root.joinpath("action-log.jsonl").mkdir()

	result = CliRunner().invoke(
		cli, ["--data-dir", str(tmp_path), "--json", "agent", "history"],
	)

	assert result.exit_code == 1, result.output
	payload = json.loads(result.output)
	assert payload["error"]["code"] == "AUTOMATION_STATE_INVALID"
	assert str(store.root / "action-log.jsonl") in payload["error"]["message"]


def test_read_events_preserves_fail_closed_path_errors(tmp_path: Path) -> None:
	store = AutomationStore(tmp_path)
	store.root.joinpath("action-log.jsonl").mkdir()

	try:
		store.read_events(1)
	except AutomationStateError as error:
		assert "不是普通文件" in str(error)
	else:
		raise AssertionError("目录形式的 action-log 必须 fail closed")


def test_history_status_schema_matches_event_status_everywhere() -> None:
	"""CLI/native/MCP 的历史状态枚举必须由同一组事件状态约束。"""
	expected = [status.value for status in EventStatus]
	native = SCHEMA_DATA["commands"]["agent"]["options"]["history"]["--status"]["enum"]
	mcp_tool = next(tool for tool in build_tool_catalog() if tool.name == "boss_agent_history")
	mcp = mcp_tool.input_schema["properties"]["status"]["enum"]

	assert native == expected
	assert mcp == expected


@pytest.mark.parametrize(
	("limit", "status"),
	[
		(1, None),
		(2, EventStatus.DRY_RUN.value),
		(1, EventStatus.AUTO_EXECUTED.value),
		(10, None),
	],
)
def test_read_events_tail_matches_forward_reader_across_chunk_boundaries(
	tmp_path: Path, limit: int, status: str | None,
) -> None:
	"""尾部扫描跨 64 KiB、坏编码和非 object 行时保持 read_jsonl 的容错口径。"""
	store = AutomationStore(tmp_path)
	chunk_size = 64 * 1024
	valid_rows = [
		json.dumps(asdict(_event(0, EventStatus.DRY_RUN)), ensure_ascii=False, sort_keys=True).encode("utf-8"),
		json.dumps(asdict(_event(1, EventStatus.AUTO_EXECUTED)), ensure_ascii=False, sort_keys=True).encode("utf-8"),
		json.dumps(asdict(_event(2, EventStatus.DRY_RUN)), ensure_ascii=False, sort_keys=True).encode("utf-8"),
	]
	malformed_json = b'{"broken":"' + b"x" * (chunk_size + 17)
	non_object = b" " * (chunk_size + 9) + b"[]"
	malformed_utf8 = b'{"broken":"' + b"x" * (chunk_size + 23) + b'\xff"}'
	path = store.root / "action-log.jsonl"
	path.write_bytes(b"\n".join([valid_rows[0], malformed_json, valid_rows[1], non_object, malformed_utf8, valid_rows[2]]))

	all_rows = store.read_jsonl("action-log.jsonl")
	expected = list(reversed(all_rows))
	if status is not None:
		expected = [row for row in expected if row.get("status") == status]
	events, has_more = store.read_events(limit, status)

	assert events == expected[:limit]
	assert has_more is (len(expected) > limit)
