"""Browser-based platform client for user-triggered browser flows.

Requests use the selected browser's existing session. Business operation metadata
controls replay, and platform risk stops the workflow instead of switching channels.
Fetch, response-body and renderer evaluation have bounded deadlines.

Supports two modes:
  1. CDP mode: connects to user's existing Chrome via DevTools Protocol
  2. Patchright mode (fallback): launches a headless Chromium instance
"""

import base64
import json
import sqlite3
import stat
import sys
import threading
import time
import urllib.request
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urljoin, urlsplit
from types import TracebackType
from typing import Any, Callable, Iterator, Mapping
from patchright.sync_api import sync_playwright

from boss_agent_cli.config import DEFAULT_REQUEST_DELAY
from boss_agent_cli.api import endpoints
from boss_agent_cli.api.browser_source import (
	CHANNEL_CDP,
	CHANNEL_HEADLESS,
	BrowserSourcePolicy,
	BrowserSourceUnavailable,
	resolve_policy,
)
from boss_agent_cli.api.proxy import WEBRTC_LEAK_GUARD_ARGS, ProxyConfigurationError, resolve_proxy
from boss_agent_cli.api.browser_urls import (
	DEFAULT_CDP_URL,
	is_secure_zhipin_url,
	is_valid_cdp_http_url,
	is_valid_cdp_ws_url,
	safe_cdp_endpoint,
)
from boss_agent_cli.api.endpoints_loader import EndpointSpec, endpoint_for_request
from boss_agent_cli.api.httpx_helpers import new_trace_id
from boss_agent_cli.api.throttle import RequestThrottle
from boss_agent_cli.api.request_budget import (
	RequestBudget,
	check_request_control,
	is_request_stop,
	retry_after_seconds,
)
from boss_agent_cli.api.zhipin_errors import platform_risk_page_response, raise_platform_risk_response
from boss_agent_cli.output import redact_sensitive_text
from boss_agent_cli.services.browser_runtime import BrowserStartupError, is_browser_kernel_missing
from boss_agent_cli.services.json_files import path_mode
from boss_agent_cli.services.text_files import strip_control

HOME_URL = "https://www.zhipin.com/"

_TARGET_LEASE_LOCK = threading.Lock()
_TARGET_LEASES: dict[tuple[int, str], object] = {}


class _TargetLease:
	"""进程内 target lease，覆盖 CDP 请求与 detach 的完整生命周期。"""

	def __init__(self, key: tuple[int, str], owner: object) -> None:
		self._key = key
		self._owner = owner
		self._released = False

	@classmethod
	def acquire(cls, cdp: Any, browser: Any) -> "_TargetLease":
		try:
			result = cdp.send("Target.getTargetInfo")
		except Exception as exc:
			raise RequestNotSentError(f"browser target identity unavailable before dispatch: {exc}") from exc
		info = result.get("targetInfo") if isinstance(result, dict) else None
		target_id = info.get("targetId") if isinstance(info, dict) else None
		if not isinstance(target_id, str) or not target_id.strip():
			raise RequestNotSentError("browser target identity unavailable before dispatch")
		key = (id(browser), target_id)
		owner = object()
		with _TARGET_LEASE_LOCK:
			if key in _TARGET_LEASES:
				raise RequestNotSentError("browser target is already handling a protected request")
			_TARGET_LEASES[key] = owner
		return cls(key, owner)

	def release(self) -> None:
		if self._released:
			return
		with _TARGET_LEASE_LOCK:
			if _TARGET_LEASES.get(self._key) is self._owner:
				del _TARGET_LEASES[self._key]
		self._released = True


@contextmanager
def _leased_cdp_session(cdp: Any, browser: Any) -> Iterator[_TargetLease]:
	try:
		lease = _TargetLease.acquire(cdp, browser)
	except Exception:
		try:
			cdp.detach()
		except Exception:
			pass
		raise
	try:
		yield lease
	finally:
		try:
			cdp.detach()
		finally:
			lease.release()

# is_secure_zhipin_url 来自 api.browser_urls 的精确 hostname + HTTPS 校验（单一实现，避免多处漂移）。


def _unsafe_initial_request_url(url: object) -> bool:
	"""Return whether an absolute request target is unsafe before browser fetch.

	Relative URLs are resolved by the already-validated BOSS page and remain useful
	for internal callers. Any absolute or scheme-relative target must pass the same
	HTTPS, host, userinfo and port checks used for final response URLs.
	"""
	if not isinstance(url, str):
		return True
	# Chromium trims surrounding ASCII whitespace and strips C0 controls while
	# parsing fetch URLs. Reject those inputs instead of validating a different
	# string than the browser will actually request.
	if not url or url != url.strip() or any(ord(char) < 0x20 or ord(char) == 0x7F for char in url):
		return True
	# WHATWG URL parsing treats leading backslashes and ``///host`` like a
	# network-path reference. Python's urlsplit classifies those as relative,
	# so reject them before Chromium can reinterpret the target cross-origin.
	if url.startswith(("//", "/\\", "\\")):
		return True
	try:
		parsed = urlsplit(url)
	except (TypeError, ValueError):
		return True
	if not parsed.scheme and not parsed.netloc:
		return False
	return not is_secure_zhipin_url(url)


def _find_reusable_zhipin_page(context: Any) -> Any | None:
	"""在用户 context 已打开的页面里找第一个 zhipin 页复用，找不到返回 None。"""
	for page in getattr(context, "pages", None) or []:
		if is_secure_zhipin_url(getattr(page, "url", "")):
			return page
	return None


# 重定向响应码（RFC 9110）：命中即在下一跳发出前校验原始 Location（Issue #3832）。
_REDIRECT_STATUS_CODES = frozenset({300, 301, 302, 303, 307, 308})
# 解析后 netloc 只允许 ASCII host/端口/IPv6 括号字符：任何 userinfo（含空 ``@``）、
# 反斜杠与非 ASCII 字节在结构层直接拒绝，不依赖单一解析器的容错行为。
_NETLOC_ALLOWED_CHARS = frozenset(
	"abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789.-[]:"
)


def _reject_raw_redirect_location(raw: str) -> bool:
	"""原始 Location 的结构预检：返回 True 表示按不确定一律拒绝。

	CPython urlsplit 与 Chromium WHATWG 对这些输入的归并不一致（剥除 ``\\t\\r\\n``、
	合并多前导斜杠、IDN 映射等），守卫必须基于原始字节流得出一致结论，而不是
	信任任何一侧解析器的宽容度。控制符、DEL/C1、前后空白、反斜杠与非 ASCII
	都在此拒绝；原始 Location 不进入返回值、日志或错误详情。
	"""
	if not raw:
		return True
	for char in raw:
		code = ord(char)
		if code <= 0x20 or code == 0x7F or 0x80 <= code <= 0x9F:
			return True
		if char == "\\" or not char.isascii():
			return True
	return False


def _netloc_is_ascii_safe(netloc: str) -> bool:
	"""netloc 只允许 ASCII host/端口/括号字符；userinfo ``@`` 与反斜杠一律拒绝。"""
	return all(char in _NETLOC_ALLOWED_CHARS for char in netloc)


def _chain_match_key(url: str) -> str:
	"""链路跟踪用的归一 key：小写、剥主机尾点、丢默认端口。

	同一目标在重定向链的不同跳里可能有不同字符串表示（尾点、大小写、显式
	``:443``）；CDP 事件里的 request.url 与守卫解析出的 Location 目标必须按
	同一口径比较，否则合法的安全跳会因表示差异被误判为无关请求。
	"""
	try:
		parsed = urlsplit(url)
		host = (parsed.hostname or "").lower().rstrip(".")
		port = parsed.port
	except ValueError:
		return url.lower()
	if not host:
		return url.lower()
	netloc = f"[{host}]" if ":" in host else host
	if port is not None and port != 443:
		netloc = f"{netloc}:{port}"
	scheme = (parsed.scheme or "https").lower()
	return f"{scheme}://{netloc}{parsed.path or '/'}"


def _normalized_secure_target(candidate: str) -> str | None:
	"""安全目标归一化：scheme/host 小写、剥尾点、丢默认端口，返回 None 表示拒绝。

	返回归一化形式有两个作用：链路跟踪集合按同一 key 匹配后续跳（事件里的
	请求 URL 是 Chromium 归一后的形式），以及让显式 ``:443`` 与缺省端口等价。
	显式空端口（``host:``）虽被 WHATWG 归一为默认端口，仍按异常写法拒绝。
	"""
	parsed = urlsplit(candidate)
	try:
		port = parsed.port
	except ValueError:
		# 畸形端口（非数字 / 越界）：urlsplit 抛错，一律拒绝。
		return None
	# 显式空端口（``host:``）：urlsplit 解析为 None，与缺省端口同形；按异常
	# 写法拒绝，避免把「写了冒号」的目标当成普通默认端口放行。
	if urlsplit(candidate).netloc.endswith(":"):
		return None
	host = (parsed.hostname or "").lower()
	if not host:
		return None
	host = host.rstrip(".")
	if not host:
		return None
	if ":" in host and not (host.startswith("[") and host.endswith("]")):
		# 裸 IPv6 不带括号不是合法 host 写法。
		return None
	if port is not None and port != 443:
		return None
	if parsed.username is not None or parsed.password is not None:
		return None
	netloc = f"[{host}]" if ":" in host else host
	if port is not None and port != 443:
		netloc = f"{netloc}:{port}"
	normalized = f"https://{netloc}{parsed.path or '/'}"
	if parsed.query:
		normalized += f"?{parsed.query}"
	if parsed.fragment:
		normalized += f"#{parsed.fragment}"
	return normalized


def _resolve_redirect_target(request_url: str, raw_location: str) -> str | None:
	"""按 WHATWG 语义解析原始 Location，仅在可证明安全时返回归一目标。

	``urljoin('https://www.zhipin.com/a', '///evil.com')`` 在 Python 下解析为同域
	路径，而 Chromium 会把多前导斜杠归一成外域地址——多斜杠必须先按 WHATWG 口径
	合并再判定（Issue #3832 安全评审发现的高危绕过）。任何不确定都返回 None，
	由调用方拒绝下一跳；本函数不抛异常，原始 Location 不离开调用栈。
	"""
	if _reject_raw_redirect_location(raw_location):
		return None
	raw = raw_location
	first_segment = raw.split("/", 1)[0]
	if ":" in first_segment and not any(char in first_segment for char in "?#"):
		# 带 scheme 的绝对跳转：非 https 一律由 is_secure_zhipin_url 拒绝。
		candidate = raw
		# 显式空端口（``host:``）按异常写法拒绝，不参与默认端口归一。
		try:
			authority = candidate.split("://", 1)[1].split("/", 1)[0]
		except IndexError:
			return None
		if "@" in authority or authority.endswith(":"):
			return None
	elif raw.startswith("/"):
		slash_count = len(raw) - len(raw.lstrip("/"))
		if slash_count >= 2:
			# WHATWG 对特殊 scheme 把多个前导斜杠折叠为一个 authority 起始。
			candidate = "https://" + raw[slash_count:]
		else:
			base = urlsplit(request_url)
			if not base.scheme or not base.netloc:
				return None
			candidate = f"{base.scheme}://{base.netloc}{raw}"
	else:
		if not request_url:
			return None
		try:
			candidate = urljoin(request_url, raw)
		except (TypeError, ValueError):
			return None
	if not candidate:
		return None
	try:
		netloc = urlsplit(candidate).netloc
	except (TypeError, ValueError):
		return None
	if not netloc or not _netloc_is_ascii_safe(netloc):
		return None
	if not is_secure_zhipin_url(candidate):
		return None
	return _normalized_secure_target(candidate)


def _validated_redirect_location(request_url: Any, response_headers: Any) -> str | None:
	"""从 CDP 响应头解析原始 Location，仅在恰好一个且可证明安全时返回目标。

	多个 / 缺失 / 空 Location 一律判不安全（不能取第一个）；返回值只用于把归一
	后的安全目标加入链路跟踪集合，原始值不被保存。
	"""
	if not isinstance(response_headers, list):
		return None
	locations = [
		header.get("value")
		for header in response_headers
		if isinstance(header, dict) and str(header.get("name", "")).lower() == "location"
	]
	if len(locations) != 1 or not isinstance(locations[0], str):
		return None
	return _resolve_redirect_target(request_url if isinstance(request_url, str) else "", locations[0])


