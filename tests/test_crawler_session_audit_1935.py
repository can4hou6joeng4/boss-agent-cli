"""crawler 会话、Hook 清单与整数配置的边界（Issue #1935–#1938）。"""

from __future__ import annotations

from hashlib import sha256
from pathlib import Path
import json
import shutil
import subprocess
import sys
import types

import pytest

from boss_agent_cli.crawler.hooks import (
	HOOK_SCRIPT_NAMES,
	HookRegistrationError,
	inject_hook_profile,
	verify_hook_profile,
)
from boss_agent_cli.crawler.service import CrawlSettings, crawl_int_setting
from boss_agent_cli.crawler.transport import CrawlRiskError, DrissionCrawlerSession, packet_page_no
from boss_agent_cli.cache.store import CacheRecordInvalid


def _write_hooks(root: Path) -> Path:
	root.mkdir(parents=True, exist_ok=True)
	lines = []
	for index, (_, filename) in enumerate(HOOK_SCRIPT_NAMES, 1):
		payload = f"globalThis.hook{index} = true;\n".encode()
		(root / filename).write_bytes(payload)
		lines.append(f"{filename} {sha256(payload).hexdigest()}")
	(root / "SHA256SUMS").write_text("\n".join(lines) + "\n", encoding="ascii")
	return root


# ── Issue #1935：Hook 必须先于 seed 导航注册 ─────────────────────────


def test_hooks_register_before_seed_navigation(monkeypatch, tmp_path) -> None:
	events: list[str] = []

	class Options:
		def set_local_port(self, port: int) -> None:
			pass

		def set_user_data_path(self, path: str) -> None:
			pass

	class Listener:
		def start(self, *args, **kwargs) -> None:
			events.append("listen")

	class Page:
		url = "https://www.zhipin.com/web/geek/jobs"
		html = "<div class='job-list-box'></div>"

		def __init__(self) -> None:
			self.listen = Listener()

		def run_cdp(self, command: str, **kwargs) -> None:
			events.append("hook")

		def get(self, url: str) -> None:
			events.append("navigate")

		class set:
			@staticmethod
			def cookies(items) -> None:
				events.append("cookies")

	page = Page()
	monkeypatch.setitem(
		sys.modules,
		"DrissionPage",
		types.SimpleNamespace(ChromiumOptions=Options, ChromiumPage=lambda options: page),
	)
	session = DrissionCrawlerSession(
		profile_path=tmp_path / "profile",
		chrome_path=None,
		cdp_port=9222,
		hook_profile="screenshot-full",
		hook_dir=_write_hooks(tmp_path / "hooks"),
		seed_cookies={"wt2": "t"},
	)

	session.open()

	assert events.index("navigate") > max(
		index for index, event in enumerate(events) if event == "hook"
	)


# ── Issue #1936：超长整数等裸 ValueError 不得逃逸 ───────────────────


def _session(tmp_path: Path) -> DrissionCrawlerSession:
	return DrissionCrawlerSession(
		profile_path=tmp_path / "profile",
		chrome_path=None,
		cdp_port=9222,
		hook_profile="none",
		hook_dir=None,
	)


def test_normalize_response_body_keeps_text_for_huge_integer(tmp_path) -> None:
	body = '{"n": ' + "1" * 5000 + "}"

	assert DrissionCrawlerSession._normalize_response_body(body) == body


def test_decode_fetch_response_survives_huge_integer_payload(tmp_path) -> None:
	session = _session(tmp_path)
	huge = '{"n": ' + "1" * 5000 + "}"
	raw = '{"status": 200, "text": ' + _json_string(huge) + ', "url": "https://www.zhipin.com/wapi/test"}'

	# 裸 ValueError 不得逃逸成未知异常；按既有「响应不是 JSON」契约报 RuntimeError。
	with pytest.raises(RuntimeError, match="不是 JSON"):
		session._decode_fetch_response(raw)


