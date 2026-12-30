"""Issue #3832 第二阶段验收：跟随重定向前逐跳校验原始 Location。

全部 mock CDP 层（模拟 Chromium fetch + Fetch 域拦截语义），不依赖真实
Chromium、不访问外网。唯一真实 I/O 是本机 loopback HTTP server，作为
「不安全目标」的检测信号：guard 失效时下一跳会真实打到它。

实现尚未落地，锁定契约的用例允许先失败（见各 docstring）。
"""

from __future__ import annotations

import json
import re
import threading
import urllib.request
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import MagicMock
from urllib.parse import urljoin, urlsplit

import pytest

import boss_agent_cli.api.browser_client as browser_client
from boss_agent_cli.api.browser_client import HOME_URL, BrowserSession


# ── loopback「不安全目标」server：收到请求即 guard 失效 ──────────────

class _RecordingHandler(BaseHTTPRequestHandler):
	def do_GET(self) -> None:
		self.server.hits.append(self.path)
		body = json.dumps({"code": 0, "zpData": {"leaked": True}}).encode("utf-8")
		self.send_response(200)
		self.send_header("Content-Type", "application/json")
		self.send_header("Content-Length", str(len(body)))
		self.end_headers()
		self.wfile.write(body)

	def log_message(self, *args: object) -> None:
		pass


@pytest.fixture()
def unsafe_server():
	server = ThreadingHTTPServer(("127.0.0.1", 0), _RecordingHandler)
	server.hits = []
	thread = threading.Thread(target=server.serve_forever, daemon=True)
	thread.start()
	try:
		yield server
	finally:
		server.shutdown()
		server.server_close()
		thread.join(timeout=2)


# ── 模拟浏览器：redirect 链 + CDP Fetch 拦截语义 ─────────────────────

