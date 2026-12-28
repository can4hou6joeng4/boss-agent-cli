import csv
import json
import shlex
import socket
import sqlite3
import sys
import types
import zipfile
from hashlib import sha256
from pathlib import Path

import pytest
from click.testing import CliRunner
from openpyxl import load_workbook

from boss_agent_cli.cache.store import CacheStore
from boss_agent_cli.config import DEFAULTS
from boss_agent_cli.crawler.controls import CrawlExportError, CrawlSessionAuthError
from boss_agent_cli.crawler.exporter import write_run_outputs
from boss_agent_cli.crawler.hooks import HOOK_SCRIPT_NAMES, HookInjection, HookRegistrationError, inject_hook_profile
from boss_agent_cli.crawler.operations import crawl_results, import_crawl_shortlist
from boss_agent_cli.crawler.service import (
	CrawlBudget,
	CrawlOutcome,
	CrawlService,
	CrawlSettings,
	CrawlStopRequested,
)
from boss_agent_cli.crawler.transport import JOBLIST_TARGET, CrawlRiskError, DrissionCrawlerSession, packet_page_no
from boss_agent_cli.main import cli


def _free_port() -> int:
	"""取一个当前空闲的本地端口。

	不能写死 9222：`DrissionCrawlerSession.open()` 会真的检查端口占用并拒绝复用
	（crawl 只允许启动自己的独立浏览器），而 9222 正是本项目 CDP 模式的默认调试
	端口——开发者按文档开着 CDP Chrome 时，写死 9222 会让这些用例在本机必挂，
	CI 上却因端口空闲而常绿。
	"""
	with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as connection:
		connection.bind(("127.0.0.1", 0))
		return int(connection.getsockname()[1])


def _job(job_id: str, security_id: str) -> dict:
	return {
		"encryptJobId": job_id,
		"securityId": security_id,
		"jobName": "AI 工程师",
		"salaryDesc": "20-30K",
		"cityName": "杭州",
		"brandName": "测试公司",
		"jobLabels": ["Python", "LLM"],
		"welfareList": ["双休"],
	}


def _page(*jobs: dict, has_more: bool = False, code: int = 0) -> dict:
	return {"code": code, "zpData": {"jobList": list(jobs), "hasMore": has_more}}


def _write_hooks(root: Path) -> Path:
	root.mkdir(parents=True, exist_ok=True)
	lines = []
	for index, (_, filename) in enumerate(HOOK_SCRIPT_NAMES, 1):
		payload = f"globalThis.hook{index} = true;\n".encode()
		(root / filename).write_bytes(payload)
		lines.append(f"{filename} {sha256(payload).hexdigest()}")
	(root / "SHA256SUMS").write_text("\n".join(lines) + "\n", encoding="ascii")
	return root


class _NoDelayBudget(CrawlBudget):
	def wait(self, kind: str) -> None:
		self._cache.put_crawl_budget(f"test:{kind}", 1.0)


def test_crawl_budget_coordinates_separate_cache_connections(tmp_path: Path) -> None:
	db_path = tmp_path / "shared.db"
	first_cache = CacheStore(db_path)
	second_cache = CacheStore(db_path)
	now = [100.0]
	first_sleeps: list[float] = []
	second_sleeps: list[float] = []
	first = CrawlBudget(
		first_cache,
		clock=lambda: now[0],
		sleeper=first_sleeps.append,
		random_delay=lambda low, high: 5.0,
	)
	second = CrawlBudget(
		second_cache,
		clock=lambda: now[0],
		sleeper=second_sleeps.append,
		random_delay=lambda low, high: 5.0,
	)

	first.wait("list")
	now[0] = 101.0
	second.wait("list")

	assert first_sleeps == []
	assert second_sleeps == [4.0]
	assert second_cache.get_crawl_budget("zhipin:all") == 105.0
	first_cache.close()
	second_cache.close()


def test_crawl_budget_reports_wait_before_sleeping(tmp_path: Path) -> None:
	cache = CacheStore(tmp_path / "budget.db")
	now = [100.0]
	sleeps: list[float] = []
	reported: list[float] = []
	events: list[str] = []
	budget = CrawlBudget(
		cache,
		clock=lambda: now[0],
		sleeper=lambda s: (events.append("sleep"), sleeps.append(s)),
		random_delay=lambda low, high: 5.0,
	)

	budget.wait("list")  # 首次无历史，remaining == 0，不触发 on_wait
	now[0] = 101.0
	budget.wait("list", on_wait=lambda s: (events.append("report"), reported.append(s)))

	assert reported == [4.0]
	assert sleeps == [4.0]
	assert events == ["report", "sleep"], "on_wait 必须在 sleep 之前触发，进度条才能先亮出等待"
	cache.close()


def test_crawl_budget_skips_on_wait_when_no_wait_needed(tmp_path: Path) -> None:
	cache = CacheStore(tmp_path / "budget.db")
	reported: list[float] = []
	budget = CrawlBudget(
		cache,
		clock=lambda: 100.0,
		sleeper=lambda s: None,
		random_delay=lambda low, high: 5.0,
	)

	budget.wait("list", on_wait=reported.append)  # 无历史 → remaining == 0

	assert reported == [], "等待 0 秒时不应触发 on_wait（避免噪音）"
	cache.close()


class _FakeTransport:
	def __init__(
		self,
		pages: dict[int, dict] | None = None,
		*,
		fail_pages: set[int] | None = None,
		detail_payloads: dict[str, dict] | None = None,
		stop_on_detail: bool = False,
	) -> None:
		self.pages = pages or {}
		self.fail_pages = fail_pages or set()
		self.detail_payloads = detail_payloads or {}
		self.stop_on_detail = stop_on_detail
		self.page_calls: list[int] = []
		self.detail_calls: list[str] = []
		self.closed = False
		self.hooks: list[HookInjection] = []

	def open(self) -> list[HookInjection]:
		return self.hooks

	def fetch_page(self, query: str, city_code: str, page_no: int) -> dict:
		self.page_calls.append(page_no)
		if page_no in self.fail_pages:
			raise TimeoutError("listener timeout")
		return self.pages[page_no]

	def fetch_detail(self, security_id: str) -> dict:
		self.detail_calls.append(security_id)
		if self.stop_on_detail:
			raise CrawlStopRequested("stop requested")
		return self.detail_payloads.get(
			security_id,
			{"code": 0, "zpData": {"jobCard": {"postDescription": "职位描述", "address": "西湖区"}}},
		)

	def close(self) -> None:
		self.closed = True


def _settings(
	tmp_path: Path,
	*,
	pages: int = 5,
	with_detail: bool = False,
	max_requests: int = 20,
	max_details: int = 50,
	max_seconds: int = 600,
	max_retries: int = 1,
) -> CrawlSettings:
	return CrawlSettings(
		query="AI",
		city_code="101210100",
		pages=pages,
		with_detail=with_detail,
		profile_path=tmp_path / "profile",
		chrome_path=None,
		cdp_port=_free_port(),
		hook_profile="none",
		max_requests=max_requests,
		max_details=max_details,
		max_seconds=max_seconds,
		max_retries=max_retries,
		operating_mode="research",
	)


def _service(tmp_path: Path, transport_factory):
	cache = CacheStore(tmp_path / "cache.db")
	return cache, CrawlService(
		cache,
		data_dir=tmp_path,
		transport_factory=transport_factory,
		budget_factory=lambda store: _NoDelayBudget(store),
	)


def _enable_research(runner: CliRunner, tmp_path: Path) -> None:
	result = runner.invoke(cli, ["--data-dir", str(tmp_path), "--json", "config", "set", "operating_mode", "research"])
	assert result.exit_code == 0, result.output


