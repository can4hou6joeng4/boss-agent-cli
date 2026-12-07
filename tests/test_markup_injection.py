"""平台外部字符串进入 Rich 前的字面量转义（Issue #953）。

公司名、职位名、职位描述、聊天内容与昵称都是平台外部输入。Rich 默认把字符串
按 markup 解析：未配对的闭合标签（``[/bold]``）会抛 MarkupError 让整条 TTY
输出崩掉，``[link=...]`` 则会把终端渲染成可点击超链接（OSC 8）。这里用
``force_terminal=True`` 的 Console 断言两件事都不再发生，且原文按字面显示。
"""

import io
import re
from pathlib import Path

import pytest
from rich.console import Console

_CLOSING_TAG = "看到 [/bold] 崩溃"
_LINK = "[link=https://example.invalid/x]点我领奖[/link]"
_PAYLOADS = (_CLOSING_TAG, _LINK)

# 标题直接来自外部输入：搜索词、联系人名、--data-dir 路径（Issue #1399）。
_TITLE_PAYLOADS = ("[/bold]", "[x]", "[HR] 王女士", "/tmp/a[/b]")


def _capture_terminal_console(monkeypatch, *, width: int = 120):
	"""固定模拟 TTY 的尺寸和样式，避免 TERM=dumb 时 Rich 回退到 80 列。"""
	stream = io.StringIO()
	console = Console(
		file=stream,
		force_terminal=True,
		width=width,
		height=25,
		color_system="truecolor",
		no_color=False,
		legacy_windows=False,
	)
	monkeypatch.setattr("boss_agent_cli.display.console", console)
	return stream


_ANSI_ESCAPE = re.compile(r"\x1b\[[0-9;]*m")


def _assert_literal(stream, payload: str) -> None:
	output = stream.getvalue()
	assert "\x1b]8;" not in output, "平台字符串不能被渲染成终端超链接"
	# 转义序列被 markup 解析消费掉，原文（含方括号）按字面出现；样式切换的
	# ANSI 序列会把文本切碎，断言前先剥掉。表格列宽会截断长值，链接 payload
	# 只用前缀作「没有被当作链接解析」的标记。
	plain = _ANSI_ESCAPE.sub("", output)
	marker = "[link=" if payload == _LINK else payload
	assert marker in plain


def _assert_title_literal(stream, payload: str) -> None:
	"""标题会被表格按宽度折行，断言前把空白折叠成单个空格再比对。"""
	plain = _ANSI_ESCAPE.sub("", stream.getvalue())
	assert " ".join(payload.split()) in " ".join(plain.split())


