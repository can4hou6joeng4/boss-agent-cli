"""Issue #3346：向导回退菜单必须归一孤立代理项。

`_menu_text` 只做 `strip_control(str(value))`，不经 Rich Console，也没有
`_SanitizingConsole` 兜底。平台文本里的 `\\ud800` 会在 `click.echo` 写严格
UTF-8 终端时抛 `UnicodeEncodeError`，中断整个向导。全部离线。
"""

from __future__ import annotations

from typing import Any

from boss_agent_cli.wizard import prompts


def test_menu_text_sanitizes_lone_surrogates() -> None:
	out = prompts._menu_text("职位\ud800名称")

	assert "\ud800" not in out
	assert "\\ud800" in out


def test_menu_text_keeps_control_and_whitespace_semantics() -> None:
	out = prompts._menu_text("职位\x1b[31m名\n称\tA")

	assert "\x1b" not in out
	assert "\n" not in out and "\t" not in out
	assert "职位" in out and "名 称 A" in out


def test_click_menu_option_label_is_sanitized(monkeypatch: Any, capsys: Any) -> None:
	# 编号回退菜单的输入边界：直接给首个序号，避免真实交互。
	monkeypatch.setattr(prompts.click, "prompt", lambda *args, **kwargs: "1")
	menu = prompts.ClickMenu()
	value = menu.select(
		"选择职位",
		[prompts.MenuOption("job-1", "职位\ud800名称\x1b[31m")],
		allow_back=False,
		allow_exit=False,
	)

	captured = capsys.readouterr().err
	assert value == "job-1"
	assert "\ud800" not in captured
	assert "\x1b" not in captured
	assert "职位" in captured
