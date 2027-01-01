"""RecruiterPlatform ABC + BossRecruiterPlatform adapter 测试。"""

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from boss_agent_cli.commands._recruiter_platform import get_recruiter_platform_instance
from boss_agent_cli.platforms import get_recruiter_platform
from boss_agent_cli.platforms.zhipin_recruiter import BossRecruiterPlatform


def _mock_client():
	client = MagicMock()
	client.close = MagicMock()
	return client


def test_boss_recruiter_platform_metadata():
	client = _mock_client()
	platform = BossRecruiterPlatform(client)
	assert platform.name == "zhipin-recruiter"
	assert "招聘者" in platform.display_name


def test_boss_recruiter_is_success():
	client = _mock_client()
	platform = BossRecruiterPlatform(client)
	assert platform.is_success({"code": 0}) is True
	assert platform.is_success({"code": 1}) is False


@pytest.mark.parametrize("data, expected", [
	({"chat": 0, "status": 3, "limitTitle": "今日主动沟通人数已达上限"}, "GREET_LIMIT"),
	({"chat": 0, "status": 99}, "GREET_RESULT_UNKNOWN"),
	({"chat": 0, "status": 3, "limitTitle": None}, "GREET_RESULT_UNKNOWN"),
	({"chat": 1, "status": 3, "limitTitle": "旧提示"}, None),
	({}, None),
])
def test_start_chat_checks_business_result_without_changing_other_endpoints(data, expected):
	from boss_agent_cli.api.recruiter_endpoints import BOSS_CHAT_START_URL
	platform = BossRecruiterPlatform(_mock_client())
	response = {"code": 0, "zpData": data, "__cli_endpoint_hint__": BOSS_CHAT_START_URL}
	assert platform.is_success(response) is (expected is None)
	if expected:
		assert platform.parse_error(response)[0] == expected
	response["__cli_endpoint_hint__"] = "/unrelated-endpoint"
	assert platform.is_success(response) is True


def test_boss_recruiter_unwrap_data():
	client = _mock_client()
	platform = BossRecruiterPlatform(client)
	response = {"code": 0, "zpData": {"jobs": [1, 2, 3]}}
	assert platform.unwrap_data(response) == {"jobs": [1, 2, 3]}


def test_boss_recruiter_parse_error():
	client = _mock_client()
	platform = BossRecruiterPlatform(client)
	unified, message = platform.parse_error({"code": 9, "message": "too fast"})
	assert unified == "RATE_LIMITED"
	assert "too fast" in message


def test_boss_recruiter_parse_error_code_37_by_context():
	"""招聘端 adapter 与候选端使用同一分类器：明确 token 过期才刷新。"""
	client = _mock_client()
	platform = BossRecruiterPlatform(client)

	unified, _ = platform.parse_error({"code": 37, "message": "登录状态已失效"})
	assert unified == "TOKEN_REFRESH_FAILED"

	unified, message = platform.parse_error({"code": 37, "message": "环境存在异常"})
	assert unified == "ENVIRONMENT_RISK"
	assert message == "环境存在异常"

	unified, _ = platform.parse_error({"code": 37})
	assert unified == "ENVIRONMENT_RISK"


def test_boss_recruiter_parse_error_maps_invalid_request():
	client = _mock_client()
	platform = BossRecruiterPlatform(client)
	unified, message = platform.parse_error({"code": 121, "message": "请求不合法(121)"})
	assert unified == "INVALID_PARAM"
	assert message == "请求不合法(121)"


def test_deprecated_endpoint_preserves_write_outcome_details():
	platform = BossRecruiterPlatform(_mock_client())
	response = {
		"code": 121,
		"message": "请求不合法(121)",
		"__cli_endpoint_hint__": "https://www.zhipin.com/wapi/zpchat/fastReply/sendReplyMsg",
		"__cli_error_details__": {"request_sent": False, "outcome": "unknown", "replay_safe": False},
	}
	assert platform.parse_error(response)[0] == "ENDPOINT_DEPRECATED"
	assert response["__cli_error_details__"] == {
		"request_sent": False,
		"outcome": "unknown",
		"replay_safe": False,
		"endpoint": "https://www.zhipin.com/wapi/zpchat/fastReply/sendReplyMsg",
		"tracking_issue": "https://github.com/can4hou6joeng4/boss-agent-cli/issues/217",
	}


