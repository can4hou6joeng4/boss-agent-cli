"""招聘者 — 推荐候选人与首次招呼。"""

from __future__ import annotations

from typing import Any

import click

from boss_agent_cli.api.browser_source import BrowserSourceUnavailable
from boss_agent_cli.api.client import PlatformRiskError
from boss_agent_cli.api.recruiter_client import RecruiterAuthError
from boss_agent_cli.api.request_budget import RequestBudgetExceeded
from boss_agent_cli.auth.manager import AuthManager, AuthRequired, TokenRefreshFailed
from boss_agent_cli.cache.store import CacheStore
from boss_agent_cli.compliance import require_compliance_allowed
from boss_agent_cli.commands._recruiter_platform import get_recruiter_platform_instance
from boss_agent_cli.commands._text_guard import reject_unencodable_params
from boss_agent_cli.commands.recruiter._hints import blank_option_names, hint_command
from boss_agent_cli.commands.recruiter._render import render_candidate_list
from boss_agent_cli.commands.recruiter._stop_latch import blocked_by_recruiter_stop
from boss_agent_cli.display import (
	RISK_ERROR_CONTRACTS,
	handle_auth_errors,
	handle_error_output,
	handle_output,
	handle_platform_error_output,
	risk_error_contract,
	shell_argument,
	render_action_result,
)
from boss_agent_cli.services.candidate_actions import (
	candidate_action_provably_unsent,
	classify_platform_response,
	response_provably_unsent,
)
from boss_agent_cli.services.pagination import (
	UNKNOWN_HAS_MORE_OPERATOR_ACTION,
	dict_rows_from,
	list_pagination,
	page_can_advance,
)


@click.command("recommendations")
@click.option("--job-id", required=True, help="招聘职位的加密 ID")
@click.option("--page", default=1, type=click.IntRange(min=1), help="页码")
@click.pass_context
@handle_auth_errors("recruiter-recommendations")
def recommendations_cmd(ctx: click.Context, job_id: str, page: int) -> None:
	"""读取推荐牛人完整卡片和首次开聊参数。"""
	if not require_compliance_allowed(ctx, "recruiter-recommendations"):
		return
	if not job_id.strip():
		# 空职位 ID 命中不了任何职位，却会带着空参数向平台发一次请求（Issue #1782）。
		list_cmd = hint_command(ctx, "hr jobs list")
		handle_error_output(
			ctx,
			"recruiter-recommendations",
			code="INVALID_PARAM",
			message=f"--job-id 不能为空；先用 {list_cmd} 取到职位 ID",
			recovery_action=f"补上 --job-id 后重试；职位 ID 可从 {list_cmd} 的结果中取到",
			hints={"next_actions": [list_cmd]},
		)
		return
	auth = AuthManager(ctx.obj["data_dir"], logger=ctx.obj["logger"], platform=ctx.obj.get("platform", "zhipin"))
	with get_recruiter_platform_instance(ctx, auth) as platform:
		result = platform.recommend_geeks(job_id, page=page)
		if not platform.is_success(result):
			handle_platform_error_output(ctx, "recruiter-recommendations", platform, result, fallback_message="推荐牛人获取失败")
			return
		data = platform.unwrap_data(result) or {}
		# 与 render_candidate_list 共用同一份提取口径：非对象元素不渲染、顶层
		# 列表照常渲染，total 才是本次实际渲染的行数（Issue #3034、#3037）。
		pagination = list_pagination(
			data, page=page, rows=dict_rows_from(data, "geekList", "items", "list", "result")
		)
		next_actions = [
			hint_command(
				ctx,
				"hr greet --geek-id <geek_id> --job-id <id> --expect-id <id> --lid <id> "
				"--security-id <id> --message <话术> --dry-run",
			),
		]
		if pagination["has_more"] is True and page_can_advance(pagination):
			next_actions.append(
				hint_command(
					ctx,
					f"hr recommendations --job-id {shell_argument(job_id)} --page {pagination['page'] + 1}",
				)
			)
		operator_actions = ["先 dry-run 预览候选人和话术，由操作者确认后去掉 --dry-run 并加 --yes 再发送"]
		if pagination["has_more"] is None:
			operator_actions.append(UNKNOWN_HAS_MORE_OPERATOR_ACTION)
		handle_output(
			ctx, "recruiter-recommendations", data,
			render=lambda d: render_candidate_list(d, title="hr recommendations", next_steps=next_actions),
			pagination=pagination,
			hints={"next_actions": next_actions, "operator_actions": operator_actions},
		)


