from unittest.mock import MagicMock, PropertyMock, patch

import pytest

from boss_agent_cli.api.browser_urls import is_zhipin_url
from boss_agent_cli.services.browser_runtime import BrowserStartupError
from boss_agent_cli.auth.browser import (
	HOME_URL,
	LOGIN_PAGE_URL,
	IncompleteCDPSessionError,
	_browser_diag,
	_NAV_TIMEOUT_MS,
	_NETWORKIDLE_GRACE_MS,
	_is_cookie_domain,
	_find_logged_in_context,
	_unique_primary_cookie,
	_raise_if_security_page,
	_safe_user_agent,
	_find_zhipin_page,
	_warm_home_for_runtime,
	login_via_cdp,
	login_via_browser,
	probe_cdp,
	refresh_stoken,
	refresh_stoken_via_cdp,
)


def _mock_playwright_context(mock_browser: MagicMock) -> MagicMock:
	mock_chromium = MagicMock()
	mock_chromium.launch.return_value = mock_browser
	mock_playwright = MagicMock()
	mock_playwright.chromium = mock_chromium
	mock_context_manager = MagicMock()
	mock_context_manager.__enter__ = MagicMock(return_value=mock_playwright)
	mock_context_manager.__exit__ = MagicMock(return_value=False)
	return mock_context_manager


def _mock_cdp_playwright(mock_context: MagicMock) -> tuple[MagicMock, MagicMock, MagicMock]:
	mock_page = MagicMock()
	mock_context.new_page.return_value = mock_page

	mock_browser = MagicMock()
	mock_browser.contexts = [mock_context]

	mock_playwright = MagicMock()
	mock_playwright.chromium.connect_over_cdp.return_value = mock_browser

	mock_launcher = MagicMock()
	mock_launcher.start.return_value = mock_playwright
	return mock_launcher, mock_playwright, mock_page


@patch("boss_agent_cli.auth.browser.probe_cdp", return_value="ws://localhost/devtools/browser")
@patch("boss_agent_cli.auth.browser.time.sleep", return_value=None)
def test_login_via_cdp_stops_playwright_on_timeout(mock_sleep, mock_probe_cdp):
	mock_context = MagicMock()
	mock_context.cookies.return_value = []
	mock_launcher, mock_playwright, mock_page = _mock_cdp_playwright(mock_context)

	with patch("boss_agent_cli.auth.browser.sync_playwright", return_value=mock_launcher):
		with pytest.raises(TimeoutError):
			login_via_cdp(timeout=1)

	mock_page.close.assert_called_once()
	mock_playwright.stop.assert_called_once()


@patch("boss_agent_cli.auth.browser.probe_cdp", return_value="ws://localhost/devtools/browser")
@patch("boss_agent_cli.auth.browser.time.sleep", return_value=None)
def test_login_via_cdp_poll_propagates_cdp_death(mock_sleep, mock_probe_cdp):
	"""扫码轮询中途 CDP target 死掉：必须立即抛真实连接错误，而不是吞成 [] 空转到超时。

	回归 code-review Finding：轮询循环若用吞异常的 _matching_cookies（except: return []），
	会在浏览器已关闭后继续空转 timeout 秒，最终误报「扫码超时」——用户对着不存在的浏览器
	白等。轮询应与最终读取同样让 ctx.cookies() 异常传播。
	"""
	mock_context = MagicMock()
	mock_context.pages = []
	# 登录检测阶段未命中，进入轮询后 cookies() 抛错（CDP target closed）
	mock_context.cookies.side_effect = RuntimeError("CDP target closed")
	mock_launcher, _, _ = _mock_cdp_playwright(mock_context)

	with patch("boss_agent_cli.auth.browser.sync_playwright", return_value=mock_launcher):
		with pytest.raises(RuntimeError, match="CDP target closed"):
			login_via_cdp(timeout=120, platform="zhipin")


@patch("boss_agent_cli.auth.browser.probe_cdp", return_value="ws://localhost/devtools/browser")
def test_login_via_cdp_stops_playwright_when_context_scan_fails(mock_probe_cdp):
	"""登录态扫描无法验证时必须释放 Playwright，不得继续导航。"""
	mock_context = MagicMock()
	mock_context.pages = []
	mock_context.cookies.side_effect = RuntimeError("CDP target closed")
	mock_launcher, mock_playwright, _ = _mock_cdp_playwright(mock_context)

	with patch("boss_agent_cli.auth.browser.sync_playwright", return_value=mock_launcher):
		with pytest.raises(RuntimeError, match="CDP target closed"):
			login_via_cdp(timeout=1, platform="zhipin")

	mock_playwright.stop.assert_called_once()


@patch("boss_agent_cli.auth.browser.probe_cdp", return_value="ws://localhost/devtools/browser")
@patch("boss_agent_cli.auth.browser.time.sleep", return_value=None)
def test_login_via_cdp_tolerates_user_agent_extraction_failure(mock_sleep, mock_probe_cdp):
	mock_context = MagicMock()
	# 此用例只验证 UA 读取失败可容忍；凭据本身必须完整，才能保存。
	mock_context.cookies.return_value = [
		{"name": "wt2", "value": "token", "domain": ".zhipin.com"},
		{"name": "__zp_stoken__", "value": "jar-stoken", "domain": ".zhipin.com"},
	]
	mock_launcher, mock_playwright, mock_page = _mock_cdp_playwright(mock_context)
	mock_page.evaluate.side_effect = RuntimeError("user agent unavailable")

	with patch("boss_agent_cli.auth.browser.sync_playwright", return_value=mock_launcher):
		result = login_via_cdp(timeout=1)

	assert result["cookies"]["wt2"] == "token"
	assert result["user_agent"] == ""
	mock_page.close.assert_called_once()
	mock_playwright.stop.assert_called_once()


@patch("boss_agent_cli.auth.browser.probe_cdp", return_value="ws://localhost/devtools/browser")
@patch("boss_agent_cli.auth.browser.time.sleep", return_value=None)
def test_login_via_cdp_raises_when_final_cookie_read_fails(mock_sleep, mock_probe_cdp):
	"""最终凭证读取阶段 ctx.cookies() 抛错必须让 login_via_cdp 抛异常，不得返回 cookies={}。

	回归 review #406 二审①：最终读取若用吞异常的 _matching_cookies（except: return []），
	登录检测成功后 ctx.cookies() 抛错（如 CDP target closed）会返回 cookies={} 的「成功」，
	而 AuthManager.login 不校验主 cookie，空凭证直接落盘。master 是裸 ctx.cookies() 异常传播。
	"""
	mock_context = MagicMock()
	mock_context.pages = []  # 无既有页签 → 新建
	# 第一次（发现/登录检测阶段）命中 wt2，之后（最终读取阶段）抛 RuntimeError
	call = {"n": 0}

	def _cookies():
		call["n"] += 1
		if call["n"] == 1:
			return [{"name": "wt2", "value": "token", "domain": ".zhipin.com"}]
		raise RuntimeError("CDP target closed")

	mock_context.cookies.side_effect = _cookies
	mock_launcher, _, new_page = _mock_cdp_playwright(mock_context)
	new_page.evaluate.return_value = "UA"

	with patch("boss_agent_cli.auth.browser.sync_playwright", return_value=mock_launcher):
		with pytest.raises(RuntimeError):
			login_via_cdp(timeout=1, platform="zhipin")


@patch("boss_agent_cli.auth.browser.probe_cdp", return_value="ws://localhost/devtools/browser")
@patch("boss_agent_cli.auth.browser.time.sleep", return_value=None)
def test_login_via_cdp_refuses_conflicting_final_wt2_snapshot(mock_sleep, mock_probe_cdp):
	context = MagicMock()
	context.pages = []
	unique = [{"name": "wt2", "value": "account-a", "domain": ".zhipin.com"}]
	conflicting = [
		{"name": "wt2", "value": "account-a", "domain": ".zhipin.com", "path": "/"},
		{"name": "wt2", "value": "account-b", "domain": "www.zhipin.com", "path": "/wapi"},
	]
	context.cookies.side_effect = [unique, unique, conflicting]
	mock_launcher, _, mock_page = _mock_cdp_playwright(context)
	mock_page.evaluate.return_value = "UA"

	with (
		patch("boss_agent_cli.auth.browser.sync_playwright", return_value=mock_launcher),
		patch("boss_agent_cli.auth.browser._extract_stoken", return_value="page-stoken"),
	):
		with pytest.raises(RuntimeError, match="主 Cookie 不唯一"):
			login_via_cdp(timeout=1, platform="zhipin")