def test_parse_error_send_message_121_maps_to_endpoint_deprecated():
	"""issue #217 — sendReplyMsg 端点 121 重映射为 ENDPOINT_DEPRECATED，引导用户跟 issue。"""
	client = _mock_client()
	platform = BossRecruiterPlatform(client)
	response = {
		"code": 121,
		"message": "请求不合法(121)",
		"__cli_endpoint_hint__": "https://www.zhipin.com/wapi/zpchat/fastReply/sendReplyMsg",
	}
	unified, message = platform.parse_error(response)
	assert unified == "ENDPOINT_DEPRECATED"
	assert "请求不合法" in message
	assert response["__cli_error_details__"]["tracking_issue"].endswith("/issues/217")


def test_parse_error_view_geek_retired_message_maps_to_endpoint_deprecated():
	"""issue #472 — 旧简历详情接口下线文案映射为 ENDPOINT_DEPRECATED。"""
	client = _mock_client()
	platform = BossRecruiterPlatform(client)
	response = {
		"code": "1",
		"message": "旧简历接口已下线，请关闭相关插件后刷新页面重试",
		"__cli_endpoint_hint__": "https://www.zhipin.com/wapi/zpjob/view/geek/info",
	}
	assert platform.is_success(response) is False
	unified, message = platform.parse_error(response)
	assert unified == "ENDPOINT_DEPRECATED"
	assert message.startswith("旧简历接口已下线")
	assert response["__cli_error_details__"]["tracking_issue"].endswith("/issues/472")
	assert "view/geek/info" in response["__cli_error_details__"]["endpoint"]


def test_parse_error_retired_resume_message_on_other_endpoint_stays_unknown():
	"""同一句下线文案出现在其他接口时，不误判成简历端点废弃。"""
	client = _mock_client()
	platform = BossRecruiterPlatform(client)
	response = {
		"code": "1",
		"message": "旧简历接口已下线，请关闭相关插件后刷新页面重试",
		"__cli_endpoint_hint__": "https://www.zhipin.com/wapi/zpjob/chat/geek/info",
	}
	unified, _ = platform.parse_error(response)
	assert unified == "UNKNOWN"
	assert "__cli_error_details__" not in response


def test_is_success_rejects_code_zero_retired_view_geek():
	client = _mock_client()
	platform = BossRecruiterPlatform(client)
	response = {
		"code": 0,
		"message": "旧简历接口已下线",
		"__cli_endpoint_hint__": "https://www.zhipin.com/wapi/zpjob/view/geek/info",
	}
	assert platform.is_success(response) is False
	assert platform.parse_error(response)[0] == "ENDPOINT_DEPRECATED"


def test_parse_error_exchange_121_keeps_invalid_param():
	"""保护边界：exchange_request 端点的 121 根因待查，保持 INVALID_PARAM 不动。"""
	client = _mock_client()
	platform = BossRecruiterPlatform(client)
	unified, _ = platform.parse_error(
		{
			"code": 121,
			"message": "请求不合法(121)",
			"__cli_endpoint_hint__": "https://www.zhipin.com/wapi/zpchat/exchange/request",
		}
	)
	assert unified == "INVALID_PARAM"


def test_friend_list_delegates():
	client = _mock_client()
	client.friend_list.return_value = {"code": 0, "zpData": {"result": []}}
	platform = BossRecruiterPlatform(client)
	result = platform.friend_list(page=1, job_id="j1")
	client.friend_list.assert_called_once_with(page=1, job_id="j1", label_id=0)
	assert result == {"code": 0, "zpData": {"result": []}}