class _RedirectGuardState:
	"""单次守卫 evaluate 的逐跳校验状态；事件回调线程与主线程经锁共享。

	链路认领有三个独立信号：首跳 traceid 请求头（每请求唯一）、重定向链内不变
	的 networkId（CDP 实测），以及上一跳已验证安全的归一目标 URL。任一命中即
	认领；全部落空的页面请求按「无关请求」及时放行，纵深防御仍由页面脚本的
	Response.url 终检兜底。unsafe_redirect / interception_failed 只在内存中
	存活到本次 evaluate 结束，不进入持久化状态。
	"""

	def __init__(self, trace_id: str, initial_url: str) -> None:
		self._lock = threading.Lock()
		self._trace_id = trace_id
		self._chain_targets: set[str] = {_chain_match_key(initial_url)}
		self._chain_network_ids: set[str] = set()
		self._pending: set[str] = set()
		self._unsafe_redirect = False
		self._interception_failed = False

	def begin(self, request_id: str) -> None:
		with self._lock:
			self._pending.add(request_id)

	def discard_pending(self, request_id: str) -> None:
		with self._lock:
			self._pending.discard(request_id)

	def pending_snapshot(self) -> list[str]:
		with self._lock:
			return sorted(self._pending)

	def claim(self, request_url: Any, network_id: Any, headers: Any) -> bool:
		"""判断暂停请求是否属于本次受保护 fetch 链路，并登记链路信号。"""
		with self._lock:
			matched = isinstance(headers, dict) and any(
				str(name).lower() == "traceid" and value == self._trace_id
				for name, value in headers.items()
			)
			if not matched and isinstance(network_id, str) and network_id in self._chain_network_ids:
				matched = True
			if not matched and isinstance(request_url, str) and _chain_match_key(request_url) in self._chain_targets:
				matched = True
			if matched:
				if isinstance(network_id, str):
					self._chain_network_ids.add(network_id)
				if isinstance(request_url, str):
					self._chain_targets.add(_chain_match_key(request_url))
			return matched

	def extend_chain(self, target: str) -> None:
		with self._lock:
			self._chain_targets.add(_chain_match_key(target))

	def mark_unsafe(self) -> None:
		with self._lock:
			self._unsafe_redirect = True

	def mark_interception_failed(self) -> None:
		with self._lock:
			self._interception_failed = True

	def flags(self) -> tuple[bool, bool]:
		with self._lock:
			return self._unsafe_redirect, self._interception_failed


class BrowserNavigationError(RuntimeError):
	"""首页在有界重试后仍未进入 domcontentloaded。

	用户可见文案不转发 Playwright 的 ``Page.goto`` 调用日志。``details()`` 只保留
	公开 URL、次数、通道和原因的第一行，供信封诊断。
	"""

	code = "BROWSER_NAV_TIMEOUT"

	def __init__(
		self,
		url: str,
		*,
		attempts: int,
		timeout_ms: int,
		channel: str,
		cause: BaseException | None = None,
	) -> None:
		self.url = url
		self.attempts = attempts
		self.timeout_ms = timeout_ms
		self.channel = channel
		self.cause = cause
		super().__init__(
			f"浏览器首页导航超时：连续 {attempts} 次均未在 {timeout_ms}ms 内到达 domcontentloaded（{url}）"
		)

	def details(self) -> dict[str, Any]:
		cause_text = ""
		if self.cause is not None:
			cause_text = str(self.cause).splitlines()[0][:240]
		payload: dict[str, Any] = {
			"url": self.url,
			"attempts": self.attempts,
			"timeout_ms": self.timeout_ms,
			"channel": self.channel,
		}
		if cause_text:
			payload["cause"] = cause_text
		return payload


class ChatTabCdpUnreachable(RuntimeError):
	"""CDP HTTP 端点不可达，聊天页脚本尚未发送。

	与「动作已发出、结果未知」严格区分：此时回复 / 交换联系方式没有产生任何
	平台写入，可以安全重试，不能报 ACTION_UNCONFIRMED（Issue #1455）。
	"""


class RecruiterChatTabRequired(RuntimeError):
	"""招聘者操作（issue #217 修复路径）需要用户已打开 chat/index 页。

	不自动新开 tab：避免替用户改变官方页面状态或触发额外平台风险信号。
	友好做法是返回明确指引，让用户自己打开。
	"""

	def __init__(self) -> None:
		super().__init__(
			"recruiter chat tab not found in CDP Chrome — "
			"please open https://www.zhipin.com/web/chat/index in your "
			"Chrome (CDP-attached) and retry."
		)


# 超时常量
_CDP_PROBE_TIMEOUT = 3  # 显式 --cdp-url 的 CDP 探测 HTTP 超时（秒）
_CDP_AUTO_PROBE_TIMEOUT = 1  # 默认自动探测 localhost:9222 的超时（无调试端口时快速失败，省 ~2s）
_NAV_TIMEOUT_MS = 15000  # 页面导航超时（毫秒）
# 含首次。与 auth.browser._HOME_NAV_RETRIES 对齐：首页在自动化下偶发卡住，
# 跳 about:blank 重置卡死导航后再试一次（Discussion #250）。
_HOME_NAV_RETRIES = 2
# zhipin 首页常驻请求多、headless 下基本进不了 networkidle；domcontentloaded 后 JS
# 环境即可发 fetch，故宽限缩到 0.8s（实测每次都会耗满，缩短直接省 ~2s/搜索）。
_HEADLESS_NETWORKIDLE_GRACE_MS = 800
_REQUEST_TIMEOUT_MS = 20000
# zhipin 的主登录态 cookie：同一账号值稳定、不同账号不同，用于判定复用到的浏览器
# 属于哪个账号（与 auth/login 的「账号指纹」同源）。
_PRIMARY_COOKIE = "wt2"
_PRIMARY_COOKIE_DOMAIN = ".zhipin.com"


def _cookie_domain_matches(cookie_domain: str, expected: str) -> bool:
	"""cookie domain 是否落在 expected 上（忽略前导点与大小写）。"""
	left = (cookie_domain or "").lstrip(".").lower()
	right = (expected or "").lstrip(".").lower()
	if not left or not right:
		return False
	return left == right or left.endswith("." + right)
_EVALUATE_TIMEOUT_MS = 30000

# macOS / Linux / Windows Chrome user data 默认路径
_CHROME_USER_DATA_CANDIDATES = [
	Path.home() / "Library/Application Support/Google/Chrome",  # macOS
	Path.home() / ".config/google-chrome",  # Linux
	Path.home() / "AppData/Local/Google/Chrome/User Data",  # Windows
]


#: Runtime.evaluate(fetch) 的 JS 主体，request() 首次与只读恢复共用同一份。
_FETCH_SCRIPT = r"""
			async ({method, url, params, data, referer, timeoutMs, identity, traceId}) => {
				const controller = new AbortController();
				let timer;
				// fetch() 调用之前抛出的异常（URL / headers 构造失败）确定没有发出
				// 请求；catch 里回传该证据，写路径才能区分「未发出」与「结果未知」
				// （Issue #2380）。
				let started = false;
				const deadline = new Promise((_, reject) => {
					timer = setTimeout(() => {
						controller.abort();
						reject(new Error('browser request deadline exceeded'));
					}, timeoutMs);
				});
				try {
					return await Promise.race([deadline, (async () => {
					let fetchUrl = url;
					if (params && Object.keys(params).length > 0) {
						const sp = new URLSearchParams();
						for (const [k, v] of Object.entries(params)) {
							if (v !== null && v !== undefined) sp.append(k, String(v));
						}
						fetchUrl = url + '?' + sp.toString();
					}

					const options = {
						method: method,
						signal: controller.signal,
						credentials: 'include',
						headers: Object.assign({
							'Accept': 'application/json, text/plain, */*',
							'Referer': referer,
							'X-Requested-With': 'XMLHttpRequest',
							'traceid': traceId,
						}, identity || {}),
					};

					if (method === 'POST' && data) {
						options.headers['Content-Type'] = 'application/x-www-form-urlencoded';
						const formData = new URLSearchParams();
						for (const [k, v] of Object.entries(data)) {
							formData.append(k, String(v));
						}
						options.body = formData.toString();
					}

					started = true;
					const resp = await fetch(fetchUrl, options);
					// Validate the final URL before classifying HTTP status codes. A redirect
					// to an external origin must never turn its 403/429 into a BOSS risk or
					// rate-limit signal (the response may be attacker-controlled).
					let secureFinalUrl = false;
					try {
						const finalUrl = new URL(String(resp.url || ''));
						const rawHost = finalUrl.hostname.toLowerCase();
						const host = rawHost.replace(/\.$/, '');
						secureFinalUrl = finalUrl.protocol === 'https:'
							&& !finalUrl.username && !finalUrl.password
							&& (!finalUrl.port || finalUrl.port === '443')
							&& !rawHost.endsWith('..')
							&& (host === 'zhipin.com' || host.endsWith('.zhipin.com'));
					} catch (_) {
						secureFinalUrl = false;
					}
					if (!secureFinalUrl) {
						const body = await resp.text();
						const title = (body.match(/<title[^>]*>([\s\S]*?)<\/title>/i) || [])[1] || '';
						const contentType = resp.headers.get('Content-Type') || '';
						const isHtml = /html/i.test(contentType) || /^\s*(?:<!doctype html|<html)/i.test(body);
						return {code: -1, message: 'browser response ended at an unsafe URL', zpData: {},
							__cli_security_response__: {url: resp.url, content_type: isHtml ? 'text/html' : contentType,
								title, restricted: /访问受限|安全验证|安全校验|风险验证/.test(body)},
							__cli_unsafe_final_url__: true};
					}
					if (resp.status === 403) {
						controller.abort();
						return {code: 36, message: 'HTTP 403 forbidden; workflow stopped', zpData: {}, __cli_platform_code__: null,
							__cli_security_response__: {url: resp.url, content_type: resp.headers.get('Content-Type') || '', title: ''}};
					}
					if (resp.status === 429) {
						controller.abort();
						return {code: 9, message: 'HTTP 429 rate limited', zpData: {},
							__cli_rate_limit__: {retry_after: resp.headers.get('Retry-After') || ''}};
					}
					const body = await resp.text();
					try {
						const result = JSON.parse(body);
						// __cli_* 是页面脚本与 CLI 之间的传输标记，不是平台字段。
						// 平台响应可以带任意顶层键名：解析后先剔除同名键，防止
						// 平台（或被注入的响应）伪造「未发出 / 已中断 / 安全页」
						// 改变写请求的重试语义（Issue #2438）。CLI 自己的标记在
						// 剥除之后再注入。
						if (result && typeof result === 'object' && !Array.isArray(result)) {
							for (const key of Object.keys(result)) {
								if (key.startsWith('__cli_')) delete result[key];
							}
						}
						if (result && (result.code === 9 || result.code === '9')) {
							result.__cli_rate_limit__ = {retry_after: resp.headers.get('Retry-After') || ''};
						}
						return result;
					} catch (e) {
						const title = (body.match(/<title[^>]*>([\s\S]*?)<\/title>/i) || [])[1] || '';
						const restricted = /<h[1-3]\b[^>]*>\s*访问受限\s*<\/h[1-3]\s*>/i.test(body)
							&& /异常行为|违规访问|暂时被禁止访问/.test(body);
						const contentType = resp.headers.get('Content-Type') || '';
						const isHtml = /html/i.test(contentType) || /^\s*(?:<!doctype html|<html)/i.test(body);
						return {code: -1, message: 'browser response is not JSON', zpData: {},
							__cli_unparsed_response__: true,
							__cli_security_response__: {url: resp.url, content_type: isHtml ? 'text/html' : contentType, title, restricted}};
					}
					})()]);
				} catch (e) {
					return {code: -1, message: 'browser request interrupted', zpData: {},
						__cli_request_interrupted__: true, __cli_request_started__: started};
				} finally {
					clearTimeout(timer);
				}
			}
		"""

_CONTEXT_DESTROYED_MARKERS = (
	"execution context was destroyed",
	"execution context is not available",
	"cannot find context with specified id",
	"target closed",
	# patchright 的 TargetClosedError 文案是「Target page, context or browser has
	# been closed」，不含 "target closed"（Issue #2379）。用户关闭复用的页签后，
	# 读请求此前直接裸抛该异常，跳过既有的有界恢复。
	"has been closed",
	"target page, context or browser",
)


def _is_context_destroyed_error(exc: BaseException) -> bool:
	"""页面在 evaluate 期间发生导航/重载/关闭时 patchright 抛出的那一类错误。"""
	text = str(exc).lower()
	return any(marker in text for marker in _CONTEXT_DESTROYED_MARKERS)


class RequestNotSentError(RuntimeError):
	"""CDP 通道在写出 ``Runtime.evaluate`` 之前失败。

	会话建立与请求载荷序列化都发生在任何 CDP 消息发出之前，平台侧确定没有
	收到请求；与 httpx 通道的 ``_UNSENT_TRANSPORT_ERRORS`` 同口径，读 / 写都
	可以安全重试（Issue #2380）。
	"""


class RequestNotSentLocalError(RequestNotSentError):
	"""预派发阶段的本地状态错误：平台侧确定没有收到请求。

	预算租约、节流等待与请求前检查都在 ``Runtime.evaluate`` 写出之前执行；
	其中的 ``sqlite3.Error`` / ``OSError`` 是本地状态问题，不是网络故障。
	保留原始 cause 让命令层继续按 ``LOCAL_IO_ERROR`` 的恢复指引收口，同时
	维持「确定未发出」的重试语义（Issue #2437）。``RequestBudgetExceeded``
	本身带 ``request_sent=False`` 且经 ``is_request_stop`` 原样上抛，不走这里。
	"""


