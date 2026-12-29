"""探测到的浏览器若属于另一个账号，不得复用它的会话。"""

from unittest.mock import MagicMock

from boss_agent_cli.api.browser_client import BrowserSession


def _session(*, cookies: dict[str, str], context_cookies: list[dict[str, str]]) -> BrowserSession:
	session = BrowserSession(cookies=cookies, user_agent="UA", delay=(0, 0))
	session._context = MagicMock()  # noqa: SLF001
	session._context.cookies.return_value = context_cookies  # noqa: SLF001
	return session


def test_matching_account_is_reused() -> None:
	session = _session(
		cookies={"wt2": "candidate"},
		context_cookies=[{"name": "wt2", "value": "candidate", "domain": ".zhipin.com"}],
	)

	assert session._reused_context_matches_stored_account() is True  # noqa: SLF001


def test_different_account_is_refused() -> None:
	session = _session(
		cookies={"wt2": "candidate"},
		context_cookies=[{"name": "wt2", "value": "recruiter", "domain": ".zhipin.com"}],
	)

	assert session._reused_context_matches_stored_account() is False  # noqa: SLF001


def test_duplicate_same_account_cookie_values_are_accepted() -> None:
	"""同一账号的多条 cookie（例如不同 path）不应因重复而拒绝。"""
	session = _session(
		cookies={"wt2": "candidate"},
		context_cookies=[
			{"name": "wt2", "value": "candidate", "domain": ".zhipin.com", "path": "/"},
			{"name": "wt2", "value": "candidate", "domain": ".zhipin.com", "path": "/wapi"},
		],
	)

	assert session._context_cookie_value("wt2") == "candidate"  # noqa: SLF001
	assert session._reused_context_matches_stored_account() is True  # noqa: SLF001


def test_conflicting_same_name_cookie_values_fail_closed() -> None:
	"""同域同名 cookie 出现不同值时，不能依赖 context.cookies() 顺序。"""
	session = _session(
		cookies={"wt2": "candidate"},
		context_cookies=[
			{"name": "wt2", "value": "candidate", "domain": ".zhipin.com", "path": "/"},
			{"name": "wt2", "value": "recruiter", "domain": ".zhipin.com", "path": "/wapi"},
		],
	)

	assert session._context_cookie_value("wt2") is None  # noqa: SLF001
	assert session._reused_context_matches_stored_account() is False  # noqa: SLF001


def test_context_without_that_cookie_keeps_existing_reuse_behaviour() -> None:
	"""探测到的浏览器没登录时不构成账号冲突，保持原样复用。"""
	session = _session(cookies={"wt2": "candidate"}, context_cookies=[])

	assert session._reused_context_matches_stored_account() is True  # noqa: SLF001


def test_no_stored_credentials_skips_the_check() -> None:
	"""existing-browser 不读本地凭据，没有可比对象。"""
	session = _session(
		cookies={},
		context_cookies=[{"name": "wt2", "value": "someone", "domain": ".zhipin.com"}],
	)

	assert session._reused_context_matches_stored_account() is True  # noqa: SLF001


def test_existing_browser_policy_skips_account_check_even_with_local_cookies() -> None:
	"""existing-browser 不读取本地凭据，不能因本地残留 cookie 改变语义。"""
	session = BrowserSession(
		cookies={"wt2": "candidate"},
		user_agent="UA",
		delay=(0, 0),
		browser_source="existing-browser",
	)
	session._context = MagicMock()  # noqa: SLF001
	session._context.cookies.side_effect = RuntimeError("must not read")  # noqa: SLF001

	assert session._reused_context_matches_stored_account() is True  # noqa: SLF001
	session._context.cookies.assert_not_called()  # noqa: SLF001


def test_cookie_domain_must_match_zhipin() -> None:
	session = _session(
		cookies={"wt2": "candidate"},
		context_cookies=[{"name": "wt2", "value": "candidate", "domain": ".example.com"}],
	)

	# 别的域的 wt2 不是同一个登录态，视为读不到
	assert session._context_cookie_value("wt2") == ""  # noqa: SLF001


def test_empty_primary_cookie_value_is_unverifiable() -> None:
	session = _session(
		cookies={"wt2": "candidate"},
		context_cookies=[{"name": "wt2", "value": "", "domain": ".zhipin.com"}],
	)

	assert session._context_cookie_value("wt2") is None  # noqa: SLF001
	assert session._reused_context_matches_stored_account() is False  # noqa: SLF001


def test_malformed_primary_cookie_is_unverifiable() -> None:
	session = _session(
		cookies={"wt2": "candidate"},
		context_cookies=[{"name": "wt2", "domain": ".zhipin.com"}],
	)

	assert session._context_cookie_value("wt2") is None  # noqa: SLF001
	assert session._reused_context_matches_stored_account() is False  # noqa: SLF001


