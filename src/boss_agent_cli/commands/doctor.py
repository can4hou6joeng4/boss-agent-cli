from __future__ import annotations

import os
import shutil
import stat
import tempfile
from pathlib import Path
from typing import Any

import click
import httpx

from boss_agent_cli.config import DEFAULT_REQUEST_DELAY
from boss_agent_cli.api.browser_source import CHANNEL_CDP, resolve_policy
from boss_agent_cli.api.browser_urls import DEFAULT_CDP_URL, is_secure_zhipin_url, safe_cdp_endpoint
from boss_agent_cli.api.cdp_risk_lock import unlock_operator_actions
from boss_agent_cli.api.request_budget import risk_lock_status as lock_status
from boss_agent_cli.auth.browser import probe_cdp
from boss_agent_cli.auth.cookie_extract import extract_cookies
from boss_agent_cli.auth.health import assess_auth_health, auth_config_for_platform
from boss_agent_cli.auth.manager import AuthManager
from boss_agent_cli.commands._doctor_checks import _add_live_probe_checks, _add_quality_baseline_checks, _doctor_command
from boss_agent_cli.services.private_files import ensure_private_directory
from boss_agent_cli.output import is_local_io_error
from boss_agent_cli.display import (
	boss_command_for_ctx,
	handle_error_output,
	handle_output,
	login_action_for_ctx,
	platform_error_contract,
	render_simple_list,
)
from boss_agent_cli.services.browser_runtime import (
	evaluate_patchright_chromium,
	installed_browser_dirs,
	patchright_chromium_revision,
	patchright_chromium_revision_info,
	patchright_importable,
	patchright_install_command,
	unreadable_browser_cache_dirs,
)
from boss_agent_cli.services.json_files import path_mode

def _exception_type_detail(error: Exception) -> str:
	"""Return the exception class without exposing its message."""
	return type(error).__name__


#: 实测：15 秒间隔连续 3 次 search 会在第 3 次命中 code 37，90 秒间隔 3/3 通过。
#: 阈值取 30 秒——低于它给出的提示仍然成立，又不是在做精确的安全承诺。
_RISK_FREE_DELAY_FLOOR = 30.0


def _risk_lock_check_payload(risk_lock: dict[str, Any], *, clean_command: str = "boss clean --risk-lock") -> dict[str, Any]:
	"""本地风险锁的检查项；初次读取和探测命中后的复读共用同一份文案。

	``clean_command`` 由调用方按当前数据目录构造：锁文件在 ``<data_dir>`` 下，
	裸命令只会去默认目录解锁（Issue #978）。
	"""
	since = risk_lock.get("locked_at", "未知时间")
	if risk_lock.get("corrupt"):
		detail = "BOSS 本地风控锁文件无法解析，所有平台请求会在本地被拒绝"
	else:
		detail = f"BOSS 自 {since} 起记录 {risk_lock.get('reason', 'ENVIRONMENT_RISK')}，所有平台请求会在本地被拒绝"
	return {
		"name": "cdp_risk_lock",
		"status": "warn",
		"detail": detail,
		"hint": f"在原会话的 BOSS 官方目标业务页确认风险解除后，由用户运行 {clean_command} 再显式恢复任务；"
		"令牌变化不会自动解锁，本地清理不解除服务器风险",
	}


