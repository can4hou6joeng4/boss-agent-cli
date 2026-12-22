import json
import shlex
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from click.testing import CliRunner

from boss_agent_cli.display import risk_error_contract, risk_error_message
from boss_agent_cli.main import cli
from boss_agent_cli.platforms.zhipin_recruiter import BossRecruiterPlatform
from boss_agent_cli.schema.error_codes import ERROR_CODES
from boss_agent_cli.services.resume_parser import parse_resume


_DEFAULT_DATA_DIR = (Path.home() / ".boss-agent").resolve()


def _hint(command: str) -> str:
	"""默认数据目录下的招聘者后继命令。"""
	return f"boss --data-dir {_DEFAULT_DATA_DIR} {command}"


def _ctx_mock(mock_cls):
	instance = mock_cls.return_value
	instance.__enter__ = lambda self: self
	instance.__exit__ = lambda self, *a: None
	instance.unwrap_data.side_effect = lambda response: response.get("zpData") if "zpData" in response else response.get("data")
	instance.is_success.side_effect = lambda response: response.get("code", 0) in (0, 200)
	return instance


def _invoke(*args):
	runner = CliRunner()
	return runner.invoke(cli, ["--role", "recruiter", *args])


def _risk_recovery_for_default_dir(code: str) -> str:
	"""风控停止契约的 recovery_action，解锁命令指向默认数据目录（Issue #978）。"""
	return risk_error_contract(
		code,
		clean_command=f"boss --data-dir {_DEFAULT_DATA_DIR} clean --risk-lock",
		doctor_command=f"boss --data-dir {_DEFAULT_DATA_DIR} doctor",
	)[0]


def _assert_error_contract(parsed: dict, *, code: str, message: str, recoverable: bool, recovery_action: str | list[str] | None) -> None:
	assert parsed["error"]["code"] == code
	assert parsed["error"]["message"] == message
	assert parsed["error"]["recoverable"] is recoverable
	if isinstance(recovery_action, list):
		assert shlex.split(parsed["error"]["recovery_action"]) == recovery_action
	else:
		assert parsed["error"]["recovery_action"] == recovery_action


@patch("boss_agent_cli.commands.recruiter.candidates.get_recruiter_platform_instance")
@patch("boss_agent_cli.commands.recruiter.candidates.AuthManager")
def test_recruiter_candidates_supports_data_envelope(mock_auth_cls, mock_platform_cls):
	mock_platform = _ctx_mock(mock_platform_cls)
	mock_platform.search_geeks.return_value = {
		"code": 200,
		"data": {"geekList": [{"name": "候选人A"}], "hasMore": False},
	}
	result = _invoke("hr", "candidates", "python")
	assert result.exit_code == 0
	parsed = json.loads(result.output)
	assert parsed["ok"] is True
	assert parsed["data"]["geekList"][0]["name"] == "候选人A"
	assert parsed["hints"]["next_actions"][0] == _hint("hr resume --help")
	assert parsed["hints"]["next_actions"][1] == _hint("hr chat")


@patch("boss_agent_cli.commands.recruiter.candidates.get_recruiter_platform_instance")
@patch("boss_agent_cli.commands.recruiter.candidates.AuthManager")
def test_recruiter_candidates_forwards_filters(mock_auth_cls, mock_platform_cls):
	mock_platform = _ctx_mock(mock_platform_cls)
	mock_platform.search_geeks.return_value = {
		"code": 200,
		"data": {"geekList": [], "hasMore": False},
	}
	result = _invoke(
		"hr", "candidates", "python",
		"--city", "101010100",
		"--job-id", "job123",
		"--experience", "3,5",
		"--degree", "201,201",
		"--age", "20,30",
		"--school-level", "1101",
		"--activeness", "2",
		"--source", "5",
		"--salary", "-1,3",
		"--select",
		"--page", "3",
	)
	assert result.exit_code == 0
	mock_platform.search_geeks.assert_called_once_with(
		"python",
		city="101010100",
		page=3,
		job_id="job123",
		experience="3,5",
		degree="201,201",
		age="20,30",
		school_level="1101",
		activeness="2",
		source="5",
		select=True,
		salary="-1,3",
	)


@patch("boss_agent_cli.commands.recruiter.candidates.get_recruiter_platform_instance")
@patch("boss_agent_cli.commands.recruiter.candidates.AuthManager")
def test_recruiter_candidates_reports_error_when_platform_rejects(mock_auth_cls, mock_platform_cls):
	mock_platform = _ctx_mock(mock_platform_cls)
	mock_platform.search_geeks.return_value = {"code": 9, "message": "too fast"}
	mock_platform.parse_error.return_value = ("RATE_LIMITED", "too fast")
	result = _invoke("hr", "candidates", "python")
	assert result.exit_code == 1
	parsed = json.loads(result.output)
	_assert_error_contract(
		parsed,
		code="RATE_LIMITED",
		message="too fast",
		recoverable=True,
		recovery_action="等待后重试",
	)


@patch("boss_agent_cli.commands.recruiter.reply.get_recruiter_platform_instance")
@patch("boss_agent_cli.commands.recruiter.reply.AuthManager")
def test_recruiter_reply_maps_invalid_request_contract(mock_auth_cls, mock_platform_cls):
	mock_platform = _ctx_mock(mock_platform_cls)
	mock_platform.send_message.return_value = {"code": 121, "message": "请求不合法(121)"}
	mock_platform.is_success.return_value = False
	mock_platform.parse_error.return_value = ("INVALID_PARAM", "请求不合法(121)")
	result = _invoke("hr", "reply", "36226510", "你好")
	assert result.exit_code == 1
	parsed = json.loads(result.output)
	_assert_error_contract(
		parsed,
		code="INVALID_PARAM",
		message="请求不合法(121)",
		recoverable=False,
		recovery_action="修正参数",
	)


