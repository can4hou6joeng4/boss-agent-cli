import json
from unittest.mock import patch

from click.testing import CliRunner

from boss_agent_cli.main import cli


def _ctx_mock(mock_cls):
	instance = mock_cls.return_value
	instance.__enter__ = lambda self: self
	instance.__exit__ = lambda self, *a: None
	instance.unwrap_data.side_effect = lambda response: response.get("zpData") if "zpData" in response else response.get("data")
	instance.is_success.side_effect = lambda response: response.get("code", 0) in (0, 200)
	return instance


def _friend_list_response(items):
	return {"zpData": {"result": items, "friendList": items}}


def _friend():
	return {
		"name": "张HR",
		"securityId": "sec_001",
		"uid": 99,
		"title": "HR",
		"brandName": "TestCo",
		"friendSource": 0,
		"encryptJobId": "job_001",
		"lastMsg": "发我一份简历",
		"lastTS": 1700000001000,
		"unreadMsgCount": 1,
		"relationType": 1,
		"lastMessageInfo": {"status": 1},
	}


@patch("boss_agent_cli.commands.chat_summary.get_platform_instance")
@patch("boss_agent_cli.commands.chat_summary.AuthManager")
def test_chat_summary_command_success(mock_auth_cls, mock_client_cls):
	mock_client = _ctx_mock(mock_client_cls)
	mock_client.friend_list.return_value = _friend_list_response([_friend()])
	mock_client.chat_history.return_value = {
		"zpData": {
			"messages": [
				{"from": {"uid": 12345, "name": "我"}, "type": 1, "text": "您好", "time": 1700000000000},
				{"from": {"uid": 99, "name": "张HR"}, "type": 1, "text": "发我一份简历", "time": 1700000001000},
			]
		}
	}
	runner = CliRunner()
	result = runner.invoke(cli, ["--json", "chat-summary", "sec_001"])
	assert result.exit_code == 0
	parsed = json.loads(result.output)
	assert parsed["ok"] is True
	assert parsed["data"]["stage"] == "reply_needed"
	assert parsed["data"]["security_id"] == "sec_001"


@patch("boss_agent_cli.commands.chat_summary.get_platform_instance")
@patch("boss_agent_cli.commands.chat_summary.AuthManager")
def test_chat_summary_reports_chat_history_error(mock_auth_cls, mock_client_cls):
	mock_client = _ctx_mock(mock_client_cls)
	mock_client.friend_list.return_value = _friend_list_response([_friend()])
	mock_client.chat_history.return_value = {"code": 9, "message": "too fast"}
	mock_client.parse_error.return_value = ("RATE_LIMITED", "too fast")
	runner = CliRunner()
	result = runner.invoke(cli, ["--json", "chat-summary", "sec_001"])
	assert result.exit_code == 1
	parsed = json.loads(result.output)
	assert parsed["error"]["code"] == "RATE_LIMITED"
	assert parsed["error"]["message"] == "too fast"


@patch("boss_agent_cli.commands.chat_summary.get_platform_instance")
@patch("boss_agent_cli.commands.chat_summary.AuthManager")
def test_chat_summary_reports_friend_list_error(mock_auth_cls, mock_client_cls):
	mock_client = _ctx_mock(mock_client_cls)
	mock_client.friend_list.return_value = {"code": 37, "message": "stoken expired"}
	mock_client.parse_error.return_value = ("TOKEN_REFRESH_FAILED", "stoken expired")
	runner = CliRunner()
	result = runner.invoke(cli, ["--json", "chat-summary", "sec_001"])
	assert result.exit_code == 1
	parsed = json.loads(result.output)
	assert parsed["error"]["code"] == "TOKEN_REFRESH_FAILED"
	assert parsed["error"]["message"] == "stoken expired"


def test_chat_summary_is_exposed_in_schema():
	runner = CliRunner()
	result = runner.invoke(cli, ["schema"])
	assert result.exit_code == 0
	parsed = json.loads(result.output)
	assert "chat-summary" in parsed["data"]["commands"]


@patch("boss_agent_cli.commands.chat_summary.get_platform_instance")
@patch("boss_agent_cli.commands.chat_summary.AuthManager")
def test_chat_summary_next_actions_quote_shell_metachar_uid(mock_auth_cls, mock_client_cls):
	"""平台返回的字符串 uid 含 shell 元字符时，next_actions 必须加引号（Issue #1783）。

	照抄 next_actions 重放时，未转义的 ``$(...)`` / 反引号 / ``;`` 会在 shell 里
	执行注入命令；与 chatmsg.py 同口径走 positional_hint。
	"""
	malicious_uid = "a$(touch /tmp/should-not-exist)"
	mock_client = _ctx_mock(mock_client_cls)
	mock_client.friend_list.return_value = _friend_list_response([_friend()])
	mock_client.chat_history.return_value = {
		"zpData": {"messages": [{"from": {"uid": 1}, "type": 1, "text": "hi", "time": 1}], "hasMore": True}
	}
	# resolve_friend_or_emit 返回的 friend_item 的 uid 是恶意字符串。
	with patch(
		"boss_agent_cli.commands.chat_summary.resolve_friend_or_emit",
		return_value={"uid": malicious_uid, "securityId": "sec_001"},
	):
		runner = CliRunner()
		result = runner.invoke(cli, ["--json", "chat-summary", "sec_001"])
	assert result.exit_code == 0, result.output
	parsed = json.loads(result.output)
	actions = parsed["hints"]["next_actions"]
	joined = " ".join(actions)
	# 元字符必须被单引号包裹，不能以可执行形态出现。
	assert f"chatmsg '{malicious_uid}'" in joined
	assert "chat-summary" in joined
	# 不能出现未加引号的裸 $() 形态。
	assert "chatmsg a$(" not in joined