@pytest.mark.parametrize(
	("message", "expected_type"),
	[
		(
			"error while loading shared libraries: libnss3.so: cannot open shared object file",
			BrowserStartupError,
		),
		(
			"BrowserType.launch: Executable doesn't exist at /x/chromium-1/chrome-headless-shell",
			RuntimeError,
		),
	],
)
def test_login_via_browser_launch_failure_classification(message, expected_type):
	"""登录浏览器启动失败：非内核缺失归为 BrowserStartupError，内核缺失保持原语义。"""
	context_manager = _mock_playwright_context(MagicMock())
	context_manager.__enter__.return_value.chromium.launch.side_effect = RuntimeError(message)

	with patch("boss_agent_cli.auth.browser.sync_playwright", return_value=context_manager):
		with pytest.raises(expected_type) as captured:
			login_via_browser(timeout=2, platform="zhipin")

	if expected_type is BrowserStartupError:
		assert captured.value.details()["request_sent"] is False
	else:
		assert type(captured.value) is RuntimeError


@patch("boss_agent_cli.auth.browser._extract_stoken", return_value="fresh-stoken")
@patch("boss_agent_cli.auth.browser.time.sleep", return_value=None)
def test_login_via_browser_tolerates_networkidle_timeout(mock_sleep, mock_extract_stoken):
	mock_page = MagicMock()
	mock_page.wait_for_load_state.side_effect = Exception("Timeout 30000ms exceeded")
	mock_page.evaluate.return_value = "UA"

	mock_context = MagicMock()
	mock_context.new_page.return_value = mock_page
	mock_context.cookies.side_effect = [
		[{"name": "wt2", "value": "token", "domain": ".zhipin.com"}],
		[{"name": "wt2", "value": "token", "domain": ".zhipin.com"}],
	]

	mock_browser = MagicMock()
	mock_browser.new_context.return_value = mock_context

	with patch("boss_agent_cli.auth.browser.sync_playwright", return_value=_mock_playwright_context(mock_browser)):
		result = login_via_browser(timeout=2, platform="zhipin")

	assert result["stoken"] == "fresh-stoken"
	assert result["user_agent"] == "UA"
	mock_browser.new_context.assert_called_once()
	mock_page.goto.assert_any_call(LOGIN_PAGE_URL, wait_until="domcontentloaded", timeout=_NAV_TIMEOUT_MS)
	mock_page.goto.assert_any_call(HOME_URL, wait_until="domcontentloaded", timeout=_NAV_TIMEOUT_MS)
	mock_page.wait_for_load_state.assert_called_once_with("networkidle", timeout=_NETWORKIDLE_GRACE_MS)
	mock_extract_stoken.assert_called_once_with(mock_page, origin=HOME_URL.rstrip("/"))
	mock_browser.close.assert_called_once()


@patch("boss_agent_cli.auth.browser._extract_stoken", return_value="fresh-stoken")
def test_refresh_stoken_tolerates_networkidle_timeout(mock_extract_stoken):
	mock_page = MagicMock()
	mock_page.wait_for_load_state.side_effect = Exception("Timeout 30000ms exceeded")

	mock_context = MagicMock()
	mock_context.new_page.return_value = mock_page

	mock_browser = MagicMock()
	mock_browser.new_context.return_value = mock_context

	with patch("boss_agent_cli.auth.browser.sync_playwright", return_value=_mock_playwright_context(mock_browser)):
		result = refresh_stoken({"wt2": "cookie"}, "UA")

	assert result == "fresh-stoken"
	mock_browser.new_context.assert_called_once_with(user_agent="UA")
	mock_context.add_cookies.assert_called_once()
	mock_page.goto.assert_called_once_with(HOME_URL, wait_until="domcontentloaded", timeout=_NAV_TIMEOUT_MS)
	mock_page.wait_for_load_state.assert_called_once_with("networkidle", timeout=_NETWORKIDLE_GRACE_MS)
	mock_extract_stoken.assert_called_once_with(mock_page, origin=HOME_URL.rstrip("/"))
	mock_browser.close.assert_called_once()


@patch("boss_agent_cli.auth.browser.time.sleep", return_value=None)
def test_login_via_browser_falls_back_to_cookie_jar_when_home_nav_stalls(mock_sleep):
	# 登录页 goto 成功；首页两次 goto 均卡住（超时）→ home_loaded=False
	mock_page = MagicMock()
	mock_page.goto.side_effect = [
		None,  # 登录页
		TimeoutError("Timeout 15000ms exceeded"),  # 首页 attempt1
		None,  # about:blank 重置
		TimeoutError("Timeout 15000ms exceeded"),  # 首页 attempt2
		None,  # 最后一次 about:blank 重置
	]
	mock_page.wait_for_load_state.side_effect = Exception("Timeout 3000ms exceeded")
	mock_page.evaluate.return_value = "UA"

	mock_context = MagicMock()
	mock_context.new_page.return_value = mock_page
	mock_context.cookies.side_effect = [
		[{"name": "wt2", "value": "token", "domain": ".zhipin.com"}],
		[
			{"name": "wt2", "value": "token", "domain": ".zhipin.com"},
			{"name": "__zp_stoken__", "value": "jar-stoken", "domain": ".zhipin.com"},
		],
	]

	mock_browser = MagicMock()
	mock_browser.new_context.return_value = mock_context

	with patch("boss_agent_cli.auth.browser.sync_playwright", return_value=_mock_playwright_context(mock_browser)):
		with patch("boss_agent_cli.auth.browser._extract_stoken") as mock_extract:
			result = login_via_browser(timeout=2, platform="zhipin")

	assert result["stoken"] == "jar-stoken"
	assert result["user_agent"] == "UA"
	# 首页未加载时不得对页面 evaluate 提取 stoken（避免 patchright 永久挂起）
	mock_extract.assert_not_called()
	mock_browser.close.assert_called_once()


def test_refresh_stoken_raises_when_home_nav_stalls_and_jar_empty():
	mock_page = MagicMock()
	mock_page.goto.side_effect = TimeoutError("Timeout 15000ms exceeded")
	mock_page.wait_for_load_state.side_effect = Exception("Timeout 3000ms exceeded")

	mock_context = MagicMock()
	mock_context.new_page.return_value = mock_page
	mock_context.cookies.return_value = []

	mock_browser = MagicMock()
	mock_browser.new_context.return_value = mock_context

	with patch("boss_agent_cli.auth.browser.sync_playwright", return_value=_mock_playwright_context(mock_browser)):
		with patch("boss_agent_cli.auth.browser._extract_stoken") as mock_extract:
			# 与 CDP 路径同口径：刷新拿不到 stoken 是失败，不能把空串当成功
			# 返回、覆盖调用方本地的旧 stoken（Issue #1305）。
			with pytest.raises(RuntimeError, match="页面未生成 stoken"):
				refresh_stoken({"wt2": "cookie"}, "UA")

	mock_extract.assert_not_called()
	mock_browser.close.assert_called_once()


def test_refresh_stoken_falls_back_to_cookie_jar_when_home_nav_stalls():
	mock_page = MagicMock()
	mock_page.goto.side_effect = TimeoutError("Timeout 15000ms exceeded")
	mock_page.wait_for_load_state.side_effect = Exception("Timeout 3000ms exceeded")

	mock_context = MagicMock()
	mock_context.new_page.return_value = mock_page
	mock_context.cookies.return_value = [{"name": "__zp_stoken__", "value": "jar-stoken", "domain": ".zhipin.com"}]

	mock_browser = MagicMock()
	mock_browser.new_context.return_value = mock_context

	with patch("boss_agent_cli.auth.browser.sync_playwright", return_value=_mock_playwright_context(mock_browser)):
		with patch("boss_agent_cli.auth.browser._extract_stoken") as mock_extract:
			result = refresh_stoken({"wt2": "cookie"}, "UA")

	assert result == "jar-stoken"
	mock_extract.assert_not_called()
	mock_browser.close.assert_called_once()


