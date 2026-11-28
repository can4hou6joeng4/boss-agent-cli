"""聊天导出确定性：快照 diff 行序稳定、prev_date 漂移不渲染 None（Issue #3200）。

``save_snapshot_and_diff`` 旧实现用集合差直接生成 ``added`` / ``removed`` /
``new_unread``，顺序随 ``PYTHONHASHSEED`` 变化；``prepare_render_data`` 对显式
``null`` 的 ``prev_date`` 会保留 ``None`` 并渲染成 Python 字面量。
"""

import datetime
import json
import logging
import os
import subprocess
import sys
from pathlib import Path

import pytest

from boss_agent_cli.services.chat_export import prepare_render_data, render_export
from boss_agent_cli.services.chat_snapshot import save_snapshot_and_diff

_SRC = str(Path(__file__).resolve().parents[1] / "src")


def _friends(prefix: str, count: int, *, unread: int = 0) -> list[dict[str, object]]:
	return [
		{"uid": f"{prefix}{index:02d}", "name": f"{prefix}{index}", "unread": unread}
		for index in range(count)
	]


def _seed_yesterday(directory: Path, friends: list[dict[str, object]]) -> None:
	yesterday = (datetime.date.today() - datetime.timedelta(days=1)).isoformat()
	(directory / f"{yesterday}.json").write_text(json.dumps(friends), encoding="utf-8")


def _current() -> list[dict[str, object]]:
	prev = _friends("old", 20)
	return _friends("new", 20) + [dict(item, unread=3) for item in prev[:10]]


def test_diff_lists_follow_snapshot_order(tmp_path: Path) -> None:
	_seed_yesterday(tmp_path, _friends("old", 20))

	diff = save_snapshot_and_diff(
		str(tmp_path), _current(), logging.getLogger("test"), complete=True
	)

	assert [row["name"] for row in diff["added"]] == [f"new{index}" for index in range(20)]
	assert [row["name"] for row in diff["removed"]] == [f"old{index}" for index in range(10, 20)]
	assert [row["name"] for row in diff["new_unread"]] == [f"old{index}" for index in range(10)]


_CHILD_SCRIPT = """\
import datetime, json, logging, os, sys
sys.path.insert(0, __SRC__)
os.environ["HOME"] = __HOME__
from boss_agent_cli.services.chat_snapshot import save_snapshot_and_diff

def friends(prefix, count, unread=0):
	return [{"uid": "%s%02d" % (prefix, i), "name": "%s%d" % (prefix, i), "unread": unread} for i in range(count)]

directory = __DIR__
prev = friends("old", 20)
yesterday = (datetime.date.today() - datetime.timedelta(days=1)).isoformat()
with open(os.path.join(directory, yesterday + ".json"), "w", encoding="utf-8") as fh:
	json.dump(prev, fh)
curr = friends("new", 20) + [dict(item, unread=3) for item in prev[:10]]
diff = save_snapshot_and_diff(directory, curr, logging.getLogger("child"), complete=True)
print(json.dumps({key: [row["name"] for row in diff[key]] for key in ("added", "removed", "new_unread")}))
"""


def test_diff_order_is_stable_across_hash_seeds(tmp_path: Path) -> None:
	outputs = []
	for seed in ("1", "2", "3"):
		directory = tmp_path / f"seed-{seed}"
		directory.mkdir()
		script = (
			_CHILD_SCRIPT.replace("__SRC__", repr(_SRC))
			.replace("__HOME__", repr(str(tmp_path)))
			.replace("__DIR__", repr(str(directory)))
		)
		completed = subprocess.run(
			[sys.executable, "-I", "-c", script],
			capture_output=True,
			text=True,
			check=True,
			env={**os.environ, "PYTHONHASHSEED": seed},
		)
		outputs.append(json.loads(completed.stdout.strip()))

	assert outputs[0] == outputs[1] == outputs[2]
	assert outputs[0]["added"] == [f"new{index}" for index in range(20)]
	assert outputs[0]["new_unread"] == [f"old{index}" for index in range(10)]


def _diff(prev_date: object) -> dict[str, object]:
	return {
		"is_first": False,
		"prev_date": prev_date,
		"complete": True,
		"baseline_complete": True,
		"added": [],
		"removed": [],
		"new_unread": [],
	}


@pytest.mark.parametrize("prev_date", [None, 123, {"d": 1}, ["x"], "   "])
def test_non_string_prev_date_renders_question_mark(prev_date: object) -> None:
	rd = prepare_render_data([], None, _diff(prev_date))

	assert rd["diff_summary"]["prev_date"] == "?"


def test_missing_prev_date_still_question_mark() -> None:
	diff = _diff(None)
	del diff["prev_date"]

	assert prepare_render_data([], None, diff)["diff_summary"]["prev_date"] == "?"


def test_prev_date_none_does_not_render_python_none_in_exports() -> None:
	friends = [{"uid": "u1", "name": "A", "initiated_by": "对方主动"}]

	markdown = render_export(friends, "md", None, None, _diff(None))
	assert "较上次（?）变化" in markdown
	assert "None" not in markdown

	html = render_export(friends, "html", None, None, _diff(None))
	assert "较上次（?）变化" in html
	assert "None" not in html


def test_string_prev_date_preserved() -> None:
	rd = prepare_render_data([], None, _diff("2026-11-28"))

	assert rd["diff_summary"]["prev_date"] == "2026-11-28"
