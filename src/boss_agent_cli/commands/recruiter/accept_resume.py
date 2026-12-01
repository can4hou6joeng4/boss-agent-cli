"""招聘者 — 同意接收候选人附件简历。"""

from typing import Any

import click

from boss_agent_cli.api._base_client import RequestTextEncodingError, was_request_provably_unsent
from boss_agent_cli.api.client import PlatformRiskError
from boss_agent_cli.api.recruiter_client import RecruiterAuthError
from boss_agent_cli.api.recruiter_resume import ResumeValidationError
from boss_agent_cli.api.request_budget import RequestBudgetExceeded
from boss_agent_cli.auth.manager import AuthManager, AuthRequired, TokenRefreshFailed
from boss_agent_cli.commands._recruiter_platform import get_recruiter_platform_instance
from boss_agent_cli.compliance import require_compliance_allowed
from boss_agent_cli.commands.recruiter._hints import hint_command
from boss_agent_cli.commands.recruiter._stop_latch import blocked_by_recruiter_stop
from boss_agent_cli.display import (
	error_contract_for_code,
	handle_auth_errors,
	handle_error_output,
	handle_output,
	handle_platform_error_output,
	platform_error_contract,
	risk_error_message,
	render_action_result,
)
from boss_agent_cli.services.candidate_actions import exception_reports_request_unsent, response_provably_unsent


