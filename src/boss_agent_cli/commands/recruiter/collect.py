"""招聘者 — 收藏推荐牛人详情上的候选人（网页右上角星标）。"""

from __future__ import annotations

from typing import Any

import click

from boss_agent_cli.api.client import PlatformRiskError
from boss_agent_cli.api.recruiter_client import RecruiterAuthError
from boss_agent_cli.api.request_budget import RequestBudgetExceeded
from boss_agent_cli.auth.manager import AuthManager, AuthRequired, TokenRefreshFailed
from boss_agent_cli.commands._recruiter_platform import get_recruiter_platform_instance
from boss_agent_cli.commands._text_guard import reject_unencodable_params
from boss_agent_cli.commands.recruiter._hints import blank_option_names, hint_command
from boss_agent_cli.commands.recruiter._stop_latch import blocked_by_recruiter_stop
from boss_agent_cli.compliance import require_compliance_allowed
from boss_agent_cli.display import (
	error_contract_for_code,
	handle_auth_errors,
	handle_error_output,
	handle_output,
	handle_platform_error_output,
	platform_error_contract,
	render_action_result,
	risk_error_message,
)
from boss_agent_cli.services.candidate_actions import candidate_action_provably_unsent

_COLLECT_MARK_TYPE = 5


def _emit_collect_unconfirmed(ctx: click.Context, data: dict[str, Any]) -> None:
	"""写请求可能已生效但结果无法确认：禁止重放并指引核对官方收藏星标。"""
	recoverable, _ = error_contract_for_code("ACTION_UNCONFIRMED")
	handle_error_output(
		ctx,
		"recruiter-collect",
		code="ACTION_UNCONFIRMED",
		message="收藏结果未确认；请求可能已生效，请到官方页面核对收藏星标，不要直接重试",
		recoverable=recoverable,
		details={
			**data,
			"collected": None,
			"outcome_unknown": True,
			"replay_safe": False,
		},
	)


