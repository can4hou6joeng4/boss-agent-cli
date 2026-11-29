"""Issue #3342：向导采集摘要必须剥离 run 字段里的控制字符。

`_render_crawl_summary` 把 run 里的 `query` / `city_code` / `pages_completed`
与 `operator_actions` 拼进 Rich `Text`：`Text` 不解析 markup 也不剥离控制
字符，run 数据存在本地 SQLite，可由 Agent / 旧版本 / 手工编辑写入任意
字符串。全部离线。
"""

from __future__ import annotations

import io
from typing import Any

from rich.console import Console

from boss_agent_cli import display
from boss_agent_cli.wizard import renderer


def _render(data: dict[str, Any], *, operator_actions: list[Any] | None = None) -> str:
	last: dict[str, Any] = {"data": data}
	if operator_actions is not None:
		last["operator_actions"] = operator_actions
	buffer = io.StringIO()
	console = Console(width=120, record=True, file=buffer, force_terminal=False)
	original = display.console
	display.console = console
	try:
		renderer.render_run(
			{
				"run_id": "r1",
				"goal": "crawl_status",
				"role": "candidate",
				"status": "completed",
				"last_result": last,
			}
		)
	finally:
		display.console = original
	return buffer.getvalue()


def test_crawl_headline_strips_control_chars() -> None:
	out = _render(
		{
			"query": "前端\x1b[2J清屏",
			"city_code": "101010100",
			"pages_completed": "3\x1b]8;;http://evil\x07",
			"jobs_seen": 5,
		}
	)

	assert "\x1b" not in out
	assert "\x07" not in out
	assert "前端" in out and "清屏" in out
	assert "北京" in out


def test_crawl_operator_lines_strip_control_chars() -> None:
	out = _render(
		{"jobs_seen": 5},
		operator_actions=["请执行 boss crawl resume --data-dir /tmp/\x1b[2Jx"],
	)

	assert "\x1b" not in out
	assert "boss crawl resume" in out