def test_missing_cookie_domain_is_unverifiable() -> None:
	session = _session(
		cookies={"wt2": "candidate"},
		context_cookies=[{"name": "wt2", "value": "candidate"}],
	)

	assert session._context_cookie_value("wt2") is None  # noqa: SLF001
	assert session._reused_context_matches_stored_account() is False  # noqa: SLF001


def test_malformed_cookie_collection_is_unverifiable() -> None:
	session = _session(cookies={"wt2": "candidate"}, context_cookies=[])
	session._context.cookies.return_value = None  # noqa: SLF001

	assert session._context_cookie_value("wt2") is None  # noqa: SLF001
	assert session._reused_context_matches_stored_account() is False  # noqa: SLF001


def test_malformed_cookie_item_is_unverifiable() -> None:
	session = _session(cookies={"wt2": "candidate"}, context_cookies=[])
	session._context.cookies.return_value = ["not-a-cookie"]  # noqa: SLF001

	assert session._context_cookie_value("wt2") is None  # noqa: SLF001
	assert session._reused_context_matches_stored_account() is False  # noqa: SLF001


def test_nonempty_cookie_jar_without_primary_cookie_fails_closed() -> None:
	session = _session(
		cookies={"at": "access-token"},
		context_cookies=[{"name": "wt2", "value": "someone", "domain": ".zhipin.com"}],
	)

	assert session._reused_context_matches_stored_account() is False  # noqa: SLF001


def test_cookie_read_failure_refuses_reuse() -> None:
	session = _session(cookies={"wt2": "candidate"}, context_cookies=[])
	session._context.cookies.side_effect = RuntimeError("CDP target closed")  # noqa: SLF001

	assert session._context_cookie_value("wt2") is None  # noqa: SLF001
	assert session._reused_context_matches_stored_account() is False  # noqa: SLF001


def test_cookie_read_failure_closes_cdp_connection() -> None:
	"""读取登录身份失败时，连接必须关闭而不是继续执行请求。"""
	from unittest.mock import patch

	session = BrowserSession(cookies={"wt2": "candidate"}, user_agent="UA", delay=(0, 0))
	context = MagicMock()
	context.cookies.side_effect = RuntimeError("CDP target closed")
	browser = MagicMock()
	browser.contexts = [context]
	session._pw = MagicMock()  # noqa: SLF001
	session._pw.chromium.connect_over_cdp.return_value = browser  # noqa: SLF001

	with patch.object(session, "_close_browser_quietly", wraps=session._close_browser_quietly) as closed:
		assert session._try_connect("http://127.0.0.1:9222") is False  # noqa: SLF001

	closed.assert_called_once()
	assert session._started is False  # noqa: SLF001
	assert session._page is None  # noqa: SLF001
	assert session._context is None  # noqa: SLF001
	browser.close.assert_called_once()


def test_auto_falls_back_to_headless_after_cookie_read_failure() -> None:
	"""auto 在 CDP 身份读取失败后只能切到独立 headless 会话。"""
	session = BrowserSession(cookies={"wt2": "candidate"}, user_agent="UA", delay=(0, 0), browser_source="auto")
	session._pw = MagicMock()  # noqa: SLF001
	context = MagicMock()
	context.cookies.side_effect = RuntimeError("CDP target closed")
	browser = MagicMock()
	browser.contexts = [context]
	session._pw.chromium.connect_over_cdp.return_value = browser  # noqa: SLF001
	calls: list[str] = []

	def try_cdp() -> bool:
		calls.append("cdp")
		return session._try_connect("http://127.0.0.1:9222")  # noqa: SLF001

	def start_headless() -> None:
		calls.append("headless")
		session._started = True  # noqa: SLF001

	session._try_cdp = try_cdp  # type: ignore[method-assign]  # noqa: SLF001
	session._start_headless = start_headless  # type: ignore[method-assign]  # noqa: SLF001
	session._ensure_started()  # noqa: SLF001

	assert calls == ["cdp", "headless"]
	assert session._is_cdp is False  # noqa: SLF001
	assert session._context is None  # noqa: SLF001
	browser.close.assert_called_once()


def test_try_connect_refuses_context_of_another_account() -> None:
	"""端到端：连到别账号的浏览器时 _try_connect 必须返回 False 且关闭连接。"""
	from unittest.mock import patch

	session = BrowserSession(cookies={"wt2": "candidate"}, user_agent="UA", delay=(0, 0))
	context = MagicMock()
	context.cookies.return_value = [{"name": "wt2", "value": "recruiter", "domain": ".zhipin.com"}]
	browser = MagicMock()
	browser.contexts = [context]
	session._pw = MagicMock()  # noqa: SLF001
	session._pw.chromium.connect_over_cdp.return_value = browser  # noqa: SLF001

	with patch.object(session, "_close_browser_quietly") as closed:
		assert session._try_connect("http://127.0.0.1:9222") is False  # noqa: SLF001

	closed.assert_called_once()