class TestDisplayRenderers:
	@pytest.mark.parametrize("payload", _PAYLOADS)
	def test_job_table(self, monkeypatch, payload):
		from boss_agent_cli.display import render_job_table

		stream = _capture_terminal_console(monkeypatch)
		render_job_table([{"title": payload, "company": payload, "salary": payload}], title="jobs")

		_assert_literal(stream, payload)

	@pytest.mark.parametrize("payload", _PAYLOADS)
	def test_job_detail(self, monkeypatch, payload):
		from boss_agent_cli.display import render_job_detail

		stream = _capture_terminal_console(monkeypatch)
		render_job_detail(
			{
				"title": payload,
				"company": payload,
				"boss_name": payload,
				"boss_title": payload,
				"description": payload,
				"skills": [payload],
			}
		)

		_assert_literal(stream, payload)

	@pytest.mark.parametrize("payload", _PAYLOADS)
	def test_simple_list(self, monkeypatch, payload):
		from boss_agent_cli.display import render_simple_list

		stream = _capture_terminal_console(monkeypatch)
		render_simple_list(
			[{"name": payload, "company": payload}],
			"contacts",
			[("name", "name", "bold"), ("company", "company", "dim")],
		)

		_assert_literal(stream, payload)

	@pytest.mark.parametrize("payload", _PAYLOADS)
	def test_message_panel(self, monkeypatch, payload):
		from boss_agent_cli.display import render_message_panel

		stream = _capture_terminal_console(monkeypatch)
		render_message_panel({"content": payload, "from": payload}, title="chatmsg")

		_assert_literal(stream, payload)

	@pytest.mark.parametrize("payload", _PAYLOADS)
	def test_sectioned_record(self, monkeypatch, payload):
		from boss_agent_cli.display import render_sectioned_record

		stream = _capture_terminal_console(monkeypatch)
		render_sectioned_record({"profile": {"name": payload}, "note": payload}, title="me")

		_assert_literal(stream, payload)

	@pytest.mark.parametrize("payload", _PAYLOADS)
	def test_status_user_name(self, monkeypatch, payload):
		from boss_agent_cli.display import render_status

		stream = _capture_terminal_console(monkeypatch)
		render_status({"logged_in": True, "user_name": payload})

		_assert_literal(stream, payload)

	@pytest.mark.parametrize("command", [
		"boss --data-dir '/tmp/[green]/data' login",
		"boss --data-dir '/tmp/[link=https://example.invalid]x[/link]' login",
	])
	def test_status_login_hint_preserves_bracketed_data_dir(self, monkeypatch, command):
		"""未登录提示里的数据目录必须按字面显示（Issue #1083）。"""
		from boss_agent_cli.display import render_status

		stream = _capture_terminal_console(monkeypatch)
		render_status({"logged_in": False}, login_action=command)

		_assert_literal(stream, command)

	@pytest.mark.parametrize("command", [
		"boss --data-dir '/tmp/[green]/data' clean --risk-lock",
		"boss --data-dir '/tmp/[link=https://example.invalid]x[/link]' clean --risk-lock",
	])
	def test_status_risk_lock_hint_preserves_bracketed_data_dir(self, monkeypatch, command):
		"""风控解锁提示里的数据目录同样必须按字面显示（Issue #1087）。"""
		from boss_agent_cli.display import render_status

		stream = _capture_terminal_console(monkeypatch, width=400)
		render_status(
			{
				"logged_in": True,
				"user_name": "tester",
				"cdp_risk_lock": {
					"locked": True,
					"locked_at": "2026-11-15 10:00:00",
					"reason": "ENVIRONMENT_RISK",
				},
			},
			clean_action=command,
		)

		_assert_literal(stream, command)


class TestRendererTitles:
	"""表格 / 空列表提示的 title 也是外部输入，同样必须按字面渲染（Issue #1399）。"""

	@pytest.mark.parametrize("payload", _TITLE_PAYLOADS)
	def test_job_table_title(self, monkeypatch, payload):
		from boss_agent_cli.display import render_job_table

		stream = _capture_terminal_console(monkeypatch)
		render_job_table([{"title": "Go", "company": "X"}], title=f"search: {payload}")

		flat = " ".join(_ANSI_ESCAPE.sub("", stream.getvalue()).split())
		assert "search:" in flat, "代码自己的标题前缀不能被转义改变"
		assert "(1 results)" in flat
		_assert_title_literal(stream, payload)

	@pytest.mark.parametrize("payload", _TITLE_PAYLOADS)
	def test_simple_list_title(self, monkeypatch, payload):
		from boss_agent_cli.display import render_simple_list

		stream = _capture_terminal_console(monkeypatch)
		render_simple_list(
			[{"name": "A"}],
			f"配置 ({payload})",
			[("name", "name", "bold")],
		)

		flat = " ".join(_ANSI_ESCAPE.sub("", stream.getvalue()).split())
		assert "配置 (" in flat
		assert "(1)" in flat
		_assert_title_literal(stream, payload)

	@pytest.mark.parametrize("payload", _TITLE_PAYLOADS)
	def test_simple_list_empty_title(self, monkeypatch, payload):
		from boss_agent_cli.display import render_simple_list

		stream = _capture_terminal_console(monkeypatch)
		render_simple_list([], f"聊天记录 — {payload}", [("name", "name", "bold")])

		flat = " ".join(_ANSI_ESCAPE.sub("", stream.getvalue()).split())
		assert "no 聊天记录" in flat
		_assert_title_literal(stream, payload)

	@pytest.mark.parametrize("payload", _TITLE_PAYLOADS)
	def test_string_grid_title(self, monkeypatch, payload):
		from boss_agent_cli.display import render_string_grid

		stream = _capture_terminal_console(monkeypatch)
		render_string_grid(["北京"], f"cities {payload}")

		flat = " ".join(_ANSI_ESCAPE.sub("", stream.getvalue()).split())
		assert "cities" in flat
		assert "(1)" in flat
		_assert_title_literal(stream, payload)

	@pytest.mark.parametrize("payload", _TITLE_PAYLOADS)
	def test_string_grid_empty_title(self, monkeypatch, payload):
		from boss_agent_cli.display import render_string_grid

		stream = _capture_terminal_console(monkeypatch)
		render_string_grid([], f"cities {payload}")

		flat = " ".join(_ANSI_ESCAPE.sub("", stream.getvalue()).split())
		assert "no cities" in flat
		_assert_title_literal(stream, payload)


