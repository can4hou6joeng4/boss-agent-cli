from unittest.mock import MagicMock

import pytest

import boss_agent_cli.api.browser_client as browser_client
from boss_agent_cli.api.browser_client import BrowserSession, RequestNotSentError


@pytest.fixture(autouse=True)
def clear_target_leases() -> None:
	browser_client._TARGET_LEASES.clear()
	yield
	browser_client._TARGET_LEASES.clear()


def _cdp(target_id: object = "target-1") -> MagicMock:
	cdp = MagicMock()
	cdp.send.side_effect = lambda method, *args, **kwargs: (
		{"targetInfo": {"targetId": target_id}} if method == "Target.getTargetInfo" else {}
	)
	return cdp


def test_target_lease_requires_nonblank_target_identity() -> None:
	for target_id in (None, "", "   "):
		cdp = _cdp(target_id)
		with pytest.raises(RequestNotSentError):
			browser_client._TargetLease.acquire(cdp, object())
		cdp.detach.assert_not_called()


def test_leased_session_rejects_duplicate_and_detaches_rejected_session() -> None:
	browser = object()
	first = _cdp()
	second = _cdp()
	with browser_client._leased_cdp_session(first, browser):
		with pytest.raises(RequestNotSentError, match="already handling"):
			with browser_client._leased_cdp_session(second, browser):
				pass
		second.detach.assert_called_once()
		assert browser_client._TARGET_LEASES
	first.detach.assert_called_once()
	assert not browser_client._TARGET_LEASES


def test_lease_can_be_reacquired_after_release() -> None:
	browser = object()
	with browser_client._leased_cdp_session(_cdp(), browser):
		pass
	with browser_client._leased_cdp_session(_cdp(), browser):
		pass
	assert not browser_client._TARGET_LEASES


def test_lease_preserves_identity_error_when_cleanup_fails() -> None:
	cdp = _cdp(None)
	cdp.detach.side_effect = RuntimeError("detach failed")
	with pytest.raises(RequestNotSentError, match="identity unavailable"):
		with browser_client._leased_cdp_session(cdp, object()):
			pass
	assert not browser_client._TARGET_LEASES


def test_lease_detaches_when_identity_command_fails() -> None:
	cdp = MagicMock()
	cdp.send.side_effect = RuntimeError("target unavailable")
	with pytest.raises(RequestNotSentError, match="identity unavailable"):
		with browser_client._leased_cdp_session(cdp, object()):
			pass
	cdp.detach.assert_called_once()
	assert not browser_client._TARGET_LEASES


def test_owned_headless_requires_target_identity_before_runtime_evaluate() -> None:
	session = BrowserSession(cookies={}, user_agent="UA")
	session._context = MagicMock()
	session._headless_owned = True
	cdp = session._context.new_cdp_session.return_value
	cdp.send.return_value = {}
	# example.invalid 非 BOSS 域：逐跳守卫在租约接管前拒绝（确定未发出），
	# owned 分支补一次 detach 释放已创建的 CDP 会话（Issue #3832）。
	with pytest.raises(RequestNotSentError, match="redirect URL is invalid"):
		session._evaluate_fetch({"method": "GET", "url": "https://example.invalid/", "traceId": "t-1"})
	runtime_calls = [call for call in cdp.send.call_args_list if call.args and call.args[0] == "Runtime.evaluate"]
	assert runtime_calls == []
	cdp.detach.assert_called_once()


def test_shared_cdp_fails_closed_before_runtime_evaluate() -> None:
	session = BrowserSession(cookies={}, user_agent="UA")
	session._context = MagicMock()
	session._is_cdp = True
	session._connected_cdp_http_url = "http://127.0.0.1:9222"
	cdp = session._context.new_cdp_session.return_value
	with pytest.raises(RequestNotSentError, match="shared CDP"):
		session._evaluate_fetch({"method": "GET", "url": "https://example.invalid/"})
	runtime_calls = [call for call in cdp.send.call_args_list if call.args and call.args[0] == "Runtime.evaluate"]
	assert runtime_calls == []
	cdp.detach.assert_called_once()
