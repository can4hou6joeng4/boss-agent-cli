"""Issue #3340：向导 AI 辅助结果面板必须剥离外部文本的控制字符。

`ai_assist` 的结果正文是 AI 服务商返回的文本（用户可配置任意 base_url /
模型），之前直接写进 Rich `Text`：`Text` 不解析 markup 也不剥离控制字符，
ESC / CSI / OSC 会原样打到终端，可清屏或伪造可点击链接。全部离线。
"""

from __future__ import annotations

import io
from typing import Any

from rich.console import Console

from boss_agent_cli import display
from boss_agent_cli.wizard import renderer


def _render(data: dict[str, Any]) -> str:
	buffer = io.StringIO()
	console = Console(width=120, record=True, file=buffer, force_terminal=False)
	original = display.console
	display.console = console
	try:
		renderer.render_run(
			{
				"run_id": "r1",
				"goal": "ai_assist",
				"role": "candidate",
				"status": "completed",
				"last_result": {"data": data},
			}
		)
	finally:
		display.console = original
	return buffer.getvalue()


def test_ai_panel_strips_control_chars() -> None:
	out = _render({"resume": "简历\x1b[31m红", "result": "AI 输出\x1b[2J清屏\x1b]8;;http://evil\x07链接"})

	assert "\x1b" not in out
	assert "\x07" not in out
	assert "AI 输出" in out and "清屏" in out and "链接" in out
	assert "简历" in out


def test_ai_panel_sanitizes_lone_surrogates() -> None:
	out = _render({"resume": "简历\ud800", "result": "结论\ud800完成"})

	assert "\ud800" not in out
	assert "\\ud800" in out


def test_ai_panel_truncates_after_cleaning() -> None:
	out = _render({"result": "\x1b[31m" + "字" * 1500})

	assert "\x1b" not in out
	assert "…" in out
