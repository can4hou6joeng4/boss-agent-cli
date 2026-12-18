"""auth/manager.py 覆盖率补齐测试。

覆盖 get_token 缓存、AuthRequired、_verify_cookie、force_refresh 所有分支、check_status、logout。
"""

from unittest.mock import MagicMock, patch

import pytest
from _verify_client_helpers import install_verify_client

from boss_agent_cli.api import endpoints
from boss_agent_cli.auth.manager import AuthManager, AuthRequired, TokenRefreshFailed


def _make_store(token: dict | None = None) -> MagicMock:
	store = MagicMock()
	store.load.return_value = token
	lock = MagicMock()
	lock.__enter__.return_value = None
	lock.__exit__.return_value = None
	store.refresh_lock.return_value = lock
	return store


# ── get_token ─────────────────────────────────────────────


@patch("boss_agent_cli.auth.manager.TokenStore")
def test_get_token_raises_auth_required_when_no_session(mock_store_cls, tmp_path):
	store = _make_store(token=None)
	mock_store_cls.return_value = store
	manager = AuthManager(tmp_path)

	with pytest.raises(AuthRequired, match="未登录"):
		manager.get_token()


@patch("boss_agent_cli.auth.manager.TokenStore")
def test_get_token_raises_platform_specific_auth_required_for_non_default_platform(mock_store_cls, tmp_path):
	store = _make_store(token=None)
	mock_store_cls.return_value = store
	manager = AuthManager(tmp_path, platform="otherplat")

	with pytest.raises(AuthRequired, match="boss --platform otherplat .*login"):
		manager.get_token()


@patch("boss_agent_cli.auth.manager.TokenStore")
def test_auth_manager_uses_default_zhipin_store_path(mock_store_cls, tmp_path):
	AuthManager(tmp_path)
	mock_store_cls.assert_called_once_with(tmp_path / "auth")


@patch("boss_agent_cli.auth.manager.TokenStore")
def test_auth_manager_uses_platform_scoped_store_path_for_non_default_platform(mock_store_cls, tmp_path):
	AuthManager(tmp_path, platform="otherplat")
	mock_store_cls.assert_called_once_with(tmp_path / "auth" / "otherplat")


@patch("boss_agent_cli.auth.manager.TokenStore")
def test_get_token_loads_from_store_and_caches(mock_store_cls, tmp_path):
	token = {"cookies": {"wt2": "c1"}, "stoken": "s1"}
	store = _make_store(token=token)
	mock_store_cls.return_value = store
	manager = AuthManager(tmp_path)

	first = manager.get_token()
	second = manager.get_token()

	assert first == token
	assert second == token
	# load 应只被调用 1 次（缓存生效）
	assert store.load.call_count == 1


# ── login 降级链路 ─────────────────────────────────────────


@patch("boss_agent_cli.auth.manager.TokenStore")
@patch("boss_agent_cli.auth.manager.login_via_browser")
@patch("boss_agent_cli.auth.manager.login_via_cdp")
@patch("boss_agent_cli.auth.manager.probe_cdp")
@patch("boss_agent_cli.auth.manager.extract_cookies")
def test_login_falls_back_to_browser_when_cdp_login_raises(
	mock_extract,
	mock_probe_cdp,
	mock_login_via_cdp,
	mock_login_via_browser,
	mock_store_cls,
	tmp_path,
):
	store = _make_store()
	mock_store_cls.return_value = store
	mock_extract.return_value = None
	mock_probe_cdp.return_value = True
	mock_login_via_cdp.side_effect = RuntimeError("cdp dead")
	mock_login_via_browser.return_value = {"cookies": {"wt2": "b"}, "stoken": "bt"}

	manager = AuthManager(tmp_path)
	result = manager.login(timeout=30)

	mock_login_via_cdp.assert_called_once()
	mock_login_via_browser.assert_called_once_with(timeout=30, platform="zhipin", keep_open_on_risk=0)
	assert result["_method"] == "扫码登录"