def test_warm_home_for_runtime_reports_false_when_goto_stalls():
	mock_page = MagicMock()
	mock_page.goto.side_effect = TimeoutError("Timeout 15000ms exceeded")
	mock_page.wait_for_load_state.side_effect = Exception("Timeout 3000ms exceeded")

	assert _warm_home_for_runtime(mock_page, HOME_URL, stage="test") is False


def test_warm_home_for_runtime_rejects_untrusted_final_url():
	mock_page = MagicMock()
	mock_page.url = "https://evil.example/landing"
	mock_page.goto.return_value = None

	with pytest.raises(RuntimeError, match="最终地址"):
		_warm_home_for_runtime(mock_page, HOME_URL, stage="test")


def test_security_page_classifier_ignores_untrusted_page_origin():
	"""外域伪造安全页路径不能进入平台风控分类。"""
	mock_page = MagicMock()
	mock_page.url = "https://evil.example/web/passport/zp/security.html"

	with patch(
		"boss_agent_cli.api.zhipin_errors.platform_risk_page_response",
		return_value={"code": 36, "message": "should not classify"},
	) as classify:
		_raise_if_security_page(mock_page)

	classify.assert_not_called()


def test_warm_home_for_runtime_reports_true_when_goto_succeeds():
	mock_page = MagicMock()
	mock_page.goto.return_value = None
	mock_page.wait_for_load_state.side_effect = Exception("Timeout 3000ms exceeded")

	assert _warm_home_for_runtime(mock_page, HOME_URL, stage="test") is True


def test_warm_home_for_runtime_retries_and_recovers_when_goto_stalls_then_succeeds():
	mock_page = MagicMock()
	# 首次 goto 卡住超时 → about:blank 重置 → 第二次 goto 成功
	mock_page.goto.side_effect = [TimeoutError("Timeout 15000ms exceeded"), None, None]
	mock_page.wait_for_load_state.side_effect = Exception("Timeout 3000ms exceeded")

	assert _warm_home_for_runtime(mock_page, HOME_URL, stage="test") is True
	# home 尝试 2 次 + 1 次 about:blank 重置
	assert mock_page.goto.call_count == 3


def test_warm_home_for_runtime_returns_false_after_all_retries_exhausted():
	mock_page = MagicMock()
	# 两次 goto 均卡住；about:blank 重置成功但无法恢复首页
	mock_page.goto.side_effect = [
		TimeoutError("Timeout 15000ms exceeded"),
		None,
		TimeoutError("Timeout 15000ms exceeded"),
		None,
	]
	mock_page.wait_for_load_state.side_effect = Exception("Timeout 3000ms exceeded")

	assert _warm_home_for_runtime(mock_page, HOME_URL, stage="test") is False


def test_safe_user_agent_swallows_evaluate_error():
	mock_page = MagicMock()
	mock_page.evaluate.side_effect = RuntimeError("user agent unavailable")

	assert _safe_user_agent(mock_page) == ""


@patch("boss_agent_cli.auth.browser.probe_cdp", return_value="ws://localhost/devtools/browser")
@patch("boss_agent_cli.auth.browser.time.sleep", return_value=None)
def test_login_via_cdp_extracts_stoken_when_home_loads(mock_sleep, mock_probe_cdp):
	mock_context = MagicMock()
	mock_launcher, mock_playwright, mock_page = _mock_cdp_playwright(mock_context)
	mock_page.evaluate.return_value = "UA"
	mock_page.goto.return_value = None
	mock_context.cookies.return_value = [{"name": "wt2", "value": "token", "domain": ".zhipin.com"}]

	with patch("boss_agent_cli.auth.browser.sync_playwright", return_value=mock_launcher):
		with patch("boss_agent_cli.auth.browser._extract_stoken", return_value="cdp-stoken"):
			result = login_via_cdp(timeout=1)

	assert result["stoken"] == "cdp-stoken"
	assert result["user_agent"] == "UA"


@patch("boss_agent_cli.auth.browser.probe_cdp", return_value="ws://localhost/devtools/browser")
@patch("boss_agent_cli.auth.browser.time.sleep", return_value=None)
def test_login_via_cdp_falls_back_to_cookie_jar_stoken_when_home_stalls(mock_sleep, mock_probe_cdp):
	mock_context = MagicMock()
	mock_launcher, mock_playwright, mock_page = _mock_cdp_playwright(mock_context)
	mock_page.evaluate.return_value = "UA"
	mock_page.goto.side_effect = TimeoutError("Timeout 15000ms exceeded")
	mock_page.wait_for_load_state.side_effect = Exception("Timeout 3000ms exceeded")
	mock_context.cookies.return_value = [
		{"name": "wt2", "value": "token", "domain": ".zhipin.com"},
		{"name": "__zp_stoken__", "value": "jar-stoken", "domain": ".zhipin.com"},
	]

	with patch("boss_agent_cli.auth.browser.sync_playwright", return_value=mock_launcher):
		with patch("boss_agent_cli.auth.browser._extract_stoken") as mock_extract:
			result = login_via_cdp(timeout=1)

	assert result["stoken"] == "jar-stoken"
	mock_extract.assert_not_called()
	# Blocker 回归（review #406）：首页卡住时 UA/stoken 都不得对页面 evaluate
	# （patchright 在执行上下文无法建立时永久挂起、不抛异常）。
	mock_page.evaluate.assert_not_called()


@patch("boss_agent_cli.auth.browser.probe_cdp", return_value="ws://localhost/devtools/browser")
@patch("boss_agent_cli.auth.browser.time.sleep", return_value=None)
def test_refresh_stoken_via_cdp_falls_back_to_cookie_jar(mock_sleep, mock_probe_cdp):
	mock_context = MagicMock()
	mock_launcher, mock_playwright, mock_page = _mock_cdp_playwright(mock_context)
	mock_page.goto.side_effect = TimeoutError("Timeout 15000ms exceeded")
	mock_page.wait_for_load_state.side_effect = Exception("Timeout 3000ms exceeded")
	mock_context.cookies.return_value = [{"name": "__zp_stoken__", "value": "jar-stoken", "domain": ".zhipin.com"}]

	with patch("boss_agent_cli.auth.browser.sync_playwright", return_value=mock_launcher):
		result = refresh_stoken_via_cdp()

	assert result == "jar-stoken"
	mock_playwright.stop.assert_called_once()


# ── 复用已登录 CDP 会话（对齐 #390 之后补齐 #382 意图） ──────────────


def test_zhipin_url_and_cookie_domain_use_exact_host_validation() -> None:
	assert is_zhipin_url("https://www.zhipin.com/web/geek/job")
	assert not is_zhipin_url("https://not-zhipin.com/")  # 子串陷阱
	assert not is_zhipin_url("https://zhipin.com.evil.example/")
	assert _is_cookie_domain(".zhipin.com", ".zhipin.com")
	assert not _is_cookie_domain("not-zhipin.com", ".zhipin.com")  # 子串匹配会误放行


def test_find_logged_in_context_propagates_cookie_read_failure() -> None:
	"""读取一个 context 的登录态失败时，不得继续选择其他 context。"""
	failed_context = MagicMock()
	failed_context.cookies.side_effect = RuntimeError("CDP target closed")
	other_account = MagicMock()
	other_account.cookies.return_value = [
		{"name": "wt2", "value": "other-account", "domain": ".zhipin.com"}
	]

	with pytest.raises(RuntimeError, match="CDP target closed"):
		_find_logged_in_context(
			[failed_context, other_account], cookie_domain="zhipin.com", success_cookie="wt2"
		)

	other_account.cookies.assert_not_called()


def test_find_logged_in_context_rejects_malformed_cookie_without_fallback() -> None:
	"""畸形 cookie 不能被当成空 jar，并继续选择后续账号 context。"""
	malformed_context = MagicMock()
	malformed_context.cookies.return_value = [object()]
	other_account = MagicMock()
	other_account.cookies.return_value = [
		{"name": "wt2", "value": "other-account", "domain": ".zhipin.com"}
	]

	with pytest.raises(AttributeError):
		_find_logged_in_context(
			[malformed_context, other_account], cookie_domain="zhipin.com", success_cookie="wt2"
		)

	other_account.cookies.assert_not_called()