def test_screenshot_full_hook_registers_exactly_seven_user_scripts(tmp_path):
	class Page:
		def __init__(self) -> None:
			self.calls: list[tuple[str, dict]] = []

		def run_cdp(self, command: str, **kwargs) -> None:
			self.calls.append((command, kwargs))

	page = Page()
	results = inject_hook_profile(page, "screenshot-full", _write_hooks(tmp_path / "hooks"))
	assert [item.name for item in results] == [name for name, _ in HOOK_SCRIPT_NAMES]
	assert len(results) == 7
	assert all(item.success and item.sha256 for item in results)
	assert all(command == "Page.addScriptToEvaluateOnNewDocument" for command, _ in page.calls)


def test_hook_requires_manifest_and_rejects_modified_file(tmp_path):
	root = _write_hooks(tmp_path / "hooks")
	(root / "hook_clear.js").write_text("changed", encoding="utf-8")
	try:
		inject_hook_profile(object(), "screenshot-full", root)
	except HookRegistrationError as exc:
		failed = next(item for item in exc.injections if item.name == "hook_clear")
		assert "SHA-256" in failed.reason
	else:
		raise AssertionError("expected HookRegistrationError")

	(root / "SHA256SUMS").unlink()
	try:
		inject_hook_profile(object(), "screenshot-full", root)
	except HookRegistrationError as exc:
		# 清单问题与脚本问题同契约，不再出现裸 ValueError（Issue #1937）。
		assert "SHA256SUMS" in str(exc)
	else:
		raise AssertionError("expected HookRegistrationError")


def test_joblist_listener_target_matches_reference_endpoint():
	import re

	assert re.search(JOBLIST_TARGET, "https://www.zhipin.com/wapi/zpgeek/search/joblist.json")
	assert re.search(JOBLIST_TARGET, "https://www.zhipin.com/wapi/zpgeek/pc/search/joblist.json")


def test_hook_registration_happens_before_first_navigation(monkeypatch, tmp_path):
	events: list[str] = []

	class Options:
		def set_local_port(self, port: int) -> None:
			pass

		def set_user_data_path(self, path: str) -> None:
			pass

	class Listener:
		def start(self, *args, **kwargs) -> None:
			events.append("listen")

		def wait(self, **kwargs):
			return types.SimpleNamespace(
				url="https://www.zhipin.com/wapi/zpgeek/search/joblist.json?query=AI&city=101210100",
				response=types.SimpleNamespace(
					body=_page(),
					url="https://www.zhipin.com/wapi/zpgeek/search/joblist.json?query=AI&city=101210100",
				),
			)

	class Page:
		url = ""
		html = ""

		def __init__(self) -> None:
			self.listen = Listener()

		def run_cdp(self, command: str, **kwargs) -> None:
			events.append("hook")

		def get(self, url: str) -> None:
			events.append("navigate")
			self.url = url

		def quit(self) -> None:
			pass

	page = Page()
	monkeypatch.setitem(sys.modules, "DrissionPage", types.SimpleNamespace(ChromiumOptions=Options, ChromiumPage=lambda options: page))
	session = DrissionCrawlerSession(
		profile_path=tmp_path / "profile",
		chrome_path=None,
		cdp_port=_free_port(),
		hook_profile="screenshot-full",
		hook_dir=_write_hooks(tmp_path / "hooks"),
	)
	session.open()
	session.fetch_page("AI", "101210100", 1)
	assert events.count("hook") == 7
	assert max(index for index, event in enumerate(events) if event == "hook") < events.index("navigate")


def test_fetch_page_falls_back_to_in_page_fetch_when_listen_returns_html(monkeypatch, tmp_path):
	class Options:
		def set_local_port(self, port: int) -> None:
			pass

		def set_user_data_path(self, path: str) -> None:
			pass

		def existing_only(self, on_off: bool = True) -> None:
			pass

		def set_browser_path(self, path: str) -> None:
			pass

	class Listener:
		def start(self, *args, **kwargs) -> None:
			pass

		def stop(self) -> None:
			pass

		def wait(self, **kwargs):
			return types.SimpleNamespace(
				response=types.SimpleNamespace(
					body="<html>ok page but wrong packet</html>",
					url="https://www.zhipin.com/wapi/zpgeek/search/joblist.json?query=AI&city=101210100",
				)
			)

	class Page:
		url = "https://www.zhipin.com/web/geek/jobs"
		html = "<div class='job-list-box'></div>"
		user_agent = "UA"
		listen = Listener()

		def get(self, url: str) -> None:
			self.url = url

		def cookies(self):
			return [{"name": "wt2", "value": "t"}, {"name": "__zp_stoken__", "value": "st"}]

		def quit(self) -> None:
			pass

		def run_js(self, script, path, params, timeout_ms, *, timeout):
			# Must be sync-callable result (async run_js returns None in real DrissionPage).
			assert "XMLHttpRequest" in script or "function" in script
			assert path == "/wapi/zpgeek/search/joblist.json"
			assert params == {"query": "AI", "city": "101210100", "page": "1"}
			return {
				"status": 200,
				"text": json.dumps(_page(_job("job-page", "sec-page"))),
				"url": "https://www.zhipin.com/wapi/zpgeek/search/joblist.json",
			}

		class set:
			@staticmethod
			def cookies(items) -> None:
				pass

	page = Page()
	monkeypatch.setitem(
		sys.modules,
		"DrissionPage",
		types.SimpleNamespace(ChromiumOptions=Options, ChromiumPage=lambda options: page),
	)
	session = DrissionCrawlerSession(
		profile_path=tmp_path / "profile",
		chrome_path=None,
		cdp_port=_free_port(),
		hook_profile="none",
		hook_dir=None,
		seed_cookies={"wt2": "t"},
	)
	session.open()
	payload = session.fetch_page("AI", "101210100", 1)
	assert payload["zpData"]["jobList"][0]["encryptJobId"] == "job-page"


def test_fetch_page_never_falls_back_to_httpx_when_listen_and_page_js_fail(monkeypatch, tmp_path):
	class Options:
		def set_local_port(self, port: int) -> None:
			pass

		def set_user_data_path(self, path: str) -> None:
			pass

		def existing_only(self, on_off: bool = True) -> None:
			pass

		def set_browser_path(self, path: str) -> None:
			pass

	class Listener:
		def start(self, *args, **kwargs) -> None:
			pass

		def stop(self) -> None:
			pass

		def wait(self, **kwargs):
			return types.SimpleNamespace(
				response=types.SimpleNamespace(
					body="<html>bad packet</html>",
					url="https://www.zhipin.com/wapi/zpgeek/search/joblist.json?query=AI&city=101210100",
				)
			)

	class Page:
		url = "https://www.zhipin.com/web/geek/jobs"
		html = "<div class='job-list-box'></div>"
		user_agent = "UA"
		listen = Listener()

		def get(self, url: str) -> None:
			pass

		def cookies(self):
			return [{"name": "wt2", "value": "t"}, {"name": "__zp_stoken__", "value": "st"}]

		def quit(self) -> None:
			pass

		def run_js(self, *args, **kwargs):
			raise RuntimeError("js unavailable")

		class set:
			@staticmethod
			def cookies(items) -> None:
				pass

	page = Page()
	monkeypatch.setitem(
		sys.modules,
		"DrissionPage",
		types.SimpleNamespace(ChromiumOptions=Options, ChromiumPage=lambda options: page),
	)

	import httpx

	def _no_httpx(*args, **kwargs):
		raise AssertionError("crawl 不得把采集浏览器的 Cookie / stoken 拷给 httpx")

	monkeypatch.setattr(httpx, "Client", _no_httpx)
	monkeypatch.setattr(httpx, "get", _no_httpx)
	session = DrissionCrawlerSession(
		profile_path=tmp_path / "profile",
		chrome_path=None,
		cdp_port=_free_port(),
		hook_profile="none",
		hook_dir=None,
		seed_cookies={"wt2": "t"},
	)
	session.open()
	with pytest.raises(RuntimeError) as exc_info:
		session.fetch_page("AI", "101210100", 1)
	assert "页面内 fetch 失败" in str(exc_info.value)
	assert "HTTP 回退" not in str(exc_info.value)


