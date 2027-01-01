from collections.abc import Callable
from contextlib import suppress
import logging
import os
import sys
import time
from typing import TYPE_CHECKING, Any, NoReturn, cast
from urllib.parse import urlsplit

from patchright.sync_api import (
	BrowserContext,
	Error as PlaywrightError,
	Page,
	Response,
	TimeoutError as PlaywrightTimeoutError,
	sync_playwright,
)

from boss_agent_cli.api.browser_source import CHANNEL_CDP, BrowserSourcePolicy, BrowserSourceUnavailable
from boss_agent_cli.api.browser_urls import (
	DEFAULT_CDP_URL,
	is_valid_cdp_http_url,
	is_valid_cdp_ws_url,
	is_secure_zhipin_url,
)
from boss_agent_cli.api.proxy import WEBRTC_LEAK_GUARD_ARGS, ProxyConfigurationError, resolve_proxy
from boss_agent_cli.api.request_budget import is_request_stop
from boss_agent_cli.auth._chrome_cdp import pin_chrome_cdp
from boss_agent_cli.auth.identity import account_fingerprint
from boss_agent_cli.auth.login_diagnostics import login_diagnostic
from boss_agent_cli.auth.page_identity import PageIdentityCapture
from boss_agent_cli.output import redact_sensitive_text
from boss_agent_cli.services.browser_runtime import BrowserStartupError, is_browser_kernel_missing
from boss_agent_cli.services.text_files import strip_control

if TYPE_CHECKING:
	from boss_agent_cli.api.client import PlatformRiskError

LOGIN_PAGE_URL = "https://www.zhipin.com/web/user/"
HOME_URL = "https://www.zhipin.com/"
_logger = logging.getLogger("boss_agent_cli.auth.browser")

# 超时常量（秒/毫秒）
_CDP_PROBE_TIMEOUT = 3  # CDP 探测 HTTP 超时（秒）
_NAV_TIMEOUT_MS = 15000  # 页面导航超时（毫秒）
_NETWORKIDLE_GRACE_MS = 3000  # 首页进入 networkidle 的额外宽限（毫秒）
_POST_LOGIN_WAIT = 3  # 登录成功后等待 cookie 传播（秒）
_PAGE_IDENTITY_WAIT_MS = 5000  # 抓 token/zp_token 时等待页面自己发一条业务请求（毫秒）
_STOKEN_GENERATION_WAIT = 2  # stoken 生成等待（秒）
# 验证成功后的收尾宽限（秒）：页面加载判定最长 15s，再留出读取 UA / Cookie /
# stoken 的余量。中继生命周期也要覆盖这段，否则恰好卡在 deadline 前验证成功
# 的会话会因连接被中继关闭而丢弃（PR #2276 复核）。
_SESSION_FINISH_SECONDS = 20
_HOME_NAV_RETRIES = 2  # 首页导航超时后的重试次数（含首次）


class _UnsafeHomeNavigationError(RuntimeError):
	"""首页导航落到非 HTTPS BOSS 页面。"""

_PLATFORM_BROWSER_CONFIG: dict[str, dict[str, str]] = {
	"zhipin": {
		"login_page_url": LOGIN_PAGE_URL,
		"home_url": HOME_URL,
		"cookie_domain": "zhipin.com",
		"success_cookie": "wt2",
	},
}


def _get_platform_config(platform: str) -> dict[str, str]:
	config = _PLATFORM_BROWSER_CONFIG.get(platform)
	if config is None:
		raise ValueError(f"unsupported platform: {platform}")
	return config


def _find_zhipin_page(pages: list[Any]) -> Any | None:
	for page in pages:
		if is_secure_zhipin_url(getattr(page, "url", "")):
			return page
	return None


def _is_cookie_domain(domain: str, expected_domain: str) -> bool:
	normalized = domain.lstrip(".").rstrip(".").lower()
	expected = expected_domain.lstrip(".").rstrip(".").lower()
	return normalized == expected or normalized.endswith(f".{expected}")


def _ensure_page_evaluable(page: Any, *, timeout_ms: float = _NAV_TIMEOUT_MS) -> bool:
	"""有界确认页面可对 ``page.evaluate``（停在未完成导航时 evaluate 会永久挂起，#390 规则）。

	返回 True 表示已就绪（可安全 evaluate）；False 表示有界等待超时，调用方须容忍并跳过
	页面提取。统一三处「有界 wait_for_load_state → 就绪门禁」的重复逻辑。
	"""
	try:
		page.wait_for_load_state("domcontentloaded", timeout=timeout_ms)
	except Exception:
		return False
	return True


class ReusedSessionStaleError(RuntimeError):
	"""复用的 CDP 登录态在服务端已失效：cookie 还在，但只读探测返回未登录。

	由 ``AuthManager.login`` 捕获后改走 ``reuse_existing=False``（即 ``--force`` 路径）
	重新登录，不把死凭证落盘（Issue #424 第二步）。
	"""


_PROBE_TIMEOUT_MS = 10000  # 复用登录态只读探测的 fetch 超时（毫秒），JS 侧 AbortController 兜底

_PROBE_SCRIPT = r"""
async ({url, timeoutMs}) => {
	const controller = new AbortController();
	const timer = setTimeout(() => controller.abort(), timeoutMs);
	try {
		const resp = await fetch(url, {
			method: 'GET',
			credentials: 'include',
			signal: controller.signal,
			headers: {
				'Accept': 'application/json, text/plain, */*',
				'X-Requested-With': 'XMLHttpRequest',
			},
		});
		const body = await resp.text();
		const contentType = resp.headers.get('content-type') || '';
		const isHtml = contentType.includes('html') || /^\s*(?:<!doctype html|<html)/i.test(body);
		const isHtmlRestricted = isHtml && (/<title\b[^>]*>\s*访问受限\s*<\/title\s*>/i.test(body)
			|| (/<h[1-3]\b[^>]*>\s*访问受限\s*<\/h[1-3]\s*>/i.test(body)
				&& /异常行为|违规访问|暂时被禁止访问/.test(body)));
		const isHtmlVerification = isHtml && /<title[^>]*>[^<]*(安全验证|安全校验|风险验证)/i.test(body);
		// Pass classification metadata only: never return an IP, recovery time or raw HTML.
		const metadata = {
			__auth_response_url__: resp.url || '', __auth_response_status__: resp.status,
			__auth_response_content_type__: isHtml ? 'text/html' : contentType,
			__auth_response_body__: isHtmlRestricted ? '<title>访问受限</title>'
				: isHtmlVerification ? '<title>安全验证</title>' : '',
		};
		let data;
		try { data = JSON.parse(body); } catch (_) { data = null; }
		if (data && typeof data === 'object' && !Array.isArray(data)) {
			return {...data, ...metadata};
		}
		return {code: -1, message: '复用会话探测响应不是 JSON 对象', ...metadata};
	} catch (e) {
		return {code: -1, message: String((e && e.message) || e)};
	} finally {
		clearTimeout(timer);
	}
}
"""


def _raise_if_security_page(page: Any, *, is_cdp: bool = False) -> None:
	from boss_agent_cli.api.zhipin_errors import platform_risk_page_response, raise_platform_risk_response

	url = getattr(page, "url", "")
	# 页面来源必须先通过官方 HTTPS BOSS 校验，再允许页面路径参与
	# 风控分类。外域页面可以伪造“访问受限”标题；将其分类为平台
	# 风控会错误持久化账号风险锁，而不是按导航来源不可信收口。
	if isinstance(url, str) and url and not is_secure_zhipin_url(url):
		return
	page_risk = platform_risk_page_response(url=url) if isinstance(url, str) else None
	if page_risk is not None:
		raise_platform_risk_response(page_risk, is_cdp=is_cdp)