@pytest.mark.parametrize("reverse", [False, True])
def test_find_logged_in_context_rejects_different_accounts_across_contexts(reverse: bool) -> None:
	first_account = MagicMock()
	first_account.cookies.return_value = [
		{"name": "wt2", "value": "account-a", "domain": ".zhipin.com"}
	]
	second_account = MagicMock()
	second_account.cookies.return_value = [
		{"name": "wt2", "value": "account-b", "domain": ".zhipin.com"}
	]
	contexts = [first_account, second_account]
	if reverse:
		contexts.reverse()

	with pytest.raises(ValueError, match="不同账号"):
		_find_logged_in_context(contexts, cookie_domain="zhipin.com", success_cookie="wt2")

	first_account.cookies.assert_called_once()
	second_account.cookies.assert_called_once()


def test_find_logged_in_context_accepts_same_account_in_multiple_contexts() -> None:
	first_account = MagicMock()
	first_account.cookies.return_value = [
		{"name": "wt2", "value": "account-a", "domain": ".zhipin.com"}
	]
	second_account = MagicMock()
	second_account.cookies.return_value = [
		{"name": "wt2", "value": "account-a", "domain": ".zhipin.com"}
	]

	context, index, fingerprint = _find_logged_in_context(
		[first_account, second_account], cookie_domain="zhipin.com", success_cookie="wt2"
	)

	assert context is first_account
	assert index == 0
	assert fingerprint
	first_account.cookies.assert_called_once()
	second_account.cookies.assert_called_once()


@patch("boss_agent_cli.auth.browser.probe_cdp", return_value="ws://localhost/devtools/browser")
def test_login_via_cdp_stops_on_different_accounts_across_contexts(mock_probe_cdp) -> None:
	first_account = MagicMock()
	first_account.pages = []
	first_account.cookies.return_value = [
		{"name": "wt2", "value": "account-a", "domain": ".zhipin.com"}
	]
	second_account = MagicMock()
	second_account.pages = []
	second_account.cookies.return_value = [
		{"name": "wt2", "value": "account-b", "domain": ".zhipin.com"}
	]
	mock_browser = MagicMock()
	mock_browser.contexts = [first_account, second_account]
	mock_launcher = MagicMock()
	mock_launcher.start.return_value.chromium.connect_over_cdp.return_value = mock_browser

	with patch("boss_agent_cli.auth.browser.sync_playwright", return_value=mock_launcher):
		with pytest.raises(ValueError, match="不同账号"):
			login_via_cdp(timeout=1)

	first_account.new_page.assert_not_called()
	second_account.new_page.assert_not_called()
	mock_launcher.start.return_value.stop.assert_called_once()


@pytest.mark.parametrize(
	("cookies", "expected"),
	[
		([
			{"name": "wt2", "value": "account-a", "domain": ".zhipin.com", "path": "/"},
			{"name": "wt2", "value": "account-a", "domain": "www.zhipin.com", "path": "/wapi"},
		], "account-a"),
		([
			{"name": "wt2", "value": "account-a", "domain": ".zhipin.com", "path": "/"},
			{"name": "wt2", "value": "account-b", "domain": "www.zhipin.com", "path": "/wapi"},
		], None),
		([ {"name": "wt2", "value": "", "domain": ".zhipin.com"} ], None),
		([], ""),
	],
)
def test_unique_primary_cookie_snapshot_requires_one_consistent_value(cookies, expected) -> None:
	context = MagicMock()
	context.cookies.return_value = cookies

	_matching, value = _unique_primary_cookie(context, cookie_domain="zhipin.com", success_cookie="wt2")

	assert _matching == cookies
	assert value == expected


def test_find_zhipin_page_rejects_http_tabs() -> None:
	http_page = MagicMock(url="http://www.zhipin.com/web/geek/job")
	https_page = MagicMock(url="https://www.zhipin.com/web/geek/recommend")

	assert _find_zhipin_page([http_page, https_page]) is https_page
	assert _find_zhipin_page([http_page]) is None


def _make_logged_and_empty_contexts() -> tuple[MagicMock, MagicMock]:
	logged_ctx = MagicMock()
	logged_ctx.cookies.return_value = [
		{"name": "wt2", "value": "tok", "domain": ".zhipin.com"},
		{"name": "__zp_stoken__", "value": "jar-stoken", "domain": ".zhipin.com"},
	]
	empty_ctx = MagicMock()
	empty_ctx.cookies.return_value = []
	return logged_ctx, empty_ctx


@patch("boss_agent_cli.auth.browser.probe_cdp", return_value="ws://localhost/devtools/browser")
@patch("boss_agent_cli.auth.browser.time.sleep", return_value=None)
def test_login_via_cdp_selects_logged_in_context_even_when_not_first(mock_sleep, mock_probe_cdp):
	logged_ctx, empty_ctx = _make_logged_and_empty_contexts()
	logged_ctx.pages = []
	empty_ctx.pages = []

	mock_browser = MagicMock()
	mock_browser.contexts = [empty_ctx, logged_ctx]
	mock_launcher = MagicMock()
	mock_launcher.start.return_value.chromium.connect_over_cdp.return_value = mock_browser

	with patch("boss_agent_cli.auth.browser.sync_playwright", return_value=mock_launcher):
		result = login_via_cdp(timeout=1)

	assert result["cookies"]["wt2"] == "tok"
	empty_ctx.new_page.assert_not_called()  # 绝不在未登录 context 中创建页签
	logged_ctx.new_page.assert_called_once()


@patch("boss_agent_cli.auth.browser.probe_cdp", return_value="ws://localhost/devtools/browser")
@patch("boss_agent_cli.auth.browser.time.sleep", return_value=None)
def test_login_via_cdp_reuse_prints_context_index_and_account_fingerprint(mock_sleep, mock_probe_cdp, capsys):
	"""复用已登录 context 时，stderr 必须打出 context 序号 + 不可逆账号指纹（多 context 歧义）。"""
	logged_ctx, empty_ctx = _make_logged_and_empty_contexts()
	logged_ctx.pages = []
	empty_ctx.pages = []
	mock_browser = MagicMock()
	mock_browser.contexts = [empty_ctx, logged_ctx]  # 命中第 2 个
	mock_launcher = MagicMock()
	mock_launcher.start.return_value.chromium.connect_over_cdp.return_value = mock_browser

	with patch("boss_agent_cli.auth.browser.sync_playwright", return_value=mock_launcher):
		login_via_cdp(timeout=1)

	err = capsys.readouterr().err
	assert "context 2/2" in err  # 选中第 2 个 context
	assert "账号指纹" in err
	# 指纹不可逆：不得泄露 cookie 原值
	assert "tok" not in err
	# 多 context 时给出纠正提示
	assert "多个浏览器 context" in err


@patch("boss_agent_cli.auth.browser.probe_cdp", return_value="ws://localhost/devtools/browser")
@patch("boss_agent_cli.auth.browser.time.sleep", return_value=None)
def test_login_via_cdp_reuses_existing_zhipin_page_without_login_nav(mock_sleep, mock_probe_cdp):
	logged_ctx, _ = _make_logged_and_empty_contexts()
	existing_page = MagicMock()
	existing_page.url = "https://www.zhipin.com/web/geek/job"
	logged_ctx.pages = [existing_page]

	mock_browser = MagicMock()
	mock_browser.contexts = [logged_ctx]
	mock_launcher = MagicMock()
	mock_launcher.start.return_value.chromium.connect_over_cdp.return_value = mock_browser

	with (
		patch("boss_agent_cli.auth.browser.sync_playwright", return_value=mock_launcher),
		patch("boss_agent_cli.auth.browser._extract_stoken") as mock_extract,
	):
		result = login_via_cdp(timeout=1)

	existing_page.goto.assert_not_called()  # 不导航登录页、不轮询等待
	existing_page.close.assert_not_called()  # 只清理本次调用创建的页签
	assert result["stoken"] == "jar-stoken"  # 复用页签优先信 cookie jar
	mock_extract.assert_not_called()


