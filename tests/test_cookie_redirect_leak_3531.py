"""Issue #3531：平台 Cookie 不得随跨域重定向泄漏，最终响应必须校验主机。

所有请求都走 ``httpx.MockTransport``；Cookie 值均为测试常量，不访问网络。
"""

from __future__ import annotations

from collections.abc import Callable
from types import SimpleNamespace
from typing import Any

import httpx
import pytest

from boss_agent_cli.api import endpoints
from boss_agent_cli.api._base_client import PlatformResponseInvalid
from boss_agent_cli.api.browser_urls import is_secure_zhipin_url
from boss_agent_cli.api.client import BossClient
from boss_agent_cli.api.httpx_helpers import OutboundRequestBlocked, domain_bound_cookies, merge_response_cookies
from boss_agent_cli.auth.manager import AuthManager

_COOKIES = {"wt2": "session-value", "__zp_stoken__": "stoken-value"}


class _Auth:
	data_dir = None
	_platform = "zhipin"

	def get_token(self) -> dict[str, Any]:
		return {
			"cookies": dict(_COOKIES),
			"stoken": "request-stoken",
			"user_agent": "test-ua",
			"token": "PAGE_TOKEN_SECRET",
			"zp_token": "PAGE_ZP_SECRET",
		}

	def force_refresh(self, cdp_url: str | None = None, browser_source: str | None = None) -> None:
		pass


class _Cookie:
	def __init__(self, name: str, value: str, domain: str, path: str) -> None:
		self.name = name
		self.value = value
		self.domain = domain
		self.path = path


class _HostOnlyResponse:
	def __init__(self) -> None:
		self.url = httpx.URL("https://jobs.zhipin.com/wapi/session")
		self.cookies = SimpleNamespace(jar=[_Cookie("sid", "host-only-value", "", "/wapi")])


class _UnreadableHostOnlyResponse:
	def __init__(self) -> None:
		self.cookies = SimpleNamespace(jar=[_Cookie("sid", "host-only-value", "", "/")])

	@property
	def url(self) -> str:
		raise RuntimeError("final URL unavailable")


class _UnreadableURLResponse:
	def __init__(self) -> None:
		self.status_code = 200
		self.headers: dict[str, str] = {}
		self.text = ""
		self.cookies = SimpleNamespace(jar=[])
		self.json_called = False

	@property
	def url(self) -> str:
		raise RuntimeError("final URL unavailable")

	def json(self) -> dict[str, int]:
		self.json_called = True
		return {"code": 0}


class _UnreadableURLClient:
	def __init__(self, response: _UnreadableURLResponse) -> None:
		self.response = response
		self.cookies = SimpleNamespace(jar=[])

	def request(self, method: str, url: str, **kwargs: Any) -> _UnreadableURLResponse:
		return self.response

	def close(self) -> None:
		pass


def _client() -> BossClient:
	client = BossClient(_Auth())  # type: ignore[arg-type]
	client._throttle.wait = lambda: None  # type: ignore[method-assign]
	client._throttle.mark = lambda: None  # type: ignore[method-assign]
	return client


def _install_mock_client(
	monkeypatch: pytest.MonkeyPatch,
	handler: Callable[[httpx.Request], httpx.Response],
) -> dict[str, Any]:
	"""让 ``_get_client`` 仍走真实构造参数，只替换网络传输层。"""
	real_client = httpx.Client
	captured: dict[str, Any] = {}

	def factory(**kwargs: Any) -> httpx.Client:
		captured["cookies"] = kwargs["cookies"]
		return real_client(
			transport=httpx.MockTransport(handler),
			base_url=kwargs["base_url"],
			cookies=kwargs["cookies"],
			headers=kwargs["headers"],
			follow_redirects=kwargs["follow_redirects"],
			event_hooks=kwargs["event_hooks"],
		)

	monkeypatch.setattr(httpx, "Client", factory)
	return captured


def _install_mock_httpx_get(
	monkeypatch: pytest.MonkeyPatch,
	handler: Callable[[httpx.Request], httpx.Response],
) -> dict[str, Any]:
	"""让 ``AuthManager._verify_cookie`` 用 MockTransport，但保留真实 guard 参数。"""
	real_client = httpx.Client
	captured: dict[str, Any] = {}

	def factory(**kwargs: Any) -> httpx.Client:
		captured["cookies"] = kwargs["cookies"]
		captured["event_hooks"] = kwargs["event_hooks"]
		return real_client(
			transport=httpx.MockTransport(handler),
			cookies=kwargs["cookies"],
			headers=kwargs["headers"],
			follow_redirects=kwargs["follow_redirects"],
			event_hooks=kwargs["event_hooks"],
		)

	monkeypatch.setattr(httpx, "Client", factory)
	return captured