def _probe_reused_session(page: Any, *, platform: str) -> str:
	"""在已就绪的页面里用同一浏览器会话做一次只读探测，判断复用的登录态是否仍有效。

	返回 ``"valid"`` / ``"stale"`` / ``"unverified"``；命中风控（code 36 / 环境类 code 37）
	直接抛 ``AccountRiskError`` / ``EnvironmentRiskError``，由调用链按风控契约立即终止。

	- 探测经页面自身的 ``fetch``（``credentials: include``）发出：用的是浏览器里的会话，
	  不读本地凭据，与 ``existing-browser`` 来源「不读本地凭据」的约束一致。
	- 只探测 zhipin：其他平台没有在本地核实过的只读探测端点，按 ``unverified`` 处理。
	- fetch 自身失败（网络 / 超时，``code == -1``）视为 ``unverified``：无法证明失效就不
	  阻断登录，但会在 stderr 提示；真失效的兜底是 ``boss login --force``。
	- 限流（码 9 / HTTP 429）同样判 ``unverified``：以清空用户 Cookie 的强制重登来响应
	  限流只会毁掉仍然有效的会话（Issue #2092）。其余非 0 码按 #424 契约判 ``stale``。
	"""
	if platform != "zhipin":
		return "unverified"
	from boss_agent_cli.api import endpoints
	from boss_agent_cli.api.client import PlatformRiskError
	from boss_agent_cli.api.zhipin_errors import is_platform_success_code, platform_risk_page_response, raise_platform_risk_response

	_raise_if_security_page(page, is_cdp=True)
	try:
		data = page.evaluate(_PROBE_SCRIPT, {"url": endpoints.USER_INFO_URL, "timeoutMs": _PROBE_TIMEOUT_MS})
	except PlatformRiskError:
		raise
	except Exception as exc:  # evaluate 本身失败（页面被关等）：无法验证，不阻断
		_logger.debug("复用登录态探测 evaluate 失败: %s", strip_control(redact_sensitive_text(str(exc))))
		# evaluate 失败也可能是页面刚被重定向到安全验证页（执行上下文销毁）。风控是
		# 硬边界：先复查当前页面，再按 unverified 收口（Issue #2301）。
		try:
			_raise_if_security_page(page, is_cdp=True)
		except PlatformRiskError:
			raise
		except Exception:
			pass
		return "unverified"
	if not isinstance(data, dict):
		return "unverified"
	raise_platform_risk_response(data, is_cdp=True)
	page_risk = platform_risk_page_response(
		url=str(data.get("__auth_response_url__") or ""),
		content_type=str(data.get("__auth_response_content_type__") or ""),
		body=str(data.get("__auth_response_body__") or ""),
	)
	if page_risk is not None:
		raise_platform_risk_response(page_risk, is_cdp=True)
	if "__auth_response_url__" not in data:
		response_url = str(getattr(page, "url", "") or "")
	else:
		response_url = str(data.get("__auth_response_url__") or "")
	if not is_secure_zhipin_url(response_url):
		_logger.warning("复用登录态探测响应地址不安全，按未验证处理")
		return "unverified"
	if data.get("__auth_security_page__") is True or data.get("__auth_response_status__") == 403:
		from boss_agent_cli.api.client import AccountRiskError

		raise AccountRiskError("复用会话探测遇到平台安全验证", is_cdp=True, details={"platform_code": None})
	code = data.get("code")
	if is_platform_success_code(code):
		return "valid"
	if code == -1:
		return "unverified"
	# 限流不是会话失效的证据：码 9 / HTTP 429 判 unverified，避免 _cdp_login 改走
	# reuse_existing=False，在打开登录页前清掉用户浏览器里仍然有效的 Cookie
	# （Issue #2092）。其余非 0 码维持 #424 / #427 的既定契约——未知响应宁可重登，
	# 也不把可能已失效的凭证当「复用成功」落盘。
	if code in (endpoints.CODE_RATE_LIMITED, str(endpoints.CODE_RATE_LIMITED)) or data.get("__auth_response_status__") == 429:
		return "unverified"
	return "stale"


def _clear_platform_cookies(context: Any, *, cookie_domain: str) -> None:
	"""只清除该 context 内目标平台域（含子域）的 cookie，其他站点 cookie 原样保留。

	``clear_cookies(domain=...)`` 的 domain 参数按精确值匹配，而登录态 cookie 的 domain
	既可能是 ``.zhipin.com`` 也可能是 ``www.zhipin.com``，所以先按 ``_is_cookie_domain``
	枚举出实际存在的 domain 值再逐一清除，不用正则（避免误伤 ``evil-zhipin.com``）。
	"""
	domains = {
		str(cookie.get("domain", ""))
		for cookie in context.cookies()
		if _is_cookie_domain(str(cookie.get("domain", "")), cookie_domain)
	}
	for domain in sorted(domains):
		context.clear_cookies(domain=domain)


def _matching_cookies(context: Any, *, cookie_domain: str) -> list[dict[str, Any]]:
	return [cookie for cookie in context.cookies() if _is_cookie_domain(cookie.get("domain", ""), cookie_domain)]


def _unique_primary_cookie(
	context: Any, *, cookie_domain: str, success_cookie: str
) -> tuple[list[dict[str, Any]], str | None]:
	"""Return matching cookies and the unique non-empty primary value, if present."""
	cookies = _matching_cookies(context, cookie_domain=cookie_domain)
	values = {
		cookie.get("value")
		for cookie in cookies
		if cookie.get("name") == success_cookie and isinstance(cookie.get("value"), str) and cookie["value"].strip()
	}
	invalid = any(
		cookie.get("name") == success_cookie
		and (not isinstance(cookie.get("value"), str) or not cookie["value"].strip())
		for cookie in cookies
	)
	if invalid or len(values) > 1:
		return cookies, None
	return cookies, next(iter(values)) if values else ""


def _find_logged_in_context(
	contexts: list[Any], *, cookie_domain: str, success_cookie: str
) -> tuple[Any | None, int, str]:
	"""跨所有 browser context 搜索非空成功 cookie。

	返回 ``(匹配的 context, 其序号 index, 成功 cookie 的不可逆指纹)``；未命中返回
	``(None, -1, "")``。指纹用于多个 context 持有同一账号时让用户区分选中的是哪个 context
	（见 ``_account_fingerprint``）。cookie 一律由调用方在导航后重读，不在此处返回
	早期快照，避免调用方误用过期值。
	"""
	conflict_seen = False
	matches: list[tuple[Any, int, str]] = []
	for index, context in enumerate(contexts):
		_cookies, value = _unique_primary_cookie(context, cookie_domain=cookie_domain, success_cookie=success_cookie)
		if value is None:
			conflict_seen = True
			continue
		if value:
			matches.append((context, index, value))
	if conflict_seen:
		raise ValueError("CDP 浏览器 context 中的登录 Cookie 无法唯一确认，拒绝复用")
	if len({value for _context, _index, value in matches}) > 1:
		raise ValueError("CDP 浏览器 context 中存在不同账号的登录 Cookie，拒绝复用")
	if matches:
		context, index, value = matches[0]
		return context, index, _account_fingerprint(value)
	return None, -1, ""


def _account_fingerprint(cookie_value: str) -> str:
	"""对登录态 cookie 值做不可逆指纹（SHA-256 前 8 位十六进制），用于账号区分。

	zhipin 的 ``wt2`` 等成功 cookie 是加密 token，没有可直接展示的明文账号字段；
	但同一账号的 cookie 值稳定、不同账号不同，故用哈希前缀作为「账号指纹」——
	既能让用户在多 context 下区分选中的是不是目标账号，又不泄露 cookie 本身。
	"""
	return account_fingerprint(cookie_value, length=8)


def _browser_diag(message: str) -> None:
	"""Diagnostic browser messages: debug by default; stderr only when BOSS_BROWSER_VERBOSE=1."""
	# 诊断文本先过统一脱敏边界，再进 stdlib logger 与 stderr：即使未来有人把
	# 凭据形态的值拼进诊断，也不会绕过全项目一致的 redact_sensitive_text 口径。
	message = strip_control(redact_sensitive_text(message))
	_logger.debug(message)
	if os.environ.get("BOSS_BROWSER_VERBOSE", "").strip() in {"1", "true", "yes", "on"}:
		print(message, file=sys.stderr)


def _safe_user_agent(page: Any) -> str:
	"""获取 UA；仅在页面已确认加载（domcontentloaded 已到达）后调用。

	页面处于未完成导航时，patchright 的 page.evaluate 会因执行上下文
	无法建立而永久挂起（不抛异常），因此绝不能在导航卡住后调用本函数。
	"""
	try:
		return cast("str", page.evaluate("navigator.userAgent"))
	except Exception:
		return ""