@patch("boss_agent_cli.commands.recruiter.chat.get_recruiter_platform_instance")
@patch("boss_agent_cli.commands.recruiter.chat.AuthManager")
def test_recruiter_chat_supports_data_envelope(mock_auth_cls, mock_platform_cls):
	mock_platform = _ctx_mock(mock_platform_cls)
	mock_platform.friend_list.return_value = {
		"code": 200,
		"data": {"friendList": [{"name": "候选人B"}]},
	}
	result = _invoke("hr", "chat")
	assert result.exit_code == 0
	parsed = json.loads(result.output)
	assert parsed["data"]["friendList"][0]["name"] == "候选人B"
	assert parsed["hints"]["next_actions"][0] == _hint("hr resume --help")


@patch("boss_agent_cli.commands.recruiter.chat.get_recruiter_platform_instance")
@patch("boss_agent_cli.commands.recruiter.chat.AuthManager")
def test_recruiter_chat_enriches_last_message_summary(mock_auth_cls, mock_platform_cls):
	mock_platform = _ctx_mock(mock_platform_cls)
	mock_platform.friend_list.return_value = {
		"code": 200,
		"data": {"friendList": [{"friendId": 12345, "name": "候选人B", "friendSource": 0}]},
	}
	mock_platform.last_messages.return_value = {
		"code": 200,
		"data": {
			"lastMessageList": [{
				"friendId": 12345,
				"unreadMsgCount": 3,
				"lastMsg": "您好，我对岗位很感兴趣",
				"lastMessageInfo": {"status": 2},
				"lastTime": "05-13 17:28",
			}],
		},
	}
	result = _invoke("hr", "chat")
	assert result.exit_code == 0
	parsed = json.loads(result.output)
	item = parsed["data"]["friendList"][0]
	assert item["unread"] == 3
	assert item["msg_status"] == "已读"
	assert item["last_msg"] == "您好，我对岗位很感兴趣"
	assert item["last_time"] == "05-13 17:28"
	mock_platform.last_messages.assert_called_once_with([12345])


@patch("boss_agent_cli.commands.recruiter.chat.get_recruiter_platform_instance")
@patch("boss_agent_cli.commands.recruiter.chat.AuthManager")
def test_recruiter_chat_supports_list_data_payload(mock_auth_cls, mock_platform_cls):
	mock_platform = _ctx_mock(mock_platform_cls)
	mock_platform.friend_list.return_value = {
		"code": 200,
		"data": [{"friendId": 12345, "name": "候选人B"}],
	}
	mock_platform.last_messages.return_value = {
		"code": 200,
		"data": {
			"lastMessageList": [{
				"friendId": 12345,
				"lastMsg": "您好",
				"lastMessageInfo": {"status": 1},
			}],
		},
	}
	result = _invoke("hr", "chat", "--label-id", "2")
	assert result.exit_code == 0
	parsed = json.loads(result.output)
	assert parsed["data"]["friendList"][0]["name"] == "候选人B"
	assert parsed["data"]["friendList"][0]["last_msg"] == "您好"


@patch("boss_agent_cli.commands.recruiter.chat.get_recruiter_platform_instance")
@patch("boss_agent_cli.commands.recruiter.chat.AuthManager")
def test_recruiter_chatmsg_returns_history_envelope(mock_auth_cls, mock_platform_cls):
	mock_platform = _ctx_mock(mock_platform_cls)
	mock_platform.chat_history.return_value = {
		"code": 200,
		"data": {
			"messages": [{
				"msgId": 9001,
				"from": {"name": "招聘者", "type": "boss"},
				"to": {"name": "候选人", "type": "geek"},
				"content": "您好，看了您的简历想进一步沟通",
				"time": "2026-05-12 14:30:00",
				"status": "已读",
			}],
			"hasMore": False,
		},
	}
	result = _invoke("hr", "chatmsg", "12345", "--count", "10")
	assert result.exit_code == 0
	parsed = json.loads(result.output)
	assert parsed["command"] == "hr.chatmsg"
	assert parsed["data"]["messages"][0]["content"] == "您好，看了您的简历想进一步沟通"
	assert parsed["data"]["hasMore"] is False
	mock_platform.chat_history.assert_called_once_with(12345, count=10, max_msg_id=None)


@patch("boss_agent_cli.commands.recruiter.chat.get_recruiter_platform_instance")
@patch("boss_agent_cli.commands.recruiter.chat.AuthManager")
def test_recruiter_last_messages_empty_result_points_to_chat(mock_auth_cls, mock_platform_cls):
	"""没有会话时不能只回空列表：Agent 需要一条可执行的后继命令。"""
	mock_platform = _ctx_mock(mock_platform_cls)
	mock_platform.friend_list.return_value = {"code": 200, "data": {"friendList": []}}

	result = _invoke("hr", "last-messages")

	assert result.exit_code == 0, result.output
	parsed = json.loads(result.output)
	assert parsed["data"] == {"friend_ids": [], "messages": []}
	assert parsed["hints"]["next_actions"] == [_hint("hr chat")]
	assert parsed["hints"]["operator_actions"]


