"""招聘者 — 向已有会话发送职位工作地点卡片。"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import click

from boss_agent_cli.api.client import RISK_ERROR_BY_CODE, PlatformRiskError
from boss_agent_cli.api.recruiter_client import RecruiterAuthError
from boss_agent_cli.api.request_budget import RequestBudgetExceeded
from boss_agent_cli.auth.manager import AuthManager, AuthRequired, TokenRefreshFailed
from boss_agent_cli.cache.store import CacheStore
from boss_agent_cli.commands._recruiter_platform import get_recruiter_platform_instance
from boss_agent_cli.compliance import require_compliance_allowed
from boss_agent_cli.commands.recruiter._hints import hint_command
from boss_agent_cli.commands.recruiter._stop_latch import blocked_by_recruiter_stop
from boss_agent_cli.services.candidate_actions import (
	candidate_action_provably_unsent,
	response_provably_unsent,
	was_provably_unsent,
)
from boss_agent_cli.display import (
	error_contract_for_code,
	handle_auth_errors,
	handle_error_output,
	handle_output,
	handle_platform_error_output,
	render_action_result,
	risk_error_contract,
)


class _TargetError(Exception):
	def __init__(self, reason: str) -> None:
		super().__init__(reason)
		self.reason = reason


def _cache_path(data_dir: Path) -> Path:
	return data_dir / "cache" / "boss_agent.db"


def _location_status(data_dir: Path, friend_id: int) -> str | None:
	path = _cache_path(data_dir)
	# 3.14 的 exists() / is_file() 会把权限错误吞成 False，重复发送守卫会把
	# 「读不到记录」当成「没有记录」（Issue #1839）。stat() 对悬空链接抛
	# FileNotFoundError、对其余 OSError 原样上抛。
	try:
		path.stat()
	except FileNotFoundError:
		return None
	except OSError as exc:
		if exc.filename is None:
			exc.filename = str(path)
		raise
	with CacheStore(path) as cache:
		return cache.location_send_status(friend_id)


def _release(ctx: click.Context, cache: CacheStore, friend_id: int, *, cause_code: str) -> bool:
	"""撤销确定未发出请求的预约；释放失败不再静默保留 pending（Issue #3111）。"""
	try:
		cache.release_location_send(friend_id)
		return True
	except Exception as exc:
		preview = hint_command(ctx, f"clean --pending-recruiter-location {friend_id} --dry-run")
		clean = hint_command(ctx, f"clean --pending-recruiter-location {friend_id}")
		is_risk = cause_code in RISK_ERROR_BY_CODE
		message = (
			"本次停止由平台风险触发；本地预约未释放，不要重试"
			if is_risk else "本次工作地点未发出，但本地预约未释放；不要直接重试"
		)
		local_action = f"先备份数据目录，用 {preview} 预览，再用 {clean} 只清理该会话的 pending 预约"
		details = {
			"friend_id": friend_id,
			"sent": False,
			"request_sent": False,
			"recorded": False,
			"outcome_unknown": False,
			"cause_code": cause_code,
			"release_error": type(exc).__name__,
			"local_claim_release_failed": True,
		}
		if is_risk:
			# 风控是硬边界：即使预约释放失败，信封也必须保留风控码与停止契约，
			# 本地清理只能作为补充指引（Issue #3111）。
			recovery, risk_hints = risk_error_contract(cause_code, ctx=ctx)
			_fail(
				ctx, code=cause_code, message=message, details=details,
				recovery_action=f"{recovery}；{local_action}",
				hints={
					**(risk_hints or {}),
					"operator_actions": [message, "不要刷新 Token、重新登录或换通道重试", local_action],
				},
			)
			return False
		_fail(
			ctx,
			code="LOCAL_STATE_WRITE_FAILED",
			message=message,
			details=details,
			recovery_action=local_action,
			hints={
				"operator_actions": [message, "清理后确认该会话尚未收到工作地点卡片，再重新执行"],
				"next_actions": [preview],
			},
		)
		return False