def _marked_unsent_local_cause(exc: RequestNotSentLocalError) -> BaseException | None:
	"""取回预派发原始本地异常并保留「请求未发出」证据；无 cause 时返回 None。

	Issue #2437 要求恢复指引沿用原始错误码（LOCAL_IO_ERROR 等），因此这里
	重抛的是 ``sqlite3.Error`` / ``OSError`` 本身；但裸异常不再携带派发前失败
	的事实，预约层会把确定未发出的写请求当成结果未知，永久保留 pending
	（Issue #3240）。``request_sent=False`` 与预算 / 时限异常是同一份证据，
	由 ``services.candidate_actions.exception_reports_request_unsent`` 消费。
	属性写入失败时原样返回，不能改变异常类型或反转安全方向。
	"""
	cause = exc.__cause__
	if cause is not None:
		try:
			cause.request_sent = False  # type: ignore[attr-defined]
		except Exception:
			pass
		return cause
	return None


class BrowserSession:
	"""Persistent browser session that makes API calls via bounded Chromium evaluation.

	Tries CDP connection to user's Chrome first; falls back to headless patchright.
	"""

	def __init__(
		self,
		cookies: dict[str, Any],
		user_agent: str,
		*,
		delay: tuple[float, float] = DEFAULT_REQUEST_DELAY,
		cdp_url: str | None = None,
		logger: Any = None,
		browser_source: str | None = None,
		request_budget: RequestBudget | None = None,
		request_check: Callable[[], None] | None = None,
		identity: Mapping[str, str] | None = None,
	) -> None:
		self._request_budget = request_budget
		self._request_check = request_check
		self._throttle = RequestThrottle(delay, check=self._check_request)
		# patchright 对象运行时创建；注解为 Any 让 mypy 对外部依赖放行
		self._pw: Any = None
		self._browser: Any = None
		self._context: Any = None
		self._page: Any = None
		self._cookies = cookies
		self._user_agent = user_agent
		self._identity = dict(identity or {})
		self._started = False
		self._cdp_url = cdp_url
		# 自动发现（DevToolsActivePort / /json/version）成功时记录实际端点，供裸 CDP 使用。
		self._connected_cdp_http_url: str | None = None
		self._is_cdp = False
		self._headless_owned = False
		self._own_context = False  # 是否由我们创建的 context（需要在 close 时清理）
		self._own_page = True  # 是否由我们新建的 page（复用用户已开页签时为 False，close 不关它）
		# 新建 CDP 页签的 goto 是否真正到达 domcontentloaded。复用页签/headless 路径
		# 页面已就绪（默认 True）；仅 _try_connect 新建页签 goto 超时才置 False，
		# request() 据此在 evaluate(fetch) 前做有界恢复，避免对仍在导航的页面挂起。
		self._page_ready = True
		self._home_nav_error: BrowserNavigationError | None = None
		self._logger = logger
		# 通道来源策略 —— 本类上**唯一**的来源/模式选择器。
		# 禁止再加第二个模式布尔：那正是 #404 与 #388 各插一个短路、
		# git 干净自动合并却留下两个互不感知开关的成因（见 browser_source 模块文档）。
		# 门禁 test_browser_session_has_exactly_one_source_selector 守住这一点。
		self._policy: BrowserSourcePolicy = resolve_policy(browser_source)

	def _check_request(self) -> None:
		budget = getattr(self, "_request_budget", None)
		if budget is not None:
			budget.check_risk()
		check = getattr(self, "_request_check", None)
		if check is not None:
			check()
		self._raise_if_security_page()

	def _send_fetch(self, payload: dict[str, Any], endpoint: EndpointSpec | None) -> dict[str, Any]:
		from contextlib import nullcontext

		budget = getattr(self, "_request_budget", None)
		# 预算窗口的进入（租约 / 节流等待 / SQLite 调度元数据）与请求前检查都
		# 发生在任何 Runtime.evaluate 写出之前。记录「已派发」边界，让外层
		# 只把真正的预派发失败报成「确定未发出」（Issue #2437）。
		dispatched = False
		try:
			window = (
				budget.attempt("browser-fetch", check=self._check_request, before_wait=self._throttle.wait)
				if budget is not None
				else nullcontext()
			)
			with window:
				if budget is None:
					self._throttle.wait()
				check_request_control(self._check_request)
				dispatched = True
				try:
					result = self._evaluate_fetch(payload)
				finally:
					self._throttle.mark()
				if not isinstance(result, dict):
					# JSON.parse 的顶层值可以是数组 / 字符串 / 数字 / null（Issue #2046）：
					# 调用方与风险分类都假定对象响应。容器漂移若原样下传，会在
					# response.get 处抛 AttributeError（命令层升级成 INTERNAL_ERROR），
					# 且响应上的风控字段不被分类。按端点语义归一：读请求可重试，写
					# 请求结果未知、不可重放。
					return self._unparsed_response(endpoint)
				unsafe_final_url = result.pop("__cli_unsafe_final_url__", False)
				limit = result.pop("__cli_rate_limit__", None)
				# 限流码来自 response_codes 单一真源：硬编码 9 会让 YAML 的调整只对
				# httpx 通道生效，两条通道对同一平台响应的分类就此分叉（Issue #2446）。
				rate_code = endpoints.CODE_RATE_LIMITED
				if result.get("code") in (rate_code, str(rate_code)):
					result["code"] = rate_code
				if budget is not None and (isinstance(limit, dict) or result.get("code") in (rate_code, str(rate_code))):
					budget.cooldown(
						max(
							10.0,
							retry_after_seconds(limit.get("retry_after") if isinstance(limit, dict) else None) or 0.0,
						)
					)
				# 写请求已派发，页面 fetch 命中 429 / code 9：服务端已收到请求，结果
				# 未知，不能给「等待后重试」语义——Agent 据错误码重放就是重复写入。
				# 与 httpx 通道 _request、聊天页 _page_rate_limit_failure 同口径：保留
				# 平台原始码，另用 __cli_error_code__ 承载结果未知。读请求（含写前只读
				# 预检）write_possible=False，不打标记，限流仍可重试。
				_write_possible = endpoint is None or endpoint.effect != "read"
				if _write_possible and result.get("code") in (rate_code, str(rate_code)):
					result["__cli_error_code__"] = "ACTION_UNCONFIRMED"
					_details = result.get("__cli_error_details__")
					_details = dict(_details) if isinstance(_details, dict) else {}
					_details.setdefault("outcome_unknown", True)
					_details.setdefault("replay_safe", False)
					_details.setdefault("platform_code", rate_code)
					result["__cli_error_details__"] = _details
				security = result.pop("__cli_security_response__", None)
				if isinstance(security, dict):
					page_risk = platform_risk_page_response(
						url=str(security.get("url") or ""),
						content_type=str(security.get("content_type") or ""),
						body="<title>访问受限</title>"
						if security.get("restricted") is True
						else f"<title>{security.get('title', '')}</title>",
					)
					if page_risk is not None:
						raise_platform_risk_response(page_risk, is_cdp=self._is_cdp)
				if unsafe_final_url:
					return self._interrupted_request_response(endpoint)
				if budget is not None:
					raise_platform_risk_response(result, is_cdp=self._is_cdp)
				started = result.pop("__cli_request_started__", True)
				if result.pop("__cli_request_interrupted__", False):
					# 只有明确回传 started=false 才算「确定未发出」；缺少证据（例如
					# Runtime.evaluate 自身超时）仍按结果未知收口（Issue #2380）。
					if started is False:
						return self._not_sent_response()
					return self._interrupted_request_response(endpoint)
				if result.pop("__cli_unparsed_response__", False):
					return self._unparsed_response(endpoint)
				return result
		except Exception as exc:
			if dispatched or isinstance(exc, RequestNotSentError) or is_request_stop(exc):
				raise
			from boss_agent_cli.api.client import PlatformRiskError

			if isinstance(exc, PlatformRiskError):
				raise
			if isinstance(exc, (sqlite3.Error, OSError)):
				raise RequestNotSentLocalError(
					f"browser request throttling failed before dispatch: {exc}"
				) from exc
			raise RequestNotSentError(f"browser request throttling failed before dispatch: {exc}") from exc

	def _navigate_home(self, *, channel: str | None = None) -> None:
		"""打开首页并确认 domcontentloaded。

		单次 ``goto`` 在 headless / 新建 CDP 页签上会把偶发的首页卡死直接变成
		``Page.goto`` 超时（Discussion #250）。这里与登录预热一致：失败后先确认
		不是安全页，再跳 ``about:blank`` 重置导航并重试，全部失败才抛
		``BrowserNavigationError``。重试留在同一次 browser-navigation 预算窗口里。
		"""
		from contextlib import nullcontext

		resolved_channel = channel or ("cdp" if self._is_cdp else "headless")
		budget = getattr(self, "_request_budget", None)
		window = (
			budget.attempt("browser-navigation", check=self._check_request) if budget is not None else nullcontext()
		)
		last_error: BaseException | None = None
		with window:
			check_request_control(self._check_request)
			for attempt in range(_HOME_NAV_RETRIES):
				try:
					self._page.goto(HOME_URL, wait_until="domcontentloaded", timeout=_NAV_TIMEOUT_MS)
					self._raise_if_security_page()
					self._home_nav_error = None
					return
				except Exception as error:
					if is_request_stop(error):
						raise
					# 超时后页面可能已经停在安全验证页；先抛风险，不要 about:blank 把验证页清掉。
					self._raise_if_security_page()
					last_error = error
					self._log(
						f"[boss] 首页导航未在预期时间完成（{resolved_channel}，"
						f"{attempt + 1}/{_HOME_NAV_RETRIES}）：{error}"
					)
					if attempt + 1 >= _HOME_NAV_RETRIES:
						break
					try:
						self._page.goto("about:blank", wait_until="domcontentloaded", timeout=_NAV_TIMEOUT_MS)
					except Exception as reset_error:
						if is_request_stop(reset_error):
							raise
						self._raise_if_security_page()
			if last_error is None:
				last_error = RuntimeError("homepage navigation failed")
			raise BrowserNavigationError(
				HOME_URL,
				attempts=_HOME_NAV_RETRIES,
				timeout_ms=_NAV_TIMEOUT_MS,
				channel=resolved_channel,
				cause=last_error,
			) from last_error

	def _log(self, message: str) -> None:
		"""Diagnostic channel logs: debug by default so TTY wizard stays clean."""
		message = redact_sensitive_text(strip_control(message))
		if self._logger is not None:
			debug = getattr(self._logger, "debug", None)
			if callable(debug):
				debug(message)
				return
			info = getattr(self._logger, "info", None)
			if callable(info):
				# Only when logger has no debug API — keep quiet if level is error default.
				info(message)
				return
		import os

		if os.environ.get("BOSS_BROWSER_VERBOSE", "").strip() in {"1", "true", "yes", "on"}:
			print("[browser] diagnostic emitted; configure a logger for details", file=sys.stderr)

	def _ensure_started(self) -> None:
		"""按 policy 声明的通道白名单依次尝试；耗尽即按 policy fail-closed。

		这是**唯一**的通道分发点。禁止在本方法里写 ``if self._policy.name == X``
		式的策略分支——顺序与准入全部来自 ``policy``，新增来源只加表里一行。
		门禁 ``test_dispatcher_has_no_policy_name_branch`` 守住这一点。
		"""
		if self._started:
			return

		policy = self._policy
		attempted: list[str] = []
		try:
			for channel in policy.channels:
				attempted.append(channel)
				if channel == CHANNEL_CDP:
					# 惰性起 driver：stored-cookie 这类不含 headless 的来源，
					# CDP 失败时不该白留一个 playwright driver 进程。
					self._ensure_playwright()
					if self._try_cdp():
						return
				elif channel == CHANNEL_HEADLESS:
					self._ensure_playwright()
					# _start_headless 成功即置 _started；本地启动失败抛
					# BrowserStartupError（内核缺失 / 风控 / 代理解析错误保持原异常），
					# 由命令层分类为不可重试错误。这一支只出现在 auto 的链尾；
					# 显式来源不允许此兜底。
					self._start_headless()
					return
				else:  # pragma: no cover - 由门禁 test_every_declared_channel_is_dispatchable 拦住
					raise ValueError(f"unknown channel {channel!r} in policy {policy.name!r}")
		except BaseException:
			# 修既有缺陷：_start_headless / sync_playwright().start() 抛错时
			# self._pw 已启动却永远不会 stop()，下次 request() 会再起一个 driver 进程。
			self._release_playwright()
			raise

		# ── 通道耗尽 ──
		# auto 到不了这里（headless 支要么 return 要么抛）。
		self._release_playwright()
		if not policy.fail_closed:  # pragma: no cover - 防御：非 auto 但没声明 failure_code
			raise RuntimeError(f"browser source {policy.name!r} exhausted without a failure_code")
		raise BrowserSourceUnavailable(policy, tuple(attempted))

	def _ensure_playwright(self) -> None:
		if self._pw is None:
			try:
				self._pw = sync_playwright().start()
			except Exception as exc:
				# 驱动启动失败同样是本地环境问题：内核缺失保留原有安装语义；
				# 代理配置非法 / 停止类异常原样上抛；其余确定性启动失败不能再
				# 落到 NETWORK_ERROR +「重试」让 Agent 无限重试。
				if (
					isinstance(exc, (BrowserStartupError, ProxyConfigurationError))
					or is_request_stop(exc)
					or is_browser_kernel_missing(str(exc))
				):
					raise
				raise BrowserStartupError(exc) from exc

	def _release_playwright(self) -> None:
		if self._pw is not None:
			try:
				self._pw.stop()
			except Exception:
				pass
			self._pw = None

	def _try_cdp(self) -> bool:
		"""Try connecting to user's Chrome via CDP.

		Attempts in order:
		  1. Explicit cdp_url if provided
		  2. Default http://localhost:9222 (+ auto WS fallback)   ← 仅当 policy.auto_probe_cdp
		  3. WebSocket URL from Chrome's DevToolsActivePort file   ← 同上

		``auto_probe_cdp=False`` 的来源只连用户显式给的 ``--cdp-url``，
		让「指定 CDP」名副其实；没给地址就直接失败，不静默连到别的浏览器。
		"""
		policy = self._policy
		# (url, 是否为用户显式指定) —— 显式与否决定能否新建 context 注入凭据
		urls_to_try: list[tuple[str, bool]] = []
		if self._cdp_url:
			urls_to_try.append((self._cdp_url, True))
		if policy.auto_probe_cdp:
			urls_to_try.append((DEFAULT_CDP_URL, False))

			# 从 DevToolsActivePort 文件读取 WebSocket URL
			ws_url = self._read_devtools_active_port(self._logger)
			if ws_url:
				urls_to_try.append((ws_url, False))

		for url, explicit in urls_to_try:
			if self._try_connect(url, explicit=explicit):
				return True
			# HTTP URL 连接失败时，尝试从 /json/version 获取 WS URL。
			# 仅对用户显式提供的 --cdp-url 用较长超时；默认 localhost:9222 自动探测
			# 用短超时快速失败（无调试端口时避免白等 ~2s）。
			# 用与 _try_connect 相同的校验器判断 HTTP 候选：is_valid_cdp_http_url
			# 经 urlsplit 大小写不敏感地接受 ``HTTP://``/``HTTPS://``，而
			# startswith("http") 会让大写 scheme 跳过 /json/version 回退；畸形 URL
			# 也由校验器吞掉，不会在 urlsplit 处抛 ValueError。
			if is_valid_cdp_http_url(url):
				probe_timeout = _CDP_PROBE_TIMEOUT if url == self._cdp_url else _CDP_AUTO_PROBE_TIMEOUT
				ws = self._fetch_ws_url(url, timeout=probe_timeout)
				if ws and self._try_connect(ws, explicit=explicit):
					return True
		return False

	def _reused_context_matches_stored_account(self) -> bool:
		"""探测到的浏览器是否属于本地保存的那个账号。

		``auto`` 会自动探测 ``localhost:9222``，而 9222 上监听的可能是任何一个
		Chromium：别的 Electron 应用、用户隔离出来的另一个 profile，甚至**同一个
		项目的另一个账号**。复用这种 context 意味着拿着招聘者会话去执行候选者的
		请求，平台侧看到的是账号与调用意图错位（实测会得到 code 37）。

		只在本地确实存有凭据时校验；``existing-browser`` 这类不读本地凭据的来源没有
		可比对象，保持原样复用。校验失败返回 False，让调用方落到下一个通道（用本地
		凭据自己起浏览器），而不是把别人的会话据为己有。
		"""
		if not self._policy.use_stored_credentials:
			return True
		if not self._cookies:
			return True
		primary = self._cookies.get(_PRIMARY_COOKIE)
		if not isinstance(primary, str) or not primary:
			self._log(
				"[boss] 本地凭据缺少有效的 wt2，无法确认复用浏览器的登录账号；"
				"拒绝复用其会话"
			)
			return False
		context_value = self._context_cookie_value(_PRIMARY_COOKIE)
		if context_value is None:
			# 无法读取身份时不能把未知状态当成“未登录”，否则会把另一个
			# 账号的已登录 context 当作可安全复用。调用方会关闭 CDP 连接；
			# auto 随后按策略降级到 headless。
			self._log(
				"[boss] 无法确认复用浏览器的登录账号，拒绝复用其会话；"
				"改用本地凭据自建浏览器"
			)
			return False
		if not context_value:
			# 该 context 未登录：没有可冲突的账号身份，保持既有复用行为。
			return True
		if context_value == primary:
			return True
		self._log(
			"[boss] 探测到的浏览器登录的是另一个账号，拒绝复用其会话；"
			"改用本地凭据自建浏览器"
		)
		return False

	def _context_cookie_value(self, name: str) -> str | None:
		"""读取当前 context 中某个 cookie 的值；无 cookie 返回空串，读取失败返回 None。"""
		try:
			target = _PRIMARY_COOKIE_DOMAIN
			cookies = self._context.cookies()
			if not isinstance(cookies, (list, tuple)):
				return None
			values: set[str] = set()
			for cookie in cookies:
				if not isinstance(cookie, dict):
					return None
				if cookie.get("name") != name:
					continue
				domain = cookie.get("domain")
				if not isinstance(domain, str) or not domain:
					return None
				if not _cookie_domain_matches(domain, target):
					continue
				value = cookie.get("value")
				if not isinstance(value, str) or not value:
					return None
				values.add(value)
			if len(values) > 1:
				return None
			if values:
				return next(iter(values))
		except Exception as exc:  # pragma: no cover - 取决于实时 CDP 状态
			self._log(f"[boss] 读取复用 context 的 cookie 失败：{type(exc).__name__}")
			return None
		return ""

	def _try_connect(self, url: str, *, explicit: bool = True) -> bool:
		"""Attempt a single CDP connection, reusing user's existing context.

		Reuses the first existing browser context to preserve the user's
		login state and avoid creating extra browser state. Only creates a
		new context when none exists.
		"""
		if not (is_valid_cdp_http_url(url) or is_valid_cdp_ws_url(url)):
			return False
		self._headless_owned = False
		# 每次连接尝试都重置就绪标志：复用页签分支不碰 _page_ready，若上一次尝试
		# 在新建页签 goto 超时留下 False，会污染本次复用的健康页签（review Finding）。
		self._page_ready = True
		self._home_nav_error = None
		try:
			self._browser = self._pw.chromium.connect_over_cdp(url)
			self._connected_cdp_http_url = _cdp_http_endpoint(url)
			contexts = self._browser.contexts

			if contexts:
				# 复用用户现有 context（保留登录态，避免额外浏览器状态）
				self._context = contexts[0]
				self._own_context = False  # 非我们创建，close 时不关闭
				if not self._reused_context_matches_stored_account():
					self._close_browser_quietly()
					return False
				# 优先复用用户已打开的 zhipin 页签：避免每次高风险 op 都新开空白页 +
				# 导航到 BOSS 首页（issue #334：用户观感是"反复自动新开/刷新页面"），
				# 同时降低自动化足迹。请求只需 page 处于 zhipin 同源即可携带 cookie。
				reused = _find_reusable_zhipin_page(self._context)
			elif not self._policy.may_create_context or not explicit:
				# fail-closed：不在用户浏览器里新建 context 注入本地 Cookie。
				# Issue #387 把「把 Cookie 复制到另一个 Profile」列为反面方案
				# （凭据暴露 + 会话竞争）。`explicit` 守卫另挡一种情况：自动探测到的
				# 端点可能是任何在 9222 上监听的 Chromium（其他 Electron 应用、
				# 用户自己起的隔离 profile），不该被当成用户会话注入 wt2/at。
				self._log(f"[boss] CDP ({safe_cdp_endpoint(url)}) 无可复用 context，按 browser-source={self._policy.name} 拒绝新建")
				self._close_browser_quietly()
				return False
			else:
				# 没有已存在 context，创建新的并注入 cookies
				self._context = self._browser.new_context(proxy=resolve_proxy())
				if self._cookies:
					self._context.add_cookies(
						[
							{"name": name, "value": value, "domain": ".zhipin.com", "path": "/", "secure": True}
							for name, value in self._cookies.items()
						]
					)
				self._own_context = True
				reused = None

			if reused is not None:
				# 复用已打开的 zhipin 页签：不新建 page、不导航，close 时也不关它
				self._page = reused
				self._own_page = False
				page_label = "复用已打开 zhipin 页签"
			elif not self._policy.use_stored_credentials:
				# existing-browser 不读取本地凭据，也不得在用户 context 里新建页面
				# 再导航到目标站点。没有已打开的 zhipin 页签就视为该候选不可用，
				# 继续策略表中的下一个通道，最终按 policy fail-closed。
				self._log(f"[boss] CDP ({safe_cdp_endpoint(url)}) 未找到已打开的 zhipin 页签，拒绝导航用户浏览器")
				self._close_browser_quietly()
				return False
			else:
				self._page = self._context.new_page()
				self._own_page = True
				# CDP 模式下用较长超时 + DOM 就绪等待（commit 级返回后立即
				# evaluate 会撞上 execution context destroyed）
				try:
					self._navigate_home(channel="cdp")
				except BrowserNavigationError as error:
					# 有界重试后仍未就绪：保留 CDP 会话，request() 再等一次 load，
					# 仍失败则抛出同一错误，而不是降级到另一个浏览器会话。
					# 风控异常不在这里捕获，交给外层按 request stop 原样上抛。
					self._page_ready = False
					self._home_nav_error = error
					page_label = "新建 page（首页未就绪）"
				else:
					page_label = "新建 page"
			self._started = True
			self._is_cdp = True
			reuse_label = "复用用户 context" if not self._own_context else "新建 context"
			self._log(f"[boss] CDP 连接成功 ({safe_cdp_endpoint(url)})，{reuse_label} + {page_label}")
			return True
		except Exception as error:
			self._close_browser_quietly()
			# 代理环境变量非法是确定性配置错误：换下一个 CDP 候选或降级通道
			# 只会用同一份坏配置再失败一次，还可能让操作者以为「CDP 不可用」。
			# 原样上抛，由命令层统一映射 INVALID_PARAM（Issue #1423）。
			if is_request_stop(error) or isinstance(error, ProxyConfigurationError):
				raise
			return False

	def _close_browser_quietly(self) -> None:
		"""关掉本次 connect_over_cdp 建立的 browser 句柄，失败静默。

		只断开我们这一侧的连接，不影响用户浏览器本身。
		"""
		if self._browser:
			try:
				self._browser.close()
			except Exception:
				pass
			self._browser = None
		self._context = None

	@staticmethod
	def _fetch_ws_url(http_url: str, timeout: float = _CDP_PROBE_TIMEOUT) -> str | None:
		"""Fetch WebSocket debugger URL from Chrome's /json/version endpoint."""
		import httpx

		if not is_valid_cdp_http_url(http_url):
			return None
		try:
			resp = httpx.get(f"{http_url}/json/version", timeout=timeout)
			payload = resp.json()
			if not isinstance(payload, dict):
				return None
			ws_url = payload.get("webSocketDebuggerUrl")
			if not isinstance(ws_url, str) or not is_valid_cdp_ws_url(ws_url, expected_http_url=http_url):
				return None
			return ws_url
		# RecursionError：极深嵌套的探测响应与无效 JSON 一样按「拿不到 WS 地址」处理。
		except (httpx.HTTPError, httpx.InvalidURL, ValueError, KeyError, RecursionError):
			return None

	@staticmethod
	def _read_devtools_active_port(logger: Any = None) -> str | None:
		"""从 Chrome 的 DevToolsActivePort 文件读取 WebSocket 端点。

		按 lstat 先判类型再读取（与 index_cache #1732、cdp_risk_lock #1686
		同口径）：FIFO / 设备直接 open 会永久阻塞在打开阶段，且不在
		request_control 检查点内、无法被 stop 打断；目录、悬空链接同样给不出
		端口内容，非普通文件一律跳过、绝不尝试打开。

		`exists()` 在 3.14 下会把权限等元数据错误吞成「文件不存在」；这里改用
		lstat 预检后，权限 / 元数据错误与读取错误一样会记录到诊断通道再跳过
		该候选，不再被 `except Exception: continue` 静默吞掉——本函数是 CDP
		自动探测的一环，单候选失败可降级，不能让异常打断整条通道。
		"""
		for user_data_dir in _CHROME_USER_DATA_CANDIDATES:
			port_file = user_data_dir / "DevToolsActivePort"
			try:
				mode = path_mode(port_file)
				if mode is None or not stat.S_ISREG(mode):
					continue
				lines = port_file.read_text().strip().splitlines()
			# 到这里已经确认是普通文件：剩下的只有权限 / 元数据 / 读取阶段
			# 的 OSError。按「这个候选拿不到」跳过，但记录到诊断通道，
			# 权限错误不再表现为无声的「没有端口文件」。
			except OSError as exc:
				if logger is not None:
					try:
						logger.debug(f"[boss] DevToolsActivePort 读取失败，跳过 {port_file}：{exc}")
					except Exception:
						pass
				continue
			if len(lines) >= 2:
				port = lines[0].strip()
				ws_path = lines[1].strip()
				return f"ws://127.0.0.1:{port}{ws_path}"
		return None

	def _start_headless(self) -> None:
		"""Fallback: launch headless patchright Chromium."""
		try:
			self._browser = self._pw.chromium.launch(
				headless=True,
				proxy=resolve_proxy(),
				args=list(WEBRTC_LEAK_GUARD_ARGS),
			)
			self._context = self._browser.new_context(
				user_agent=self._user_agent,
				viewport={"width": 1280, "height": 800},
				locale="zh-CN",
				timezone_id="Asia/Shanghai",
				proxy=resolve_proxy(),
			)
			self._own_context = True
			self._own_page = True
			self._context.add_cookies(
				[
					{"name": name, "value": value, "domain": ".zhipin.com", "path": "/", "secure": True}
					for name, value in self._cookies.items()
				]
			)
			self._page = self._context.new_page()
		except Exception as exc:
			# 内核缺失继续走 BROWSER_KERNEL_MISSING 的安装指引；代理配置非法与
			# 停止 / 风控类异常保持原语义。其余 launch / context / page 创建阶段
			# 的本地失败（缺 libnss3.so、EACCES、启动器立即退出等）是确定性环境
			# 问题，请求尚未发出，归为不可重试的 BrowserStartupError。
			if (
				isinstance(exc, (BrowserStartupError, ProxyConfigurationError))
				or is_request_stop(exc)
				or is_browser_kernel_missing(str(exc))
			):
				raise
			raise BrowserStartupError(exc) from exc
		self._navigate_home(channel="headless")
		try:
			self._page.wait_for_load_state("networkidle", timeout=_HEADLESS_NETWORKIDLE_GRACE_MS)
		except Exception as e:
			if is_request_stop(e):
				raise
			# zhipin 首页常驻请求较多，headless 模式下不一定能进入 networkidle；
			# 页面 JS 环境已可用时，继续直接发起 fetch 请求更稳。
			self._log(f"[boss] headless 首页未进入 networkidle（{e}），继续直接发起请求")
		self._started = True
		self._is_cdp = False
		self._headless_owned = True
		self._log(
			"[boss] CDP 不可用（提示：需以 --remote-debugging-port=9222 启动 Chrome），降级到 headless patchright"
		)

	def ensure_started(self) -> None:
		"""按来源策略建立浏览器通道（不发平台请求）；供请求前的本地检查使用。"""
		self._ensure_started()
		self._raise_if_security_page()

	def current_stoken_hash(self) -> str | None:
		"""CDP 模式下读取 Chrome 当前 ``__zp_stoken__`` 的 SHA-256 摘要。

		走 ``context.cookies()``，只是本机 CDP 调用，不访问平台；返回值只有摘要，
		原值不离开本函数。非 CDP 会话或读取失败返回 ``None``（调用方按「无法确认」处理）。
		"""
		from boss_agent_cli.api.cdp_risk_lock import stoken_hash_from_cookies

		if not self._is_cdp or self._context is None:
			return None
		try:
			cookies = self._context.cookies(HOME_URL)
		except Exception:
			return None
		return stoken_hash_from_cookies(cookies)

	# ── Core request via browser fetch() ─────────────────────────────

	def request(
		self, method: str, url: str, *, params: dict[str, Any] | None = None, data: dict[str, Any] | None = None
	) -> dict[str, Any]:
		# Validate before startup, endpoint lookup, identity construction, or fetch.
		# An absolute unsafe target is a deterministic parameter error; returning a
		# retryable NETWORK_ERROR would invite repeated attempts at the same target.
		if _unsafe_initial_request_url(url):
			from boss_agent_cli.api._base_client import PlatformResponseInvalid

			raise PlatformResponseInvalid("请求目标不是 HTTPS 的 BOSS 域名，已阻止发送")
		self._ensure_started()
		self._raise_if_security_page()
		endpoint = endpoint_for_request(method, url)
		replay_safe = bool(endpoint is not None and endpoint.replay_safe)

		referer = endpoints.REFERER_MAP.get(url, f"{endpoints.BASE_URL}/")

		# Playwright 模式（CDP 或 headless）
		# 新建 CDP 页签若 goto 超时（_page_ready=False），页面可能仍在导航、执行上下文
		# 未建立；此时直接 evaluate(fetch) 会永久挂起（同 #390）。先做有界就绪恢复，
		# 仍不就绪则返回错误信封而非挂起。
		if not self._page_ready:
			try:
				self._page.wait_for_load_state("domcontentloaded", timeout=_NAV_TIMEOUT_MS)
			except Exception as error:
				if is_request_stop(error):
					raise
				self._raise_if_security_page()
				pending = self._home_nav_error
				if pending is not None:
					raise pending
				raise BrowserNavigationError(
					HOME_URL,
					attempts=1,
					timeout_ms=_NAV_TIMEOUT_MS,
					channel="cdp" if self._is_cdp else "headless",
					cause=error,
				) from error
			else:
				self._page_ready = True
				self._home_nav_error = None
				self._raise_if_security_page()
		payload = {
			"method": method.upper(),
			"url": url,
			"params": params or {},
			"data": data,
			"referer": referer,
			"timeoutMs": _REQUEST_TIMEOUT_MS,
			# 页面自己给业务 XHR 加的 token/zp_token；缺了它浏览器通道就和 httpx 通道
			# 不是同一个客户端（见 docs/research/zhipin-request-identity-2026-10-29.md）。
			"identity": dict(self._identity),
			# 页面每个请求换一个 traceid；浏览器通道同样按请求生成。
			"traceId": new_trace_id(),
		}
		try:
			result = self._send_fetch(payload, endpoint)
		except RequestNotSentLocalError as exc:
			# 预算 / 租约等本地状态错误只可能发生在派发之前：平台侧确定没有
			# 收到请求，但恢复指引属于原始错误码（LOCAL_IO_ERROR 等），不能
			# 折叠成 NETWORK_ERROR 或 ACTION_UNCONFIRMED（Issue #2437）。
			cause = _marked_unsent_local_cause(exc)
			if cause is None:
				return self._not_sent_response()
			raise cause
		except RequestNotSentError:
			# 页面 / 上下文在写出 Runtime.evaluate 之前已关闭，或载荷无法序列化：
			# 平台侧确定没有收到请求，读 / 写都可安全重试（Issue #2379、#2380）。
			return self._not_sent_response()
		except Exception as exc:
			# 复用用户页签时，用户恰好在请求那一瞬间手动导航会让执行上下文被销毁
			# （Chromium 返回 "Execution context was destroyed"）。仅明确可重放的读取
			# 可做一次有界就绪恢复；写操作/未知操作的副作用不能确定，必须先核对结果。
			if not _is_context_destroyed_error(exc):
				from boss_agent_cli.api.client import PlatformRiskError

				if is_request_stop(exc):
					raise
				if not replay_safe and not isinstance(exc, PlatformRiskError):
					return self._interrupted_request_response(endpoint)
				raise
			self._page_ready = False
			if not replay_safe:
				return self._interrupted_request_response(endpoint)
			try:
				self._page.wait_for_load_state("domcontentloaded", timeout=_NAV_TIMEOUT_MS)
			except Exception:
				# 读取没有副作用，且本次请求尚未发出：按可安全重放的中断收口，
				# 不能返回裸 code -1 让信封落到 UNKNOWN +「勿重试」（Issue #1458）。
				return self._interrupted_request_response(endpoint)
			self._page_ready = True
			self._raise_if_security_page()
			try:
				result = self._send_fetch(payload, endpoint)
			except RequestNotSentLocalError as exc:
				cause = _marked_unsent_local_cause(exc)
				if cause is None:
					return self._not_sent_response()
				raise cause
			except RequestNotSentError:
				return self._not_sent_response()
		return result

	def _raise_if_security_page(self) -> None:
		url = getattr(self._page, "url", "")
		if isinstance(url, str):
			page_risk = platform_risk_page_response(url=url)
			if page_risk is not None:
				raise_platform_risk_response(page_risk, is_cdp=self._is_cdp)

	def _evaluate_fetch(self, payload: dict[str, Any]) -> dict[str, Any]:
		"""Bound Chromium evaluation as well as the fetch/body promise.

		CDP's renderer timeout complements the abortable network deadline. A broken
		Playwright driver transport still requires its normal disconnect handling;
		this does not cancel a write which the platform may already have accepted.
		"""
		try:
			cdp = self._context.new_cdp_session(self._page)
		except Exception as exc:
			if is_request_stop(exc):
				raise
			# 会话建立发生在任何 Runtime.evaluate 写出之前：平台侧确定没有副作用，
			# 不能把写请求报成「可能已生效」（Issue #2379、#2380）。
			raise RequestNotSentError(f"browser CDP session unavailable before dispatch: {exc}") from exc
		if self._is_cdp and not self._headless_owned and self._connected_cdp_http_url is not None:
			try:
				cdp.detach()
			except Exception:
				pass
			raise RequestNotSentError("shared CDP browser pages cannot run protected fetch")
		try:
			try:
				expression = _build_eval_expression(_FETCH_SCRIPT, payload)
			except (TypeError, ValueError, RecursionError) as exc:
				# 请求载荷在 Python 侧序列化失败（如超出 int 转换上限的超大整数、
				# 非 JSON 类型漂移）：同样确定未发出（Issue #2380）。
				raise RequestNotSentError(f"browser request payload could not be serialized: {exc}") from exc
			if self._headless_owned:
				# 独占 target：逐跳校验身份在 attach / 租约获取之前校验（确定未发出），
				# 校验通过后在 lease 生命周期内启用逐跳 Location 校验（Issue #3832）。
				try:
					redirect_identity = self._redirect_guard_identity(payload)
				except RequestNotSentError:
					# 身份校验失败发生在租约接管会话之前：确定未发出，但仍需
					# 释放已创建的 CDP 会话，避免泄漏（Issue #3832）。
					try:
						cdp.detach()
					except Exception:
						pass
					raise
				with _leased_cdp_session(cdp, self._browser):
					return self._evaluate_fetch_with_redirect_guard(cdp, expression, redirect_identity)
			response = cdp.send(
				"Runtime.evaluate",
				{
					"expression": expression,
					"returnByValue": True,
					"awaitPromise": True,
					"timeout": _EVALUATE_TIMEOUT_MS,
				},
			)
			if response.get("exceptionDetails"):
				return {"__cli_request_interrupted__": True}
			value = (response.get("result") or {}).get("value")
			if not isinstance(value, dict):
				return {"__cli_request_interrupted__": True}
			return value
		except Exception as exc:
			if (
				isinstance(exc, TimeoutError)
				or "timed out" in str(exc).lower()
				or "execution was terminated" in str(exc).lower()
			):
				return {"__cli_request_interrupted__": True}
			raise
		finally:
			if not self._headless_owned:
				try:
					cdp.detach()
				except Exception:
					pass

	@staticmethod
	def _redirect_guard_identity(payload: dict[str, Any]) -> tuple[str, str]:
		"""校验逐跳守卫所需的 traceid 与绝对 BOSS 首跳地址。

		校验全部发生在任何 CDP 写出之前，失败即「确定未发出」。返回的 traceid
		用于认领链路首跳，首跳地址用于收窄 Response-stage 拦截面。
		"""
		trace_id = payload.get("traceId")
		request_url = payload.get("url")
		if not isinstance(trace_id, str) or not trace_id:
			raise RequestNotSentError("browser fetch redirect identity is invalid")
		if not isinstance(request_url, str):
			raise RequestNotSentError("browser fetch redirect identity is invalid")
		# 原始 Location 的逐跳校验只针对本 CLI 发起的业务 fetch：首跳必须是
		# 绝对 HTTP(S) 的 BOSS 地址，相对地址由页面按当前域解析。
		if _unsafe_initial_request_url(request_url):
			raise RequestNotSentError("browser fetch redirect URL is invalid")
		return trace_id, request_url

	def _evaluate_fetch_with_redirect_guard(
		self,
		cdp: Any,
		expression: str,
		redirect_identity: tuple[str, str],
	) -> dict[str, Any]:
		"""在本进程独占 headless target 的 lease 生命周期内启用逐跳 Location 校验。

		调用方必须已持有该 target 的 ``_TargetLease``（``_evaluate_fetch`` 的
		``_headless_owned`` 分支）：Fetch.enable 是 target 级拦截，只有本进程
		启动、调试端点不外露且被租约独占的 headless target 才允许启用，无法证明
		独占的调用方必须走 fail closed 分支。拦截启用失败不退化为无拦截放行，按
		「结果未知」收口；任何路径都在 finally 里关闭拦截并释放残留 paused 请求。
		"""
		trace_id, request_url = redirect_identity
		# Response-stage 拦截面收窄到平台域；页面里其它域的请求不进 handler。
		patterns = ["https://zhipin.com/*", "https://*.zhipin.com/*"]
		guard = _RedirectGuardState(trace_id, request_url)
		listener_registered = False
		guard_enabled = False
		response: dict[str, Any] | None = None

		def fail_request(request_id: str) -> None:
			try:
				cdp.send(
					"Fetch.failRequest",
					{"requestId": request_id, "errorReason": "BlockedByClient"},
				)
			except Exception:
				guard.mark_interception_failed()

		def continue_request(request_id: str) -> None:
			cdp.send("Fetch.continueRequest", {"requestId": request_id})

		def handle_paused(event: Any) -> None:
			# 事件回调线程与 evaluate 主线程并发；状态经 guard 内部锁共享。
			# 原始 Location 只在本帧校验，不写日志、不进返回值与持久化状态。
			try:
				if not isinstance(event, dict):
					guard.mark_interception_failed()
					return
				request_id = event.get("requestId")
				if not isinstance(request_id, str):
					guard.mark_interception_failed()
					return
				guard.begin(request_id)
				request = event.get("request")
				request_url_in_event = request.get("url") if isinstance(request, dict) else None
				headers = request.get("headers") if isinstance(request, dict) else None
				if not isinstance(headers, dict):
					guard.mark_interception_failed()
					fail_request(request_id)
					guard.discard_pending(request_id)
					return
				if not guard.claim(request_url_in_event, event.get("networkId"), headers):
					# 无关页面请求及时放行，保持处理有界；不记录其内容。
					try:
						continue_request(request_id)
					except Exception:
						guard.mark_interception_failed()
					guard.discard_pending(request_id)
					return
				status = event.get("responseStatusCode")
				if status in _REDIRECT_STATUS_CODES:
					target = _validated_redirect_location(
						request_url_in_event if isinstance(request_url_in_event, str) else "",
						event.get("responseHeaders"),
					)
					if target is None:
						guard.mark_unsafe()
						fail_request(request_id)
						guard.discard_pending(request_id)
						return
					guard.extend_chain(target)
					try:
						continue_request(request_id)
					except Exception:
						guard.mark_interception_failed()
						fail_request(request_id)
					guard.discard_pending(request_id)
					return
				# 链路内非重定向响应：放行并让页面脚本按 Response.url 终检。
				if isinstance(request_url_in_event, str):
					guard.extend_chain(request_url_in_event)
				try:
					continue_request(request_id)
				except Exception:
					guard.mark_interception_failed()
				guard.discard_pending(request_id)
			except Exception:
				guard.mark_interception_failed()

		try:
			try:
				cdp.on("Fetch.requestPaused", handle_paused)
				listener_registered = True
			except Exception as exc:
				if is_request_stop(exc):
					raise
				guard.mark_interception_failed()
			if not guard.flags()[1]:
				try:
					cdp.send(
						"Fetch.enable",
						{
							"patterns": [
								{"urlPattern": pattern, "requestStage": "Response"} for pattern in patterns
							]
						},
					)
					guard_enabled = True
				except Exception:
					guard.mark_interception_failed()
			if not guard.flags()[1]:
				response = cdp.send(
					"Runtime.evaluate",
					{
						"expression": expression,
						"returnByValue": True,
						"awaitPromise": True,
						"timeout": _EVALUATE_TIMEOUT_MS,
					},
				)
		finally:
			# 所有路径（超时、取消、异常）都释放残留 paused 请求并关闭拦截，
			# 避免 awaitPromise 悬挂；清理失败按拦截不可信收口。
			# 残留 paused 请求只可能是 evaluate 返回前已认领但尚未放行的帧；
			# 一律按未确认处理（failRequest），页面脚本对失败 fetch 会走
			# 既有中断收口，不放行任何未经校验的下一跳。
			for request_id in guard.pending_snapshot():
				fail_request(request_id)
			if guard_enabled:
				try:
					cdp.send("Fetch.disable")
				except Exception:
					guard.mark_interception_failed()
			if listener_registered:
				try:
					cdp.remove_listener("Fetch.requestPaused", handle_paused)
				except Exception:
					guard.mark_interception_failed()
		if guard.flags()[1]:
			# 拦截建立或清理不可信：不能证明下一跳未被放行，按结果未知收口。
			return {"__cli_request_interrupted__": True}
		if response is None:
			return {"__cli_request_interrupted__": True}
		if guard.flags()[0]:
			# 不安全重定向已被 failRequest 阻断：只回布尔标记，原始 Location
			# 不进错误详情；写请求由 _send_fetch 按 ACTION_UNCONFIRMED 收口。
			return {
				"code": -1,
				"message": "browser redirect target rejected",
				"zpData": {},
				"__cli_unsafe_final_url__": True,
			}
		if response.get("exceptionDetails"):
			return {"__cli_request_interrupted__": True}
		value = (response.get("result") or {}).get("value")
		if not isinstance(value, dict):
			return {"__cli_request_interrupted__": True}
		return value

	@staticmethod
	def _interrupted_request_response(endpoint: EndpointSpec | None) -> dict[str, Any]:
		write_possible = endpoint is None or endpoint.effect != "read"
		code = "ACTION_UNCONFIRMED" if write_possible else "NETWORK_ERROR"
		# 读取被中断时重试没有副作用，与文档的 replay_safe=true 契约一致；
		# 写请求不知道是否已生效，保持 false。两处写成字面量，供结构门禁扫描。
		details: dict[str, Any] = (
			{"outcome": "unknown", "replay_safe": False}
			if write_possible
			else {"outcome": "unknown", "replay_safe": True}
		)
		return {
			"code": -1,
			"message": "请求期间页面或响应中断；操作可能已生效，请先核对结果，勿直接重试"
			if write_possible
			else "浏览器读取请求中断或超时，请检查页面后恢复",
			"zpData": {},
			"__cli_error_code__": code,
			"__cli_error_details__": details,
		}

	@staticmethod
	def _not_sent_response(*, reason: str | None = None) -> dict[str, Any]:
		"""请求在写出前失败：平台侧确定没有副作用，读 / 写都可安全重试。

		与 httpx 通道的 ``_UNSENT_TRANSPORT_ERRORS`` 同口径：确定未发出的失败
		不能报成不可重放的 ``ACTION_UNCONFIRMED``（Issue #2380）。
		"""
		details: dict[str, Any] = {
			"outcome": "not_sent",
			"request_sent": False,
			"replay_safe": True,
		}
		if reason is not None:
			details["reason"] = reason
		return {
			"code": -1,
			"message": "浏览器通道在请求发出前中断，平台侧未收到请求；可安全重试",
			"zpData": {},
			"__cli_error_code__": "NETWORK_ERROR",
			"__cli_error_details__": details,
		}

	@staticmethod
	def _unparsed_response(endpoint: EndpointSpec | None) -> dict[str, Any]:
		"""响应正文不是 JSON：写请求无法证明动作没有发生。

		httpx 通道在同样情形返回 ``ACTION_UNCONFIRMED``（``_unconfirmed_http_response``），
		浏览器通道此前留下裸 ``code: -1``，平台层只能判 ``UNKNOWN``，写命令又把它
		升级成可重试的 ``NETWORK_ERROR``——同一个「可能已生效」的写操作因此在
		单次命令、批量循环和 wizard 里被重放（Issue #990）。
		"""
		write_possible = endpoint is None or endpoint.effect != "read"
		if not write_possible:
			return {
				"code": -1,
				"message": "浏览器读取响应不是 JSON，请检查页面后重试",
				"zpData": {},
				"__cli_error_code__": "NETWORK_ERROR",
				"__cli_error_details__": {"outcome": "unknown", "replay_safe": True},
			}
		return {
			"code": -1,
			"message": "请求结果未确认：响应不是 JSON，操作可能已生效，请先核对平台记录，勿直接重试",
			"zpData": {},
			"__cli_error_code__": "ACTION_UNCONFIRMED",
			"__cli_error_details__": {"outcome": "unknown", "replay_safe": False, "reason": "unparsed_response"},
		}

	# ── Arbitrary JS evaluation (CDP-only, raw websocket) ────────────

	def evaluate_js(self, script: str, arg: Any = None) -> Any:
		"""Run JS in the user's recruiter chat tab via raw CDP websocket.

		Required for recruiter send_message (issue #217): we reach into the
		招聘者 chat page's Vue 2 instance to call geek-list.geekClick() +
		editor.sendText(). The normal BrowserSession.request fetch path can't
		do that — it runs JS in a blank tab BrowserSession owns, not in the
		user's recruiter tab.

		Why raw CDP instead of patchright: attaching patchright to another
		tab we didn't create via new_page() triggers 'Frame was detached'
		errors when that page navigates or re-renders (Vue SFC rebuilds
		frame tree). Raw CDP is a stateless RPC — we just send
		Runtime.evaluate and read the result, no session book-keeping.

		Intentionally does NOT call _ensure_started(): patchright's
		connect_over_cdp enumerates every tab's frame tree on attach, which
		can race with Vue re-renders on the recruiter page and crash the
		Node driver before we even get to our evaluate call. evaluate_js
		only needs the CDP HTTP endpoint reachable — not patchright.

		仅通过已有 CDP 浏览器及其招聘者聊天页执行；headless 实例无法访问用户的 Vue 运行时。
		"""
		self._require_cdp_source("evaluate_js")
		cdp_url = self._cdp_url or self._connected_cdp_http_url or DEFAULT_CDP_URL
		self._require_raw_cdp_account(cdp_url, "evaluate_js")
		return _cdp_evaluate_in_chat_tab(cdp_url, script, arg)

	def evaluate_js_with_chat_events(self, script: str, arg: Any = None, *, listen_ms: int = 3000) -> dict[str, Any]:
		"""Run JS in the recruiter chat tab and collect short-lived chat WS events.

		Used by recruiter send_message verification to distinguish a real chat send
		from UI-only draft mutation or suggestion traffic.
		"""
		self._require_cdp_source("evaluate_js_with_chat_events")
		cdp_url = self._cdp_url or self._connected_cdp_http_url or DEFAULT_CDP_URL
		self._require_raw_cdp_account(cdp_url, "evaluate_js_with_chat_events")
		return _cdp_evaluate_with_chat_events_in_chat_tab(cdp_url, script, arg, listen_ms=listen_ms)

	def _require_cdp_source(self, api: str) -> None:
		"""裸 CDP 路径的来源守卫。

		``evaluate_js`` 系列刻意绕过 ``_ensure_started``（见上方 docstring：
		patchright 附着别人的 tab 会撞 'Frame was detached'），所以它不受
		分发器约束——这是本类最大的 fail-open 面：一个禁用了 CDP 的来源，
		在这条路上照样会直连 ``DEFAULT_CDP_URL``。此处补上等价守卫。
		"""
		if not self._policy.allows(CHANNEL_CDP):
			raise BrowserSourceUnavailable(
				self._policy,
				(CHANNEL_CDP,),
				detail=f"{api} 需要 CDP 通道，而 browser-source={self._policy.name} 不允许",
			)
		if not self._policy.auto_probe_cdp and not self._cdp_url:
			raise BrowserSourceUnavailable(
				self._policy,
				(CHANNEL_CDP,),
				detail=f"{api} 需要显式 --cdp-url（browser-source={self._policy.name} 不自动探测端点）",
			)

	def _require_raw_cdp_account(self, cdp_url: str, api: str) -> None:
		"""裸 CDP 执行脚本前，确认目标聊天页上下文与本地保存的是同一账号。

		``existing-browser`` 不读取本地凭据，保持原样复用语义；其余来源按本地
		``wt2`` 与重新读取的 ``wt2`` 严格比对。读取失败、缺失或畸形都按
		「无法确认」fail-closed，避免把脚本发给另一个账号的聊天页。
		"""
		if not self._policy.use_stored_credentials:
			return
		expected = self._cookies.get(_PRIMARY_COOKIE)
		if not isinstance(expected, str) or not expected.strip():
			raise BrowserSourceUnavailable(
				self._policy,
				(CHANNEL_CDP,),
				detail=f"{api} 无法确认聊天页账号：本地凭据缺少有效的 wt2",
			)
		try:
			actual = _read_cdp_context_wt2(cdp_url)
		except (ChatTabCdpUnreachable, RecruiterChatTabRequired):
			raise
		except Exception as exc:
			if is_request_stop(exc):
				raise
			raise BrowserSourceUnavailable(
				self._policy,
				(CHANNEL_CDP,),
				detail=f"{api} 无法确认聊天页账号",
			) from None
		if not isinstance(actual, str) or not actual:
			raise BrowserSourceUnavailable(
				self._policy,
				(CHANNEL_CDP,),
				detail=f"{api} 无法确认聊天页账号：未读到有效的 zhipin.com wt2",
			)
		if actual != expected:
			raise BrowserSourceUnavailable(
				self._policy,
				(CHANNEL_CDP,),
				detail=f"{api} 聊天页登录账号与本地凭据不一致，拒绝执行脚本",
			)

	# ── Lifecycle ────────────────────────────────────────────────────

	@property
	def is_cdp(self) -> bool:
		"""Whether this session is using CDP connection to user's Chrome."""
		return self._is_cdp

	def close(self) -> None:
		if not self._started:
			# 已关闭 / 从未成功启动：只确保 driver 不泄漏，不重复拆卸。
			# 真正的幂等守卫——否则第二次 close 会因为 _reset_channel_state 已把
			# _is_cdp 置 False 而走进 headless 分支，对一个 CDP 会话执行错误的拆卸。
			self._release_playwright()
			return

		if self._is_cdp:
			# CDP 模式：只关闭我们新建的 page 和 context，不动用户浏览器或已复用的页签
			if self._page and self._own_page:
				try:
					self._page.close()
				except Exception:
					pass
			if self._own_context and self._context:
				try:
					self._context.close()
				except Exception:
					pass
		else:
			# Headless 模式：关闭整个浏览器实例
			if self._browser:
				try:
					self._browser.close()
				except Exception:
					pass
		self._release_playwright()
		self._reset_channel_state()

	def _reset_channel_state(self) -> None:
		"""close 后把**通道标志**复位到「从未启动」。

		同时复位 ``_started`` 和 ``_is_cdp``，避免重新启动或重复 close 时
		带着上一轮通道标志走错资源清理分支。

		刻意**不**清 ``_page`` / ``_context`` / ``_browser``：它们在重启时由
		``_try_connect`` / ``_start_headless`` 的每个分支无条件覆盖，而清空会让
		「close 之后仍可检视上一轮句柄」这个既有性质消失（多条既有测试依赖它）。
		``_policy`` 同样不复位：它是构造期决定的来源意图，不属于通道状态。
		"""
		self._started = False
		self._is_cdp = False
		self._headless_owned = False
		self._connected_cdp_http_url = None

	def __enter__(self) -> "BrowserSession":
		return self

	def __exit__(
		self,
		exc_type: type[BaseException] | None,
		exc_val: BaseException | None,
		exc_tb: TracebackType | None,
	) -> None:
		self.close()


