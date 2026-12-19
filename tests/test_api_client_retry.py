from unittest.mock import patch

import httpx
import pytest

from boss_agent_cli.api import endpoints
from boss_agent_cli.api._base_client import PlatformResponseInvalid
from boss_agent_cli.api.client import AccountRiskError, BossClient, EnvironmentRiskError


class FakeCookieJar:
	def __init__(self, initial: dict[str, str] | None = None):
		self._data = dict(initial or {})

	def items(self):
		return self._data.items()

	def set(self, name: str, value: str):
		self._data[name] = value

	def get(self, name: str):
		return self._data.get(name)


class FakeResponse:
	def __init__(
		self, *, status_code: int = 200, payload: dict | None = None, text: str = "", cookies: dict | None = None
	):
		self.url = endpoints.USER_INFO_URL
		self.status_code = status_code
		self._payload = payload or {"code": 0}
		self.text = text
		self.cookies = FakeCookieJar(cookies)

	def json(self):
		return self._payload

	def raise_for_status(self):
		if self.status_code >= 400:
			raise RuntimeError(f"HTTP {self.status_code}")


class FakeHttpxClient:
	def __init__(self, responses: list[FakeResponse]):
		self.responses = list(responses)
		self.calls: list[dict] = []
		self.cookies = FakeCookieJar()

	def request(self, method: str, url: str, headers: dict | None = None, **kwargs):
		self.calls.append({"method": method, "url": url, "headers": headers, "kwargs": kwargs})
		return self.responses.pop(0)

	def close(self):
		pass


class FakeAuthManager:
	def __init__(self):
		self.token = {"cookies": {"wt2": "cookie"}, "stoken": "initial-stoken", "user_agent": "agent-ua"}
		self.refresh_calls: list[str | None] = []
		self.refresh_sources: list[str | None] = []

	def get_token(self):
		return self.token

	def force_refresh(self, cdp_url: str | None = None, browser_source: str | None = None):
		self.refresh_calls.append(cdp_url)
		self.refresh_sources.append(browser_source)
		self.token = {**self.token, "stoken": f"refreshed-{len(self.refresh_calls)}"}


def test_request_get_adds_stoken_and_merges_cookies():
	auth = FakeAuthManager()
	client = BossClient(auth)
	http_client = FakeHttpxClient([FakeResponse(payload={"code": 0}, cookies={"bst": "cookie-from-resp"})])
	client._client = http_client
	client._throttle.wait = lambda: None
	client._throttle.mark = lambda: None

	data = client._request("GET", endpoints.USER_INFO_URL, params={"page": 1})

	assert data["code"] == 0
	assert http_client.calls[0]["kwargs"]["params"]["__zp_stoken__"] == "initial-stoken"
	assert http_client.cookies.get("bst") == "cookie-from-resp"


def test_read_decoding_error_is_deterministic_invalid_response():
	"""读响应解码失败不是网络抖动，不能兜成可重试的 NETWORK_ERROR（Issue #2590）。"""
	auth = FakeAuthManager()
	http_client = FakeHttpxClient([])

	def corrupt_response(*args, **kwargs):
		http_client.calls.append({"method": args[0], "url": args[1]})
		raise httpx.DecodingError("corrupt body")

	http_client.request = corrupt_response
	client = BossClient(auth)
	client._client = http_client
	client._throttle.wait = lambda: None
	client._throttle.mark = lambda: None

	with pytest.raises(PlatformResponseInvalid):
		client._request("GET", endpoints.USER_INFO_URL)

	assert len(http_client.calls) == 1