@patch("boss_agent_cli.auth.browser.probe_cdp", return_value="ws://localhost/devtools/browser")
@patch("boss_agent_cli.auth.browser.time.sleep", return_value=None)
def test_login_via_cdp_logged_in_without_suitable_page_warms_new_page(mock_sleep, mock_probe_cdp):
	logged_ctx, _ = _make_logged_and_empty_contexts()
	# 没有 jar stoken 时验证新首页的页面提取；最终 jar 有值的优先级另有回归覆盖。
	logged_ctx.cookies.return_value = [{"name": "wt2", "value": "tok", "domain": ".zhipin.com"}]
	logged_ctx.pages = []
	mock_launcher, mock_playwright, mock_page = _mock_cdp_playwright(logged_ctx)
	mock_page.evaluate.return_value = "UA"

	with (
		patch("boss_agent_cli.auth.browser.sync_playwright", return_value=mock_launcher),
		patch("boss_agent_cli.auth.browser._extract_stoken", return_value="page-stoken") as mock_extract,
	):
		result = login_via_cdp(timeout=1)

	# 首页确认加载后按 #390 语义走页面提取
	assert result["stoken"] == "page-stoken"
	mock_extract.assert_called_once()
	assert result["user_agent"] == "UA"
	# 新建页签必须经 _warm_home_for_runtime 回首页（domcontentloaded）
	mock_page.goto.assert_called_once()
	assert mock_page.goto.call_args.kwargs["wait_until"] == "domcontentloaded"


@patch("boss_agent_cli.auth.browser.probe_cdp", return_value="ws://localhost/devtools/browser")
@patch("boss_agent_cli.auth.browser.time.sleep", return_value=None)
def test_login_via_cdp_new_page_stalled_falls_back_to_cookie_jar(mock_sleep, mock_probe_cdp):
	"""复用登录态但新建页签首页卡住：不得对页面 evaluate，回退 cookie jar。"""
	logged_ctx, _ = _make_logged_and_empty_contexts()
	logged_ctx.pages = []
	mock_launcher, mock_playwright, mock_page = _mock_cdp_playwright(logged_ctx)
	mock_page.goto.side_effect = TimeoutError("Timeout 15000ms exceeded")
	mock_page.wait_for_load_state.side_effect = Exception("Timeout 3000ms exceeded")

	with (
		patch("boss_agent_cli.auth.browser.sync_playwright", return_value=mock_launcher),
		patch("boss_agent_cli.auth.browser._extract_stoken") as mock_extract,
	):
		result = login_via_cdp(timeout=1)

	assert result["stoken"] == "jar-stoken"
	mock_extract.assert_not_called()
	# 首页卡住（home_loaded=False）时 UA 也不得 evaluate（blocker 回归）
	mock_page.evaluate.assert_not_called()


def _make_reuse_page_context(*, jar_stoken: str | None) -> tuple[MagicMock, MagicMock]:
	"""构造「已登录 context + 既有 zhipin 页签」，jar_stoken=None 表示 cookie jar 缺 stoken。"""
	logged_ctx = MagicMock()
	cookies = [{"name": "wt2", "value": "tok", "domain": ".zhipin.com"}]
	if jar_stoken is not None:
		cookies.append({"name": "__zp_stoken__", "value": jar_stoken, "domain": ".zhipin.com"})
	logged_ctx.cookies.return_value = cookies
	existing_page = MagicMock()
	existing_page.url = "https://www.zhipin.com/web/geek/job"
	logged_ctx.pages = [existing_page]
	return logged_ctx, existing_page


@patch("boss_agent_cli.auth.browser.probe_cdp", return_value="ws://localhost/devtools/browser")
@patch("boss_agent_cli.auth.browser.time.sleep", return_value=None)
def test_login_via_cdp_reuse_page_extracts_stoken_when_ready(mock_sleep, mock_probe_cdp):
	"""复用既有页签 + jar 缺 stoken：有界确认就绪后采 UA 并提取 stoken（核心新路径 277-298）。"""
	logged_ctx, existing_page = _make_reuse_page_context(jar_stoken=None)
	mock_browser = MagicMock()
	mock_browser.contexts = [logged_ctx]
	mock_launcher = MagicMock()
	mock_launcher.start.return_value.chromium.connect_over_cdp.return_value = mock_browser
	existing_page.evaluate.return_value = "UA"

	with (
		patch("boss_agent_cli.auth.browser.sync_playwright", return_value=mock_launcher),
		patch("boss_agent_cli.auth.browser._extract_stoken", return_value="page-stoken") as mock_extract,
	):
		result = login_via_cdp(timeout=1)

	existing_page.goto.assert_not_called()  # 复用页签不导航
	existing_page.wait_for_load_state.assert_called_once_with("domcontentloaded", timeout=_NAV_TIMEOUT_MS)
	mock_extract.assert_called_once()  # 页面就绪后提取 stoken
	assert result["stoken"] == "page-stoken"
	assert result["user_agent"] == "UA"  # 就绪后才采 UA


@patch("boss_agent_cli.auth.browser.probe_cdp", return_value="ws://localhost/devtools/browser")
@patch("boss_agent_cli.auth.browser.time.sleep", return_value=None)
def test_login_via_cdp_reuse_page_with_jar_stoken_skips_extract_but_collects_ua(mock_sleep, mock_probe_cdp):
	"""复用既有页签 + jar 已有 stoken：不调 _extract_stoken，但 UA 仍在就绪后采集。"""
	logged_ctx, existing_page = _make_reuse_page_context(jar_stoken="jar-stoken")
	mock_browser = MagicMock()
	mock_browser.contexts = [logged_ctx]
	mock_launcher = MagicMock()
	mock_launcher.start.return_value.chromium.connect_over_cdp.return_value = mock_browser
	existing_page.evaluate.return_value = "UA"

	with (
		patch("boss_agent_cli.auth.browser.sync_playwright", return_value=mock_launcher),
		patch("boss_agent_cli.auth.browser._extract_stoken") as mock_extract,
	):
		result = login_via_cdp(timeout=1)

	existing_page.goto.assert_not_called()
	mock_extract.assert_not_called()  # jar 已有 stoken，不做页面提取
	assert result["stoken"] == "jar-stoken"
	# UA 仍需就绪门禁后采集（result["user_agent"] 是必需输出）
	existing_page.wait_for_load_state.assert_called_once_with("domcontentloaded", timeout=_NAV_TIMEOUT_MS)
	assert result["user_agent"] == "UA"


@patch("boss_agent_cli.auth.browser.probe_cdp", return_value="ws://localhost/devtools/browser")
@patch("boss_agent_cli.auth.browser.time.sleep", return_value=None)
def test_login_via_cdp_reuse_stalled_page_is_not_evaluated(mock_sleep, mock_probe_cdp):
	"""复用既有页签 + jar 缺 stoken + 页面卡住：_extract_stoken 与 evaluate 都不调用。"""
	logged_ctx, existing_page = _make_reuse_page_context(jar_stoken=None)
	mock_browser = MagicMock()
	mock_browser.contexts = [logged_ctx]
	mock_launcher = MagicMock()
	mock_launcher.start.return_value.chromium.connect_over_cdp.return_value = mock_browser
	existing_page.wait_for_load_state.side_effect = Exception("Timeout 15000ms exceeded")

	with (
		patch("boss_agent_cli.auth.browser.sync_playwright", return_value=mock_launcher),
		patch("boss_agent_cli.auth.browser._extract_stoken") as mock_extract,
	):
		with pytest.raises(IncompleteCDPSessionError):
			login_via_cdp(timeout=1)

	existing_page.goto.assert_not_called()
	existing_page.wait_for_load_state.assert_called_once_with("domcontentloaded", timeout=_NAV_TIMEOUT_MS)
	mock_extract.assert_not_called()
	existing_page.evaluate.assert_not_called()  # 页面卡住：UA 也不采；缺 stoken 不再保存部分会话
	existing_page.close.assert_not_called()


# ── login --force：不复用既有登录态（Issue #424） ─────────────────


def test_clear_platform_cookies_only_touches_target_domain_variants():
	"""按实际存在的 domain 值逐一清除：.zhipin.com 与 www.zhipin.com 都清，evil-zhipin.com 与其他站点不动。"""
	from boss_agent_cli.auth.browser import _clear_platform_cookies

	ctx = MagicMock()
	ctx.cookies.return_value = [
		{"name": "wt2", "value": "tok", "domain": ".zhipin.com"},
		{"name": "__zp_stoken__", "value": "s", "domain": "www.zhipin.com"},
		{"name": "x", "value": "1", "domain": "evil-zhipin.com"},
		{"name": "y", "value": "2", "domain": "zhipin.com.attacker.net"},
		{"name": "sid", "value": "3", "domain": ".github.com"},
	]

	_clear_platform_cookies(ctx, cookie_domain="zhipin.com")

	cleared = sorted(call.kwargs["domain"] for call in ctx.clear_cookies.call_args_list)
	assert cleared == [".zhipin.com", "www.zhipin.com"]