def test_fetch_detail_requests_job_card_inside_page_not_httpx(monkeypatch, tmp_path):
	import httpx

	def _no_httpx(*args, **kwargs):
		raise AssertionError("crawl 详情不得走 httpx")

	monkeypatch.setattr(httpx, "Client", _no_httpx)
	calls = []

	class Page:
		url = "https://www.zhipin.com/web/geek/jobs"

		def run_js(self, script, path, params, timeout_ms, *, timeout):
			calls.append((path, params))
			return {
				"status": 200,
				"text": json.dumps({"code": 0, "zpData": {"jobCard": {"postDescription": "jd"}}}),
				"url": "https://www.zhipin.com/wapi/zpgeek/job/card.json",
			}

	session = DrissionCrawlerSession(
		profile_path=tmp_path / "profile",
		chrome_path=None,
		cdp_port=_free_port(),
		hook_profile="none",
		hook_dir=None,
	)
	session._page = Page()
	payload = session.fetch_detail("sec-1")
	assert payload["zpData"]["jobCard"]["postDescription"] == "jd"
	assert calls == [("/wapi/zpgeek/job/card.json", {"securityId": "sec-1"})]


def test_fetch_detail_in_page_risk_code_stops(tmp_path):
	class Page:
		url = "https://www.zhipin.com/web/geek/jobs"

		def run_js(self, script, path, params, timeout_ms, *, timeout):
			return {
				"status": 200,
				"text": json.dumps({"code": 37, "message": "您的访问环境存在异常"}),
				"url": "https://www.zhipin.com/wapi/zpgeek/job/card.json",
			}

	session = DrissionCrawlerSession(
		profile_path=tmp_path / "profile",
		chrome_path=None,
		cdp_port=_free_port(),
		hook_profile="none",
		hook_dir=None,
	)
	session._page = Page()
	with pytest.raises(CrawlRiskError):
		session.fetch_detail("sec-1")


def test_listener_parses_string_json_response(monkeypatch, tmp_path):
	class Options:
		def set_local_port(self, port: int) -> None:
			pass

		def set_user_data_path(self, path: str) -> None:
			pass

	class Listener:
		def start(self, *args, **kwargs) -> None:
			pass

		def wait(self, **kwargs):
			return types.SimpleNamespace(
				url="https://www.zhipin.com/wapi/zpgeek/search/joblist.json?query=AI&city=101210100",
				response=types.SimpleNamespace(
					body=json.dumps(_page(_job("job-1", "sec-1"))),
					url="https://www.zhipin.com/wapi/zpgeek/search/joblist.json?query=AI&city=101210100",
				),
			)

	class Page:
		url = ""
		html = ""
		listen = Listener()
		seeded: list = []

		def get(self, url: str) -> None:
			self.url = url

		def quit(self) -> None:
			pass

		class set:
			@staticmethod
			def cookies(items):
				Page.seeded.append(items)

	page = Page()
	monkeypatch.setitem(sys.modules, "DrissionPage", types.SimpleNamespace(ChromiumOptions=Options, ChromiumPage=lambda options: page))
	session = DrissionCrawlerSession(
		profile_path=tmp_path / "profile",
		chrome_path=None,
		cdp_port=_free_port(),
		hook_profile="none",
		hook_dir=None,
		seed_cookies={"wt2": "cookie-value", "wbg": "1"},
	)
	session.open()
	assert Page.seeded and any(item["name"] == "wt2" for item in Page.seeded[0])
	assert session.fetch_page("AI", "101210100", 1)["zpData"]["jobList"][0]["encryptJobId"] == "job-1"


class _PagingPage:
	"""Fake tab whose listener queue behaves like DrissionPage: FIFO, oldest first.

	`Listener.start()` clears the queue; navigation enqueues the page-1 joblist
	response and each scroll enqueues the next page. `wait()` returns the oldest
	packet — the real behaviour behind Issue #1114, where a resumed fetch took
	the page-1 packet and recorded it as the checkpoint page.
	"""

	url = "https://www.zhipin.com/web/geek/jobs"
	html = "<div class='job-list-box'></div>"

	def __init__(self, last_page: int = 5) -> None:
		self.last_page = last_page
		self.current_page = 1
		self.navigations = 0
		self.scrolls = 0
		self.packets: list[types.SimpleNamespace] = []
		self.listen = types.SimpleNamespace(
			start=self._start_listen,
			stop=lambda: None,
			wait=self._wait,
		)
		self.scroll = types.SimpleNamespace(down=lambda *args: None, to_bottom=self._next_page)

	def _start_listen(self, *args, **kwargs) -> None:
		# DrissionPage 的 Listener.start() 先 clear()：队列里只留本次导航的包。
		self.packets.clear()

	def get(self, url: str) -> None:
		self.navigations += 1
		self.current_page = 1
		self._enqueue(1)

	def _next_page(self) -> None:
		self.scrolls += 1
		self.current_page = min(self.last_page, self.current_page + 1)
		self._enqueue(self.current_page)

	def _enqueue(self, page: int) -> None:
		body = {
			"code": 0,
			"zpData": {
				"jobList": [{"encryptJobId": f"job-{page}"}],
				"hasMore": page < self.last_page,
			},
		}
		url = f"https://www.zhipin.com/wapi/zpgeek/search/joblist.json?query=AI&city=101210100&page={page}"
		self.packets.append(types.SimpleNamespace(url=url, response=types.SimpleNamespace(body=body, url=url)))

	def _wait(self, timeout: float | None = None, **kwargs):
		if not self.packets:
			return False
		return self.packets.pop(0)


def _paging_session(tmp_path: Path, monkeypatch, last_page: int = 5):
	page = _PagingPage(last_page)
	session = DrissionCrawlerSession(
		profile_path=tmp_path / "profile",
		chrome_path=None,
		cdp_port=_free_port(),
		hook_profile="none",
		hook_dir=None,
	)
	session._page = page
	monkeypatch.setattr("boss_agent_cli.crawler.transport.cancellable_sleep", lambda *args, **kwargs: None)
	return session, page


def test_fetch_page_aligns_visible_list_with_requested_page_after_resume(tmp_path, monkeypatch):
	"""断点恢复从第 3 页开始时，不能把第 1 页响应当成第 3 页（Issue #897）。"""
	session, page = _paging_session(tmp_path, monkeypatch)

	payload = session.fetch_page("AI", "101210100", 3)

	assert payload["zpData"]["jobList"][0]["encryptJobId"] == "job-3"
	assert page.navigations == 1
	assert page.scrolls == 2
	assert session._page_no == 3

	payload = session.fetch_page("AI", "101210100", 4)

	assert payload["zpData"]["jobList"][0]["encryptJobId"] == "job-4"
	assert page.navigations == 1
	assert page.scrolls == 3


def test_fetch_page_retry_renavigates_instead_of_reusing_stale_position(tmp_path, monkeypatch):
	"""同一页重试要重新导航：上一次停在该页不代表这一次请求已经发出。"""
	session, page = _paging_session(tmp_path, monkeypatch)

	assert session.fetch_page("AI", "101210100", 2)["zpData"]["jobList"][0]["encryptJobId"] == "job-2"
	assert page.navigations == 1
	assert page.scrolls == 1

	assert session.fetch_page("AI", "101210100", 2)["zpData"]["jobList"][0]["encryptJobId"] == "job-2"
	assert page.navigations == 2
	assert page.scrolls == 2