def _warm_home_for_runtime(page: Any, home_url: str, *, stage: str, is_cdp: bool = False) -> bool:
	"""预热首页运行时；返回首页是否成功进入 domcontentloaded。

	networkidle 只尽力等待，不作为必须条件。返回 False 表示首页导航
	超时/失败、页面仍处于未完成导航状态——此时调用方必须避免对其执行
	evaluate（patchright 会因执行上下文无法建立而永久挂起）。

	普通导航超时可有界重试；已进入安全验证页立即抛风险，不清掉页面再请求。
	"""
	from boss_agent_cli.api.client import PlatformRiskError

	loaded = False
	for attempt in range(_HOME_NAV_RETRIES):
		try:
			page.goto(home_url, wait_until="domcontentloaded", timeout=_NAV_TIMEOUT_MS)
			page_url = getattr(page, "url", "")
			if isinstance(page_url, str) and page_url and not is_secure_zhipin_url(page_url):
				raise _UnsafeHomeNavigationError("首页导航最终地址不是受信任的 HTTPS BOSS 地址")
			_raise_if_security_page(page, is_cdp=is_cdp)
			loaded = True
			break
		except PlatformRiskError:
			raise
		except _UnsafeHomeNavigationError:
			raise
		except Exception as e:
			_raise_if_security_page(page, is_cdp=is_cdp)
			_browser_diag(f"[boss] {stage}：首页导航未在预期时间完成（{e}），重试 {attempt + 1}/{_HOME_NAV_RETRIES}...")
			try:
				page.goto("about:blank", wait_until="domcontentloaded", timeout=_NAV_TIMEOUT_MS)
			except Exception:
				pass
	try:
		page.wait_for_load_state("networkidle", timeout=_NETWORKIDLE_GRACE_MS)
	except Exception as e:
		# Expected on zhipin (long-polling). Do not dump to TTY for normal users.
		_browser_diag(f"[boss] {stage}：首页未进入 networkidle（{e}），继续提取凭证")
	_raise_if_security_page(page, is_cdp=is_cdp)
	page_url = getattr(page, "url", "")
	if isinstance(page_url, str) and page_url and not is_secure_zhipin_url(page_url):
		raise _UnsafeHomeNavigationError("首页导航最终地址不是受信任的 HTTPS BOSS 地址")
	return loaded


def probe_cdp(cdp_url: str | None = None) -> str | None:
	"""探测 CDP 是否可用，返回 WebSocket URL 或 None。"""
	import httpx

	base = cdp_url or DEFAULT_CDP_URL
	if not is_valid_cdp_http_url(base):
		return None
	try:
		resp = httpx.get(f"{base}/json/version", timeout=_CDP_PROBE_TIMEOUT)
		payload = resp.json()
		# 非对象 JSON（[] / null / 标量）没有 webSocketDebuggerUrl 可读。直接 .get 会抛
		# AttributeError 并中断登录降级链，故与 _fetch_ws_url 同口径：视为探测不可用。
		# 与解析失败一样按「拿不到调试端口」处理（Issue #1421）。
		if not isinstance(payload, dict):
			return None
		ws_url = payload.get("webSocketDebuggerUrl")
		# 真值对象 / 相对地址 / 公网 WS 会被 doctor 报成可用通道，也会被
		# connect_over_cdp 当成端点（Issue #2869、#3531）。
		if not isinstance(ws_url, str) or not is_valid_cdp_ws_url(ws_url, expected_http_url=base):
			return None
		return ws_url
	# ValueError 覆盖 JSON 语法错误；深嵌套响应在 3.11–3.13 抛 RecursionError。
	# 与解析失败一样按「响应无法解析」处理：拿不到调试端口即视为探测不可用（Issue #1378）。
	# httpx.InvalidURL 直接继承 Exception（不是 HTTPError / ValueError）：畸形 cdp-url
	# 会让探测异常逃逸、打断登录降级链（Issue #2235）。
	except (httpx.HTTPError, httpx.InvalidURL, ValueError, KeyError, RecursionError):
		return None


class ChromeSessionImportError(RuntimeError):
	"""A redacted failure while importing from an explicitly approved Chrome session."""

	def __init__(self, code: str, message: str, *, details: dict[str, int | str] | None = None) -> None:
		super().__init__(message)
		self.code = code
		self.details = details


class IncompleteCDPSessionError(ChromeSessionImportError):
	"""普通 CDP 未取得完整凭据：保留旧会话，不自动切换到扫码。"""

	def __init__(self) -> None:
		super().__init__(
			"LOGIN_CREDENTIAL_EXTRACTION_FAILED", "CDP 未取得可用的 __zp_stoken__，未保存登录态",
			details={"reason": "missing_stoken"},
		)


def _credential_string(value: Any) -> str:
	"""凭据必须是非空白字符串；不把漂移类型转成看似可用的令牌。"""
	return value if isinstance(value, str) and value.strip() else ""


def _is_boss_origin(page_url: str) -> bool:
	try:
		url = urlsplit(page_url)
		return (
			url.scheme == "https" and url.hostname == "www.zhipin.com"
			and url.port in (None, 443) and url.username is None and url.password is None
		)
	except (AttributeError, ValueError):
		return False