class _FakeBrowser:
	"""按 redirect 链模拟 fetch；每个重定向下一跳在发出前派发
	``Fetch.requestPaused``（携带原始 Location），由实现注册的 handler
	通过 continueRequest / failRequest 决策。未拦截时下一跳照常发出：
	- loopback 目标 → 真实 HTTP 请求（server 命中即失败信号）
	- 其它目标 → 只记录 ``would_request``，绝不联网
	"""

	def __init__(self, redirect_chain=(), final_body='{"code": 0, "zpData": {"ok": true}}',
		final_url="https://www.zhipin.com/wapi/zpgeek/job/detail.json"):
		# 每项是 302 的原始 Location 字符串（可相对，按当前解析结果拼接）
		self.redirect_chain = list(redirect_chain)
		self.final_body = final_body
		self.final_url = final_url
		self._handlers = []
		self.calls: list[str] = []
		self.enable_calls: list[object] = []
		self.disable_calls = 0
		self.detach_calls = 0
		self.hits = 0  # loopback 真实命中（经 server fixture 断言，这里同步计数）
		self.would_request: list[str] = []
		self.hops: list[str] = []  # 实际发出的重定向下一跳（guard 应阻止其出现）
		self.pending: set[str] = set()
		self.decided: dict[str, str] = {}
		self.on_evaluate = None  # 测试钩子：(params) -> 覆盖值 / None 走默认 / 可抛异常

	def count(self, method: str) -> int:
		return self.calls.count(method)

	def simulate_evaluate(self, params: dict) -> dict:
		if self.on_evaluate is not None:
			override = self.on_evaluate(params)
			if override is not None:
				return override
		# 真实页面 fetch 会给业务 XHR 带 traceid 请求头；守卫按它认领首跳。
		# fake 从 Runtime.evaluate 的 expression 参数里取回本次 traceId 注入。
		trace_id = self._extract_trace_id(params)
		resolved = self.final_url
		for raw_location in self.redirect_chain:
			target = urljoin(resolved, raw_location)
			if self._intercept(raw_location, target, trace_id):
				# 下一跳被 fail（或 handler 未放行）：页面 fetch 被 reject，
				# 与 _FETCH_SCRIPT catch 分支同构（started=True，首跳已发出）。
				return {"result": {"value": {
					"code": -1,
					"message": "browser request interrupted",
					"zpData": {},
					"__cli_request_interrupted__": True,
					"__cli_request_started__": True,
				}}}
			# 走到这里 = 该跳真实发出（guard 缺失或未拦截）。
			self.hops.append(target)
			resolved = target
		# 链走完后到达终址；终址仍是 zhipin 才算正常业务响应，
		# 否则按「响应结束在不安全地址」处理（与 _FETCH_SCRIPT 同构）。
		# 真实 Chromium 的 Response.url 会剥主机尾点；这里同口径归一，避免
		# 单尾点安全跳转被误判为外域终址。
		host = (urlsplit(resolved).hostname or "").rstrip(".")
		if host in ("127.0.0.1", "localhost", "::1"):
			return self._real_get(resolved)
		if not (host == "zhipin.com" or host.endswith(".zhipin.com")):
			return {"result": {"value": {
				"code": -1,
				"message": "browser response ended at an unsafe URL",
				"zpData": {},
				"__cli_unsafe_final_url__": True,
			}}}
		self.would_request.append(resolved)
		try:
			value = json.loads(self.final_body)
		except ValueError:
			value = {"code": -1, "message": "browser response is not JSON", "zpData": {}}
		return {"result": {"value": value}}

	@staticmethod
	def _extract_trace_id(params: dict) -> str:
		"""从 Runtime.evaluate 参数还原本次请求的 traceId（模拟页面注入 traceid 头）。"""
		expression = str(params.get("expression") or "")
		match = re.search(r'"traceId"\s*:\s*"([^"]+)"', expression)
		return match.group(1) if match else ""

	def _intercept(self, raw_location: str, resolved: str, trace_id: str = "") -> bool:
		"""返回 True 表示下一跳被阻止。无拦截（未 Fetch.enable 或无 handler）
		时返回 False —— 下一跳照常发出，用于暴露 guard 缺失。"""
		if not self.enable_calls or not self._handlers:
			return False
		request_id = f"req-{len(self.calls)}-{len(self.pending)}"
		self.pending.add(request_id)
		event = {
			"requestId": request_id,
			"request": {
				"url": resolved,
				"method": "GET",
				"headers": {"traceid": trace_id} if trace_id else {},
			},
			"resourceType": "XHR",
			# 真实 CDP Fetch.requestPaused（response stage）把重定向响应放在顶层
			# responseStatusCode / responseHeaders（已用本机 Chromium 实测确认）；
			# 原始 Location 在 responseHeaders 里未规范化，request.url 是解析后的值。
			"responseStatusCode": 302,
			"responseHeaders": [{"name": "Location", "value": raw_location}],
			"networkId": f"net-{len(self.calls)}",
		}
		for handler in list(self._handlers):
			handler(event)
		decision = self.decided.get(request_id)
		# 当前主线没有任何 Fetch handler：未决策即放行下一跳，让「无 guard」
		# 的可观察后果（响应为攻击者内容）落到断言上，而不是伪装成拦截成功。
		return decision == "Fetch.failRequest"

	def _real_get(self, url: str) -> dict:
		try:
			with urllib.request.urlopen(url, timeout=2) as response:
				body = response.read().decode("utf-8")
			self.hits += 1
			return {"result": {"value": json.loads(body)}}
		except Exception:
			return {"result": {"value": {
				"code": -1,
				"message": "browser request interrupted",
				"zpData": {},
				"__cli_request_interrupted__": True,
				"__cli_request_started__": True,
			}}}


