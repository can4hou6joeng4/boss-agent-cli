"""Tests for display.py — TTY detection, renderers, auth error decorator."""

import io
import json
import re
import shlex
import sys
from pathlib import Path
from unittest.mock import patch, MagicMock
from urllib.parse import urlparse

import pytest
from rich.console import Console

from boss_agent_cli.api.browser_urls import is_zhipin_url
from boss_agent_cli.display import (
	boss_command_for_ctx,
	is_json_mode,
	json_forced,
	handle_output,
	handle_error_output,
	handle_auth_errors,
	handle_platform_error_output,
	login_action_for_ctx,
	risk_error_message,
	shell_argument,
)
from boss_agent_cli.services.browser_runtime import BrowserStartupError, patchright_install_command


_HTTP_URL = re.compile(r"https?://[^\s<>\"']+")


def _has_official_zhipin_url(text: str) -> bool:
	"""操作提示里的官网地址按 hostname 判断，不用子串包含。

	``"www.zhipin.com" in text`` 会把 ``www.zhipin.com.evil.example`` 或查询参数里的
	同名片段也算进去。这里只接受抽出来的 URL，再交给 ``is_zhipin_url``。
	"""
	for raw in _HTTP_URL.findall(text):
		url = raw.rstrip("，。；、,.)]")
		host = urlparse(url).hostname
		if host and is_zhipin_url(url):
			return True
	return False


def _capture_display_console(monkeypatch, *, width: int = 100):
	stream = io.StringIO()
	console = Console(file=stream, force_terminal=False, width=width)
	monkeypatch.setattr("boss_agent_cli.display.console", console)
	return stream


class TestIsJsonMode:
	def test_force_json_flag(self):
		ctx = MagicMock()
		ctx.obj = {"json_output": True}
		assert is_json_mode(ctx) is True

	def test_piped_stdout(self):
		ctx = MagicMock()
		ctx.obj = {"json_output": False}
		with patch.object(sys, "stdout") as mock_out:
			mock_out.isatty.return_value = False
			assert is_json_mode(ctx) is True

	def test_tty_no_flag(self):
		ctx = MagicMock()
		ctx.obj = {"json_output": False}
		with patch.object(sys, "stdout") as mock_out:
			mock_out.isatty.return_value = True
			assert is_json_mode(ctx) is False

	def test_none_ctx(self):
		# When ctx is None, should check stdout
		with patch.object(sys, "stdout") as mock_out:
			mock_out.isatty.return_value = False
			assert is_json_mode(None) is True


class TestJsonForced:
	"""`--json` 与「stdout 被管道接走」必须区分：前者是硬契约，后者是人工重定向。"""

	def test_explicit_flag(self):
		ctx = MagicMock()
		ctx.obj = {"json_output": True}
		assert json_forced(ctx) is True

	def test_piped_stdout_alone_does_not_count(self):
		ctx = MagicMock()
		ctx.obj = {"json_output": False}
		with patch.object(sys, "stdout") as mock_out:
			mock_out.isatty.return_value = False
			assert json_forced(ctx) is False

	def test_none_ctx(self):
		assert json_forced(None) is False


class TestHandleOutput:
	def test_json_mode_emits_json(self):
		ctx = MagicMock()
		ctx.obj = {"json_output": True}
		with patch("boss_agent_cli.display.emit_success") as mock_emit:
			handle_output(ctx, "test", {"key": "val"})
			mock_emit.assert_called_once_with("test", {"key": "val"}, pagination=None, hints=None)

	def test_tty_mode_calls_render(self):
		ctx = MagicMock()
		ctx.obj = {"json_output": False}
		render_fn = MagicMock()
		with patch.object(sys, "stdout") as mock_out:
			mock_out.isatty.return_value = True
			handle_output(ctx, "test", {"key": "val"}, render=render_fn)
			render_fn.assert_called_once_with({"key": "val"})


class TestHandleErrorOutput:
	def test_json_mode_emits_error(self):
		ctx = MagicMock()
		ctx.obj = {"json_output": True}
		with patch("boss_agent_cli.output.emit_error") as mock_emit:
			handle_error_output(ctx, "test", code="ERR", message="bad")
			mock_emit.assert_called_once()

	def test_tty_mode_redacts_credentials_like_json_mode(self):
		"""TTY 分支原先直接打印 message，异常文本里的凭据会明文出现在终端（Issue #880）。"""
		import boss_agent_cli.display as display_module

		ctx = MagicMock()
		ctx.obj = {"json_output": False}
		buffer = io.StringIO()
		safe_console = Console(file=buffer, width=200, color_system=None)
		with patch.object(sys.stdout, "isatty", return_value=True), patch.object(
			display_module, "console", safe_console
		):
			with pytest.raises(SystemExit):
				handle_error_output(
					ctx,
					"test",
					code="NETWORK_ERROR",
					message="token=DEMO leaked",
					recovery_action="检查 cookie=DEMO 后重试",
				)
		output = buffer.getvalue()
		assert "DEMO" not in output
		assert "[REDACTED]" in output


