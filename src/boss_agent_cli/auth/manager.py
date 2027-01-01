from contextlib import nullcontext
from pathlib import Path
import threading
from typing import Any

from boss_agent_cli.api.browser_urls import is_secure_zhipin_url
from boss_agent_cli.api.client import PlatformRiskError
from boss_agent_cli.api.httpx_helpers import (
	OutboundRequestBlocked,
	domain_bound_cookies,
	guard_outbound_request,
)
from boss_agent_cli.api.proxy import ProxyConfigurationError, resolve_proxy
from boss_agent_cli.api.request_budget import RequestBudgetExceeded
from boss_agent_cli.api.zhipin_errors import is_platform_success_code, normalize_risk_code
from boss_agent_cli.auth._chrome_cdp import is_chrome_loopback_endpoint, normalize_chrome_loopback_endpoint
from boss_agent_cli.auth.browser import (
	MAX_KEEP_OPEN_SECONDS,
	IncompleteCDPSessionError,
	ReusedSessionStaleError,
	login_via_browser,
	login_via_cdp,
	login_via_existing_chrome,
	probe_cdp,
	refresh_stoken,
	refresh_stoken_via_cdp,
)
from boss_agent_cli.auth.cookie_extract import extract_cookies
from boss_agent_cli.auth.curl_import import parse_curl_auth
from boss_agent_cli.auth.identity import account_fingerprint
from boss_agent_cli.auth.token_store import RefreshLockBusy, TokenStore
from boss_agent_cli.output import Logger
from boss_agent_cli.services.browser_runtime import BrowserStartupError


class AuthRequired(Exception):
	pass


class TokenRefreshFailed(Exception):
	pass


#: 登录等待窗口上限（秒）：与 CLI ``--timeout`` 的上界一致。超过它的整数没有实际
#: 意义，却会让 ``time.time() + timeout`` 抛 OverflowError、CDP 轮询变成事实上的
#: 无上界等待；这是确定性输入错误，进入登录链路前就要拒绝（Issue #2303）。
MAX_LOGIN_TIMEOUT_SECONDS = 3600


def _session_changed(before: dict[str, Any] | None, after: dict[str, Any] | None) -> bool:
	"""等待刷新协调锁期间登录态是否发生任意持久化变化。"""
	return before != after