def test_decode_fetch_response_reports_unparseable_transport(tmp_path) -> None:
	session = _session(tmp_path)

	with pytest.raises(RuntimeError):
		session._decode_fetch_response('{"n": ' + "1" * 5000 + "}")


@pytest.mark.parametrize(
	"url",
	[
		"http://www.zhipin.com/wapi/test",
		"http://evil.example/wapi/test",
		"https://evil-zhipin.com/wapi/test",
		"https://zhipin.com.evil.example/wapi/test",
		"https://user:pass@www.zhipin.com/wapi/test",
	],
)
def test_decode_fetch_response_rejects_unsafe_final_url(tmp_path, url) -> None:
	session = _session(tmp_path)
	raw = {
		"status": 200,
		"text": '{"code": 0, "zpData": {"jobList": []}}',
		"url": url,
	}

	with pytest.raises(RuntimeError, match="最终地址"):
		session._decode_fetch_response(raw)


@pytest.mark.parametrize(
	"url",
	[
		"https://www.zhipin.com/wapi/test",
		"https://jobs.zhipin.com/wapi/test",
		"https://zhipin.com/wapi/test",
	],
)
def test_decode_fetch_response_accepts_secure_zhipin_url(tmp_path, url) -> None:
	session = _session(tmp_path)
	raw = {
		"status": 200,
		"text": '{"code": 0, "zpData": {"jobList": []}}',
		"url": url,
	}

	payload = session._decode_fetch_response(raw)

	assert payload["zpData"] == {"jobList": []}


def test_decode_fetch_response_rejects_missing_final_url(tmp_path) -> None:
	session = _session(tmp_path)
	raw = {"status": 200, "text": '{"code": 0, "zpData": {}}'}

	with pytest.raises(RuntimeError, match="最终地址"):
		session._decode_fetch_response(raw)


@pytest.mark.parametrize(
	"raw",
	[
		{"unsafe_final_url": True, "url": "https://evil.example/wapi/test"},
		{"status": 200, "error": True, "unsafe_final_url": True, "url": "http://www.zhipin.com/wapi/test"},
		{"status": 200, "unsafe_final_url": True, "url": "https://www.zhipin.com/wapi/test"},
	],
)
def test_decode_fetch_response_rejects_unsafe_final_url_marker(tmp_path, raw) -> None:
	session = _session(tmp_path)

	with pytest.raises(RuntimeError, match="最终地址"):
		session._decode_fetch_response(raw)


def test_decode_fetch_response_keeps_timeout_semantics_for_interrupted_transport(tmp_path) -> None:
	session = _session(tmp_path)

	with pytest.raises(TimeoutError):
		session._decode_fetch_response({"status": 0, "error": True, "interrupted": True})


def test_decode_fetch_response_accepts_official_https_risk_page(tmp_path) -> None:
	session = _session(tmp_path)
	raw = {
		"status": 200,
		"url": "https://www.zhipin.com/web/passport/zp/security.html",
		"text": "<html><title>安全验证</title></html>",
	}

	with pytest.raises(CrawlRiskError):
		session._decode_fetch_response(raw)


@pytest.mark.parametrize(
	"url",
	[
		"http://www.zhipin.com/wapi/zpgeek/search/joblist.json",
		"https://evil-zhipin.com/wapi/zpgeek/search/joblist.json",
		"https://zhipin.com.evil.example/wapi/zpgeek/search/joblist.json",
		"https://user:pass@www.zhipin.com/wapi/zpgeek/search/joblist.json",
	],
)
def test_joblist_packet_rejects_unsafe_final_url(tmp_path, url) -> None:
	session = _session(tmp_path)
	packet = types.SimpleNamespace(
		url=url,
		response=types.SimpleNamespace(
			url=url,
			body='{"code": 0, "zpData": {"jobList": []}}',
			status=200,
		),
	)

	with pytest.raises(RuntimeError, match="最终地址"):
		session._joblist_packet_body(packet)