@click.command("accept-resume")
@click.argument("friend_id", type=click.IntRange(min=1))
@click.option("--message-id", required=True, type=click.IntRange(min=1), help="hr chatmsg 返回的附件简历请求 mid")
@click.option("--yes", is_flag=True, help="操作者已明确批准同意这条附件简历请求")
@click.option("--dry-run", is_flag=True, help="只预览目标，不请求平台、不修改状态")
@click.pass_context
@handle_auth_errors("recruiter-accept-resume")
def accept_resume_cmd(ctx: click.Context, friend_id: int, message_id: int, yes: bool, dry_run: bool) -> None:
	"""同意接收指定附件简历请求，不主动索要、不下载附件。

	``boss agent stop`` 打开的停止开关会拦住本命令（``--dry-run`` 预览同样拦下）。
	"""
	if not require_compliance_allowed(ctx, "recruiter-accept-resume"):
		return
	command = "recruiter-accept-resume"
	data: dict[str, Any] = {"friend_id": friend_id, "message_id": message_id, "accepted": False}
	# 同意附件简历请求会向平台写状态：停止开关打开时直接返回，--dry-run 预览
	# 同样不例外（与 hr location 同口径，Issue #2612）。
	if blocked_by_recruiter_stop(
		ctx,
		command,
		action="本次不会同意附件简历请求",
		operator_note="停止开关打开时不要同意附件简历请求",
		details=data,
	):
		return
	if dry_run:
		handle_output(
			ctx,
			command,
			{**data, "dry_run": True},
			render=lambda d: render_action_result(d, title="hr accept-resume", next_steps=[]),
			hints={"operator_actions": ["预览未验证请求状态；明确批准该候选人的这条请求后才可加 --yes"]},
		)
		return
	if not yes:
		recoverable, recovery_action = error_contract_for_code("CONFIRMATION_REQUIRED")
		handle_error_output(
			ctx,
			command,
			code="CONFIRMATION_REQUIRED",
			message="尚未获得操作者对这条附件简历请求的明确批准",
			recoverable=recoverable,
			recovery_action=recovery_action,
		)
		return
	auth = AuthManager(ctx.obj["data_dir"], logger=ctx.obj["logger"], platform=ctx.obj.get("platform", "zhipin"))
	with get_recruiter_platform_instance(ctx, auth) as platform:
		auth.get_token()
		try:
			result = platform.accept_resume_by_friend(friend_id, message_id)
		except ResumeValidationError as exc:
			chat_cmd = hint_command(ctx, "hr chat")
			handle_error_output(
				ctx,
				command,
				code="INVALID_PARAM",
				message=str(exc),
				details=data,
				recovery_action=f"用 {chat_cmd} 核对候选人与附件消息 ID 后重试；不确定时不要发送同意请求",
				hints={"next_actions": [chat_cmd]},
			)
			return
		except NotImplementedError:
			handle_error_output(
				ctx, command, code="PLATFORM_NOT_SUPPORTED", message="当前平台不支持同意附件简历请求", details=data
			)
			return
		except (AuthRequired, RecruiterAuthError):
			handle_error_output(
				ctx,
				command,
				code="AUTH_REQUIRED",
				message="登录态不可用，请在官方页面核对后重新登录；不要自动重试",
				recoverable=False,
				recovery_action="重新登录后在官方页面核对本次请求状态，不要自动重试",
				details={**data, "accepted": None},
				hints={"operator_actions": ["登录态不可用，请在官方页面核对后重新登录；不要自动重试"]},
			)
			return
		except TokenRefreshFailed:
			handle_error_output(
				ctx,
				command,
				code="TOKEN_REFRESH_FAILED",
				message="登录态刷新失败，停止本次操作；不要自动重试",
				recoverable=False,
				recovery_action="重新登录后在官方页面核对本次请求状态，不要自动重试",
				details={**data, "accepted": None},
				hints={"operator_actions": ["登录态刷新失败，停止本次操作；不要自动重试"]},
			)
			return
		except PlatformRiskError as exc:
			# 风控异常是多子类结构：EnvironmentRiskError / EnvironmentRiskLockedError
			# 与 AccountRiskError 平级。只捕账号风控会把环境风控漏进下面的兜底，
			# 误报成「结果未知」，也不会给出停止自动化的指引。
			_, recovery_action, risk_hints = platform_error_contract(exc.code, ctx=ctx)
			hints: dict[str, Any] = dict(risk_hints or {})
			hints["operator_actions"] = ["本次同意请求的结果未知或未发出；先在官方页面核对，不要自动重试"]
			handle_error_output(
				ctx,
				command,
				code=exc.code,
				message=risk_error_message(exc.code),
				recoverable=False,
				recovery_action=recovery_action,
				details={**data, "accepted": None, **(exc.details or {})},
				hints=hints,
			)
			return
		except RequestBudgetExceeded:
			# 预算/时限只在调度前抛出（request_sent=False）：同意请求没有发出，
			# 不能报成「结果未知」让人去核对一个不存在的操作；停止契约由装饰器输出。
			raise
		except Exception as exc:
			# 连接 / 代理 / 协议错误与编码失败都证明没有发出任何请求（包括写前的
			# 只读请求），不能报成结果未知；客户端在写前读取失败时还会留下显式
			# ``request_sent=False`` 证据（Issue #3024，与 #2898 同口径）。其余
			# 异常仍按响应丢失处理（Issue #2596）。
			if (
				was_request_provably_unsent(exc)
				or exception_reports_request_unsent(exc)
				or isinstance(exc, RequestTextEncodingError)
			):
				raise
			# 写请求响应丢失时不能宣称失败或建议重发，也不透传可能含凭据的异常。
			_, recovery_action = error_contract_for_code("RESUME_ACCEPT_RESULT_UNKNOWN")
			handle_error_output(
				ctx,
				command,
				code="RESUME_ACCEPT_RESULT_UNKNOWN",
				message="无法确认同意结果，请在官方页面核对，不要自动重试",
				recoverable=False,
				recovery_action=recovery_action,
				details={**data, "accepted": None},
			)
			return
		if isinstance(result, dict) and result.get("__cli_error_stage__") == "precheck":
			# 写之前的只读失败（historyMsg / friendDetail）不是同意结果未知：
			# 按只读契约返回平台错误，限流可重试，accepted 明确为 false
			# （Issue #2597）。
			handle_platform_error_output(
				ctx,
				command,
				platform,
				result,
				fallback_message="读取附件简历请求状态失败，未发送同意请求",
				read_only_operation=True,
			)
			return
		if not platform.is_success(result):
			code, _ = platform.parse_error(result)
			if code in {"UNKNOWN", "NETWORK_ERROR"}:
				# 内嵌 5xx（``{"code": 500}`` / ``{"status": 502}``）与未识别响应
				# 都只能归为 ``NETWORK_ERROR`` / ``UNKNOWN``。唯一例外是客户端留下的
				# 严格 ``request_sent=False`` 证据（浏览器在写出前中断）：平台侧确定
				# 没收到同意请求，保持可重试（#3446 口径）。其余情况服务端已收到请求，
				# 无法证明动作没有生效——保留 ``NETWORK_ERROR`` 会让信封出现 code 说
				# 「可重试」、recoverable 说「不可恢复」且缺 ``replay_safe=false`` 的
				# 自相矛盾组合，Agent 按错误码重试就是重放（Issue #3458）。
				if response_provably_unsent(result):
					recoverable, recovery_action, _ = platform_error_contract("NETWORK_ERROR", ctx=ctx)
					handle_error_output(
						ctx,
						command,
						code="NETWORK_ERROR",
						message="同意请求未发出，平台侧未收到；可安全重试",
						recoverable=recoverable,
						recovery_action=recovery_action,
						details=data,
					)
					return
				# 登记表声明 ``replay_safe=false`` / ``outcome_unknown=true``，
				# ``envelope_error`` 会把这两条补进 details。
				_, recovery_action = error_contract_for_code("RESUME_ACCEPT_RESULT_UNKNOWN")
				handle_error_output(
					ctx,
					command,
					code="RESUME_ACCEPT_RESULT_UNKNOWN",
					message="同意附件简历请求未获成功确认，请在官方页面核对",
					recoverable=False,
					recovery_action=recovery_action,
					details={**data, "accepted": None},
				)
				return
			# 响应字典形态的风控码同样走停止契约；其余明确失败保留写操作的
			# 「先核对、勿重试」指引，不能按可恢复错误处理。
			_, recovery_action, risk_hints = platform_error_contract(code, ctx=ctx)
			if risk_hints is None:
				recovery_action = "在官方页面核对请求状态，不要自动重试"
			handle_error_output(
				ctx,
				command,
				code=code,
				message="同意附件简历请求未获成功确认，请在官方页面核对",
				recoverable=False,
				recovery_action=recovery_action,
				details={**data, "accepted": None},
				hints=risk_hints,
			)
			return
		response = platform.unwrap_data(result)
		status = response.get("status") if isinstance(response, dict) else None
		if type(status) is not int or status != 0:
			_, recovery_action = error_contract_for_code("RESUME_ACCEPT_RESULT_UNKNOWN")
			handle_error_output(
				ctx,
				command,
				code="RESUME_ACCEPT_RESULT_UNKNOWN",
				message="平台未确认同意完成，可能需要额外操作；请在官方页面核对",
				recoverable=False,
				recovery_action=recovery_action,
				details={**data, "accepted": None, "status": status if type(status) is int else None},
			)
			return
		next_actions = [hint_command(ctx, f"hr chatmsg {friend_id}")]
		handle_output(
			ctx,
			command,
			{**data, "accepted": True},
			render=lambda d: render_action_result(d, title="hr accept-resume", next_steps=next_actions),
			hints={"next_actions": next_actions,
				"operator_actions": ["同意不代表附件已下载，可在该会话里查看后续附件消息"]},
		)