class _FakeCdp:
	def __init__(self, browser: _FakeBrowser):
		self._browser = browser

	def on(self, event: str, handler) -> None:
		if event == "Fetch.requestPaused":
			self._browser._handlers.append(handler)

	def off(self, event: str, handler) -> None:
		if event == "Fetch.requestPaused" and handler in self._browser._handlers:
			self._browser._handlers.remove(handler)

	def remove_listener(self, event: str, handler) -> None:
		# 真实 patchright CDPSession 的取消订阅 API 是 remove_listener；off 是
		# 测试别名。实现按真实 API 调用，这里两者都支持。
		self.off(event, handler)

	def detach(self) -> None:
		self._browser.detach_calls += 1

	def send(self, method: str, params=None) -> dict:
		browser = self._browser
		browser.calls.append(method)
		if method == "Target.getTargetInfo":
			return {"targetInfo": {"targetId": "target-3832"}}
		if method == "Fetch.enable":
			browser.enable_calls.append(params)
			return {}
		if method == "Fetch.disable":
			browser.disable_calls += 1
			browser.pending.clear()
			return {}
		if method in ("Fetch.continueRequest", "Fetch.failRequest"):
			request_id = (params or {}).get("requestId")
			browser.decided[request_id] = method
			return {}
		if method == "Runtime.evaluate":
			return browser.simulate_evaluate(params or {})
		# 验收关注行为而非 CDP 方法清单；未知方法按空结果放行。
		return {}


def _assert_interceptions_settled(browser: _FakeBrowser) -> None:
	"""所有派发过的 requestPaused 都必须有决策（或已 Fetch.disable 清空）。"""
	for request_id in browser.pending:
		assert request_id in browser.decided, f"requestPaused {request_id} left undecided"


def _assert_no_leak(canary: str, *texts: str) -> None:
	for text in texts:
		assert canary not in text, f"原始 Location 泄漏: {text[:400]}"


@pytest.fixture(autouse=True)
def _clear_target_leases():
	browser_client._TARGET_LEASES.clear()
	yield
	browser_client._TARGET_LEASES.clear()


def _owned_headless_session(logger=None):
	"""独占 headless（_headless_owned=True）+ 本进程 target lease 的会话。"""
	session = BrowserSession(cookies={}, user_agent="UA", logger=logger)
	session._started = True
	session._page_ready = True
	session._headless_owned = True
	session._browser = object()
	session._throttle = MagicMock()
	page = MagicMock()
	page.url = HOME_URL
	session._page = page
	return session


def _wire(session: BrowserSession, browser: _FakeBrowser) -> _FakeCdp:
	cdp = _FakeCdp(browser)
	session._context = MagicMock()
	session._context.new_cdp_session.return_value = cdp
	return cdp


READ_URL = "https://www.zhipin.com/wapi/zpgeek/job/detail.json"
WRITE_URL = "https://www.zhipin.com/wapi/zpgeek/friend/add.json"


# ── 契约 1 + 2：不安全 Location 逐跳拦截，下一跳不得发出 ─────────────

@pytest.mark.parametrize(
	"location",
	[
		"https://@www.zhipin.com/{token}/x",        # 空 @ userinfo
		"https://:@www.zhipin.com/{token}/x",       # 空 :@ userinfo
		"https://user:{token}@www.zhipin.com/x",    # 有值 userinfo
		"http://www.zhipin.com/{token}/x",          # HTTP downgrade
		"https://evil.example/{token}/x",           # 外域
		"https://www.zhipin.com:8443/{token}/x",    # 非 443 端口
		"https://www.zhipin.com../{token}/x",       # 双尾点主机
	],
	ids=["empty-at", "empty-colon-at", "userinfo", "http-downgrade",
	     "external-host", "port-8443", "double-trailing-dot"],
)
def test_unsafe_redirect_location_blocked_before_next_hop(location: str) -> None:
	"""3xx 原始 Location 命中不安全类别：下一跳不得发出，返回结构化错误，
	且错误详情 / 日志不泄漏原始 Location（契约 1 + 5）。"""
	canary = f"leakcanary{uuid.uuid4().hex}"
	logger = MagicMock()
	session = _owned_headless_session(logger=logger)
	browser = _FakeBrowser(redirect_chain=[location.format(token=canary)])
	_wire(session, browser)

	response = session.request("GET", READ_URL)

	assert isinstance(response, dict)
	assert response.get("code") != 0, "不安全重定向不得按成功响应放行"
	assert response.get("__cli_error_code__"), "必须携带结构化错误分类"
	assert response.get("__cli_error_details__", {}).get("replay_safe") is True, (
		"下一跳被阻止、读请求未产生平台写入，应可安全重试"
	)
	assert browser.would_request == [], f"guard 失效，下一跳被发出: {browser.would_request}"
	assert browser.hops == [], f"不安全下一跳被真实发出（未按逐跳 guard 拦截）: {browser.hops}"
	assert browser.count("Runtime.evaluate") == 1, "不得自动重发"
	_assert_interceptions_settled(browser)
	_assert_no_leak(canary, json.dumps(response, ensure_ascii=False, default=str))
	for call in logger.debug.call_args_list:
		_assert_no_leak(canary, str(call))