@patch("boss_agent_cli.api._base_client.random.uniform", return_value=0)
@patch("boss_agent_cli.api._base_client.time.sleep")
@patch("boss_agent_cli.api._base_client.httpx.Client")
def test_request_403_stops_without_refresh_or_retry(mock_http_client_cls, mock_sleep, mock_uniform):
	auth = FakeAuthManager()
	first = FakeHttpxClient([FakeResponse(status_code=403, text="forbidden")])
	second = FakeHttpxClient([FakeResponse(payload={"code": 0, "zpData": {"ok": True}})])
	mock_http_client_cls.side_effect = [first, second]

	client = BossClient(auth)
	client._throttle.wait = lambda: None
	client._throttle.mark = lambda: None

	with pytest.raises(AccountRiskError, match="HTTP 403"):
		client._request("GET", endpoints.USER_INFO_URL)

	assert len(first.calls) == 1
	assert second.calls == []
	assert auth.refresh_calls == []
	mock_sleep.assert_not_called()


@patch("boss_agent_cli.api._base_client.random.uniform", return_value=0)
@patch("boss_agent_cli.api._base_client.time.sleep")
@patch("boss_agent_cli.api._base_client.httpx.Client")
def test_request_retries_after_stoken_expired_code(mock_http_client_cls, mock_sleep, mock_uniform):
	auth = FakeAuthManager()
	first = FakeHttpxClient([FakeResponse(payload={"code": endpoints.CODE_STOKEN_EXPIRED, "message": "stoken 已过期"})])
	second = FakeHttpxClient([FakeResponse(payload={"code": 0, "zpData": {"ok": True}})])
	mock_http_client_cls.side_effect = [first, second]

	client = BossClient(auth)
	client._throttle.wait = lambda: None
	client._throttle.mark = lambda: None

	data = client._request("GET", endpoints.USER_INFO_URL)

	assert data["zpData"]["ok"] is True
	assert auth.refresh_calls == [None]
	assert sum(call.args[0] for call in mock_sleep.call_args_list) == pytest.approx(1)
	assert max(call.args[0] for call in mock_sleep.call_args_list) <= 0.1
	assert second.calls[0]["kwargs"]["params"]["__zp_stoken__"] == "refreshed-1"


@patch("boss_agent_cli.api._base_client.cancellable_sleep")
@patch("boss_agent_cli.api._base_client.httpx.Client")
def test_request_stops_when_refreshed_session_is_still_expired(mock_http_client_cls, mock_sleep):
	auth = FakeAuthManager()
	expired = {"code": endpoints.CODE_STOKEN_EXPIRED, "message": "stoken 已过期"}
	http_client = FakeHttpxClient([FakeResponse(payload=expired) for _ in range(4)])
	mock_http_client_cls.return_value = http_client
	client = BossClient(auth)
	client._throttle.wait = lambda: None
	client._throttle.mark = lambda: None

	assert client.user_info() == expired
	assert auth.refresh_calls == [None]
	assert len(http_client.calls) == 2
	mock_sleep.assert_called_once()


def test_write_result_is_unconfirmed_if_response_decoding_fails():
	auth = FakeAuthManager()
	client = BossClient(auth)
	http_client = FakeHttpxClient([])
	client._client = http_client
	client._throttle.wait = lambda: None
	client._throttle.mark = lambda: None

	with patch.object(http_client, "request", side_effect=httpx.DecodingError("响应解码失败")) as request:
		result = client.friend_label("test-friend", 1)

	request.assert_called_once()
	assert result["__cli_error_code__"] == "ACTION_UNCONFIRMED"
	assert result["__cli_error_details__"] == {
		"outcome": "unknown",
		"replay_safe": False,
		"reason": "invalid_response",
	}
	assert auth.refresh_calls == []


@patch("boss_agent_cli.api._base_client.time.sleep")
@patch("boss_agent_cli.api._base_client.httpx.Client")
def test_request_ambiguous_code_37_does_not_refresh(mock_http_client_cls, mock_sleep):
	"""语义不明的 code 37 fail closed：不刷新、不 sleep，抛出环境风险。"""
	auth = FakeAuthManager()
	http_client = FakeHttpxClient([FakeResponse(payload={"code": endpoints.CODE_STOKEN_EXPIRED})])
	mock_http_client_cls.return_value = http_client

	client = BossClient(auth)
	client._throttle.wait = lambda: None
	client._throttle.mark = lambda: None

	with pytest.raises(EnvironmentRiskError):
		client._request("GET", endpoints.USER_INFO_URL)

	assert len(http_client.calls) == 1
	assert auth.refresh_calls == []
	mock_sleep.assert_not_called()


