"""WZ-LEAK：wizard 残留渲染面必须先脱敏平台自由文本里的凭据。

日报明细预览、watch 批量 / 单条结果、采集摘要（关键词 / 下一页 / 编号）、
run 兜底表的任务编号，以及菜单选项（含结果列表的职位标题 / 公司 / lastMsg /
监控名）都会把平台文本原样打到终端：TTY 输出进日志与截图，
``token=`` / ``wt2=`` / ``__zp_stoken__=`` / ``at=`` 等凭据形态不能透出。
同时守住既有控制字符清洗（#2251 / #2252 同族）与正常文本不被过度脱敏。
"""

from __future__ import annotations

import io

import pytest
from rich.console import Console

from boss_agent_cli import display
from boss_agent_cli.wizard import prompts, renderer


@pytest.fixture
def rendered(monkeypatch: pytest.MonkeyPatch) -> io.StringIO:
	stream = io.StringIO()
	console = Console(file=stream, force_terminal=False, width=200, color_system=None)
	monkeypatch.setattr(display, "console", console)
	return stream


def test_digest_preview_redacts_title_and_company_credentials(rendered: io.StringIO) -> None:
	renderer.render_run(
		{
			"status": "completed",
			"role": "candidate",
			"goal": "digest",
			"last_result": {
				"data": {
					"summary": "共 1 条新匹配",
					"new_matches": [
						{"title": "高级后端 token=SECRET_TITLE 工程师", "company": "字节跳动"},
					],
				}
			},
		}
	)

	output = rendered.getvalue()
	assert "SECRET_TITLE" not in output
	assert "[REDACTED]" in output
	assert "高级后端" in output
	assert "字节跳动" in output


def test_digest_preview_redacts_follow_up_and_interview_titles(rendered: io.StringIO) -> None:
	renderer.render_run(
		{
			"status": "completed",
			"role": "candidate",
			"goal": "digest",
			"last_result": {
				"data": {
					"follow_ups": [{"title": "待跟进 wt2=SECRET_WT2 沟通", "company": "某公司"}],
					"interviews": [{"title": "面试 at=SECRET_AT 候选人", "company": "另一公司"}],
				}
			},
		}
	)

	output = rendered.getvalue()
	for secret in ("SECRET_WT2", "SECRET_AT"):
		assert secret not in output
	assert "[REDACTED]" in output
	assert "待跟进" in output
	assert "面试" in output


def test_watch_batch_redacts_watch_names_and_skipped(rendered: io.StringIO) -> None:
	renderer.render_run(
		{
			"status": "completed",
			"role": "recruiter",
			"goal": "watch",
			"last_result": {
				"data": {
					"mode": "all",
					"watches": [
						{"name": "关键词 wt2=abc123wt2 的监控", "new_count": 2},
					],
					"skipped": ["损坏监控 password=SECRET_SKIPPED"],
				}
			},
		}
	)

	output = rendered.getvalue()
	assert "abc123wt2" not in output
	assert "SECRET_SKIPPED" not in output
	assert "[REDACTED]" in output
	assert "的监控" in output


def test_watch_single_result_redacts_action_and_name(rendered: io.StringIO) -> None:
	renderer.render_run(
		{
			"status": "completed",
			"role": "recruiter",
			"goal": "watch",
			"last_result": {
				"data": {"action": "remove at=SECRET_WATCH_AT", "name": "监控 secret=SECRET_WATCH_NAME"}
			},
		}
	)

	output = rendered.getvalue()
	for secret in ("SECRET_WATCH_AT", "SECRET_WATCH_NAME"):
		assert secret not in output
	assert "[REDACTED]" in output


def test_crawl_summary_redacts_query_next_page_and_run_ids(rendered: io.StringIO) -> None:
	renderer.render_run(
		{
			"status": "completed",
			"role": "candidate",
			"goal": "crawl_status",
			"run_id": "向导编号 token=SECRET_WIZARD",
			"last_result": {
				"data": {
					"status": "running",
					"query": "关键词 __zp_stoken__=tok999",
					"city_code": "101010100",
					"jobs_seen": 7,
					"next_page": "下一页 at=SECRET_NEXT",
					"run_id": "采集编号 wt2=SECRET_INNER",
				}
			},
		}
	)

	output = rendered.getvalue()
	for secret in ("tok999", "SECRET_NEXT", "SECRET_WIZARD", "SECRET_INNER"):
		assert secret not in output
	assert "[REDACTED]" in output
	# 防过度脱敏：计数与城市名照常显示。
	assert "7" in output
	assert "北京" in output


def test_render_run_fallback_redacts_run_id(rendered: io.StringIO) -> None:
	renderer.render_run(
		{
			"status": "completed",
			"role": "candidate",
			"goal": "jobs_detail",
			"run_id": "run-001 token=SECRET_RUN_ID",
			"last_result": {"data": {"result": "执行完成"}},
		}
	)

	output = rendered.getvalue()
	assert "SECRET_RUN_ID" not in output
	assert "[REDACTED]" in output
	assert "run-001" in output