class AuthManager:
	def __init__(self, data_dir: Path, *, logger: Logger | None = None, platform: str = "zhipin") -> None:
		self._data_dir = data_dir
		self._platform = platform or "zhipin"
		auth_dir = data_dir / "auth" if self._platform == "zhipin" else data_dir / "auth" / self._platform
		self._store = TokenStore(auth_dir)
		self._token: dict[str, Any] | None = None
		self._state_lock = threading.RLock()
		self._logger = logger or Logger()
		self._unpersisted_risk_lock: Any = None

	@property
	def data_dir(self) -> Path:
		"""CLI 数据目录（CDP 风控锁等进程间状态落在这里）。"""
		return self._data_dir

	def _cdp_login(self, *, cdp_url: str | None, timeout: int, reuse_existing: bool) -> dict[str, Any]:
		"""CDP 登录；复用的登录态被在线探测判定失效时，自动改走不复用路径重登一次。

		登录过程中的账号/环境风险与其他平台请求一样锁存，不再降级。
		"""
		self._check_cdp_login_risk_lock(cdp_url)
		try:
			try:
				return login_via_cdp(
					cdp_url=cdp_url, timeout=timeout, platform=self._platform, reuse_existing=reuse_existing
				)
			except ReusedSessionStaleError as exc:
				self._logger.warning(f"{exc}")
				return login_via_cdp(cdp_url=cdp_url, timeout=timeout, platform=self._platform, reuse_existing=False)
		except PlatformRiskError as exc:
			self._record_cdp_risk_lock(cdp_url, error=exc)
			raise

	def _record_cdp_risk_lock(
		self, cdp_url: str | None = None, *, error: PlatformRiskError | None = None, token: dict[str, Any] | None = None,
	) -> None:
		from boss_agent_cli.api import cdp_risk_lock
		import time

		if self._platform != "zhipin":
			return
		reason = "ACCOUNT_RISK" if error is not None and error.code == "ACCOUNT_RISK" else "ENVIRONMENT_RISK"
		details = error.details if error is not None else {}
		prior_lock = details.get("risk_lock", {})
		raw_code = details.get("platform_code", prior_lock.get("platform_code") if isinstance(prior_lock, dict) else None) if error is not None else 37
		saved_token = token or self._token or {}
		cookies = saved_token.get("cookies")
		# 登录态结构漂移（cookies 不是对象）时按缺失处理：这里的 AttributeError
		# 会替换正在传播的 PlatformRiskError，掩盖 ACCOUNT_RISK / ENVIRONMENT_RISK
		# 信封并跳过风险锁写入（Issue #1212）。
		stoken = saved_token.get("stoken") or (
			cookies.get(cdp_risk_lock.STOKEN_COOKIE) if isinstance(cookies, dict) else None
		)
		lock = cdp_risk_lock.RiskLock(
			stoken_sha256=cdp_risk_lock.hash_stoken(stoken) if isinstance(stoken, str) else None,
			locked_at=time.time(), cdp_url=cdp_url, reason=reason,
			platform_code=normalize_risk_code(raw_code),
		)
		self._unpersisted_risk_lock = lock
		persisted = False
		try:
			cdp_risk_lock.write_lock(
				self._data_dir, lock.stoken_sha256, cdp_url=lock.cdp_url, now=lock.locked_at,
				reason=lock.reason, platform_code=lock.platform_code,
			)
			persisted = True
			self._unpersisted_risk_lock = None
		except OSError:
			pass
		from boss_agent_cli.api.request_budget import budget_directory
		try:
			root = budget_directory(self._data_dir)
			same_root = root == self._data_dir.resolve()
		except (OSError, ValueError, RuntimeError):
			# 配置文件损坏 / 预算目录非法时跳过后备位置：这个函数只记录、不抛，
			# 这里的异常绝不能替换正在传播的 PlatformRiskError，也不能跳过
			# error.details 的写入（Issue #1892）。RuntimeError 覆盖 3.11 / 3.12
			# 上 resolve() 遇到符号链接环的情况（Issue #2155）。
			root, same_root = None, True
		if root is not None and not same_root:
			try:
				cdp_risk_lock.write_lock(root, None, now=lock.locked_at, reason=lock.reason, platform_code=lock.platform_code)
				persisted = True
				self._unpersisted_risk_lock = None
			except OSError:
				pass
		if not persisted:
			# 两个位置都没写成功：保留进程内锁，fail-closed 到进程退出。
			self._unpersisted_risk_lock = lock
		if error is not None:
			# 任一位置写成功都算已持久化：后备位置的新进程同样会读到锁
			# （Issue #1893）。
			error.details["risk_lock"] = {
				"locked": True, "reason": lock.reason, "platform_code": lock.platform_code,
				"explicit_resume_required": True, "persisted": persisted,
			}

	def _check_cdp_login_risk_lock(self, cdp_url: str | None) -> None:
		"""登录、导入、刷新前只查 BOSS 本地锁；不连接 CDP，也不因新令牌解锁。"""
		from boss_agent_cli.api import cdp_risk_lock

		if self._platform != "zhipin":
			return
		lock = cdp_risk_lock.read_lock(self._data_dir) or self._unpersisted_risk_lock
		if lock is not None:
			raise PlatformRiskError.from_lock(lock)
		from boss_agent_cli.api.request_budget import budget_directory, check_request_control
		root = budget_directory(self._data_dir)
		try:
			same_root = root == self._data_dir.resolve()
		except RuntimeError:
			# 数据目录本身含符号链接环时 resolve() 在 3.11 / 3.12 抛 RuntimeError。
			# 查锁入口不能因此 traceback，按「不同目录」继续检查后备位置的锁（Issue #2155）。
			same_root = False
		if not same_root:
			cdp_risk_lock.raise_if_locked(root)
		check_request_control()

	def _login_action(self) -> str:
		# 异常文本会作为 error.message 出现在信封里，同样要指回本次登录态所在目录。
		from boss_agent_cli.display import boss_command

		return boss_command("login", platform_name=self._platform, data_dir=self._data_dir)

	def get_token(self) -> dict[str, Any]:
		with self._state_lock:
			if self._token is not None:
				return self._token
			self._token = self._store.load()
			if self._token is None:
				raise AuthRequired(f"未登录，请先执行 {self._login_action()}")
			return self._token

	def account_fingerprint(self) -> str:
		"""当前登录态的账号指纹（``wt2`` 的 SHA-256 前 16 位）；未登录或缺少主 Cookie 时返回空串。

		本地操作记录（打招呼、投递）用它与稳定职位 ID 一起做去重，避免把另一个
		账号的操作算到当前账号头上。同一账号的 ``wt2`` 稳定，重新登录若换发新值，
		旧记录只会少命中一次，不会误拦。
		"""
		try:
			token = self.get_token()
		except AuthRequired:
			return ""
		cookies = token.get("cookies") if isinstance(token, dict) else None
		if not isinstance(cookies, dict):
			return ""
		value = cookies.get("wt2")
		return account_fingerprint(str(value)) if value else ""

	def _save_token(self, token: dict[str, Any]) -> None:
		with self._store.refresh_lock():
			self._store.save(token)

	def _save_refresh_token(self, expected: dict[str, Any], replacement: dict[str, Any]) -> bool:
		"""用 TokenStore 的 CAS 写回刷新结果，兼容旧的测试替身。"""
		if getattr(type(self._store), "save_if_current", None) is not None:
			return self._store.save_if_current(expected, replacement)
		# 旧测试替身没有 CAS 方法时，仍需把比较和写入放在同一把短锁内；
		# 否则兼容路径会重新引入 latest→save 的 TOCTOU。
		with self._store.refresh_lock():
			if self._store.load() != expected:
				return False
			self._store.save(replacement)
			return True

	def _adopt_latest_token(self) -> dict[str, Any] | None:
		with self._state_lock:
			self._token = self._store.load()
			return self._token

	def login(
		self,
		*,
		timeout: int = 120,
		cookie_source: str | None = None,
		cdp_url: str | None = None,
		force_cdp: bool = False,
		force_relogin: bool = False,
		ignore_risk_lock: bool = False,
		keep_open_on_risk: int = 0,
	) -> dict[str, Any]:
		"""三级降级登录：Cookie 提取 → CDP 自动探测 → patchright 扫码。

		Args:
			force_cdp: 为 True 时跳过 Cookie 提取，CDP 不可用直接报错。
			force_relogin: 为 True 时（``--force``）不复用任何既有登录态：跳过本地
				浏览器 Cookie 提取，CDP 路径不扫描已登录 context 并清掉目标平台域 cookie
				后重新登录。与 ``force_cdp`` 正交。
			ignore_risk_lock: 历史兼容参数，不再跳过锁检查；仅用户显式清除本地锁后允许恢复。
			keep_open_on_risk: 扫码链路命中风控 / 安全页时，关闭 CLI 自建浏览器前
				保留窗口的秒数（0 表示立即关闭）。CDP 复用用户自己的窗口，不受影响。
		"""
		# 超过上界的等待窗口是确定性输入错误（Issue #2303）：CLI 用 IntRange 在解析
		# 阶段拒绝，Python API 调用也要在碰浏览器之前失败，不能等到
		# ``time.time() + timeout`` 抛 OverflowError 或被报成可重试的网络错误。
		if isinstance(timeout, bool) or not isinstance(timeout, int) or not 1 <= timeout <= MAX_LOGIN_TIMEOUT_SECONDS:
			raise ValueError(f"timeout 必须是 1–{MAX_LOGIN_TIMEOUT_SECONDS} 之间的整数秒")
		if (
			isinstance(keep_open_on_risk, bool)
			or not isinstance(keep_open_on_risk, int)
			or not 0 <= keep_open_on_risk <= MAX_KEEP_OPEN_SECONDS
		):
			raise ValueError(f"keep_open_on_risk 必须是 0–{MAX_KEEP_OPEN_SECONDS} 之间的整数秒")
		self._check_cdp_login_risk_lock(cdp_url)
		method = "未知"
		token: dict[str, Any] | None = None
		reuse_existing = not force_relogin

		if force_cdp:
			# --cdp 强制模式：跳过 Cookie，CDP 不可用直接抛异常
			self._logger.info("强制 CDP 模式，跳过 Cookie 提取")
			token = self._cdp_login(cdp_url=cdp_url, timeout=timeout, reuse_existing=reuse_existing)
			method = "CDP 扫码"
			with self._state_lock:
				self._save_token(token)
				self._token = token
			return {**token, "_method": method}

		# 第一步：尝试从本地浏览器提取 Cookie（--force 下跳过：本地 Cookie 正是要放弃的旧登录态）
		if force_relogin:
			self._logger.info("--force：跳过本地浏览器 Cookie 提取")
			token = None
		else:
			self._logger.info("尝试从本地浏览器提取 Cookie...")
			token = extract_cookies(cookie_source, platform=self._platform)
		if token and self._has_primary_cookie(token):
			if self._verify_cookie(token):
				with self._state_lock:
					self._save_token(token)
					self._token = token
				self._logger.info("Cookie 提取成功，已保存")
				return {**token, "_method": "Cookie 提取"}
			self._logger.info("提取的 Cookie 已失效，降级到 CDP")
		else:
			self._logger.info("未能从浏览器提取 Cookie，降级到 CDP")

		# 第二步：CDP 自动探测
		# Cookie 提取（钥匙串弹窗）可能耗时数十秒，期间另一进程可能写下风控锁：
		# 每一级自动通道在真正发起平台访问之前都要复查同一把锁（Issue #2394）。
		self._check_cdp_login_risk_lock(cdp_url)
		if probe_cdp(cdp_url):
			self._logger.info("检测到 CDP 可用，尝试 CDP 登录...")
			# 只有 CDP 登录本身失败才降级到扫码。落盘失败（权限 / 磁盘满）意味着
			# 平台侧登录已经成功，再扫一次码只会重复失败并丢掉原始本地错误
			# （Issue #1480）；保存动作因此放在降级 try 之外，原样上抛。
			try:
				token = self._cdp_login(cdp_url=cdp_url, timeout=timeout, reuse_existing=reuse_existing)
			except (PlatformRiskError, IncompleteCDPSessionError):
				# 风控或已确认凭据不完整：保留旧登录态，不再切换浏览器扫码（#3470）。
				raise
			except (ProxyConfigurationError, BrowserStartupError):
				# 本地代理或浏览器启动配置错误是确定性失败，不能换通道后
				# 再次访问平台（Issue #3916）。
				raise
			except Exception as e:
				self._logger.info(f"CDP 登录失败（{e}），降级到 patchright")
			else:
				method = "CDP 扫码"
				with self._state_lock:
					self._save_token(token)
					self._token = token
				return {**token, "_method": method}
		else:
			self._logger.info("CDP 不可用，改用浏览器扫码登录")

		# 第三步：patchright 扫码（兜底）
		# CDP 探测 / 登录同样可能耗时，扫码通道在打开浏览器访问平台前必须复查
		# 风控锁，不能把另一进程新写下的一致锁完全忽略（Issue #2394）。
		self._check_cdp_login_risk_lock(cdp_url)
		try:
			token = login_via_browser(
				timeout=timeout,
				platform=self._platform,
				keep_open_on_risk=keep_open_on_risk,
			)
		except PlatformRiskError as error:
			self._record_cdp_risk_lock(cdp_url, error=error)
			raise
		method = "扫码登录"
		with self._state_lock:
			self._save_token(token)
			self._token = token
		return {**token, "_method": method}

	def import_existing_chrome(self, *, endpoint: str, timeout: int) -> dict[str, Any]:
		"""Import a verified session without falling back to a different browser or login flow."""
		if self._platform != "zhipin":
			raise ValueError("常用 Chrome 会话导入目前仅支持 BOSS 直聘")
		# Python API 不经过 Click 的 IntRange / 回环校验：确定性输入错误必须在
		# 碰浏览器之前拒绝，否则超大 timeout 会在 deadline 计算时抛 OverflowError
		# 被兜成 INTERNAL_ERROR，非回环地址会被误报成驱动启动失败（PR #2276 复核）。
		if isinstance(timeout, bool) or not isinstance(timeout, int) or not 1 <= timeout <= MAX_LOGIN_TIMEOUT_SECONDS:
			raise ValueError(f"timeout 必须是 1–{MAX_LOGIN_TIMEOUT_SECONDS} 之间的整数秒")
		endpoint = normalize_chrome_loopback_endpoint(endpoint)
		if not is_chrome_loopback_endpoint(endpoint):
			raise ValueError("endpoint 必须是本机 Chrome 的浏览器 WebSocket 地址")
		self._check_cdp_login_risk_lock(None)
		try:
			token = login_via_existing_chrome(
				endpoint=endpoint, timeout=timeout, check_risk_lock=lambda: self._check_cdp_login_risk_lock(None),
			)
		except PlatformRiskError as error:
			if "risk_lock" not in error.details:
				self._record_cdp_risk_lock(error=error)
			raise
		self._check_cdp_login_risk_lock(None)
		with self._state_lock:
			self._save_token(token)
			self._token = token
		return {**token, "_method": "常用 Chrome 授权导入"}

	def import_curl(self, command: str) -> dict[str, Any]:
		"""验证导入的 Cookie 后替换原生登录态；失败不降级、不覆盖旧会话。"""
		if self._platform != "zhipin":
			raise ValueError("cURL 导入目前仅支持 BOSS 直聘")
		self._check_cdp_login_risk_lock(None)
		token = parse_curl_auth(command)
		if not self._verify_cookie(token):
			raise AuthRequired("导入登录态未通过验证")
		with self._state_lock:
			self._save_token(token)
			self._token = token
		return {**token, "_method": "cURL 导入"}

	def _has_primary_cookie(self, token: dict[str, Any]) -> bool:
		cookies = token.get("cookies")
		primary_cookie = "wt2"
		return isinstance(cookies, dict) and bool(cookies.get(primary_cookie))

	def _verify_cookie(self, token: dict[str, Any]) -> bool:
		"""验证 Cookie 是否有效。"""
		self._check_cdp_login_risk_lock(None)
		# 代理环境变量坏了不是 Cookie 失效：httpx 会在请求前抛 ValueError /
		# InvalidURL，前者被下面的通用兜底吞成 False（login 白降级到 CDP /
		# 扫码，import_curl 报「导入登录态未通过验证」），后者直接逃逸
		# （Issue #2203）。先走共享解析器校验代理配置，坏配置按
		# ProxyConfigurationError 上抛，命令层映射成确定性的 INVALID_PARAM。
		resolve_proxy()
		try:
			import httpx
			from boss_agent_cli.api import endpoints
			from boss_agent_cli.api.client import AccountRiskError, PlatformRateLimitError
			from boss_agent_cli.api.zhipin_errors import platform_risk_page_response, raise_platform_risk_response

			# 平台可能以 302 把请求送到 403 / verify / security 页：不跟随重定向
			# 时响应体是空的重定向页、resp.url 仍是原地址，风控页判定不命中，
			# 风险锁也不会落盘（Issue #2236）。与 _base_client 的最终 URL 口径一致。
			# 同时给每一跳挂出站 guard：跨域 / HTTPS→HTTP 第二跳必须在发送前中止，
			# 不能先把 Cookie 与 Referer 交出去再校验最终 URL（Issue #3531）。
			with httpx.Client(
				cookies=domain_bound_cookies(token.get("cookies", {})),
				headers={
					"User-Agent": token.get("user_agent")
					or "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36",
					"Referer": "https://www.zhipin.com/",
				},
				timeout=10,
				follow_redirects=True,
				event_hooks={"request": [guard_outbound_request]},
			) as client:
				resp = client.get(endpoints.USER_INFO_URL)
			try:
				final_url = str(resp.url)
			except Exception:
				# 无法确认最终主机时不能把响应正文当作平台结果。
				return False
			if not is_secure_zhipin_url(final_url):
				return False
			try:
				data = resp.json()
			except (ValueError, RecursionError):
				# ValueError 覆盖 JSON 语法错误；深嵌套响应在 3.11–3.13 抛 RecursionError。
				# 与解析失败一样按「响应无法解析」处理：Cookie 校验视为失败（Issue #1378）。
				data = None
			if isinstance(data, dict):
				raise_platform_risk_response(data)
			page_risk = platform_risk_page_response(
				url=final_url,
				content_type=str(getattr(resp, "headers", {}).get("content-type", "")),
				body=resp.text if isinstance(resp.text, str) else "",
			)
			if page_risk is not None:
				raise_platform_risk_response(page_risk)
			if resp.status_code == 403:
				raise AccountRiskError(
					"Cookie 验证遇到平台安全页，请先在官方页面完成验证",
					details={"platform_code": None, "risk_source": "security_page_or_forbidden"},
				)
			# 限流不是会话失效的证据（与 _probe_reused_session 的 #2092 同口径）：
			# 429 或业务码 9 说明验证被拒，不能据此清登录态并降级到 CDP / 扫码，
			# 而应等待限流窗口后重试（Issue #2237）。
			rate_limited_code = endpoints.CODE_RATE_LIMITED
			if resp.status_code == 429 or (
				isinstance(data, dict)
				and data.get("code") in (rate_limited_code, str(rate_limited_code))
			):
				raise PlatformRateLimitError(
					"登录态验证被平台限流，当前无法确认 Cookie 是否有效；请等待后重试"
				)
			resp.raise_for_status()
			return bool(isinstance(data, dict) and is_platform_success_code(data.get("code")))
		except PlatformRiskError as error:
			self._record_cdp_risk_lock(error=error, token=token)
			raise
		except OutboundRequestBlocked:
			# 出站 guard 在发送前中止：这不是登录态失效的证据，也不应触发换通道。
			# 保留异常，让 login/import_curl 的统一错误边界阻止换通道。
			raise
		except (httpx.HTTPError, ValueError, KeyError):
			return False

	def force_refresh(self, cdp_url: str | None = None, browser_source: str | None = None) -> None:
		"""静默刷新登录态。

		``browser_source`` 与 ``api/browser_source.py`` 的策略表同源：刷新走的是
		httpx 通道之外的浏览器（CDP 或 headless），所以它同样受策略约束——
		否则 ``stored-cookie`` 只锁住了浏览器通道，stoken 过期时这里照样会背着
		用户起一个 headless Chromium 带着本地 Cookie 访问平台（Issue #387 / PR #404
		review 第 10 条）。``None`` / ``auto`` 行为与引入该参数前逐字一致。
		"""
		from boss_agent_cli.api.browser_source import CHANNEL_CDP, BrowserSourceUnavailable, resolve_policy

		self._check_cdp_login_risk_lock(cdp_url)
		policy = resolve_policy(browser_source)
		snapshot = self._store.load()
		operation_lock_factory = getattr(self._store, "refresh_operation_lock", None)
		operation_lock = operation_lock_factory() if callable(operation_lock_factory) else nullcontext()
		try:
			with operation_lock:
				with self._store.refresh_lock():
					self._check_cdp_login_risk_lock(cdp_url)
					current = self._store.load()
				if _session_changed(snapshot, current):
					self._adopt_latest_token()
					return
				if current is None:
					raise TokenRefreshFailed("无法刷新 Token，请重新登录")
				if policy.fail_closed and not policy.auto_probe_cdp and not cdp_url:
					raise BrowserSourceUnavailable(
					policy, attempted=(), detail="stoken 刷新需要 --cdp-url，该来源不会探测默认端口"
				)
				cookies = current.get("cookies")
				if not isinstance(cookies, dict):
					raise TokenRefreshFailed("本地登录态缺少 cookies，无法刷新，请重新登录")
				self._logger.info("Token 过期，正在静默刷新...")
				try:
					if policy.allows(CHANNEL_CDP) and probe_cdp(cdp_url):
						expected_wt2 = cookies.get("wt2")
						if not isinstance(expected_wt2, str) or not expected_wt2.strip():
							raise TokenRefreshFailed(
							"本地登录态缺少有效的 wt2，无法确认 CDP 账号，拒绝刷新 stoken"
						)
						self._logger.info("检测到 CDP，使用 CDP 刷新 stoken")
						new_stoken = refresh_stoken_via_cdp(
							cdp_url, policy=policy, expected_wt2=expected_wt2
						)
					elif not policy.allow_browser_launch:
						raise BrowserSourceUnavailable(
							policy, attempted=(CHANNEL_CDP,) if policy.allows(CHANNEL_CDP) else (),
							detail="stoken 刷新不会降级到 headless",
						)
					else:
						self._logger.info("CDP 不可用，降级到 headless 刷新 stoken")
						new_stoken = refresh_stoken(cookies, current.get("user_agent", ""))
					if not isinstance(new_stoken, str) or not new_stoken.strip():
						raise TokenRefreshFailed("Token 刷新失败：刷新通道未返回 stoken，请重新登录")
					previous_stoken = current.get("stoken")
					if isinstance(previous_stoken, str) and previous_stoken and new_stoken == previous_stoken:
						raise TokenRefreshFailed("Token 刷新失败：刷新通道返回的仍是原 stoken，请重新登录")
					refreshed = {**current, "stoken": new_stoken}
					with self._state_lock:
						if not self._save_refresh_token(current, refreshed):
							self._token = self._store.load()
							return
						self._token = refreshed
				except PlatformRiskError as error:
					self._record_cdp_risk_lock(cdp_url, error=error, token=current)
					raise
				except (BrowserSourceUnavailable, TokenRefreshFailed, ProxyConfigurationError, BrowserStartupError):
					# 本地浏览器启动失败（非内核缺失）保持类型，由命令层报 BROWSER_START_FAILED；
					# 不能改写成 TokenRefreshFailed 诱导重新登录。
					raise
				except RefreshLockBusy:
					raise
				except OSError:
					raise
				except Exception as error:
					raise TokenRefreshFailed(f"Token 刷新失败: {error}") from error
		except RefreshLockBusy as busy:
			after = self._store.load()
			if _session_changed(snapshot, after):
				self._adopt_latest_token()
				return
			raise RequestBudgetExceeded(
				f"{busy}；请稍后重试", code="REQUEST_BUDGET_EXHAUSTED"
			) from busy

	def check_status(self) -> dict[str, Any] | None:
		return self._store.load()

	def logout(self) -> None:
		"""清除本地登录态"""
		with self._state_lock:
			with self._store.refresh_lock():
				self._store.clear()
			self._token = None