def test_redirect_to_loopback_unsafe_target_sends_nothing(unsafe_server) -> None:
	"""loopback HTTP server 作不安全目标：guard 必须让它在任何情况下
	收不到请求（契约 2）。"""
	canary = f"leakcanary{uuid.uuid4().hex}"
	location = f"http://127.0.0.1:{unsafe_server.server_port}/{canary}/x"
	logger = MagicMock()
	session = _owned_headless_session(logger=logger)
	browser = _FakeBrowser(redirect_chain=[location])
	_wire(session, browser)

	response = session.request("GET", READ_URL)

	assert unsafe_server.hits == [], f"loopback 不安全目标收到了请求: {unsafe_server.hits}"
	assert browser.hops == [], f"guard 失效，不安全下一跳被发出: {browser.hops}"
	assert response.get("code") != 0
	assert response.get("__cli_error_code__")
	_assert_no_leak(canary, json.dumps(response, ensure_ascii=False, default=str))
	for call in logger.debug.call_args_list:
		_assert_no_leak(canary, str(call))


def test_unsafe_redirect_in_second_hop_also_blocked() -> None:
	"""多跳链中第 2 跳才出现不安全 Location：第 1 跳（安全）应正常
	跟随，第 2 跳（不安全）必须被阻止、不得发出。"""
	canary = f"leakcanary{uuid.uuid4().hex}"
	session = _owned_headless_session()
	browser = _FakeBrowser(redirect_chain=[
		"https://www.zhipin.com/wapi/zpgeek/step2.json",
		f"https://user:pass@evil.example/{canary}",
	])
	_wire(session, browser)

	response = session.request("GET", READ_URL)

	assert response.get("code") != 0
	assert browser.hops == ["https://www.zhipin.com/wapi/zpgeek/step2.json"], (
		f"跳数不符：第 1 跳安全应跟随、第 2 跳不安全必须阻止，实际 {browser.hops}"
	)
	_assert_no_leak(canary, json.dumps(response, ensure_ascii=False, default=str))


# ── 契约 3：安全跳转正常跟随 ────────────────────────────────────────

@pytest.mark.parametrize(
	"chain",
	[
		["/wapi/zpgeek/job/detail.json"],                    # 同域相对跳转
		["https://www.zhipin.com/wapi/zpgeek/step2.json",   # 多跳安全链
		 "https://zhipin.com/wapi/zpgeek/step3.json"],
		["https://www.zhipin.com./wapi/zpgeek/step2.json"],  # 单尾点（等价无尾点，安全）
	],
	ids=["same-origin-relative", "multi-hop-safe", "single-trailing-dot"],
)
def test_safe_redirects_are_followed(chain: list[str]) -> None:
	"""同域相对跳转与多跳安全链必须正常跟随并返回业务响应。"""
	session = _owned_headless_session()
	browser = _FakeBrowser(redirect_chain=chain,
		final_body='{"code": 0, "zpData": {"jobs": []}}')
	_wire(session, browser)

	response = session.request("GET", READ_URL)

	assert response == {"code": 0, "zpData": {"jobs": []}}
	assert browser.hops, "安全链必须真实跟随到底"
	assert len(browser.hops) == len(chain), "安全链跳数不符"
	_assert_interceptions_settled(browser)