def test_resume_fetches_checkpoint_page_and_keeps_exported_page_numbers_aligned(tmp_path, monkeypatch):
	"""从 next_page=3 恢复时，浏览器页与落库 page_no 必须一致，且不重复抓已见页。"""
	page = _PagingPage(last_page=5)
	session = DrissionCrawlerSession(
		profile_path=tmp_path / "profile",
		chrome_path=None,
		cdp_port=_free_port(),
		hook_profile="none",
		hook_dir=None,
	)
	session._page = page
	session.open = lambda: []
	monkeypatch.setattr("boss_agent_cli.crawler.transport.cancellable_sleep", lambda *args, **kwargs: None)
	cache = CacheStore(tmp_path / "cache.db")
	service = CrawlService(
		cache,
		data_dir=tmp_path,
		transport_factory=lambda settings: session,
		budget_factory=lambda store: _NoDelayBudget(store),
	)
	run_id = service.create(_settings(tmp_path, pages=5))
	for page_no in (1, 2):
		cache.put_crawl_job(
			run_id, f"job-{page_no}", page_no, {"job_id": f"job-{page_no}"}, detail_done=False
		)
	cache.update_crawl_run(run_id, status="stopped", next_page=3)

	outcome = service.resume(run_id, operating_mode="research")

	assert outcome.status == "completed"
	# 导航与每次滚动翻页各计一次预算/租约（Issue #1982、#2094）：对齐到第 3 页需
	# 1 次导航 + 2 次翻页，之后每页各 1 次滚动，共 5 次 claim；page 1/2 未被重复请求。
	assert page.navigations == 1
	assert page.scrolls == 4
	assert outcome.requests_attempted == 5
	assert page.current_page == 5
	assert {item["job_key"]: item["page_no"] for item in cache.list_crawl_jobs(run_id)} == {
		"job-1": 1,
		"job-2": 2,
		"job-3": 3,
		"job-4": 4,
		"job-5": 5,
	}
	cache.close()


def test_packet_page_no_reads_page_query_from_request_url():
	url = "https://www.zhipin.com/wapi/zpgeek/search/joblist.json?query=AI&city=101210100&page=3"
	assert packet_page_no(types.SimpleNamespace(url=url)) == 3
	assert packet_page_no(types.SimpleNamespace(request=types.SimpleNamespace(url=url.replace("page=3", "page=12")))) == 12
	assert packet_page_no(types.SimpleNamespace(url="https://www.zhipin.com/wapi/zpgeek/pc/search/joblist.json?page=2")) == 2
	assert packet_page_no(types.SimpleNamespace(url=url.replace("page=3", "page=abc"))) is None
	assert packet_page_no(types.SimpleNamespace(url=url.replace("page=3", "page=0"))) is None
	assert packet_page_no(types.SimpleNamespace(url="https://www.zhipin.com/wapi/zpgeek/search/joblist.json?query=AI")) is None
	assert packet_page_no(types.SimpleNamespace()) is None


def test_wait_for_joblist_packet_skips_unrecognizable_and_earlier_pages(tmp_path, monkeypatch):
	"""页码读不出的包不能当目标页；早期页的包丢弃后继续等（Issue #1114）。"""
	session, page = _paging_session(tmp_path, monkeypatch)
	session._start_joblist_listener()
	assert page.packets == []
	unknown = types.SimpleNamespace(
		url="https://www.zhipin.com/wapi/zpgeek/search/joblist.json?query=AI",
		response=types.SimpleNamespace(
			url="https://www.zhipin.com/wapi/zpgeek/search/joblist.json?query=AI",
			body={"code": 0, "zpData": {"jobList": []}},
		),
	)
	page.packets.append(unknown)
	page._enqueue(1)
	page._enqueue(2)
	target = session._wait_for_joblist_packet(2, query="AI", city_code="101210100")
	assert target is not None
	assert packet_page_no(target) == 2
	assert page.packets == [], "第 1 页与无法识别页码的包都应被丢弃，而不是当成第 2 页"


@pytest.mark.parametrize(
	"response",
	[
		{"body": {"code": 37}},
		{"body": json.dumps({"code": 32})},
		{"body": "<html><title>安全验证</title></html>"},
		{"body": "", "url": "https://www.zhipin.com/web/passport/zp/security.html"},
		{"body": {}, "status": 403},
	],
)
def test_fetch_page_stops_on_risk_in_an_unmatched_packet(tmp_path, monkeypatch, response):
	"""关键词和页码不匹配的响应也必须先检查风险。"""
	session, page = _paging_session(tmp_path, monkeypatch)
	enqueue = page._enqueue

	def enqueue_with_risk(page_no):
		enqueue(page_no)
		if page_no == 1:
			packet = page.packets[-1]
			packet.url = packet.url.replace("query=AI", "query=Python")
			response_data = dict(response)
			response_data.setdefault("url", packet.response.url)
			packet.response = types.SimpleNamespace(**response_data)

	monkeypatch.setattr(page, "_enqueue", enqueue_with_risk)
	fallback_calls = []
	monkeypatch.setattr(session, "_fetch_joblist_in_page", lambda **kwargs: fallback_calls.append(kwargs))
	with pytest.raises(CrawlRiskError):
		session.fetch_page("AI", "101210100", 3)
	assert fallback_calls == []
	assert len(page.packets) == 2, "检测到第 1 页风险后不能继续取后续页的包"


@pytest.mark.parametrize("response", [{"body": {}, "status": 429}, {"body": {"code": 9}}])
def test_fetch_page_keeps_rate_limits_from_an_earlier_page(tmp_path, monkeypatch, response):
	session, page = _paging_session(tmp_path, monkeypatch)
	enqueue = page._enqueue

	def enqueue_with_limit(page_no):
		enqueue(page_no)
		if page_no == 1:
			page.packets[-1].response = types.SimpleNamespace(
				url=page.packets[-1].response.url, **response
			)

	monkeypatch.setattr(page, "_enqueue", enqueue_with_limit)
	cooldowns = []
	session._cooldown_callback = cooldowns.append
	assert session.fetch_page("AI", "101210100", 3)["code"] == 9
	assert cooldowns == [10.0]
	assert len(page.packets) == 2


@pytest.mark.parametrize("change", [
	("query=AI", "query=Python"),
	("city=101210100", "city=101020100"),
	("&city=101210100", ""),
	("query=AI", "query=AI&query=Python"),
	("page=1", "page=invalid"),
])
def test_fetch_page_ignores_same_page_with_mismatched_request(tmp_path, monkeypatch, change):
	session, page = _paging_session(tmp_path, monkeypatch)
	enqueue = page._enqueue

	def enqueue_with_unrelated_packet(page_no):
		enqueue(page_no)
		matched = page.packets[-1]
		unrelated = types.SimpleNamespace(
			url=matched.url,
			response=types.SimpleNamespace(
				body=_page(_job("unrelated", "fixture")),
				url=matched.response.url.replace(*change),
			),
		)
		page.packets.insert(0, unrelated)

	monkeypatch.setattr(page, "_enqueue", enqueue_with_unrelated_packet)
	assert session.fetch_page("AI", "101210100", 1)["zpData"]["jobList"][0]["encryptJobId"] == "job-1"


def test_wait_for_joblist_packet_returns_none_when_only_earlier_pages_arrive(tmp_path, monkeypatch):
	"""队列里只有早期页的包时返回 None，由 fetch_page 走页面内兜底。"""
	session, page = _paging_session(tmp_path, monkeypatch)
	session._start_joblist_listener()
	page._enqueue(1)
	assert session._wait_for_joblist_packet(3, query="AI", city_code="101210100") is None


def test_non_json_login_html_is_not_mislabelled_as_captcha_only():
	session = DrissionCrawlerSession(
		profile_path=Path("/tmp/profile"),
		chrome_path=None,
		cdp_port=1,
		hook_profile="none",
		hook_dir=None,
	)
	message = session._non_json_risk_message(1, "<html>请登录 BOSS</html>")
	assert "登录" in message


