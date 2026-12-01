"""招聘者 — 职位管理。"""
from typing import Any

import click

from boss_agent_cli.api.models import platform_data_dict
from boss_agent_cli.auth.manager import AuthManager
from boss_agent_cli.commands._recruiter_platform import get_recruiter_platform_instance
from boss_agent_cli.commands._text_guard import reject_unencodable_params
from boss_agent_cli.commands.recruiter._hints import hint_command, positional_hint
from boss_agent_cli.commands.recruiter._render import render_job_list
from boss_agent_cli.commands.recruiter._stop_latch import blocked_by_recruiter_stop
from boss_agent_cli.display import (
	error_contract_for_code,
	handle_auth_errors,
	handle_error_output,
	handle_output,
	handle_platform_error_output,
	render_action_result,
	render_message_panel,
	render_next_steps,
)
from boss_agent_cli.services.candidate_actions import response_provably_unsent
from boss_agent_cli.services.pagination import MAX_TRUSTED_PAGE, dict_rows_from, page_can_advance


def _render_job_detail(data: dict[str, Any], *, next_steps: list[str]) -> None:
	"""职位详情按分段面板展示，后继命令单列在面板下方。"""
	render_message_panel(data, title="hr jobs detail")
	render_next_steps(next_steps)


@click.group("jobs")
@click.pass_context
def jobs_group(ctx: click.Context) -> None:
	"""管理职位发布"""
	pass


@jobs_group.command("list")
@click.option("--page", default=1, type=click.IntRange(min=1), help="页码")
@click.pass_context
@handle_auth_errors("recruiter-jobs-list")
def jobs_list_cmd(ctx: click.Context, page: int) -> None:
	"""查看已发布的职位列表"""
	data_dir = ctx.obj["data_dir"]
	logger = ctx.obj["logger"]

	auth = AuthManager(data_dir, logger=logger, platform=ctx.obj.get("platform", "zhipin"))
	with get_recruiter_platform_instance(ctx, auth) as platform:
		result = platform.list_jobs(page=page)
		if not platform.is_success(result):
			handle_platform_error_output(ctx, "recruiter-jobs-list", platform, result, fallback_message="职位列表获取失败")
			return
		data = platform.unwrap_data(result) or {}
		# 与 render_job_list 共用同一份提取口径：非对象元素不渲染、顶层列表照常
		# 渲染，total 才是本次实际渲染的行数（Issue #3034、#3037）。
		rows = dict_rows_from(data, "jobList", "items", "list", "data")
		# 平台把分页事实放在 data.page / hasMore / totalSize 里，信封 pagination
		# 却一直是 null：Agent 按契约只看 pagination 时既不知道当前页，也没有
		# 「是否还有下一页」的证据。data 原样保留，避免破坏已有消费方。
		if isinstance(data, dict):
			raw_page = data.get("page")
			# 平台回显页与请求页都要钳制：超长整数在 ``page + 1`` 的字符串化
			# 处会撞上整数转换上限，把一次成功的只读读取报成可重试的
			# NETWORK_ERROR（Issue #2067，与 services.pagination 的
			# MAX_TRUSTED_PAGE 同口径）。
			current_page = (
				raw_page
				if isinstance(raw_page, int) and not isinstance(raw_page, bool) and 1 <= raw_page <= MAX_TRUSTED_PAGE
				else min(max(page, 1), MAX_TRUSTED_PAGE)
			)
			raw_has_more = data.get("hasMore")
			has_more = raw_has_more if isinstance(raw_has_more, bool) else None
			raw_total = data.get("totalSize")
			total_available = (
				raw_total
				if isinstance(raw_total, int) and not isinstance(raw_total, bool) and raw_total >= 0
				else None
			)
			# 与 render_job_list 共用候选键：平台改用 jobList / items 时 total
			# 仍与本次实际渲染的行数一致（Issue #3034）。
			row_count = len(rows) if rows is not None else 0
			pagination: dict[str, Any] = {
				"page": current_page,
				"has_more": has_more,
				"has_more_source": "platform_hasMore" if has_more is not None else "unknown",
				"total": row_count,
				"total_kind": "returned_page_count",
				"total_available": total_available,
			}
		else:
			pagination = {
				"page": min(max(page, 1), MAX_TRUSTED_PAGE),
				"has_more": None,
				"has_more_source": "unknown",
				# 顶层列表照常渲染，total 必须给出真实行数；其它畸形载荷未知。
				"total": len(rows) if rows is not None else None,
				"total_kind": "returned_page_count",
				"total_available": None,
			}
		# 成功信封原先没有下一步：Agent 拿到职位清单后不知道可以点进详情
		# （列表为空时更没有任何可执行动作），只能自己翻 `boss hr --help`。
		next_actions = [hint_command(ctx, "hr jobs detail <enc_job_id>")]
		if pagination["has_more"] is True and page_can_advance(pagination):
			next_actions.append(hint_command(ctx, f"hr jobs list --page {pagination['page'] + 1}"))
		hints: dict[str, Any] = {"next_actions": next_actions}
		if pagination["has_more"] is None:
			hints["operator_actions"] = ["平台未提供可靠的下一页标记，不能仅凭本页数量判断是否还有职位"]
		handle_output(
			ctx,
			"recruiter-jobs-list",
			data,
			render=lambda d: render_job_list(d, title="hr jobs list", next_steps=next_actions),
			pagination=pagination,
			hints=hints,
		)


