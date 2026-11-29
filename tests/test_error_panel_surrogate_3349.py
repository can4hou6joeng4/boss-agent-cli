"""Issue #3349：错误面板必须归一平台错误消息里的孤立代理项。

TTY 错误面板用 `Text` 组装以避开 markup 解析，但 `strip_control` 只处理控制
字符；`_SanitizingConsole` 也不处理代理项。平台文本里的 `\\ud800` 会在严格
UTF-8 终端抛 `UnicodeEncodeError`，让错误出口本身崩掉。全部离线。
"""

from __future__ import annotations

import io
import sys
from unittest.mock import MagicMock, patch

import pytest
from rich.console import Console

from boss_agent_cli import display


def _render_error(message: str) -> str:
	ctx = MagicMock()
	ctx.obj = {"json_output": False}
	buffer = io.StringIO()
	console = Console(file=buffer, width=200, color_system=None)
	with patch.object(sys.stdout, "isatty", return_value=True), patch.object(display, "console", console):
		with pytest.raises(SystemExit):
			display.handle_error_output(ctx, "test", code="NETWORK_ERROR", message=message)
	return buffer.getvalue()


def test_error_panel_sanitizes_lone_surrogates() -> None:
	out = _render_error("请求失败\ud800，请重试")

	assert "\ud800" not in out
	assert "\\ud800" in out
	assert "请求失败" in out


def test_error_panel_still_strips_control_chars() -> None:
	out = _render_error("请求\x1b[31m失败")

	assert "\x1b" not in out
	assert "请求" in out and "失败" in out


def test_error_panel_still_redacts_credentials() -> None:
	out = _render_error("token=DEMO leaked")

	assert "DEMO" not in out