def _send_error(ctx: click.Context, *, code: str, job_id: str, details: dict[str, Any]) -> None:
	"""保留发送状态并停止工作流，禁止把写失败解释为自动重发。"""
	check = hint_command(ctx, f"hr chat --job-id {shell_argument(job_id)}")
	message = "招呼已发出，但本地状态保存失败；停止后续建联" if details.get("sent") else "首次招呼未确认成功；停止发送并核对会话"
	if code == "ALREADY_GREETED":
		message = "该候选人在此职位下已发送过招呼，禁止重复发送"
	if code == "GREET_LIMIT":
		message = str(details.get("platform_message") or "该职位的主动沟通权益已用完，本次未发送")
		action = "停止该职位的新招呼，等待平台权益恢复；不要自动重发本次招呼"
		hints = {"operator_actions": [action]}
	elif code == "LOCAL_STATE_WRITE_FAILED":
		if details.get("sent") is True:
			# 平台已确认招呼发出，本地记账失败：不能再要求核对「是否已建立会话」。
			action = f"备份数据目录并检查本地状态；用 {check} 跟进这次已发出的招呼，不要重复发送"
			hints = {
				"operator_actions": [message, action],
				"next_actions": [check],
			}
		else:
			# 请求未发出 / 平台明确拒绝，但 pending 没删掉：给出精确清理入口，
			# 不用 --all 波及已发送记录与其他动作（Issue #3110）。
			geek_id = str(details.get("geek_id") or "<geek_id>")
			preview = hint_command(
				ctx,
				f"clean --pending-recruiter-greet {shell_argument(geek_id)} {shell_argument(job_id)} --dry-run",
			)
			clean = hint_command(
				ctx,
				f"clean --pending-recruiter-greet {shell_argument(geek_id)} {shell_argument(job_id)}",
			)
			message = "本次招呼未发出或未成功，但本地预约未释放；不要直接重试"
			action = f"先备份数据目录，用 {preview} 预览，再用 {clean} 只清理该候选人的 pending 预约"
			hints = {
				"operator_actions": [message, "清理后确认该候选人尚未收到招呼，再重新执行"],
				"next_actions": [preview],
			}
	elif code in RISK_ERROR_CONTRACTS:
		# 风控码（含环境风险与本地风险锁）统一取登记表的停止指引；
		# 命令自身的「不要重发本次招呼」作为操作者补充，不覆盖机器可读的 next_actions。
		recovery, risk_hints = risk_error_contract(code, ctx=ctx)
		action = f"{recovery}；不要自动重发本次招呼"
		hints = {
			**(risk_hints or {}),
			"operator_actions": [action, "不要刷新 Token、重新登录或换通道重试该请求"],
		}
	else:
		action = f"先用 {check} 确认该候选人会话是否已建立；不要自动重发"
		hints = {"operator_actions": [message, action], "next_actions": [check]}
	handle_error_output(
		ctx, "recruiter-greet", code=code, message=message, recoverable=False,
		recovery_action=action, details=details, hints=hints,
	)