# ─── Raw CDP helper for evaluate_js ──────────────────────────────────────


class _CdpNoRedirectHandler(urllib.request.HTTPRedirectHandler):
	"""拒绝跟随 CDP JSON 端点的任何 3xx。"""

	def redirect_request(
		self,
		req: Any,
		fp: Any,
		code: int,
		msg: str,
		headers: Any,
		newurl: str,
	) -> None:
		"""返回 None 让 urllib 抛 HTTPError，而不是跟随 Location。"""
		return None


def _open_cdp_json(url: str, *, timeout: float = 3) -> Any:
	"""读取回环 CDP JSON 端点，不跟随任何 3xx，并复核最终 URL。

	``urllib.request.urlopen`` 默认跟随重定向：一个被接管的本地调试端点可以
	302 到公网并把响应伪装成 CDP 数据。这里用自定义 opener 拒绝所有 3xx，
	并在返回前再次确认最终 URL 仍是回环 HTTP(S)。
	"""
	opener = urllib.request.build_opener(_CdpNoRedirectHandler())
	response = opener.open(url, timeout=timeout)
	try:
		final_url = str(response.geturl())
	except Exception:
		response.close()
		raise ValueError("CDP response URL unavailable") from None
	if not is_valid_cdp_http_url(final_url):
		response.close()
		raise ValueError("CDP response redirected outside loopback")
	return response


