"""裸 CDP 脚本与 stoken 刷新必须校验目标 context 与本地账号一致。"""

from __future__ import annotations

from pathlib import Path

import pytest

from boss_agent_cli.api import browser_client
from boss_agent_cli.api.browser_client import BrowserSession, _select_cdp_context_wt2
from boss_agent_cli.api.browser_source import BrowserSourceUnavailable, POLICIES
from boss_agent_cli.auth import browser as browser_module
from boss_agent_cli.auth import manager as manager_module
from boss_agent_cli.auth.manager import AuthManager


class _FakePage:
	def __init__(self, url: str = "https://www.zhipin.com/") -> None:
		self.url = url

	def close(self) -> None:
		return None


class _FakeContext:
	def __init__(
		self,
		cookies: list[dict[str, str]] | None = None,
		pages: list[_FakePage] | None = None,
	) -> None:
		self._cookies = cookies or []
		self.pages = pages or []
		self.created_pages: list[_FakePage] = []

	def new_page(self) -> _FakePage:
		page = _FakePage()
		self.created_pages.append(page)
		return page

	def cookies(self) -> list[dict[str, str]]:
		return list(self._cookies)


class _FakeBrowser:
	def __init__(self, contexts: list[_FakeContext]) -> None:
		self.contexts = contexts
		self.new_context_calls = 0

	def new_context(self) -> _FakeContext:
		self.new_context_calls += 1
		return _FakeContext()


class _FakePlaywright:
	def __init__(self, browser: _FakeBrowser) -> None:
		self._browser = browser
		self.stopped = False

	class _Chromium:
		def __init__(self, outer: "_FakePlaywright") -> None:
			self._outer = outer

		def connect_over_cdp(self, ws_url: str) -> _FakeBrowser:
			return self._outer._browser

	chromium: "_FakePlaywright._Chromium"

	def stop(self) -> None:
		self.stopped = True


class _FakeStarter:
	def __init__(self, playwright: _FakePlaywright) -> None:
		self._playwright = playwright

	def start(self) -> _FakePlaywright:
		return self._playwright


def _install_fake_cdp(monkeypatch: pytest.MonkeyPatch, contexts: list[_FakeContext]):
	browser = _FakeBrowser(contexts)
	playwright = _FakePlaywright(browser)
	playwright.chromium = _FakePlaywright._Chromium(playwright)
	monkeypatch.setattr(browser_module, "sync_playwright", lambda: _FakeStarter(playwright))
	monkeypatch.setattr(browser_module, "probe_cdp", lambda url: "ws://fake-cdp")
	monkeypatch.setattr(browser_module, "_warm_home_for_runtime", lambda *a, **k: True)
	monkeypatch.setattr(browser_module, "_extract_stoken", lambda *a, **k: "fresh-stoken")
	monkeypatch.setattr(browser_module, "_raise_if_security_page", lambda *a, **k: None)
	monkeypatch.setattr(browser_module.time, "sleep", lambda *_: None)
	return browser, playwright


def _wt2_cookie(value: str, domain: str = ".zhipin.com") -> dict[str, str]:
	return {"name": "wt2", "value": value, "domain": domain}


def test_select_cdp_context_wt2_accepts_single_unique_value() -> None:
	assert _select_cdp_context_wt2([_wt2_cookie("account-a")]) == "account-a"
	assert (
		_select_cdp_context_wt2(
			[
				_wt2_cookie("account-a", ".zhipin.com"),
				_wt2_cookie("account-a", "www.zhipin.com"),
			]
		)
		== "account-a"
	)


@pytest.mark.parametrize(
	"cookies",
	[
		[],
		[_wt2_cookie("account-a"), _wt2_cookie("account-b")],
		[_wt2_cookie("account-a"), _wt2_cookie("")],
		[_wt2_cookie("account-a", ".example.com")],
		[{"name": "wt2", "value": "account-a"}],
		[{"name": "wt2", "value": "account-a", "domain": ".zhipin.com"}, "malformed"],
		[_wt2_cookie("   ")],
		"not-a-list",
	],
)
def test_select_cdp_context_wt2_fails_closed(cookies) -> None:
	assert _select_cdp_context_wt2(cookies) is None


def test_evaluate_js_rejects_mismatched_account_before_dispatch(monkeypatch) -> None:
	session = BrowserSession(cookies={"wt2": "account-a"}, user_agent="UA", delay=(0, 0))
	session._connected_cdp_http_url = "http://127.0.0.1:9333"
	monkeypatch.setattr(browser_client, "_read_cdp_context_wt2", lambda url: "account-b")
	monkeypatch.setattr(
		browser_client,
		"_cdp_evaluate_in_chat_tab",
		lambda *a, **k: pytest.fail("不应向其他账号的聊天页派发脚本"),
	)

	with pytest.raises(BrowserSourceUnavailable) as caught:
		session.evaluate_js("1+1")

	assert "账号" in str(caught.value)


def test_evaluate_js_fails_closed_when_account_unverifiable(monkeypatch) -> None:
	session = BrowserSession(cookies={"wt2": "account-a"}, user_agent="UA", delay=(0, 0))
	session._connected_cdp_http_url = "http://127.0.0.1:9333"
	monkeypatch.setattr(browser_client, "_read_cdp_context_wt2", lambda url: None)
	monkeypatch.setattr(
		browser_client,
		"_cdp_evaluate_in_chat_tab",
		lambda *a, **k: pytest.fail("账号无法确认时不应派发脚本"),
	)

	with pytest.raises(BrowserSourceUnavailable):
		session.evaluate_js("1+1")