def _read_existing_chrome_session(
	context: BrowserContext, page: Page, *, deadline: float, check_risk_lock: Callable[[], None],
	on_risk: Callable[["PlatformRiskError"], None],
) -> dict[str, Any]:
	from boss_agent_cli.api import endpoints
	from boss_agent_cli.api.client import AccountRiskError, PlatformRateLimitError, PlatformRiskError
	from boss_agent_cli.api.zhipin_errors import (
		is_platform_success_code, platform_risk_page_response, raise_platform_risk_response, response_message,
	)

	identity = PageIdentityCapture(page, origin=HOME_URL.rstrip("/"))
	auth_paths = {urlsplit(url).path for url in (endpoints.USER_INFO_URL, endpoints.RESUME_BASEINFO_URL)}
	response_risk: PlatformRiskError | None = None
	pending_forbidden: dict[Response, AccountRiskError] = {}
	# 需要读取正文才能判定风险 / 限流 / 账号验证的业务响应。正文读取可能晚于
	# 表头事件返回（见 check_page）：只跟踪 403 会让另一条认证成功响应把
	# verified 置真后提前提交，而仍在途的 HTTP 200 正文带着风险码 32 /
	# 限流码 9 被丢弃（PR #2276 复核）。
	pending_inspection: set[Response] = set()
	verified = False
	auth_rejected = False
	inspection_incomplete = False
	limited = False
	last_status: dict[str, int | str] = {}

	def on_response(response: Response) -> None:
		nonlocal response_risk, verified, auth_rejected, inspection_incomplete, limited, last_status
		if response_risk is not None or not _is_boss_origin(response.url):
			return
		try:
			risk = platform_risk_page_response(url=response.url)
			if risk is not None:
				raise_platform_risk_response(risk, is_cdp=True)
			path = urlsplit(response.url).path
			is_auth = path in auth_paths and response.request.method == "GET"
			# Any main-frame business response can halt import. Only auth GETs can prove a session.
			if (not is_auth and not path.startswith("/wapi/")) or response.frame != page.main_frame:
				return
			status = response.status
			if status == 429:
				limited = True
				return
			if status == 403:
				pending_forbidden[response] = AccountRiskError(
					"官网业务请求返回访问限制", is_cdp=True, details={
						"platform_code": None,
						"login_diagnostic": login_diagnostic(page, stage="probe_session", response=response),
					},
				)
			if is_auth:
				last_status = {"http_status": status}
				if status == 401:
					auth_rejected = True
					verified = False
			content_type = response.headers.get("content-type", "").lower()
			data: Any = None
			# 只有会读取正文的响应才需要等待；正文读完（或读取失败）后移出。
			if is_auth or status == 403 or "html" in content_type or "json" in content_type:
				pending_inspection.add(response)
			# 刷新可能中断正文读取；读取失败与尚未读完一样，不能证明风险检查完成。
			try:
				if "html" in content_type:
					risk = platform_risk_page_response(url=response.url, content_type=content_type, body=response.text())
				elif is_auth or status == 403 or "json" in content_type:
					data = response.json()
					if isinstance(data, dict):
						risk = {"code": data.get("code"), "message": response_message(data)}
			except (PlaywrightError, ValueError, RecursionError):
				# ValueError 覆盖 JSON 语法错误；深嵌套响应在 3.11–3.13 抛 RecursionError。
				inspection_incomplete = True
			if risk is not None:
				raise_platform_risk_response(risk, is_cdp=True)
			if status == 403:
				raise pending_forbidden[response]
			if not isinstance(data, dict):
				return
			code = data.get("code")
			if is_auth and type(code) is int:
				last_status = {"http_status": status, "platform_code": code}
			if code in (endpoints.CODE_RATE_LIMITED, str(endpoints.CODE_RATE_LIMITED)):
				limited = True
			elif is_auth and code in (5, "5"):
				# 明确未登录会撤销先前的认证成功；迟到的旧成功响应不能再次放行。
				auth_rejected = True
				verified = False
			elif is_auth and not auth_rejected and 200 <= status < 300 and is_platform_success_code(code) and data.get("zpData"):
				verified = True
		except PlaywrightError:
			# 导航中丢失 frame 也无法完成这条业务响应的风险判定。
			inspection_incomplete = True
			return
		except PlatformRiskError as error:
			if response_risk is None:
				error.details["login_diagnostic"] = login_diagnostic(page, stage="probe_session", response=response)
				response_risk = error
				on_risk(error)
		finally:
			pending_inspection.discard(response)
			pending_forbidden.pop(response, None)

	rate_limit_grace_used = False

	def check_page() -> str:
		nonlocal rate_limit_grace_used
		# Body reads in Playwright event handlers can outlive the wait that delivered the headers.
		while response_risk is None and (pending_forbidden or pending_inspection):
			remaining_ms = (deadline - time.monotonic()) * 1000
			if remaining_ms <= 0:
				if pending_forbidden:
					raise next(iter(pending_forbidden.values()))
				# 已知限流时优先按限流收口：判定虽未完成，但结论已经足以阻止导入。
				if limited:
					raise PlatformRateLimitError()
				# 正文在超时前没有读完：无法确认这条业务响应是否带风险 / 限流码。
				# 不提交会话、保留旧登录态；不提供自动重试或降级指引。
				raise ChromeSessionImportError(
					"AUTH_REQUIRED", "等待期间未能完成对 BOSS 业务响应的风险判定，未导入登录态",
					details={"reason": "risk_check_incomplete"},
				)
			if limited and not pending_forbidden:
				# 已经确认限流时不再为其他在途正文等满 --timeout：只多等一个轮询
				# 周期，给可能带账号风险码的正文一次完成机会，随后立即按限流收口。
				if rate_limit_grace_used:
					raise PlatformRateLimitError()
				rate_limit_grace_used = True
			page.wait_for_timeout(min(250, remaining_ms))
		if response_risk is not None:
			raise response_risk
		if page.is_closed():
			raise ChromeSessionImportError(
				"BROWSER_SESSION_NOT_FOUND", "所选 Chrome 标签页已关闭", details={"reason": "tab_closed"},
			)
		page_url = page.url
		if not _is_boss_origin(page_url):
			raise ChromeSessionImportError("BROWSER_SESSION_NOT_FOUND", "所选标签页已离开 BOSS 直聘官网")
		_raise_if_security_page(page, is_cdp=True)
		if limited:
			raise PlatformRateLimitError()
		if inspection_incomplete:
			raise ChromeSessionImportError(
				"AUTH_REQUIRED", "未能完成 BOSS 业务响应的风险判定，未导入登录态",
				details={"reason": "risk_check_incomplete"},
			)
		if auth_rejected:
			raise ChromeSessionImportError("AUTH_REQUIRED", "官网页面的账号验证响应表明登录态已失效", details=last_status)
		return page_url

	try:
		check_page()
		page.on("response", on_response)
		check_risk_lock()
		print("[boss] 已连接 Chrome。请在原 BOSS 标签页刷新一次，或在该页打开个人简历。", file=sys.stderr)
		while not verified and not limited:
			check_page()
			remaining_ms = (deadline - time.monotonic()) * 1000
			if remaining_ms <= 0:
				raise ChromeSessionImportError(
					"AUTH_REQUIRED", "等待期间未观察到官网页面成功的账号验证响应", details=last_status or None,
				)
			page.wait_for_timeout(min(250, remaining_ms))
		check_page()
		check_risk_lock()
		if verified:
			# 风险判定已完成后再给收尾（页面可评估、UA、Cookie、stoken）一个有界
			# 宽限，不再和用户等待争同一个 deadline。仍在途的风险正文不走这条
			# 路径，避免推迟风控 / 限流结论。
			now = time.monotonic()
			if deadline - now < _SESSION_FINISH_SECONDS:
				deadline = now + _SESSION_FINISH_SECONDS
		remaining_ms = (deadline - time.monotonic()) * 1000
		page_ready = remaining_ms > 0 and _ensure_page_evaluable(page, timeout_ms=min(_NAV_TIMEOUT_MS, remaining_ms))
		check_page()
		if not page_ready:
			raise ChromeSessionImportError("AUTH_REQUIRED", "等待已验证的 BOSS 标签页加载完成超时")
		ua = _safe_user_agent(page)
		page_url = check_page()
		cookies = {
			item["name"]: item["value"] for item in context.cookies([page_url, endpoints.USER_INFO_URL])
			if _is_cookie_domain(item["domain"], "zhipin.com")
		}
		check_page()
		if not cookies.get("wt2"):
			raise ChromeSessionImportError("AUTH_REQUIRED", "已验证的 BOSS 标签页没有可保存的登录 Cookie")
		stoken = cookies.get("__zp_stoken__") or _extract_stoken(page, origin=HOME_URL.rstrip("/"))
		check_page()
		if not stoken:
			raise ChromeSessionImportError("LOGIN_CREDENTIAL_EXTRACTION_FAILED", "BOSS 标签页尚未生成 __zp_stoken__")
		return {"cookies": cookies, "stoken": stoken, "user_agent": ua, **identity.captured}
	except PlaywrightError:
		if response_risk is not None:
			raise response_risk
		if pending_forbidden:
			raise next(iter(pending_forbidden.values())) from None
		# 凭据提取期间的导航可能同时进入安全页并中断浏览器调用，风险优先于连接错误。
		with suppress(PlaywrightError):
			_raise_if_security_page(page, is_cdp=True)
		raise
	finally:
		identity.close()
		with suppress(PlaywrightError):
			page.remove_listener("response", on_response)