class TestHandleAuthErrors:
	def test_browser_source_unavailable_uses_policy_error_contract(self):
		from boss_agent_cli.api.browser_source import BrowserSourceUnavailable, POLICIES

		ctx = MagicMock()
		ctx.obj = {"json_output": True}

		@handle_auth_errors("chat")
		def impl(ctx):
			raise BrowserSourceUnavailable(POLICIES["existing-browser"], ("cdp",))

		with patch("boss_agent_cli.display.handle_error_output") as mock_err:
			impl(ctx)

		kwargs = mock_err.call_args.kwargs
		assert kwargs["code"] == "BROWSER_SESSION_NOT_FOUND"
		assert kwargs["recovery_action"] == "boss doctor"
		assert kwargs["hints"]["next_actions"] == ["boss doctor"]
		assert kwargs["hints"]["operator_actions"] == list(
			POLICIES["existing-browser"].operator_actions
		)

	def test_browser_source_unavailable_carries_data_dir_and_platform(self, tmp_path):
		"""自定义 --data-dir 下策略里的 doctor / status --live 必须指向同一目录（Issue #980）。

		裸 ``boss doctor`` 诊断的是默认目录的登录态与风险锁，照抄的 Agent 拿到的是
		另一份本地状态。
		"""
		from boss_agent_cli.api.browser_source import BrowserSourceUnavailable, POLICIES

		ctx = MagicMock()
		ctx.obj = {"json_output": True, "data_dir": tmp_path, "platform": "zhipin"}

		@handle_auth_errors("chat")
		def impl(ctx):
			raise BrowserSourceUnavailable(POLICIES["existing-browser"], ("cdp",))

		with patch("boss_agent_cli.display.handle_error_output") as mock_err:
			impl(ctx)

		kwargs = mock_err.call_args.kwargs
		doctor = f"boss --data-dir {shell_argument(str(tmp_path.resolve()))} doctor"
		assert kwargs["recovery_action"] == doctor
		assert kwargs["hints"]["next_actions"] == [doctor]

	def test_httpx_only_policy_commands_are_rewritten_per_data_dir(self, tmp_path):
		"""策略表文案里的 clean --risk-lock / login --cdp 也属于本地状态命令（Issue #980）。"""
		from boss_agent_cli.api.browser_source import BrowserSourceUnavailable, POLICIES

		ctx = MagicMock()
		ctx.obj = {"json_output": True, "data_dir": tmp_path, "platform": "zhipin"}

		@handle_auth_errors("chat")
		def impl(ctx):
			raise BrowserSourceUnavailable(POLICIES["httpx-only"], ("httpx",))

		with patch("boss_agent_cli.display.handle_error_output") as mock_err:
			impl(ctx)

		kwargs = mock_err.call_args.kwargs
		prefix = f"boss --data-dir {shell_argument(str(tmp_path.resolve()))}"
		assert kwargs["hints"]["next_actions"] == [f"{prefix} status --live"]
		recovery = kwargs["hints"]["operator_actions"][-1]
		assert f"{prefix} clean --risk-lock" in recovery
		assert f"{prefix} login --cdp" in recovery
		assert " boss clean --risk-lock" not in recovery

	def test_browser_source_unsupported_uses_not_supported_contract(self):
		"""BrowserSourceUnsupported → NOT_SUPPORTED：recoverable / recovery_action 来自真源契约，
		不被硬编码覆盖；针对来源的建议放进 hints.operator_actions。"""
		from boss_agent_cli.api.browser_source import BrowserSourceUnsupported

		ctx = MagicMock()
		ctx.obj = {"json_output": True}

		@handle_auth_errors("search")
		def impl(ctx):
			raise BrowserSourceUnsupported("otherplat", "stored-cookie")

		with patch("boss_agent_cli.display.handle_error_output") as mock_err:
			impl(ctx)

		kwargs = mock_err.call_args.kwargs
		assert kwargs["code"] == "NOT_SUPPORTED"
		# 与 SCHEMA_DATA["error_codes"]["NOT_SUPPORTED"] 真源一致
		assert kwargs["recoverable"] is True
		assert kwargs["recovery_action"] == "切换平台或调整命令参数后重试"
		assert kwargs["hints"]["operator_actions"] == [
			"该平台没有浏览器通道，改用默认 --browser-source auto 或切换到 zhipin",
		]

	def test_browser_navigation_error_uses_nav_timeout_contract(self):
		from boss_agent_cli.api.browser_client import BrowserNavigationError

		ctx = MagicMock()
		ctx.obj = {"json_output": True}
		error = BrowserNavigationError(
			"https://www.zhipin.com/",
			attempts=2,
			timeout_ms=15000,
			channel="headless",
			cause=TimeoutError("Page.goto: Timeout 15000ms exceeded"),
		)

		@handle_auth_errors("search")
		def impl(ctx):
			raise error

		with patch("boss_agent_cli.display.handle_error_output") as mock_err:
			impl(ctx)

		kwargs = mock_err.call_args.kwargs
		assert kwargs["code"] == "BROWSER_NAV_TIMEOUT"
		assert kwargs["recoverable"] is True
		assert "boss login" in kwargs["recovery_action"]
		assert "Page.goto" not in kwargs["message"]
		assert kwargs["details"]["channel"] == "headless"
		assert kwargs["details"]["attempts"] == 2
		assert "boss doctor" in kwargs["hints"]["next_actions"]
		assert any(_has_official_zhipin_url(action) for action in kwargs["hints"]["operator_actions"])

	def test_official_zhipin_url_check_rejects_lookalike_hosts(self):
		assert _has_official_zhipin_url("打开 https://www.zhipin.com/ 再请求")
		assert not _has_official_zhipin_url("打开 https://www.zhipin.com.evil.example/ 再请求")
		assert not _has_official_zhipin_url("打开 https://evil.example/?next=https://www.zhipin.com/")
		assert not _has_official_zhipin_url("文本里出现 www.zhipin.com 但不是 URL")

	def test_auth_required(self):
		from boss_agent_cli.auth.manager import AuthRequired
		ctx = MagicMock()
		ctx.obj = {"json_output": True}

		@handle_auth_errors("search")
		def impl(ctx):
			raise AuthRequired()

		with patch("boss_agent_cli.display.handle_error_output") as mock_err:
			impl(ctx)
			mock_err.assert_called_once()
			call_kwargs = mock_err.call_args
			assert call_kwargs[1]["code"] == "AUTH_REQUIRED"
			assert call_kwargs[1]["recovery_action"] == "boss login"

	def test_token_refresh_failed(self):
		from boss_agent_cli.auth.manager import TokenRefreshFailed
		ctx = MagicMock()
		ctx.obj = {"json_output": True}

		@handle_auth_errors("status")
		def impl(ctx):
			raise TokenRefreshFailed()

		with patch("boss_agent_cli.display.handle_error_output") as mock_err:
			impl(ctx)
			mock_err.assert_called_once()
			call_kwargs = mock_err.call_args
			assert call_kwargs[1]["code"] == "TOKEN_REFRESH_FAILED"
			assert call_kwargs[1]["recovery_action"] == "boss login"

	def test_environment_risk_error_is_terminal(self):
		"""EnvironmentRiskError 必须输出 ENVIRONMENT_RISK 终止信封，不得转回 TOKEN_REFRESH_FAILED。"""
		from boss_agent_cli.api.client import EnvironmentRiskError
		ctx = MagicMock()
		ctx.obj = {"json_output": True}

		@handle_auth_errors("search")
		def impl(ctx):
			raise EnvironmentRiskError("BOSS 直聘访问环境风控 (code 37): 环境存在异常。", is_cdp=True)

		with patch("boss_agent_cli.display.handle_error_output") as mock_err:
			impl(ctx)
			mock_err.assert_called_once()
			call_kwargs = mock_err.call_args
			assert call_kwargs[1]["code"] == "ENVIRONMENT_RISK"
			assert call_kwargs[1]["recoverable"] is False
			assert "降低访问频率" in call_kwargs[1]["recovery_action"]

	def test_auth_required_uses_platform_specific_login_action(self):
		from boss_agent_cli.auth.manager import AuthRequired
		ctx = MagicMock()
		ctx.obj = {"json_output": True, "platform": "otherplat"}

		@handle_auth_errors("search")
		def impl(ctx):
			raise AuthRequired()

		with patch("boss_agent_cli.display.handle_error_output") as mock_err:
			impl(ctx)
			mock_err.assert_called_once()
			call_kwargs = mock_err.call_args
			assert call_kwargs[1]["recovery_action"] == "boss --platform otherplat login"

	def test_generic_exception(self):
		ctx = MagicMock()
		ctx.obj = {"json_output": True}

		@handle_auth_errors("me")
		def impl(ctx):
			raise ValueError("oops")

		with patch("boss_agent_cli.display.handle_error_output") as mock_err:
			impl(ctx)
			mock_err.assert_called_once()
			call_kwargs = mock_err.call_args
			assert call_kwargs[1]["code"] == "NETWORK_ERROR"

	def test_success_passthrough(self):
		ctx = MagicMock()
		ctx.obj = {"json_output": True}

		@handle_auth_errors("cities")
		def impl(ctx):
			return "ok"

		result = impl(ctx)
		assert result == "ok"


# ── handle_output 的 fallback 分支（TTY 但无 render） ──────────


class TestHandleOutputFallback:
	def test_tty_mode_without_render_emits_json(self):
		ctx = MagicMock()
		ctx.obj = {"json_output": False}
		with patch.object(sys, "stdout") as mock_out, \
			patch("boss_agent_cli.display.emit_success") as mock_emit:
			mock_out.isatty.return_value = True
			handle_output(ctx, "test", {"key": "val"})
			mock_emit.assert_called_once()


class TestLoginActionForCtx:
	def test_default_platform_uses_plain_boss_command(self):
		ctx = MagicMock()
		ctx.obj = {}
		assert boss_command_for_ctx(ctx, "status") == "boss status"

	def test_non_default_platform_uses_platform_specific_boss_command(self):
		ctx = MagicMock()
		ctx.obj = {"platform": "otherplat"}
		assert boss_command_for_ctx(ctx, "status") == "boss --platform otherplat status"

	def test_role_and_data_dir_are_kept_before_subcommand(self, tmp_path):
		"""agent 等不在 hr 组下的招聘者命令必须在全局选项区保留角色。"""
		ctx = MagicMock()
		ctx.obj = {"data_dir": tmp_path, "platform": "zhipin"}
		assert boss_command_for_ctx(ctx, "agent stats", include_data_dir=True, role="recruiter") == (
			f"boss --data-dir {tmp_path.resolve()} --role recruiter agent stats"
		)

	def test_default_platform_uses_plain_login(self):
		ctx = MagicMock()
		ctx.obj = {}
		assert login_action_for_ctx(ctx) == "boss login"

	def test_non_default_platform_uses_platform_specific_login(self):
		ctx = MagicMock()
		ctx.obj = {"platform": "otherplat"}
		assert login_action_for_ctx(ctx) == "boss --platform otherplat login"

# ── handle_error_output TTY 分支 ─────────────────────────────


