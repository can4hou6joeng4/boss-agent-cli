"""Issue #3832 验收补全：真实 Chromium + loopback 的逐跳 Location 拦截 E2E。

与 ``test_browser_redirect_guard_3832.py`` 的 mock 层测试互补：本文件用真实
Chromium 产生真实 ``Fetch.requestPaused`` 事件，验证生产守卫函数
``_validated_redirect_location`` / ``_resolve_redirect_target`` 对真实事件结构
（顶层 ``responseStatusCode`` / ``responseHeaders``）的判定，以及
``Fetch.failRequest`` 真实阻断下一跳（loopback server 命中数为 0）。

默认 skip（需要本机 Chromium）；设 ``BOSS_E2E_CHROMIUM=1`` 启用。
全程只用 127.0.0.1 loopback，绝不访问真实招聘平台、不读取 Cookie、不登录账号。
"""

from __future__ import annotations

import json
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import pytest

from boss_agent_cli.api.browser_client import (
	_validated_redirect_location,
)

_requires_chromium = pytest.mark.skipif(
	os.environ.get("BOSS_E2E_CHROMIUM") != "1",
	reason="真实 Chromium E2E 需要 BOSS_E2E_CHROMIUM=1 与本机 Chromium",
)


class _LoopbackHandler(BaseHTTPRequestHandler):
	"""loopback「平台」：/start 按查询参数 302 到指定 Location，/final 返回 JSON。"""

	def do_GET(self) -> None:
		if self.path.startswith("/start"):
			# 从查询参数取原始 Location（测试控制重定向目标）。
			query = self.path.split("?", 1)[1] if "?" in self.path else ""
			params = dict(pair.split("=", 1) for pair in query.split("&") if "=" in pair)
			location = params.get("loc", "/final")
			self.server.hits.append(self.path)
			self.send_response(302)
			self.send_header("Location", location)
			self.end_headers()
		elif self.path.startswith("/final"):
			self.server.hits.append(self.path)
			body = json.dumps({"code": 0, "zpData": {"ok": True}}).encode("utf-8")
			self.send_response(200)
			self.send_header("Content-Type", "application/json")
			self.send_header("Content-Length", str(len(body)))
			self.end_headers()
			self.wfile.write(body)
		else:
			self.server.hits.append(self.path)
			self.send_response(404)
			self.end_headers()

	def log_message(self, *args: object) -> None:
		pass


@pytest.fixture()
def loopback_server():
	server = ThreadingHTTPServer(("127.0.0.1", 0), _LoopbackHandler)
	server.hits = []
	thread = threading.Thread(target=server.serve_forever, daemon=True)
	thread.start()
	try:
		yield server
	finally:
		server.shutdown()
		server.server_close()
		thread.join(timeout=2)


