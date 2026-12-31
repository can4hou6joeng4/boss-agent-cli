import sqlite3
from typing import Any

import click

from boss_agent_cli.api.client import AuthError, PlatformRiskError
from boss_agent_cli.api.proxy import ProxyConfigurationError
from boss_agent_cli.api.request_budget import RequestBudgetExceeded
from boss_agent_cli.auth.manager import AuthManager, AuthRequired, TokenRefreshFailed
from boss_agent_cli.cache.store import CacheBusyError, CacheDatabaseInvalid, is_cache_busy_error
from boss_agent_cli.commands._platform import get_platform_instance
from boss_agent_cli.display import (
	INTERNAL_ERROR_TYPES,
	auth_required_hints,
	boss_command_for_ctx,
	error_contract_for_code,
	handle_browser_kernel_missing,
	handle_browser_start_failed,
	handle_error_output,
	handle_not_supported,
	handle_output,
	handle_platform_error_output,
	login_action_for_ctx,
	platform_error_contract,
	render_sectioned_record,
	risk_error_message,
)
from boss_agent_cli.services.browser_runtime import BrowserStartupError, is_browser_kernel_missing
from boss_agent_cli.services.pagination import MAX_TRUSTED_PAGE, UNKNOWN_HAS_MORE_OPERATOR_ACTION, clamp_trusted, list_pagination, rows_from, page_can_advance

_USER_PII_KEYS = ("name", "email", "phone", "avatar")


def _hint_command(ctx: click.Context, command: str) -> str:
	"""个人记录的翻页与后继操作沿用当前账号的数据目录。"""
	return boss_command_for_ctx(ctx, command, include_data_dir=True)


def _redact_user_pii(user: dict[str, Any]) -> dict[str, Any]:
	"""掩码个人信息出口：姓名 / 邮箱 / 手机号 / 头像不进入成功信封与终端。

	出口脱敏只按凭据类键名匹配，``name`` / ``phone`` / ``email`` 这类正常业务
	字段会原样回显；把 ``name`` 加进全局敏感键又会误伤职位与联系人。因此只在
	``me`` 组装个人资料时显式掩码。``identity`` 是平台身份枚举，保留原类型供
	Agent 判断求职者 / 招聘者侧（与 ``hr whoami`` 同口径）。

	空值保持空串：平台没返回该字段时不能伪装成「有值但被隐藏」。需要完整值
	请走受控导出流程，CLI 只读命令不提供明文个人资料。
	"""
	redacted = dict(user)
	for key in _USER_PII_KEYS:
		value = redacted.get(key)
		# 空白串与缺失同口径：平台没给值时不伪装成「有值但被隐藏」。
		if value is not None and not (isinstance(value, str) and not value.strip()):
			redacted[key] = "[REDACTED]"
	return redacted


@click.command("me")
@click.option("--section", default=None, type=click.Choice(["user", "resume", "expect", "deliver"]),
	help="只获取指定部分（不指定则获取全部）")