def test_view_geek_delegates():
	client = _mock_client()
	client.view_geek.return_value = {"code": 0, "zpData": {"name": "Alice"}}
	platform = BossRecruiterPlatform(client)
	result = platform.view_geek("g1", "j1", security_id="s1")
	client.view_geek.assert_called_once_with("g1", job_id="j1", security_id="s1")
	assert result == {"code": 0, "zpData": {"name": "Alice"}}


def test_search_geeks_delegates():
	client = _mock_client()
	client.search_geeks.return_value = {"code": 0, "zpData": {"list": []}}
	platform = BossRecruiterPlatform(client)
	result = platform.search_geeks("Python", city="101010100", page=2)
	client.search_geeks.assert_called_once_with(
		"Python",
		city="101010100",
		page=2,
		job_id=None,
		experience=None,
		degree=None,
		age=None,
		school_level=None,
		activeness=None,
		source=None,
		select=False,
		salary=None,
	)
	assert result == {"code": 0, "zpData": {"list": []}}


def test_job_offline_delegates():
	client = _mock_client()
	client.job_offline.return_value = {"code": 0, "zpData": {}}
	platform = BossRecruiterPlatform(client)
	result = platform.job_offline("enc123")
	client.job_offline.assert_called_once_with("enc123")
	assert result == {"code": 0, "zpData": {}}


def test_send_message_delegates():
	client = _mock_client()
	client.send_message.return_value = {"code": 0, "zpData": {}}
	platform = BossRecruiterPlatform(client)
	result = platform.send_message(123, "你好")
	client.send_message.assert_called_once_with(123, "你好")
	assert result == {"code": 0, "zpData": {}}


def test_send_message_by_friend_delegates():
	client = _mock_client()
	client.send_message_by_friend.return_value = {"code": 0, "zpData": {"friendId": 123}}
	platform = BossRecruiterPlatform(client)
	result = platform.send_message_by_friend(123, "你好")
	client.send_message_by_friend.assert_called_once_with(123, "你好")
	assert result["code"] == 0


def test_context_manager_closes():
	client = _mock_client()
	with BossRecruiterPlatform(client) as platform:
		assert platform.name == "zhipin-recruiter"
	client.close.assert_called_once()


def test_enter_returns_self():
	client = _mock_client()
	platform = BossRecruiterPlatform(client)
	assert platform.__enter__() is platform
	client.close.assert_not_called()


def test_close_calls_client_close():
	client = _mock_client()
	platform = BossRecruiterPlatform(client)
	platform.close()
	client.close.assert_called_once()


def test_close_tolerates_client_without_close():
	platform = BossRecruiterPlatform(object())  # type: ignore[arg-type]
	platform.close()  # 不抛错


def test_exit_closes_on_exception():
	client = _mock_client()
	platform = BossRecruiterPlatform(client)
	with pytest.raises(RuntimeError):
		with platform:
			raise RuntimeError("boom")
	client.close.assert_called_once()


def test_recruiter_platform_registry():
	cls = get_recruiter_platform("zhipin-recruiter")
	assert cls is BossRecruiterPlatform


# ── get_recruiter_platform_instance ───────────────────────────────────
# 命令层测试一律 mock 掉这个 helper，所以它本身此前从未被真实调用过。


def _ctx(**obj):
	return SimpleNamespace(obj=obj)


def test_recruiter_instance_defaults_to_zhipin_and_passes_delay_and_cdp(monkeypatch):
	captured: dict = {}

	class _Client:
		def __init__(self, auth, *, delay, cdp_url, browser_source=None):
			captured.update(auth=auth, delay=delay, cdp_url=cdp_url, browser_source=browser_source)

	monkeypatch.setattr("boss_agent_cli.platforms.factory.BossRecruiterClient", _Client)
	auth = MagicMock()
	platform = get_recruiter_platform_instance(_ctx(delay=(2.0, 4.0), cdp_url="http://localhost:9222"), auth)

	assert isinstance(platform, BossRecruiterPlatform)
	assert captured["auth"] is auth
	assert captured["delay"] == (2.0, 4.0)
	assert captured["cdp_url"] == "http://localhost:9222"
	assert captured["browser_source"] == "auto"