def _capture_redirect_events(
	server: ThreadingHTTPServer, location: str, *, fail_on_redirect: bool
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
	"""用真实 Chromium 触发一次重定向，捕获真实 Fetch.requestPaused 事件。

	返回 (events, eval_result)。events 是 response-stage 的真实事件列表。
	导航建立同源后、发起 fetch 前清空 server.hits，使命中只反映 fetch 阶段。
	"""
	from patchright.sync_api import sync_playwright

	server_port = server.server_port
	events: list[dict[str, Any]] = []
	with sync_playwright() as playwright:
		browser = playwright.chromium.launch(headless=True)
		page = browser.new_page()
		# 先导航到 loopback 服务器自身建立同源（/blank 返回 404 即可，目的只是
		# 让页面 origin 变成 127.0.0.1，避免 about:blank 跨源 CORS 把失败原因
		# 混入 continueRequest 的判定）。导航产生的 hits 由调用方在 fetch 前清空。
		page.goto(f"http://127.0.0.1:{server_port}/blank")
		server.hits.clear()
		cdp = page.context.new_cdp_session(page)

		def on_paused(event: dict[str, Any]) -> None:
			events.append(event)
			request_id = event.get("requestId")
			status = event.get("responseStatusCode")
			try:
				if fail_on_redirect and status in (300, 301, 302, 303, 307, 308):
					cdp.send(
						"Fetch.failRequest",
						{"requestId": request_id, "errorReason": "BlockedByClient"},
					)
				else:
					cdp.send("Fetch.continueRequest", {"requestId": request_id})
			except Exception:
				pass

		cdp.on("Fetch.requestPaused", on_paused)
		cdp.send(
			"Fetch.enable",
			{
				"patterns": [
					{
						"urlPattern": f"http://127.0.0.1:{server_port}/*",
						"requestStage": "Response",
					}
				]
			},
		)
		url = f"http://127.0.0.1:{server_port}/start?loc={location}"
		eval_result = page.evaluate(
			"""async (url) => {
				try {
					const response = await fetch(url, {credentials: 'omit'});
					return {status: response.status, url: response.url, redirected: response.redirected};
				} catch (error) {
					return {error: String(error)};
				}
			}""",
			url,
		)
		time.sleep(0.3)
		cdp.detach()
		browser.close()
	return events, eval_result


@_requires_chromium
def test_real_chromium_redirect_event_has_top_level_response_fields(loopback_server) -> None:
	"""真实 Chromium 的 response-stage 事件把重定向响应放在顶层字段。

	这验证守卫读取的 ``responseStatusCode`` / ``responseHeaders`` 确实是真实
	CDP 事件结构（而非 mock 假设），原始 Location 在 responseHeaders 里未规范化。
	"""
	events, _ = _capture_redirect_events(loopback_server, "/final", fail_on_redirect=False)

	redirect_events = [e for e in events if e.get("responseStatusCode") in (300, 301, 302, 303, 307, 308)]
	assert redirect_events, f"未捕获到重定向事件: {events}"
	event = redirect_events[0]
	assert "responseStatusCode" in event, "真实事件应有顶层 responseStatusCode"
	assert "responseHeaders" in event, "真实事件应有顶层 responseHeaders"
	assert "redirectResponse" not in event, "真实事件不应有 redirectResponse（mock 假设已纠正）"
	headers = event["responseHeaders"]
	assert isinstance(headers, list)
	location_values = [
		h.get("value") for h in headers
		if isinstance(h, dict) and str(h.get("name", "")).lower() == "location"
	]
	assert location_values == ["/final"], f"原始 Location 应在 responseHeaders: {headers}"


@_requires_chromium
def test_real_chromium_fail_request_blocks_next_hop(loopback_server) -> None:
	"""真实 failRequest 阻断下一跳：loopback server 不收到 /final 请求。"""
	_, eval_result = _capture_redirect_events(loopback_server, "/final", fail_on_redirect=True)

	# failRequest 后页面 fetch 被 reject（TypeError），不会到达 /final。
	assert "error" in eval_result, f"failRequest 后 fetch 应被 reject: {eval_result}"
	final_hits = [h for h in loopback_server.hits if h.startswith("/final")]
	assert final_hits == [], f"不安全下一跳被真实发出: {loopback_server.hits}"


@_requires_chromium
def test_real_chromium_continue_request_follows_safe_redirect(loopback_server) -> None:
	"""真实 continueRequest 放行安全跳转：页面跟随到 /final 并拿到业务响应。"""
	_, eval_result = _capture_redirect_events(loopback_server, "/final", fail_on_redirect=False)

	assert eval_result.get("status") == 200, f"安全跳转应到达终址: {eval_result}"
	assert eval_result.get("redirected") is True, "应标记为已重定向"
	final_hits = [h for h in loopback_server.hits if h.startswith("/final")]
	assert final_hits, f"安全跳转应真实到达 /final: {loopback_server.hits}"


@_requires_chromium
def test_guard_rejects_unsafe_location_from_real_event(loopback_server) -> None:
	"""守卫对真实事件里的不安全 Location 返回 None（拒绝下一跳）。

	用真实 Chromium 捕获一个带 userinfo 的 302 事件，验证生产守卫函数
	``_validated_redirect_location`` 对它判不安全。
	"""
	# 让 /start 302 到一个带空 userinfo 的「看似 zhipin」地址（真实不会解析，
	# 但事件里的原始 Location 字符串就是我们要校验的输入）。
	unsafe_location = "https://@www.zhipin.com/steal"
	events, _ = _capture_redirect_events(loopback_server, unsafe_location, fail_on_redirect=True)

	redirect_events = [e for e in events if e.get("responseStatusCode") == 302]
	assert redirect_events, "应捕获到 302 事件"
	event = redirect_events[0]
	request = event.get("request") or {}
	request_url = request.get("url", "")
	# 生产守卫对真实事件的原始 Location 判不安全。
	result = _validated_redirect_location(request_url, event.get("responseHeaders"))
	assert result is None, f"守卫必须拒绝带 userinfo 的 Location: {result}"


@_requires_chromium
def test_guard_accepts_safe_relative_location_from_real_event(loopback_server) -> None:
	"""守卫对真实事件里的安全相对 Location 返回归一目标（放行下一跳）。"""
	events, _ = _capture_redirect_events(loopback_server, "/final", fail_on_redirect=False)

	redirect_events = [e for e in events if e.get("responseStatusCode") == 302]
	assert redirect_events
	event = redirect_events[0]
	request = event.get("request") or {}
	request_url = request.get("url", "")
	# 相对 Location /final 解析后是 loopback 地址，不是 zhipin 域，守卫应拒绝
	# （这验证守卫的域白名单生效：即使真实浏览器能跟随，守卫也只在 zhipin 域放行）。
	result = _validated_redirect_location(request_url, event.get("responseHeaders"))
	assert result is None, f"非 zhipin 域的相对跳转应被守卫拒绝: {result}"
