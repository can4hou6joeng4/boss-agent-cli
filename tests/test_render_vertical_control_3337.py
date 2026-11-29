"""Issue #3337：窄终端列表降级必须与表格路径同样剥离控制字符。

`render_simple_list` 在宽终端用 `escape_markup` 清洗标题与单元格；宽度不足时
改走纵向布局，标题与值直接写进 `Text`，ESC / CSI / OSC 会原样打到终端。
全部离线。
"""

from __future__ import annotations

import io

from rich.console import Console

from boss_agent_cli import display


def _render(width: int, *, title: str, value: str) -> str:
	buffer = io.StringIO()
	console = Console(width=width, record=True, file=buffer, force_terminal=False)
	original = display.console
	display.console = console
	try:
		display.render_simple_list([{"title": value}], title, [("T", "title", "")])
	finally:
		display.console = original
	return buffer.getvalue()


def test_narrow_layout_strips_control_chars_from_title_and_cells() -> None:
	out = _render(10, title="记录\x1b[31m红", value="值\x1b[31m红\x1b]8;;http://evil\x07链接")

	assert "\x1b" not in out
	assert "\x07" not in out
	assert "记录" in out and "红" in out
	assert "值" in out and "链接" in out


def test_wide_layout_still_strips_control_chars() -> None:
	out = _render(200, title="记录\x1b[31m红", value="值\x1b[31m红")

	assert "\x1b" not in out


def test_narrow_layout_sanitizes_lone_surrogates() -> None:
	out = _render(10, title="记录\ud800", value="值\ud800链接")

	assert "\ud800" not in out
	assert "\\ud800" in out