class TestHandleErrorOutputTTY:
	def test_tty_mode_raises_system_exit(self):
		import pytest
		ctx = MagicMock()
		ctx.obj = {"json_output": False}
		with patch.object(sys, "stdout") as mock_out:
			mock_out.isatty.return_value = True
			with pytest.raises(SystemExit):
				handle_error_output(
					ctx, "test", code="ERR", message="bad",
					recovery_action="try fix",
				)

	def test_tty_mode_without_recovery(self):
		import pytest
		ctx = MagicMock()
		ctx.obj = {"json_output": False}
		with patch.object(sys, "stdout") as mock_out:
			mock_out.isatty.return_value = True
			with pytest.raises(SystemExit):
				handle_error_output(ctx, "test", code="ERR", message="bad")

	def test_tty_mode_recovery_falls_back_to_registry(self, monkeypatch):
		"""只传 code / message 时 TTY 也要展示登记表里的恢复指引。"""
		import pytest
		from boss_agent_cli.schema.error_codes import ERROR_CODES

		ctx = MagicMock()
		ctx.obj = {"json_output": False}
		stream = _capture_display_console(monkeypatch)
		with patch.object(sys, "stdout") as mock_out:
			mock_out.isatty.return_value = True
			with pytest.raises(SystemExit):
				handle_error_output(ctx, "test", code="NETWORK_ERROR", message="请求失败")

		assert ERROR_CODES["NETWORK_ERROR"]["recovery_action"] in stream.getvalue()

	@pytest.mark.parametrize("path", ["/tmp/jobs [x] team", "/tmp/jobs [/bold] team"])
	def test_tty_mode_recovery_renders_bracket_paths_literally(self, monkeypatch, path):
		"""恢复命令里的目录按字面显示：Rich 标签不能吞路径，未配对闭合标签也不能抛错。"""
		ctx = MagicMock()
		ctx.obj = {"json_output": False}
		stream = _capture_display_console(monkeypatch)
		with patch.object(sys, "stdout") as mock_out:
			mock_out.isatty.return_value = True
			with pytest.raises(SystemExit):
				handle_error_output(
					ctx,
					"show",
					code="INVALID_PARAM",
					message="当前数据目录没有缓存的搜索结果",
					recovery_action=f"先执行 boss --data-dir '{path}' search <关键词> 建立结果缓存",
				)

		output = stream.getvalue()
		assert path in output
		assert "recovery:" in output


# ── handle_auth_errors AccountRiskError 分支 ─────────────────


class TestHandleAuthErrorsAccountRisk:
	def test_account_risk_non_cdp_stops_automation(self):
		from boss_agent_cli.api.client import AccountRiskError
		ctx = MagicMock()
		ctx.obj = {"json_output": True}

		@handle_auth_errors("search")
		def impl(ctx):
			raise AccountRiskError("风控", is_cdp=False)

		with patch("boss_agent_cli.display.handle_error_output") as mock_err:
			impl(ctx)
			mock_err.assert_called_once()
			kwargs = mock_err.call_args[1]
			assert kwargs["code"] == "ACCOUNT_RISK"
			assert kwargs["recoverable"] is False
			assert "停止自动化访问" in kwargs["recovery_action"]

	def test_account_risk_cdp_mode_suggests_contact_support(self):
		from boss_agent_cli.api.client import AccountRiskError
		ctx = MagicMock()
		ctx.obj = {"json_output": True}

		@handle_auth_errors("search")
		def impl(ctx):
			raise AccountRiskError("风控", is_cdp=True)

		with patch("boss_agent_cli.display.handle_error_output") as mock_err:
			impl(ctx)
			kwargs = mock_err.call_args[1]
			assert kwargs["recoverable"] is False
			assert "客服" in kwargs["recovery_action"]

	def test_account_risk_message_uses_registry_text(self):
		"""风控信封不透传平台响应文本，只给错误码登记表里的稳定文案。"""
		from boss_agent_cli.api.client import AccountRiskError

		ctx = MagicMock()
		ctx.obj = {"json_output": True}

		@handle_auth_errors("search")
		def impl(ctx):
			raise AccountRiskError("fixture-platform-response-token", is_cdp=True)

		with patch("boss_agent_cli.display.handle_error_output") as mock_err:
			impl(ctx)
			kwargs = mock_err.call_args[1]
			assert kwargs["message"] == risk_error_message("ACCOUNT_RISK")
			assert "fixture-platform-response-token" not in kwargs["message"]


# ── handle_platform_error_output 风控分支 ─────────────────────


class TestHandlePlatformErrorOutput:
	def test_risk_code_message_uses_registry_text(self):
		"""响应字典形态的风控码同样不透传平台响应原文。"""
		ctx = MagicMock()
		ctx.obj = {"json_output": True}
		platform = MagicMock()
		platform.parse_error.return_value = ("ACCOUNT_RISK", "fixture-platform-response-token")

		with patch("boss_agent_cli.display.handle_error_output") as mock_err:
			handle_platform_error_output(
				ctx, "search", platform, {"code": 36}, fallback_message="搜索失败"
			)
			kwargs = mock_err.call_args[1]
			assert kwargs["code"] == "ACCOUNT_RISK"
			assert kwargs["message"] == risk_error_message("ACCOUNT_RISK")
			assert "fixture-platform-response-token" not in kwargs["message"]

	def test_non_risk_code_keeps_platform_message(self):
		ctx = MagicMock()
		ctx.obj = {"json_output": True}
		platform = MagicMock()
		platform.parse_error.return_value = ("RATE_LIMITED", "请求过于频繁")

		with patch("boss_agent_cli.display.handle_error_output") as mock_err:
			handle_platform_error_output(
				ctx, "search", platform, {"code": 9}, fallback_message="搜索失败"
			)
			kwargs = mock_err.call_args[1]
			assert kwargs["message"] == "请求过于频繁"

	def test_unknown_code_uses_registered_recovery_action(self):
		"""未识别的平台错误也要给出登记表里的恢复指引，不能是 null。"""
		from boss_agent_cli.schema.error_codes import ERROR_CODES

		ctx = MagicMock()
		ctx.obj = {"json_output": True}
		platform = MagicMock()
		platform.parse_error.return_value = ("UNKNOWN", "服务开小差了")

		with patch("boss_agent_cli.display.handle_error_output") as mock_err:
			# 用写命令验证 UNKNOWN 契约；只读命令按 NETWORK_ERROR 处理（Issue #1519）。
			handle_platform_error_output(
				ctx, "apply", platform, {"code": 999}, fallback_message="投递失败"
			)
			kwargs = mock_err.call_args[1]
		assert kwargs["code"] == "UNKNOWN"
		assert kwargs["recoverable"] is False
		assert kwargs["recovery_action"] == ERROR_CODES["UNKNOWN"]["recovery_action"]


# ── 各 renderer 冒烟测试（调用不抛异常即可覆盖） ────────────