def _pick_chat_target_ws(cdp_http_url: str) -> str:
	import json as _json

	if not is_valid_cdp_http_url(cdp_http_url):
		raise ChatTabCdpUnreachable("CDP HTTP endpoint rejected: must be a loopback http(s) URL")
	list_url = cdp_http_url.rstrip("/") + "/json"
	try:
		with _open_cdp_json(list_url) as resp:
			tabs = _json.load(resp)
	except Exception as exc:
		raise ChatTabCdpUnreachable(
			f"cannot reach CDP at {safe_cdp_endpoint(list_url)} ({type(exc).__name__})"
		) from None

	# /json 的容器漂移（对象而非数组、数组混入非对象元素）必须在打开
	# WebSocket 之前收口：AttributeError 会被聊天动作执行器的宽泛捕获当成
	# 「动作已发出、结果未知」，而实际上脚本还没开始执行（Issue #1424）。
	invalid_target = False
	for t in tabs if isinstance(tabs, list) else ():
		if not isinstance(t, dict):
			continue
		url = t.get("url")
		if t.get("type") != "page" or not isinstance(url, str):
			continue
		if is_secure_zhipin_url(url) and "/web/chat/index" in url:
			target_ws = t.get("webSocketDebuggerUrl")
			if isinstance(target_ws, str) and target_ws:
				if is_valid_cdp_ws_url(target_ws, expected_http_url=cdp_http_url):
					return target_ws
				invalid_target = True
	if invalid_target:
		raise ChatTabCdpUnreachable(
			"CDP chat tab websocket rejected: must be loopback and match the CDP HTTP host/port"
		)
	raise RecruiterChatTabRequired()