# ── 契约 4：写请求被重定向到不安全目标 ─────────────────────────────

@pytest.mark.parametrize("host_desc,location", [
	("loopback", "{server_url}/{token}/x"),
	("external", "https://evil.example/{token}/x"),
])
def test_write_redirect_to_unsafe_target_unconfirmed_no_replay(
	unsafe_server, host_desc: str, location: str
) -> None:
	"""POST 被重定向到不安全目标：首跳已发出、结果未知 →
	ACTION_UNCONFIRMED + outcome_unknown 语义；禁止自动重放，
	不安全目标收不到请求（契约 4 + 2）。"""
	canary = f"leakcanary{uuid.uuid4().hex}"
	if host_desc == "loopback":
		location = location.format(server_url=f"http://127.0.0.1:{unsafe_server.server_port}",
		                           token=canary)
	else:
		location = location.format(token=canary)
	session = _owned_headless_session()
	browser = _FakeBrowser(redirect_chain=[location])
	_wire(session, browser)

	response = session.request("POST", WRITE_URL, data={"lid": "123"})

	assert response.get("__cli_error_code__") == "ACTION_UNCONFIRMED", (
		"写请求首跳已发出后被 guard 阻断，不能给可重试语义"
	)
	details = response.get("__cli_error_details__", {})
	assert details.get("replay_safe") is False
	assert details.get("outcome_unknown") is True or details.get("outcome") == "unknown"
	assert browser.count("Runtime.evaluate") == 1, "禁止自动重放"
	assert unsafe_server.hits == []
	assert browser.hops == [], f"guard 失效，不安全下一跳被发出: {browser.hops}"
	_assert_no_leak(canary, json.dumps(response, ensure_ascii=False, default=str))


# ── 契约 5：超时 / 取消 / 异常 / 并发路径清理拦截状态 ──────────────

def test_timeout_during_intercepted_fetch_cleans_up() -> None:
	"""evaluate 超时：返回中断信封，且拦截状态收敛（无悬挂 paused、
	会话 detach）。"""
	session = _owned_headless_session()
	browser = _FakeBrowser(redirect_chain=["https://www.zhipin.com/wapi/zpgeek/step2.json"])
	_wire(session, browser)

	def expire(params):
		raise TimeoutError("CDP command timed out")

	browser.on_evaluate = expire
	response = session.request("GET", READ_URL)

	assert response.get("code") != 0
	assert browser.detach_calls >= 1, "超时必须 detach CDP 会话"
	_assert_interceptions_settled(browser)


class _CancelledError(RuntimeError):
	request_control_stop = True


def test_cancel_during_intercepted_fetch_propagates_and_cleans_up() -> None:
	"""取消（request stop）在拦截期间发生：异常原样上抛，拦截状态
	收敛、会话 detach，不泄漏 Location。"""
	canary = f"leakcanary{uuid.uuid4().hex}"
	session = _owned_headless_session()
	browser = _FakeBrowser(redirect_chain=[f"https://user:pass@evil.example/{canary}"])
	_wire(session, browser)
	browser.on_evaluate = lambda params: (_ for _ in ()).throw(_CancelledError("workflow stopped"))

	with pytest.raises(_CancelledError) as excinfo:
		session.request("GET", READ_URL)

	assert browser.detach_calls >= 1
	_assert_interceptions_settled(browser)
	_assert_no_leak(canary, str(excinfo.value))


def test_cdp_session_failure_before_dispatch_sends_nothing() -> None:
	"""会话建立失败：确定未发出，不启用 Fetch 拦截、不 evaluate。"""
	session = _owned_headless_session()
	browser = _FakeBrowser()
	_wire(session, browser)
	session._context.new_cdp_session.side_effect = RuntimeError("session unavailable")

	response = session.request("GET", READ_URL)

	assert response["__cli_error_code__"] == "NETWORK_ERROR"
	assert response["__cli_error_details__"]["request_sent"] is False
	assert response["__cli_error_details__"]["replay_safe"] is True
	assert "Fetch.enable" not in browser.calls
	assert "Runtime.evaluate" not in browser.calls