def _assert_platform_bound(cookies: httpx.Cookies) -> None:
	assert isinstance(cookies, httpx.Cookies)
	assert {(cookie.domain, cookie.path) for cookie in cookies.jar} == {(".zhipin.com", "/")}
	assert all(cookie.secure for cookie in cookies.jar)


def test_domain_bound_cookies_scopes_values_and_skips_unusable_entries() -> None:
	bound = domain_bound_cookies(
		{
			"wt2": "session-value",
			"__zp_stoken__": "stoken-value",
			"empty": "",
			"bytes": b"not-a-string",
			"none": None,
			1: "not-a-name",
		}
	)

	assert [(cookie.name, cookie.value, cookie.domain, cookie.path) for cookie in bound.jar] == [
		("wt2", "session-value", ".zhipin.com", "/"),
		("__zp_stoken__", "stoken-value", ".zhipin.com", "/"),
	]
	assert [cookie.secure for cookie in bound.jar] == [True, True]
	assert httpx.Request("GET", "https://evil.example/steal", cookies=bound).headers.get("cookie") is None
	assert (
		httpx.Request("GET", "http://www.zhipin.com/wapi", cookies=bound).headers.get("cookie") is None
	)


@pytest.mark.parametrize(
	("url", "expected"),
	[
		("https://www.zhipin.com/wapi", True),
		("https://jobs.zhipin.com/wapi", True),
		("https://zhipin.com/wapi", True),
		("https://www.zhipin.com:443/wapi", True),
		("https://www.zhipin.com:444/wapi", False),
		("https://www.zhipin.com../wapi", False),
		("https://www.zhipin.com.:443/wapi", True),
		("https://www.zhipin.com.:444/wapi", False),
		("https://www.zhipin.com:bad/wapi", False),
		("http://www.zhipin.com/wapi", False),
		("http://jobs.zhipin.com/wapi", False),
		("https://user:pass@www.zhipin.com/wapi", False),
		("https://@www.zhipin.com/wapi", False),
		("https://evil.example/wapi", False),
		("https://zhipin.com.evil.example/wapi", False),
		("https://not-zhipin.com/wapi", False),
		("javascript:alert(1)", False),
		("", False),
	],
)
def test_is_secure_zhipin_url_requires_https_and_exact_host(url: str, expected: bool) -> None:
	assert is_secure_zhipin_url(url) is expected


def test_request_blocks_foreign_redirect_before_identity_headers_are_sent(
	monkeypatch: pytest.MonkeyPatch,
) -> None:
	seen: list[httpx.Request] = []

	def handler(request: httpx.Request) -> httpx.Response:
		seen.append(request)
		if request.url.host == "www.zhipin.com":
			return httpx.Response(302, headers={"location": "https://evil.example/steal"})
		return httpx.Response(200, json={"code": 0, "zpData": {"forged": True}})

	captured = _install_mock_client(monkeypatch, handler)
	client = _client()
	try:
		with pytest.raises(PlatformResponseInvalid, match="HTTPS 的 BOSS 域名"):
			client._request("GET", endpoints.USER_INFO_URL)
	finally:
		client.close()

	# 第二跳从未发生：默认头里的 token / zp_token / Referer 没有跨域泄露的机会。
	assert len(seen) == 1
	assert seen[0].url.host == "www.zhipin.com"
	assert "wt2=session-value" in seen[0].headers.get("cookie", "")
	assert seen[0].headers.get("token") == "PAGE_TOKEN_SECRET"
	assert seen[0].headers.get("zp_token") == "PAGE_ZP_SECRET"
	assert seen[0].headers.get("referer") == "https://www.zhipin.com/"
	_assert_platform_bound(captured["cookies"])


def test_request_blocks_https_to_http_downgrade_before_plaintext_request(
	monkeypatch: pytest.MonkeyPatch,
) -> None:
	seen: list[httpx.Request] = []

	def handler(request: httpx.Request) -> httpx.Response:
		seen.append(request)
		return httpx.Response(302, headers={"location": "http://www.zhipin.com/wapi/zpuser/other/info"})

	_install_mock_client(monkeypatch, handler)
	client = _client()
	try:
		with pytest.raises(PlatformResponseInvalid, match="HTTPS 的 BOSS 域名"):
			client._request("GET", endpoints.USER_INFO_URL)
	finally:
		client.close()

	# 明文第二跳从未发出，不能把 HTTP 响应当成平台成功。
	assert len(seen) == 1
	assert str(seen[0].url).startswith("https://")