def _build_eval_expression(script: str, arg: Any) -> str:
	import json as _json

	if arg is not None:
		return f"({script})({_json.dumps(arg, ensure_ascii=False)})"
	return script


#: WebSocket 帧只用于聊天事件摘要：单帧最多扫描 8KB、最多取 10 个片段。
#: 原实现对每个起始字节从 240 向下尝试 decode（每字节最多 236 次），收包循环
#: 又接受二进制帧，1MB 帧要扫描数十秒，同步调用会让 30s 的 listen deadline
#: 失效（Issue #2381）。
_CARVE_SCAN_LIMIT = 8 * 1024
_CARVE_MAX_FRAGMENTS = 10

#: 可作为可打印 UTF-8 片段首字节的候选：可打印 ASCII、\t\n\r 与 0xC2–0xF4 的
#: 多字节前导字节。续字节（0x80–0xBF）、NUL 等控制字符与非法前导不能开启片段，
#: 直接跳过，避免对每个字节做最多 236 次 decode 尝试。
_CARVE_START_BYTES = frozenset({0x09, 0x0A, 0x0D, *range(0x20, 0x7F), *range(0xC2, 0xF5)})


def _carve_utf8_bits(
	bs: bytes, *, limit: int = _CARVE_MAX_FRAGMENTS, scan_limit: int = _CARVE_SCAN_LIMIT
) -> list[str]:
	out: list[str] = []
	stop = min(len(bs), scan_limit)
	i = 0
	while i < stop and len(out) < limit:
		if bs[i] not in _CARVE_START_BYTES:
			i += 1
			continue
		for length in range(min(stop - i, 240), 4, -1):
			try:
				text = bs[i : i + length].decode("utf-8")
			except UnicodeDecodeError:
				continue
			if len(text) >= 5 and all(ch.isprintable() or ch in "\n\r\t" for ch in text):
				out.append(text)
				i += length
				break
		else:
			i += 1
	return out