@click.command("collect")
@click.option("--geek-id", required=True, help="recommendations 返回的 encryptGeekId（即收藏接口 encryptMarkId）")
@click.option("--security-id", required=True, help="recommendations 返回的 securityId")
@click.option("--yes", is_flag=True, help="操作者已明确批准收藏该候选人")
@click.option("--dry-run", is_flag=True, help="只预览参数，不请求平台")
@click.pass_context
@handle_auth_errors("recruiter-collect")
def collect_cmd(ctx: click.Context, geek_id: str, security_id: str, yes: bool, dry_run: bool) -> None:
	"""收藏推荐牛人详情上的候选人，对应网页右上角星标。

	``encryptMarkId`` 取自卡片 ``encryptGeekId``，``markType`` 固定为 5。
	默认不请求：``--dry-run`` 只预览，``--yes`` 才发出。取消收藏和收藏列表
	还没有核实过的协议，本命令不做。
	"""
	if not require_compliance_allowed(ctx, "recruiter-collect"):
		return
	data: dict[str, Any] = {"geek_id": geek_id.strip(), "mark_type": _COLLECT_MARK_TYPE, "collected": False}
	if blocked_by_recruiter_stop(
		ctx,
		"recruiter-collect",
		action="本次不会收藏候选人",
		operator_note="停止开关打开时不要收藏候选人",
		details=data,
	):
		return
	blank = blank_option_names(geek_id=geek_id, security_id=security_id)
	rec_cmd = hint_command(ctx, "hr recommendations --job-id <id>")
	if blank:
		handle_error_output(
			ctx,
			"recruiter-collect",
			code="INVALID_PARAM",
			message=f"{' / '.join(blank)} 不能为空；先从推荐卡片取 encryptGeekId 和 securityId",
			recovery_action=f"用 {rec_cmd} 取到卡片 ID 后重试",
			hints={"next_actions": [rec_cmd]},
		)
		return
	if reject_unencodable_params(ctx, "recruiter-collect", geek_id=geek_id, security_id=security_id):
		return
	if dry_run:
		handle_output(
			ctx,
			"recruiter-collect",
			{**data, "dry_run": True},
			render=lambda payload: render_action_result(payload, title="hr collect", next_steps=[]),
			hints={"operator_actions": ["核对候选人后才可加 --yes 收藏；一次只收藏一人，不要批量收藏"]},
		)
		return
	if not yes:
		handle_error_output(
			ctx,
			"recruiter-collect",
			code="CONFIRMATION_REQUIRED",
			message="尚未获得操作者对该候选人收藏的明确批准",
			recoverable=True,
			recovery_action="确认候选人后重新执行并加 --yes",
			details=data,
		)
		return

	auth = AuthManager(ctx.obj["data_dir"], logger=ctx.obj["logger"], platform=ctx.obj.get("platform", "zhipin"))
	with get_recruiter_platform_instance(ctx, auth) as platform:
		try:
			result = platform.collect_geek(geek_id.strip(), security_id.strip())
		except (AuthRequired, RecruiterAuthError):
			recoverable, _ = error_contract_for_code("AUTH_REQUIRED")
			handle_error_output(
				ctx,
				"recruiter-collect",
				code="AUTH_REQUIRED",
				message="登录态不可用，请重新登录后再收藏",
				recoverable=recoverable,
				details={**data, "collected": None},
			)
			return
		except (TokenRefreshFailed, RequestBudgetExceeded):
			# 登录刷新 / 预算只在调度前失败，交给装饰器输出停止契约。
			raise
		except PlatformRiskError as exc:
			# 本地风险锁在发送前拒绝（request_sent=False）时保留原证据，交给
			# 装饰器输出；其余风控异常说明请求已发出，收藏结果未知，必须带着
			# outcome_unknown / replay_safe=false 收口，不能诱导重试。
			if candidate_action_provably_unsent(exc):
				raise
			_, recovery_action, risk_hints = platform_error_contract(exc.code, ctx=ctx)
			hints: dict[str, Any] = dict(risk_hints or {})
			hints["operator_actions"] = [
				*(hints.get("operator_actions") or []),
				"收藏结果未知；先到官方推荐页核对收藏星标，不要自动重试",
			]
			handle_error_output(
				ctx,
				"recruiter-collect",
				code=exc.code,
				message=risk_error_message(exc.code),
				recoverable=False,
				recovery_action=recovery_action,
				details={
					**data,
					"collected": None,
					**(exc.details or {}),
					"outcome_unknown": True,
					"replay_safe": False,
				},
				hints=hints,
			)
			return
		except NotImplementedError:
			handle_error_output(
				ctx,
				"recruiter-collect",
				code="NOT_SUPPORTED",
				message="当前平台不支持收藏候选人",
				details=data,
			)
			return
		except Exception as exc:
			# 单请求写操作的派发前失败（浏览器来源不可用、代理配置、首页导航、
			# 内核缺失、编码 / 连接错误）都有明确「请求未发出」证据，仍交给
			# 装饰器按真实错误码处理；其余异常可能发生在写请求之后，不能诱导重放。
			if candidate_action_provably_unsent(exc):
				raise
			_emit_collect_unconfirmed(ctx, data)
			return
		# collect_geek 已返回：从这里开始任何未知异常都无法证明收藏没有生效，
		# 必须按结果未知收口，不能逃到装饰器落成可重试的 NETWORK_ERROR。
		try:
			success = platform.is_success(result)
		except Exception:
			_emit_collect_unconfirmed(ctx, data)
			return
		if not success:
			error_details = {**data, "collected": None}
			try:
				error_code, _ = platform.parse_error(result)
			except Exception:
				# 仅用于补充结果未知标记；解析异常仍由下面的统一错误出口处理。
				error_code = None
			if error_code == "RATE_LIMITED":
				# 写请求已派发后命中限流（HTTP 429 / 业务码 9）：服务端可能已收到收藏
				# 请求，结果未知。RATE_LIMITED 本身可重试，但把它交给统一错误出口就会
				# 落成「等待后重试」，Agent 据可重试语义重放即重复写入。与传输层
				# 写派发收口（ACTION_UNCONFIRMED + outcome_unknown/replay_safe=false）
				# 同口径，按结果未知出口，指引先到官方页核对收藏星标。
				_emit_collect_unconfirmed(ctx, data)
				return
			if error_code in {"ACCOUNT_RISK", "ENVIRONMENT_RISK", "UNKNOWN"}:
				# 风控和未识别响应没有证明收藏动作未生效。即使错误码本身不可重试，
				# 也要在 details 中明确结果未知，避免调用方按 collected=false 解释。
				error_details.update(outcome_unknown=True, replay_safe=False)
			try:
				handle_platform_error_output(
					ctx,
					"recruiter-collect",
					platform,
					result,
					fallback_message="收藏候选人失败",
					# 这是已发出的写响应：内嵌 5xx 不能按 NETWORK_ERROR 提示重试。
					write_response=True,
					extra_details=error_details,
				)
			except Exception:
				_emit_collect_unconfirmed(ctx, data)
			return
		handle_output(
			ctx,
			"recruiter-collect",
			{**data, "collected": True},
			render=lambda payload: render_action_result(payload, title="hr collect", next_steps=[rec_cmd]),
			hints={"next_actions": [rec_cmd]},
		)