@patch("boss_agent_cli.auth.manager.TokenStore")
@patch("boss_agent_cli.auth.manager.login_via_browser")
@patch("boss_agent_cli.auth.manager.probe_cdp")
@patch("boss_agent_cli.auth.manager.extract_cookies")
def test_login_uses_patchright_directly_when_cdp_unavailable(
	mock_extract,
	mock_probe_cdp,
	mock_login_via_browser,
	mock_store_cls,
	tmp_path,
):
	"""CDP 不可用 → 直接 patchright 扫码，令牌与 stoken 原样保存。"""
	store = _make_store()
	mock_store_cls.return_value = store
	mock_extract.return_value = None
	mock_probe_cdp.return_value = False
	mock_login_via_browser.return_value = {"cookies": {"wt2": "b"}, "stoken": "bt"}

	manager = AuthManager(tmp_path)
	result = manager.login(timeout=20)

	mock_login_via_browser.assert_called_once_with(timeout=20, platform="zhipin", keep_open_on_risk=0)
	assert result["_method"] == "扫码登录"
	assert manager._token["stoken"] == "bt"


@patch("boss_agent_cli.auth.manager.TokenStore")
@patch("boss_agent_cli.auth.manager.login_via_browser")
@patch("boss_agent_cli.auth.manager.probe_cdp")
@patch("boss_agent_cli.auth.manager.extract_cookies")
def test_login_falls_back_to_patchright_when_cookie_invalid_and_cdp_down(
	mock_extract,
	mock_probe_cdp,
	mock_login_via_browser,
	mock_store_cls,
	tmp_path,
):
	"""Cookie 提取有 wt2 但验证失效 → CDP 不可用 → patchright 兜底。"""
	store = _make_store()
	mock_store_cls.return_value = store
	# 返回一个带 wt2 的 cookie，但 verify 返回 False
	mock_extract.return_value = {"cookies": {"wt2": "stale"}, "stoken": ""}
	mock_probe_cdp.return_value = False
	mock_login_via_browser.return_value = {"cookies": {"wt2": "good"}, "stoken": "good-t"}

	manager = AuthManager(tmp_path)
	with patch.object(manager, "_verify_cookie", return_value=False):
		result = manager.login(timeout=10)

	mock_login_via_browser.assert_called_once()
	assert result["_method"] == "扫码登录"


# ── _verify_cookie 三个分支 ───────────────────────────────


@patch("boss_agent_cli.auth.manager.TokenStore")
@patch("httpx.Client")
def test_verify_cookie_returns_true_when_code_zero(mock_client_cls, mock_store_cls, tmp_path):
	mock_store_cls.return_value = _make_store()
	mock_resp = MagicMock()
	mock_resp.url = endpoints.USER_INFO_URL
	mock_resp.json.return_value = {"code": 0, "zpData": {"name": "tester"}}
	install_verify_client(mock_client_cls, response=mock_resp)

	manager = AuthManager(tmp_path)
	result = manager._verify_cookie({"cookies": {"wt2": "abc"}, "user_agent": "UA"})
	assert result is True
	# 应使用 Cookie + UA
	call = mock_client_cls.call_args
	assert [
		(cookie.name, cookie.value, cookie.domain, cookie.path) for cookie in call.kwargs["cookies"].jar
	] == [("wt2", "abc", ".zhipin.com", "/")]
	assert "UA" in call.kwargs["headers"]["User-Agent"]
	assert call.kwargs["event_hooks"]["request"]


@patch("boss_agent_cli.auth.manager.TokenStore")
@patch("httpx.Client")
def test_verify_cookie_returns_false_when_code_nonzero(mock_client_cls, mock_store_cls, tmp_path):
	mock_store_cls.return_value = _make_store()
	mock_resp = MagicMock()
	mock_resp.url = endpoints.USER_INFO_URL
	mock_resp.json.return_value = {"code": 1001, "message": "need login"}
	install_verify_client(mock_client_cls, response=mock_resp)

	manager = AuthManager(tmp_path)
	result = manager._verify_cookie({"cookies": {"wt2": "stale"}})
	assert result is False


@patch("boss_agent_cli.auth.manager.TokenStore")
@patch("httpx.Client")
def test_verify_cookie_returns_false_on_http_error(mock_client_cls, mock_store_cls, tmp_path):
	import httpx
	mock_store_cls.return_value = _make_store()
	install_verify_client(mock_client_cls, side_effect=httpx.ConnectError("no network"))

	manager = AuthManager(tmp_path)
	result = manager._verify_cookie({"cookies": {"wt2": "x"}})
	assert result is False