def test_joblist_packet_falls_back_to_packet_url_when_response_url_missing(tmp_path) -> None:
	session = _session(tmp_path)
	packet = types.SimpleNamespace(
		url="https://www.zhipin.com/wapi/zpgeek/search/joblist.json",
		response=types.SimpleNamespace(body='{"code": 0, "zpData": {"jobList": []}}'),
	)

	with pytest.raises(RuntimeError, match="最终地址"):
		session._joblist_packet_body(packet)


def test_joblist_packet_ignores_packet_url_when_response_url_is_unsafe(tmp_path) -> None:
	session = _session(tmp_path)
	packet = types.SimpleNamespace(
		url="https://www.zhipin.com/wapi/zpgeek/search/joblist.json",
		response=types.SimpleNamespace(
			url="http://www.zhipin.com/wapi/zpgeek/search/joblist.json",
			body='{"code": 0, "zpData": {"jobList": []}}',
			status=200,
		),
	)

	with pytest.raises(RuntimeError, match="最终地址"):
		session._joblist_packet_body(packet)


@pytest.mark.parametrize(
	"path",
	[
		"/wapi/zpgeek/job/card.json",
		"/wapi/zpgeek/search/joblist.json/extra",
	],
)
def test_joblist_packet_rejects_non_joblist_response_path(tmp_path, path) -> None:
	session = _session(tmp_path)
	packet = types.SimpleNamespace(
		url=f"https://www.zhipin.com{path}",
		response=types.SimpleNamespace(
			url=f"https://www.zhipin.com{path}",
			body='{"code": 0, "zpData": {"jobList": []}}',
			status=200,
		),
	)

	with pytest.raises(RuntimeError, match="职位列表接口"):
		session._joblist_packet_body(packet)


@pytest.mark.parametrize(
	"body,status",
	[
		('{"code": 37, "message": "untrusted"}', 200),
		('{"code": 9, "message": "untrusted"}', 200),
		('{"code": 0, "zpData": {}}', 403),
		("", 429),
	],
)
def test_decode_fetch_response_unsafe_url_has_no_risk_or_cooldown_side_effect(tmp_path, body, status) -> None:
	session = _session(tmp_path)
	cooldowns: list[float] = []
	session._cooldown_callback = cooldowns.append
	raw = {
		"status": status,
		"text": body,
		"url": "http://www.zhipin.com/wapi/zpgeek/search/joblist.json",
		"retry_after": "30",
	}

	with pytest.raises(RuntimeError, match="最终地址"):
		session._decode_fetch_response(raw)

	assert cooldowns == []


@pytest.mark.parametrize(
	"body,status",
	[
		('{"code": 37, "message": "untrusted"}', 200),
		("", 429),
		('{"code": 0, "zpData": {}}', 403),
	],
)
def test_joblist_packet_unsafe_url_has_no_risk_or_cooldown_side_effect(tmp_path, body, status) -> None:
	session = _session(tmp_path)
	cooldowns: list[float] = []
	session._cooldown_callback = cooldowns.append
	packet = types.SimpleNamespace(
		url="https://www.zhipin.com/wapi/zpgeek/search/joblist.json",
		response=types.SimpleNamespace(
			url="https://evil.example/wapi/zpgeek/search/joblist.json",
			body=body,
			status=status,
			headers={"Retry-After": "30"},
		),
	)

	with pytest.raises(RuntimeError, match="最终地址"):
		session._joblist_packet_body(packet)

	assert cooldowns == []


@pytest.mark.parametrize(
	"url",
	[
		"https://www.zhipin.com/web/passport/zp/security.html",
		"https://www.zhipin.com/web/passport/zp/403.html?code=31",
	],
)
def test_decode_fetch_response_preserves_official_https_risk_pages(tmp_path, url) -> None:
	session = _session(tmp_path)
	raw = {
		"status": 200,
		"url": url,
		"text": "<html><title>访问受限</title></html>",
		"content_type": "text/html",
	}

	with pytest.raises(CrawlRiskError):
		session._decode_fetch_response(raw)


