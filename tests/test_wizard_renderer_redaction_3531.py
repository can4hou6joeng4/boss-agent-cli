"""Issue #3531：向导 TTY 错误与下一步指引必须先脱敏再渲染。

平台错误文本和 action 提供的恢复命令会出现在终端、截图和日志里；``wt2`` /
``__zp_stoken__`` 这类 Cookie 以及 ``--token SECRET`` 形式的命令参数都不能
原样透出。这里同时守住既有的 Rich markup 字面量转义。
"""

from __future__ import annotations

import io
import json

import pytest
from rich.console import Console

from boss_agent_cli import display, output
from boss_agent_cli.wizard import renderer


@pytest.fixture
def rendered(monkeypatch: pytest.MonkeyPatch) -> io.StringIO:
	stream = io.StringIO()
	console = Console(file=stream, force_terminal=False, width=200, color_system=None)
	monkeypatch.setattr(display, "console", console)
	return stream


def test_render_error_redacts_message_credentials(rendered: io.StringIO) -> None:
	renderer.render_error(
		code="UNKNOWN",
		message="平台返回 wt2=WT2_SECRET，__zp_stoken__=ZP_SECRET，请重试",
	)

	output = rendered.getvalue()
	assert "WT2_SECRET" not in output
	assert "ZP_SECRET" not in output
	assert "平台返回" in output
	assert "请重试" in output


def test_render_error_redacts_recovery_action_credentials(rendered: io.StringIO) -> None:
	renderer.render_error(
		code="UNKNOWN",
		message="请求失败，请重试",
		recovery_action="请执行 boss login --token TOKEN_SECRET 后重试",
		prefer_recovery_action=True,
	)

	output = rendered.getvalue()
	assert "TOKEN_SECRET" not in output
	assert "boss login --token" in output
	assert "后重试" in output


def test_render_error_keeps_markup_literal(rendered: io.StringIO) -> None:
	renderer.render_error(code="UNKNOWN", message="平台返回 [bold]加粗[/bold] 内容")

	output = rendered.getvalue()
	assert "[bold]加粗[/bold]" in output


def test_waiting_panel_redacts_operator_actions_and_next_action(rendered: io.StringIO) -> None:
	renderer.render_run(
		{
			"status": "waiting_input",
			"role": "candidate",
			"goal": "crawl_start",
			"last_result": {
				"operator_actions": [
					"运行 boss login --token OP_SECRET 并扫码",
					"把 wt2=WT2_SECRET 填进去",
				],
				"next_action": "boss crawl resume c1 --token NEXT_SECRET",
				"data": {"status": "running"},
			},
		}
	)

	output = rendered.getvalue()
	assert "OP_SECRET" not in output
	assert "WT2_SECRET" not in output
	assert "NEXT_SECRET" not in output
	assert "运行 boss login --token" in output
	assert "并扫码" in output


def test_crawl_summary_redacts_operator_actions_and_next_action(rendered: io.StringIO) -> None:
	renderer.render_run(
		{
			"status": "completed",
			"role": "candidate",
			"goal": "crawl_status",
			"last_result": {
				"data": {"status": "risk_stopped", "jobs_seen": 3},
				"operator_actions": ["执行 boss login --token CRAWL_SECRET 后继续"],
				"next_action": "boss crawl resume c1 --token NEXT_CRAWL_SECRET",
			},
		}
	)

	output = rendered.getvalue()
	assert "CRAWL_SECRET" not in output
	assert "NEXT_CRAWL_SECRET" not in output
	assert "执行 boss login --token" in output
	assert "后继续" in output


def test_static_recovery_placeholder_is_not_redacted(rendered: io.StringIO) -> None:
	renderer.render_error(code="AI_NOT_CONFIGURED")

	assert "--api-key <key>" in rendered.getvalue()