def login_via_existing_chrome(
	*, endpoint: str, timeout: int, check_risk_lock: Callable[[], None],
) -> dict[str, Any]:
	"""Verify the chosen tab after the CLI has obtained the user's consent."""
	print("[boss] 如 Chrome 显示本次调试连接的授权弹窗，请选择「允许」。", file=sys.stderr)
	deadline = time.monotonic() + timeout
	stage = "start_driver"
	bridge = None
	local_state_error: OSError | None = None
	observed_risk: PlatformRiskError | None = None

	def check_local_state() -> None:
		nonlocal local_state_error
		try:
			check_risk_lock()
		except OSError as error:
			# 从真实本地状态检查边界识别来源，兼容共享配置和无 filename 的文件错误。
			local_state_error = error
			raise

	def record_risk(error: "PlatformRiskError") -> None:
		nonlocal observed_risk
		if observed_risk is None:
			observed_risk = error

	try:
		# Exit the driver to detach the client. Do not close the user's browser or tab.
		with pin_chrome_cdp(endpoint, timeout=timeout + _SESSION_FINISH_SECONDS) as bridge, sync_playwright() as playwright:
			check_local_state()
			stage = "connect"
			browser = playwright.chromium.connect_over_cdp(bridge.url, no_defaults=True, timeout=timeout * 1000)
			stage = "select_tab"
			check_local_state()
			tabs = [(context, page) for context in browser.contexts for page in context.pages if _is_boss_origin(page.url)]
			for _, page in tabs:
				_raise_if_security_page(page, is_cdp=True)
			if len(tabs) != 1:
				raise ChromeSessionImportError(
					"BROWSER_SESSION_NOT_FOUND", "请只保留一个已登录的 BOSS 直聘官网标签页",
					details={"stage": stage, "tab_count": len(tabs)},
				)
			context, page = tabs[0]
			stage = "verify_session"
			token = _read_existing_chrome_session(
				context, page, deadline=deadline, check_risk_lock=check_local_state, on_risk=record_risk,
			)
			if not browser.is_connected():
				raise ChromeSessionImportError("BROWSER_SESSION_NOT_FOUND", "Chrome 调试连接已断开")
			stage = "detach"
	except (PlaywrightError, OSError) as error:
		# 本地状态检查抛出的原始错误直接交给登录出口，不以路径推断异常来源。
		# 驱动启动等其他 OSError 继续按浏览器故障分类。
		if error is local_state_error:
			raise
		if stage == "connect":
			if bridge is not None and bridge.redirect_blocked:
				raise ChromeSessionImportError(
					"CDP_UNAVAILABLE", "Chrome 调试地址返回了重定向，连接已停止",
					details={"stage": stage, "reason": "redirect_blocked"},
				) from None
			reason = "timeout" if isinstance(error, (PlaywrightTimeoutError, TimeoutError)) else "connection_failed"
			raise ChromeSessionImportError(
				"CDP_UNAVAILABLE", "Chrome 调试连接被拒绝、超时或无法建立",
				details={"stage": stage, "reason": reason},
			) from None
		if stage in ("select_tab", "verify_session"):
			raise ChromeSessionImportError(
				"BROWSER_SESSION_NOT_FOUND", "Chrome 标签页已关闭或连接已断开", details={"stage": stage},
			) from None
		raise ChromeSessionImportError(
			"CDP_UNAVAILABLE", "本地浏览器驱动启动或断开失败", details={"stage": stage},
		) from None
	finally:
		# 已启动的正文回调可在驱动退出期间完成；最终出口仍须传播确认的风险并落锁。
		if observed_risk is not None:
			raise observed_risk
	return token