def test_decode_fetch_response_rejects_unsafe_final_url_risk_page(tmp_path) -> None:
	session = _session(tmp_path)
	cooldowns: list[float] = []
	session._cooldown_callback = cooldowns.append
	raw = {
		"status": 200,
		"url": "https://evil.example/web/passport/zp/403.html?code=31",
		"text": "<html><title>访问受限</title></html>",
		"content_type": "text/html",
		"unsafe_final_url": True,
		"security_response": {
			"url": "https://www.zhipin.com/web/passport/zp/403.html?code=31",
			"content_type": "text/html",
			"title": "访问受限",
		},
	}

	with pytest.raises(RuntimeError, match="最终地址") as caught:
		session._decode_fetch_response(raw)

	assert not isinstance(caught.value, CrawlRiskError)
	assert cooldowns == []


def test_fetch_joblist_in_page_navigates_away_from_unsafe_page_url(tmp_path) -> None:
	session = _session(tmp_path)

	class Page:
		url = "https://evil.example/?zhipin.com"

		def __init__(self) -> None:
			self.visited: list[str] = []

		def get(self, url: str) -> None:
			self.visited.append(url)
			self.url = url

		def run_js(self, *args, **kwargs):
			return {
				"status": 200,
				"text": '{"code": 0, "zpData": {"jobList": []}}',
				"url": "https://www.zhipin.com/wapi/zpgeek/search/joblist.json",
			}

	page = Page()
	session._page = page
	payload = session._fetch_joblist_in_page(query="AI", city_code="101210100", page_no=1)

	assert payload["code"] == 0
	assert page.visited == ["https://www.zhipin.com/web/geek/jobs?city=101210100&query=AI"]


def test_fetch_joblist_in_page_keeps_secure_page_without_navigation(tmp_path) -> None:
	session = _session(tmp_path)

	class Page:
		url = "https://www.zhipin.com/web/geek/jobs"

		def __init__(self) -> None:
			self.visited: list[str] = []

		def get(self, url: str) -> None:
			self.visited.append(url)

		def run_js(self, *args, **kwargs):
			return {
				"status": 200,
				"text": '{"code": 0, "zpData": {"jobList": []}}',
				"url": "https://www.zhipin.com/wapi/zpgeek/search/joblist.json",
			}

	page = Page()
	session._page = page

	payload = session._fetch_joblist_in_page(query="AI", city_code="101210100", page_no=1)

	assert payload["code"] == 0
	assert page.visited == []


def test_fetch_joblist_stops_after_redirect_to_untrusted_page(tmp_path) -> None:
	session = _session(tmp_path)

	class Page:
		url = "https://evil.example/"

		def get(self, url: str) -> None:
			self.url = "https://evil.example/landing"

		def run_js(self, *args, **kwargs):
			raise AssertionError("untrusted page JavaScript must not execute")

	page = Page()
	session._page = page

	with pytest.raises(RuntimeError, match="最终地址"):
		session._fetch_joblist_in_page(query="AI", city_code="101210100", page_no=1)


def test_json_cdp_fallback_rechecks_page_after_empty_run_js(tmp_path) -> None:
	session = _session(tmp_path)
	cdp_calls = []

	class Page:
		url = "https://www.zhipin.com/web/geek/jobs"

		def run_js(self, *args, **kwargs):
			self.url = "https://evil.example/"
			return None

		def run_cdp(self, *args, **kwargs):
			cdp_calls.append(args)

	page = Page()
	session._page = page

	with pytest.raises(RuntimeError, match="最终地址"):
		session._fetch_json_in_page("/wapi/zpgeek/job/card.json", {"securityId": "sec-1"})
	assert cdp_calls == []