def _emit_jobs_write_failure(
	ctx: click.Context, platform: Any, result: Any, *, command: str, job_id: str
) -> bool:
	"""职位上下线的「结果未知」出口；返回 True 表示已经输出信封。

	平台响应体内嵌 5xx 时服务端已收到请求，无法证明状态变更没有生效；
	通用 `ACTION_UNCONFIRMED` 文案会指向 `hr chatmsg <friend_id>`，对职位上下线
	不存在那个会话。这里给出可执行的核对入口（`hr jobs list`）（Issue #3446）。
	客户端已留下严格 `request_sent=False` 证据时保持可重试。
	"""
	code, _message = platform.parse_error(result)
	if code not in ("ACTION_UNCONFIRMED", "NETWORK_ERROR"):
		return False
	if response_provably_unsent(result):
		return False
	list_cmd = hint_command(ctx, "hr jobs list")
	recoverable, _registered = error_contract_for_code("ACTION_UNCONFIRMED")
	handle_error_output(
		ctx,
		command,
		code="ACTION_UNCONFIRMED",
		message="职位上下线结果未确认；请求可能已生效，请先核对，勿直接重试",
		recoverable=recoverable,
		recovery_action=f"动作可能已生效：先用 {list_cmd} 核对职位状态，不要直接重试",
		details={"job_id": job_id, "outcome_unknown": True, "replay_safe": False},
		hints={
			"next_actions": [list_cmd],
			"operator_actions": ["先在 BOSS 直聘职位管理页核对这个职位当前的上线状态；不要自动重试本次变更"],
		},
	)
	return True


@jobs_group.command("offline")
@click.argument("job_id")
@click.pass_context
@handle_auth_errors("recruiter-jobs-offline")
def jobs_offline_cmd(ctx: click.Context, job_id: str) -> None:
	"""下线职位

	``boss agent stop`` 打开的停止开关会在请求平台之前拦住本命令。
	"""
	# 上下线是平台状态变更：停止开关打开时与向导 recruiter_jobs_offline 一样
	# 在派发前返回 CIRCUIT_BREAKER_OPEN（Issue #2612）。
	if blocked_by_recruiter_stop(
		ctx,
		"recruiter-jobs-offline",
		action="本次不会下线该职位",
		operator_note="停止开关打开时不要变更职位上下线状态",
		details={"job_id": job_id},
	):
		return
	# 空 job_id 无法命中任何职位，却会带着空参数发出一次上线状态变更请求。
	if not job_id.strip():
		list_cmd = hint_command(ctx, "hr jobs list")
		handle_error_output(
			ctx,
			"recruiter-jobs-offline",
			code="INVALID_PARAM",
			message=f"job_id 不能为空；先用 {list_cmd} 取到职位 ID",
			recovery_action=f"补上 job_id 后重试；职位 ID 可从 {list_cmd} 的结果中取到",
			hints={"next_actions": [list_cmd]},
		)
		return
	if reject_unencodable_params(ctx, "recruiter-jobs-offline", job_id=job_id):
		return
	data_dir = ctx.obj["data_dir"]
	logger = ctx.obj["logger"]

	auth = AuthManager(data_dir, logger=logger, platform=ctx.obj.get("platform", "zhipin"))
	with get_recruiter_platform_instance(ctx, auth) as platform:
		result = platform.job_offline(job_id)
		if not platform.is_success(result):
			if _emit_jobs_write_failure(ctx, platform, result, command="recruiter-jobs-offline", job_id=job_id):
				return
			handle_platform_error_output(
				ctx, "recruiter-jobs-offline", platform, result, fallback_message="职位下线失败"
			)
			return
		data = {"job_id": job_id, "message": "职位已下线"}
		# 上下线是成对动作：下线后 Agent 要能核对状态、或把职位重新上架；
		# 只回一句 message 时两条路径都没有可执行的后继命令。
		next_actions = [
			hint_command(ctx, "hr jobs list"),
			hint_command(ctx, f"hr jobs online {positional_hint(job_id)}"),
		]
		handle_output(
			ctx,
			"recruiter-jobs-offline",
			data,
			render=lambda d: render_action_result(d, title="hr jobs offline", next_steps=next_actions),
			hints={"next_actions": next_actions},
		)