def login_via_cdp(
	*,
	cdp_url: str | None = None,
	timeout: int = 120,
	platform: str = "zhipin",
	reuse_existing: bool = True,
) -> dict[str, Any]:
	"""
	通过 CDP 连接用户 Chrome 扫码登录。
	返回 token dict，失败抛异常。

	Args:
		reuse_existing: 为 False 时（``boss login --force``）不扫描、不复用任何已登录
			context，并在扫码前清掉第一个 context 内目标平台域的 cookie，让平台真正
			弹出登录页——否则已失效但仍存在的 ``wt2`` 会被复用路径当成「已登录」落盘，
			用户没有任何重登入口（Issue #424）。只清目标平台域、只清当前 context，
			其他站点与其他 context 不动。
	"""
	from boss_agent_cli.api.client import PlatformRiskError

	config = _get_platform_config(platform)
	login_page_url = config["login_page_url"]
	home_url = config["home_url"]
	cookie_domain = config["cookie_domain"]
	success_cookie = config["success_cookie"]
	ws_url = probe_cdp(cdp_url)
	if not ws_url:
		raise ConnectionError(
			"CDP 不可用：请先以 --remote-debugging-port=9222 启动带调试端口的 Chrome，"
			"再用 --cdp-url 指向该端口重试"
		)

	pw = sync_playwright().start()
	try:
		# 连接与 contexts 读取也在 try 内：握手失败时若泄漏 Playwright driver，
		# 自动登录还会继续启动 patchright 扫码（Issue #1425）。成功路径不在这里
		# stop，只由末尾的 finally 统一收尾，避免重复 stop。
		browser = pw.chromium.connect_over_cdp(ws_url)
		# 跨所有 browser context 搜索已有登录态：命中则复用该 context，不导航登录页
		all_contexts = list(browser.contexts)
		for existing_context in all_contexts:
			for existing_page in existing_context.pages:
				try:
					_raise_if_security_page(existing_page, is_cdp=True)
				except PlatformRiskError as error:
					error.details["login_diagnostic"] = login_diagnostic(existing_page, stage="open_login")
					raise
	except Exception:
		with suppress(Exception):
			pw.stop()
		raise
	try:
		if reuse_existing:
			logged_in_ctx, ctx_index, ctx_account_fp = _find_logged_in_context(
				all_contexts,
				cookie_domain=cookie_domain,
				success_cookie=success_cookie,
			)
		else:
			logged_in_ctx, ctx_index, ctx_account_fp = None, -1, ""
		already_logged_in = logged_in_ctx is not None
		ctx = logged_in_ctx or (browser.contexts[0] if browser.contexts else browser.new_context())
		if not reuse_existing:
			# 强制重登：清掉当前 context 内目标平台域的 cookie。不清的话登录页会因残留
			# 登录态直接跳回首页，轮询立刻命中旧 wt2，--force 形同虚设。
			_clear_platform_cookies(ctx, cookie_domain=cookie_domain)
			print(f"[boss] --force：跳过复用，已清除当前 context 的 {cookie_domain} 登录态，改为重新登录", file=sys.stderr)
		page = _find_zhipin_page(ctx.pages) if already_logged_in and platform == "zhipin" else None
		created_page = page is None
		if page is None:
			page = ctx.new_page()
	except Exception:
		# connect 成功之后、主 try 之前的 context / 页面准备同样要收尾 driver：
		# target 在握手后断开（clear_cookies / new_page 抛错）时异常直接穿透会
		# 泄漏 Playwright driver 进程，普通登录随后还会降级再起一个 patchright
		# （Issue #2043）。成功路径不在这里 stop，只由末尾 finally 统一收尾。
		with suppress(Exception):
			pw.stop()
		raise

	stage = "open_login"
	try:
		_raise_if_security_page(page, is_cdp=True)
		if already_logged_in:
			# 多个 context 持有同一账号时，复用第一个并输出 context 序号与不可逆账号指纹。
			print(
				f"[boss] 检测到 CDP Chrome 已登录，正在复用现有登录态"
				f"（context {ctx_index + 1}/{len(all_contexts)}，账号指纹 {ctx_account_fp}）...",
				file=sys.stderr,
			)
			if len(all_contexts) > 1:
				print(
					"[boss] 提示：检测到多个浏览器 context。若账号不符，请关闭多余窗口/"
					"无痕页，或只保留目标账号的登录态后重试。",
					file=sys.stderr,
				)
		else:
			print("[boss] 正在 CDP Chrome 中打开登录页...", file=sys.stderr)
			try:
				page.goto(
					login_page_url,
					wait_until="commit",
					timeout=_NAV_TIMEOUT_MS,
				)
			except Exception:
				pass
			_raise_if_security_page(page, is_cdp=True)

			print(f"[boss] 请在 Chrome 中扫码登录，等待中...（超时 {timeout}s）", file=sys.stderr)

			stage = "wait_for_scan"
			for i in range(timeout):
				time.sleep(1)
				_raise_if_security_page(page, is_cdp=True)
				# 裸 ctx.cookies() 让异常传播：轮询中途 CDP target 死掉时立即报真实连接错误，
				# 而不是被吞成 [] 继续空转到超时，误报成「扫码超时」（与最终读取同一规则）。
				_cookies, primary_value = _unique_primary_cookie(
					ctx, cookie_domain=cookie_domain, success_cookie=success_cookie
				)
				if primary_value:
					print("[boss] 已识别到扫码确认，正在校验并保存凭证…", file=sys.stderr)
					break
				if i > 0 and i % 15 == 0:
					print(f"[boss] 等待中... {i}s", file=sys.stderr)
			else:
				raise TimeoutError(f"CDP 扫码登录超时（{timeout}s）")

		# UA 采集按路径 gate：_safe_user_agent 内部是 page.evaluate，页面停在未完成
		# 导航时会永久挂起（不抛异常），绝不能在导航卡住后调用（#390 规则）。
		#
		# page_ready 是「可对 page evaluate」的统一就绪门禁，覆盖所有复用既有页签
		# （not created_page）的情况——无论预先登录还是扫码后登录。新建页签的就绪由
		# _warm_home_for_runtime 的返回值 home_loaded 表达。
		stage = "read_user_agent"
		ua = ""
		page_ready = False
		# 页面自己给每条业务 XHR 加的 token/zp_token 只能在导航前挂监听才抓得到：
		# 首次 SPA 启动的那批请求就是携带者。
		identity_capture = PageIdentityCapture(page)
		if not already_logged_in:
			# 未登录：登录页 goto 用 wait_until="commit"，不保证执行上下文就绪；扫码轮询
			# 在 cookie 出现时即 break，页面可能仍在导航。采 UA 前做有界就绪确认，卡住则
			# 容忍 UA 为空、不挂起。
			page_ready = _ensure_page_evaluable(page)
			ua = _safe_user_agent(page) if page_ready else ""
			# evaluate 之后页面可能已跳到安全页：命中即停止，不再自动预热首页（Issue #863）。
			_raise_if_security_page(page, is_cdp=True)
			stage = "warm_home"
			home_loaded = _warm_home_for_runtime(page, home_url, stage="登录后回到首页", is_cdp=True)
		elif created_page:
			# 复用登录态但无既有平台页签：新建页签回平台 home
			stage = "warm_home"
			home_loaded = _warm_home_for_runtime(page, home_url, stage="复用登录态回首页", is_cdp=True)
			page_ready = home_loaded
			stage = "read_user_agent"
			ua = _safe_user_agent(page) if home_loaded else ""
		else:
			# 复用既有平台页签（已预先登录）：不导航，避免打断用户页面；有界确认就绪后采 UA。
			home_loaded = False
			page_ready = _ensure_page_evaluable(page)
			ua = _safe_user_agent(page) if page_ready else ""
		_raise_if_security_page(page, is_cdp=True)

		if already_logged_in:
			# 复用只证明 cookie 存在，不证明服务端仍认：wt2 已失效但仍在 jar 里时，
			# 不探测就会把死凭证当「登录成功」落盘，之后每条命令都 AUTH_REQUIRED（Issue #424）。
			stage = "probe_session"
			probe_ready = home_loaded if created_page else page_ready
			status = _probe_reused_session(page, platform=platform) if probe_ready else "unverified"
			if status == "stale":
				raise ReusedSessionStaleError("复用的登录态已在服务端失效（只读探测返回未登录），不落盘；改为重新登录")
			if status == "unverified":
				print(
					"[boss] 提示：未能在线验证复用的登录态（页面未就绪或探测失败）；"
					"若之后命令报 AUTH_REQUIRED，请用 boss login --cdp --force 强制重登。",
					file=sys.stderr,
				)
			else:
				print("[boss] 复用的登录态已通过只读验证。", file=sys.stderr)

		# 页面提取前记录主 Cookie，后面只有同一账号才可使用页面来源的 stoken。
		# 不能用吞异常的 _matching_cookies：CDP 断连必须传播，不能当成空快照继续。
		stage = "read_credentials"
		initial_cookies, primary_before = _unique_primary_cookie(
			ctx, cookie_domain=cookie_domain, success_cookie=success_cookie
		)
		all_cookies = {c["name"]: c["value"] for c in initial_cookies}
		if not primary_before:
			raise RuntimeError(f"登录态校验失败：最终读取未拿到主 cookie（{success_cookie}），凭证不落盘")
		page_stoken = ""
		if platform == "zhipin" and (
			(created_page and home_loaded)
			or (not created_page and page_ready and not _credential_string(all_cookies.get("__zp_stoken__")))
		):
			# 页面必须就绪才 evaluate；单独保留页面来源，不能把早期 jar 快照当兜底。
			page_stoken = _credential_string(_extract_stoken(page, origin=HOME_URL.rstrip("/")))
		# 复用既有页签时页面已启动完，只能有界等它自己发一条业务请求。
		identity_capture.wait_for_identity(_PAGE_IDENTITY_WAIT_MS)
		page_identity = identity_capture.result()
		if platform == "zhipin" and not page_identity and not created_page:
			# 新建页签的路径已经在 _warm_home_for_runtime 里导航过，监听器抓到了启动请求；
			# 复用已有页签时页面早已启动完且不再发请求，才需要临时页签补采一次。
			page_identity = _capture_identity_from_probe_page(ctx, home_url, existing=page)
		# 等待页面请求 / 临时首页启动可能才生成或轮换 Cookie（Issue #3470）。
		# 这之后才是最终快照；裸读取使 CDP 断连失败，绝不保存早期快照。
		_raise_if_security_page(page, is_cdp=True)
		try:
			final_cookies, primary_after = _unique_primary_cookie(
				ctx, cookie_domain=cookie_domain, success_cookie=success_cookie
			)
			all_cookies = {c["name"]: c["value"] for c in final_cookies}
		finally:
			# 本机 Cookie 读取也会驱动页面事件；风险优先于缺失凭据或读取错误。
			_raise_if_security_page(page, is_cdp=True)
		if primary_after is None:
			raise RuntimeError("登录态校验失败：最终读取的主 Cookie 不唯一，凭证不落盘")
		if not primary_after:
			raise RuntimeError(f"登录态校验失败：最终读取未拿到主 cookie（{success_cookie}），凭证不落盘")
		stoken = ""
		if platform == "zhipin":
			# 最终有效 jar 优先；仅同一 wt2 才可回退到本次从就绪页面采到的值。
			# 不回退早期 jar，不用 token/zp_token/bst 冒充 stoken。
			jar_stoken = _credential_string(all_cookies.get("__zp_stoken__"))
			stoken = jar_stoken or (page_stoken if primary_after == primary_before else "")
			if not stoken:
				raise IncompleteCDPSessionError()
			if not jar_stoken:
				# 只保存可用的真实 Cookie；页面令牌单独存 stoken，不伪造 Cookie。
				all_cookies.pop("__zp_stoken__", None)
		return {"cookies": all_cookies, "stoken": stoken, "user_agent": ua, **page_identity}
	except PlatformRiskError as error:
		if "login_diagnostic" not in error.details:
			error.details["login_diagnostic"] = login_diagnostic(page, stage=stage)
		raise
	finally:
		with suppress(Exception):
			identity_capture.close()
		if created_page:
			with suppress(Exception):
				page.close()
		with suppress(Exception):
			pw.stop()


def _capture_identity_from_probe_page(ctx: Any, home_url: str, *, existing: Any = None) -> dict[str, str]:
	"""Load a throwaway tab in the same context and harvest page identity headers.

	The page's own bootstrap XHRs are the only reliable source for ``token`` and
	``zp_token``; the CLI cannot recompute them. Returns an empty mapping on any
	failure so a login never fails because identity capture did.

	风控例外：首页被重定向到安全验证 / 访问受限页时必须上抛（硬边界），
	身份头采集失败本身仍不阻断登录（Issue #2093）。
	"""
	from boss_agent_cli.api.client import PlatformRiskError

	probe = None
	capture = None
	try:
		probe = ctx.new_page()
		if probe is existing:
			# 绝不把用户的页签当临时页签关闭：先摘掉引用，finally 只关 probe 非空的对象
			# （Issue #2302）。
			probe = None
			return {}
		capture = PageIdentityCapture(probe)
		# 首页常年在 domcontentloaded 上超时；commit 已足够，随后靠 wait_for_identity 驱动事件循环。
		probe.goto(home_url, wait_until="commit", timeout=_NAV_TIMEOUT_MS)
		# 首页可能直接落到安全验证 / 访问受限页：身份头可以采不到，风控信号不能吞。
		_raise_if_security_page(probe, is_cdp=True)
		identity = capture.wait_for_identity(_PAGE_IDENTITY_WAIT_MS)
		# wait_for_identity 驱动事件循环期间页面可能才被重定向到风险页。
		_raise_if_security_page(probe, is_cdp=True)
		return identity
	except PlatformRiskError:
		raise
	except Exception as exc:
		# 导航 / 采集异常也可能由风险页重定向引起：吞掉之前先复查一次。
		if probe is not None:
			try:
				_raise_if_security_page(probe, is_cdp=True)
			except PlatformRiskError:
				raise
			except Exception:
				pass
		_logger.info("未能采集页面身份头（token/zp_token）：%s", strip_control(redact_sensitive_text(str(exc))))
		return {}
	finally:
		if capture is not None:
			with suppress(Exception):
				capture.close()
		if probe is not None:
			with suppress(Exception):
				probe.close()