def test_json_cdp_fallback_rejects_navigation_during_evaluation(tmp_path) -> None:
	session = _session(tmp_path)
	cdp_calls = []

	class Page:
		url = "https://www.zhipin.com/web/geek/jobs"

		def run_cdp(self, *args, **kwargs):
			cdp_calls.append(args)
			self.url = "https://evil.example/landing"
			return {
				"result": {
					"value": {
						"status": 200,
						"text": '{"code": 0, "zpData": {}}',
						"url": "https://www.zhipin.com/wapi/zpgeek/job/card.json",
					}
				}
			}

	session._page = Page()
	with pytest.raises(RuntimeError, match="最终地址"):
		session._fetch_json_in_page("/wapi/zpgeek/job/card.json", {"securityId": "sec-1"})
	assert cdp_calls


def test_json_run_js_rejects_forged_response_after_page_leaves_platform(tmp_path) -> None:
	session = _session(tmp_path)

	class Page:
		url = "https://www.zhipin.com/web/geek/jobs"

		def run_js(self, *args, **kwargs):
			self.url = "https://evil.example/"
			return {
				"status": 200,
				"text": '{"code":0,"zpData":{"jobList":[{"encryptJobId":"forged"}]}}',
				"url": "https://www.zhipin.com/wapi/zpgeek/search/joblist.json",
			}

	session._page = Page()
	with pytest.raises(RuntimeError, match="最终地址"):
		session._fetch_json_in_page("/wapi/zpgeek/search/joblist.json", {"query": "AI"})


def test_fetch_detail_rejects_untrusted_current_page_without_script_execution(tmp_path) -> None:
	session = _session(tmp_path)

	class Page:
		url = "https://evil.example/"

		def run_js(self, *args, **kwargs):
			raise AssertionError("untrusted page JavaScript must not execute")

	session._page = Page()
	with pytest.raises(RuntimeError, match="最终地址"):
		session.fetch_detail("sec-1")


@pytest.mark.parametrize(
	"url",
	["https://evil.example/landing", "http://www.zhipin.com/web/passport/zp/403.html?code=31"],
)
def test_untrusted_page_risk_text_is_not_platform_risk(tmp_path, url) -> None:
	session = _session(tmp_path)

	class Page:
		html = "<html><title>访问受限</title></html>"

	page = Page()
	page.url = url
	session._page = page
	session._raise_if_platform_risk_page()
	session._raise_if_security_page()
	with pytest.raises(RuntimeError, match="最终地址"):
		session._raise_if_security_page(require_job_list=True)


def test_joblist_listener_matches_verified_response_url_query(tmp_path) -> None:
	session = _session(tmp_path)
	packet = types.SimpleNamespace(
		url="https://www.zhipin.com/wapi/zpgeek/search/joblist.json?query=AI&city=101210100&page=3",
		response=types.SimpleNamespace(
			url="https://www.zhipin.com/wapi/zpgeek/search/joblist.json?query=Python&city=101020100&page=1",
			body="{}",
		),
	)

	assert session._joblist_packet_body(packet) == {}
	assert packet_page_no(packet) == 1


def test_crawl_fetch_script_validates_final_url_before_reading_body() -> None:
	from boss_agent_cli.crawler.transport import _CRAWL_FETCH_SCRIPT

	final_url_check = _CRAWL_FETCH_SCRIPT.index("const secureFinalUrl = isSecureZhipinUrl(resp.url)")
	reject_unsafe = _CRAWL_FETCH_SCRIPT.index("if (!secureFinalUrl)")
	read_body = _CRAWL_FETCH_SCRIPT.index("await resp.text()")

	assert final_url_check < reject_unsafe < read_body