@patch("boss_agent_cli.auth.browser.probe_cdp", return_value="ws://localhost/devtools/browser")
@patch("boss_agent_cli.auth.browser.time.sleep", return_value=None)
def test_login_via_cdp_force_skips_reuse_clears_platform_cookies_and_scans(mock_sleep, mock_probe_cdp, capsys):
	"""reuse_existing=False：不扫描已登录 context、清掉目标平台 cookie、打开登录页并轮询新登录态。"""
	logged_ctx, existing_page = _make_reuse_page_context(jar_stoken="stale-stoken")
	# 清除后第一次轮询没有 wt2（已清），第二次出现新扫码产生的 wt2
	logged_ctx.cookies.side_effect = [
		[{"name": "wt2", "value": "stale", "domain": ".zhipin.com"}],  # _clear_platform_cookies 枚举
		[],  # 轮询第 1 次：已清
		[{"name": "wt2", "value": "fresh", "domain": ".zhipin.com"}],  # 轮询第 2 次：新登录
		[{"name": "wt2", "value": "fresh", "domain": ".zhipin.com"}],  # 页面提取前快照
		[{"name": "wt2", "value": "fresh", "domain": ".zhipin.com"}],  # 身份头采集后最终读取
	]
	mock_launcher, _, new_page = _mock_cdp_playwright(logged_ctx)
	new_page.evaluate.return_value = "UA"

	with (
		patch("boss_agent_cli.auth.browser.sync_playwright", return_value=mock_launcher),
		patch("boss_agent_cli.auth.browser._find_logged_in_context") as mock_find,
		patch("boss_agent_cli.auth.browser._extract_stoken", return_value="fresh-stoken"),
	):
		result = login_via_cdp(timeout=3, reuse_existing=False)

	mock_find.assert_not_called()  # 不扫描、不复用
	logged_ctx.clear_cookies.assert_called_once_with(domain=".zhipin.com")
	existing_page.goto.assert_not_called()  # 既有页签不动
	new_page.goto.assert_any_call(LOGIN_PAGE_URL, wait_until="commit", timeout=_NAV_TIMEOUT_MS)
	assert result["cookies"]["wt2"] == "fresh"
	assert result["stoken"] == "fresh-stoken"
	assert "--force" in capsys.readouterr().err


@patch("boss_agent_cli.auth.browser.probe_cdp", return_value="ws://localhost/devtools/browser")
@patch("boss_agent_cli.auth.browser.time.sleep", return_value=None)
def test_login_via_cdp_default_still_reuses_without_clearing(mock_sleep, mock_probe_cdp):
	"""默认 reuse_existing=True 行为不变：复用已登录 context，绝不清 cookie。"""
	logged_ctx, existing_page = _make_reuse_page_context(jar_stoken="jar-stoken")
	mock_browser = MagicMock()
	mock_browser.contexts = [logged_ctx]
	mock_launcher = MagicMock()
	mock_launcher.start.return_value.chromium.connect_over_cdp.return_value = mock_browser

	with patch("boss_agent_cli.auth.browser.sync_playwright", return_value=mock_launcher):
		result = login_via_cdp(timeout=1)

	logged_ctx.clear_cookies.assert_not_called()
	existing_page.goto.assert_not_called()
	assert result["stoken"] == "jar-stoken"


# ── 复用登录态的只读探测（Issue #424 第二步） ─────────────────


def _evaluate_router(probe_result):
	"""UA 采集与探测共用 page.evaluate：按脚本内容分流。"""

	def _route(script, arg=None):
		if "fetch(" in script:
			if isinstance(probe_result, dict) and "__auth_response_url__" not in probe_result:
				return {**probe_result, "__auth_response_url__": "https://www.zhipin.com/wapi/zpuser/info"}
			return probe_result
		return "UA"

	return _route


@pytest.mark.parametrize(
	("probe_result", "expected"),
	[
		({"code": 0, "zpData": {"name": "x"}, "__auth_response_url__": "https://www.zhipin.com/wapi/zpuser/info"}, "valid"),
		({"code": 37, "message": "stoken 已过期", "__auth_response_url__": "https://www.zhipin.com/wapi/zpuser/info"}, "stale"),
		({"code": 5, "message": "未登录", "__auth_response_url__": "https://www.zhipin.com/wapi/zpuser/info"}, "stale"),
		({"code": -1, "message": "TypeError: Failed to fetch"}, "unverified"),
		("not-a-dict", "unverified"),
	],
)
def test_probe_reused_session_classifies_user_info_response(probe_result, expected):
	from boss_agent_cli.auth.browser import _probe_reused_session

	page = MagicMock()
	page.evaluate.return_value = probe_result
	assert _probe_reused_session(page, platform="zhipin") == expected
	page.evaluate.assert_called_once()


@pytest.mark.parametrize("response_url", ["http://www.zhipin.com/wapi/zpuser/info", "https://evil.example/wapi/zpuser/info"])
def test_probe_reused_session_rejects_unsafe_response_url(response_url):
	from boss_agent_cli.auth.browser import _probe_reused_session

	page = MagicMock()
	page.evaluate.return_value = {"code": 0, "zpData": {"name": "x"}, "__auth_response_url__": response_url}
	assert _probe_reused_session(page, platform="zhipin") == "unverified"


def test_probe_reused_session_raises_on_platform_risk():
	from boss_agent_cli.api.client import AccountRiskError, EnvironmentRiskError
	from boss_agent_cli.auth.browser import _probe_reused_session

	page = MagicMock()
	page.evaluate.return_value = {"code": 36, "message": "检测到异常行为"}
	with pytest.raises(AccountRiskError):
		_probe_reused_session(page, platform="zhipin")

	page.evaluate.return_value = {"code": 37, "message": "环境存在异常"}
	with pytest.raises(EnvironmentRiskError):
		_probe_reused_session(page, platform="zhipin")


def test_probe_reused_session_skips_non_zhipin_and_evaluate_failure():
	from boss_agent_cli.auth.browser import _probe_reused_session

	page = MagicMock()
	assert _probe_reused_session(page, platform="otherplat") == "unverified"
	page.evaluate.assert_not_called()

	page.evaluate.side_effect = RuntimeError("target closed")
	assert _probe_reused_session(page, platform="zhipin") == "unverified"


def test_probe_reused_session_redacts_control_characters_in_logger(monkeypatch):
	from boss_agent_cli.auth.browser import _probe_reused_session

	page = MagicMock()
	page.evaluate.side_effect = RuntimeError("\x1b]0;spoof\x07 token=abc123\x00")
	with patch("boss_agent_cli.auth.browser._logger") as logger:
		assert _probe_reused_session(page, platform="zhipin") == "unverified"
	message = logger.debug.call_args.args[1]
	assert message == "]0;spoof token=[REDACTED]"
	assert "\x1b" not in message and "\x07" not in message and "\x00" not in message


def test_capture_identity_redacts_control_characters_in_logger(monkeypatch):
	from boss_agent_cli.auth.browser import _capture_identity_from_probe_page

	page = MagicMock()
	page.url = ""
	page.goto.side_effect = RuntimeError("\x1b[31m token=abc123\x1b[0m\x00")
	context = MagicMock()
	context.new_page.return_value = page
	with patch("boss_agent_cli.auth.browser._logger") as logger:
		assert _capture_identity_from_probe_page(context, HOME_URL) == {}
	message = logger.info.call_args.args[1]
	assert message == "[31m token=[REDACTED]"
	assert "\x1b" not in message and "\x00" not in message