class TestRenderers:
	def test_render_job_table_empty(self, monkeypatch):
		from boss_agent_cli.display import render_job_table
		stream = _capture_display_console(monkeypatch)

		render_job_table([], title="jobs")

		assert "no results" in stream.getvalue()

	def test_render_job_table_with_items(self, monkeypatch):
		from boss_agent_cli.display import render_job_table
		stream = _capture_display_console(monkeypatch)

		render_job_table(
			[
				{"title": "Go", "company": "X", "salary": "20K", "experience": "3-5年", "education": "本科", "city": "北京"},
				{"jobName": "Python", "brandName": "Y", "salaryDesc": "30K", "jobExperience": "5-10年", "jobDegree": "硕士", "cityName": "上海"},
			],
			title="jobs",
			page=1,
			hint_next="next hint",
			show_command="boss show <#>",
		)

		output = stream.getvalue()
		assert "jobs (2 results)" in output
		# 第二行走的是 jobName/brandName/salaryDesc 这套平台原始键的回退分支
		assert "Go" in output and "Python" in output
		assert "20K" in output and "30K" in output
		assert "boss show" in output
		assert "next hint" in output

	def test_render_job_table_shows_internship_type(self, monkeypatch):
		from boss_agent_cli.display import render_job_table
		stream = _capture_display_console(monkeypatch)

		render_job_table(
			[{
				"title": "产品实习生",
				"company": "测试公司",
				"salary": "150元/天",
				"employment_type": "实习",
				"experience": "在校/应届",
				"education": "本科",
				"city": "杭州",
				"district": "滨江区",
			}],
			title="jobs",
		)

		output = stream.getvalue()
		assert "实习" in output

	def test_render_job_detail_minimal(self, monkeypatch):
		from boss_agent_cli.display import render_job_detail
		stream = _capture_display_console(monkeypatch)

		render_job_detail({"title": "Go", "salary": "20K"})

		output = stream.getvalue()
		assert "job detail" in output
		assert "Go" in output
		assert "20K" in output
		# 缺失字段回退成 "-"，而不是抛错或渲染出 None
		assert "None" not in output

	def test_render_job_detail_without_ids_omits_next_hint(self, monkeypatch):
		from boss_agent_cli.display import render_job_detail
		stream = _capture_display_console(monkeypatch)

		render_job_detail({"title": "Go", "salary": "20K"})

		assert "next:" not in stream.getvalue()

	def test_render_job_detail_exposes_available_greet_action(self, monkeypatch):
		"""有 security_id + job_id 时给出可执行的 CLI 下一步。"""
		from boss_agent_cli.display import render_job_detail
		stream = _capture_display_console(monkeypatch)

		render_job_detail({"title": "Go", "salary": "20K", "security_id": "sec1", "job_id": "job1"})

		output = stream.getvalue()
		assert "next:" in output
		assert "boss greet <security_id> <job_id>" in output

	def test_render_job_detail_shows_index_snapshot_provenance(self, monkeypatch):
		"""编号属于索引快照：详情下方要能看出它来自哪次搜索、保存时间。"""
		from boss_agent_cli.display import render_job_detail
		stream = _capture_display_console(monkeypatch)

		render_job_detail({
			"title": "Go", "salary": "20K", "index": 3,
			"index_snapshot": {"source": "search:Golang", "page": 2, "count": 30, "saved_at": 1700000000.0},
		})

		output = stream.getvalue()
		assert "#3" in output
		assert "第 2 页" in output
		assert "search:Golang" in output
		assert "共 30 条" in output

	def test_render_job_detail_omits_snapshot_line_without_metadata(self, monkeypatch):
		"""detail 命令不带快照元信息时不应渲染空的溯源行。"""
		from boss_agent_cli.display import render_job_detail
		stream = _capture_display_console(monkeypatch)

		render_job_detail({"title": "Go", "salary": "20K"})

		assert "保存于" not in stream.getvalue()

	def test_render_job_detail_truncates_long_description_at_500_chars(self, monkeypatch):
		from boss_agent_cli.display import render_job_detail
		stream = _capture_display_console(monkeypatch)

		# 用 z 作填充符：面板里其余文案（job detail / exp / edu / skills / company /
		# boss / description）都不含小写 z，所以计数就等于描述被保留的长度。
		render_job_detail({
			"title": "Go", "salary": "20K",
			"company": "X", "boss_name": "Z", "boss_title": "HR",
			"skills": ["Go", "Kafka"],
			"description": "z" * 800,
			"security_id": "sec1", "job_id": "job1",
		})

		output = stream.getvalue()
		assert output.count("z") == 500, "描述应被截断到 500 字符"
		# 截断不再是裸 "..."：写明省略了多少字、去哪里看全文（Issue #2768）。
		assert "已省略 300 字" in output
		assert "--json" in output
		assert "description:" in output

	def test_render_status_logged_in(self, monkeypatch):
		from boss_agent_cli.display import render_status
		stream = _capture_display_console(monkeypatch)

		render_status({"logged_in": True, "user_name": "张三"})

		output = stream.getvalue()
		assert "logged in" in output
		assert "张三" in output
		assert "not logged in" not in output

	def test_render_status_not_logged_in(self, monkeypatch):
		from boss_agent_cli.display import render_status
		stream = _capture_display_console(monkeypatch)

		render_status({"logged_in": False})

		output = stream.getvalue()
		assert "not logged in" in output
		assert "boss login" in output

	def test_render_status_not_logged_in_with_custom_login_action(self, monkeypatch):
		from boss_agent_cli.display import render_status
		stream = _capture_display_console(monkeypatch)

		render_status({"logged_in": False}, login_action="boss --platform otherplat login")

		output = stream.getvalue()
		assert "not logged in" in output
		assert "boss --platform otherplat login" in output

	def test_render_status_risk_lock_uses_custom_clean_action(self, monkeypatch):
		from boss_agent_cli.display import render_status
		stream = _capture_display_console(monkeypatch, width=400)

		render_status(
			{
				"logged_in": True,
				"user_name": "张三",
				"cdp_risk_lock": {
					"locked": True,
					"locked_at": "2026-11-15 10:00:00",
					"reason": "ENVIRONMENT_RISK",
				},
			},
			clean_action="boss --data-dir '/tmp/custom state' clean --risk-lock",
		)

		output = stream.getvalue()
		assert "风控锁定中" in output
		assert "boss --data-dir '/tmp/custom state' clean --risk-lock" in output
		assert "执行 boss clean --risk-lock" not in output

	def test_render_simple_list_empty(self, monkeypatch):
		from boss_agent_cli.display import render_simple_list
		stream = _capture_display_console(monkeypatch)

		render_simple_list([], title="items", columns=[("name", "name", "cyan")])

		assert "no items" in stream.getvalue()

	def test_render_simple_list_with_items(self, monkeypatch):
		from boss_agent_cli.display import render_simple_list
		stream = _capture_display_console(monkeypatch)

		render_simple_list(
			[{"name": "A", "stage": "s1"}, {"name": "B", "stage": "s2"}],
			title="items",
			columns=[("Name", "name", "cyan"), ("Stage", "stage", "green")],
		)

		output = stream.getvalue()
		assert "items (2)" in output
		assert "Name" in output and "Stage" in output
		assert "s1" in output and "s2" in output

	def test_render_simple_list_falls_back_for_missing_keys(self, monkeypatch):
		from boss_agent_cli.display import render_simple_list
		stream = _capture_display_console(monkeypatch)

		render_simple_list(
			[{"name": "A"}],
			title="items",
			columns=[("Name", "name", "cyan"), ("Stage", "stage", "green")],
		)

		output = stream.getvalue()
		assert "-" in output
		assert "None" not in output, "缺字段应渲染为 -，不能把 None 显示给用户"

	def test_render_message_panel(self, monkeypatch):
		from boss_agent_cli.display import render_message_panel
		stream = _capture_display_console(monkeypatch)

		render_message_panel({"a": 1, "b": "x"}, title="result")

		output = stream.getvalue()
		assert "result" in output
		assert "a:" in output and "b:" in output
		assert "1" in output and "x" in output

	def test_render_batch_operation_summary_dry_run_with_candidates(self, monkeypatch):
		from boss_agent_cli.display import render_batch_operation_summary
		stream = _capture_display_console(monkeypatch)

		render_batch_operation_summary({
			"dry_run": True,
			"candidates": [{"title": "Go", "company": "X", "salary": "20K", "experience": "3年", "education": "本科", "city": "北京"}],
		})

		output = stream.getvalue()
		assert "dry run" in output
		assert "1 candidates" in output
		assert "Go" in output
		assert "success:" not in output, "dry run 不得出现执行结果计数"

	def test_render_batch_operation_summary_dry_run_empty(self, monkeypatch):
		from boss_agent_cli.display import render_batch_operation_summary
		stream = _capture_display_console(monkeypatch)

		render_batch_operation_summary({"dry_run": True, "candidates": []})

		output = stream.getvalue()
		assert "dry run" in output
		assert "0 candidates" in output

	def test_render_batch_operation_summary_success(self, monkeypatch):
		from boss_agent_cli.display import render_batch_operation_summary
		stream = _capture_display_console(monkeypatch)

		render_batch_operation_summary({
			"dry_run": False,
			"greeted": [{"title": "Go", "company": "X"}],
			"failed": [{"title": "Python", "company": "Y"}],
			"stopped_reason": "rate limited",
		})

		output = stream.getvalue()
		assert "success: 1" in output
		assert "failed: 1" in output
		assert "rate limited" in output

	def test_render_batch_operation_summary_normalizes_cell_values(self, monkeypatch):
		"""None / 容器单元格走 cell_text 归一，不按 Python repr 显示（Issue #3628）。"""
		from boss_agent_cli.display import render_batch_operation_summary
		stream = _capture_display_console(monkeypatch)

		render_batch_operation_summary({
			"dry_run": False,
			"greeted": [{"title": None, "company": ["a", "b"]}],
			"failed": [],
			"stopped_reason": None,
		})

		output = stream.getvalue()
		assert "None" not in output, "值为 None 应渲染 -，不能把 None 显示给用户"
		assert "['a'" not in output and "[\'a" not in output, "容器值不得输出 Python repr"
		assert "a, b" in output, "纯标量列表用 ', ' 连接，与 render_simple_list 同口径"
		assert "-" in output
		assert "stopped:" not in output, "stopped_reason 为 None（键存在）不应渲染 stopped 行"

	def test_render_sectioned_record_mixed(self, monkeypatch):
		from boss_agent_cli.display import render_sectioned_record
		stream = _capture_display_console(monkeypatch)

		render_sectioned_record({
			"info": {"name": "张三", "phone": "13800000000", "tags": ["A", "B"], "meta": {"k": "v"}},
			"expect": {},
			"note": "一句话说明",
		})

		output = stream.getvalue()
		assert "info" in output and "张三" in output
		assert "empty" in output, "空 section 应显式渲染 empty 而不是留白"
		assert "一句话说明" in output, "非 dict 的 section 走裸行渲染"

	def test_render_sectioned_record_truncates_nested_values(self, monkeypatch):
		from boss_agent_cli.display import render_sectioned_record
		stream = _capture_display_console(monkeypatch)

		render_sectioned_record({"info": {"blob": ["z" * 400]}})

		# 嵌套 list/dict 有界展开：单段嵌套文本保留 200 字符，并提示完整内容在
		# --json 里，避免一条记录刷屏（Issue #2762 之前是 str() 后整体截到 200 字符）。
		output = stream.getvalue()
		assert output.count("z") == 200
		assert "--json" in output

	def test_render_string_grid_empty(self, monkeypatch):
		from boss_agent_cli.display import render_string_grid
		stream = _capture_display_console(monkeypatch)

		render_string_grid([], title="cities")

		assert "no cities" in stream.getvalue()

	def test_render_string_grid_with_items(self, monkeypatch):
		from boss_agent_cli.display import render_string_grid
		stream = _capture_display_console(monkeypatch)

		render_string_grid(["北京", "上海", "广州", "深圳", "杭州"], title="cities", columns=4)

		output = stream.getvalue()
		assert "cities (5)" in output
		for city in ("北京", "上海", "广州", "深圳", "杭州"):
			assert city in output, f"{city} 应出现在网格里"

	def test_render_export_summary_with_path(self, monkeypatch):
		from boss_agent_cli.display import render_export_summary
		stream = _capture_display_console(monkeypatch)

		render_export_summary({"path": "/tmp/x.csv", "count": 20, "format": "csv"})

		output = stream.getvalue()
		assert "exported 20 jobs" in output
		assert "/tmp/x.csv" in output
		assert "csv" in output

	def test_render_export_summary_without_path(self, monkeypatch):
		from boss_agent_cli.display import render_export_summary
		stream = _capture_display_console(monkeypatch)

		render_export_summary({"count": 5, "format": "json"})

		output = stream.getvalue()
		assert "exported 5 jobs" in output
		assert "json" in output
		assert " to " not in output, "无 path 时不应出现 'to <路径>' 片段"

	def test_render_export_summary_without_path_escapes_fmt(self, monkeypatch):
		"""无 path 分支的 fmt 与有 path 分支同口径转义（Issue #3629）。"""
		from boss_agent_cli.display import render_export_summary
		stream = _capture_display_console(monkeypatch)

		render_export_summary({"count": 5, "format": "[bold]X[/bold]"})

		output = stream.getvalue()
		assert "exported 5 jobs" in output
		assert "[bold]X[/bold]" in output, "含标签的 format 应按字面渲染，不被当样式吞掉"