@patch("boss_agent_cli.api._base_client.time.sleep")
@patch("boss_agent_cli.api._base_client.httpx.Client")
def test_request_retries_after_rate_limited_code(mock_http_client_cls, mock_sleep):
	auth = FakeAuthManager()
	client_with_retry = FakeHttpxClient(
		[
			FakeResponse(payload={"code": endpoints.CODE_RATE_LIMITED}),
			FakeResponse(payload={"code": 0, "zpData": {"ok": True}}),
		],
	)
	mock_http_client_cls.return_value = client_with_retry

	client = BossClient(auth)
	client._throttle.wait = lambda: None
	client._throttle.mark = lambda: None

	data = client._request("GET", endpoints.USER_INFO_URL)

	assert data["zpData"]["ok"] is True
	assert auth.refresh_calls == []
	assert sum(call.args[0] for call in mock_sleep.call_args_list) == pytest.approx(10)
	assert max(call.args[0] for call in mock_sleep.call_args_list) <= 0.1


@patch("boss_agent_cli.api._base_client.random.uniform", return_value=0)
@patch("boss_agent_cli.api._base_client.time.sleep")
@patch("boss_agent_cli.api._base_client.httpx.Client")
def test_request_403_does_not_consume_retry_budget(mock_http_client_cls, mock_sleep, mock_uniform):
	auth = FakeAuthManager()
	mock_http_client_cls.side_effect = [
		FakeHttpxClient([FakeResponse(status_code=403, text="forbidden")]),
		FakeHttpxClient([FakeResponse(status_code=403, text="forbidden")]),
		FakeHttpxClient([FakeResponse(status_code=403, text="forbidden")]),
		FakeHttpxClient([FakeResponse(status_code=403, text="forbidden")]),
	]

	client = BossClient(auth)
	client._throttle.wait = lambda: None
	client._throttle.mark = lambda: None

	with pytest.raises(AccountRiskError, match="HTTP 403"):
		client._request("GET", endpoints.USER_INFO_URL)

	assert auth.refresh_calls == []
	assert mock_http_client_cls.call_count == 1
	mock_sleep.assert_not_called()


@patch("boss_agent_cli.api._base_client.httpx.Client")
def test_request_in_browser_source_mode_goes_to_browser_without_httpx_or_refresh(mock_http_client_cls):
	"""显式浏览器来源 / CDP 下 _request 改走浏览器：不建 httpx client、不刷新 stoken。"""
	auth = FakeAuthManager()
	client = BossClient(auth, cdp_url="http://127.0.0.1:9222", browser_source="stored-cookie")
	with patch.object(client, "_browser_request", return_value={"code": 0, "zpData": {"ok": True}}) as mock_browser:
		data = client._request("GET", endpoints.USER_INFO_URL, params={"page": 1})

	assert data["zpData"]["ok"] is True
	mock_browser.assert_called_once_with("GET", endpoints.USER_INFO_URL, params={"page": 1}, data=None)
	mock_http_client_cls.assert_not_called()
	assert auth.refresh_calls == []


def test_request_in_browser_source_mode_lets_policy_error_escape_unwrapped():
	"""浏览器通道的策略错误原样上抛，不被 httpx 重试循环包成 AuthError。"""
	from boss_agent_cli.api.browser_source import POLICIES, BrowserSourceUnavailable

	auth = FakeAuthManager()
	client = BossClient(auth, cdp_url="http://127.0.0.1:9222", browser_source="stored-cookie")
	with patch.object(
		client, "_browser_request", side_effect=BrowserSourceUnavailable(POLICIES["stored-cookie"], attempted=("cdp",))
	):
		with pytest.raises(BrowserSourceUnavailable) as exc_info:
			client._request("GET", endpoints.USER_INFO_URL)

	assert exc_info.value.code == "CDP_UNAVAILABLE"
	assert auth.refresh_calls == []