@pytest.mark.parametrize("jar_stoken", [None, "stale-stoken"])
@patch("boss_agent_cli.auth.browser.probe_cdp", return_value="ws://localhost/devtools/browser")
@patch("boss_agent_cli.auth.browser.time.sleep", return_value=None)
def test_login_via_cdp_reuse_stale_session_raises_and_does_not_return_credentials(mock_sleep, mock_probe_cdp, capsys, jar_stoken):
	"""复用命中但探测返回未登录：抛 ReusedSessionStaleError，不返回死凭证，页签清理照常。"""
	from boss_agent_cli.auth.browser import ReusedSessionStaleError

	logged_ctx, existing_page = _make_reuse_page_context(jar_stoken=jar_stoken)
	existing_page.evaluate.side_effect = _evaluate_router({"code": 37, "message": "stoken 已过期"})
	mock_browser = MagicMock()
	mock_browser.contexts = [logged_ctx]
	mock_launcher = MagicMock()
	mock_launcher.start.return_value.chromium.connect_over_cdp.return_value = mock_browser

	with patch("boss_agent_cli.auth.browser.sync_playwright", return_value=mock_launcher):
		with pytest.raises(ReusedSessionStaleError):
			login_via_cdp(timeout=1)

	existing_page.goto.assert_not_called()  # 既有页签仍不导航
	existing_page.close.assert_not_called()  # 不是本次创建的页签，不关
	mock_launcher.start.return_value.stop.assert_called_once()


@patch("boss_agent_cli.auth.browser.probe_cdp", return_value="ws://localhost/devtools/browser")
@patch("boss_agent_cli.auth.browser.time.sleep", return_value=None)
def test_login_via_cdp_reuse_valid_session_returns_credentials(mock_sleep, mock_probe_cdp, capsys):
	logged_ctx, existing_page = _make_reuse_page_context(jar_stoken="jar-stoken")
	existing_page.evaluate.side_effect = _evaluate_router({"code": 0, "zpData": {}})
	mock_browser = MagicMock()
	mock_browser.contexts = [logged_ctx]
	mock_launcher = MagicMock()
	mock_launcher.start.return_value.chromium.connect_over_cdp.return_value = mock_browser

	with patch("boss_agent_cli.auth.browser.sync_playwright", return_value=mock_launcher):
		result = login_via_cdp(timeout=1)

	assert result["cookies"]["wt2"] == "tok"
	assert result["user_agent"] == "UA"
	assert "已通过只读验证" in capsys.readouterr().err


@patch("boss_agent_cli.auth.browser.probe_cdp", return_value="ws://localhost/devtools/browser")
@patch("boss_agent_cli.auth.browser.time.sleep", return_value=None)
def test_login_via_cdp_reuse_stalled_page_skips_probe_and_warns(mock_sleep, mock_probe_cdp, capsys):
	"""页面未就绪时不做探测（否则 evaluate 会挂起），按 unverified 继续并提示 --force。"""
	logged_ctx, existing_page = _make_reuse_page_context(jar_stoken="jar-stoken")
	existing_page.wait_for_load_state.side_effect = RuntimeError("stalled")
	mock_browser = MagicMock()
	mock_browser.contexts = [logged_ctx]
	mock_launcher = MagicMock()
	mock_launcher.start.return_value.chromium.connect_over_cdp.return_value = mock_browser

	with patch("boss_agent_cli.auth.browser.sync_playwright", return_value=mock_launcher):
		result = login_via_cdp(timeout=1)

	existing_page.evaluate.assert_not_called()
	assert result["stoken"] == "jar-stoken"
	assert "--force" in capsys.readouterr().err


@patch("boss_agent_cli.auth.browser.probe_cdp", return_value="ws://localhost/devtools/browser")
@patch("boss_agent_cli.auth.browser.time.sleep", return_value=None)
def test_login_via_cdp_reuse_probe_risk_propagates(mock_sleep, mock_probe_cdp):
	from boss_agent_cli.api.client import EnvironmentRiskError

	logged_ctx, existing_page = _make_reuse_page_context(jar_stoken="jar-stoken")
	existing_page.evaluate.side_effect = _evaluate_router({"code": 37, "message": "环境存在异常"})
	mock_browser = MagicMock()
	mock_browser.contexts = [logged_ctx]
	mock_launcher = MagicMock()
	mock_launcher.start.return_value.chromium.connect_over_cdp.return_value = mock_browser

	with patch("boss_agent_cli.auth.browser.sync_playwright", return_value=mock_launcher):
		with pytest.raises(EnvironmentRiskError):
			login_via_cdp(timeout=1)


@patch("boss_agent_cli.auth.browser.time.sleep", return_value=None)
def test_login_via_browser_stops_before_home_nav_when_page_turns_into_security_page(mock_sleep):
	"""采 UA 时页面可能已经跳到安全页：命中即停止，不能再自动导航首页（Issue #863）。

	URL 只在 evaluate 之后才变成安全页，前面的 _raise_if_security_page 都看到登录页，
	只有 UA 采集后的复查能拦住——去掉这层复查就会多发出一次首页导航。
	"""
	security_url = "https://www.zhipin.com/web/passport/zp/security.html"
	mock_page = MagicMock()
	mock_page.goto.return_value = None
	mock_page.wait_for_load_state.side_effect = Exception("Timeout 3000ms exceeded")
	evaluated = {"done": False}
	mock_page.evaluate.side_effect = lambda _script: (evaluated.update(done=True), "UA")[1]
	type(mock_page).url = PropertyMock(side_effect=lambda: security_url if evaluated["done"] else LOGIN_PAGE_URL)

	mock_context = MagicMock()
	mock_context.new_page.return_value = mock_page
	mock_context.cookies.return_value = [{"name": "wt2", "value": "token", "domain": ".zhipin.com"}]

	mock_browser = MagicMock()
	mock_browser.new_context.return_value = mock_context

	from boss_agent_cli.api.client import AccountRiskError

	with patch("boss_agent_cli.auth.browser.sync_playwright", return_value=_mock_playwright_context(mock_browser)):
		with pytest.raises(AccountRiskError) as caught:
			login_via_browser(timeout=2, platform="zhipin")

	assert caught.value.details.get("risk_source") == "security_page"
	assert caught.value.details.get("path") == "/web/passport/zp/security.html"
	# 命中风控后不得再向首页发导航请求
	assert mock_page.goto.call_count == 1
	mock_page.goto.assert_called_once_with(LOGIN_PAGE_URL, wait_until="domcontentloaded", timeout=_NAV_TIMEOUT_MS)
	mock_browser.close.assert_called_once()


@patch("boss_agent_cli.auth.browser.probe_cdp", return_value="ws://localhost/devtools/browser")
@patch("boss_agent_cli.auth.browser.time.sleep", return_value=None)
def test_login_via_cdp_stops_before_home_nav_when_page_turns_into_security_page(mock_sleep, mock_probe_cdp):
	"""CDP 扫码路径同样在采 UA 后复查安全页：命中就不再预热首页（Issue #863）。"""
	security_url = "https://www.zhipin.com/web/passport/zp/security.html"
	mock_context = MagicMock()
	mock_launcher, _mock_playwright, mock_page = _mock_cdp_playwright(mock_context)
	mock_page.goto.return_value = None
	evaluated = {"done": False}
	mock_page.evaluate.side_effect = lambda _script: (evaluated.update(done=True), "UA")[1]
	type(mock_page).url = PropertyMock(side_effect=lambda: security_url if evaluated["done"] else LOGIN_PAGE_URL)
	# 首次读取（复用登录态探测）为空：走未登录扫码路径；轮询第一秒出现 wt2
	mock_context.cookies.side_effect = [
		[],
		[{"name": "wt2", "value": "token", "domain": ".zhipin.com"}],
	]

	from boss_agent_cli.api.client import AccountRiskError

	with patch("boss_agent_cli.auth.browser.sync_playwright", return_value=mock_launcher):
		with pytest.raises(AccountRiskError) as caught:
			login_via_cdp(timeout=2)

	assert caught.value.details.get("risk_source") == "security_page"
	# 登录页 commit 之后命中风控，不得再向首页发导航请求
	mock_page.goto.assert_called_once_with(LOGIN_PAGE_URL, wait_until="commit", timeout=_NAV_TIMEOUT_MS)


# ── CDP 探测非对象响应与连接失败清理（Issue #1421 / #1425） ─────────────


@pytest.mark.parametrize("payload", [[], None, "ws://127.0.0.1/devtools/browser", 42, True], ids=["list", "null", "string", "int", "bool"])
@patch("httpx.get")
def test_probe_cdp_non_object_payload_reports_unavailable(mock_get, payload):
	"""`/json/version` 返回非对象 JSON 时按 CDP 不可用处理，不得抛 AttributeError（Issue #1421）。

	探测异常会从 ``AuthManager.login`` 的降级链之外冒泡，即使非 ``--cdp`` 强制模式也会
	直接中止，不再降级到 patchright 扫码；``force_refresh`` 同样会误报网络错误。
	"""
	mock_response = MagicMock()
	mock_response.json.return_value = payload
	mock_get.return_value = mock_response

	assert probe_cdp() is None