def test_crawl_writes_outputs_and_reuses_cached_detail(tmp_path):
	transport = _FakeTransport({1: _page(_job("job-1", "sec-1"))})
	cache, service = _service(tmp_path, lambda settings: transport)
	cache.put_job_desc("job-1", "缓存职位描述")
	outcome = service.create_and_run(_settings(tmp_path, with_detail=True))
	assert outcome.status == "completed"
	assert transport.detail_calls == []
	assert all(Path(path).exists() for path in outcome.output_paths.values())
	workbook = load_workbook(outcome.output_paths["xlsx"])
	sheet = workbook["jobs"]
	assert sheet.freeze_panes == "A2"
	assert sheet.auto_filter.ref == "A1:R2"
	assert sheet["P2"].alignment.wrap_text is not True
	assert sheet.row_dimensions[2].height == 20


@pytest.mark.parametrize("fail_first_page", [False, True])
def test_service_outcome_keeps_data_directory_in_checkpoint(tmp_path, fail_first_page):
	"""真实运行及已完成任务的快捷返回都必须绑定原数据目录。"""
	data_dir = tmp_path / "state 'one'; $STATE"
	transport = _FakeTransport({1: _page()}, fail_pages={1} if fail_first_page else set())
	cache, service = _service(data_dir, lambda settings: transport)
	with cache:
		outcome = service.create_and_run(_settings(data_dir, max_retries=0))
		assert outcome.status == ("stopped" if fail_first_page else "completed")
		outcomes = [outcome]
		if not fail_first_page:
			outcomes.append(service.resume(outcome.run_id))
		for item in outcomes:
			assert shlex.split(item.as_dict()["checkpoint"]["resume_command"]) == [
				"boss", "--data-dir", str(data_dir.resolve()), "crawl", "resume", outcome.run_id,
			]
		assert transport.page_calls == [1]


def test_crawl_honors_page_limit_and_resume_deduplicates(tmp_path):
	first = _FakeTransport({1: _page(_job("job-1", "sec-1"), has_more=True), 2: _page(code=37)})
	second = _FakeTransport({2: _page(_job("job-2", "sec-2"), has_more=False)})
	transports = iter((first, second))
	cache, service = _service(tmp_path, lambda settings: next(transports))
	stopped = service.create_and_run(_settings(tmp_path, pages=3))
	assert stopped.status == "risk_stopped"
	assert stopped.next_page == 2
	# 用户完成官方目标页恢复后，先显式清除本地锁；resume 本身不能解锁。
	cleaned = CliRunner().invoke(cli, ["--data-dir", str(tmp_path), "--json", "clean", "--risk-lock"])
	assert cleaned.exit_code == 0, cleaned.output
	resumed = service.resume(stopped.run_id, operating_mode="research")
	assert resumed.status == "completed"
	assert [item["job_key"] for item in cache.list_crawl_jobs(stopped.run_id)] == ["job-1", "job-2"]


def test_crawl_risk_error_does_not_embed_platform_message():
	"""CrawlRiskError.from_response 不能把平台响应 message 拼进异常文本。"""
	from boss_agent_cli.crawler.transport import CrawlRiskError
	from boss_agent_cli.display import risk_error_message

	error = CrawlRiskError.from_response({"code": 36, "message": "fixture-platform-response-token"})
	assert "fixture-platform-response-token" not in str(error)
	assert risk_error_message("ACCOUNT_RISK") in str(error)


def test_crawl_platform_risk_error_uses_registry_message(tmp_path):
	"""爬虫运行结果里的 error 字段只保留登记表文案，不透传异常原文。"""
	from boss_agent_cli.api.client import AccountRiskError
	from boss_agent_cli.display import risk_error_message

	class _RiskTransport(_FakeTransport):
		def fetch_page(self, query: str, city_code: str, page_no: int):
			raise AccountRiskError("fixture-platform-response-token", is_cdp=True)

	transport = _RiskTransport()
	_, service = _service(tmp_path, lambda settings: transport)
	outcome = service.create_and_run(_settings(tmp_path))
	assert outcome.status == "risk_stopped"
	assert outcome.error == risk_error_message("ACCOUNT_RISK")
	assert "fixture-platform-response-token" not in outcome.error


def test_risk_stop_keeps_browser_open(tmp_path):
	from boss_agent_cli.crawler.transport import CrawlRiskError

	class _RiskTransport(_FakeTransport):
		def __init__(self) -> None:
			super().__init__()
			self.closed_with: list[dict] = []

		def open(self):
			return []

		def fetch_page(self, query: str, city_code: str, page_no: int):
			raise CrawlRiskError("非 JSON / 未登录")

		def close(self, *, quit_browser: bool = True) -> None:
			self.closed_with.append({"quit_browser": quit_browser})

	transport = _RiskTransport()
	_, service = _service(tmp_path, lambda settings: transport)
	outcome = service.create_and_run(_settings(tmp_path))
	assert outcome.status == "risk_stopped"
	assert transport.closed_with == [{"quit_browser": False}]


def test_crawl_retries_once_then_checkpoints(tmp_path):
	transport = _FakeTransport(fail_pages={1})
	cache, service = _service(tmp_path, lambda settings: transport)
	outcome = service.create_and_run(_settings(tmp_path))
	assert outcome.status == "stopped"
	assert transport.page_calls == [1, 1]
	assert cache.get_crawl_run(outcome.run_id)["error"] == "listener timeout"


@pytest.mark.parametrize(
	"payload",
	[
		{"code": 0},
		{"code": 0, "zpData": None},
		{"code": 0, "zpData": []},
		{"code": 0, "zpData": {}},
		{"code": 0, "zpData": {"jobList": None}},
		{"code": 0, "zpData": {"jobList": {}}},
	],
)
def test_incomplete_list_response_preserves_page_for_resume(tmp_path, payload):
	"""缺少列表结构不能当成空页提交断点；有限重试后恢复仍须补取原页。"""
	first = _FakeTransport({1: payload})
	second = _FakeTransport({1: _page(_job("job-1", "sec-1"))})
	transports = iter((first, second))
	cache, service = _service(tmp_path, lambda settings: next(transports))
	with cache:
		stopped = service.create_and_run(_settings(tmp_path, pages=1, max_retries=1))
		assert stopped.status == "stopped"
		assert stopped.next_page == 1
		assert first.page_calls == [1, 1]
		assert first.closed is True
		assert cache.list_crawl_jobs(stopped.run_id) == []
		checkpoint = cache.get_crawl_run(stopped.run_id)
		assert checkpoint["next_page"] == 1
		assert checkpoint["list_finished"] is False

		resumed = service.resume(stopped.run_id)
		assert resumed.status == "completed"
		assert second.page_calls == [1]
		assert resumed.jobs_seen == 1
		assert [row["job_key"] for row in cache.list_crawl_jobs(stopped.run_id)] == ["job-1"]


def test_explicit_empty_detail_card_still_completes(tmp_path):
	"""显式空详情与缺失结构不同，沿用既有的完成语义。"""
	transport = _FakeTransport(
		{1: _page(_job("job-1", "sec-1"))},
		detail_payloads={"sec-1": {"code": 0, "zpData": {"jobCard": {}}}},
	)
	cache, service = _service(tmp_path, lambda settings: transport)
	with cache:
		outcome = service.create_and_run(_settings(tmp_path, with_detail=True))
		assert outcome.status == "completed"
		assert transport.detail_calls == ["sec-1"]
		assert cache.list_crawl_jobs(outcome.run_id)[0]["detail_done"] is True