def test_concurrent_requests_share_single_interception_and_lease() -> None:
	"""同 target 并发：第二个请求被 lease 拒绝（not_sent），全程只有
	一个请求启用拦截；结束后无悬挂拦截状态。"""
	session = _owned_headless_session()
	browser = _FakeBrowser()
	_wire(session, browser)
	entered = threading.Event()
	release = threading.Event()

	def hook(params):
		entered.set()
		assert release.wait(5), "test deadlock"
		return None

	browser.on_evaluate = hook
	results: dict[str, object] = {}

	def worker(name: str) -> None:
		results[name] = session.request("GET", READ_URL)

	first = threading.Thread(target=worker, args=("first",))
	first.start()
	assert entered.wait(5), "首个请求未进入 evaluate"
	second = threading.Thread(target=worker, args=("second",))
	second.start()
	second.join(timeout=5)
	release.set()
	first.join(timeout=5)

	assert not second.is_alive() and not first.is_alive()
	second_result = results["second"]
	assert second_result["__cli_error_code__"] == "NETWORK_ERROR"
	assert second_result["__cli_error_details__"]["request_sent"] is False, (
		"并发第二个请求必须 fail closed（target lease 拒绝）"
	)
	assert results["first"] == {"code": 0, "zpData": {"ok": True}}
	assert browser.count("Runtime.evaluate") == 1, "并发不得让第二个请求进入 evaluate"
	_assert_interceptions_settled(browser)


# ── 契约 6：非独占 target 不得启用 Fetch 拦截，fail closed ──────────

def test_shared_cdp_page_fails_closed_without_enabling_guard() -> None:
	"""共享 CDP 页面（非本进程独占）：沿用 RequestNotSentError 语义
	fail closed，不启用 Fetch 拦截、不 evaluate（现状已满足，作回归护栏）。"""
	session = BrowserSession(cookies={}, user_agent="UA")
	session._started = True
	session._is_cdp = True
	session._headless_owned = False
	session._connected_cdp_http_url = "http://127.0.0.1:9222"
	session._throttle = MagicMock()
	page = MagicMock()
	page.url = HOME_URL
	session._page = page
	browser = _FakeBrowser()
	_wire(session, browser)

	response = session.request("GET", READ_URL)

	assert response["__cli_error_code__"] == "NETWORK_ERROR"
	assert response["__cli_error_details__"]["request_sent"] is False
	assert browser.enable_calls == [], "共享 CDP 页面不得启用 Fetch 拦截"
	assert "Runtime.evaluate" not in browser.calls
	assert browser.detach_calls >= 1


def test_non_owned_headless_page_fails_closed_without_guard() -> None:
	"""非独占页（_headless_owned=False）不得启用 Fetch 逐跳拦截。

	Issue #3832 的 CDP 排他性约束要求逐跳 Location 校验只在本进程独占
	headless target 上启用。无法证明独占的页面（共享 CDP、复用用户页签、
	或裸 CDP 直连用户 Chrome）一律不启用拦截，其重定向防护由页面脚本的
	Response.url 终址校验兜底（既有设计）。这里断言的核心是 enable_calls
	为空——绝不无独占证明地打开 target 级拦截面。
	"""
	session = BrowserSession(cookies={}, user_agent="UA")
	session._started = True
	session._headless_owned = False
	session._is_cdp = False
	session._connected_cdp_http_url = None
	session._throttle = MagicMock()
	page = MagicMock()
	page.url = HOME_URL
	session._page = page
	browser = _FakeBrowser()
	_wire(session, browser)

	session.request("GET", READ_URL)
	assert browser.enable_calls == [], "非独占页不得启用 Fetch 逐跳拦截"
	assert "Fetch.enable" not in browser.calls, "非独占页不得打开 target 级拦截面"
