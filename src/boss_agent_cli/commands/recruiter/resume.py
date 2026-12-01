"""招聘者 — 候选人简历查看与联系方式交换。"""
import click

from boss_agent_cli.api.client import PlatformRiskError
from boss_agent_cli.api.recruiter_client import RecruiterAuthError
from boss_agent_cli.api.request_budget import RequestBudgetExceeded
from boss_agent_cli.auth.manager import AuthManager, AuthRequired, TokenRefreshFailed
from boss_agent_cli.compliance import require_compliance_allowed
from boss_agent_cli.commands._recruiter_platform import get_recruiter_platform_instance
from boss_agent_cli.commands._text_guard import reject_unencodable_params
from boss_agent_cli.services.candidate_actions import response_provably_unsent, was_provably_unsent
from boss_agent_cli.services.resume_parser import parse_resume
from boss_agent_cli.commands.recruiter._hints import hint_command
from boss_agent_cli.commands.recruiter._render import render_resume
from boss_agent_cli.commands.recruiter._stop_latch import blocked_by_recruiter_stop
from boss_agent_cli.display import (
	error_contract_for_code,
	handle_auth_errors,
	handle_error_output,
	handle_output,
	handle_platform_error_output,
)


@click.command("resume")
@click.argument("geek_id", required=False)
@click.option("--job-id", default="", help="职位 ID")
@click.option("--security-id", default=None, help="安全 ID")
@click.option("--exchange", "exchange_contact", is_flag=True, default=False, help="请求交换联系方式")
@click.option("--type", "exchange_type", default="phone", type=click.Choice(["phone", "wechat"]), help="交换类型：phone=手机号 / wechat=微信")
@click.option("--uid", default=None, type=int, help="已弃用：旧的交换联系方式参数，当前被忽略；请改用 --friend-id")
@click.option("--gid", default=None, type=int, help="已弃用：旧的交换联系方式参数，当前被忽略；请改用 --friend-id")
@click.option("--friend-id", default=None, type=click.IntRange(min=1), help="候选人 friendId（交换联系方式新路径; issue #217）")
@click.option("--raw", "show_raw", is_flag=True, default=False, help="输出原始 API 数据（不解析）")
@click.pass_context
@handle_auth_errors("recruiter-resume")
def resume_cmd(ctx: click.Context, geek_id: str | None, job_id: str, security_id: str | None, exchange_contact: bool, exchange_type: str, uid: int | None, gid: int | None, friend_id: int | None, show_raw: bool) -> None:
	"""查看候选人简历或请求交换联系方式。

	在线简历的 geek_id 使用候选人 encryptGeekId（请求参数 uid），
	--job-id 使用 encryptJobId（请求参数 encryptJid）。

	``boss agent stop`` 打开的停止开关会在查看简历与交换联系方式之前拦住本命令。
	"""
	if not require_compliance_allowed(ctx, "recruiter-resume"):
		return

	# 联系方式交换是写请求；查看简历的 boss_view_geek 端点声明 effect: unknown、
	# 不可重放，向导侧同样按写动作拦截。两种模式都先过停止闩锁（Issue #2612）。
	if blocked_by_recruiter_stop(
		ctx,
		"recruiter-resume",
		action="本次不会查看简历或交换联系方式",
		operator_note="停止开关打开时不要查看候选人简历或发起联系方式交换",
		details={"friend_id": friend_id} if friend_id is not None else None,
	):
		return

	# view_geek 把这些标识原样拼进 httpx 查询参数：不可编码的字符会在发送
	# 阶段失败，入口先按参数错误拒绝（Issue #2533）。
	if reject_unencodable_params(
		ctx, "recruiter-resume", geek_id=geek_id, job_id=job_id, security_id=security_id
	):
		return

	data_dir = ctx.obj["data_dir"]
	logger = ctx.obj["logger"]

	auth = AuthManager(data_dir, logger=logger, platform=ctx.obj.get("platform", "zhipin"))
	with get_recruiter_platform_instance(ctx, auth) as platform:
		if exchange_contact:
			# issue #217 修复路径：只要 friend_id 即可，不再要求占位 geek_id。
			# 旧的 uid/gid/jobId 路径已 121 弃用，保留参数仅作过渡兼容。
			if friend_id is None:
				chat_cmd = hint_command(ctx, "hr chat")
				handle_error_output(
					ctx, "recruiter-resume",
					code="INVALID_PARAM",
					message="交换联系方式需要 --friend-id 参数（从 hr chat 获取）",
					recoverable=False,
					recovery_action=f"用 {chat_cmd} 取到候选人的 friendId，再补 --friend-id 重试",
					hints={"next_actions": [chat_cmd]},
				)
				return
			type_id = 2 if exchange_type == "wechat" else 1
			try:
				result = platform.exchange_request_by_friend(friend_id, exchange_type=type_id)
			except NotImplementedError:
				recoverable, recovery_action = error_contract_for_code("NOT_SUPPORTED")
				handle_error_output(
					ctx, "recruiter-resume",
					code="NOT_SUPPORTED",
					message="当前平台不支持交换联系方式",
					recoverable=recoverable,
					recovery_action=recovery_action,
					details={"friend_id": friend_id},
				)
				return
			except (AuthRequired, RecruiterAuthError, TokenRefreshFailed, PlatformRiskError, RequestBudgetExceeded):
				# 登录 / 风控 / 预算各有登记表契约，交给装饰器统一输出。
				raise
			except Exception as exc:
				# 联系方式交换是写请求：读超时等无法证明未发出的异常不能建议
				# 重试（Issue #3289），与 hr request-resume 同口径保留结果未知。
				if was_provably_unsent(exc):
					raise
				chatmsg = hint_command(ctx, f"hr chatmsg {friend_id}")
				recoverable, _registered = error_contract_for_code("ACTION_UNCONFIRMED")
				handle_error_output(
					ctx, "recruiter-resume",
					code="ACTION_UNCONFIRMED",
					message="联系方式交换请求是否已发出无法确认，禁止自动重试",
					recoverable=recoverable,
					recovery_action=f"动作可能已生效，请先 {chatmsg} 核实，勿直接重试",
					details={"friend_id": friend_id, "requested": None},
					hints={
						"next_actions": [chatmsg],
						"operator_actions": ["先在平台官方页面核对该会话是否出现联系方式交换请求，不要直接重试"],
					},
				)
				return
			if not platform.is_success(result):
				if isinstance(result, dict) and result.get("__cli_error_stage__") == "precheck":
					# 聊天页写动作之前的 friend_detail 读取失败：交换请求根本没有
					# 发出，按只读契约输出，限流 / 5xx 可重试（Issue #3446）。
					handle_platform_error_output(
						ctx, "recruiter-resume", platform, result,
						fallback_message="读取会话失败，未发送联系方式交换请求",
						read_only_operation=True,
					)
					return
				handle_platform_error_output(
					ctx, "recruiter-resume", platform, result,
					fallback_message="联系方式交换请求失败",
					read_only_operation=False,
					write_response=True,
				)
				return
			data = platform.unwrap_data(result)
			if not isinstance(data, dict):
				data = {}
			data["message"] = "联系方式交换请求已发送"
		elif geek_id and geek_id.strip() and security_id and security_id.strip() and job_id.strip():
			result = platform.view_geek(geek_id, job_id, security_id=security_id)
			if not platform.is_success(result):
				# boss_view_geek 声明 effect: unknown、replay_safe: false，向导侧同样按写
				# 动作派发：未识别响应不能归一成可重试的 NETWORK_ERROR，否则 Agent 会重放
				# 一次可能已消耗查看额度、结果未知的请求（Issue #3443，与 #1605 同口径）。
				# 内嵌 5xx 同理：请求已送达服务端，结果未知，不能给「重试」指引，且重复
				# 查看会再消耗一次查看额度（Issue #3446）。客户端已证明未发出时不升级。
				error_code, _error_message = platform.parse_error(result)
				if error_code in ("ACTION_UNCONFIRMED", "NETWORK_ERROR") and not response_provably_unsent(result):
					applications_cmd = hint_command(ctx, "hr applications")
					recoverable, _registered = error_contract_for_code("ACTION_UNCONFIRMED")
					handle_error_output(
						ctx, "recruiter-resume",
						code="ACTION_UNCONFIRMED",
						message="简历查看结果未确认；请求可能已生效，请先核对，勿直接重试",
						recoverable=recoverable,
						recovery_action=(
							f"动作可能已生效：先用 {applications_cmd} 核对候选人进度，不要直接重试；"
							"重复查看会再次消耗查看额度"
						),
						details={"geek_id": geek_id, "job_id": job_id, "outcome_unknown": True, "replay_safe": False},
						hints={
							"next_actions": [applications_cmd],
							"operator_actions": [
								"先在 BOSS 直聘官方页面确认该候选人的简历是否已打开；"
								"确认前不要重新查看，重复查看会再次消耗查看额度"
							],
						},
					)
					return
				handle_platform_error_output(
					ctx, "recruiter-resume", platform, result,
					fallback_message="候选人简历获取失败",
					read_only_operation=False,
				)
				return
			data = result if show_raw else parse_resume(result)
		else:
			# 按实际缺失项生成提示：漏了位置参数 geek_id 时仍让人补
			# --job-id / --security-id，Agent 会拿同一组参数重试循环
			# （Issue #2069）。
			apps_cmd = hint_command(ctx, "hr applications")
			candidates_cmd = hint_command(ctx, "hr candidates")
			missing: list[str] = []
			sources: list[str] = []
			if not (geek_id and geek_id.strip()):
				missing.append("geek_id")
				sources.append(f"geek_id 可从 {candidates_cmd} 的结果中取到")
			job_missing = not job_id.strip()
			security_missing = not (security_id and security_id.strip())
			if job_missing:
				missing.append("--job-id")
			if security_missing:
				missing.append("--security-id")
			if job_missing or security_missing:
				sources.append(f"--job-id 与 --security-id 可从 {apps_cmd} 的结果中取到")
			# --friend-id 只服务于「交换联系方式」路径；给出它却漏了 --exchange 时
			# 要直接点明缺的开关，而不是让 Agent 去补查看简历的参数原地打转
			# （Issue #2899）。
			exchange_hint = (
				hint_command(ctx, f"hr resume --friend-id {friend_id} --exchange")
				if friend_id is not None and not exchange_contact
				else None
			)
			message = f"查看简历缺少参数：{', '.join(missing)}"
			recovery_action = f"补上 {' 与 '.join(missing)} 后重试；{'；'.join(sources)}"
			next_actions = [apps_cmd if (job_missing or security_missing) else candidates_cmd]
			if exchange_hint is not None:
				message += "；已提供 --friend-id，如需交换联系方式请加 --exchange"
				recovery_action = f"如需交换联系方式，执行 {exchange_hint}；否则{recovery_action}"
				next_actions.insert(0, exchange_hint)
			handle_error_output(
				ctx, "recruiter-resume",
				code="INVALID_PARAM",
				message=message,
				recoverable=False,
				recovery_action=recovery_action,
				hints={"next_actions": next_actions},
			)
			return

		next_actions = [hint_command(ctx, "hr applications")]
		hints: dict[str, list[str]] = {"next_actions": next_actions}
		if friend_id is not None and not exchange_contact:
			# --friend-id 只服务于交换路径：参数齐全时也不能静默吞掉它。
			# 保持查看简历的成功契约，但把真正的后续动作递给 Agent / 真人
			# （Issue #2905）。
			exchange_hint = hint_command(ctx, f"hr resume --friend-id {friend_id} --exchange")
			next_actions.insert(0, exchange_hint)
			hints["operator_actions"] = [
				f"本次只查看了简历，--friend-id {friend_id} 未用于交换联系方式；如需交换请执行 {exchange_hint}"
			]
		handle_output(
			ctx, "recruiter-resume", data,
			render=lambda d: render_resume(d, title="hr resume", next_steps=next_actions),
			hints=hints,
		)