def test_redact_sensitive_text_handles_space_separated_cli_arguments() -> None:
	text = (
		"boss login --token TOKEN_SECRET --api-key API_SECRET "
		"--password PASSWORD_SECRET --session-id SESSION_SECRET --cookie COOKIE_SECRET"
	)
	redacted = output.redact_sensitive_text(text)

	for secret in ("TOKEN_SECRET", "API_SECRET", "PASSWORD_SECRET", "SESSION_SECRET", "COOKIE_SECRET"):
		assert secret not in redacted
	assert redacted.count("[REDACTED]") == 5
	assert "--token " in redacted
	assert "--api-key " in redacted


def test_redact_sensitive_text_keeps_cli_argument_placeholders() -> None:
	assert output.redact_sensitive_text("boss login --api-key <key>") == "boss login --api-key <key>"
	assert output.redact_sensitive_text("boss login --token <token>") == "boss login --token <token>"


def test_json_envelope_redacts_cli_arguments_in_message_and_recovery() -> None:
	payload = json.loads(
		output.envelope_error(
			"login",
			code="NETWORK_ERROR",
			message="执行 boss login --token MESSAGE_SECRET 失败",
			recovery_action="请重试 boss login --api-key RECOVERY_SECRET",
		)
	)

	assert "MESSAGE_SECRET" not in json.dumps(payload, ensure_ascii=False)
	assert "RECOVERY_SECRET" not in json.dumps(payload, ensure_ascii=False)
	assert "[REDACTED]" in payload["error"]["message"]
	assert "[REDACTED]" in payload["error"]["recovery_action"]


def test_render_run_fallback_redacts_result_summary_and_path(rendered: io.StringIO) -> None:
	renderer.render_run(
		{
			"status": "completed",
			"role": "candidate",
			"goal": "jobs_detail",
			"last_result": {
				"data": {
					"result": "执行 boss login --token RESULT_SECRET 后返回",
					"summary": "摘要 token=SUMMARY_SECRET",
					"path": "/tmp/--api-key PATH_SECRET/report.json",
				}
			},
		}
	)

	rendered_text = rendered.getvalue()
	for secret in ("RESULT_SECRET", "SUMMARY_SECRET", "PATH_SECRET"):
		assert secret not in rendered_text
	assert "执行 boss login --token" in rendered_text
	assert "[REDACTED]" in rendered_text


def test_digest_summary_is_redacted(rendered: io.StringIO) -> None:
	renderer.render_run(
		{
			"status": "completed",
			"role": "candidate",
			"goal": "digest",
			"last_result": {"data": {"summary": "日报 digest token=DIGEST_SECRET"}},
		}
	)

	rendered_text = rendered.getvalue()
	assert "DIGEST_SECRET" not in rendered_text
	assert "[REDACTED]" in rendered_text


def test_ai_result_and_resume_are_redacted(rendered: io.StringIO) -> None:
	renderer.render_run(
		{
			"status": "completed",
			"role": "candidate",
			"goal": "ai_assist",
			"last_result": {
				"data": {
					"result": "建议：执行 boss login --api-key AI_SECRET",
					"resume": "resume?token=RESUME_SECRET",
				}
			},
		}
	)

	rendered_text = rendered.getvalue()
	assert "AI_SECRET" not in rendered_text
	assert "RESUME_SECRET" not in rendered_text
	assert "[REDACTED]" in rendered_text


def test_crawl_summary_error_is_redacted(rendered: io.StringIO) -> None:
	renderer.render_run(
		{
			"status": "completed",
			"role": "candidate",
			"goal": "crawl_status",
			"last_result": {
				"data": {
					"status": "risk_stopped",
					"error": "继续采集需要 boss crawl resume c1 --token CRAWL_ERROR_SECRET",
				}
			},
		}
	)

	rendered_text = rendered.getvalue()
	assert "CRAWL_ERROR_SECRET" not in rendered_text
	assert "[REDACTED]" in rendered_text
