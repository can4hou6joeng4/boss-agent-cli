"""招聘者 — 回复候选人消息。"""
import click

from boss_agent_cli.api.client import PlatformRiskError
from boss_agent_cli.api.recruiter_client import RecruiterAuthError
from boss_agent_cli.api.request_budget import RequestBudgetExceeded
from boss_agent_cli.auth.manager import AuthManager, AuthRequired, TokenRefreshFailed
from boss_agent_cli.compliance import require_compliance_allowed
from boss_agent_cli.commands._recruiter_platform import get_recruiter_platform_instance
from boss_agent_cli.commands._text_guard import reject_unencodable_params
from boss_agent_cli.commands.recruiter._hints import hint_command
from boss_agent_cli.commands.recruiter._stop_latch import blocked_by_recruiter_stop
from boss_agent_cli.display import (
	error_contract_for_code,
	handle_auth_errors,
	handle_error_output,
	handle_output,
	handle_platform_error_output,
	render_action_result,
)
from boss_agent_cli.services.candidate_actions import was_provably_unsent


@click.command("reply")
@click.argument("friend_id", type=click.IntRange(min=1))
@click.argument("message")
@click.pass_context
@handle_auth_errors("recruiter-reply")
def reply_cmd(ctx: click.Context, friend_id: int, message: str) -> None:
	"""回复候选人消息（friend_id 可从 chat/applications 获取）

	``boss agent stop`` 打开的停止开关会在发送之前拦住本命令。
	"""
	if not require_compliance_allowed(ctx, "recruiter-reply"):
		return

	# 停止开关是招聘写入口的硬闸门：向导 recruiter_reply（_write_call）已在
	# 派发前拦截，顶层命令与 MCP 走的是同一份停止状态，不能例外（Issue #2612）。
	if blocked_by_recruiter_stop(
		ctx,
		"recruiter-reply",
		action="本次不会发送回复消息",
		operator_note="停止开关打开时不要回复候选人",
		details={"friend_id": friend_id, "sent": False},
	):
		return

	# 空消息会作为一条空白回复真正发到候选人会话里，既不可撤回也没有信息量；
	# 招聘者侧的首次招呼（recommendations.py）早有同样的拦截，这里补齐。
	if not message.strip():
		chat_cmd = hint_command(ctx, "hr chat")
		handle_error_output(
			ctx,
			"recruiter-reply",
			code="INVALID_PARAM",
			message="回复内容不能为空；空白消息会作为一条空消息发送给候选人",
			recovery_action=f"补上回复内容后重试；对话上下文可用 {chat_cmd} 查看",
			hints={"next_actions": [chat_cmd]},
		)
		return

	# 正文会进平台请求：孤立代理项要到编码阶段才抛 UnicodeEncodeError，会被兜底
	# 误判成 ACTION_UNCONFIRMED（请求其实从未发出）。入口先按参数错误拒绝，
	# 与 hr greet 同口径（Issue #2596）。
	if reject_unencodable_params(ctx, "recruiter-reply", message=message):
		return

	data_dir = ctx.obj["data_dir"]
	logger = ctx.obj["logger"]

	auth = AuthManager(data_dir, logger=logger, platform=ctx.obj.get("platform", "zhipin"))
	with get_recruiter_platform_instance(ctx, auth) as platform:
		# A' 路径：让 BOSS 招聘者前端 Vue 组件代劳真正的 WS 发送 (issue #217)。
		# 旧的 send_message(gid, content) 走 fastReply/sendReplyMsg 已 121 弃端点。
		try:
			result = platform.send_message_by_friend(friend_id, message)
		except (AuthRequired, RecruiterAuthError, TokenRefreshFailed, PlatformRiskError, RequestBudgetExceeded):
			# 登录 / 风控 / 预算各有登记表契约（风控是硬边界），交给装饰器统一输出。
			raise
		except Exception as exc:
			# 能证明写请求未发出的异常仍走可重试契约；其余异常发生在发送之后，
			# 消息可能已经进入候选人会话，不能让 Agent 重发（Issue #3292）。
			if was_provably_unsent(exc):
				raise
			chat_cmd = hint_command(ctx, f"hr chatmsg {friend_id}")
			recoverable, _registered_recovery = error_contract_for_code("ACTION_UNCONFIRMED")
			handle_error_output(
				ctx,
				"recruiter-reply",
				code="ACTION_UNCONFIRMED",
				message="回复是否已发出无法确认，禁止自动重试",
				recoverable=recoverable,
				recovery_action=f"动作可能已生效，请先 {chat_cmd} 核实，勿直接重试",
				details={"friend_id": friend_id, "outcome_unknown": True, "replay_safe": False},
				hints={
					"next_actions": [chat_cmd],
					"operator_actions": ["先在 BOSS 直聘官方页面核对该会话是否已出现这条回复，不要直接重试"],
				},
			)
			return
		if not platform.is_success(result):
			if isinstance(result, dict) and result.get("__cli_error_stage__") == "precheck":
				# 聊天页写动作之前的 friend_detail 读取失败：回复根本没有发出，按只读
				# 契约输出，限流 / 5xx 可重试（Issue #3446）。
				handle_platform_error_output(
					ctx, "recruiter-reply", platform, result,
					fallback_message="读取会话失败，未发送回复",
					read_only_operation=True,
				)
				return
			# 写端点响应体内嵌 5xx：服务端已收到请求，结果未知，不能给「重试」指引
			# （Issue #3446）；客户端证明未发出时仍按可重试输出。
			handle_platform_error_output(
				ctx, "recruiter-reply", platform, result,
				fallback_message="消息发送失败",
				write_response=True,
			)
			return
		data = {
			"friend_id": friend_id,
			"sent": True,
		}
		next_actions = [
			hint_command(ctx, "hr chat"),
			hint_command(ctx, "hr resume <geek_id> --job-id <id> --security-id <id>"),
		]
		handle_output(
			ctx, "recruiter-reply", data,
			render=lambda d: render_action_result(d, title="hr reply", next_steps=next_actions),
			hints={"next_actions": next_actions},
		)