def _open_chat_tab_websocket(cdp_http_url: str, script: str, arg: Any) -> tuple[Any, str]:
	"""连接聊天页 CDP WebSocket，返回 ``(connection, expression)``。

	参数序列化与 WebSocket 握手都发生在首个 CDP 帧写出之前：失败时聊天页
	动作确定没有派发，必须与「动作已发出、结果未知」区分（Issue #2439）。
	连接建立后的 ``send`` / ``recv`` 失败仍保持结果未知，不在这里包装。
	"""
	import websockets.sync.client as _ws_client

	target_ws = _pick_chat_target_ws(cdp_http_url)
	try:
		expression = _build_eval_expression(script, arg)
	except (TypeError, ValueError, RecursionError) as exc:
		raise ChatTabCdpUnreachable(
			f"chat tab script could not be serialized before dispatch ({type(exc).__name__})"
		) from None
	try:
		ws = _ws_client.connect(target_ws, max_size=8 * 1024 * 1024, open_timeout=5, close_timeout=1)
	except Exception as exc:
		if is_request_stop(exc):
			raise
		raise ChatTabCdpUnreachable(
			f"cannot open CDP websocket at {safe_cdp_endpoint(target_ws)} ({type(exc).__name__})"
		) from None
	return ws, expression


def _select_cdp_context_wt2(cookies: Any) -> str | None:
	"""从 CDP Cookie 列表中提取唯一的 zhipin.com ``wt2``。

	缺失、畸形、空白或同一目标上下文出现多个不同值时都返回 ``None``，
	留给调用方按账号不可确认 fail-closed。
	"""
	if not isinstance(cookies, (list, tuple)):
		return None
	values: list[str] = []
	for cookie in cookies:
		if not isinstance(cookie, dict):
			return None
		if cookie.get("name") != _PRIMARY_COOKIE:
			continue
		domain = cookie.get("domain")
		if not isinstance(domain, str) or not domain:
			return None
		if not _cookie_domain_matches(domain, _PRIMARY_COOKIE_DOMAIN):
			continue
		value = cookie.get("value")
		if not isinstance(value, str) or not value.strip():
			return None
		values.append(value)
	if not values or len(set(values)) != 1:
		return None
	return values[0]


def _read_cdp_context_wt2(cdp_http_url: str) -> str | None:
	"""读取聊天页 target 所在 CDP context 的唯一 zhipin.com ``wt2``。

	通过目标页 WebSocket 发 ``Network.getCookies``；读取失败或响应畸形返回
	``None``，由调用方按「无法确认账号」fail-closed。该函数只做本机 CDP RPC，
	不访问平台。
	"""
	import websockets.sync.client as _ws_client

	target_ws = _pick_chat_target_ws(cdp_http_url)
	try:
		with _ws_client.connect(
			target_ws, max_size=16 * 1024 * 1024, open_timeout=5, close_timeout=1
		) as ws:
			ws.send(json.dumps({"id": 1, "method": "Network.getCookies"}))
			deadline = time.monotonic() + 5.0
			while time.monotonic() < deadline:
				msg = json.loads(ws.recv(timeout=max(0.1, deadline - time.monotonic())))
				if not isinstance(msg, dict) or msg.get("id") != 1:
					continue
				if msg.get("error"):
					return None
				result = msg.get("result")
				if not isinstance(result, dict):
					return None
				return _select_cdp_context_wt2(result.get("cookies"))
	except Exception as exc:
		if is_request_stop(exc):
			raise
		return None
	return None


def _cdp_evaluate_in_chat_tab(cdp_http_url: str, script: str, arg: Any) -> Any:
	"""Send Runtime.evaluate to the BOSS recruiter chat tab via raw CDP.

	Bypasses patchright entirely — avoids 'Frame was detached' errors when
	the Vue page re-renders during our call. Wraps the caller's script as
	`(fnSrc)(arg)` when arg is provided, so the script can be a JS expression
	that evaluates to a function of one argument (mirrors patchright's
	`page.evaluate(script, arg)` contract used by the PoC).
	"""
	import json as _json

	ws, expression = _open_chat_tab_websocket(cdp_http_url, script, arg)

	with ws:
		ws.send(
			_json.dumps(
				{
					"id": 1,
					"method": "Runtime.evaluate",
					"params": {
						"expression": expression,
						"returnByValue": True,
						"awaitPromise": True,
						"timeout": _EVALUATE_TIMEOUT_MS,
					},
				}
			)
		)
		deadline = time.monotonic() + (_EVALUATE_TIMEOUT_MS / 1000.0)
		while time.monotonic() < deadline:
			raw = ws.recv(timeout=max(0.1, deadline - time.monotonic()))
			try:
				msg = _json.loads(raw)
			# 畸形或深嵌套 CDP 帧与无效 JSON 一样跳过，不能中断等待结果的循环。
			except (ValueError, RecursionError):
				continue
			if not isinstance(msg, dict) or msg.get("id") != 1:
				continue
			err = msg.get("error")
			if err:
				raise RuntimeError("CDP Runtime.evaluate failed")
			result_obj = msg.get("result")
			if not isinstance(result_obj, dict):
				result_obj = {}
			result = result_obj.get("result")
			if not isinstance(result, dict):
				result = {}
			if "value" in result:
				return result["value"]
			# Exception in JS side
			exc_details = result_obj.get("exceptionDetails")
			if exc_details:
				raise RuntimeError("JavaScript evaluation failed")
			return result
		raise RuntimeError("CDP Runtime.evaluate timed out after 30s")