@patch("boss_agent_cli.auth.manager.TokenStore")
@patch("httpx.Client")
def test_verify_cookie_returns_false_on_value_error(mock_client_cls, mock_store_cls, tmp_path):
	"""JSON 解析失败也要优雅返回 False。"""
	mock_store_cls.return_value = _make_store()
	mock_resp = MagicMock()
	mock_resp.url = endpoints.USER_INFO_URL
	mock_resp.json.side_effect = ValueError("not json")
	install_verify_client(mock_client_cls, response=mock_resp)

	manager = AuthManager(tmp_path)
	assert manager._verify_cookie({"cookies": {"wt2": "x"}}) is False


# ── force_refresh 剩余分支 ────────────────────────────────


@patch("boss_agent_cli.auth.manager.TokenStore")
@patch("boss_agent_cli.auth.manager.refresh_stoken")
@patch("boss_agent_cli.auth.manager.refresh_stoken_via_cdp")
@patch("boss_agent_cli.auth.manager.probe_cdp")
def test_force_refresh_uses_headless_when_cdp_unavailable(
	mock_probe_cdp,
	mock_refresh_cdp,
	mock_refresh_stoken,
	mock_store_cls,
	tmp_path,
):
	"""CDP 不可用时降级到 headless refresh_stoken。"""
	current = {"cookies": {"wt2": "c"}, "stoken": "old", "user_agent": "UA"}
	store = _make_store(token=current.copy())
	mock_store_cls.return_value = store
	mock_probe_cdp.return_value = False
	mock_refresh_stoken.return_value = "fresh-token"

	manager = AuthManager(tmp_path)
	manager.force_refresh()

	mock_refresh_cdp.assert_not_called()
	mock_refresh_stoken.assert_called_once_with({"wt2": "c"}, "UA")
	assert manager._token["stoken"] == "fresh-token"


@patch("boss_agent_cli.auth.manager.TokenStore")
@patch("boss_agent_cli.auth.manager.refresh_stoken")
@patch("boss_agent_cli.auth.manager.probe_cdp")
def test_force_refresh_wraps_exception_in_tokenrefreshfailed(
	mock_probe_cdp,
	mock_refresh_stoken,
	mock_store_cls,
	tmp_path,
):
	current = {"cookies": {"wt2": "c"}, "stoken": "old", "user_agent": "UA"}
	store = _make_store(token=current.copy())
	mock_store_cls.return_value = store
	mock_probe_cdp.return_value = False
	mock_refresh_stoken.side_effect = RuntimeError("upstream 500")

	manager = AuthManager(tmp_path)
	with pytest.raises(TokenRefreshFailed, match="upstream 500"):
		manager.force_refresh()


# ── check_status / logout ─────────────────────────────────


@patch("boss_agent_cli.auth.manager.TokenStore")
def test_check_status_returns_loaded_token(mock_store_cls, tmp_path):
	token = {"cookies": {"wt2": "x"}, "stoken": "y"}
	store = _make_store(token=token)
	mock_store_cls.return_value = store

	manager = AuthManager(tmp_path)
	assert manager.check_status() == token


@patch("boss_agent_cli.auth.manager.TokenStore")
def test_check_status_returns_none_when_no_token(mock_store_cls, tmp_path):
	store = _make_store(token=None)
	mock_store_cls.return_value = store

	manager = AuthManager(tmp_path)
	assert manager.check_status() is None


@patch("boss_agent_cli.auth.manager.TokenStore")
def test_logout_clears_store_and_cached_token(mock_store_cls, tmp_path):
	token = {"cookies": {"wt2": "x"}, "stoken": "y"}
	store = _make_store(token=token)
	mock_store_cls.return_value = store

	manager = AuthManager(tmp_path)
	manager.get_token()  # populate cache
	assert manager._token is not None

	manager.logout()

	store.clear.assert_called_once()
	assert manager._token is None


# ── force_refresh 遵守 browser_source 策略（#387 seam / #404 review 第 10 条）──