def _release_unsent_reservation(
	ctx: click.Context, cache: CacheStore, geek_id: str, job_id: str, *, cause_code: str
) -> bool:
	"""撤销确定未发出请求的预约；释放失败时暴露本地状态错误（Issue #3110）。

	pending 没有 TTL；吞掉释放失败会让一次瞬态预算 / 通道故障把候选人永久锁成
	「结果未知」。这里按 candidate 侧 #2315/#2944/#2971 的语义收口：请求未产生
	平台记录，但预约仍在，必须给不可重试的恢复指引。
	"""
	try:
		cache.release_recruiter_greet(geek_id, job_id)
		return True
	except Exception as exc:
		# 请求已经证明没有发出，但 pending 仍在：以不可重试的本地状态错误收口，
		# 恢复指引只清这一行预约，不替操作者做批量删除或直接重发（Issue #3110）。
		_send_error(
			ctx, code="LOCAL_STATE_WRITE_FAILED", job_id=job_id,
			details={
				"geek_id": geek_id,
				"job_id": job_id,
				"sent": False,
				"request_sent": False,
				"recorded": False,
				"outcome_unknown": False,
				"cause_code": cause_code,
				"release_error": type(exc).__name__,
			},
		)
		return False


@click.command("greet")
@click.option("--geek-id", required=True, help="recommendations 返回的 encryptGeekId")
@click.option("--job-id", required=True, help="recommendations 返回的 encryptJobId")
@click.option("--expect-id", required=True, help="recommendations 返回的 expectId")
@click.option("--lid", required=True, help="recommendations 返回的 lid")
@click.option("--security-id", required=True, help="recommendations 返回的 securityId")
@click.option("--suid", default="", help="可选 suid；当前推荐接口通常为空")
@click.option("--message", required=True, help="首次招呼内容")
@click.option("--yes", is_flag=True, help="操作者已明确批准此候选人和话术")
@click.option("--dry-run", is_flag=True, help="只预览候选人和话术，不发送")
@click.pass_context
@handle_auth_errors("recruiter-greet")
def greet_cmd(
	ctx: click.Context,
	geek_id: str,
	job_id: str,
	expect_id: str,
	lid: str,
	security_id: str,
	suid: str,
	message: str,
	yes: bool,
	dry_run: bool,
) -> None:
	"""建立候选人会话并发送首次招呼。

	``boss agent stop`` 打开的停止开关会在建会话和发送之前拦住本命令。
	"""
	if not require_compliance_allowed(ctx, "recruiter-greet"):
		return
	data: dict[str, Any] = {"geek_id": geek_id, "job_id": job_id, "sent": False}
	# 首次招呼是自动化里最典型的外呼写请求：停止开关打开时在取凭据、写预约
	# 记录和任何平台请求之前拦住（与向导 _write_call 同口径，Issue #2612）。
	if blocked_by_recruiter_stop(
		ctx,
		"recruiter-greet",
		action="本次不会发送首次招呼",
		operator_note="停止开关打开时不要向候选人发送招呼",
		details=data,
	):
		return
	# lid 是访问上下文而非目标标识：平台可能给空值，schema 也允许空串（Issue #2789）。
	blank = blank_option_names(geek_id=geek_id, job_id=job_id, expect_id=expect_id, security_id=security_id)
	if blank:
		# 首次招呼是不可逆写入：空 ID 不能发给平台，也不能以空键写下预约 / 已发送记录
		# （Issue #1782）。必须排在取凭据与 claim 之前，dry-run 同样拒绝。
		rec_cmd = hint_command(ctx, "hr recommendations --job-id <job_id>")
		handle_error_output(
			ctx,
			"recruiter-greet",
			code="INVALID_PARAM",
			message=f"{' / '.join(blank)} 不能为空",
			recovery_action=f"用 {rec_cmd} 取到候选人的开聊参数后重试",
			hints={"next_actions": [rec_cmd]},
		)
		return
	if not message.strip():
		rec_cmd = hint_command(ctx, f"hr recommendations --job-id {shell_argument(job_id)}")
		handle_error_output(
			ctx,
			"recruiter-greet",
			code="INVALID_PARAM",
			message="首次招呼内容不能为空",
			recovery_action=f"补上首次招呼内容后重试；候选人与职位可用 {rec_cmd} 核对",
			hints={"next_actions": [rec_cmd]},
		)
		return
	# 招呼标识与正文都会进平台请求：孤立代理项在编码阶段才失败，入口先按
	# 参数错误拒绝，避免预约一个从未发出的写请求（Issue #2596）。
	if reject_unencodable_params(
		ctx,
		"recruiter-greet",
		geek_id=geek_id,
		job_id=job_id,
		expect_id=expect_id,
		lid=lid,
		security_id=security_id,
		suid=suid,
		message=message,
	):
		return
	if dry_run:
		operator_actions = ["核对候选人和话术；明确批准后才可加 --yes 发送"]
		handle_output(
			ctx, "recruiter-greet", {**data, "dry_run": True, "message": message},
			render=lambda d: render_action_result(d, title="hr greet", next_steps=[]),
			hints={"operator_actions": operator_actions},
		)
		return
	if not yes:
		handle_error_output(
			ctx, "recruiter-greet", code="CONFIRMATION_REQUIRED",
			message="尚未获得操作者对该候选人和话术的明确批准", recoverable=True,
			recovery_action="确认候选人和话术后重新执行并加 --yes",
		)
		return
	auth = AuthManager(ctx.obj["data_dir"], logger=ctx.obj["logger"], platform=ctx.obj.get("platform", "zhipin"))
	with get_recruiter_platform_instance(ctx, auth) as platform, CacheStore(ctx.obj["data_dir"] / "cache" / "boss_agent.db") as cache:
		auth.get_token()
		previous = cache.claim_recruiter_greet(geek_id, job_id)
		if previous is not None:
			data["sent"] = True if previous == "sent" else False if previous == "quota_limited" else None
			code = "ALREADY_GREETED" if previous == "sent" else "GREET_LIMIT" if previous == "quota_limited" else "GREET_RESULT_UNKNOWN"
			_send_error(ctx, code=code, job_id=job_id, details=data)
			return
		# 预约后即使进程退出也不自动再发；通用异常处理不得把写失败提示为“重试”。
		data["sent"] = None
		try:
			result = platform.start_chat(
				geek_id=geek_id, job_id=job_id, expect_id=expect_id, lid=lid,
				security_id=security_id, message=message, suid=suid,
			)
		except PlatformRiskError as exc:
			# 按基类捕获：EnvironmentRiskError / EnvironmentRiskLockedError 与
			# AccountRiskError 平级，只捕账号风控会把环境风控误报成结果未知。
			_send_error(ctx, code=exc.code, job_id=job_id, details=data)
			return
		except BrowserSourceUnavailable as exc:
			# 通道全部不可用意味着请求从未发出：撤销预约后交给装饰器按来源政策输出指引；
			# 保留 pending 会让修正通道后的重试被误判成「结果未知」。
			if not _release_unsent_reservation(
				ctx, cache, geek_id, job_id, cause_code=exc.code
			):
				return
			raise
		except TokenRefreshFailed:
			_send_error(ctx, code="TOKEN_REFRESH_FAILED", job_id=job_id, details=data)
			return
		except (AuthRequired, RecruiterAuthError):
			_send_error(ctx, code="AUTH_REQUIRED", job_id=job_id, details=data)
			return
		except RequestBudgetExceeded as exc:
			# 预算/时限只在调度前抛出（request_sent=False）：请求没有发出，撤销预约，
			# 否则一次瞬态预算耗尽就会把该候选人永久锁成「结果未知」。停止契约由装饰器输出。
			if not _release_unsent_reservation(
				ctx, cache, geek_id, job_id, cause_code=exc.code
			):
				return
			raise
		except Exception as exc:
			# 连接 / 代理 / 协议错误与编码失败都证明请求未发出：释放预约后交给
			# 装饰器按 NETWORK_ERROR / INVALID_PARAM 收口，不能永久挡住重试
			# （Issue #2596）。其余异常仍按不可逆写入的结果未知处理。
			if candidate_action_provably_unsent(exc):
				if not _release_unsent_reservation(
					ctx, cache, geek_id, job_id,
					cause_code=getattr(exc, "code", type(exc).__name__),
				):
					return
				raise
			_send_error(ctx, code="GREET_RESULT_UNKNOWN", job_id=job_id, details=data)
			return
		if not platform.is_success(result):
			code, platform_message = platform.parse_error(result)
			if code not in RISK_ERROR_CONTRACTS:
				# 风控码的平台原文可能带临时凭据，不落 details；GREET_LIMIT 等仍需原样诊断。
				data["platform_message"] = platform_message
			if type(result.get("code")) is int:
				data["platform_code"] = result["code"]
			if code == "GREET_LIMIT":
				data["sent"] = False
				try:
					cache.record_recruiter_greet(geek_id, job_id, status="quota_limited")
				except Exception as exc:
					# 平台明确拒绝，但 quota_limited 没记上：下一次调用会被残留
					# pending 拦成「结果未知」。与请求未发出的释放失败同口径收口。
					_send_error(
						ctx, code="LOCAL_STATE_WRITE_FAILED", job_id=job_id,
						details={
							**data, "geek_id": geek_id, "request_sent": False,
							"recorded": False, "outcome_unknown": False,
							"cause_code": code, "record_error": type(exc).__name__,
						},
					)
					return
			elif code not in RISK_ERROR_CONTRACTS and classify_platform_response(platform, result) == "retryable":
				# 平台明确拒绝说明没有产生会话；未释放的 pending 无 TTL，会让
				# 下一次调用被误判成结果未知并永久挡住（Issue #3290）。风险响应
				# 与结果未知响应保持既有硬边界，不在这里释放。
				if not _release_unsent_reservation(
					ctx, cache, geek_id, job_id, cause_code=code
				):
					return
			# 客户端留下严格 ``request_sent=False`` 证据（浏览器写出前中断）：预约已
			# 由上面的 retryable 分支释放，信封也必须同口径报可重试的只读错误，
			# 不能说「不要自动重发」（Issue #3460，与求职者侧 greet / apply 的 #3331 同口径）。
			if response_provably_unsent(result) and code in {"NETWORK_ERROR", "UNKNOWN"}:
				handle_platform_error_output(
					ctx, "recruiter-greet", platform, result, fallback_message="首次招呼未发出"
				)
				return
			# 内嵌 5xx（``{"code": 500}`` / ``{"status": 502}``）与未识别响应都只能
			# 归为 ``NETWORK_ERROR`` / ``UNKNOWN``：服务端已收到招呼请求，无法证明动作
			# 没有生效。保留 ``NETWORK_ERROR`` 而信封写死 ``recoverable=false``，会让
			# code 说可重试、信封说不可恢复且缺 ``replay_safe=false``，Agent 按错误码
			# 重试就是重放（Issue #3460，与 #3446 / #3458 同口径）。客户端证明未发出
			# 时保持可重试。
			if code == "NETWORK_ERROR" and not response_provably_unsent(result):
				code = "GREET_RESULT_UNKNOWN"
			_send_error(ctx, code=code if code != "UNKNOWN" else "GREET_RESULT_UNKNOWN", job_id=job_id, details=data)
			return
		data["sent"] = True
		try:
			cache.record_recruiter_greet(geek_id, job_id)
		except Exception as exc:
			# 平台已确认发出，只是本地记账失败：不是「结果未知」，禁止重发。
			_send_error(
				ctx, code="LOCAL_STATE_WRITE_FAILED", job_id=job_id,
				details={
					**data, "geek_id": geek_id, "recorded": False,
					"outcome_unknown": False, "record_error": type(exc).__name__,
				},
			)
			return
		# 招呼发出后 Agent 需要回到沟通列表跟进候选人：成功信封原先没有 hints，
		# 终端也不渲染任何内容，整条链在「已发送」处断掉。
		next_actions = [
			hint_command(ctx, "hr chat"),
			hint_command(ctx, "hr last-messages"),
		]
		handle_output(
			ctx, "recruiter-greet", data,
			render=lambda d: render_action_result(d, title="hr greet", next_steps=next_actions),
			hints={"next_actions": next_actions},
		)