@jobs_group.command("online")
@click.argument("job_id")
@click.pass_context
@handle_auth_errors("recruiter-jobs-online")
def jobs_online_cmd(ctx: click.Context, job_id: str) -> None:
	"""上线职位

	``boss agent stop`` 打开的停止开关会在请求平台之前拦住本命令。
	"""
	# 与 offline 同理，与向导 recruiter_jobs_online 同口径（Issue #2612）。
	if blocked_by_recruiter_stop(
		ctx,
		"recruiter-jobs-online",
		action="本次不会上线该职位",
		operator_note="停止开关打开时不要变更职位上下线状态",
		details={"job_id": job_id},
	):
		return
	# 与 offline 同理：空 job_id 的「上线」请求只会换来一次无意义的平台往返。
	if not job_id.strip():
		list_cmd = hint_command(ctx, "hr jobs list")
		handle_error_output(
			ctx,
			"recruiter-jobs-online",
			code="INVALID_PARAM",
			message=f"job_id 不能为空；先用 {list_cmd} 取到职位 ID",
			recovery_action=f"补上 job_id 后重试；职位 ID 可从 {list_cmd} 的结果中取到",
			hints={"next_actions": [list_cmd]},
		)
		return
	if reject_unencodable_params(ctx, "recruiter-jobs-online", job_id=job_id):
		return
	data_dir = ctx.obj["data_dir"]
	logger = ctx.obj["logger"]

	auth = AuthManager(data_dir, logger=logger, platform=ctx.obj.get("platform", "zhipin"))
	with get_recruiter_platform_instance(ctx, auth) as platform:
		result = platform.job_online(job_id)
		if not platform.is_success(result):
			if _emit_jobs_write_failure(ctx, platform, result, command="recruiter-jobs-online", job_id=job_id):
				return
			handle_platform_error_output(
				ctx, "recruiter-jobs-online", platform, result, fallback_message="职位上线失败"
			)
			return
		data = {"job_id": job_id, "message": "职位已上线"}
		next_actions = [
			hint_command(ctx, "hr jobs list"),
			hint_command(ctx, f"hr jobs offline {positional_hint(job_id)}"),
		]
		handle_output(
			ctx,
			"recruiter-jobs-online",
			data,
			render=lambda d: render_action_result(d, title="hr jobs online", next_steps=next_actions),
			hints={"next_actions": next_actions},
		)


@jobs_group.command("detail")
@click.argument("enc_job_id")
@click.pass_context
@handle_auth_errors("recruiter-jobs-detail")
def jobs_detail_cmd(ctx: click.Context, enc_job_id: str) -> None:
	"""查看职位详情（含完整 JD）"""
	if not enc_job_id.strip():
		list_cmd = hint_command(ctx, "hr jobs list")
		handle_error_output(
			ctx,
			"recruiter-jobs-detail",
			code="INVALID_PARAM",
			message=f"enc_job_id 不能为空；先用 {list_cmd} 取到职位 ID",
			recovery_action=f"补上 enc_job_id 后重试；编号可从 {list_cmd} 的结果中取到",
			hints={"next_actions": [list_cmd]},
		)
		return
	if reject_unencodable_params(ctx, "recruiter-jobs-detail", enc_job_id=enc_job_id):
		return
	data_dir = ctx.obj["data_dir"]
	logger = ctx.obj["logger"]

	auth = AuthManager(data_dir, logger=logger, platform=ctx.obj.get("platform", "zhipin"))
	with get_recruiter_platform_instance(ctx, auth) as platform:
		result = platform.job_detail(enc_job_id)
		if not platform.is_success(result):
			handle_platform_error_output(ctx, "recruiter-jobs-detail", platform, result, fallback_message="职位详情获取失败")
			return
		data = platform_data_dict(platform.unwrap_data(result))
		next_actions = [
			hint_command(ctx, f"hr jobs offline {positional_hint(enc_job_id)}"),
			hint_command(ctx, f"hr jobs online {positional_hint(enc_job_id)}"),
			hint_command(ctx, "hr jobs list"),
		]
		handle_output(
			ctx,
			"recruiter-jobs-detail",
			data,
			render=lambda d: _render_job_detail(d, next_steps=next_actions),
			hints={"next_actions": next_actions},
		)