# ── operator_actions 双受众渲染（TTY 分支）─────────────────


class TestRenderOperatorActions:
	"""render_operator_actions 只渲染面向真人的通道，且只走 stderr。"""

	def _tty_ctx(self):
		ctx = MagicMock()
		ctx.obj = {"json_output": False}
		return ctx

	def test_operator_actions_rendered_in_tty(self, monkeypatch):
		stream = _capture_display_console(monkeypatch)
		rendered = []
		with patch.object(sys, "stdout") as mock_out:
			mock_out.isatty.return_value = True
			handle_output(
				self._tty_ctx(),
				"wizard",
				{"ok": True},
				render=rendered.append,
				hints={"operator_actions": ["扫码登录后回到终端"]},
			)
		assert rendered == [{"ok": True}]
		assert "你需要" in stream.getvalue()
		assert "扫码登录后回到终端" in stream.getvalue()

	def test_next_actions_not_rendered_in_tty(self, monkeypatch):
		"""A4：next_actions 是纯 Agent 通道，TTY 下不渲染。"""
		stream = _capture_display_console(monkeypatch)
		with patch.object(sys, "stdout") as mock_out:
			mock_out.isatty.return_value = True
			handle_output(
				self._tty_ctx(),
				"search",
				{"items": []},
				render=lambda _data: None,
				hints={"next_actions": ["boss show 1", "boss shortlist add x y"]},
			)
		assert stream.getvalue() == ""

	def test_no_hints_produces_no_output(self, monkeypatch):
		"""A5：无 hints 的命令 TTY 输出零变化。"""
		stream = _capture_display_console(monkeypatch)
		with patch.object(sys, "stdout") as mock_out:
			mock_out.isatty.return_value = True
			handle_output(
				self._tty_ctx(), "search", {"items": []}, render=lambda _data: None
			)
		assert stream.getvalue() == ""

	def test_empty_operator_actions_produces_no_output(self, monkeypatch):
		stream = _capture_display_console(monkeypatch)
		with patch.object(sys, "stdout") as mock_out:
			mock_out.isatty.return_value = True
			for hints in ({}, {"operator_actions": []}, {"operator_actions": None}):
				handle_output(
					self._tty_ctx(),
					"search",
					{},
					render=lambda _data: None,
					hints=hints,
				)
		assert stream.getvalue() == ""

	def test_multiple_actions_align_continuation_lines(self, monkeypatch):
		stream = _capture_display_console(monkeypatch)
		with patch.object(sys, "stdout") as mock_out:
			mock_out.isatty.return_value = True
			handle_output(
				self._tty_ctx(),
				"wizard",
				{},
				render=lambda _data: None,
				hints={"operator_actions": ["第一步动作", "第二步动作"]},
			)
		output = stream.getvalue()
		assert "↓ 你需要：第一步动作" in output
		assert "第二步动作" in output
		assert output.count("你需要") == 1

	def test_json_mode_does_not_render(self, monkeypatch):
		"""JSON 模式走信封，不触发 Rich 渲染。"""
		stream = _capture_display_console(monkeypatch)
		ctx = MagicMock()
		ctx.obj = {"json_output": True}
		with patch("boss_agent_cli.display.emit_success") as mock_emit:
			handle_output(
				ctx,
				"wizard",
				{},
				render=lambda _data: None,
				hints={"operator_actions": ["扫码登录"]},
			)
			mock_emit.assert_called_once()
		assert stream.getvalue() == ""

	def test_error_output_renders_operator_actions_before_exit(self, monkeypatch):
		import pytest

		stream = _capture_display_console(monkeypatch)
		with patch.object(sys, "stdout") as mock_out:
			mock_out.isatty.return_value = True
			with pytest.raises(SystemExit):
				handle_error_output(
					self._tty_ctx(),
					"login",
					code="LOGIN_TIMEOUT",
					message="登录等待超时",
					recovery_action="boss login",
					hints={
						"next_actions": ["boss login --timeout 180"],
						"operator_actions": ["确认二维码已完成扫码"],
					},
				)
		output = stream.getvalue()
		assert "确认二维码已完成扫码" in output
		assert "boss login --timeout 180" not in output


# ── 真人链路：下一步提示与动作确认渲染 ──────────────────────────