@patch("httpx.get")
def test_probe_cdp_dict_payload_returns_websocket_url(mock_get):
	"""对象响应仍按 webSocketDebuggerUrl 正常返回，避免过度收紧。"""
	mock_response = MagicMock()
	mock_response.json.return_value = {"webSocketDebuggerUrl": "ws://localhost:9222/devtools/browser"}
	mock_get.return_value = mock_response

	assert probe_cdp() == "ws://localhost:9222/devtools/browser"


@patch("boss_agent_cli.auth.browser.probe_cdp", return_value="ws://localhost/devtools/browser")
def test_login_via_cdp_stops_playwright_when_connect_fails(mock_probe_cdp):
	"""connect_over_cdp 握手失败时必须 stop Playwright driver，避免泄漏（Issue #1425）。"""
	mock_playwright = MagicMock()
	mock_playwright.chromium.connect_over_cdp.side_effect = RuntimeError("handshake failed")
	mock_launcher = MagicMock()
	mock_launcher.start.return_value = mock_playwright

	with patch("boss_agent_cli.auth.browser.sync_playwright", return_value=mock_launcher):
		with pytest.raises(RuntimeError, match="handshake failed"):
			login_via_cdp()

	mock_playwright.stop.assert_called_once()


@patch("boss_agent_cli.auth.browser.probe_cdp", return_value="ws://localhost/devtools/browser")
def test_login_via_cdp_stops_playwright_when_contexts_read_fails(mock_probe_cdp):
	"""读取 browser.contexts 失败与握手失败同口径：stop driver 后原样上抛（Issue #1425）。"""
	mock_browser = MagicMock()
	type(mock_browser).contexts = PropertyMock(side_effect=RuntimeError("target closed"))
	mock_playwright = MagicMock()
	mock_playwright.chromium.connect_over_cdp.return_value = mock_browser
	mock_launcher = MagicMock()
	mock_launcher.start.return_value = mock_playwright

	with patch("boss_agent_cli.auth.browser.sync_playwright", return_value=mock_launcher):
		with pytest.raises(RuntimeError, match="target closed"):
			login_via_cdp()

	mock_playwright.stop.assert_called_once()


@patch("boss_agent_cli.auth.browser.time.sleep", return_value=None)
def test_login_via_browser_rejects_empty_final_cookie_read(mock_sleep):
	"""响应 URI 命中登录接口不等于登录成功：最终读取缺主 cookie 时不得返回空凭证（Issue #1454）。"""
	mock_page = MagicMock()
	mock_page.wait_for_load_state.return_value = None
	mock_page.evaluate.return_value = "UA"

	mock_context = MagicMock()
	mock_context.new_page.return_value = mock_page
	mock_context.cookies.side_effect = [
		[{"name": "wt2", "value": "token", "domain": ".zhipin.com"}],
		[],
	]

	mock_browser = MagicMock()
	mock_browser.new_context.return_value = mock_context

	with patch("boss_agent_cli.auth.browser.sync_playwright", return_value=_mock_playwright_context(mock_browser)):
		with pytest.raises(RuntimeError, match="主 cookie"):
			login_via_browser(timeout=2, platform="zhipin")

	mock_browser.close.assert_called_once()


@patch("boss_agent_cli.auth.browser.time.sleep", return_value=None)
def test_login_via_browser_rejects_empty_final_stoken(mock_sleep):
	"""最终读取有主 cookie 但页面与 cookie jar 均无可用 stoken 时不得返回空凭证，避免覆盖有效登录态。"""
	mock_page = MagicMock()
	mock_page.wait_for_load_state.return_value = None
	mock_page.evaluate.side_effect = lambda script, *args: "UA" if script == "navigator.userAgent" else ""

	mock_context = MagicMock()
	mock_context.new_page.return_value = mock_page
	mock_context.cookies.side_effect = [
		[{"name": "wt2", "value": "token", "domain": ".zhipin.com"}],
		[{"name": "wt2", "value": "token", "domain": ".zhipin.com"}],
	]

	mock_browser = MagicMock()
	mock_browser.new_context.return_value = mock_context

	with patch("boss_agent_cli.auth.browser.sync_playwright", return_value=_mock_playwright_context(mock_browser)):
		with pytest.raises(RuntimeError, match="stoken") as caught:
			login_via_browser(timeout=2, platform="zhipin")

	assert "凭证不落盘" in str(caught.value)
	# 主 cookie 校验通过后才走到 stoken 守卫
	assert mock_context.cookies.call_count == 2
	mock_browser.close.assert_called_once()


@patch("boss_agent_cli.auth.browser.time.sleep", return_value=None)
def test_login_via_browser_allows_empty_stoken_for_non_zhipin_platform(mock_sleep):
	"""stoken 守卫仅适用于 zhipin：其他平台保持空 stoken 返回契约。"""
	mock_page = MagicMock()
	mock_page.wait_for_load_state.return_value = None
	mock_page.evaluate.side_effect = lambda script, *args: "UA" if script == "navigator.userAgent" else ""

	mock_context = MagicMock()
	mock_context.new_page.return_value = mock_page
	mock_context.cookies.side_effect = [
		[{"name": "wt2", "value": "token", "domain": ".zhipin.com"}],
		[{"name": "wt2", "value": "token", "domain": ".zhipin.com"}],
	]

	mock_browser = MagicMock()
	mock_browser.new_context.return_value = mock_context
	config = {
		"login_page_url": LOGIN_PAGE_URL,
		"home_url": HOME_URL,
		"cookie_domain": "zhipin.com",
		"success_cookie": "wt2",
	}

	with (
		patch("boss_agent_cli.auth.browser._get_platform_config", return_value=config),
		patch("boss_agent_cli.auth.browser.sync_playwright", return_value=_mock_playwright_context(mock_browser)),
	):
		result = login_via_browser(timeout=2, platform="legacy")

	assert result["stoken"] == ""
	assert result["cookies"] == {"wt2": "token"}
	mock_browser.close.assert_called_once()


def test_browser_diag_redacts_credential_like_values(monkeypatch, capsys):
	"""_browser_diag 输出经统一脱敏：token/zp_token 值被 [REDACTED] 替换后再进 stderr。"""
	monkeypatch.setenv("BOSS_BROWSER_VERBOSE", "1")
	_browser_diag("导航失败 token=abc123 zp_token=xyz789")
	err = capsys.readouterr().err
	assert "abc123" not in err
	assert "xyz789" not in err
	assert "[REDACTED]" in err


def test_browser_diag_preserves_message_when_verbose_off(monkeypatch, capsys):
	"""BOSS_BROWSER_VERBOSE 关闭时不写 stderr，保持现有诊断行为。"""
	monkeypatch.delenv("BOSS_BROWSER_VERBOSE", raising=False)
	_browser_diag("导航失败 token=abc123")
	assert capsys.readouterr().err == ""


def test_browser_diag_strips_control_characters_before_logger(monkeypatch):
	"""诊断写入 logger 前剥离 ESC/OSC/CSI/C0，避免控制序列进入日志。"""
	monkeypatch.delenv("BOSS_BROWSER_VERBOSE", raising=False)
	message = "导航\x1b]0;spoof\x07\x1b[2J\x00失败 token=abc123"
	with patch("boss_agent_cli.auth.browser._logger") as logger:
		_browser_diag(message)
	cleaned = logger.debug.call_args.args[0]
	assert cleaned == "导航]0;spoof[2J失败 token=[REDACTED]"
	assert all(ord(char) >= 0x20 or char in "\t\n" for char in cleaned)


def test_browser_diag_strips_control_characters_from_verbose_stderr(monkeypatch, capsys):
	"""verbose stderr 同样不允许外部页面文本注入终端控制序列。"""
	monkeypatch.setenv("BOSS_BROWSER_VERBOSE", "1")
	_browser_diag("导航\x1b]8;;https://evil.example\x07链接\x1b[31m token=abc123\x1b[0m")
	err = capsys.readouterr().err
	assert "\x1b" not in err
	assert "\x07" not in err
	assert "abc123" not in err
	assert "[REDACTED]" in err