def _fail(
	ctx: click.Context,
	*,
	code: str,
	message: str,
	details: dict[str, Any] | None = None,
	recovery_action: str | None = None,
	hints: dict[str, Any] | None = None,
) -> None:
	recoverable, registered = error_contract_for_code(code)
	handle_error_output(
		ctx,
		"recruiter-location",
		code=code,
		message=message,
		recoverable=recoverable,
		recovery_action=recovery_action if recovery_action is not None else registered,
		details=details,
		hints=hints,
	)


def _duplicate_failure(ctx: click.Context, friend_id: int, status: str) -> None:
	chatmsg = hint_command(ctx, "hr chatmsg <friend_id>")
	details: dict[str, Any] = {"friend_id": friend_id, "sent": True if status == "sent" else None}
	hints = {"next_actions": [chatmsg]}
	if status == "sent":
		_fail(
			ctx,
			code="LOCATION_ALREADY_SENT",
			message="该会话已发送过工作地点，禁止重复发送",
			details=details,
			hints={**hints, "operator_actions": ["用聊天记录核对地点卡，不要删除本地记录后重发"]},
		)
		return
	_fail(
		ctx,
		code="LOCATION_RESULT_UNKNOWN",
		message="该会话的工作地点发送结果未确认，禁止自动重发",
		details=details,
		hints={**hints, "operator_actions": ["先在官方页面或聊天记录核对地点卡是否已发出，不要自动重发"]},
	)


_CODE_NUMBER_RE = re.compile(r"-?[0-9]+")


def _parse_response_number(value: Any) -> int | None:
	if isinstance(value, bool):
		return None
	if isinstance(value, int):
		return value
	if isinstance(value, str):
		text = value.strip()
		if text and len(text) <= 9 and _CODE_NUMBER_RE.fullmatch(text):
			return int(text)
	return None


def _response_status_is_normal(response: dict[str, Any]) -> bool:
	for key in ("status", "status_code"):
		if key not in response:
			continue
		status = _parse_response_number(response[key])
		if status is None or not 200 <= status < 300:
			return False
	return True


def _has_explicit_failure_code(response: Any) -> bool:
	"""响应体是否给出了明确的平台失败码。

	`code` 为 `null` / 布尔 / 空白串 / 非数值文本时，`parse_error()` 会兜成
	`UNKNOWN`，但这不能证明请求没有发出；此时必须保留预约（Issue #3279）。
	只有状态明确正常（缺失或 2xx）且 `code` 是明确的非零业务码时，才视为
	明确业务失败并允许释放预约。

	HTTP 5xx（`code` / `status` / `status_code` 任一）不是业务失败：服务端已收到
	请求但没能处理完，无法证明卡片没有发出。此前 `{"code": 500}` 被当成明确
	失败：释放预约 + 「重试」，跟随就会重发一次可能已生效的地点卡
	（Issue #3450，与 #3446 的写响应升级、#3279 的保留 pending 同口径）。
	限流（HTTP 429 / 业务码 9）、认证业务码 7 / 37 与 HTTP 401 同样不能证明
	写请求未发出，需要保守保留预约；负数与异常超大业务码也不属于明确业务失败。
	"""
	if not isinstance(response, dict):
		return False
	if not _response_status_is_normal(response):
		return False
	code = _parse_response_number(response.get("code"))
	if code is None or code <= 0:
		return False
	if code > 99999 or code in (7, 9, 37, 401, 429):
		return False
	return not 500 <= code < 600