@patch("boss_agent_cli.commands.recruiter.chat.get_recruiter_platform_instance")
@patch("boss_agent_cli.commands.recruiter.chat.AuthManager")
def test_recruiter_last_messages_returns_batch_summary(mock_auth_cls, mock_platform_cls):
	mock_platform = _ctx_mock(mock_platform_cls)
	mock_platform.friend_list.return_value = {
		"code": 200,
		"data": {"friendList": [{"friendId": 12345, "name": "候选人B"}]},
	}
	mock_platform.last_messages.return_value = {
		"code": 200,
		"data": {
			"lastMessageList": [{
				"friendId": 12345,
				"unreadMsgCount": 1,
				"lastMsg": "请问还在招聘吗",
				"lastMessageInfo": {"status": 1},
				"lastTime": "05-14 09:10",
			}],
		},
	}
	result = _invoke("hr", "last-messages")
	assert result.exit_code == 0
	parsed = json.loads(result.output)
	assert parsed["command"] == "hr.last-messages"
	assert parsed["data"]["friend_ids"] == [12345]
	assert parsed["data"]["messages"][0]["msg_status"] == "未读"
	assert parsed["data"]["messages"][0]["last_msg"] == "请问还在招聘吗"
	mock_platform.last_messages.assert_called_once_with([12345])


@patch("boss_agent_cli.commands.recruiter.chat.get_recruiter_platform_instance")
@patch("boss_agent_cli.commands.recruiter.chat.AuthManager")
def test_recruiter_chat_reports_error_when_platform_rejects(mock_auth_cls, mock_platform_cls):
	mock_platform = _ctx_mock(mock_platform_cls)
	mock_platform.friend_list.return_value = {"code": 37, "message": "stoken expired"}
	mock_platform.parse_error.return_value = ("TOKEN_REFRESH_FAILED", "stoken expired")
	result = _invoke("hr", "chat")
	assert result.exit_code == 1
	parsed = json.loads(result.output)
	_assert_error_contract(
		parsed,
		code="TOKEN_REFRESH_FAILED",
		message="stoken expired",
		recoverable=True,
		recovery_action=["boss", "--data-dir", str((Path.home() / ".boss-agent").resolve()), "login"],
	)


@patch("boss_agent_cli.commands.recruiter.applications.get_recruiter_platform_instance")
@patch("boss_agent_cli.commands.recruiter.applications.AuthManager")
def test_recruiter_applications_supports_data_envelope(mock_auth_cls, mock_platform_cls):
	mock_platform = _ctx_mock(mock_platform_cls)
	mock_platform.friend_list.return_value = {
		"code": 200,
		"data": {"friendList": [{"name": "候选人C"}]},
	}
	result = _invoke("hr", "applications")
	assert result.exit_code == 0
	parsed = json.loads(result.output)
	assert parsed["data"]["friendList"][0]["name"] == "候选人C"
	assert parsed["hints"]["next_actions"][0] == _hint("hr resume --help")
	assert parsed["hints"]["next_actions"][1] == _hint("hr chat")


@patch("boss_agent_cli.commands.recruiter.applications.get_recruiter_platform_instance")
@patch("boss_agent_cli.commands.recruiter.applications.AuthManager")
def test_recruiter_applications_reports_error_when_platform_rejects(mock_auth_cls, mock_platform_cls):
	mock_platform = _ctx_mock(mock_platform_cls)
	mock_platform.friend_list.return_value = {"code": 36, "message": "account risk"}
	mock_platform.parse_error.return_value = ("ACCOUNT_RISK", "account risk")
	result = _invoke("hr", "applications")
	assert result.exit_code == 1
	parsed = json.loads(result.output)
	_assert_error_contract(
		parsed,
		code="ACCOUNT_RISK",
		message=risk_error_message("ACCOUNT_RISK"),
		recoverable=False,
		recovery_action=_risk_recovery_for_default_dir("ACCOUNT_RISK"),
	)


@patch("boss_agent_cli.commands.recruiter.jobs.get_recruiter_platform_instance")
@patch("boss_agent_cli.commands.recruiter.jobs.AuthManager")
def test_recruiter_jobs_list_supports_data_envelope(mock_auth_cls, mock_platform_cls):
	mock_platform = _ctx_mock(mock_platform_cls)
	mock_platform.list_jobs.return_value = {
		"code": 200,
		"data": {"jobList": [{"jobName": "后端工程师"}]},
	}
	result = _invoke("hr", "jobs", "list")
	assert result.exit_code == 0
	parsed = json.loads(result.output)
	assert parsed["data"]["jobList"][0]["jobName"] == "后端工程师"


@patch("boss_agent_cli.commands.recruiter.jobs.get_recruiter_platform_instance")
@patch("boss_agent_cli.commands.recruiter.jobs.AuthManager")
def test_recruiter_jobs_list_reports_error_when_platform_rejects(mock_auth_cls, mock_platform_cls):
	mock_platform = _ctx_mock(mock_platform_cls)
	mock_platform.list_jobs.return_value = {"code": 9, "message": "too fast"}
	mock_platform.parse_error.return_value = ("RATE_LIMITED", "too fast")
	result = _invoke("hr", "jobs", "list")
	assert result.exit_code == 1
	parsed = json.loads(result.output)
	_assert_error_contract(
		parsed,
		code="RATE_LIMITED",
		message="too fast",
		recoverable=True,
		recovery_action="等待后重试",
	)