@click.command("doctor")
@click.option("--live-probe", is_flag=True, default=False, help="执行低频只读平台接口探测（默认只做本地诊断与一次站点连通性检查）")
@click.option("--probe-cookies", is_flag=True, default=False, help="显式从本地浏览器提取 Cookie。macOS 可能弹出钥匙串授权，默认不读取")
@click.pass_context
def doctor_cmd(ctx: click.Context, live_probe: bool, probe_cookies: bool) -> None:
	"""诊断本地运行环境、依赖和登录条件。"""
	data_dir = ctx.obj["data_dir"]
	platform_name = ctx.obj.get("platform", "zhipin")
	config = auth_config_for_platform(platform_name)
	# 自检必须按当前来源策略报告能力：httpx-only 不启用任何浏览器通道，
	# 不能因为 localhost 恰好有 CDP 就提示用户去登录（Issue #3258）。
	source_policy = resolve_policy(ctx.obj.get("browser_source"))
	cdp_enabled = source_policy.allows(CHANNEL_CDP)
	auth = AuthManager(data_dir, platform=platform_name)
	cdp_url = ctx.obj.get("cdp_url")

	checks: list[dict[str, Any]] = []

	def add_check(name: str, status: str, detail: str, hint: str | None = "") -> None:
		checks.append(
			{
				"name": name,
				"status": status,
				"detail": detail,
				"hint": hint,
			}
		)

	# 1) CLI dependencies
	import sys

	py_version = sys.version_info
	python_ok = py_version >= (3, 11)
	py_detail = f"Python {py_version.major}.{py_version.minor}.{py_version.micro}"
	add_check(
		"python",
		"ok" if python_ok else "error",
		f"{py_detail}" if python_ok else f"{py_detail}（需要 >=3.11）",
		None if python_ok else "升级 Python 到 3.11+",
	)

	# 1b) 请求节奏：间隔下限低于实测可持续节奏（见
	# docs/research/zhipin-cdp-free-read-path-2026-10-29.md 第七节）时给出提示；
	# 默认的 30-60 秒不触发。这里只提示，不改用户配置、不发任何请求。
	delay = ctx.obj.get("delay") or DEFAULT_REQUEST_DELAY
	low_delay = float(delay[0])
	if low_delay < _RISK_FREE_DELAY_FLOOR:
		add_check(
			"request_delay",
			"warn",
			f"当前请求间隔下限 {low_delay:g}s，低于实测可持续节奏；连续多条命令容易命中 code 37",
			f"交互式连续运行时建议 --delay {int(_RISK_FREE_DELAY_FLOOR)}-{int(_RISK_FREE_DELAY_FLOOR) * 2}",
		)
	else:
		add_check("request_delay", "ok", f"请求间隔下限 {low_delay:g}s")

	# patchright 是运行本 CLI 的解释器里的依赖：`uv tool install` / `pipx install`
	# 只把 boss / boss-mcp 放到 PATH，按 `which patchright` 判断会误报缺失
	# （Issue #1060）。内核安装与 launch 都走同一个解释器，这里也按导入判断。
	importable = patchright_importable()
	add_check(
		"patchright",
		"ok" if importable else "warn",
		"patchright 可在当前解释器导入（内核安装直接使用同一解释器）"
		if importable
		else "当前解释器无法导入 patchright；浏览器扫码与 PDF 导出不可用",
		None if importable else "用原安装方式重装 boss-agent-cli（含 patchright 依赖）后重新自检",
	)

	chromium_candidates = installed_browser_dirs()
	unreadable_caches = unreadable_browser_cache_dirs()
	# 保留 patchright_chromium_revision 作为既有测试 / 调用方的补丁点；覆盖键
	# 单独读取，避免 special 构建被误判为缺失（Issue #3257）。
	chromium_revision = patchright_chromium_revision()
	chromium_override_host = patchright_chromium_revision_info()[1]
	chromium_status, chromium_detail = evaluate_patchright_chromium(
		chromium_revision, chromium_candidates, override_host=chromium_override_host
	)
	if unreadable_caches and chromium_status != "ok":
		# 缓存根存在但读不出来（权限等）：不是「未安装」，重装解决不了问题，
		# 也不能让 doctor 整份失败（Issue #2103）。
		chromium_status = "warn"
		chromium_detail = (
			f"{chromium_detail}；另有缓存条目无法读取："
			+ "、".join(str(path) for path in unreadable_caches)
			+ "（权限问题或安装不完整？无法确认内核是否已安装）"
		)
	add_check(
		"patchright_chromium",
		chromium_status,
		chromium_detail,
		f"运行 {patchright_install_command()} 安装浏览器内核",
	)

	chrome_bins = [
		"google-chrome",
		"google-chrome-stable",
		"chromium",
		"chromium-browser",
		"chrome",
		"msedge",
	]
	chrome_path = next((shutil.which(name) for name in chrome_bins if shutil.which(name)), None)
	add_check(
		"browser",
		"ok" if chrome_path else "warn",
		chrome_path or "未在 PATH 中发现 Chrome/Chromium/Edge",
		"如需 CDP 登录，请先启动支持远程调试端口的浏览器；如仅用 patchright，可忽略此项",
	)

	if os.name == "nt":
		uv_tool_bin = Path.home() / ".local" / "bin"
		path_parts = os.environ.get("PATH", "").split(os.pathsep)
		add_check(
			"windows_uv_tool_path",
			"ok" if str(uv_tool_bin) in path_parts else "warn",
			f"{uv_tool_bin} {'已在' if str(uv_tool_bin) in path_parts else '未在'} PATH",
			f'临时修复: $env:PATH = "{uv_tool_bin};$env:PATH"；永久修复: uv tool update-shell',
		)

	# 1.5) Local source quality baseline
	source_root = _add_quality_baseline_checks(checks)

	# 2) Auth storage
	try:
		token = auth.check_status()
		auth_health = assess_auth_health(
			data_dir,
			platform=platform_name,
			token=token,
			login_action=login_action_for_ctx(ctx),
			logout_action=boss_command_for_ctx(ctx, "logout", include_data_dir=True),
			status_action=boss_command_for_ctx(ctx, "status", include_data_dir=True),
		)
	except OSError as e:
		# salt / session.enc 的路径状态异常是确定性本地失败：裸异常逃出命令会
		# 变成 traceback（doctor 没有 auth 装饰器），不能静默当成未登录（Issue #1996）。
		if not is_local_io_error(e):
			raise
		handle_error_output(
			ctx,
			"doctor",
			code="LOCAL_IO_ERROR",
			message=f"doctor 无法读取登录态（{_exception_type_detail(e)}）",
			data={
				"summary": "broken",
				"data_dir": str(data_dir),
				"live_probe": live_probe,
				"check_count": len(checks),
				"checks": checks,
				"failed_check": "auth_storage",
			},
			hints={
				"operator_actions": [
					f"确认 {data_dir / 'auth'} 下的 salt 与 session.enc 是普通文件后重试；"
					"备份后重建 salt 会让已有登录态与 AI 密钥失效",
				]
			},
		)
		return
	has_token = auth_health.token_present
	checks.extend(auth_health.checks_as_dicts())

	# salt 按登录路径同口径判定：path_mode 跟随符号链接到普通文件，悬空链接
	# 保留链接自身类型。裸 lstat 会把「链接到普通文件」也报成异常，并提示删除
	# 一个登录路径实际在用的 salt——那会让 session.enc 与 AI 密钥永久不可解密
	# （Issue #1998、#2104）。
	salt_path = auth_health.salt_path
	salt_mode: int | None = None
	salt_problem: str | None = None
	try:
		salt_mode = path_mode(salt_path)
	except OSError as e:
		salt_problem = f"salt 路径状态无法读取（{_exception_type_detail(e)}）"
	if salt_problem is not None:
		add_check("auth_salt", "error", salt_problem, "确认数据目录权限后重试；登录会 fail-closed")
	elif salt_mode is None:
		add_check("auth_salt", "warn", f"salt 文件不存在: {salt_path}", "首次保存登录态后会自动生成，可忽略")
	elif not stat.S_ISREG(salt_mode):
		kind = "符号链接（目标缺失或不是普通文件）" if stat.S_ISLNK(salt_mode) else "目录 / FIFO 等非普通文件"
		add_check(
			"auth_salt",
			"error",
			f"salt 路径是{kind}，登录会 fail-closed: {salt_path}",
			f"备份后删除 {salt_path} 并重新登录 / 重新配置 AI 密钥",
		)
	else:
		add_check("auth_salt", "ok", f"salt 文件存在: {salt_path}", "首次保存登录态后会自动生成，可忽略")

	# 3) Cookie extraction support. Default doctor stays local and does not touch
	# the browser cookie store; on macOS that read can raise a Keychain prompt.
	if not probe_cookies:
		add_check(
			"cookie_extract",
			"ok",
			"未读取浏览器 Cookie",
			f"需要核对浏览器登录态时执行 {_doctor_command(ctx, 'doctor', '--probe-cookies')}，或 {login_action_for_ctx(ctx)}",
		)
	else:
		cookie_probe = extract_cookies(None, platform=platform_name)
		if cookie_probe:
			cookie_sources = ",".join(sorted(cookie_probe.get("cookies", {}).keys())[:5])
			add_check(
				"cookie_extract",
				"ok",
				f"可从本地浏览器提取 Cookie（示例键: {cookie_sources or 'n/a'}）",
			)
		else:
			add_check(
				"cookie_extract",
				"warn",
				f"未从本地浏览器提取到 {config.cookie_domain_label} Cookie",
				f"请先在本机浏览器登录 {config.site_host}，或使用 {login_action_for_ctx(ctx)}",
			)

	# 4) CDP availability
	if not cdp_enabled:
		add_check(
			"cdp",
			"ok",
			f"browser-source={source_policy.name} 不启用 CDP 通道，未执行探测；httpx 只读能力不受影响",
			"如需浏览器通道，改用 --browser-source auto 后重新诊断",
		)
	else:
		try:
			ws_url = probe_cdp(cdp_url)
			# 诊断不能把真值但不可用的探测结果标成 ok；类型漂移一律按不可用处理
			# （Issue #2869）。probe_cdp 自身已校验 ws(s) 地址，这里兜住外部打桩。
			if ws_url is not None and (not isinstance(ws_url, str) or not ws_url.strip()):
				ws_url = None
			cdp_detail = safe_cdp_endpoint(ws_url) if ws_url else f"CDP 不可用（目标: {safe_cdp_endpoint(cdp_url or DEFAULT_CDP_URL)}）"
			if ws_url:
				try:
					resp = httpx.get(f"{cdp_url or DEFAULT_CDP_URL}/json/version", timeout=3)
					meta = resp.json()
					browser_name = meta.get("Browser") or "unknown-browser"
					user_agent = meta.get("User-Agent") or "unknown-ua"
					cdp_detail = f"{browser_name} | {user_agent} | {safe_cdp_endpoint(ws_url)}"
				except Exception:
					pass
			add_check(
				"cdp",
				"ok" if ws_url else "warn",
				cdp_detail,
				"如需复用用户 Chrome，请以远程调试模式启动浏览器",
			)
		except Exception as e:
			add_check(
				"cdp",
				"error",
				f"CDP 探测失败（{_exception_type_detail(e)}）",
				"检查浏览器和调试端口配置",
			)

	# 4.5) BOSS 本地风险锁（沿用历史字段，只读本地文件）
	risk_lock = lock_status(Path(data_dir)) if platform_name == "zhipin" else {"locked": False}
	# 锁文件在本次 --data-dir 下：检查项的解锁命令必须同目录。
	clean_lock_command = boss_command_for_ctx(ctx, "clean --risk-lock", include_data_dir=True)
	if risk_lock["locked"]:
		checks.append(_risk_lock_check_payload(risk_lock, clean_command=clean_lock_command))
	else:
		add_check("cdp_risk_lock", "ok", "未记录 BOSS 本地风控锁")

	# 5) Network probe
	if risk_lock["locked"]:
		add_check("network", "warn", "本地风险锁未解除，未发送平台网络探测")
	else:
		try:
			resp = httpx.get(config.site_url, timeout=5, follow_redirects=False)
			if not is_secure_zhipin_url(str(resp.url)):
				add_check(
					"network",
					"warn",
					f"访问 {config.site_host} 重定向到非 HTTPS 官方域名，已拒绝该响应",
					"检查网络、代理或风控拦截",
				)
			else:
				status = "ok" if 200 <= resp.status_code < 300 else "warn"
				add_check("network", status, f"访问 {config.site_host} 返回 HTTP {resp.status_code}")
		except Exception as e:
			add_check(
				"network",
				"warn",
				f"访问 {config.site_host} 失败（{_exception_type_detail(e)}）",
				"检查网络、代理或风控拦截",
			)

	# 5.5) Browser channel risk assessment
	cdp_ok = cdp_enabled and any(item["name"] == "cdp" and item["status"] == "ok" for item in checks)
	if not cdp_enabled:
		add_check(
			"browser_channel",
			"ok",
			f"当前来源 {source_policy.name} 不启用浏览器通道；doctor 不把 CDP 报告为可用能力",
		)
	elif cdp_ok:
		add_check(
			"browser_channel",
			"ok",
			"CDP 兼容通道可用；不得用于规避平台风控",
		)
	else:
		add_check(
			"browser_channel",
			"warn",
			"CDP 不可用；普通 httpx 读取不依赖浏览器通道",
			f"如需登录，请使用 {login_action_for_ctx(ctx)}；命中风控时停止自动化访问",
		)

	# 5.6) Optional low-frequency live read probes
	live_probe_risk: str | None = None
	live_probe_proxy_blocked: bool = False
	if live_probe and risk_lock["locked"]:
		add_check("live_probe", "warn", "本地风险锁未解除，未执行在线只读探测")
	elif live_probe:
		live_probe_risk, live_probe_proxy_blocked = _add_live_probe_checks(ctx, auth, checks)
		if live_probe_risk is not None:
			# 风控异常会把本地锁写进 data_dir；刷新快照，避免报告里仍显示“未记录风控锁”。
			fresh_lock = lock_status(Path(data_dir)) if platform_name == "zhipin" else {"locked": False}
			if fresh_lock.get("locked"):
				risk_lock = fresh_lock
				updated = _risk_lock_check_payload(fresh_lock, clean_command=clean_lock_command)
				for index, item in enumerate(checks):
					if item["name"] == "cdp_risk_lock":
						checks[index] = updated
						break

	# 6) Data dir writable
	try:
		# auth/ 装登录态，属敏感目录：doctor 可能先于 TokenStore 创建它，必须
		# 走 ensure_private_directory 收紧到 0700，不能裸 mkdir 按 umask 落盘
		# （Issue #3610 全仓扫描发现的同类遗漏）。
		ensure_private_directory(auth_health.auth_dir)
		# 唯一临时文件名 + mkstemp 的 O_CREAT|O_EXCL（POSIX 上还带 O_NOFOLLOW）：
		# 不写穿调用前已存在的 auth/.doctor-write-test 符号链接，也不删除用户
		# 预置的路径（Issue #1498）。只清理本次创建的文件。
		fd, probe_name = tempfile.mkstemp(prefix=".doctor-write-test-", dir=auth_health.auth_dir)
		probe_file = Path(probe_name)
		try:
			with os.fdopen(fd, "w", encoding="utf-8") as handle:
				handle.write("ok")
				handle.flush()
				os.fsync(handle.fileno())
		finally:
			probe_file.unlink(missing_ok=True)
		add_check("data_dir", "ok", f"数据目录可写: {data_dir}")
	except Exception as e:
		# 写探针失败是确定性本地 IO 问题：按 LOCAL_IO_ERROR 出错误信封，同时
		# 保留已完成的检查项，不能静默当成 ok 通过。
		add_check(
			"data_dir",
			"error",
			f"数据目录不可写（{_exception_type_detail(e)}）",
			"修改 --data-dir 或目录权限",
		)
		handle_error_output(
			ctx,
			"doctor",
			code="LOCAL_IO_ERROR",
			message=f"doctor 无法写入数据目录（{_exception_type_detail(e)}）",
			data={
				"summary": "broken",
				"auth_state": auth_health.auth_state,
				"data_dir": str(data_dir),
				"live_probe": live_probe,
				"live_probe_risk": live_probe_risk,
				"live_probe_proxy_blocked": live_probe_proxy_blocked,
				"cdp_risk_lock": risk_lock,
				"check_count": len(checks),
				"checks": checks,
				"failed_check": "data_dir",
			},
			hints={
				"operator_actions": ["确认 --data-dir 存在、可写且磁盘空间充足后再运行 doctor"],
			},
		)
		return

	status_rank = {"ok": 0, "warn": 1, "error": 2}
	worst = max((status_rank[item["status"]] for item in checks), default=0)
	summary = "healthy" if worst == 0 else ("degraded" if worst == 1 else "broken")

	# 运行前已存在的风险锁与本次探测命中风控一样：不能再给出会触发平台请求
	# 或必然被本地锁拒绝的自动后继命令（Issue #2935）。
	risk_locked = bool(risk_lock["locked"])
	next_actions = []
	operator_actions = []
	login_command = _doctor_command(ctx, "login")
	can_login = bool(source_policy.channels) or source_policy.use_stored_credentials
	if not has_token:
		if can_login:
			if not risk_locked:
				next_actions.append(login_command)
			operator_actions.append(f"尚未建立登录态；执行 {login_command}，按提示在官方页面完成登录")
		else:
			operator_actions.append(
				f"当前来源 {source_policy.name} 不启用浏览器登录；如需扫码登录改用 --browser-source auto"
			)
	else:
		auth_quality = next((item for item in checks if item["name"] == "auth_token_quality"), None)
		if auth_quality and auth_quality["status"] == "error":
			rebuild_hint = (
				f"先执行 {_doctor_command(ctx, 'logout')}，改用 --browser-source auto 后再执行 {login_command} 重建登录态"
				if not can_login
				else f"先执行 {_doctor_command(ctx, 'logout')}，再执行 {login_command}"
			)
			operator_actions.append(f"本地登录态损坏；确认需要重建后，{rebuild_hint}")
		elif live_probe_risk is None and not live_probe_proxy_blocked and not risk_locked:
			next_actions.append(_doctor_command(ctx, "status", "--live"))
			operator_actions.append("可选择执行一次 status --live，只读验证当前登录态；不是诊断时自动发起的请求")
			if auth_quality and auth_quality["status"] == "warn" and can_login:
				operator_actions.append(
					f"缺少 {config.secondary_token_label}；若状态异常，先在官方页面确认，再决定是否执行 {login_command} 重建登录态"
				)
	if cdp_enabled and not cdp_ok and live_probe_risk is None and not live_probe_proxy_blocked and not risk_locked:
		next_actions.append(_doctor_command(ctx, "doctor", cdp_url=cdp_url or DEFAULT_CDP_URL))
		operator_actions.append("如需 CDP，请先确认目标浏览器及调试端口已就绪，再重新诊断；不要反复重试")
	if live_probe_risk is not None:
		# 风控命中后不再建议任何会触发平台请求的后续动作，停止指引以统一契约为准。
		_, recovery_action, risk_hints = platform_error_contract(live_probe_risk, ctx=ctx)
		next_actions.extend((risk_hints or {}).get("next_actions") or [])
		# 风控契约把真人说明放在 operator_actions（Issue #1522）：doctor 的 TTY
		# 报告同样要显示这些停止指引。
		operator_actions.extend((risk_hints or {}).get("operator_actions") or [])
		operator_actions.append(f"在线只读探测命中平台风控（{live_probe_risk}）：{recovery_action}")
	if live_probe_proxy_blocked:
		# 代理配置错误是确定性失败：自动在线后继命令只会再撞同一份坏配置。
		operator_actions.append("在线只读探测因代理配置无效未执行：先修正或清除代理环境变量，再重新诊断")
	if risk_locked:
		# 真人解锁步骤必须排在 login / status 等说明之前；风控契约已经给过
		# 同样的步骤时去重，避免 TTY 重复输出（Issue #2935）。
		unlock_actions = unlock_operator_actions(clean_lock_command)
		operator_actions = list(unlock_actions) + [
			action for action in operator_actions if action not in unlock_actions
		]
	if not any(item["name"] == "cookie_extract" and item["status"] == "ok" for item in checks):
		operator_actions.append(f"需要提取本地登录态时，先在本机浏览器的 {config.site_host} 官方页面完成登录")
	if source_root is not None:
		operator_actions.append(f"源码维护者：在 {source_root} 运行 uv run python scripts/quality_baseline.py 检查本地门禁")
	operator_actions.append("涉及敏感操作或命中平台风控时，停止自动化访问并回到官方页面由用户手动完成")

	data = {
		"summary": summary,
		"auth_state": auth_health.auth_state,
		"data_dir": str(data_dir),
		"live_probe": live_probe,
		"live_probe_risk": live_probe_risk,
		"cdp_risk_lock": risk_lock,
		"check_count": len(checks),
		"checks": checks,
	}
	hints = {
		"next_actions": next_actions,
		"operator_actions": operator_actions,
	}
	handle_output(
		ctx,
		"doctor",
		data,
		render=lambda d: render_simple_list(
			d["checks"],
			f"doctor: {d['summary']}",
			[
				("name", "name", "cyan"),
				("status", "status", "green"),
				("detail", "detail", "white"),
			],
		),
		hints=hints,
	)
