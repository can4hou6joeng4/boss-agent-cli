import click

from boss_agent_cli.auth.manager import AuthManager
from boss_agent_cli.chat_summary import summarize_messages
from boss_agent_cli.compliance import require_compliance_allowed
from boss_agent_cli.commands._platform import get_platform_instance
from boss_agent_cli.commands._contact_lookup import current_friend_security_id_or_emit, current_friend_uid_or_emit, resolve_friend_or_emit
from boss_agent_cli.display import boss_command_for_ctx, handle_auth_errors, handle_not_supported, handle_output, handle_platform_error_output, positional_hint, render_message_panel
from boss_agent_cli.services.chat_utils import message_list
from boss_agent_cli.services.contact_lookup import friend_display_name
from boss_agent_cli.services.pagination import (
	MAX_TRUSTED_COUNT,
	MAX_TRUSTED_PAGE,
	UNKNOWN_HAS_MORE_OPERATOR_ACTION,
	clamp_trusted,
	list_pagination,
	page_can_advance,
)


@click.command("chat-summary")
@click.argument("security_id", metavar="UID_OR_SECURITY_ID")
@click.option("--page", default=1, type=click.IntRange(min=1, max=MAX_TRUSTED_PAGE), help="页码")
@click.option("--count", default=20, type=click.IntRange(min=1, max=MAX_TRUSTED_COUNT), help="每页消息数量")
@click.pass_context
@handle_auth_errors("chat-summary")
def chat_summary_cmd(ctx: click.Context, security_id: str, page: int, count: int) -> None:
	"""基于聊天历史生成结构化摘要与下一步建议。"""
	if not require_compliance_allowed(ctx, "chat-summary"):
		ctx.exit(1)

	# 直接调用回调也要限制页码和数量，避免超长整数进入请求序列化（Issue #2550）。
	page = clamp_trusted(page)
	count = clamp_trusted(count, MAX_TRUSTED_COUNT)

	data_dir = ctx.obj["data_dir"]
	logger = ctx.obj["logger"]
	auth = AuthManager(data_dir, logger=logger, platform=ctx.obj.get("platform", "zhipin"))

	with get_platform_instance(ctx, auth) as platform:
		friend_item = resolve_friend_or_emit(ctx, "chat-summary", platform, security_id)
		if friend_item is None:
			return
		gid = current_friend_uid_or_emit(ctx, "chat-summary", friend_item)
		if gid is None:
			return
		# `name or "-"` 只挡假值：对象 / 数组 / 布尔会原样进信封（Issue #2748）。
		friend_name = friend_display_name(friend_item)
		# securityId 是每请求轮换的令牌，必须用本次 friend_list 返回的新值。
		fresh_security_id = current_friend_security_id_or_emit(ctx, "chat-summary", friend_item)
		if fresh_security_id is None:
			return

		try:
			resp = platform.chat_history(gid, fresh_security_id, page=page, count=count)
		except NotImplementedError as exc:
			handle_not_supported(ctx, "chat-summary", exc, fallback_message="当前平台不支持聊天记录能力")
			return
		if not platform.is_success(resp):
			handle_platform_error_output(ctx, "chat-summary", platform, resp, fallback_message="聊天记录获取失败")
			return
		msg_data = platform.unwrap_data(resp) or {}
		messages = message_list(msg_data)
		pagination = list_pagination(msg_data, page=page, rows=messages)
		summary = summarize_messages(messages, friend_uid=gid)

		hints: dict[str, list[str]] = {
			"next_actions": [
				boss_command_for_ctx(ctx, "chat", include_data_dir=True),
				# gid 来自平台 friend_list 的 uid 字符串，可能含 shell 元字符：
				# 必须经 positional_hint 加引号，否则照抄 next_actions 会执行注入命令
				# （与 chatmsg.py 同口径，Issue #1783）。
				boss_command_for_ctx(ctx, f"chatmsg {positional_hint(gid)}", include_data_dir=True),
			]
		}
		if pagination["has_more"] is True and page_can_advance(pagination):
			hints["next_actions"].append(boss_command_for_ctx(
				ctx, f"chat-summary {positional_hint(gid)} --page {pagination['page'] + 1} --count {count}",
				include_data_dir=True,
			))
		elif pagination["has_more"] is None:
			hints["operator_actions"] = [UNKNOWN_HAS_MORE_OPERATOR_ACTION]

	handle_output(
		ctx,
		"chat-summary",
		{
			"uid": gid,
			"security_id": fresh_security_id,
			"name": friend_name,
			**summary,
		},
		pagination=pagination,
		render=lambda d: render_message_panel(d, title="chat-summary"),
		hints=hints,
	)