def test_recruiter_instance_falls_back_to_default_delay_when_ctx_is_empty(monkeypatch):
	captured: dict = {}

	class _Client:
		def __init__(self, auth, *, delay, cdp_url, browser_source=None):
			captured.update(delay=delay, cdp_url=cdp_url, browser_source=browser_source)

	monkeypatch.setattr("boss_agent_cli.platforms.factory.BossRecruiterClient", _Client)
	get_recruiter_platform_instance(SimpleNamespace(obj=None), MagicMock())

	assert captured["delay"] == (30.0, 60.0)
	assert captured["cdp_url"] is None


def test_recruiter_instance_rejects_platform_without_recruiter_adapter():
	with pytest.raises(ValueError):
		get_recruiter_platform_instance(_ctx(platform="unknown"), MagicMock())


def test_recruiter_instance_fail_closed_source_raises_unsupported_before_registry():
	"""非 zhipin + fail-closed 来源：BrowserSourceUnsupported 必须先于 registry ValueError。"""
	from boss_agent_cli.api.browser_source import BrowserSourceUnsupported

	with pytest.raises(BrowserSourceUnsupported):
		get_recruiter_platform_instance(
			_ctx(platform="otherplat", browser_source="stored-cookie"), MagicMock()
		)


def test_recruiter_instance_passes_browser_source_to_client(monkeypatch):
	"""非默认来源必须显式透传给 BossRecruiterClient。"""
	captured: dict = {}

	class _Client:
		def __init__(self, auth, *, delay, cdp_url, browser_source=None):
			captured.update(browser_source=browser_source)

	monkeypatch.setattr("boss_agent_cli.platforms.factory.BossRecruiterClient", _Client)
	get_recruiter_platform_instance(_ctx(browser_source="stored-cookie"), MagicMock())

	assert captured["browser_source"] == "stored-cookie"


# ── parse_error 通用兜底（Issue #1430） ─────────────────────────


def test_parse_error_http_401_synthesized_response_is_auth_expired():
	"""客户端在 HTTP 401 时自合成 {"code": 401}：必须走通用兜底变 AUTH_EXPIRED，
	而不是不可恢复的 UNKNOWN（与候选人侧同一响应同口径）。"""
	platform = BossRecruiterPlatform(_mock_client())
	unified, _ = platform.parse_error({"code": 401, "message": "平台认证已失效，请重新登录"})
	assert unified == "AUTH_EXPIRED"


@pytest.mark.parametrize("code, expected", [("9", "RATE_LIMITED"), ("7", "AUTH_REQUIRED"), ("36", "ACCOUNT_RISK")])
def test_parse_error_numeric_string_codes_are_mapped(code, expected):
	"""数字字符串码不能被 isinstance(code, int) 门禁整体绕过码表。"""
	platform = BossRecruiterPlatform(_mock_client())
	unified, _ = platform.parse_error({"code": code, "message": "x"})
	assert unified == expected


def test_parse_error_string_121_with_reply_hint_is_endpoint_deprecated():
	"""字符串 "121" 同样参与端点漂移重映射（发送回复片段）。"""
	platform = BossRecruiterPlatform(_mock_client())
	unified, _ = platform.parse_error({
		"code": "121",
		"message": "参数错误",
		"__cli_endpoint_hint__": "https://www.zhipin.com/wapi/zpchat/fastReply/sendReplyMsg",
	})
	assert unified == "ENDPOINT_DEPRECATED"


def test_parse_error_unknown_code_still_unknown():
	"""真正未知的码仍是 UNKNOWN，未被过度兜底。"""
	platform = BossRecruiterPlatform(_mock_client())
	unified, _ = platform.parse_error({"code": 9999, "message": "未知"})
	assert unified == "UNKNOWN"