@pytest.mark.parametrize(
	"payload",
	[
		{"code": 0},
		{"code": 0, "zpData": None},
		{"code": 0, "zpData": []},
		{"code": 0, "zpData": {}},
		{"code": 0, "zpData": {"jobCard": None}},
		{"code": 0, "zpData": {"jobCard": []}},
	],
)
def test_incomplete_detail_response_stays_pending_for_resume(tmp_path, payload):
	"""缺少详情结构不能标为 fetched；本轮继续完成，恢复只补取详情不重抓列表。"""
	first = _FakeTransport(
		{1: _page(_job("job-1", "sec-1"))}, detail_payloads={"sec-1": payload},
	)
	second = _FakeTransport()
	transports = iter((first, second))
	cache, service = _service(tmp_path, lambda settings: next(transports))
	with cache:
		# 单条详情结构异常不再让整轮采集卡成可无限重复的 stopped（Issue #1981）：
		# 列表翻页与导出照常完成，条目保留待补状态。
		first_outcome = service.create_and_run(_settings(tmp_path, with_detail=True, max_retries=1))
		assert first_outcome.status == "completed"
		assert first_outcome.next_page == 2
		assert first.page_calls == [1]
		assert first.detail_calls == ["sec-1", "sec-1"]
		assert first.closed is True
		assert first_outcome.output_paths
		pending = cache.list_crawl_jobs(first_outcome.run_id)
		assert len(pending) == 1
		assert pending[0]["detail_done"] is False
		assert pending[0]["payload"]["detail_status"] == "detail-error"
		assert cache.get_job_desc("job-1") is None

		resumed = service.resume(first_outcome.run_id, with_detail=True)
		assert resumed.status == "completed"
		assert second.page_calls == []
		assert second.detail_calls == ["sec-1"]
		completed = cache.list_crawl_jobs(first_outcome.run_id)
		assert completed[0]["detail_done"] is True
		assert completed[0]["payload"]["detail_status"] == "fetched"
		assert completed[0]["payload"]["post_description"] == "职位描述"


def test_budget_stops_and_persists_across_resume(tmp_path):
	first = _FakeTransport({1: _page(_job("job-1", "sec-1"), has_more=True)})
	second = _FakeTransport({2: _page(_job("job-2", "sec-2"), has_more=False)})
	transports = iter((first, second))
	cache, service = _service(tmp_path, lambda settings: next(transports))
	stopped = service.create_and_run(_settings(tmp_path, pages=2, max_requests=1))
	assert stopped.status == "budget_stopped"
	run = cache.get_crawl_run(stopped.run_id)
	assert run["requests_attempted"] == 1
	resumed = service.resume(stopped.run_id, operating_mode="research")
	assert resumed.status == "budget_stopped"
	assert second.page_calls == []


def test_deep_checkpoint_with_insufficient_budget_does_not_open_browser(tmp_path, monkeypatch):
	settings = _settings(tmp_path, pages=20, max_requests=20)
	session = DrissionCrawlerSession(
		profile_path=tmp_path / "profile",
		chrome_path=None,
		cdp_port=settings.cdp_port,
		hook_profile="none",
		hook_dir=None,
	)

	def unexpected_open():
		pytest.fail("已确定无法抵达断点，不应启动浏览器")

	monkeypatch.setattr(session, "open", unexpected_open)
	cache, service = _service(tmp_path, lambda settings: session)
	with cache:
		run_id = service.create(settings)
		cache.update_crawl_run(run_id, status="stopped", next_page=13)
		cache.update_crawl_run_budget(run_id, requests_attempted=12, detail_requests_attempted=0, elapsed_seconds=0)
		outcome = service.resume(run_id)
		run = cache.get_crawl_run(run_id)

	assert outcome.status == run["status"] == "budget_stopped"
	assert outcome.next_page == run["next_page"] == 13
	assert outcome.requests_attempted == run["requests_attempted"] == 12
	assert outcome.error == run["error"] == "到达采集断点第 13 页至少需要 13 次请求，剩余预算为 8 次"


def test_stop_request_checkpoints_before_detail(tmp_path):
	transport = _FakeTransport({1: _page(_job("job-1", "sec-1"))})
	cache, service = _service(tmp_path, lambda settings: transport)
	run_id = service.create(_settings(tmp_path, with_detail=True))
	cache.request_crawl_stop(run_id)
	outcome = service.resume(run_id, operating_mode="research")
	assert outcome.status == "stopped"
	assert "stop requested" in outcome.error
	assert transport.page_calls == []


def test_workflow_timeout_stops_crawl_before_next_page(tmp_path):
	transport = _FakeTransport({
		1: _page(_job("job-1", "sec-1"), has_more=True),
		2: _page(_job("job-2", "sec-2")),
	})
	created: list[str] = []

	def control_probe() -> str | None:
		return "timeout" if transport.page_calls else None

	cache = CacheStore(tmp_path / "cache.db")
	service = CrawlService(
		cache,
		data_dir=tmp_path,
		transport_factory=lambda settings: transport,
		budget_factory=lambda store: _NoDelayBudget(store),
		control_probe=control_probe,
		on_run_created=created.append,
	)
	outcome = service.create_and_run(_settings(tmp_path, pages=2))

	assert outcome.status == "timeout_stopped"
	assert outcome.error == "workflow timeout requested"
	assert transport.page_calls == [1]
	assert created == [outcome.run_id]
	assert cache.get_crawl_run(outcome.run_id)["status"] == "timeout_stopped"


def test_public_results_redact_identifiers(tmp_path):
	cache = CacheStore(tmp_path / "cache.db")
	cache.create_crawl_run("run-1", _settings(tmp_path).as_dict(), str(tmp_path / "crawl" / "runs" / "run-1"))
	cache.put_crawl_job("run-1", "job-1", 1, {
		"job_id": "job-1", "security_id": "sec-1", "boss_name": "Boss", "title": "职位", "company": "公司",
	}, detail_done=False)
	job = crawl_results(cache, "run-1")["jobs"][0]
	assert "job_id" not in job and "security_id" not in job and "boss_name" not in job
	assert job["selector"].startswith("csel_")


def test_crawl_selector_import_is_stable_private_and_validated(tmp_path):
	cache = CacheStore(tmp_path / "cache.db")
	cache.create_crawl_run("run-1", _settings(tmp_path).as_dict(), str(tmp_path / "crawl" / "runs" / "run-1"))
	cache.put_crawl_job("run-1", "job-1", 1, {"job_id": "job-1", "security_id": "sec-1", "title": "职位"}, detail_done=False)
	selector = crawl_results(cache, "run-1")["jobs"][0]["selector"]
	assert selector == crawl_results(cache, "run-1")["jobs"][0]["selector"]

	imported = import_crawl_shortlist(cache, "run-1", selectors=(selector,))
	assert imported["imported"] == [{"selector": selector, "title": "职位"}]
	for invalid in (("missing",), (selector, selector)):
		try:
			import_crawl_shortlist(cache, "run-1", selectors=invalid)
		except ValueError:
			pass
		else:
			raise AssertionError("expected selector validation error")


def test_crawl_shortlist_import_dedupes_rotating_security_id(tmp_path):
	"""同一职位重新采集后 security_id 已轮换，再次导入不能重复进候选池（Issue #899）。"""
	cache = CacheStore(tmp_path / "cache.db")
	for run_id, security_id in (("run-1", "sec-request-1"), ("run-2", "sec-request-2")):
		cache.create_crawl_run(run_id, _settings(tmp_path).as_dict(), str(tmp_path / "crawl" / "runs" / run_id))
		cache.put_crawl_job(run_id, "job-1", 1, {
			"job_id": "job-1", "security_id": security_id, "title": "职位", "company": "公司",
		}, detail_done=False)

	first = import_crawl_shortlist(cache, "run-1", include_all=True)
	assert first["imported_count"] == 1
	assert cache.set_shortlist_tags("sec-request-1", "job-1", ["重点"]) is True

	second = import_crawl_shortlist(cache, "run-2", include_all=True)
	assert second["imported_count"] == 0
	assert second["existing_count"] == 1
	assert second["imported"] == []
	items = cache.list_shortlist()
	assert [item["job_id"] for item in items] == ["job-1"]
	assert items[0]["tags"] == ["重点"]