MAX_KEEP_OPEN_SECONDS = 600


def _hold_browser_open_on_risk(seconds: int) -> None:
	"""命中风控后、关闭浏览器前保留窗口，供本人查看提示（Issue #863）。

	只保留窗口：不导航、不重试、不解锁；非交互终端不等待，避免 Agent 或 CI
	在没有人查看的情况下挂住。
	"""
	if seconds <= 0:
		return
	stream = sys.stderr
	isatty = getattr(stream, "isatty", None)
	if not (callable(isatty) and isatty()):
		print(f"[boss] 非交互终端：--keep-open-on-risk 不生效（{seconds}s）。", file=stream)
		return
	print(
		f"[boss] 命中平台风控或安全页，浏览器窗口保留 {seconds} 秒供你查看；本次不会继续自动访问。",
		file=stream,
	)
	try:
		time.sleep(seconds)
	except KeyboardInterrupt:
		# Ctrl+C 只结束等待，保留原始风控错误，不改变流程结论。
		pass


def _wrap_launch_failure(exc: Exception) -> BrowserStartupError | None:
	"""把浏览器启动失败包装成 BrowserStartupError；内核缺失等保持原语义。"""
	if (
		isinstance(exc, (BrowserStartupError, ProxyConfigurationError))
		or is_request_stop(exc)
		or is_browser_kernel_missing(str(exc))
	):
		return None
	return BrowserStartupError(exc)


def login_via_browser(
	*, timeout: int = 120, platform: str = "zhipin", keep_open_on_risk: int = 0
) -> dict[str, Any]:
	"""
	使用 patchright（Playwright 兼容 fork）打开登录页。
	双重检测登录成功：监听 API 响应 + 轮询 wt2 cookie。

	``keep_open_on_risk``：命中平台风控 / 安全页时，关闭自建浏览器前保留窗口的
	秒数（Issue #863）。只保留窗口供本人查看，不导航、不重试、不解锁。
	"""
	if (
		isinstance(keep_open_on_risk, bool)
		or not isinstance(keep_open_on_risk, int)
		or not 0 <= keep_open_on_risk <= MAX_KEEP_OPEN_SECONDS
	):
		raise ValueError(f"keep_open_on_risk 必须是 0–{MAX_KEEP_OPEN_SECONDS} 之间的整数秒")
	config = _get_platform_config(platform)
	from boss_agent_cli.api.client import AccountRiskError, PlatformRiskError
	from boss_agent_cli.api.zhipin_errors import platform_risk_page_response, raise_platform_risk_response
	login_page_url = config["login_page_url"]
	home_url = config["home_url"]
	cookie_domain = config["cookie_domain"]
	success_cookie = config["success_cookie"]
	with sync_playwright() as p:
		try:
			browser = p.chromium.launch(
				headless=False,
				proxy=resolve_proxy(),
				args=list(WEBRTC_LEAK_GUARD_ARGS),
			)
		except Exception as exc:
			wrapped = _wrap_launch_failure(exc)
			if wrapped is not None:
				raise wrapped from exc
			raise
		stage = "open_login"
		page: Any = None
		try:
			context = browser.new_context(
				viewport={"width": 1280, "height": 800},
				locale="zh-CN",
				timezone_id="Asia/Shanghai",
			)
			page = context.new_page()

			try:
				page.goto(login_page_url, wait_until="domcontentloaded", timeout=_NAV_TIMEOUT_MS)
			except Exception:
				_raise_if_security_page(page)
				raise
			_raise_if_security_page(page)
			print("已打开 BOSS 直聘登录页。", file=sys.stderr)
			print(f"请扫码或手机号登录（超时 {timeout} 秒）...", file=sys.stderr)

			# 双重检测：API 响应 或 wt2 cookie 出现，任一触发即认为登录成功
			login_detected = False
			response_risk: PlatformRiskError | None = None

			def _on_response(response: Any) -> None:
				nonlocal login_detected, response_risk
				if response_risk is not None:
					return
				url = response.url
				if not isinstance(url, str) or not is_secure_zhipin_url(url):
					return
				try:
					body = ""
					if "/wapi/" in url:
						try:
							payload = response.json()
						except Exception:
							payload = None
						if isinstance(payload, dict):
							raise_platform_risk_response(payload)
						elif payload is None:
							try:
								body = response.text()
							except Exception:
								pass
					headers = getattr(response, "headers", {})
					content_type = headers.get("content-type", "") if isinstance(headers, dict) else ""
					page_risk = platform_risk_page_response(url=url, content_type=content_type, body=body if isinstance(body, str) else "")
					if page_risk is not None:
						raise_platform_risk_response(page_risk)
					if response.status == 403:
						raise AccountRiskError("浏览器登录遇到平台访问限制，已停止", details={"platform_code": None})
				except PlatformRiskError as exc:
					exc.details["login_diagnostic"] = login_diagnostic(page, stage=stage, response=response)
					response_risk = exc
					return
				if (
					url.startswith("https://www.zhipin.com/wapi/zppassport/qrcode/loginConfirm")
					or url.startswith("https://www.zhipin.com/wapi/zppassport/qrcode/dispatcher")
					or url.startswith("https://www.zhipin.com/wapi/zppassport/login/phoneV2")
				):
					login_detected = True

			page.on("response", _on_response)

			stage = "wait_for_scan"
			deadline = time.time() + timeout
			while time.time() < deadline and not login_detected:
				if response_risk is not None:
					raise response_risk
				_raise_if_security_page(page)
				# 也通过 cookie 检测（覆盖 API 匹配不上的情况）。与 CDP 路径同口径
				# （Issue #2095）：cookies() 异常立即传播，浏览器已关闭时不能空转到
				# 超时、误报「扫码登录超时」。
				cookies_list = context.cookies()
				if any(
					c["name"] == success_cookie and _is_cookie_domain(c.get("domain", ""), cookie_domain)
					for c in cookies_list
				):
					login_detected = True
					break
				time.sleep(1)

			if response_risk is not None:
				raise response_risk
			if not login_detected:
				raise TimeoutError(f"扫码登录超时（{timeout}秒）")

			_raise_if_security_page(page)
			print("[boss] 已识别到扫码确认，正在校验并保存凭证…", file=sys.stderr)
			stage = "post_scan_wait"
			time.sleep(_POST_LOGIN_WAIT)
			if response_risk is not None:
				raise response_risk
			_raise_if_security_page(page)

			# UA 在已加载的登录页上记录（此时 evaluate 安全）；之后再预热首页
			stage = "read_user_agent"
			user_agent = _safe_user_agent(page)

			# UA 采集会让页面继续处理排队中的响应，监听器可能刚刚锁存安全页风险；
			# 命中风控后不能再自动发出首页导航（Issue #863）。
			if response_risk is not None:
				raise response_risk
			_raise_if_security_page(page)

			# 跳转主站提取完整 cookies 和 stoken
			stage = "warm_home"
			home_loaded = _warm_home_for_runtime(page, home_url, stage="登录后回到首页")
			if response_risk is not None:
				raise response_risk

			stage = "read_credentials"
			cookies_list = context.cookies()
			cookies = {
				c["name"]: c["value"] for c in cookies_list if _is_cookie_domain(c.get("domain", ""), cookie_domain)
			}
			# 与 CDP 路径同口径（Issue #1454）：响应 URL 命中登录接口只说明流程走到了
			# 确认页，不保证主 cookie 已写入。最终读取拿不到 success_cookie 时直接失败，
			# 否则空凭证会被保存并在 CLI 里报「登录成功（扫码登录）」。
			if not cookies.get(success_cookie):
				raise RuntimeError(f"登录态校验失败：最终读取未拿到主 cookie（{success_cookie}），凭证不落盘")
			if platform == "zhipin":
				# 首页成功加载才对其 evaluate 提取 stoken；否则回退到 cookie jar，
				# 避免页面卡在导航中导致 page.evaluate 永久挂起。提取本身也是
				# evaluate：失败时按 refresh_stoken 口径回退 cookie jar（Issue #2304）。
				stoken = (_extract_stoken(page, origin=HOME_URL.rstrip("/")) if home_loaded else "") or cookies.get("__zp_stoken__", "")
			else:
				stoken = ""
			# stoken 提取的 evaluate 会让页面继续处理排队响应，监听器可能刚刚锁存
			# 风控响应或页面已被重定向到安全验证页：返回成功凭证前必须复查
			# （与 UA 采集同一规则，Issue #2301）。
			if response_risk is not None:
				raise response_risk
			_raise_if_security_page(page)
			# 与主 cookie 校验及 CDP 路径同口径：最终未取得可用 stoken 时直接失败，
			# 避免空 stoken 被保存并覆盖调用方已有的有效登录态。
			if platform == "zhipin" and not _credential_string(stoken):
				raise RuntimeError("登录态校验失败：最终读取未取得可用的 stoken（__zp_stoken__），凭证不落盘")

		except PlatformRiskError as error:
			if "login_diagnostic" not in error.details:
				error.details["login_diagnostic"] = login_diagnostic(page, stage=stage)
			_hold_browser_open_on_risk(keep_open_on_risk)
			raise
		finally:
			with suppress(Exception):
				browser.close()

	return {
		"cookies": cookies,
		"stoken": stoken,
		"user_agent": user_agent,
	}