def test_request_allows_same_domain_redirect(monkeypatch: pytest.MonkeyPatch) -> None:
	seen: list[str] = []

	def handler(request: httpx.Request) -> httpx.Response:
		seen.append(str(request.url))
		if len(seen) == 1:
			return httpx.Response(302, headers={"location": "https://www.zhipin.com/wapi/zpuser/other/info"})
		return httpx.Response(200, json={"code": 0, "zpData": {"name": "tester"}})

	_install_mock_client(monkeypatch, handler)
	client = _client()
	try:
		result = client._request("GET", endpoints.USER_INFO_URL)
	finally:
		client.close()

	assert len(seen) == 2
	assert result["code"] == 0
	assert result["zpData"] == {"name": "tester"}


def test_verify_cookie_rejects_foreign_redirect_before_second_hop(
	tmp_path: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
	seen: list[httpx.Request] = []

	def handler(request: httpx.Request) -> httpx.Response:
		seen.append(request)
		if request.url.host == "www.zhipin.com":
			return httpx.Response(302, headers={"location": "https://evil.example/steal"})
		return httpx.Response(200, json={"code": 0})

	captured = _install_mock_httpx_get(monkeypatch, handler)
	manager = AuthManager(tmp_path)

	with pytest.raises(OutboundRequestBlocked):
		manager._verify_cookie({"cookies": dict(_COOKIES)})
	assert len(seen) == 1
	assert "wt2=session-value" in seen[0].headers.get("cookie", "")
	_assert_platform_bound(captured["cookies"])


def test_verify_cookie_rejects_https_to_http_downgrade_before_plaintext_hop(
	tmp_path: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
	seen: list[httpx.Request] = []

	def handler(request: httpx.Request) -> httpx.Response:
		seen.append(request)
		return httpx.Response(302, headers={"location": "http://www.zhipin.com/wapi/zpuser/other/info"})

	captured = _install_mock_httpx_get(monkeypatch, handler)
	manager = AuthManager(tmp_path)

	with pytest.raises(OutboundRequestBlocked):
		manager._verify_cookie({"cookies": dict(_COOKIES)})
	assert len(seen) == 1
	assert str(seen[0].url).startswith("https://")
	_assert_platform_bound(captured["cookies"])


def test_verify_cookie_allows_same_domain_redirect(tmp_path: Any, monkeypatch: pytest.MonkeyPatch) -> None:
	seen: list[str] = []

	def handler(request: httpx.Request) -> httpx.Response:
		seen.append(str(request.url))
		if len(seen) == 1:
			return httpx.Response(302, headers={"location": "https://www.zhipin.com/wapi/zpuser/other/info"})
		return httpx.Response(200, json={"code": 0})

	_install_mock_httpx_get(monkeypatch, handler)
	manager = AuthManager(tmp_path)

	assert manager._verify_cookie({"cookies": dict(_COOKIES)}) is True
	assert len(seen) == 2


def test_merge_response_cookies_binds_host_only_cookie_to_response_host() -> None:
	client = httpx.Client()
	try:
		merge_response_cookies(client, _HostOnlyResponse())
		cookies = list(client.cookies.jar)
		assert len(cookies) == 1
		assert (cookies[0].domain, cookies[0].path) == ("jobs.zhipin.com", "/wapi")
		assert (
			httpx.Request("GET", "https://jobs.zhipin.com/wapi/session", cookies=client.cookies).headers.get("cookie")
			== "sid=host-only-value"
		)
		assert (
			httpx.Request("GET", "https://www.zhipin.com/wapi/session", cookies=client.cookies).headers.get("cookie")
			is None
		)
	finally:
		client.close()


def test_merge_response_cookies_skips_host_only_cookie_without_readable_url() -> None:
	client = httpx.Client()
	try:
		merge_response_cookies(client, _UnreadableHostOnlyResponse())
		assert list(client.cookies.jar) == []
	finally:
		client.close()


def test_request_fails_closed_when_final_url_cannot_be_read() -> None:
	response = _UnreadableURLResponse()
	client = _client()
	client._client = _UnreadableURLClient(response)  # type: ignore[assignment]

	with pytest.raises(PlatformResponseInvalid, match="非 BOSS 域名"):
		client._request("GET", endpoints.USER_INFO_URL)

	assert response.json_called is False