def test_evaluate_js_allows_matching_account(monkeypatch) -> None:
	session = BrowserSession(cookies={"wt2": "account-a"}, user_agent="UA", delay=(0, 0))
	session._connected_cdp_http_url = "http://127.0.0.1:9333"
	seen: list[str] = []
	monkeypatch.setattr(browser_client, "_read_cdp_context_wt2", lambda url: "account-a")

	def fake_eval(cdp_url: str, script: str, arg) -> str:
		seen.append(cdp_url)
		return "ok"

	monkeypatch.setattr(browser_client, "_cdp_evaluate_in_chat_tab", fake_eval)
	assert session.evaluate_js("1+1") == "ok"
	assert seen == ["http://127.0.0.1:9333"]


def test_evaluate_js_existing_browser_policy_skips_local_account_comparison(monkeypatch) -> None:
	session = BrowserSession(cookies={"wt2": "account-a"}, user_agent="UA", delay=(0, 0))
	session._policy = POLICIES["existing-browser"]
	session._connected_cdp_http_url = "http://127.0.0.1:9333"
	monkeypatch.setattr(
		browser_client,
		"_read_cdp_context_wt2",
		lambda url: pytest.fail("existing-browser 不读取本地凭据"),
	)
	monkeypatch.setattr(
		browser_client,
		"_cdp_evaluate_in_chat_tab",
		lambda *a, **k: "ok",
	)
	assert session.evaluate_js("1+1") == "ok"


def test_refresh_stoken_selects_matching_wt2_context(monkeypatch) -> None:
	context_a = _FakeContext([_wt2_cookie("account-a")])
	context_b = _FakeContext([_wt2_cookie("account-b")])
	browser, _ = _install_fake_cdp(monkeypatch, [context_a, context_b])

	token = browser_module.refresh_stoken_via_cdp(
		"http://127.0.0.1:9222",
		policy=POLICIES["stored-cookie"],
		expected_wt2="account-b",
	)

	assert token == "fresh-stoken"
	assert browser.new_context_calls == 0
	assert [p.url for p in context_b.created_pages] == ["https://www.zhipin.com/"]
	assert [p.url for p in context_a.created_pages] == []


def test_refresh_stoken_rejects_when_no_context_matches_wt2(monkeypatch) -> None:
	context_a = _FakeContext([_wt2_cookie("account-a")])
	browser, _ = _install_fake_cdp(monkeypatch, [context_a])

	with pytest.raises(BrowserSourceUnavailable):
		browser_module.refresh_stoken_via_cdp(
			"http://127.0.0.1:9222",
			policy=POLICIES["stored-cookie"],
			expected_wt2="account-b",
		)

	assert browser.new_context_calls == 0
	assert context_a.created_pages == []


def test_refresh_stoken_rejects_ambiguous_wt2_context(monkeypatch) -> None:
	context = _FakeContext([_wt2_cookie("account-a"), _wt2_cookie("account-b")])
	browser, _ = _install_fake_cdp(monkeypatch, [context])

	with pytest.raises(BrowserSourceUnavailable):
		browser_module.refresh_stoken_via_cdp(
			"http://127.0.0.1:9222",
			policy=POLICIES["stored-cookie"],
			expected_wt2="account-a",
		)

	assert browser.new_context_calls == 0


@pytest.mark.parametrize(
	"updated_cookies",
	[
		[_wt2_cookie("account-b")],
		[_wt2_cookie("account-a"), _wt2_cookie("account-b")],
	],
	ids=["account-changed", "account-became-ambiguous"],
)
def test_refresh_stoken_rejects_context_account_change_during_refresh(monkeypatch, updated_cookies) -> None:
	context = _FakeContext([_wt2_cookie("account-a")])
	browser, _ = _install_fake_cdp(monkeypatch, [context])

	def change_account_during_refresh(*_args, **_kwargs) -> bool:
		context._cookies = updated_cookies
		return True

	monkeypatch.setattr(browser_module, "_warm_home_for_runtime", change_account_during_refresh)

	with pytest.raises(BrowserSourceUnavailable):
		browser_module.refresh_stoken_via_cdp(
			"http://127.0.0.1:9222",
			policy=POLICIES["stored-cookie"],
			expected_wt2="account-a",
		)

	assert browser.new_context_calls == 0
	assert len(context.created_pages) == 1


def test_refresh_stoken_rejects_missing_local_wt2(monkeypatch) -> None:
	context = _FakeContext([_wt2_cookie("account-a")])
	browser, _ = _install_fake_cdp(monkeypatch, [context])

	with pytest.raises(BrowserSourceUnavailable):
		browser_module.refresh_stoken_via_cdp(
			"http://127.0.0.1:9222",
			policy=POLICIES["stored-cookie"],
			expected_wt2="  ",
		)

	assert browser.new_context_calls == 0


def test_force_refresh_requires_local_wt2_for_cdp(tmp_path: Path, monkeypatch) -> None:
	manager = AuthManager(tmp_path)
	manager._store.save({"cookies": {"__zp_stoken__": "stoken"}, "stoken": "old", "user_agent": "UA"})
	monkeypatch.setattr(manager_module, "probe_cdp", lambda url: "ws://fake-cdp")
	monkeypatch.setattr(
		manager_module,
		"refresh_stoken_via_cdp",
		lambda *a, **k: pytest.fail("没有 wt2 时不应发起 CDP 刷新"),
	)

	with pytest.raises(Exception) as caught:
		manager.force_refresh(cdp_url="http://127.0.0.1:9222", browser_source="stored-cookie")

	assert "wt2" in str(caught.value)