def _friend_id_matches(item: dict[str, Any], friend_id: int) -> bool:
	"""会话条目是否属于 friend_id：逐个尝试非空标识键（Issue #1838）。

	``uid`` 键存在但值为 null 时旧的 ``get("uid", get("friendId"))`` 默认值
	不生效，``str(None)`` 匹配不上任何 ID，明明在 friendList 里也报
	CONTACT_NOT_FOUND。与 chat.py 的 ``_friend_id_for`` 同口径。
	"""
	for key in ("friendId", "friend_id", "uid", "gid"):
		value = item.get(key)
		if isinstance(value, bool) or value is None:
			continue
		if isinstance(value, int):
			if value == friend_id:
				return True
			continue
		if isinstance(value, str):
			try:
				if int(value.strip()) == friend_id:
					return True
			except ValueError:
				continue
	return False


def _target_from_detail(detail: dict[str, Any], friend_id: int) -> tuple[str | int, str, dict[str, Any]]:
	"""从本次 friend_detail 取出唯一会话。不用推荐卡片上的 securityId。"""
	data = detail.get("zpData")
	items = data.get("friendList") if isinstance(data, dict) else None
	items = items if isinstance(items, list) else []
	matches = [
		item
		for item in items
		if isinstance(item, dict) and _friend_id_matches(item, friend_id)
	]
	if len(matches) != 1:
		raise _TargetError("friend_not_found")
	friend = matches[0]
	security_id = friend.get("securityId")
	if not isinstance(security_id, str) or not security_id.strip():
		raise _TargetError("missing_security_id")
	job_id = friend.get("jobId")
	if isinstance(job_id, bool) or not isinstance(job_id, (str, int)):
		raise _TargetError("missing_job_id")
	if isinstance(job_id, str) and not job_id.strip():
		raise _TargetError("missing_job_id")
	if isinstance(job_id, int) and job_id <= 0:
		raise _TargetError("missing_job_id")
	return job_id, security_id, friend


def _reject_target(ctx: click.Context, friend_id: int, reason: str) -> None:
	chat_cmd = hint_command(ctx, "hr chat")
	details = {"friend_id": friend_id, "sent": False}
	if reason == "friend_not_found":
		_fail(
			ctx,
			code="CONTACT_NOT_FOUND",
			message="当前会话里没有这个候选人，未发送工作地点",
			details=details,
			recovery_action=f"用 {chat_cmd} 核对 friend_id 后重试",
			hints={"next_actions": [chat_cmd]},
		)
		return
	missing = "securityId" if reason == "missing_security_id" else "jobId"
	_fail(
		ctx,
		code="INVALID_PARAM",
		message=f"当前会话缺少{missing}，未发送工作地点；不会使用推荐卡片上的 securityId",
		details=details,
		recovery_action=f"用 {chat_cmd} 刷新沟通列表后重试；securityId 必须来自本次 friend_detail",
		hints={"next_actions": [chat_cmd]},
	)