class TestRenderNextSteps:
	def test_renders_each_action(self, monkeypatch):
		from boss_agent_cli.display import render_next_steps

		stream = _capture_display_console(monkeypatch)
		render_next_steps(["boss resume show x", "boss resume list"])
		out = stream.getvalue()

		assert "boss resume show x" in out
		assert "boss resume list" in out
		assert "下一步" in out

	def test_empty_actions_render_nothing(self, monkeypatch):
		from boss_agent_cli.display import render_next_steps

		stream = _capture_display_console(monkeypatch)
		render_next_steps([])

		assert stream.getvalue() == ""

	def test_none_renders_nothing(self, monkeypatch):
		from boss_agent_cli.display import render_next_steps

		stream = _capture_display_console(monkeypatch)
		render_next_steps(None)

		assert stream.getvalue() == ""

	@pytest.mark.parametrize("path", ["/tmp/jobs [bold] team", "/tmp/jobs [/bold] team"])
	def test_renders_commands_with_rich_tags_literally(self, monkeypatch, path):
		"""命令里的数据目录是原样文本：Rich 标签不能吞掉它或抛 MarkupError。"""
		from boss_agent_cli.display import render_next_steps

		stream = _capture_display_console(monkeypatch)
		render_next_steps([f"boss --data-dir {path} config list"])

		assert f"--data-dir {path} config list" in stream.getvalue()


class TestRenderActionResult:
	def test_shows_fields_and_next_steps(self, monkeypatch):
		from boss_agent_cli.display import render_action_result

		stream = _capture_display_console(monkeypatch)
		render_action_result(
			{"action": "init", "name": "我的简历", "template": "default"},
			title="resume",
			next_steps=["boss resume show 我的简历"],
		)
		out = stream.getvalue()

		assert "init" in out
		assert "我的简历" in out
		assert "boss resume show" in out
		assert "{" not in out, "不应回显 JSON"

	def test_works_without_next_steps(self, monkeypatch):
		from boss_agent_cli.display import render_action_result

		stream = _capture_display_console(monkeypatch)
		render_action_result({"action": "remove", "name": "x", "removed": True}, title="preset")
		out = stream.getvalue()

		assert "remove" in out
		assert "下一步" not in out


class TestRenderListWithSteps:
	def test_empty_list_still_gives_next_step(self, monkeypatch):
		"""空列表必须给出可执行的下一步，而不是只说 no xxx（AC4）。"""
		from boss_agent_cli.display import render_list_result

		stream = _capture_display_console(monkeypatch)
		render_list_result([], "resumes", [("name", "name", "cyan")], next_steps=["boss resume init"])
		out = stream.getvalue()

		assert "boss resume init" in out

	def test_non_empty_list_renders_rows(self, monkeypatch):
		from boss_agent_cli.display import render_list_result

		stream = _capture_display_console(monkeypatch)
		render_list_result(
			[{"name": "简历A"}, {"name": "简历B"}],
			"resumes",
			[("name", "name", "cyan")],
			next_steps=[],
		)
		out = stream.getvalue()

		assert "简历A" in out and "简历B" in out


class TestRenderAiResult:
	def test_renders_scalar_and_list_values(self, monkeypatch):
		from boss_agent_cli.display import render_ai_result

		stream = _capture_display_console(monkeypatch)
		render_ai_result(
			{"匹配度": "85分", "优势": ["Go 经验充足", "分布式背景"], "建议": {"简历": "补充量化指标"}},
			title="ai fit",
		)
		out = stream.getvalue()

		assert "85分" in out
		assert "Go 经验充足" in out
		assert "分布式背景" in out
		assert "补充量化指标" in out

	def test_does_not_truncate_long_text(self, monkeypatch):
		"""AI 长文本（润色后的简历等）不得被截断。"""
		from boss_agent_cli.display import render_ai_result

		unit = "补充项目量化指标。"
		long_text = "优化建议：" + unit * 40
		stream = _capture_display_console(monkeypatch)
		render_ai_result({"内容": long_text}, title="ai polish")
		# Panel 会给每行加 │ 边框并按宽度换行，比对前先去掉边框与空白
		out = stream.getvalue().replace("│", "").replace("\n", "").replace(" ", "")

		assert out.count(unit) == 40, f"长文本被截断，仅剩 {out.count(unit)} 段"

	def test_escapes_rich_markup_from_ai_output(self, monkeypatch):
		"""AI 输出里的方括号不得被当成 Rich 标记解析。"""
		from boss_agent_cli.display import render_ai_result

		stream = _capture_display_console(monkeypatch)
		render_ai_result({"建议": "把 [bold]重点[/bold] 写在前面"}, title="ai suggest")
		out = stream.getvalue()

		assert "[bold]" in out, "方括号应原样显示而不是被解析成样式"

	def test_renders_next_steps(self, monkeypatch):
		from boss_agent_cli.display import render_ai_result

		stream = _capture_display_console(monkeypatch)
		render_ai_result({"x": "y"}, title="ai", next_steps=["boss ai optimize <name>"])

		assert "boss ai optimize" in stream.getvalue()


class TestSearchProgress:
	def _progress(self, monkeypatch, **kw):
		from boss_agent_cli.display import SearchProgress

		stream = _capture_display_console(monkeypatch)
		return SearchProgress("搜索 Golang", max_pages=3, **kw), stream

	def test_duck_types_logger_interface(self, monkeypatch):
		progress, _ = self._progress(monkeypatch)
		for method in ("info", "debug", "warning", "error"):
			assert callable(getattr(progress, method))

	def test_counts_pages_and_matches(self, monkeypatch):
		progress, _ = self._progress(monkeypatch)
		progress.info("正在搜索第 1 页...")
		progress.info("  ✅ 字节跳动 - Golang 后端（详情匹配）")
		progress.info("  ✅ 腾讯 - 后端开发（标签匹配）")
		progress.info("  ❌ 某某科技 - Go 工程师")
		progress.info("  预筛排除: 前端开发 (岗位类型不符)")

		assert progress.pages == 1
		assert progress.matched == 2
		assert progress.excluded == 2

	def test_prints_matched_lines_but_not_excluded_spam(self, monkeypatch):
		progress, stream = self._progress(monkeypatch)
		progress.info("  ✅ 字节跳动 - Golang 后端（详情匹配）")
		progress.info("  ❌ 某某科技 - Go 工程师")
		out = stream.getvalue()

		assert "字节跳动" in out, "匹配结果应逐条可见"
		assert "某某科技" not in out, "逐条排除不应刷屏"

	def test_status_line_reports_counters(self, monkeypatch):
		progress, _ = self._progress(monkeypatch)
		progress.info("正在搜索第 1 页...")
		progress.info("  ✅ A - B（详情匹配）")

		status = progress.status_text()
		assert "1/3" in status
		assert "匹配 1" in status

	def test_thread_safe_counting(self, monkeypatch):
		import threading

		progress, _ = self._progress(monkeypatch)

		def worker():
			for _ in range(50):
				progress.info("  ✅ A - B（详情匹配）")

		threads = [threading.Thread(target=worker) for _ in range(4)]
		for t in threads:
			t.start()
		for t in threads:
			t.join()

		assert progress.matched == 200

	def test_debug_is_not_rendered(self, monkeypatch):
		progress, stream = self._progress(monkeypatch)
		progress.debug("搜索命中缓存")

		assert stream.getvalue() == ""

	def test_waiting_renders_one_shot_throttle_hint(self, monkeypatch):
		progress, stream = self._progress(monkeypatch)

		progress.waiting(4.0)

		lines = stream.getvalue().strip().splitlines()
		assert len(lines) == 1, "节流提示应一次性渲染，不做倒计时刷屏"
		assert "4" in lines[0]

	def test_warning_and_error_redact_credentials(self, monkeypatch):
		"""TTY 进度与 Logger._log 同口径脱敏：stderr / 截图里不出现凭据原值（Issue #3626）。"""
		progress, stream = self._progress(monkeypatch)

		progress.warning("请求失败 token=abc123")
		progress.error("异常 stoken=FIXTURE_VALUE")
		out = stream.getvalue()

		assert "[REDACTED]" in out
		assert "abc123" not in out, "warning 消息里的 token 原值不得进 TTY"
		assert "FIXTURE_VALUE" not in out, "error 消息里的凭据原值不得进 TTY"

	def test_info_match_line_redacts_credentials(self, monkeypatch):
		"""✅ 匹配行由平台数据拼装，公司 / 职位名带凭据形态时同样脱敏（Issue #3626）。"""
		progress, stream = self._progress(monkeypatch)

		progress.info("  ✅ 字节 - token=FIXTURE-TOKEN-VALUE.sig.payload")
		out = stream.getvalue()

		assert "[REDACTED]" in out
		assert "FIXTURE-TOKEN-VALUE" not in out, "凭据原值不得进 TTY 进度"
		assert "sig.payload" not in out
		assert progress.matched == 1, "脱敏不影响匹配计数"

	def test_info_match_line_keeps_leading_marks_in_content(self, monkeypatch):
		"""只剥掉一个进度前缀 ✅，正文自带的前导 ✅ 不得被 lstrip 字符集误删。"""
		progress, stream = self._progress(monkeypatch)

		progress.info("  ✅ ✅✅ 内容")
		out = stream.getvalue()

		assert "✅✅ 内容" in out
		assert progress.matched == 1