@patch("boss_agent_cli.auth.manager.TokenStore")
@patch("boss_agent_cli.auth.manager.refresh_stoken")
@patch("boss_agent_cli.auth.manager.refresh_stoken_via_cdp")
@patch("boss_agent_cli.auth.manager.probe_cdp")
def test_force_refresh_stored_cookie_never_launches_headless(
	mock_probe_cdp,
	mock_refresh_cdp,
	mock_refresh_stoken,
	mock_store_cls,
	tmp_path,
):
	"""stored-cookie 下 CDP 不可用时必须 fail-closed，绝不降级到 headless。"""
	from boss_agent_cli.api.browser_source import BrowserSourceUnavailable

	current = {"cookies": {"wt2": "c"}, "stoken": "old", "user_agent": "UA"}
	store = _make_store(token=current.copy())
	mock_store_cls.return_value = store
	mock_probe_cdp.return_value = None

	manager = AuthManager(tmp_path)
	with pytest.raises(BrowserSourceUnavailable) as exc_info:
		manager.force_refresh(cdp_url="http://127.0.0.1:9222", browser_source="stored-cookie")

	assert exc_info.value.code == "CDP_UNAVAILABLE"
	assert exc_info.value.attempted == ("cdp",)
	mock_probe_cdp.assert_called_once_with("http://127.0.0.1:9222")
	mock_refresh_stoken.assert_not_called()
	mock_refresh_cdp.assert_not_called()
	store.save.assert_not_called()
	assert manager._token is None


@patch("boss_agent_cli.auth.manager.TokenStore")
@patch("boss_agent_cli.auth.manager.refresh_stoken")
@patch("boss_agent_cli.auth.manager.refresh_stoken_via_cdp")
@patch("boss_agent_cli.auth.manager.probe_cdp")
def test_force_refresh_stored_cookie_does_not_probe_default_port_without_cdp_url(
	mock_probe_cdp,
	mock_refresh_cdp,
	mock_refresh_stoken,
	mock_store_cls,
	tmp_path,
):
	"""stored-cookie 不自动探测 localhost:9222——没给 --cdp-url 就直接 fail-closed。"""
	from boss_agent_cli.api.browser_source import BrowserSourceUnavailable

	current = {"cookies": {"wt2": "c"}, "stoken": "old", "user_agent": "UA"}
	store = _make_store(token=current.copy())
	mock_store_cls.return_value = store

	manager = AuthManager(tmp_path)
	with pytest.raises(BrowserSourceUnavailable) as exc_info:
		manager.force_refresh(cdp_url=None, browser_source="stored-cookie")

	assert exc_info.value.code == "CDP_UNAVAILABLE"
	mock_probe_cdp.assert_not_called()
	mock_refresh_stoken.assert_not_called()
	mock_refresh_cdp.assert_not_called()
	store.save.assert_not_called()


@patch("boss_agent_cli.auth.manager.TokenStore")
@patch("boss_agent_cli.auth.manager.refresh_stoken")
@patch("boss_agent_cli.auth.manager.refresh_stoken_via_cdp")
@patch("boss_agent_cli.auth.manager.probe_cdp")
def test_force_refresh_stored_cookie_refreshes_via_cdp_when_available(
	mock_probe_cdp,
	mock_refresh_cdp,
	mock_refresh_stoken,
	mock_store_cls,
	tmp_path,
):
	"""stored-cookie 只锁通道不锁能力：CDP 可用时照常经 CDP 刷新。"""
	current = {"cookies": {"wt2": "c"}, "stoken": "old", "user_agent": "UA"}
	store = _make_store(token=current.copy())
	mock_store_cls.return_value = store
	mock_probe_cdp.return_value = "ws://127.0.0.1:9222/devtools"
	mock_refresh_cdp.return_value = "fresh-token"

	manager = AuthManager(tmp_path)
	manager.force_refresh(cdp_url="http://127.0.0.1:9222", browser_source="stored-cookie")

	assert mock_refresh_cdp.call_args.args == ("http://127.0.0.1:9222",)
	assert mock_refresh_cdp.call_args.kwargs["policy"].name == "stored-cookie"
	mock_refresh_stoken.assert_not_called()
	assert manager._token["stoken"] == "fresh-token"