@patch("boss_agent_cli.commands.recruiter.jobs.get_recruiter_platform_instance")
@patch("boss_agent_cli.commands.recruiter.jobs.AuthManager")
def test_recruiter_jobs_offline_reports_error_when_platform_rejects(mock_auth_cls, mock_platform_cls):
	mock_platform = _ctx_mock(mock_platform_cls)
	mock_platform.job_offline.return_value = {"code": 37, "message": "stoken expired"}
	mock_platform.is_success.return_value = False
	mock_platform.parse_error.return_value = ("TOKEN_REFRESH_FAILED", "stoken expired")
	result = _invoke("hr", "jobs", "offline", "enc-job-1")
	assert result.exit_code == 1
	parsed = json.loads(result.output)
	assert parsed["ok"] is False
	_assert_error_contract(
		parsed,
		code="TOKEN_REFRESH_FAILED",
		message="stoken expired",
		recoverable=True,
		recovery_action=["boss", "--data-dir", str((Path.home() / ".boss-agent").resolve()), "login"],
	)


@patch("boss_agent_cli.commands.recruiter.jobs.get_recruiter_platform_instance")
@patch("boss_agent_cli.commands.recruiter.jobs.AuthManager")
def test_recruiter_jobs_online_reports_error_when_platform_rejects(mock_auth_cls, mock_platform_cls):
	mock_platform = _ctx_mock(mock_platform_cls)
	mock_platform.job_online.return_value = {"code": 9, "message": "too fast"}
	mock_platform.is_success.return_value = False
	mock_platform.parse_error.return_value = ("RATE_LIMITED", "too fast")
	result = _invoke("hr", "jobs", "online", "enc-job-1")
	assert result.exit_code == 1
	parsed = json.loads(result.output)
	assert parsed["ok"] is False
	_assert_error_contract(
		parsed,
		code="RATE_LIMITED",
		message="too fast",
		recoverable=True,
		recovery_action="等待后重试",
	)


@patch("boss_agent_cli.commands.recruiter.jobs.get_recruiter_platform_instance")
@patch("boss_agent_cli.commands.recruiter.jobs.AuthManager")
def test_recruiter_jobs_success_paths_point_to_the_next_step(mock_auth_cls, mock_platform_cls):
	"""hr jobs 的成功信封原先没有 hints：Agent 改完职位状态后看不出下一步。

	上线 / 下线是成对动作，列表之后要点进详情，详情之后才是上下线。
	"""
	mock_platform = _ctx_mock(mock_platform_cls)
	mock_platform.list_jobs.return_value = {"code": 0, "zpData": {"data": []}}
	mock_platform.job_offline.return_value = {"code": 0}
	mock_platform.job_online.return_value = {"code": 0}
	mock_platform.job_detail.return_value = {"code": 0, "zpData": {"jobName": "后端工程师"}}

	cases = [
		(("hr", "jobs", "list"), [_hint("hr jobs detail --help")]),
		(("hr", "jobs", "offline", "enc-job-1"), [_hint("hr jobs list"), _hint("hr jobs online enc-job-1")]),
		(("hr", "jobs", "online", "enc-job-1"), [_hint("hr jobs list"), _hint("hr jobs offline enc-job-1")]),
		(
			("hr", "jobs", "detail", "enc-job-1"),
			[_hint("hr jobs offline enc-job-1"), _hint("hr jobs online enc-job-1"), _hint("hr jobs list")],
		),
	]
	for args, expected in cases:
		result = _invoke(*args)
		assert result.exit_code == 0, result.output
		parsed = json.loads(result.output)
		assert parsed["hints"]["next_actions"] == expected, args


@patch("boss_agent_cli.commands.recruiter.jobs.get_recruiter_platform_instance")
@patch("boss_agent_cli.commands.recruiter.jobs.AuthManager")
def test_recruiter_jobs_detail_reports_error_when_platform_rejects(mock_auth_cls, mock_platform_cls):
	mock_platform = _ctx_mock(mock_platform_cls)
	mock_platform.job_detail.return_value = {"code": 37, "message": "stoken expired"}
	mock_platform.is_success.return_value = False
	mock_platform.parse_error.return_value = ("TOKEN_REFRESH_FAILED", "stoken expired")
	result = _invoke("hr", "jobs", "detail", "enc-job-1")
	assert result.exit_code == 1
	parsed = json.loads(result.output)
	assert parsed["ok"] is False
	_assert_error_contract(
		parsed,
		code="TOKEN_REFRESH_FAILED",
		message="stoken expired",
		recoverable=True,
		recovery_action=["boss", "--data-dir", str((Path.home() / ".boss-agent").resolve()), "login"],
	)


@patch("boss_agent_cli.commands.recruiter.resume.get_recruiter_platform_instance")
@patch("boss_agent_cli.commands.recruiter.resume.AuthManager")
def test_recruiter_resume_exchange_supports_data_envelope(mock_auth_cls, mock_platform_cls):
	mock_platform = _ctx_mock(mock_platform_cls)
	mock_platform.exchange_request_by_friend.return_value = {
		"code": 200,
		"data": {"exchangeStatus": "sent"},
	}
	result = _invoke("hr", "resume", "--exchange", "--friend-id", "1")
	assert result.exit_code == 0
	parsed = json.loads(result.output)
	assert parsed["data"]["exchangeStatus"] == "sent"
	assert "联系方式交换请求已发送" == parsed["data"]["message"]
	assert parsed["hints"]["next_actions"][0] == _hint("hr applications")
	mock_platform.exchange_request_by_friend.assert_called_once_with(1, exchange_type=1)


