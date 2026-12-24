"""Issue #3618 回归：文档直出与 md/csv/html 导出产物剥离 ESC/OSC 控制字符。

平台文本（last_msg 等）招聘者外部可控，可携带 ESC / OSC / CSI 改写终端标题、
伪造可点击链接或清屏。#2245 只在 Rich 终端出口收口，digest 日报、chat / job
导出的文档直出与文件产物漏了同一层。本文件按字节级断言各出口不含原始控制
字符，并守住 CSV 的 CRLF 行结构、公式防护与 JSON 通道既有口径不回归。

全部离线运行：不调用平台 API、浏览器或真实网络。
"""

from __future__ import annotations

import io

import boss_agent_cli.output as output_module
from boss_agent_cli.digest import render_digest_markdown
from boss_agent_cli.output import write_document_stdout
from boss_agent_cli.services.chat_export import render_export
from boss_agent_cli.services.job_export import render_html_export
from boss_agent_cli.services.text_files import strip_control


# OSC 改写标题 + BEL 终止 + CSI 清屏：招聘者可控 last_msg 的三类典型载荷。
_EVIL = "你好\x1b]0;pwned\x07\x1b[2J"
_NO_DIFF = {"is_first": True, "added": [], "removed": [], "new_unread": []}


def _friend(**overrides):
	base = {
		"name": "张HR",
		"title": "招聘经理",
		"brand_name": "阿里",
		"initiated_by": "对方主动",
		"last_msg": _EVIL,
		"last_time": "今天 10:00",
		"msg_status": "已读",
		"security_id": "sec_001",
		"uid": 10001,
		"encrypt_job_id": "job_001",
		"unread": 0,
	}
	base.update(overrides)
	return base


# ── digest Markdown 直出 ─────────────────────────────────────────────


def test_render_digest_markdown_strips_control_chars() -> None:
	data = {
		"new_matches": [
			{
				"company": "c",
				"title": "t",
				"relation": "",
				"unread": 1,
				"last_msg": _EVIL,
				"last_time": "now",
			}
		],
		"follow_ups": [],
		"interviews": [],
	}
	md = render_digest_markdown(data)
	assert "\x1b" not in md
	assert "\x07" not in md
	# 正常中文与结构不受影响。
	assert "你好" in md
	assert "# 每日求职摘要" in md


def test_write_document_stdout_strips_control_chars_on_tty(monkeypatch) -> None:
	class _FakeTty(io.StringIO):
		def isatty(self) -> bool:
			return True

	monkeypatch.setattr(output_module.sys, "stdout", _FakeTty())
	write_document_stdout("报告\x1b]0;x\x07结束")
	written = output_module.sys.stdout.getvalue()
	assert "\x1b" not in written
	assert "\x07" not in written
	assert "报告" in written and "结束" in written


def test_write_document_stdout_strips_control_chars_on_redirect(monkeypatch) -> None:
	class _FakeRedirect:
		def __init__(self) -> None:
			self.buffer = io.BytesIO()

		def isatty(self) -> bool:
			return False

		def write(self, text: str) -> None:
			raise AssertionError("重定向分支应写 UTF-8 字节而不是按 locale 编码")

		def flush(self) -> None:
			pass

	fake = _FakeRedirect()
	monkeypatch.setattr(output_module.sys, "stdout", fake)
	write_document_stdout("报告\x1b]0;x\x07结束")
	value = fake.buffer.getvalue().decode("utf-8")
	assert "\x1b" not in value
	assert "\x07" not in value
	assert "报告" in value and "结束" in value


# ── chat 导出 md / html ──────────────────────────────────────────────


def test_render_export_md_strips_control_chars() -> None:
	md = render_export([_friend()], "md", None, None, _NO_DIFF)
	assert "\x1b" not in md
	assert "\x07" not in md
	assert "你好" in md


def test_render_export_html_strips_control_chars() -> None:
	html = render_export([_friend()], "html", None, None, _NO_DIFF)
	assert "\x1b" not in html
	assert "\x07" not in html
	assert "你好" in html


# ── chat 导出 csv：剥离控制字符但保住 CRLF 与公式防护 ────────────────


def test_render_export_csv_strips_control_chars_keeps_crlf() -> None:
	csv_text = render_export([_friend()], "csv", None, None, _NO_DIFF)
	assert "\x1b" not in csv_text
	assert "\x07" not in csv_text
	assert "你好" in csv_text
	# csv 模块按 CRLF 写行；整体剥离不能把它改成 LF（strip_control 会剥 \r）。
	assert "\r\n" in csv_text


def test_render_export_csv_esc_prefix_formula_still_guarded() -> None:
	# \x1b=cmd 剥掉 ESC 后变成 =cmd，仍须被公式前缀防护加单引号，
	# 不能让「先剥后不防护」把注入放进 CSV（Issue #3618）。
	csv_text = render_export([_friend(last_msg="\x1b=cmd|'!A0")], "csv", None, None, _NO_DIFF)
	assert "\x1b" not in csv_text
	assert "'=cmd" in csv_text


# ── job HTML 导出 ────────────────────────────────────────────────────


def test_render_html_export_strips_control_chars() -> None:
	job = {
		"title": _EVIL,
		"company": "阿里",
		"city": "杭州",
		"skills": ["Go", _EVIL],
		"welfare": [],
	}
	html = render_html_export([job])
	assert "\x1b" not in html
	assert "\x07" not in html
	assert "杭州" in html


# ── JSON 通道口径不变：json.dumps 已把 <0x20 转义成 \uXXXX ──────────


def test_render_export_json_does_not_carry_raw_control_chars() -> None:
	text = render_export([_friend()], "json", None, None, _NO_DIFF)
	assert "\x1b" not in text
	assert "\x07" not in text
	# 转义而非删除：JSON 通道保持可解析，口径与 #3618 之前的决定一致。
	assert "\\u001b" in text


# ── 共享剥离内核口径（display 与 services 同一函数）─────────────────


def test_strip_control_shared_between_display_and_services() -> None:
	from boss_agent_cli import display

	assert display.strip_control is strip_control
	# 逐字符剥离：每个 C0/C1 控制字符删除一个，保留 \t / \n。
	assert strip_control("a\x1b]0;x\x07\tb\nc\x1b[2J") == "a]0;x\tb\nc[2J"
	assert strip_control("\x00\x01\x08\x0b\x0c\x1f\x7f\x9f") == ""