def refresh_stoken_via_cdp(
	cdp_url: str | None = None,
	*,
	policy: BrowserSourcePolicy | None = None,
	expected_wt2: str | None = None,
) -> str:
	"""通过既有 CDP Chrome 刷新 stoken；安全页停止，不以 cookie 存在当作验证解除。

	``policy`` 来自 force_refresh 的来源意图：禁止新建 context 的来源在 CDP 里
	没有可复用 context 时必须 fail-closed，不能建匿名会话再写回 stoken（Issue #3145）。

	``expected_wt2`` 用于账号一致性校验：只复用 ``wt2`` 唯一且等于本地凭据的
	context，找不到就拒绝，绝不回退到第一个 context 或新建匿名 context。
	"""
	def reject(detail: str) -> NoReturn:
		if policy is not None and policy.fail_closed:
			raise BrowserSourceUnavailable(policy, attempted=(CHANNEL_CDP,), detail=detail)
		raise RuntimeError(detail)

	if expected_wt2 is not None and (
		not isinstance(expected_wt2, str) or not expected_wt2.strip()
	):
		reject("CDP 刷新 stoken 需要有效的期望账号 wt2")
	ws_url = probe_cdp(cdp_url)
	if not ws_url:
		raise ConnectionError("CDP 不可用")

	pw = sync_playwright().start()
	page = None
	try:
		browser = pw.chromium.connect_over_cdp(ws_url)
		contexts = browser.contexts
		for existing_context in contexts:
			for existing_page in existing_context.pages:
				_raise_if_security_page(existing_page, is_cdp=True)
		ctx: BrowserContext | None = None
		if expected_wt2 is not None:
			matching_contexts: list[BrowserContext] = []
			invalid_context_seen = False
			for existing_context in contexts:
				_cookies, value = _unique_primary_cookie(
					existing_context, cookie_domain="zhipin.com", success_cookie="wt2"
				)
				if value is None:
					invalid_context_seen = True
				elif value == expected_wt2:
					matching_contexts.append(existing_context)
			if invalid_context_seen or len(matching_contexts) != 1:
				reject("CDP 未找到唯一且与本地凭据一致的 context，拒绝刷新 stoken")
			ctx = matching_contexts[0]
		else:
			if policy is not None and not contexts and not policy.may_create_context:
				raise BrowserSourceUnavailable(
					policy,
					attempted=(CHANNEL_CDP,),
					detail="CDP 无可复用 context，该来源不会新建匿名会话刷新 stoken",
				)
			ctx = contexts[0] if contexts else browser.new_context()
		assert ctx is not None
		page = ctx.new_page()
		home_loaded = _warm_home_for_runtime(page, HOME_URL, stage="刷新 stoken", is_cdp=True)
		time.sleep(_STOKEN_GENERATION_WAIT)
		_raise_if_security_page(page, is_cdp=True)
		stoken = _extract_stoken(page, origin=HOME_URL.rstrip("/")) if home_loaded else ""
		if not stoken:
			for cookie in ctx.cookies():
				if cookie.get("name") == "__zp_stoken__" and _is_cookie_domain(
					str(cookie.get("domain", "")), "zhipin.com"
				):
					stoken = cookie.get("value", "")
					break
		if expected_wt2 is not None:
			_cookies, refreshed_wt2 = _unique_primary_cookie(
				ctx, cookie_domain="zhipin.com", success_cookie="wt2"
			)
			if refreshed_wt2 != expected_wt2:
				reject("CDP 刷新期间 context 登录账号发生变化，拒绝保存 stoken")
	finally:
		if page is not None:
			with suppress(Exception):
				page.close()
		with suppress(Exception):
			pw.stop()

	if not stoken:
		raise RuntimeError("CDP 刷新 stoken 失败：页面未生成 stoken")
	return stoken


def _jar_stoken(context: Any) -> str:
	"""读取 context cookie jar 里的 ``__zp_stoken__``；不存在或值不是字符串时返回空串。"""
	for cookie in context.cookies():
		if cookie.get("name") != "__zp_stoken__":
			continue
		if not _is_cookie_domain(str(cookie.get("domain", "")), "zhipin.com"):
			continue
		value = cookie.get("value")
		return value if isinstance(value, str) else ""
	return ""


def refresh_stoken(cookies: dict[str, Any], user_agent: str) -> str:
	"""通过 headless patchright 刷新 stoken（兜底方案）。"""
	previous = cookies.get("__zp_stoken__")
	previous_stoken = previous if isinstance(previous, str) else ""
	with sync_playwright() as p:
		try:
			browser = p.chromium.launch(
				headless=True,
				proxy=resolve_proxy(),
				args=list(WEBRTC_LEAK_GUARD_ARGS),
			)
		except Exception as exc:
			wrapped = _wrap_launch_failure(exc)
			if wrapped is not None:
				raise wrapped from exc
			raise
		context = browser.new_context(user_agent=user_agent)
		context.add_cookies(
			[
				{"name": name, "value": value, "domain": ".zhipin.com", "path": "/", "secure": True}
				for name, value in cookies.items()
			]
		)
		page = context.new_page()
		try:
			home_loaded = _warm_home_for_runtime(page, HOME_URL, stage="刷新 stoken")
			stoken = _extract_stoken(page, origin=HOME_URL.rstrip("/")) if home_loaded else ""
			if not stoken:
				candidate = _jar_stoken(context)
				# 注入的旧 cookies 里本就有 __zp_stoken__：兜底读回同一个值说明页面
				# 从未生成新令牌，不能当刷新结果返回（Issue #2091）。
				if candidate and candidate != previous_stoken:
					stoken = candidate
		finally:
			with suppress(Exception):
				browser.close()

	if not stoken:
		# 与 CDP 路径同口径：首页迟迟不产出 stoken 是刷新失败，不能把空串当
		# 成功返回、让调用方覆盖掉本地旧 stoken（Issue #1305）。
		raise RuntimeError("headless 刷新 stoken 失败：页面未生成 stoken")
	return stoken


def _extract_stoken(page: Any, *, origin: str | None = None) -> str:
	args = (origin,) if origin is not None else ()
	try:
		stoken = page.evaluate("""
			(expectedOrigin) => {
				if (expectedOrigin && location.origin !== expectedOrigin) return '';
				const match = document.cookie.match(/__zp_stoken__=([^;]+)/);
				return match ? match[1] : '';
			}
		""", *args)
		if not stoken:
			stoken = page.evaluate(
				"(expectedOrigin) => expectedOrigin && location.origin !== expectedOrigin ? '' : window.__zp_stoken__ || ''",
				*args,
			)
		return cast("str", stoken)
	except Exception:
		return ""