@pytest.mark.parametrize("envelope", ["zpData", "data"])
@pytest.mark.parametrize("payload", [None, "oops", ["oops"], 7])
@patch("boss_agent_cli.commands.recruiter.resume.get_recruiter_platform_instance")
@patch("boss_agent_cli.commands.recruiter.resume.AuthManager")
def test_recruiter_resume_exchange_preserves_confirmed_success(mock_auth_cls, mock_platform_cls, envelope, payload):
	mock_platform = _ctx_mock(mock_platform_cls)
	mock_platform.exchange_request_by_friend.return_value = {"code": 0, envelope: payload}

	result = _invoke("hr", "resume", "--exchange", "--friend-id", "1")

	assert result.exit_code == 0, result.output
	parsed = json.loads(result.output)
	assert parsed["ok"] is True
	assert parsed["data"] == {"message": "联系方式交换请求已发送"}
	mock_platform.exchange_request_by_friend.assert_called_once_with(1, exchange_type=1)


@patch("boss_agent_cli.commands.recruiter.resume.get_recruiter_platform_instance")
@patch("boss_agent_cli.commands.recruiter.resume.AuthManager")
def test_recruiter_resume_exchange_wechat_maps_to_type_2(mock_auth_cls, mock_platform_cls):
	mock_platform = _ctx_mock(mock_platform_cls)
	mock_platform.exchange_request_by_friend.return_value = {"code": 200, "data": {"exchangeStatus": "sent"}}
	result = _invoke("hr", "resume", "--exchange", "--type", "wechat", "--friend-id", "1")
	assert result.exit_code == 0
	parsed = json.loads(result.output)
	assert parsed["data"]["exchangeStatus"] == "sent"
	mock_platform.exchange_request_by_friend.assert_called_once_with(1, exchange_type=2)


@patch("boss_agent_cli.commands.recruiter.resume.get_recruiter_platform_instance")
@patch("boss_agent_cli.commands.recruiter.resume.AuthManager")
def test_recruiter_resume_exchange_reports_error_when_platform_rejects(mock_auth_cls, mock_platform_cls):
	mock_platform = _ctx_mock(mock_platform_cls)
	mock_platform.exchange_request_by_friend.return_value = {"code": 37, "message": "stoken expired"}
	mock_platform.is_success.return_value = False
	mock_platform.parse_error.return_value = ("TOKEN_REFRESH_FAILED", "stoken expired")
	result = _invoke("hr", "resume", "--exchange", "--friend-id", "1")
	assert result.exit_code == 1
	parsed = json.loads(result.output)
	assert parsed["ok"] is False
	_assert_error_contract(
		parsed,
		code="TOKEN_REFRESH_FAILED",
		message="stoken expired",
		recoverable=True,
		recovery_action=["boss", "--data-dir", str((Path.home() / ".boss-agent").resolve()), "login"],
	)


@patch("boss_agent_cli.commands.recruiter.resume.get_recruiter_platform_instance")
@patch("boss_agent_cli.commands.recruiter.resume.AuthManager")
def test_recruiter_resume_retired_endpoint_envelope(mock_auth_cls, mock_platform_cls):
	client = MagicMock()
	platform = BossRecruiterPlatform(client)
	client.view_geek.return_value = {
		"code": 1,
		"message": "旧简历接口已下线，请关闭相关插件后刷新页面重试",
		"__cli_endpoint_hint__": "https://www.zhipin.com/wapi/zpjob/view/geek/info",
	}
	mock_platform_cls.return_value = platform
	result = _invoke("hr", "resume", "geek-1", "--job-id", "job-1", "--security-id", "sec-1")
	assert result.exit_code == 1
	parsed = json.loads(result.output)
	_assert_error_contract(
		parsed,
		code="ENDPOINT_DEPRECATED",
		message="旧简历接口已下线，请关闭相关插件后刷新页面重试",
		recoverable=False,
		recovery_action=ERROR_CODES["ENDPOINT_DEPRECATED"]["recovery_action"],
	)
	assert parsed["error"]["details"]["tracking_issue"].endswith("/issues/472")


@patch("boss_agent_cli.commands.recruiter.resume.get_recruiter_platform_instance")
@patch("boss_agent_cli.commands.recruiter.resume.AuthManager")
def test_recruiter_resume_parse_supports_data_envelope(mock_auth_cls, mock_platform_cls):
	mock_platform = _ctx_mock(mock_platform_cls)
	mock_platform.view_geek.return_value = {
		"code": 200,
		"data": {
			"geekDetailInfo": {
				"geekBaseInfo": {
					"name": "张三",
					"gender": 1,
					"ageDesc": "28岁",
					"degreeCategory": "本科",
					"workYearDesc": "5年",
					"activeTimeDesc": "今日活跃",
				},
				"showExpectPosition": {
					"positionName": "后端工程师",
					"salaryDesc": "30-40K",
					"locationName": "上海",
				},
			},
		},
	}
	result = _invoke("hr", "resume", "geek-1", "--job-id", "job-1", "--security-id", "sec-1")
	assert result.exit_code == 0
	parsed = json.loads(result.output)
	assert parsed["data"]["basic"]["name"] == "张三"
	assert parsed["data"]["expectation"]["position"] == "后端工程师"
	assert parsed["hints"]["next_actions"][0] == _hint("hr applications")