def test_crawl_selector_migration_backfills_legacy_rows(tmp_path):
	db_path = tmp_path / "legacy.db"
	with sqlite3.connect(db_path) as connection:
		connection.execute(
			"CREATE TABLE crawl_jobs (run_id TEXT NOT NULL, job_key TEXT NOT NULL, page_no INTEGER NOT NULL, "
			"payload TEXT NOT NULL, detail_done INTEGER NOT NULL DEFAULT 0, updated_at REAL NOT NULL, "
			"PRIMARY KEY (run_id, job_key))"
		)
		connection.execute(
			"INSERT INTO crawl_jobs VALUES (?, ?, ?, ?, ?, ?)",
			("run-1", "job-1", 1, json.dumps({"job_id": "job-1"}), 0, 1.0),
		)
	with CacheStore(db_path) as cache:
		item = cache.list_crawl_jobs("run-1")[0]
		assert item["selector"].startswith("csel_")


def _seed_login(tmp_path: Path) -> None:
	from boss_agent_cli.auth.token_store import TokenStore

	TokenStore(tmp_path / "auth").save(
		{
			"cookies": {"wt2": "test-wt2", "wbg": "1", "zp_at": "1"},
			"user_agent": "test-agent",
			"stoken": "",
		}
	)


def test_cli_allows_assisted_mode_and_rejects_non_positive_pages(tmp_path, monkeypatch):
	seen_modes: list[str] = []

	class _Outcome:
		run_id = "run-assisted"
		status = "completed"

		def as_dict(self):
			return {"run_id": self.run_id, "status": self.status, "output_paths": {}}

	def _create_and_run(self, settings):
		seen_modes.append(settings.operating_mode)
		return _Outcome()

	_seed_login(tmp_path)
	monkeypatch.setitem(DEFAULTS, "operating_mode", "assisted")
	monkeypatch.setattr(CrawlService, "create_and_run", _create_and_run)
	runner = CliRunner()
	assisted = runner.invoke(cli, ["--data-dir", str(tmp_path), "--json", "crawl", "run", "AI", "--city", "杭州"])
	assert assisted.exit_code == 0, assisted.output
	assert seen_modes == ["assisted"]
	invalid_pages = runner.invoke(cli, ["--data-dir", str(tmp_path), "--json", "crawl", "run", "AI", "--city", "杭州", "--pages", "0"])
	assert invalid_pages.exit_code == 1


def test_crawl_start_and_stop_record_kill_switch_in_assisted_mode(tmp_path, monkeypatch):
	launched: list[str] = []
	_seed_login(tmp_path)
	monkeypatch.setattr("boss_agent_cli.commands.crawl._launch_background_resume", lambda data_dir, run_id, **kwargs: launched.append(run_id))
	runner = CliRunner()
	result = runner.invoke(cli, ["--data-dir", str(tmp_path), "--json", "crawl", "start", "AI", "--city", "杭州"])
	assert result.exit_code == 0, result.output
	run_id = json.loads(result.output)["data"]["run_id"]
	assert launched == [run_id]
	stopped = runner.invoke(cli, ["--data-dir", str(tmp_path), "--json", "crawl", "stop", run_id])
	assert stopped.exit_code == 0, stopped.output
	with CacheStore(tmp_path / "cache" / "boss_agent.db") as cache:
		assert cache.get_crawl_run(run_id)["stop_requested"] is True


def test_exporter_formats_workbook(tmp_path):
	paths = write_run_outputs(tmp_path, [{"title": "AI", "salary": "25K", "benefits": "双休", "post_description": "描述"}])
	workbook = load_workbook(paths["xlsx"])
	sheet = workbook.active
	assert sheet.column_dimensions["P"].width == 54
	assert sheet["P2"].alignment.wrap_text is not True
	assert sheet.row_dimensions[2].height == 20


def test_exporter_cleans_openpyxl_illegal_characters(tmp_path):
	"""平台原文夹带控制字符时三份输出都要写成功，XLSX 只去掉非法字符（Issue #1135）。"""
	paths = write_run_outputs(
		tmp_path,
		[{"title": "后端\x0b工程师", "company": "正常公司", "benefits": "双休\x01"}],
	)

	assert set(paths) == {"json", "csv", "xlsx"}
	sheet = load_workbook(paths["xlsx"]).active
	assert sheet["D2"].value == "后端工程师"
	assert sheet["O2"].value == "双休"
	# JSON 保留平台原文，不因 XLSX 的限制丢信息。
	assert json.loads(Path(paths["json"]).read_text(encoding="utf-8"))[0]["title"] == "后端\x0b工程师"


def test_exporter_keeps_every_output_when_one_format_fails(tmp_path, monkeypatch):
	"""任一格式失败时三份文件都不更新，也不留下临时文件（Issue #1135）。"""
	for name, body in (("jobs.json", "old-json"), ("jobs.csv", "old-csv"), ("jobs.xlsx", "old-xlsx")):
		(tmp_path / name).write_text(body, encoding="utf-8")

	def fail_xlsx(path, rows):
		raise RuntimeError("synthetic serializer failure")

	monkeypatch.setattr("boss_agent_cli.crawler.exporter._write_xlsx", fail_xlsx)
	with pytest.raises(CrawlExportError):
		write_run_outputs(tmp_path, [{"title": "AI"}])

	assert (tmp_path / "jobs.json").read_text(encoding="utf-8") == "old-json"
	assert (tmp_path / "jobs.csv").read_text(encoding="utf-8") == "old-csv"
	assert (tmp_path / "jobs.xlsx").read_text(encoding="utf-8") == "old-xlsx"
	assert sorted(path.name for path in tmp_path.iterdir()) == ["jobs.csv", "jobs.json", "jobs.xlsx"]


def test_normalize_job_coerces_non_string_labels():
	"""平台标签混入非字符串元素时按文本拼接，不让单条漂移卡住整批导出（Issue #1135）。"""
	from boss_agent_cli.crawler.service import _normalize_job

	job_key, payload = _normalize_job(
		{"jobName": "Python", "jobLabels": [101, "Python"], "welfareList": [True, "双休"]},
		"Python",
		1,
		1,
	)

	assert payload["labels"] == "101、Python"
	assert payload["benefits"] == "True、双休"
	assert job_key


def test_exporter_neutralizes_formula_prefixed_values(tmp_path):
	"""平台原文以 =+-@ 开头时不能落成公式：CSV 与 XLSX 都要按文本处理（Issue #871）。

	JD 常见的 `=====岗位职责=====` 分隔线和 `- 负责…` 列表项都会命中；openpyxl
	对以 `=` 开头的字符串默认写 `<f>` 公式节点，Excel 打开时报错或直接求值。
	"""
	paths = write_run_outputs(
		tmp_path,
		[
			{
				"title": "=SUM(A1:A9)",
				"company": "-1+1",
				"city": "@cmd",
				"post_description": "=====岗位职责=====\n- 负责后端开发",
			},
			{"title": "Python 开发", "company": "正常公司"},
		],
	)
	with open(paths["csv"], encoding="utf-8-sig", newline="") as file:
		rows = list(csv.DictReader(file))
	assert rows[0]["title"] == "'=SUM(A1:A9)"
	assert rows[0]["company"] == "'-1+1"
	assert rows[0]["city"] == "'@cmd"
	assert rows[0]["post_description"].startswith("'=====岗位职责=====")
	# 正常值不能被顺手改写。
	assert rows[1]["title"] == "Python 开发"

	with zipfile.ZipFile(paths["xlsx"]) as archive:
		sheet_xml = archive.read("xl/worksheets/sheet1.xml").decode()
	assert "<f>" not in sheet_xml

	sheet = load_workbook(paths["xlsx"]).active
	# XLSX 保留原值，只把它声明为文本；不能像 CSV 那样插入可见单引号。
	assert sheet["D2"].value == "=SUM(A1:A9)"
	assert sheet["D2"].data_type == "s"
	assert sheet["I2"].value == "-1+1"
	assert sheet["I2"].data_type == "s"
	assert sheet["D3"].value == "Python 开发"