def test_search_pipeline_progress_markers_contract():
	"""契约锁定：SearchProgress 依赖管线里的这些标记来分类进度消息。

	改动 search_filters.py 的进度文案会让 TTY 进度静默退化，
	因此在这里显式锁定——格式变了就让这条测试大声失败。
	"""
	from pathlib import Path

	source = Path(__file__).resolve().parents[1] / "src/boss_agent_cli/search_filters.py"
	content = source.read_text(encoding="utf-8")

	assert '"正在搜索第 {current_page} 页..."' in content.replace("f\"", "\"")
	assert "✅ {company} - {title}（详情匹配）" in content
	assert "❌ {company} - {title}" in content
	assert "预筛排除:" in content


def test_shell_argument_quotes_only_when_needed():
	"""提示里的用户输入只在会被 shell 解释时加引号，正常中文名不加。"""
	assert shell_argument("我的简历") == "我的简历"
	assert shell_argument("qwen3:14b") == "qwen3:14b"
	assert shell_argument("我的 简历") == "'我的 简历'"
	assert shell_argument("it's mind") == "'it'\\''s mind'"


def test_shell_argument_quotes_shell_metacharacters():
	"""落单的单引号会让提示变成非法 shell，通配符 / 变量 / 开头的 ~ 会被展开。

	`boss resume show its'fine` 在终端里直接报「引号未闭合」——提示本身就是坏的；
	`boss preset remove *` 则会被 glob 展开成当前目录下的文件名。
	"""
	assert shell_argument("its'fine") == "'its'\\''fine'"
	assert shell_argument("全天*") == "'全天*'"
	assert shell_argument("$HOME") == "'$HOME'"
	assert shell_argument("~") == "'~'"
	assert shell_argument("a~b") == "a~b"
	for value in ("its'fine", "全天*", "$HOME", "~", "a;b", "x|y"):
		assert shlex.split(shell_argument(value)) == [value]


# ── 浏览器内核缺失：不能报成可重试的 NETWORK_ERROR ──────────────────────
# patchright 升级后仍需对应修订版的 Chromium；找不到可执行文件时
# `sync_playwright().start()` / `chromium.launch()` 抛 Playwright 原生错误。
# 装饰器此前把它兜成 NETWORK_ERROR +「重试」，可重试永远不会成功，
# Agent 会拿同一条命令反复打平台。登录链路早已把这条错误识别为
# BROWSER_KERNEL_MISSING，命令层也必须用同一份契约。

_KERNEL_MISSING_MESSAGES = [
	"BrowserType.launch: Executable doesn't exist at "
	"/Users/u/Library/Caches/ms-playwright/chromium_headless_shell-1248/"
	"chrome-headless-shell-mac-arm64/chrome-headless-shell",
	"Looks like Playwright was just installed or updated. "
	"Please run the following command to download new browsers:\n\n    playwright install",
]


@pytest.mark.parametrize("message", _KERNEL_MISSING_MESSAGES)
def test_browser_kernel_missing_uses_install_contract(message):
	"""命令层捕获到内核缺失时必须给 BROWSER_KERNEL_MISSING + 安装指引。"""
	ctx = MagicMock()
	ctx.obj = {"json_output": True}

	@handle_auth_errors("search")
	def impl(ctx):
		raise RuntimeError(message)

	with patch("boss_agent_cli.display.handle_error_output") as mock_err:
		impl(ctx)

	kwargs = mock_err.call_args.kwargs
	install = patchright_install_command()
	assert kwargs["code"] == "BROWSER_KERNEL_MISSING"
	assert kwargs["recoverable"] is True
	# 安装命令必须带运行本 CLI 的解释器：`uv tool install` 后裸 patchright 不在 PATH
	# 上，照抄会 command not found（Issue #1060）。
	assert kwargs["recovery_action"] == install
	assert sys.executable in install
	assert "-m patchright install chromium" in install
	assert install in kwargs["hints"]["next_actions"]
	assert not any("重试" == action for action in kwargs["hints"]["next_actions"])


def test_browser_kernel_missing_hint_points_at_doctor_and_does_not_suggest_retry(tmp_path):
	ctx = MagicMock()
	ctx.obj = {"json_output": True, "data_dir": tmp_path, "platform": "zhipin"}

	@handle_auth_errors("detail")
	def impl(ctx):
		raise RuntimeError("Executable doesn't exist at /nonexistent/chrome-headless-shell")

	with patch("boss_agent_cli.display.handle_error_output") as mock_err:
		impl(ctx)

	kwargs = mock_err.call_args.kwargs
	actions = kwargs["hints"]["next_actions"]
	assert actions[0] == patchright_install_command()
	assert any("doctor" in action for action in actions)
	assert kwargs["hints"]["operator_actions"]


def test_unrelated_runtime_error_still_falls_back_to_network_error():
	"""只有内核缺失这一种确定性失败改判；其余运行时错误保持原兜底。"""
	ctx = MagicMock()
	ctx.obj = {"json_output": True}

	@handle_auth_errors("search")
	def impl(ctx):
		raise RuntimeError("upstream gateway returned 502")

	with patch("boss_agent_cli.display.handle_error_output") as mock_err:
		impl(ctx)

	kwargs = mock_err.call_args.kwargs
	assert kwargs["code"] == "NETWORK_ERROR"
	assert kwargs["recoverable"] is True
	assert kwargs["recovery_action"] == "重试"


def test_browser_start_failed_json_envelope(capsys, tmp_path):
	"""本地浏览器启动失败（非内核缺失）必须输出不可重试的七键错误信封。"""
	ctx = MagicMock()
	ctx.obj = {"json_output": True, "data_dir": tmp_path, "platform": "zhipin", "role": "candidate"}

	@handle_auth_errors("search")
	def impl(ctx):
		raise BrowserStartupError(
			RuntimeError(
				"error while loading shared libraries: libnss3.so: cannot open shared object file "
				"wt2=secret-cookie-value"
			)
		)

	with pytest.raises(SystemExit) as captured:
		impl(ctx)
	assert captured.value.code == 1

	raw = capsys.readouterr().out
	envelope = json.loads(raw)
	assert set(envelope) == {
		"ok",
		"schema_version",
		"command",
		"data",
		"pagination",
		"error",
		"hints",
	}
	assert envelope["ok"] is False
	assert isinstance(envelope["command"], str)
	error = envelope["error"]
	assert error["code"] == "BROWSER_START_FAILED"
	assert error["recoverable"] is False
	assert error["recovery_action"] != "重试"
	assert "boss" in error["recovery_action"]
	assert "doctor" in error["recovery_action"]
	assert "不要自动重试" in error["recovery_action"]
	details = error["details"]
	assert details["origin"] == "local_startup"
	assert details["request_attempted"] is False
	assert details["request_sent"] is False
	assert details["response_received"] is False
	assert "libnss3.so" in details["cause"]
	assert "secret-cookie-value" not in raw
	assert "[REDACTED]" in details["cause"]
	next_actions = envelope["hints"]["next_actions"]
	assert any("doctor" in action for action in next_actions)
	assert envelope["hints"]["operator_actions"]


# ── 登记表恢复文案按运行上下文改写（Issue #1092）─────────────