@patch("boss_agent_cli.auth.manager.TokenStore")
@patch("boss_agent_cli.auth.manager.refresh_stoken")
@patch("boss_agent_cli.auth.manager.refresh_stoken_via_cdp")
@patch("boss_agent_cli.auth.manager.probe_cdp")
def test_force_refresh_auto_keeps_headless_fallback(
	mock_probe_cdp,
	mock_refresh_cdp,
	mock_refresh_stoken,
	mock_store_cls,
	tmp_path,
):
	"""auto 行为逐字不变：CDP 不可用时降级 headless。"""
	current = {"cookies": {"wt2": "c"}, "stoken": "old", "user_agent": "UA"}
	store = _make_store(token=current.copy())
	mock_store_cls.return_value = store
	mock_probe_cdp.return_value = None
	mock_refresh_stoken.return_value = "fresh-token"

	manager = AuthManager(tmp_path)
	manager.force_refresh(browser_source="auto")

	mock_refresh_stoken.assert_called_once_with({"wt2": "c"}, "UA")
	assert manager._token["stoken"] == "fresh-token"


@patch("boss_agent_cli.auth.manager.TokenStore")
def test_force_refresh_rejects_unknown_browser_source(mock_store_cls, tmp_path):
	"""非法来源名不得静默回落到 auto——静默降级正是策略表要消灭的东西。"""
	current = {"cookies": {"wt2": "c"}, "stoken": "old", "user_agent": "UA"}
	store = _make_store(token=current.copy())
	mock_store_cls.return_value = store

	manager = AuthManager(tmp_path)
	with pytest.raises(KeyError):
		manager.force_refresh(browser_source="cdp-required")
	store.save.assert_not_called()


@pytest.mark.parametrize("source", [None, "auto", ""])
@patch("boss_agent_cli.auth.manager.TokenStore")
@patch("boss_agent_cli.auth.manager.refresh_stoken")
@patch("boss_agent_cli.auth.manager.refresh_stoken_via_cdp")
@patch("boss_agent_cli.auth.manager.probe_cdp")
def test_force_refresh_default_sources_resolve_to_auto(
	mock_probe_cdp,
	mock_refresh_cdp,
	mock_refresh_stoken,
	mock_store_cls,
	tmp_path,
	source,
):
	"""None / 空串 / auto 三者等价，都保留 headless 降级。"""
	current = {"cookies": {"wt2": "c"}, "stoken": "old", "user_agent": "UA"}
	store = _make_store(token=current.copy())
	mock_store_cls.return_value = store
	mock_probe_cdp.return_value = None
	mock_refresh_stoken.return_value = "fresh-token"

	manager = AuthManager(tmp_path)
	manager.force_refresh(browser_source=source)

	mock_refresh_stoken.assert_called_once()
	assert manager._token["stoken"] == "fresh-token"


# ── account_fingerprint ──────────────────────────────────


@patch("boss_agent_cli.auth.manager.TokenStore")
def test_account_fingerprint_is_stable_hash_of_primary_cookie(mock_store_cls, tmp_path):
	from boss_agent_cli.auth.identity import account_fingerprint

	mock_store_cls.return_value = _make_store({"cookies": {"wt2": "synthetic-cookie-value"}})
	manager = AuthManager(tmp_path)

	fingerprint = manager.account_fingerprint()
	assert fingerprint == account_fingerprint("synthetic-cookie-value")
	assert len(fingerprint) == 16
	assert "synthetic-cookie-value" not in fingerprint
	assert manager.account_fingerprint() == fingerprint


@patch("boss_agent_cli.auth.manager.TokenStore")
def test_account_fingerprint_empty_when_not_logged_in(mock_store_cls, tmp_path):
	mock_store_cls.return_value = _make_store(None)
	assert AuthManager(tmp_path).account_fingerprint() == ""


@patch("boss_agent_cli.auth.manager.TokenStore")
@pytest.mark.parametrize("token", [{"cookies": None}, {"cookies": {}}, {"cookies": {"wt2": ""}}, {"stoken": "x"}])
def test_account_fingerprint_empty_without_primary_cookie(mock_store_cls, tmp_path, token):
	mock_store_cls.return_value = _make_store(token)
	assert AuthManager(tmp_path).account_fingerprint() == ""


def test_identity_fingerprint_empty_for_empty_value_and_respects_length():
	from boss_agent_cli.auth.identity import account_fingerprint

	assert account_fingerprint("") == ""
	assert len(account_fingerprint("synthetic", length=8)) == 8
	assert account_fingerprint("synthetic", length=8) == account_fingerprint("synthetic")[:8]