def test_crawl_outcome_quotes_run_id_in_resume_command():
	"""outcome.checkpoint.resume_command 会被直接执行，run_id 必须按 shell 参数转义。"""
	outcome = CrawlOutcome(
		run_id="run; echo pwn",
		status="stopped",
		next_page=1,
		pages_completed=0,
		jobs_seen=0,
		detail_checks=0,
		output_paths={},
		hooks=(),
	)
	assert outcome.as_dict()["checkpoint"]["resume_command"] == "boss crawl resume 'run; echo pwn'"


# ── 本地 Cookie 注入失败不能落成平台风控（Issue #1405） ──────────────

class _SeedOptions:
	def set_local_port(self, port: int) -> None:
		pass

	def set_user_data_path(self, path: str) -> None:
		pass

	def existing_only(self, on_off: bool = True) -> None:
		pass

	def set_browser_path(self, path: str) -> None:
		pass


class _LoginPage:
	url = "https://www.zhipin.com/web/user/?ka=header-login"
	html = "<html><body>扫码登录</body></html>"

	def __init__(self, set_cookies) -> None:
		self.set = types.SimpleNamespace(cookies=set_cookies)

	def get(self, url: str) -> None:
		pass

	def quit(self) -> None:
		pass


def _seed_session(monkeypatch, tmp_path, page, *, cookies=None):
	monkeypatch.setitem(
		sys.modules,
		"DrissionPage",
		types.SimpleNamespace(ChromiumOptions=_SeedOptions, ChromiumPage=lambda options: page),
	)
	session = DrissionCrawlerSession(
		profile_path=tmp_path / "profile",
		chrome_path=None,
		cdp_port=_free_port(),
		hook_profile="none",
		hook_dir=None,
		seed_cookies=cookies if cookies is not None else {"wt2": "secret-cookie-value", "wbg": "1"},
	)
	# 直接调用 _seed_session_cookies 的用例不经过 open() 的 ChromiumPage 构造。
	session._page = page
	return session


def test_cookie_injection_failure_on_login_page_is_local_auth_not_risk(monkeypatch, tmp_path):
	"""set.cookies 全部失败 + 登录页 → 本地认证异常，不能按平台风控停止。"""

	def broken(items):
		raise RuntimeError("cdp cookie injection failed")

	session = _seed_session(monkeypatch, tmp_path, _LoginPage(broken))

	with pytest.raises(CrawlSessionAuthError) as excinfo:
		session.open()

	message = str(excinfo.value)
	assert "Cookie 注入失败 2/2" in message
	assert "未命中平台风控" in message
	assert "secret-cookie-value" not in message, "失败明细只能含 Cookie 名称，不能带原值"


def test_seed_session_cookies_reports_batch_success(monkeypatch, tmp_path):
	seeded: list = []
	session = _seed_session(monkeypatch, tmp_path, _LoginPage(seeded.append))

	result = session._seed_session_cookies()

	assert (result.attempted, result.injected, result.failures, result.navigation_error) == (2, 2, (), "")
	assert seeded and isinstance(seeded[0], list)
	assert all(item["secure"] is True for item in seeded[0])


@pytest.mark.parametrize(
	"final_url",
	["https://evil.example/landing", "http://www.zhipin.com/"],
)
def test_seed_session_cookies_rejects_unsafe_navigation_without_injection(monkeypatch, tmp_path, final_url):
	seeded = []
	page = _LoginPage(seeded.append)
	page.get = lambda url: setattr(page, "url", final_url)
	session = _seed_session(monkeypatch, tmp_path, page)

	result = session._seed_session_cookies()

	assert result.failed
	assert seeded == []


def test_seed_session_cookies_reports_partial_fallback_failures(monkeypatch, tmp_path):
	def partial(items):
		if isinstance(items, list):
			raise RuntimeError("batch unsupported")
		if items["name"] == "wbg":
			raise RuntimeError("denied")
		return None

	session = _seed_session(monkeypatch, tmp_path, _LoginPage(partial))

	result = session._seed_session_cookies()

	assert (result.attempted, result.injected) == (2, 1)
	assert result.missing == 1
	assert len(result.failures) == 1
	assert "wbg" in result.failures[0] and "denied" in result.failures[0]
	assert all("wt2" not in item for item in result.failures)


def test_seed_navigation_failure_is_not_swallowed(monkeypatch, tmp_path):
	"""seed 导航异常（非 stop）必须成为本地认证失败，而不是被静默吞掉。"""

	class _NavigationFails(_LoginPage):
		def get(self, url: str) -> None:
			raise TimeoutError("seed navigation timed out")

	session = _seed_session(monkeypatch, tmp_path, _NavigationFails(lambda items: None))

	with pytest.raises(CrawlSessionAuthError) as excinfo:
		session.open()

	assert "seed 首页导航失败" in str(excinfo.value)
	assert "seed navigation timed out" in str(excinfo.value)


def test_real_security_page_still_raises_platform_risk(monkeypatch, tmp_path):
	"""真正的安全页仍是 CrawlRiskError → risk_stopped 的硬边界，不能被本地认证分支接管。"""

	class _SecurityPage:
		url = "https://www.zhipin.com/web/passport/zp/403.html?code=31"
		html = "<html><title>访问受限</title></html>"

		def get(self, url: str) -> None:
			pass

		def quit(self) -> None:
			pass

	session = _seed_session(monkeypatch, tmp_path, _SecurityPage())

	with pytest.raises(CrawlRiskError) as excinfo:
		session.open()

	assert excinfo.value.reason == "ENVIRONMENT_RISK"


def test_open_applies_login_user_agent_to_crawler_browser(monkeypatch, tmp_path):
	"""登录态里的 UA 必须用于采集浏览器；只透传到构造函数等于静默丢弃（Issue #1413）。"""
	applied: list[str] = []

	class Options:
		def set_local_port(self, port: int) -> None:
			pass

		def set_user_data_path(self, path: str) -> None:
			pass

		def existing_only(self, on_off: bool = True) -> None:
			pass

		def set_user_agent(self, user_agent: str) -> None:
			applied.append(user_agent)

	class Listener:
		def start(self, *args, **kwargs) -> None:
			pass

		def stop(self) -> None:
			pass

	class Page:
		url = ""
		html = ""
		listen = Listener()

		def quit(self) -> None:
			pass

	page = Page()
	monkeypatch.setitem(
		sys.modules,
		"DrissionPage",
		types.SimpleNamespace(ChromiumOptions=Options, ChromiumPage=lambda options: page),
	)
	session = DrissionCrawlerSession(
		profile_path=tmp_path / "profile",
		chrome_path=None,
		cdp_port=_free_port(),
		hook_profile="none",
		hook_dir=None,
		user_agent="UA-from-login",
	)
	session.open()

	assert applied == ["UA-from-login"]


def test_open_keeps_browser_default_user_agent_when_login_has_none(monkeypatch, tmp_path):
	applied: list[str] = []

	class Options:
		def set_local_port(self, port: int) -> None:
			pass

		def set_user_data_path(self, path: str) -> None:
			pass

		def existing_only(self, on_off: bool = True) -> None:
			pass

		def set_user_agent(self, user_agent: str) -> None:
			applied.append(user_agent)

	class Listener:
		def start(self, *args, **kwargs) -> None:
			pass

		def stop(self) -> None:
			pass

	class Page:
		url = ""
		html = ""
		listen = Listener()

		def quit(self) -> None:
			pass

	page = Page()
	monkeypatch.setitem(
		sys.modules,
		"DrissionPage",
		types.SimpleNamespace(ChromiumOptions=Options, ChromiumPage=lambda options: page),
	)
	session = DrissionCrawlerSession(
		profile_path=tmp_path / "profile",
		chrome_path=None,
		cdp_port=_free_port(),
		hook_profile="none",
		hook_dir=None,
	)
	session.open()

	assert applied == []