@pytest.mark.parametrize("envelope", ["zpData", "data"])
@pytest.mark.parametrize("expectation", [None, "oops", ["oops"], 7])
@patch("boss_agent_cli.commands.recruiter.resume.get_recruiter_platform_instance")
@patch("boss_agent_cli.commands.recruiter.resume.AuthManager")
def test_recruiter_resume_keeps_other_sections_with_drifted_expectation(mock_auth_cls, mock_platform_cls, envelope, expectation):
	mock_platform = _ctx_mock(mock_platform_cls)
	mock_platform.view_geek.return_value = {
		"code": 0,
		envelope: {"geekDetailInfo": {
			"showExpectPosition": expectation,
			"geekWorkExpList": [{"positionName": "测试工程师"}],
		}},
	}

	result = _invoke("hr", "resume", "geek-1", "--job-id", "job-1", "--security-id", "sec-1")

	assert result.exit_code == 0, result.output
	parsed = json.loads(result.output)
	assert parsed["ok"] is True
	assert parsed["data"]["expectation"] == {"position": "", "salary": "", "city": ""}
	assert parsed["data"]["work_experience"][0]["position"] == "测试工程师"
	mock_platform.view_geek.assert_called_once_with("geek-1", "job-1", security_id="sec-1")


@patch("boss_agent_cli.commands.recruiter.resume.get_recruiter_platform_instance")
@patch("boss_agent_cli.commands.recruiter.resume.AuthManager")
def test_recruiter_resume_parse_reports_error_when_platform_rejects(mock_auth_cls, mock_platform_cls):
	mock_platform = _ctx_mock(mock_platform_cls)
	mock_platform.view_geek.return_value = {"code": 37, "message": "stoken expired"}
	mock_platform.parse_error.return_value = ("TOKEN_REFRESH_FAILED", "stoken expired")
	result = _invoke("hr", "resume", "geek-1", "--job-id", "job-1", "--security-id", "sec-1")
	assert result.exit_code == 1
	parsed = json.loads(result.output)
	_assert_error_contract(
		parsed,
		code="TOKEN_REFRESH_FAILED",
		message="stoken expired",
		recoverable=True,
		recovery_action=["boss", "--data-dir", str((Path.home() / ".boss-agent").resolve()), "login"],
	)


@patch("boss_agent_cli.commands.recruiter.reply.get_recruiter_platform_instance")
@patch("boss_agent_cli.commands.recruiter.reply.AuthManager")
def test_recruiter_reply_reports_error_when_platform_rejects(mock_auth_cls, mock_platform_cls):
	mock_platform = _ctx_mock(mock_platform_cls)
	mock_platform.send_message_by_friend.return_value = {"code": 9, "message": "too fast"}
	mock_platform.is_success.return_value = False
	mock_platform.parse_error.return_value = ("RATE_LIMITED", "too fast")
	result = _invoke("hr", "reply", "123", "你好")
	assert result.exit_code == 1
	parsed = json.loads(result.output)
	assert parsed["ok"] is False
	_assert_error_contract(
		parsed,
		code="RATE_LIMITED",
		message="too fast",
		recoverable=True,
		recovery_action="等待后重试",
	)


@patch("boss_agent_cli.commands.recruiter.reply.get_recruiter_platform_instance")
@patch("boss_agent_cli.commands.recruiter.reply.AuthManager")
def test_recruiter_reply_success_does_not_echo_message_body(mock_auth_cls, mock_platform_cls):
	"""招聘者回复成功信封不应回显聊天正文。"""
	mock_platform = _ctx_mock(mock_platform_cls)
	mock_platform.send_message_by_friend.return_value = {"code": 0, "zpData": {"friendId": 123}}
	private_message = "候选人张三问薪资 30K 可否远程"

	result = _invoke("hr", "reply", "123", private_message)

	assert result.exit_code == 0
	parsed = json.loads(result.output)
	assert parsed["ok"] is True
	assert parsed["data"] == {"friend_id": 123, "sent": True}
	assert private_message not in result.output
	mock_platform.send_message_by_friend.assert_called_once_with(123, private_message)


@patch("boss_agent_cli.commands.recruiter.request_resume.get_recruiter_platform_instance")
@patch("boss_agent_cli.commands.recruiter.request_resume.AuthManager")
def test_recruiter_request_resume_reports_error_when_platform_rejects(mock_auth_cls, mock_platform_cls):
	mock_platform = _ctx_mock(mock_platform_cls)
	mock_platform.exchange_request_by_friend.return_value = {"code": 36, "message": "account risk"}
	mock_platform.is_success.return_value = False
	mock_platform.parse_error.return_value = ("ACCOUNT_RISK", "account risk")
	result = _invoke("hr", "request-resume", "123")
	assert result.exit_code == 1
	parsed = json.loads(result.output)
	assert parsed["ok"] is False
	_assert_error_contract(
		parsed,
		code="ACCOUNT_RISK",
		message=risk_error_message("ACCOUNT_RISK"),
		recoverable=False,
		recovery_action=_risk_recovery_for_default_dir("ACCOUNT_RISK"),
	)


def test_parse_resume_accepts_data_envelope():
	result = parse_resume(
		{
			"code": 200,
			"data": {
				"geekDetailInfo": {
					"geekBaseInfo": {"name": "李四", "gender": 1},
					"showExpectPosition": {"positionName": "Python 工程师"},
				},
			},
		}
	)
	assert result["basic"]["name"] == "李四"
	assert result["expectation"]["position"] == "Python 工程师"


@pytest.mark.parametrize(
	"detail",
	[
		None,
		{"geekBaseInfo": None},
		{"geekWorkExpList": None},
		{"geekProjExpList": None},
		{"geekEduExpList": None},
		{"geekCertificationList": None},
		{"jobCompetitive": None},
		{"geekWorkExpList": [None, 123], "geekEduExpList": [None], "geekCertificationList": [None, {"certName": "PMP"}]},
	],
)
def test_parse_resume_tolerates_null_and_drifted_sections(detail):
	"""平台把简历字段返回成 null 或列表元素漂移时按空 section 处理（Issue #1140）。"""
	result = parse_resume({"zpData": {"geekDetailInfo": detail}})

	assert result["work_experience"] == [] or all(isinstance(item, dict) for item in result["work_experience"])
	assert result["project_experience"] == []
	assert result["education"] == []
	assert isinstance(result["certifications"], list)


