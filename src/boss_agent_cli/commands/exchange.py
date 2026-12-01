from typing import Any

import click

from boss_agent_cli.api.client import PlatformRiskError
from boss_agent_cli.api.request_budget import RequestBudgetExceeded
from boss_agent_cli.auth.manager import AuthManager, AuthRequired, TokenRefreshFailed
from boss_agent_cli.compliance import require_compliance_allowed
from boss_agent_cli.commands._platform import get_platform_instance
from boss_agent_cli.commands._contact_lookup import current_friend_security_id_or_emit, current_friend_uid_or_emit, resolve_friend_or_emit
from boss_agent_cli.display import boss_command_for_ctx, error_contract_for_code, handle_auth_errors, handle_error_output, handle_not_supported, handle_output, handle_platform_error_output, positional_hint, render_message_panel
from boss_agent_cli.services.candidate_actions import cli_error_details, response_provably_unsent, was_provably_unsent
from boss_agent_cli.services.contact_lookup import friend_display_name


def _emit_exchange_unconfirmed(
	ctx: click.Context,
	command_name: str,
	friend_name: str,
	type_label: str,
	*,
	details: dict[str, Any] | None = None,
) -> None:
	"""求职者侧统一的交换结果未知出口（Issue #3293）。

	登记表的默认恢复文案指向招聘者 `hr chatmsg`；这里必须换成求职者自己的
	`chat` 命令与会话页核对指引，不能让候选人照抄后切错本地状态。
	"""
	chat_cmd = boss_command_for_ctx(ctx, "chat", include_data_dir=True)
	recoverable, _registered_recovery = error_contract_for_code("ACTION_UNCONFIRMED")
	handle_error_output(
		ctx,
		command_name,
		code="ACTION_UNCONFIRMED",
		message="交换请求结果未确认；请求可能已生效，请先核对，勿直接重试",
		recoverable=recoverable,
		recovery_action=f"动作可能已生效：先用 {chat_cmd} 核对会话，不要直接重试",
		details={"outcome_unknown": True, "replay_safe": False, **(details or {})},
		hints={
			"next_actions": [chat_cmd],
			"operator_actions": [
				f"先到 BOSS 直聘会话页核对是否已向 {friend_name} 发出{type_label}交换请求；不要自动重发"
			],
		},
	)


@click.command("exchange")
@click.argument("security_id", metavar="UID_OR_SECURITY_ID")
@click.option("--type", "exchange_type", default="phone", type=click.Choice(["phone", "wechat"]), help="交换类型：phone=手机号 / wechat=微信")
@click.pass_context
@handle_auth_errors("exchange")
def exchange_cmd(ctx: click.Context, security_id: str, exchange_type: str) -> None:
	"""请求交换联系方式（手机号或微信）"""
	if not require_compliance_allowed(ctx, "exchange"):
		return

	data_dir = ctx.obj["data_dir"]
	logger = ctx.obj["logger"]
	auth = AuthManager(data_dir, logger=logger, platform=ctx.obj.get("platform", "zhipin"))

	type_id = 2 if exchange_type == "wechat" else 1
	type_label = "微信" if exchange_type == "wechat" else "手机号"

	with get_platform_instance(ctx, auth) as platform:
		friend_item = resolve_friend_or_emit(ctx, "exchange", platform, security_id)
		if friend_item is None:
			return
		uid = current_friend_uid_or_emit(ctx, "exchange", friend_item)
		if uid is None:
			return
		# name 会进写请求与输出文案：非字符串或纯空白一律回落占位符（Issue #1812）；
		# 判定与向导 exchange / mark / chat-summary / chatmsg 共用（Issue #2748）。
		friend_name = friend_display_name(friend_item)
		# securityId 是每请求轮换的令牌，必须用本次 friend_list 返回的新值。
		fresh_security_id = current_friend_security_id_or_emit(ctx, "exchange", friend_item)
		if fresh_security_id is None:
			return

		try:
			resp = platform.exchange_contact(fresh_security_id, uid, friend_name, exchange_type=type_id)
		except NotImplementedError as exc:
			handle_not_supported(ctx, "exchange", exc, fallback_message=f"当前平台不支持{type_label}交换能力")
			return
		except (AuthRequired, TokenRefreshFailed, PlatformRiskError, RequestBudgetExceeded):
			# 登录 / 风控 / 预算各有登记表契约（风控是硬边界），交给装饰器统一输出。
			raise
		except Exception as exc:
			# 能证明请求未发出的异常仍走可重试契约；读超时等写后异常可能已经
			# 在平台侧产生交换请求，Agent 不能重发（Issue #3293）。
			if was_provably_unsent(exc):
				raise
			_emit_exchange_unconfirmed(ctx, "exchange", friend_name, type_label)
			return
		if not platform.is_success(resp):
			error_code, _ = platform.parse_error(resp)
			# NETWORK_ERROR 覆盖平台响应体内嵌的 5xx：服务端已收到交换请求，结果
			# 未知，不能给「重试」指引（Issue #3446，与 #2316 同口径）。客户端证明
			# 请求未发出时仍回到可重试契约。
			if error_code in ("ACTION_UNCONFIRMED", "NETWORK_ERROR") and not response_provably_unsent(resp):
				_emit_exchange_unconfirmed(
					ctx,
					"exchange",
					friend_name,
					type_label,
					details=cli_error_details(resp),
				)
				return
			handle_platform_error_output(ctx, "exchange", platform, resp, fallback_message=f"{type_label}交换请求失败")
			return

		data = {
			"uid": uid,
			"security_id": fresh_security_id,
			"name": friend_name,
			"type": type_label,
			"message": f"已向 {friend_name} 发送{type_label}交换请求",
		}
		handle_output(
			ctx, "exchange", data,
			render=lambda d: render_message_panel(d, title="exchange"),
			hints={"next_actions": [
				boss_command_for_ctx(ctx, "chat", include_data_dir=True),
				boss_command_for_ctx(ctx, f"chatmsg {positional_hint(uid)}", include_data_dir=True),
			]},
		)