@click.option("--deliver-page", default=1, type=click.IntRange(min=1, max=MAX_TRUSTED_PAGE), help="投递记录页码")
@click.pass_context
def me_cmd(ctx: click.Context, section: str | None, deliver_page: int) -> None:
	"""获取当前登录用户的个人信息、简历、求职期望、投递记录

	user 段的姓名 / 邮箱 / 手机号 / 头像统一输出为 [REDACTED]（JSON 与终端
	一致）。需要完整值请走受控导出，不要把 CLI 输出当作个人资料副本。
	"""
	# 直接调用回调也要限制页码，避免超长整数进入请求序列化（与 history/recommend 同口径，Issue #2550）。
	deliver_page = clamp_trusted(deliver_page)
	data_dir = ctx.obj["data_dir"]
	logger = ctx.obj.get("logger")

	try:
		auth = AuthManager(data_dir, logger=logger, platform=ctx.obj.get("platform", "zhipin"))
		with get_platform_instance(ctx, auth) as platform:
			result = {}
			pagination: dict[str, Any] | None = None

			sections = [section] if section else ["user", "resume", "expect", "deliver"]

			if "user" in sections:
				if logger:
					logger.info("获取用户基本信息...")
				resp = platform.user_info()
				if not platform.is_success(resp):
					handle_platform_error_output(
						ctx, "me", platform, resp,
						fallback_message="用户基本信息获取失败",
					)
					return
				zp_data = platform.unwrap_data(resp)
				# user_info 的 zpData 漂移时按空对象输出；合法对象里的 identity
				# 等字段保持平台类型，不额外转成文本（Issue #1148）。
				if not isinstance(zp_data, dict):
					zp_data = {}
				result["user"] = _redact_user_pii({
					"name": zp_data.get("name", ""),
					"email": zp_data.get("email", ""),
					"phone": zp_data.get("phone", ""),
					"identity": zp_data.get("identity", ""),
					"avatar": zp_data.get("tinyAvatar", ""),
				})

			if "resume" in sections:
				if logger:
					logger.info("获取简历基本信息...")
				try:
					resp = platform.resume_baseinfo()
				except NotImplementedError as exc:
					handle_not_supported(ctx, "me", exc, fallback_message="当前平台不支持简历基本信息能力")
					return
				if not platform.is_success(resp):
					handle_platform_error_output(
						ctx, "me", platform, resp,
						fallback_message="简历基本信息获取失败",
					)
					return
				zp_data = platform.unwrap_data(resp) or {}
				result["resume"] = zp_data

			if "expect" in sections:
				if logger:
					logger.info("获取求职期望...")
				try:
					resp = platform.resume_expect()
				except NotImplementedError as exc:
					handle_not_supported(ctx, "me", exc, fallback_message="当前平台不支持求职期望能力")
					return
				if not platform.is_success(resp):
					handle_platform_error_output(
						ctx, "me", platform, resp,
						fallback_message="求职期望获取失败",
					)
					return
				zp_data = platform.unwrap_data(resp) or {}
				result["expect"] = zp_data

			if "deliver" in sections:
				if logger:
					logger.info("获取投递记录...")
				try:
					resp = platform.deliver_list(page=deliver_page)
				except NotImplementedError as exc:
					handle_not_supported(ctx, "me", exc, fallback_message="当前平台不支持投递记录能力")
					return
				if not platform.is_success(resp):
					handle_platform_error_output(
						ctx, "me", platform, resp,
						fallback_message="投递记录获取失败",
					)
					return
				zp_data = platform.unwrap_data(resp) or {}
				result["deliver"] = zp_data
				# 汇总四段信息时，投递列表的页码不能代表整份载荷。
				if section == "deliver":
					pagination = list_pagination(zp_data, page=deliver_page, rows=rows_from(zp_data, "list"))

			success_hints: dict[str, Any] = {
				"next_actions": [
					_hint_command(ctx, "search <关键词> --city <城市>"),
					_hint_command(ctx, "recommend"),
				],
			}
			if pagination is not None:
				if pagination["has_more"] is True and page_can_advance(pagination):
					success_hints["next_actions"].append(_hint_command(
						ctx, f"me --section deliver --deliver-page {pagination['page'] + 1}",
					))
				elif pagination["has_more"] is None:
					success_hints["operator_actions"] = [UNKNOWN_HAS_MORE_OPERATOR_ACTION]

			handle_output(
				ctx, "me", result,
				pagination=pagination,
				render=lambda d: render_sectioned_record(d, title="me"),
				hints=success_hints,
			)

	except AuthRequired:
		handle_error_output(ctx, "me", code="AUTH_REQUIRED", message="未登录", recoverable=True, recovery_action=login_action_for_ctx(ctx), hints=auth_required_hints(ctx))
	except TokenRefreshFailed:
		# 与 @handle_auth_errors 及招聘者写命令同口径：token 刷新失败不是「未登录」，
		# 恢复动作仍是重新登录，但 Agent 必须能看到真实错误码（Issue #1627）。
		handle_error_output(ctx, "me", code="TOKEN_REFRESH_FAILED", message="Token 刷新失败，请重新登录", recoverable=True, recovery_action=login_action_for_ctx(ctx), hints=auth_required_hints(ctx))
	except AuthError:
		handle_error_output(ctx, "me", code="AUTH_EXPIRED", message="登录态过期", recoverable=True, recovery_action=login_action_for_ctx(ctx), hints=auth_required_hints(ctx))
	except PlatformRiskError as e:
		# me 没有 @handle_auth_errors 包裹：风控异常原本会掉进下面的
		# NETWORK_ERROR 兜底，变成 recoverable=true +「重试」，违反风控硬边界。
		recoverable, recovery_action, hints = platform_error_contract(e.code, ctx=ctx)
		handle_error_output(
			ctx,
			"me",
			code=e.code,
			message=risk_error_message(e.code),
			recoverable=recoverable,
			recovery_action=recovery_action,
			details=e.details or None,
			hints=hints,
		)
	except RequestBudgetExceeded as e:
		recoverable, recovery_action = error_contract_for_code(e.code)
		handle_error_output(
			ctx, "me", code=e.code, message=str(e), recoverable=recoverable,
			recovery_action=recovery_action, details=e.details,
		)
	except ProxyConfigurationError as e:
		# 代理环境变量非法是确定性配置错误：重试只会复现，不能兜成可重试的
		# NETWORK_ERROR（Issue #1423）。
		recoverable, recovery_action = error_contract_for_code("INVALID_PARAM")
		handle_error_output(
			ctx, "me", code="INVALID_PARAM", message=str(e), recoverable=recoverable,
			recovery_action=recovery_action,
		)
	except CacheDatabaseInvalid as e:
		# 缓存库损坏是确定性本地失败：给登记表的「备份后删库」指引，不能兜成
		# NETWORK_ERROR +「重试」让 Agent 在坏库上反复重试（Issue #1464）。
		recoverable, recovery_action = error_contract_for_code("CACHE_DATABASE_INVALID")
		handle_error_output(
			ctx,
			"me",
			code="CACHE_DATABASE_INVALID",
			message=str(e),
			recoverable=recoverable,
			recovery_action=recovery_action,
			hints={
				"operator_actions": [
					f"备份后删除 {e.path}；候选池、预设、watch 历史与任务断点都随旧库一起作废",
				],
			},
		)
	except (CacheBusyError, sqlite3.DatabaseError) as e:
		# 本地缓存库错误发生在平台调用之外：锁冲突等锁释放即可，其余本地数据库
		# 错误（只读、磁盘满、无法打开）不是网络问题，重试同一条命令只会复现
		# （Issue #1464）。
		if isinstance(e, CacheBusyError) or is_cache_busy_error(e):
			recoverable, recovery_action = error_contract_for_code("CACHE_BUSY")
			message = str(e) if isinstance(e, CacheBusyError) else f"本地缓存库正被其他进程写入（{e}）"
			code = "CACHE_BUSY"
		else:
			recoverable, recovery_action = error_contract_for_code("LOCAL_IO_ERROR")
			message = f"本地数据库文件无法打开: {e}"
			code = "LOCAL_IO_ERROR"
		handle_error_output(
			ctx,
			"me",
			code=code,
			message=message,
			recoverable=recoverable,
			recovery_action=recovery_action,
		)
	except INTERNAL_ERROR_TYPES as e:
		recoverable, recovery_action = error_contract_for_code("INTERNAL_ERROR")
		handle_error_output(ctx, "me", code="INTERNAL_ERROR", message=f"{type(e).__name__}: {e}", recoverable=recoverable, recovery_action=recovery_action)
	except Exception as e:
		# 本地浏览器 / 系统依赖启动失败（非内核缺失）是确定性失败：请求尚未发出，
		# 重试只会复现，不能兜成 NETWORK_ERROR +「重试」。
		if isinstance(e, BrowserStartupError):
			handle_browser_start_failed(ctx, "me", e)
			return
		# 内核缺失是确定性失败：路径没变时重试永远同一结果，不能兜成
		# NETWORK_ERROR +「重试」让 Agent 反复打平台（同 search 等装饰器路径）。
		if is_browser_kernel_missing(str(e)):
			handle_browser_kernel_missing(ctx, "me", e)
			return
		handle_error_output(ctx, "me", code="NETWORK_ERROR", message=str(e), recoverable=True, recovery_action="重试")