def test_parse_resume_accepts_unwrapped_payload():
	result = parse_resume(
		{
			"geekDetailInfo": {
				"geekBaseInfo": {"name": "王五", "gender": 0},
				"showExpectPosition": {"positionName": "测试工程师"},
			},
		}
	)
	assert result["basic"]["name"] == "王五"
	assert result["expectation"]["position"] == "测试工程师"


def test_parse_resume_reads_wasm_education_field_names():
	result = parse_resume(
		{
			"zpData": {
				"geekDetailInfo": {
					"geekEduExpList": [
						{
							"school": "示例大学",
							"major": "计算机",
							"degreeName": "本科",
							"startDateDesc": "2016.09",
							"endDateDesc": "2020.06",
						}
					],
				},
			},
		}
	)
	education = result["education"][0]
	assert education["school"] == "示例大学"
	assert education["major"] == "计算机"
	assert education["degree"] == "本科"
	assert education["start"] == "2016.09"
	assert education["end"] == "2020.06"


@pytest.mark.parametrize(
	("base", "expected"),
	[
		pytest.param({}, "", id="missing"),
		pytest.param({"gender": None}, "", id="null"),
		pytest.param({"gender": ""}, "", id="empty"),
		pytest.param({"gender": "unknown"}, "", id="unknown-string"),
		pytest.param({"gender": 99}, "", id="unknown-code"),
		pytest.param({"gender": -1}, "", id="negative-code"),
		pytest.param({"gender": "1"}, "", id="numeric-string"),
		pytest.param({"gender": True}, "", id="true"),
		pytest.param({"gender": False}, "", id="false"),
		pytest.param({"gender": []}, "", id="list"),
		pytest.param({"gender": {}}, "", id="object"),
		pytest.param({"gender": 0}, "女", id="female"),
		pytest.param({"gender": 1}, "男", id="male"),
	],
)
def test_parse_resume_gender_preserves_unknown(base, expected):
	"""缺失或未知的性别不能在结构化简历里凭空变成女（Issue #909）。"""
	result = parse_resume({"geekDetailInfo": {"geekBaseInfo": base}})

	assert result["basic"]["gender"] == expected


@pytest.mark.parametrize("envelope", ["zpData", "data"])
@pytest.mark.parametrize("base", [{}, {"gender": None}, {"gender": 99}], ids=["missing", "null", "unknown"])
@patch("boss_agent_cli.commands.recruiter.resume.get_recruiter_platform_instance")
@patch("boss_agent_cli.commands.recruiter.resume.AuthManager")
def test_recruiter_resume_keeps_unknown_gender_empty(mock_auth_cls, mock_platform_cls, tmp_path, envelope, base):
	"""缺少性别仍是有效简历，七键成功信封必须保留未知而非补全个人属性。"""
	mock_platform = _ctx_mock(mock_platform_cls)
	mock_platform.view_geek.return_value = {
		"code": 0,
		envelope: {"geekDetailInfo": {"geekBaseInfo": {"name": "示例候选人", **base}}},
	}

	result = _invoke("--data-dir", str(tmp_path), "hr", "resume", "geek-example", "--job-id", "job-example", "--security-id", "sid-example")

	assert result.exit_code == 0, result.output
	payload = json.loads(result.output)
	assert set(payload) == {"ok", "schema_version", "command", "data", "pagination", "error", "hints"}
	assert payload["ok"] is True
	assert payload["data"]["basic"]["name"] == "示例候选人"
	assert payload["data"]["basic"]["gender"] == ""
	mock_platform.view_geek.assert_called_once_with("geek-example", "job-example", security_id="sid-example")


def test_hr_group_rejects_removed_zhilian_platform():
	runner = CliRunner()
	result = runner.invoke(cli, ["--platform", "zhilian", "--json", "hr", "candidates", "python"])
	assert result.exit_code == 1
	parsed = json.loads(result.output)
	assert parsed["ok"] is False
	assert parsed["error"]["code"] == "INVALID_PARAM"
	assert "不支持的平台" in parsed["error"]["message"]


@patch("boss_agent_cli.commands.recruiter.reply.get_recruiter_platform_instance")
@patch("boss_agent_cli.commands.recruiter.reply.AuthManager")
def test_recruiter_reply_rejects_blank_message(mock_auth_cls, mock_platform_cls):
	"""空白回复会真的作为一条空消息发到候选人会话，必须在本地拦下。"""
	mock_platform = _ctx_mock(mock_platform_cls)
	result = _invoke("hr", "reply", "123", "   ")
	assert result.exit_code == 1
	parsed = json.loads(result.output)
	assert parsed["error"]["code"] == "INVALID_PARAM"
	assert parsed["hints"]["next_actions"] == [_hint("hr chat")]
	assert _hint("hr chat") in parsed["error"]["recovery_action"]
	mock_platform.send_message_by_friend.assert_not_called()


