"""写端点响应体内嵌 5xx 的重放语义（Issue #3446）。

平台在 HTTP 200 的信封里回传 ``{"code": 500}`` / ``{"status": 502}`` 时，
``classify_platform_error`` 只能把它归为 ``NETWORK_ERROR``，登记表随之给出
``recoverable=true`` + 「重试」。但服务端已经收到请求，无法证明动作没有生效：
写命令按这个文案重试就是重放。

向导 ``_classify_action_error`` 自 #2316 起就有「写 + NETWORK_ERROR →
ACTION_UNCONFIRMED」规则，CLI 的 ``handle_platform_error_output`` 一直缺这条，
于是同一个端点在不同入口给出相反判定。本文件钉住 CLI 侧修复：

- 写响应内嵌 5xx → ``ACTION_UNCONFIRMED`` / ``recoverable=false`` /
  ``details.replay_safe=false``，恢复文案不再出现「重试」；
- 写前只读预检（friend_detail / friend_list / 搜索）失败仍是可重试的只读错误；
- 客户端留下严格 ``request_sent=False`` 证据时不升级；
- MCP ``--exchange`` 扫描不再把选项取值 / 位置参数误读成写开关。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from click.testing import CliRunner

from boss_agent_cli import mcp_server
from boss_agent_cli.main import cli

RESUME_MODULE = "boss_agent_cli.commands.recruiter.resume"
REPLY_MODULE = "boss_agent_cli.commands.recruiter.reply"
REQUEST_RESUME_MODULE = "boss_agent_cli.commands.recruiter.request_resume"
JOBS_MODULE = "boss_agent_cli.commands.recruiter.jobs"
EXCHANGE_MODULE = "boss_agent_cli.commands.exchange"
MARK_MODULE = "boss_agent_cli.commands.mark"
ACCEPT_RESUME_MODULE = "boss_agent_cli.commands.recruiter.accept_resume"
RECOMMENDATIONS_MODULE = "boss_agent_cli.commands.recruiter.recommendations"

_EMBEDDED_5XX = {"code": 500, "message": "服务暂时不可用"}
_EMBEDDED_5XX_STATUS = {"status": 502, "message": "网关错误"}


def _platform(mock_cls: Any) -> Any:
	instance = mock_cls.return_value
	instance.__enter__ = lambda self: self
	instance.__exit__ = lambda self, *a: None
	instance.is_success.return_value = False
	instance.parse_error.return_value = ("NETWORK_ERROR", "服务暂时不可用")
	return instance


def _invoke(tmp_path: Path, *args: str, role: str = "recruiter") -> Any:
	return CliRunner().invoke(
		cli, ["--data-dir", str(tmp_path), "--json", "--role", role, *args]
	)


def _payload(result: Any) -> dict[str, Any]:
	return json.loads(result.stdout)


def _assert_unconfirmed(payload: dict[str, Any], *, command: str) -> dict[str, Any]:
	error = payload["error"]
	assert error["code"] == "ACTION_UNCONFIRMED", error
	assert error["recoverable"] is False
	assert error["details"]["outcome_unknown"] is True
	assert error["details"]["replay_safe"] is False
	# 恢复文案不能再让 Agent 直接重试：出现「重试」时必须是「不要 / 勿…重试」的否定形式。
	remaining = error["recovery_action"]
	for negated in ("不要自动重试", "不要直接重试", "勿直接重试", "不要重试", "勿重试"):
		remaining = remaining.replace(negated, "")
	assert "重试" not in remaining, error["recovery_action"]
	assert error["recovery_action"]
	assert payload["command"] == command
	return error


# ── 写响应内嵌 5xx：CLI 各写命令 ──────────────────────────────


def test_hr_resume_view_embedded_5xx_is_unconfirmed(tmp_path: Path) -> None:
	with (
		patch(RESUME_MODULE + ".AuthManager"),
		patch(RESUME_MODULE + ".get_recruiter_platform_instance") as mock_platform,
	):
		instance = _platform(mock_platform)
		instance.view_geek.return_value = dict(_EMBEDDED_5XX)
		result = _invoke(
			tmp_path, "hr", "resume", "geek-1", "--job-id", "job-1", "--security-id", "sec-1"
		)

	assert result.exit_code == 1, result.output
	payload = _payload(result)
	error = _assert_unconfirmed(payload, command="hr.resume.show")
	assert "查看额度" in error["recovery_action"]
	assert any("hr applications" in action for action in payload["hints"]["next_actions"])
	instance.view_geek.assert_called_once_with("geek-1", "job-1", security_id="sec-1")
	instance.exchange_request_by_friend.assert_not_called()
	instance.is_success.assert_called_once_with(dict(_EMBEDDED_5XX))
	instance.parse_error.assert_called_once_with(dict(_EMBEDDED_5XX))


def test_hr_resume_exchange_embedded_5xx_is_unconfirmed(tmp_path: Path) -> None:
	with (
		patch(RESUME_MODULE + ".AuthManager"),
		patch(RESUME_MODULE + ".get_recruiter_platform_instance") as mock_platform,
	):
		instance = _platform(mock_platform)
		instance.exchange_request_by_friend.return_value = dict(_EMBEDDED_5XX)
		result = _invoke(tmp_path, "hr", "resume", "--exchange", "--friend-id", "42")

	assert result.exit_code == 1, result.output
	payload = _payload(result)
	_assert_unconfirmed(payload, command="hr.resume.exchange")
	# 共享出口用占位符给出核对命令（与 accept-resume 同一约定）。
	assert any("hr chatmsg" in action for action in payload["hints"]["next_actions"])
	instance.exchange_request_by_friend.assert_called_once_with(42, exchange_type=1)
	instance.view_geek.assert_not_called()
	instance.is_success.assert_called_once_with(dict(_EMBEDDED_5XX))
	instance.parse_error.assert_called_once_with(dict(_EMBEDDED_5XX))


def test_hr_reply_embedded_5xx_is_unconfirmed(tmp_path: Path) -> None:
	with (
		patch(REPLY_MODULE + ".AuthManager"),
		patch(REPLY_MODULE + ".get_recruiter_platform_instance") as mock_platform,
	):
		instance = _platform(mock_platform)
		instance.send_message_by_friend.return_value = dict(_EMBEDDED_5XX_STATUS)
		result = _invoke(tmp_path, "hr", "reply", "123", "hello")

	assert result.exit_code == 1, result.output
	payload = _payload(result)
	_assert_unconfirmed(payload, command="hr.reply")
	assert any("hr chatmsg" in action for action in payload["hints"]["next_actions"])


def test_hr_request_resume_embedded_5xx_is_unconfirmed(tmp_path: Path) -> None:
	with (
		patch(REQUEST_RESUME_MODULE + ".AuthManager"),
		patch(REQUEST_RESUME_MODULE + ".get_recruiter_platform_instance") as mock_platform,
	):
		instance = _platform(mock_platform)
		instance.exchange_request_by_friend.return_value = dict(_EMBEDDED_5XX)
		result = _invoke(tmp_path, "hr", "request-resume", "55")

	assert result.exit_code == 1, result.output
	_assert_unconfirmed(_payload(result), command="hr.request-resume")


@pytest.mark.parametrize(
	("action", "method", "command"),
	[
		("offline", "job_offline", "hr.jobs.offline"),
		("online", "job_online", "hr.jobs.online"),
	],
)
def test_hr_jobs_lifecycle_embedded_5xx_is_unconfirmed(
	tmp_path: Path, action: str, method: str, command: str
) -> None:
	with (
		patch(JOBS_MODULE + ".AuthManager"),
		patch(JOBS_MODULE + ".get_recruiter_platform_instance") as mock_platform,
	):
		instance = _platform(mock_platform)
		getattr(instance, method).return_value = dict(_EMBEDDED_5XX)
		result = _invoke(tmp_path, "hr", "jobs", action, "job-enc-1")

	assert result.exit_code == 1, result.output
	payload = _payload(result)
	error = _assert_unconfirmed(payload, command=command)
	# 职位上下线没有会话可核对：next_actions 必须是职位列表，而不是 hr chatmsg。
	assert any("hr jobs list" in next_action for next_action in payload["hints"]["next_actions"])
	assert "hr chatmsg" not in error["recovery_action"]


def test_exchange_embedded_5xx_uses_candidate_side_unconfirmed(tmp_path: Path) -> None:
	friend = {"name": "候选人A", "securityId": "sec-001", "uid": "uid-001"}
	with (
		patch(EXCHANGE_MODULE + ".AuthManager"),
		patch(EXCHANGE_MODULE + ".get_platform_instance") as mock_platform,
		patch(EXCHANGE_MODULE + ".resolve_friend_or_emit", return_value=friend),
		patch(EXCHANGE_MODULE + ".current_friend_uid_or_emit", return_value="uid-001"),
		patch(EXCHANGE_MODULE + ".current_friend_security_id_or_emit", return_value="sec-001"),
	):
		instance = _platform(mock_platform)
		instance.exchange_contact.return_value = dict(_EMBEDDED_5XX)
		result = _invoke(tmp_path, "exchange", "sec-001", "--type", "phone", role="candidate")

	assert result.exit_code == 1, result.output
	error = _assert_unconfirmed(_payload(result), command="exchange")
	assert "hr chatmsg" not in error["recovery_action"]


def test_mark_embedded_5xx_uses_candidate_side_unconfirmed(tmp_path: Path) -> None:
	friend = {"uid": "1", "name": "候选人A", "securityId": "sec-001"}
	with (
		patch(MARK_MODULE + ".AuthManager"),
		patch(MARK_MODULE + ".get_platform_instance") as mock_platform,
		patch(MARK_MODULE + ".resolve_friend_or_emit", return_value=friend),
		patch(MARK_MODULE + ".current_friend_uid_or_emit", return_value="1"),
	):
		instance = _platform(mock_platform)
		instance.friend_label.return_value = dict(_EMBEDDED_5XX)
		result = _invoke(tmp_path, "mark", "sec-001", "--label", "收藏", role="candidate")

	assert result.exit_code == 1, result.output
	error = _assert_unconfirmed(_payload(result), command="mark")
	assert "hr chatmsg" not in error["recovery_action"]


def _assert_resume_accept_result_unknown(payload: dict[str, Any]) -> dict[str, Any]:
	error = payload["error"]
	assert error["code"] == "RESUME_ACCEPT_RESULT_UNKNOWN", error
	assert error["recoverable"] is False
	assert error["details"]["outcome_unknown"] is True
	assert error["details"]["replay_safe"] is False
	assert error["details"]["accepted"] is None
	remaining = error["recovery_action"]
	for negated in ("不要自动重试", "不要直接重试", "勿直接重试", "不要重试", "勿重试"):
		remaining = remaining.replace(negated, "")
	assert "重试" not in remaining, error["recovery_action"]
	assert payload["command"] == "hr.accept-resume"
	return error


@pytest.mark.parametrize("response", [dict(_EMBEDDED_5XX), dict(_EMBEDDED_5XX_STATUS)])
def test_hr_accept_resume_embedded_5xx_is_result_unknown(tmp_path: Path, response: dict[str, Any]) -> None:
	"""同意附件简历的写端点内嵌 5xx：结果是「未知」，不是可重试的网络错误。

	#3446 修了同族写命令，唯一漏下 ``hr accept-resume``：它的信封曾出现
	``code=NETWORK_ERROR`` + ``recoverable=false`` + 「不要自动重试」且缺
	``replay_safe`` / ``outcome_unknown``——Agent 按错误码重试就是重放
	（Issue #3458）。
	"""
	with (
		patch(ACCEPT_RESUME_MODULE + ".AuthManager"),
		patch(ACCEPT_RESUME_MODULE + ".get_recruiter_platform_instance") as mock_platform,
	):
		instance = _platform(mock_platform)
		instance.accept_resume_by_friend.return_value = response
		result = _invoke(tmp_path, "hr", "accept-resume", "123", "--message-id", "456", "--yes")

	assert result.exit_code == 1, result.output
	_assert_resume_accept_result_unknown(_payload(result))


def test_hr_accept_resume_unrecognized_response_is_result_unknown(tmp_path: Path) -> None:
	with (
		patch(ACCEPT_RESUME_MODULE + ".AuthManager"),
		patch(ACCEPT_RESUME_MODULE + ".get_recruiter_platform_instance") as mock_platform,
	):
		instance = _platform(mock_platform)
		instance.parse_error.return_value = ("UNKNOWN", "未知失败")
		instance.accept_resume_by_friend.return_value = {"code": -1, "message": "未知失败"}
		result = _invoke(tmp_path, "hr", "accept-resume", "123", "--message-id", "456", "--yes")

	assert result.exit_code == 1, result.output
	_assert_resume_accept_result_unknown(_payload(result))


# ── 未发出证据：保持可重试 ────────────────────────────────


def test_hr_reply_not_sent_evidence_stays_retryable(tmp_path: Path) -> None:
	"""浏览器在写出前中断（request_sent=False）：写语义不能把可重试改成未知。"""
	response = {
		"code": -1,
		"message": "浏览器通道在请求发出前中断，平台侧未收到请求；可安全重试",
		"zpData": {},
		"__cli_error_code__": "NETWORK_ERROR",
		"__cli_error_details__": {"outcome": "not_sent", "request_sent": False, "replay_safe": True},
	}
	with (
		patch(REPLY_MODULE + ".AuthManager"),
		patch(REPLY_MODULE + ".get_recruiter_platform_instance") as mock_platform,
	):
		instance = _platform(mock_platform)
		instance.send_message_by_friend.return_value = response
		result = _invoke(tmp_path, "hr", "reply", "123", "hello")

	assert result.exit_code == 1, result.output
	error = _payload(result)["error"]
	assert error["code"] == "NETWORK_ERROR"
	assert error["recoverable"] is True
	assert error.get("details", {}).get("request_sent") is False


def test_hr_accept_resume_not_sent_evidence_stays_retryable(tmp_path: Path) -> None:
	"""浏览器在写出前中断（request_sent=False）：不能报成结果未知。"""
	response = {
		"code": -1,
		"message": "浏览器通道在请求发出前中断，平台侧未收到请求；可安全重试",
		"zpData": {},
		"__cli_error_code__": "NETWORK_ERROR",
		"__cli_error_details__": {"outcome": "not_sent", "request_sent": False, "replay_safe": True},
	}
	with (
		patch(ACCEPT_RESUME_MODULE + ".AuthManager"),
		patch(ACCEPT_RESUME_MODULE + ".get_recruiter_platform_instance") as mock_platform,
	):
		instance = _platform(mock_platform)
		instance.accept_resume_by_friend.return_value = response
		result = _invoke(tmp_path, "hr", "accept-resume", "123", "--message-id", "456", "--yes")

	assert result.exit_code == 1, result.output
	error = _payload(result)["error"]
	assert error["code"] == "NETWORK_ERROR"
	assert error["recoverable"] is True
	assert "outcome_unknown" not in (error.get("details") or {})


# ── 写前只读预检：按只读契约（可重试 / 不报结果未知）────────────


def test_hr_reply_precheck_failure_is_read_only(tmp_path: Path) -> None:
	"""friend_detail 前置读取失败：回复没有发出，5xx 仍按可重试的只读错误输出。"""
	response = {
		"code": 500,
		"message": "服务暂时不可用",
		"__cli_error_stage__": "precheck",
		"__cli_error_details__": {"action": "reply", "stage": "precheck"},
	}
	with (
		patch(REPLY_MODULE + ".AuthManager"),
		patch(REPLY_MODULE + ".get_recruiter_platform_instance") as mock_platform,
	):
		instance = _platform(mock_platform)
		instance.send_message_by_friend.return_value = response
		result = _invoke(tmp_path, "hr", "reply", "123", "hello")

	assert result.exit_code == 1, result.output
	error = _payload(result)["error"]
	assert error["code"] == "NETWORK_ERROR"
	assert error["recoverable"] is True
	assert "outcome_unknown" not in (error.get("details") or {})


def test_hr_request_resume_precheck_unknown_is_retryable(tmp_path: Path) -> None:
	"""写前读取返回未识别错误：按只读契约归一成可重试的 NETWORK_ERROR。"""
	response = {
		"code": -1,
		"message": "未知失败",
		"__cli_error_stage__": "precheck",
		"__cli_error_details__": {"action": "exchange", "stage": "precheck"},
	}
	with (
		patch(REQUEST_RESUME_MODULE + ".AuthManager"),
		patch(REQUEST_RESUME_MODULE + ".get_recruiter_platform_instance") as mock_platform,
	):
		instance = _platform(mock_platform)
		instance.parse_error.return_value = ("UNKNOWN", "未知失败")
		instance.exchange_request_by_friend.return_value = response
		result = _invoke(tmp_path, "hr", "request-resume", "55")

	assert result.exit_code == 1, result.output
	error = _payload(result)["error"]
	assert error["code"] == "NETWORK_ERROR"
	assert error["recoverable"] is True


def test_hr_resume_exchange_precheck_failure_is_read_only(tmp_path: Path) -> None:
	response = {
		"code": 500,
		"message": "服务暂时不可用",
		"__cli_error_stage__": "precheck",
		"__cli_error_details__": {"action": "exchange", "stage": "precheck"},
	}
	with (
		patch(RESUME_MODULE + ".AuthManager"),
		patch(RESUME_MODULE + ".get_recruiter_platform_instance") as mock_platform,
	):
		instance = _platform(mock_platform)
		instance.exchange_request_by_friend.return_value = response
		result = _invoke(tmp_path, "hr", "resume", "--exchange", "--friend-id", "42")

	assert result.exit_code == 1, result.output
	error = _payload(result)["error"]
	assert error["code"] == "NETWORK_ERROR"
	assert error["recoverable"] is True


def test_exchange_friend_list_precheck_5xx_is_retryable(tmp_path: Path) -> None:
	"""沟通列表（GET）失败是写前只读预检：内嵌 5xx 不能被升级成结果未知。"""
	with (
		patch(EXCHANGE_MODULE + ".AuthManager"),
		patch(EXCHANGE_MODULE + ".get_platform_instance") as mock_platform,
	):
		instance = _platform(mock_platform)
		instance.friend_list.return_value = dict(_EMBEDDED_5XX)
		result = _invoke(tmp_path, "exchange", "sec-001", "--type", "phone", role="candidate")

	assert result.exit_code == 1, result.output
	error = _payload(result)["error"]
	assert error["code"] == "NETWORK_ERROR"
	assert error["recoverable"] is True


# ── MCP：--exchange 取值 / 位置参数不得误判为交换分支 ────────────


@pytest.mark.parametrize(
	"argv",
	[
		("hr", "resume", "geek-1", "--job-id", "job-1", "--security-id", "s-1"),
		# security_id 的取值恰好是 --exchange：不是交换开关。
		("hr", "resume", "geek-1", "--job-id", "job-1", "--security-id", "--exchange"),
		# --security-id=--exchange 同样只是取值。
		("hr", "resume", "geek-1", "--job-id", "job-1", "--security-id=--exchange"),
		# `--` 之后的关键词位置参数恰好叫 --exchange：不是交换开关。
		("hr", "resume", "--friend-id", "42", "--", "--exchange"),
	],
)
def test_mcp_hr_resume_scan_treats_exchange_value_as_view(argv: tuple[str, ...]) -> None:
	assert mcp_server._hr_resume_requests_exchange(argv) is False
	message = mcp_server._write_interrupt_recovery(argv)
	assert "查看额度" in message
	assert "交换请求" not in message


@pytest.mark.parametrize(
	"argv",
	[
		("hr", "resume", "--exchange", "--friend-id", "42"),
		("hr", "resume", "geek-1", "--job-id", "job-1", "--exchange"),
	],
)
def test_mcp_hr_resume_scan_detects_real_exchange_flag(argv: tuple[str, ...]) -> None:
	assert mcp_server._hr_resume_requests_exchange(argv) is True
	assert "交换请求" in mcp_server._write_interrupt_recovery(argv)


def test_mcp_estimated_requests_ignores_exchange_as_option_value() -> None:
	view = ("hr", "resume", "geek-1", "--job-id", "job-1", "--security-id", "--exchange")
	assert mcp_server._estimated_requests(view) is None
	exchange = ("hr", "resume", "--exchange", "--friend-id", "42")
	assert mcp_server._estimated_requests(exchange) == mcp_server._HR_CHAT_ACTION_REQUESTS


# ── hr greet：内嵌 5xx 结果未知，未发出保持可重试（Issue #3460）──


_GREET_ARGS = (
	"hr",
	"greet",
	"--geek-id",
	"g",
	"--job-id",
	"j",
	"--expect-id",
	"e",
	"--lid",
	"l",
	"--security-id",
	"s",
	"--message",
	"你好",
)


_NOT_SENT_GREET_RESPONSE = {
	"code": -1,
	"message": "浏览器通道在请求发出前中断，平台侧未收到请求；可安全重试",
	"zpData": {},
	"__cli_error_code__": "NETWORK_ERROR",
	"__cli_error_details__": {"outcome": "not_sent", "request_sent": False, "replay_safe": True},
}


@pytest.mark.parametrize(
	("response", "code"),
	[
		(dict(_EMBEDDED_5XX), "NETWORK_ERROR"),
		(dict(_EMBEDDED_5XX_STATUS), "NETWORK_ERROR"),
		({"code": 12345, "message": "未识别"}, "UNKNOWN"),
	],
)
def test_hr_greet_result_unknown_is_never_retry_safe(
	tmp_path: Path, response: dict[str, Any], code: str
) -> None:
	"""内嵌 5xx 与未识别响应都是结果未知：信封不能告诉 Agent「可重试」同时拒绝重放。"""
	with (
		patch(RECOMMENDATIONS_MODULE + ".AuthManager"),
		patch(RECOMMENDATIONS_MODULE + ".get_recruiter_platform_instance") as mock_platform,
	):
		instance = _platform(mock_platform)
		instance.parse_error.return_value = (code, "failed")
		instance.start_chat.return_value = dict(response)
		result = CliRunner().invoke(
			cli, ["--data-dir", str(tmp_path), "--json", "--role", "recruiter", *_GREET_ARGS, "--yes"]
		)

	assert result.exit_code == 1, result.output
	payload = _payload(result)
	error = payload["error"]
	assert error["code"] == "GREET_RESULT_UNKNOWN", error
	assert error["recoverable"] is False
	assert error["details"]["outcome_unknown"] is True
	assert error["details"]["replay_safe"] is False
	# 恢复文案不能直接启发重试：出现「重试 / 重发」时必须是否定形式。
	remaining = error["recovery_action"]
	for negated in ("不要自动重发", "不要自动重试", "不要直接重试", "勿重试"):
		remaining = remaining.replace(negated, "")
	assert "重试" not in remaining, error["recovery_action"]
	assert "重发" not in remaining, error["recovery_action"]
	assert payload["command"] == "hr.greet"



def test_hr_greet_not_sent_response_stays_retryable(tmp_path: Path) -> None:
	"""浏览器写出前中断（request_sent=False）：预约已释放，信封必须报可重试。"""
	with (
		patch(RECOMMENDATIONS_MODULE + ".AuthManager"),
		patch(RECOMMENDATIONS_MODULE + ".get_recruiter_platform_instance") as mock_platform,
	):
		instance = _platform(mock_platform)
		instance.start_chat.side_effect = [dict(_NOT_SENT_GREET_RESPONSE), {"code": 0, "zpData": {}}]
		# is_success 会在同一命令内被调用多次（分类 + 主分支），不能按调用次数排返回值。
		instance.is_success.side_effect = lambda response: response.get("code") == 0

		first = CliRunner().invoke(
			cli, ["--data-dir", str(tmp_path), "--json", "--role", "recruiter", *_GREET_ARGS, "--yes"]
		)
		assert first.exit_code == 1, first.output
		error = _payload(first)["error"]
		assert error["code"] == "NETWORK_ERROR", error
		assert error["recoverable"] is True
		assert error["details"]["request_sent"] is False
		assert "outcome_unknown" not in error["details"]

		# pending 预约已被释放：通道恢复后重试能正常发出。
		second = CliRunner().invoke(
			cli, ["--data-dir", str(tmp_path), "--json", "--role", "recruiter", *_GREET_ARGS, "--yes"]
		)
		assert second.exit_code == 0, second.output
		assert _payload(second)["data"]["sent"] is True
		assert instance.start_chat.call_count == 2