class TestRegistryRecoveryCommands:
	def test_bare_commands_gain_the_run_data_dir(self, tmp_path):
		from boss_agent_cli.display import registry_recovery_for_ctx

		ctx = MagicMock()
		ctx.obj = {"platform": "zhipin", "data_dir": tmp_path / "custom state"}
		text = registry_recovery_for_ctx(ctx, "boss resume list")
		assert text == f"boss --data-dir '{tmp_path.resolve()}/custom state' resume list"

	def test_longer_command_wins_over_its_prefix(self, tmp_path):
		"""``boss hr chat`` 是 ``boss hr chatmsg`` 的前缀，替换顺序不能切坏命令。"""
		from boss_agent_cli.display import registry_recovery_for_ctx

		ctx = MagicMock()
		ctx.obj = {"platform": "zhipin", "data_dir": tmp_path}
		text = registry_recovery_for_ctx(ctx, "先用 boss hr chatmsg <friend_id> 核实")
		assert "hr chatmsg <friend_id>" in text
		assert "hr chat msg <friend_id>" not in text
		assert f"boss --data-dir {tmp_path.resolve()} hr chatmsg" in text

		text = registry_recovery_for_ctx(ctx, "先用 boss hr chat --job-id <id> 核对会话")
		assert f"boss --data-dir {tmp_path.resolve()} hr chat --job-id <id>" in text

	def test_multiple_commands_in_one_sentence(self, tmp_path):
		from boss_agent_cli.display import registry_recovery_for_ctx

		ctx = MagicMock()
		ctx.obj = {"platform": "zhipin", "data_dir": tmp_path}
		text = registry_recovery_for_ctx(
			ctx, "该职位已投递过：用 boss me --section deliver 查看投递记录，或用 boss chat 跟进"
		)
		prefix = f"boss --data-dir {tmp_path.resolve()}"
		assert f"{prefix} me --section deliver" in text
		assert f"{prefix} chat" in text

	def test_platform_prefix_is_kept(self, tmp_path):
		from boss_agent_cli.display import registry_recovery_for_ctx

		ctx = MagicMock()
		ctx.obj = {"platform": "otherplat", "data_dir": tmp_path}
		text = registry_recovery_for_ctx(ctx, "boss doctor")
		assert text == f"boss --platform otherplat --data-dir {tmp_path.resolve()} doctor"

	def test_without_context_the_example_stays_generic(self):
		from boss_agent_cli.display import registry_recovery_for_ctx

		assert registry_recovery_for_ctx(None, "boss doctor") == "boss doctor"

	def test_every_registered_recovery_command_can_be_rewritten(self):
		"""登记表里出现的每条 ``boss …`` 都必须有改写条目（Issue #1092）。

		漏登记会让真人与 Agent 照抄一条指向默认数据目录的命令。
		"""
		from boss_agent_cli.display import _REGISTRY_COMMANDS
		from boss_agent_cli.schema.error_codes import ERROR_CODES

		bare = re.compile(r"boss [a-z][a-z0-9-]*")
		missing: dict[str, list[str]] = {}
		for code, spec in ERROR_CODES.items():
			text = str(spec.get("recovery_action") or "")
			for literal in sorted(_REGISTRY_COMMANDS, key=len, reverse=True):
				text = text.replace(literal, "")
			uncovered = sorted(set(bare.findall(text)))
			if uncovered:
				missing[code] = uncovered
		assert missing == {}, f"这些命令没有改写条目：{missing}"

	def test_tty_envelope_rewrites_registry_recovery(self, monkeypatch, tmp_path):
		ctx = MagicMock()
		ctx.obj = {"json_output": False, "platform": "zhipin", "data_dir": tmp_path}
		stream = _capture_display_console(monkeypatch, width=400)
		with patch.object(sys, "stdout") as mock_out:
			mock_out.isatty.return_value = True
			with pytest.raises(SystemExit):
				handle_error_output(ctx, "resume show", code="RESUME_NOT_FOUND", message="简历不存在")

		output = stream.getvalue()
		assert f"boss --data-dir {tmp_path.resolve()} resume list" in output
		assert "recovery: boss resume list" not in output

	def test_json_envelope_rewrites_registry_recovery(self, monkeypatch, tmp_path):
		ctx = MagicMock()
		ctx.obj = {"json_output": True, "platform": "zhipin", "data_dir": tmp_path}
		captured = {}
		monkeypatch.setattr("boss_agent_cli.output.emit_error", lambda *args, **kwargs: captured.update(kwargs))
		handle_error_output(ctx, "crawl", code="CRAWL_RUN_NOT_FOUND", message="未找到任务")

		action = captured["recovery_action"]
		prefix = f"boss --data-dir {tmp_path.resolve()}"
		assert f"{prefix} crawl start" in action
		assert f"{prefix} crawl status" in action

	def test_explicit_caller_contract_is_not_rewritten(self, monkeypatch):
		"""调用方自己算好的恢复文案（可能带别的状态）不能被再次改写。"""
		ctx = MagicMock()
		ctx.obj = {"json_output": True, "platform": "zhipin", "data_dir": Path("/tmp/custom state")}
		captured = {}
		monkeypatch.setattr("boss_agent_cli.output.emit_error", lambda *args, **kwargs: captured.update(kwargs))
		handle_error_output(
			ctx,
			"fixture",
			code="RESUME_NOT_FOUND",
			message="fixture",
			recovery_action="在官方页面核对后再决定下一步",
		)

		assert captured["recovery_action"] == "在官方页面核对后再决定下一步"

	def test_error_message_rewrites_embedded_bare_commands(self, monkeypatch, tmp_path):
		"""``error.message`` 里的裸命令同样要指向本次运行的数据目录（Issue #1097）。

		采集层与招聘者层在 ``api/`` / ``crawler/`` 构造文案时没有 ctx，只能在
		信封出口改写。
		"""
		ctx = MagicMock()
		ctx.obj = {"json_output": True, "platform": "zhipin", "data_dir": tmp_path}
		captured = {}
		monkeypatch.setattr("boss_agent_cli.output.emit_error", lambda *args, **kwargs: captured.update(kwargs))
		handle_error_output(
			ctx,
			"crawl",
			code="ACCOUNT_RISK",
			message="采集浏览器当前未登录，已停止；由用户执行 boss clean --risk-lock 再显式恢复。",
		)

		message = captured["message"]
		assert f"boss --data-dir {tmp_path.resolve()} clean --risk-lock" in message
		assert "boss clean --risk-lock" not in message

	def test_error_message_without_commands_is_unchanged(self, monkeypatch):
		ctx = MagicMock()
		ctx.obj = {"json_output": True, "platform": "zhipin", "data_dir": Path("/tmp/plain")}
		captured = {}
		monkeypatch.setattr("boss_agent_cli.output.emit_error", lambda *args, **kwargs: captured.update(kwargs))
		handle_error_output(ctx, "fixture", code="INVALID_PARAM", message="缺少必填参数 query")

		assert captured["message"] == "缺少必填参数 query"


# ── open_file_command：按平台生成「打开文件」命令（Issue #1441） ──


def test_open_file_command_uses_open_on_macos(monkeypatch):
	from boss_agent_cli.display import open_file_command

	monkeypatch.setattr(sys, "platform", "darwin")
	assert open_file_command("/tmp/report.html") == "open /tmp/report.html"


def test_open_file_command_uses_start_on_windows(monkeypatch):
	from boss_agent_cli.display import open_file_command

	monkeypatch.setattr(sys, "platform", "win32")
	assert open_file_command("C:/out/report.html") == 'cmd /c start "" "C:/out/report.html"'


def test_open_file_command_uses_xdg_open_on_linux(monkeypatch):
	from boss_agent_cli.display import open_file_command

	monkeypatch.setattr(sys, "platform", "linux")
	assert open_file_command("/tmp/report.html") == "xdg-open /tmp/report.html"


def test_open_file_command_quotes_paths_with_spaces(monkeypatch):
	from boss_agent_cli.display import open_file_command

	monkeypatch.setattr(sys, "platform", "linux")
	assert open_file_command("/tmp/my report.html") == "xdg-open '/tmp/my report.html'"


@pytest.mark.parametrize(
	"platform, prefix",
	[("darwin", "open"), ("linux", "xdg-open")],
)
def test_open_file_command_prefixes_leading_dash(monkeypatch, platform, prefix):
	"""前导连字符的相对路径不能让打开文件命令把它当选项（Issue #1767）。"""
	from boss_agent_cli.display import open_file_command

	monkeypatch.setattr(sys, "platform", platform)
	assert open_file_command("-report.md") == f"{prefix} ./-report.md"
	assert open_file_command("-my report.html") == f"{prefix} './-my report.html'"