def _ws_frame_payload_bytes(frame: dict[str, Any]) -> bytes:
	"""CDP 对文本帧（opcode 1）给原文、二进制帧（opcode 2）给 base64，分别还原。"""
	payload_data = frame.get("payloadData", "")
	if not isinstance(payload_data, str):
		return b""
	if frame.get("opcode") == 1:
		return payload_data.encode("utf-8", errors="ignore")
	try:
		return base64.b64decode(payload_data, validate=False)
	except Exception:
		return payload_data.encode("utf-8", errors="ignore")


#: 31 = IP/访问环境限制，32 = 账号访问限制；37 另保留明确过期的上下文分类；
#: 38 = 身份资料流程，与 live-response 分类同属账号侧风险（Issue #2045）。
_PAGE_RISK_CODES = (31, "31", 32, "32", 35, "35", 36, "36", 37, "37", 38, "38")
_MAX_TRACKED_RESPONSES = 64


class _PageRiskResponseTracker:
	"""跟踪聊天页在页面动作期间自己发出的 ``/wapi/`` JSON 响应。

	页面动作（换微信、求简历、发消息）由 BOSS 前端代发请求，CLI 看不到这些响应；
	这里借同一条 CDP 连接的 Network 事件读回响应体，只保留命中风控/访问限制的
	极简记录（路径、码、截断后的文案）和限流冷却记录（路径、Retry-After），
	其余响应不留任何内容。HTTP 429 / 业务码 9 是限流，不进入风控分支。
	"""

	def __init__(self) -> None:
		self._pending: dict[str, str] = {}
		self._pending_retry_after: dict[str, str] = {}
		self._body_requests: dict[int, str] = {}
		self._body_retry_after: dict[int, str] = {}
		self._next_id = 1000
		self.events: list[dict[str, Any]] = []

	def handles(self, msg: dict[str, Any]) -> bool:
		return msg.get("method") in ("Network.responseReceived", "Network.loadingFinished") or (
			isinstance(msg.get("id"), int) and msg["id"] in self._body_requests
		)

	def on_message(self, msg: dict[str, Any]) -> dict[str, Any] | None:
		"""处理一条 CDP 消息；需要读响应体时返回要发出的 CDP 命令。"""
		from urllib.parse import urlsplit

		method = msg.get("method")
		params = msg.get("params") or {}
		if method == "Network.responseReceived":
			response = params.get("response") or {}
			url = str(response.get("url") or "")
			mime = str(response.get("mimeType") or "").lower()
			request_id = params.get("requestId")
			# 只有 HTTPS 的 BOSS 响应才是平台风险证据：302 明文降级的响应可能来自
			# 中间人，不能进入风控分类或冷却反馈（与业务 fetch / 复用探测同口径）。
			if is_secure_zhipin_url(url):
				page_risk = platform_risk_page_response(url=url)
				if page_risk is not None:
					self._record_page_risk(urlsplit(url).path, page_risk)
					return None
			is_business_api = is_secure_zhipin_url(url) and urlsplit(url).path.startswith("/wapi/")
			if is_business_api and response.get("status") == 403:
				# 不等 loadingFinished 或正文：403 可能没有可读取的响应体。
				self.events.append(
					{
						"kind": "http_risk",
						"path": urlsplit(url).path,
						"code": 36,
						"__cli_platform_code__": None,
						"message": "页面接口返回 HTTP 403，当前动作已停止",
					}
				)
				return None
			if is_business_api and response.get("status") in (429, "429"):
				# 429 是临时限流，不是账号/环境风控：只记录冷却反馈，不锁存风险。
				self.events.append(
					{
						"kind": "http_rate_limit",
						"path": urlsplit(url).path,
						"code": endpoints.CODE_RATE_LIMITED,
						"message": "HTTP 429 rate limited",
						"retry_after": self._header_value(response.get("headers"), "retry-after"),
					}
				)
				return None
			if (
				is_business_api
				and ("json" in mime or "html" in mime or mime in ("", "text/plain"))
				and isinstance(request_id, str)
			):
				if len(self._pending) < _MAX_TRACKED_RESPONSES:
					self._pending[request_id] = urlsplit(url).path
					self._pending_retry_after[request_id] = self._header_value(
						response.get("headers"), "retry-after"
					)
			return None
		if method == "Network.loadingFinished":
			request_id = params.get("requestId")
			path = self._pending.pop(request_id, None) if isinstance(request_id, str) else None
			retry_after = (
				self._pending_retry_after.pop(request_id, "") if isinstance(request_id, str) else ""
			)
			if path is None:
				return None
			command_id = self._next_id
			self._next_id += 1
			self._body_requests[command_id] = path
			if retry_after:
				self._body_retry_after[command_id] = retry_after
			return {"id": command_id, "method": "Network.getResponseBody", "params": {"requestId": request_id}}
		msg_id = msg.get("id")
		if isinstance(msg_id, int) and msg_id in self._body_requests:
			path = self._body_requests.pop(msg_id)
			retry_after = self._body_retry_after.pop(msg_id, "")
			result = msg.get("result") or {}
			body = result.get("body")
			if not isinstance(body, str):
				return None
			if result.get("base64Encoded"):
				try:
					body = base64.b64decode(body).decode("utf-8", errors="ignore")
				except Exception:
					return None
			try:
				data = json.loads(body)
			# RecursionError：平台响应正文深嵌套时同样无法解析，按非 JSON 正文
			# 处理，不能让观测线程整个崩掉（Issue #1368）。
			except (ValueError, RecursionError):
				# JSON 内的普通说明即使包含 HTML 验证标题，也不是安全页。
				page_risk = platform_risk_page_response(content_type="text/html", body=body)
				if page_risk is not None:
					self._record_page_risk(path, page_risk)
				return None
			if isinstance(data, dict) and data.get("code") in _PAGE_RISK_CODES:
				from boss_agent_cli.api.zhipin_errors import response_message

				self.events.append(
					{
						"kind": "http_risk",
						"path": path,
						"code": int(data["code"]),
						"message": response_message(data)[:120],
					}
				)
			elif isinstance(data, dict) and data.get("code") in (
				endpoints.CODE_RATE_LIMITED,
				str(endpoints.CODE_RATE_LIMITED),
			):
				from boss_agent_cli.api.zhipin_errors import response_message

				self.events.append(
					{
						"kind": "http_rate_limit",
						"path": path,
						"code": endpoints.CODE_RATE_LIMITED,
						"message": response_message(data)[:120],
						"retry_after": retry_after,
					}
				)
		return None

	@staticmethod
	def _header_value(headers: Any, name: str) -> str:
		"""只取指定响应头；CDP 头名大小写不固定，且不保留其他头。"""
		if not isinstance(headers, dict):
			return ""
		for key, value in headers.items():
			if str(key).lower() == name:
				return str(value)[:120]
		return ""

	def _record_page_risk(self, path: str, response: dict[str, Any]) -> None:
		if response["__cli_risk_source__"] == "security_page":
			self.events.append({"kind": "http_risk", "path": path, "code": 36, "message": "官方安全验证页"})
		else:
			self.events.append({"kind": "http_risk", "path": path, **response})


def read_cdp_stoken_hash(cdp_http_url: str) -> str | None:
	"""经裸 CDP（``Storage.getCookies``）读取 Chrome 当前 ``__zp_stoken__`` 的摘要。

	只连本机 CDP 端点、不访问平台、不附着 patchright（聊天页动作刻意不走 patchright）；
	读不到时返回 ``None``，调用方按「无法确认」处理（风控锁 fail-closed）。
	"""
	import websockets.sync.client as _ws_client

	from boss_agent_cli.api.cdp_risk_lock import stoken_hash_from_cookies

	if not is_valid_cdp_http_url(cdp_http_url):
		return None
	try:
		with _open_cdp_json(cdp_http_url.rstrip("/") + "/json/version") as resp:
			payload = json.load(resp)
		if not isinstance(payload, dict):
			return None
		ws_url = payload.get("webSocketDebuggerUrl")
		if not isinstance(ws_url, str) or not is_valid_cdp_ws_url(ws_url, expected_http_url=cdp_http_url):
			return None
		with _ws_client.connect(ws_url, max_size=16 * 1024 * 1024) as ws:
			ws.send(json.dumps({"id": 1, "method": "Storage.getCookies"}))
			deadline = time.time() + 5.0
			while time.time() < deadline:
				msg = json.loads(ws.recv(timeout=max(0.1, deadline - time.time())))
				if msg.get("id") != 1:
					continue
				if msg.get("error"):
					return None
				return stoken_hash_from_cookies((msg.get("result") or {}).get("cookies"))
	except Exception:
		return None
	return None


def _cdp_evaluate_with_chat_events_in_chat_tab(
	cdp_http_url: str, script: str, arg: Any, *, listen_ms: int
) -> dict[str, Any]:
	import json as _json

	ws, expression = _open_chat_tab_websocket(cdp_http_url, script, arg)

	with ws:
		ws.send(_json.dumps({"id": 1, "method": "Network.enable"}))
		ws.send(
			_json.dumps(
				{
					"id": 2,
					"method": "Runtime.evaluate",
					"params": {
						"expression": expression,
						"returnByValue": True,
						"awaitPromise": True,
						"timeout": _EVALUATE_TIMEOUT_MS,
					},
				}
			)
		)

		events: list[dict[str, Any]] = []
		risk_tracker = _PageRiskResponseTracker()
		eval_value: Any = None
		eval_done = False
		deadline = time.monotonic() + (_EVALUATE_TIMEOUT_MS / 1000.0)
		listen_deadline: float | None = None

		while True:
			now = time.monotonic()
			if eval_done and listen_deadline is not None and now >= listen_deadline:
				return {"value": eval_value, "events": events + risk_tracker.events}
			if now >= deadline:
				raise RuntimeError("CDP Runtime.evaluate timed out after 30s")

			timeout = 0.1 if eval_done and listen_deadline is not None else max(0.1, deadline - now)
			try:
				raw = ws.recv(timeout=timeout)
			except TimeoutError:
				continue

			try:
				msg = _json.loads(raw)
			# 畸形或深嵌套 CDP 帧与无效 JSON 一样跳过，不能中断事件监听循环。
			except (ValueError, RecursionError):
				continue
			if not isinstance(msg, dict):
				continue
			msg_id = msg.get("id")
			if msg_id == 2:
				err = msg.get("error")
				if err:
					raise RuntimeError("CDP Runtime.evaluate failed")
				result_obj = msg.get("result")
				if not isinstance(result_obj, dict):
					result_obj = {}
				result = result_obj.get("result")
				if not isinstance(result, dict):
					result = {}
				exc_details = result_obj.get("exceptionDetails")
				if exc_details:
					raise RuntimeError("JavaScript evaluation failed")
				eval_value = result.get("value", result)
				eval_done = True
				listen_deadline = time.monotonic() + min(max(listen_ms, 0), _EVALUATE_TIMEOUT_MS) / 1000.0
				continue

			if risk_tracker.handles(msg):
				command = risk_tracker.on_message(msg)
				if risk_tracker.events:
					return {"value": eval_value, "events": events + risk_tracker.events}
				if command is not None:
					ws.send(_json.dumps(command))
				continue

			method = msg.get("method")
			if method not in ("Network.webSocketFrameSent", "Network.webSocketFrameReceived"):
				continue
			frame = msg.get("params", {}).get("response", {})
			if frame.get("opcode") not in (1, 2):
				continue

			bs = _ws_frame_payload_bytes(frame)
			if len(bs) < 30:
				continue

			events.append(
				{
					"ts": time.time(),
					"kind": "ws_send" if method.endswith("Sent") else "ws_recv",
					"bytes": len(bs),
					"utf8_bits": _carve_utf8_bits(bs),
				}
			)


def _cdp_http_endpoint(endpoint: str) -> str | None:
	"""Convert a connected CDP endpoint to the HTTP base used by raw CDP calls."""
	if not isinstance(endpoint, str) or not endpoint:
		return None
	try:
		parsed = urlsplit(endpoint)
		port = parsed.port
	except ValueError:
		# 畸形端口（非数字 / 越界）不是可复用的 CDP 端点。
		return None
	# urlsplit 会把 scheme 归一为小写；这里按同一口径比较，避免 ``HTTP://``
	# 通过连接校验后却转换失败，导致共享 CDP 保护与裸 CDP 回退失效。
	scheme = parsed.scheme.lower()
	if scheme in {"http", "https"}:
		return endpoint.rstrip("/")
	if scheme not in {"ws", "wss"} or not parsed.hostname:
		return None
	http_scheme = "https" if scheme == "wss" else "http"
	host = parsed.hostname
	if ":" in host:
		host = f"[{host}]"
	port_text = f":{port}" if port is not None else ""
	return f"{http_scheme}://{host}{port_text}"