@click.command("location")
@click.argument("friend_id", type=click.IntRange(min=1))
@click.option("--yes", is_flag=True, help="操作者已明确批准向该会话发送工作地点")
@click.option("--dry-run", is_flag=True, help="只预览目标，不请求平台、不写发送记录")
@click.pass_context
@handle_auth_errors("recruiter-location")
def location_cmd(ctx: click.Context, friend_id: int, yes: bool, dry_run: bool) -> None:
	"""向已有会话发送该职位的工作地点卡片。

	securityId 与内部 jobId 只从本次 friend_detail 读取。默认不发送：
	``--dry-run`` 只预览，``--yes`` 才发出。同一 friend_id 已发送或结果未知时拒绝。
	``boss agent stop`` 打开的停止开关会在任何请求之前拦住本命令。
	"""
	if not require_compliance_allowed(ctx, "recruiter-location"):
		return
	data_dir = Path(ctx.obj["data_dir"])
	base: dict[str, Any] = {"friend_id": friend_id, "sent": False}
	if blocked_by_recruiter_stop(
		ctx,
		"recruiter-location",
		action="本次不会发送工作地点",
		operator_note="停止开关打开时不要发送工作地点",
		retry_note="不要自动发送",
		details=base,
	):
		return
	previous = _location_status(data_dir, friend_id)
	if previous is not None:
		_duplicate_failure(ctx, friend_id, previous)
		return
	if dry_run:
		handle_output(
			ctx,
			"recruiter-location",
			{**base, "dry_run": True},
			render=lambda d: render_action_result(d, title="hr location", next_steps=[]),
			hints={
				"operator_actions": [
					"预览不会读取会话。核对候选人后才可加 --yes；"
					"securityId 与 jobId 取自当前会话的 friend_detail，不使用推荐卡片上的 securityId",
				],
			},
		)
		return
	if not yes:
		_fail(
			ctx,
			code="CONFIRMATION_REQUIRED",
			message="尚未获得操作者向该会话发送工作地点的明确批准",
			details=base,
		)
		return

	auth = AuthManager(data_dir, logger=ctx.obj["logger"], platform=ctx.obj.get("platform", "zhipin"))
	with get_recruiter_platform_instance(ctx, auth) as platform, CacheStore(_cache_path(data_dir)) as cache:
		auth.get_token()
		claimed = cache.claim_location_send(friend_id)
		if claimed is not None:
			_duplicate_failure(ctx, friend_id, claimed)
			return
		try:
			detail = platform.friend_detail([friend_id], retry=False)
		except (RequestBudgetExceeded, PlatformRiskError, AuthRequired, RecruiterAuthError, TokenRefreshFailed) as exc:
			if not _release(ctx, cache, friend_id, cause_code=getattr(exc, "code", type(exc).__name__)):
				return
			raise
		except NotImplementedError:
			if not _release(ctx, cache, friend_id, cause_code="NOT_SUPPORTED"):
				return
			_fail(ctx, code="NOT_SUPPORTED", message="当前平台不支持发送工作地点", details=base)
			return
		except Exception as exc:
			if not _release(ctx, cache, friend_id, cause_code=type(exc).__name__):
				return
			raise
		if not platform.is_success(detail):
			if not _release(ctx, cache, friend_id, cause_code=platform.parse_error(detail)[0]):
				return
			# friend_detail 是发送前唯一的只读预检，且预约已释放：地点卡请求没有
			# 发出。必须按只读契约输出，否则未识别响应 / 5xx 会被写语义改写成
			# 「结果未知」，让 Agent 去核对一个从未发生的发送（Issue #3446）。
			handle_platform_error_output(
				ctx,
				"recruiter-location",
				platform,
				detail,
				fallback_message="读取会话失败，未发送工作地点",
				read_only_operation=True,
			)
			return
		try:
			job_id, security_id, friend = _target_from_detail(detail, friend_id)
		except _TargetError as exc:
			if not _release(ctx, cache, friend_id, cause_code="INVALID_PARAM"):
				return
			_reject_target(ctx, friend_id, exc.reason)
			return
		try:
			result = platform.send_job_location(job_id=job_id, to_user_id=friend_id, security_id=security_id)
		except (AuthRequired, RecruiterAuthError, TokenRefreshFailed) as exc:
			if not _release(ctx, cache, friend_id, cause_code=getattr(exc, "code", type(exc).__name__)):
				return
			raise
		except PlatformRiskError:
			# 风控可能在请求已经发出后命中；保留 pending，后续调用必须按结果未知拦住（Issue #1644）。
			raise
		except RequestBudgetExceeded as exc:
			if was_provably_unsent(exc):
				if not _release(ctx, cache, friend_id, cause_code=exc.code):
					return
			raise
		except NotImplementedError:
			if not _release(ctx, cache, friend_id, cause_code="NOT_SUPPORTED"):
				return
			_fail(
				ctx,
				code="NOT_SUPPORTED",
				message="当前平台不支持发送工作地点",
				details={**base, "job_id": job_id},
			)
			return
		except Exception as exc:
			# 连接 / 代理 / 协议错误（以及编码失败）证明卡片请求未发出：释放
			# 预约并交给装饰器按可重试错误处理，避免一次断网永久锁死该会话
			# （Issue #2596）。可能已发出的传输错误仍保持结果未知。
			if candidate_action_provably_unsent(exc):
				if not _release(
					ctx, cache, friend_id,
					cause_code=getattr(exc, "code", type(exc).__name__),
				):
					return
				raise
			_fail(
				ctx,
				code="LOCATION_RESULT_UNKNOWN",
				message="工作地点是否已发出无法确认，禁止自动重发",
				details={**base, "sent": None, "job_id": job_id},
				hints={"next_actions": [hint_command(ctx, "hr chatmsg <friend_id>")]},
			)
			return
		result_status_normal = (
			_response_status_is_normal(result) if isinstance(result, dict) else True
		)
		if not platform.is_success(result) or not result_status_normal:
			code, _message = platform.parse_error(result)
			# 风控响应同样不能证明请求未发出；只有明确失败才释放预约（Issue #1644）。
			if code in RISK_ERROR_BY_CODE or code == "ACTION_UNCONFIRMED":
				handle_platform_error_output(
					ctx,
					"recruiter-location",
					platform,
					result,
					fallback_message="工作地点发送失败",
					write_response=True,
				)
				return
			# 状态异常、响应无明确业务失败码，或已派发写请求的网络错误没有
			# request_sent=False 证据时，无法判定送达结果：保留 pending，下一次
			# 调用由重复发送守卫拦住，不能边提示核对边删预约。
			provably_unsent = response_provably_unsent(result)
			if (
				not result_status_normal
				or (not _has_explicit_failure_code(result) and not provably_unsent)
				or (
					code in {"NETWORK_ERROR", "INTERNAL_ERROR"}
					and not provably_unsent
				)
			):
				_fail(
					ctx,
					code="LOCATION_RESULT_UNKNOWN",
					message="工作地点发送结果未确认，禁止自动重发",
					details={**base, "sent": None, "job_id": job_id},
					hints={
						"next_actions": [hint_command(ctx, "hr chatmsg <friend_id>")],
						"operator_actions": ["先在官方页面或聊天记录核对地点卡是否已发出，不要自动重发"],
					},
				)
				return
			if not _release(ctx, cache, friend_id, cause_code=code):
				return
			handle_platform_error_output(
				ctx,
				"recruiter-location",
				platform,
				result,
				fallback_message="工作地点发送失败",
				write_response=True,
			)
			return
		raw_name = friend.get("name")
		name = raw_name if isinstance(raw_name, str) else ""
		raw_job_name = friend.get("jobName")
		job_name = raw_job_name if isinstance(raw_job_name, str) else ""
		sent = {**base, "sent": True, "job_id": job_id, "job_name": job_name, "name": name}
		try:
			cache.record_location_send(friend_id, job_id=str(job_id))
		except Exception as exc:
			# 平台已确认发出，只是本地记账失败：不是结果未知；登记表的通用
			# 「核对是否生效」文案会误导 Agent 重发，这里改成跟进已发送卡片。
			chatmsg = hint_command(ctx, f"hr chatmsg {friend_id}")
			action = f"备份数据目录并检查本地状态；用 {chatmsg} 跟进这次已发出的工作地点，不要重复发送"
			_fail(
				ctx,
				code="LOCAL_STATE_WRITE_FAILED",
				message="工作地点已发出，但本地记录保存失败，禁止自动重发",
				details={
					**sent,
					"recorded": False,
					"outcome_unknown": False,
					"record_error": type(exc).__name__,
				},
				recovery_action=action,
				hints={
					"operator_actions": ["工作地点已发出，本地记录保存失败；不要重复发送", action],
					"next_actions": [chatmsg],
				},
			)
			return
		next_actions = [hint_command(ctx, f"hr chatmsg {friend_id}")]
		handle_output(
			ctx,
			"recruiter-location",
			sent,
			render=lambda d: render_action_result(d, title="hr location", next_steps=next_actions),
			hints={"next_actions": next_actions},
		)