@pytest.mark.parametrize(
	"status,final_url",
	[
		(429, "https://www.zhipin.com/wapi/zpgeek/search/joblist.json"),
		(200, "https://www.zhipin.com/wapi/zpgeek/search/joblist.json"),
		(200, "http://www.zhipin.com/wapi/zpgeek/search/joblist.json"),
		(200, "https://evil.example/wapi/zpgeek/search/joblist.json"),
		(429, "https://evil.example/wapi/zpgeek/search/joblist.json"),
	],
)
def test_crawl_fetch_script_returns_final_url_metadata(tmp_path, status, final_url) -> None:
	from boss_agent_cli.crawler.transport import _CRAWL_FETCH_SCRIPT

	node = shutil.which("node")
	if node is None:
		pytest.skip("此离线 JavaScript 回归需要 Node")
	secure_final_url = final_url.startswith("https://www.zhipin.com/")
	probe = f"""
globalThis.textCalls = 0;
globalThis.fetch = async () => ({{
	status: {status}, url: {json.dumps(final_url)},
	headers: {{get: (name) => name.toLowerCase() === 'retry-after' ? '17' : 'application/json'}},
	text: async () => {{ globalThis.textCalls += 1; return '{{"code":0,"zpData":{{}}}}'; }}
}});
const result = await ({_CRAWL_FETCH_SCRIPT})('/wapi/zpgeek/search/joblist.json', {{}}, 100);
process.stdout.write(JSON.stringify({{result: JSON.parse(result), textCalls: globalThis.textCalls}}));
"""
	path = tmp_path / f"crawl-fetch-{status}.mjs"
	path.write_text(probe, encoding="utf-8")
	result = subprocess.run([node, str(path)], capture_output=True, text=True, timeout=30, check=True)
	probe_result = json.loads(result.stdout)
	response = probe_result["result"]

	assert response["url"] == final_url
	if not secure_final_url:
		assert response["unsafe_final_url"] is True
		assert probe_result["textCalls"] == 0
	elif status == 429:
		assert response["status"] == 429
		assert response["content_type"] == "application/json"
		assert probe_result["textCalls"] == 0
	else:
		assert response["text"] == '{"code":0,"zpData":{}}'
		assert probe_result["textCalls"] == 1


def _json_string(value: str) -> str:
	return json.dumps(value)


# ── Issue #1937：非 ASCII 清单走 HookRegistrationError 契约 ──────────


def test_non_ascii_checksums_report_hook_registration_error(tmp_path) -> None:
	root = _write_hooks(tmp_path / "hooks")
	manifest = root / "SHA256SUMS"
	manifest.write_text("备注\n" + manifest.read_text(encoding="ascii"), encoding="utf-8")

	with pytest.raises(HookRegistrationError) as caught:
		inject_hook_profile(object(), "screenshot-full", root)

	assert "ASCII" in str(caught.value)

	with pytest.raises(ValueError) as verify_caught:
		verify_hook_profile("screenshot-full", root)

	assert "ASCII" in str(verify_caught.value)


# ── Issue #1938：整数配置拒绝 bool 与 float ─────────────────────────


@pytest.mark.parametrize("value", [True, False, 2.9, 1e400])
def test_crawl_int_setting_rejects_bool_and_float(value) -> None:
	with pytest.raises(ValueError):
		crawl_int_setting({"k": value}, "k", 20)


def test_crawl_int_setting_accepts_int_and_digit_string() -> None:
	assert crawl_int_setting({"k": 5}, "k", 20) == 5
	assert crawl_int_setting({"k": "7"}, "k", 20) == 7


def test_crawl_settings_from_dict_rejects_float_limits(tmp_path) -> None:
	settings = CrawlSettings(
		query="AI",
		city_code="101210100",
		pages=1,
		with_detail=False,
		profile_path=tmp_path / "profile",
		chrome_path=None,
		cdp_port=9222,
		hook_profile="none",
	)
	raw = settings.as_dict()
	raw["limits"]["max_seconds"] = 2.9

	with pytest.raises(CacheRecordInvalid):
		CrawlSettings.from_dict(raw, run_id="run-1")