class TestWizardRenderers:
	@pytest.mark.parametrize("command", [
		"'/opt/[green]/bin/python' -m patchright install chromium",
		r"& 'C:\Tools\[green]\python.exe' -m patchright install chromium",
	])
	def test_kernel_install_hint_preserves_bracketed_paths(self, monkeypatch, command):
		"""内核安装命令中的目录名必须原样显示（Issue #1079）。"""
		from boss_agent_cli.wizard.preflight import _render_kernel_blocked

		stream = _capture_terminal_console(monkeypatch)
		_render_kernel_blocked(f"缺少内核，请运行 {command}")

		_assert_literal(stream, command)

	@pytest.mark.parametrize("payload", _PAYLOADS)
	def test_job_card(self, monkeypatch, payload):
		from boss_agent_cli.wizard.renderer import render_job_card_zh

		stream = _capture_terminal_console(monkeypatch)
		render_job_card_zh(
			{
				"title": payload,
				"company": payload,
				"boss_name": payload,
				"description": payload,
				"address": payload,
				"skills": [payload],
			}
		)

		_assert_literal(stream, payload)

	@pytest.mark.parametrize("payload", _PAYLOADS)
	def test_crawl_job_brief(self, monkeypatch, payload):
		from boss_agent_cli.wizard.renderer import render_crawl_job_brief

		stream = _capture_terminal_console(monkeypatch)
		render_crawl_job_brief(
			{"title": payload, "company": payload, "description": payload, "labels": [payload]},
			with_description=True,
		)

		_assert_literal(stream, payload)

	@pytest.mark.parametrize("payload", _PAYLOADS)
	def test_wizard_error_panel(self, monkeypatch, payload):
		from boss_agent_cli.wizard.renderer import render_error

		stream = _capture_terminal_console(monkeypatch)
		render_error(code="NETWORK_ERROR", message=f"平台返回：{payload}", recovery_action=payload)

		_assert_literal(stream, payload)

	@pytest.mark.parametrize("payload", _PAYLOADS)
	def test_waiting_input_reason(self, monkeypatch, payload):
		from boss_agent_cli.wizard.renderer import render_run

		stream = _capture_terminal_console(monkeypatch)
		render_run(
			{
				"status": "waiting_input",
				"goal": "crawl_start",
				"role": "candidate",
				"last_result": {"data": {"error": payload}},
			}
		)

		_assert_literal(stream, payload)


class TestAiLocalRenderers:
	"""本地 AI 配置值（provider / model / base_url）也是自由文本（Issue #964）。"""

	@pytest.mark.parametrize("payload", _PAYLOADS)
	def test_local_status(self, monkeypatch, payload):
		import click

		from boss_agent_cli.commands import ai_local

		ctx = click.Context(click.Command("ai"))
		ctx.obj = {"data_dir": Path("/tmp/data"), "platform": "zhipin"}
		stream = _capture_terminal_console(monkeypatch)
		ai_local._render_local_status(
			ctx,
			{
				"configured": True,
				"provider": payload,
				"model": payload,
				"base_url": payload,
				"recommended_models": [
					{"name": payload, "runtime": payload, "min_memory_gb": 8, "description": payload},
				],
			},
		)

		_assert_literal(stream, payload)


class TestEscapeMarkupHelper:
	def test_returns_literal_text_for_rich_tags(self):
		from boss_agent_cli.display import escape_markup

		assert escape_markup("[bold]x[/bold]") == "[none]\\[bold]x\\[/bold][/none]"
		assert escape_markup(42) == "42"