def test_menu_options_redact_credentials(rendered: io.StringIO) -> None:
	original = prompts.MenuOption("job-1", "后端 token=SECRET_LABEL 工程师", "描述 wt2=SECRET_DESC")
	items = prompts._augment_menu_options([original], allow_back=False, allow_exit=False)

	assert "SECRET_LABEL" not in items[0].label
	assert "SECRET_DESC" not in items[0].description
	assert "[REDACTED]" in items[0].label
	assert "[REDACTED]" in items[0].description
	assert "后端" in items[0].label
	assert "描述" in items[0].description


def test_menu_options_keep_control_char_sanitization(rendered: io.StringIO) -> None:
	# #2251 / #2252 回归：脱敏不得回退控制字符清洗（ESC 序列被剥掉、换行折成空格）。
	original = prompts.MenuOption("job-1", "工程师\x1b[2J新行", "说明\t内容\x07")
	items = prompts._augment_menu_options([original], allow_back=False, allow_exit=False)

	assert items[0].label == "工程师[2J新行"
	assert items[0].description == "说明 内容"


def test_result_menu_options_redact_friend_last_msg() -> None:
	# ``_result_menu_options`` 只产出原始文本；脱敏在菜单出口 ``_menu_text``
	# 单点收口（两种菜单驱动都先过 ``_augment_menu_options`` / ``_menu_text``）。
	options = prompts._result_menu_options(
		[{"name": "张三", "company": "某公司", "lastMsg": "已投递 __zp_stoken__=SECRET_LASTMSG"}],
		kind="friend",
	)
	items = prompts._augment_menu_options(options, allow_back=False, allow_exit=False)

	description = items[0].description
	assert "SECRET_LASTMSG" not in description
	assert "[REDACTED]" in description
	assert "已投递" in description


def test_render_run_fallback_keeps_plain_chinese_text(rendered: io.StringIO) -> None:
	renderer.render_run(
		{
			"status": "completed",
			"role": "candidate",
			"goal": "resume_import",
			"run_id": "run-20261221-001",
			"last_result": {
				"data": {
					"result": "已完成",
					"summary": "高级 Java 开发工程师 · 字节跳动 · 北京 · 30-50K",
				}
			},
		}
	)

	output = rendered.getvalue()
	assert "run-20261221-001" in output
	assert "高级 Java 开发工程师" in output
	assert "字节跳动" in output
	assert "30-50K" in output
	assert "[REDACTED]" not in output


def test_action_success_panel_redacts_platform_identifier_credentials(rendered: io.StringIO) -> None:
	# apply / greet / mark / exchange 等写操作成功面板：security_id 可能取自
	# 平台 friend 响应，若其中嵌入 ``token=`` / ``wt2=`` 等凭据形态，不能透出。
	renderer.render_run(
		{
			"status": "completed",
			"role": "candidate",
			"goal": "mark",
			"last_result": {
				"data": {
					"security_id": "abc123 token=SECRET_SID",
					"job_id": "mp-99887766",
					"friend_id": "123456789",
					"label": "沟通中",
					"status": "completed",
				}
			},
		}
	)

	output = rendered.getvalue()
	assert "SECRET_SID" not in output
	assert "[REDACTED]" in output
	# 正常标识符不被过度遮蔽：非凭据形态的 job_id / friend_id / label 原样保留。
	assert "mp-99887766" in output
	assert "123456789" in output
	assert "沟通中" in output


def test_action_success_panel_keeps_local_identifiers_intact(rendered: io.StringIO) -> None:
	# run_id 由本地 ``wrn_`` 生成、label 经本地白名单校验：都是纯本地标识符，
	# 不含凭据形态，脱敏不应改动，避免影响可用性。
	renderer.render_run(
		{
			"status": "completed",
			"role": "candidate",
			"goal": "apply",
			"last_result": {
				"data": {
					"security_id": "AbCdEf123456",
					"job_id": "Z2-abcDEF_-xyz",
					"label": "已约面",
					"run_id": "wrn_GxYz1234567890",
					"status": "completed",
				}
			},
		}
	)

	output = rendered.getvalue()
	assert "[REDACTED]" not in output
	assert "AbCdEf123456" in output
	assert "Z2-abcDEF_-xyz" in output
	assert "已约面" in output
	assert "wrn_GxYz1234567890" in output


def test_action_success_panel_clips_long_plain_security_id(rendered: io.StringIO) -> None:
	# 无凭据形态的超长 security_id 仍按原阈值截断防撑版面，且不产生误遮。
	long_id = "ABCDEF1234567890XYZ"
	renderer.render_run(
		{
			"status": "completed",
			"role": "candidate",
			"goal": "greet",
			"last_result": {"data": {"security_id": long_id, "job_id": "mp-1", "status": "completed"}},
		}
	)

	output = rendered.getvalue()
	assert "[REDACTED]" not in output
	# 截断保留前 12 位 + 省略号，完整超长串不再透出。
	assert long_id[:12] in output
	assert "…" in output
	assert long_id not in output


def test_action_success_panel_redacts_wt2_cookie_in_identifier(rendered: io.StringIO) -> None:
	# BOSS 主会话 Cookie（wt2）嵌进平台来源字段时同样要遮，与 #3561 同口径。
	renderer.render_run(
		{
			"status": "completed",
			"role": "recruiter",
			"goal": "reply",
			"last_result": {"data": {"friend_id": "12345 wt2=SECRET_WT2", "status": "completed"}},
		}
	)

	output = rendered.getvalue()
	assert "SECRET_WT2" not in output
	assert "[REDACTED]" in output