@patch("boss_agent_cli.commands.recruiter.reply.get_recruiter_platform_instance")
@patch("boss_agent_cli.commands.recruiter.reply.AuthManager")
def test_recruiter_reply_rejects_unencodable_message(mock_auth_cls, mock_platform_cls):
	"""孤立代理项作为正文：入口按 INVALID_PARAM 拒绝，绝不构造平台调用（Issue #2596）。"""
	mock_platform = _ctx_mock(mock_platform_cls)
	result = _invoke("hr", "reply", "1", "\ud800")
	assert result.exit_code == 1
	parsed = json.loads(result.output)
	assert parsed["error"]["code"] == "INVALID_PARAM"
	assert "UTF-8" in parsed["error"]["message"]
	# 请求从未发出：既不调用发送，也不降级到浏览器通道被误判 ACTION_UNCONFIRMED。
	mock_platform.send_message_by_friend.assert_not_called()
	mock_auth_cls.assert_not_called()


@patch("boss_agent_cli.commands.recruiter.reply.get_recruiter_platform_instance")
@patch("boss_agent_cli.commands.recruiter.reply.AuthManager")
def test_recruiter_reply_allows_normal_multibyte_message(mock_auth_cls, mock_platform_cls):
	"""正常中文 / emoji 正文照常发出，孤立代理守卫不误伤。"""
	mock_platform = _ctx_mock(mock_platform_cls)
	mock_platform.send_message_by_friend.return_value = {"code": 0, "zpData": {"friendId": 1}}
	result = _invoke("hr", "reply", "1", "你好🙂")
	assert result.exit_code == 0
	mock_platform.send_message_by_friend.assert_called_once_with(1, "你好🙂")


@patch("boss_agent_cli.commands.recruiter.jobs.get_recruiter_platform_instance")
@patch("boss_agent_cli.commands.recruiter.jobs.AuthManager")
def test_recruiter_jobs_offline_rejects_blank_job_id(mock_auth_cls, mock_platform_cls):
	"""空 job_id 的「下线」请求不该真的发给平台。"""
	mock_platform = _ctx_mock(mock_platform_cls)
	result = _invoke("hr", "jobs", "offline", " ")
	assert result.exit_code == 1
	parsed = json.loads(result.output)
	assert parsed["error"]["code"] == "INVALID_PARAM"
	assert parsed["hints"]["next_actions"] == [_hint("hr jobs list")]
	assert _hint("hr jobs list") in parsed["error"]["recovery_action"]
	mock_platform.job_offline.assert_not_called()


@patch("boss_agent_cli.commands.recruiter.jobs.get_recruiter_platform_instance")
@patch("boss_agent_cli.commands.recruiter.jobs.AuthManager")
def test_recruiter_jobs_online_rejects_blank_job_id(mock_auth_cls, mock_platform_cls):
	mock_platform = _ctx_mock(mock_platform_cls)
	result = _invoke("hr", "jobs", "online", " ")
	assert result.exit_code == 1
	parsed = json.loads(result.output)
	assert parsed["error"]["code"] == "INVALID_PARAM"
	assert parsed["hints"]["next_actions"] == [_hint("hr jobs list")]
	assert _hint("hr jobs list") in parsed["error"]["recovery_action"]
	mock_platform.job_online.assert_not_called()


@patch("boss_agent_cli.commands.recruiter.jobs.get_recruiter_platform_instance")
@patch("boss_agent_cli.commands.recruiter.jobs.AuthManager")
def test_recruiter_jobs_detail_rejects_blank_enc_job_id(mock_auth_cls, mock_platform_cls):
	mock_platform = _ctx_mock(mock_platform_cls)
	result = _invoke("hr", "jobs", "detail", " ")
	assert result.exit_code == 1
	parsed = json.loads(result.output)
	assert parsed["error"]["code"] == "INVALID_PARAM"
	assert parsed["hints"]["next_actions"] == [_hint("hr jobs list")]
	assert _hint("hr jobs list") in parsed["error"]["recovery_action"]
	mock_platform.job_detail.assert_not_called()


@patch("boss_agent_cli.commands.recruiter.resume.get_recruiter_platform_instance")
@patch("boss_agent_cli.commands.recruiter.resume.AuthManager")
def test_recruiter_resume_exchange_without_friend_id_points_at_chat(mock_auth_cls, mock_platform_cls):
	"""缺 --friend-id 时给出可执行来源命令，而不是笼统的「修正参数」。"""
	mock_platform = _ctx_mock(mock_platform_cls)
	result = _invoke("hr", "resume", "--exchange")
	assert result.exit_code == 1
	parsed = json.loads(result.output)
	assert parsed["error"]["code"] == "INVALID_PARAM"
	assert parsed["error"]["recoverable"] is False
	assert parsed["hints"]["next_actions"] == [_hint("hr chat")]
	assert _hint("hr chat") in parsed["error"]["recovery_action"]
	mock_platform.exchange_request_by_friend.assert_not_called()


@patch("boss_agent_cli.commands.recruiter.resume.get_recruiter_platform_instance")
@patch("boss_agent_cli.commands.recruiter.resume.AuthManager")
def test_recruiter_resume_without_ids_points_at_applications(mock_auth_cls, mock_platform_cls):
	"""缺 --job-id / --security-id 时给出可执行来源命令。"""
	mock_platform = _ctx_mock(mock_platform_cls)
	result = _invoke("hr", "resume")
	assert result.exit_code == 1
	parsed = json.loads(result.output)
	assert parsed["error"]["code"] == "INVALID_PARAM"
	assert parsed["error"]["recoverable"] is False
	assert parsed["hints"]["next_actions"] == [_hint("hr applications")]
	assert _hint("hr applications") in parsed["error"]["recovery_action"]
	mock_platform.view_geek.assert_not_called()
