"""Issue #3234–#3237：招聘者聊天摘要的取值回退与跨入口容器口径。"""

from __future__ import annotations

import datetime
import json
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from click.testing import CliRunner

from boss_agent_cli.main import cli
from boss_agent_cli.output import Logger
from boss_agent_cli.services.recruiter_chat_summary import (
	merge_last_messages,
	message_status_label,
	message_text,
	normalize_last_message,
)
from boss_agent_cli.wizard.actions import DEFAULT_ACTIONS, ActionContext

_MESSAGE = {"mid": 7, "body": {"text": "您好"}, "createTime": 1}
_LAST_TS = 1_791_518_413_000
_UPDATE_TIME = 1_791_516_891_255


def _expected_time(ms: int) -> str:
	return datetime.datetime.fromtimestamp(ms / 1000).strftime("%m-%d %H:%M")


# ── #3234：空 lastMsgInfo 不能截断 lastMessageInfo 回退 ─────────────


def test_empty_last_msg_info_falls_back_to_last_message_info() -> None:
	item = {
		"friendId": 66001,
		"lastMsgInfo": {},
		"lastMessageInfo": {"showText": "hi", "status": 2, "msgTime": _LAST_TS},
	}

	result = normalize_last_message(item)

	assert result["last_msg"] == "hi"
	assert result["msg_status"] == "已读"
	assert result["last_time"] == _expected_time(_LAST_TS)
	assert message_text(item) == "hi"


# ── #3237：不可用状态值不能压掉合法 status ─────────────────────────


@pytest.mark.parametrize("bad", [{}, [], True, 1.5])
def test_unusable_last_msg_status_falls_back_to_status(bad: Any) -> None:
	assert message_status_label({"lastMsgStatus": bad, "status": 2}) == "已读"


def test_unusable_info_status_falls_back_to_status() -> None:
	assert message_status_label({"lastMessageInfo": {"status": {}}, "status": 2}) == "已读"


def test_empty_string_last_msg_status_still_falls_back() -> None:
	assert message_status_label({"lastMsgStatus": "", "status": 2}) == "已读"


# ── #3236：摘要按字段覆盖，不能抹掉 friend_list 自带值 ──────────────


def test_merge_keeps_friend_list_message_when_summary_lacks_it() -> None:
	rows = [{"friendId": 66001, "lastMsg": "hello", "lastTS": _LAST_TS, "updateTime": _UPDATE_TIME}]

	counts = merge_last_messages(rows, [{"friendId": 66001, "unread": 3}])

	assert counts == {"last_messages": 1}
	assert rows[0]["last_msg"] == "hello"
	assert rows[0]["unread"] == 3
	# 精确消息时间优先于会话更新时间，也不再被整条覆盖冲掉。
	assert rows[0]["last_time"] == _expected_time(_LAST_TS)
	assert "last_time_source" not in rows[0]
	assert rows[0]["summary_source"] == "last_messages"


def test_merge_summary_fields_still_override_friend_list() -> None:
	rows = [{"friendId": 66001, "lastMsg": "old", "lastTS": _LAST_TS, "updateTime": _UPDATE_TIME}]

	merge_last_messages(rows, [{"friendId": 66001, "lastMsg": "new", "status": 2}])

	assert rows[0]["last_msg"] == "new"
	assert rows[0]["msg_status"] == "已读"


# ── #3235：招聘者聊天历史的容器口径必须与 hr chatmsg 一致 ──────────


def _invoke_cli(tmp_path: Path, payload: dict[str, Any]) -> dict[str, Any]:
	platform = MagicMock()
	platform.__enter__.return_value = platform
	platform.is_success.return_value = True
	platform.unwrap_data.side_effect = lambda response: response["zpData"]
	platform.chat_history.return_value = {"zpData": payload}
	with patch("boss_agent_cli.commands.recruiter.chat.AuthManager"), patch(
		"boss_agent_cli.commands.recruiter.chat.get_recruiter_platform_instance",
		return_value=platform,
	):
		result = CliRunner().invoke(cli, ["--json", "--data-dir", str(tmp_path), "hr", "chatmsg", "10001"])
	assert result.exit_code == 0, result.output
	parsed = json.loads(result.stdout)
	assert parsed["ok"] is True
	return parsed


class _RecruiterPlatform:
	def __init__(self, payload: dict[str, Any]) -> None:
		self.payload = payload

	def __enter__(self) -> "_RecruiterPlatform":
		return self

	def __exit__(self, *args: object) -> None:
		return None

	def chat_history(self, friend_id: int, *, count: int = 20, max_msg_id: int | None = None) -> dict[str, Any]:
		return {"code": 0, "zpData": self.payload}

	@staticmethod
	def is_success(response: dict[str, Any]) -> bool:
		return response.get("code") == 0

	@staticmethod
	def unwrap_data(response: dict[str, Any]) -> Any:
		return response.get("zpData")


def _wizard_history(tmp_path: Path, payload: dict[str, Any]) -> Any:
	platform = _RecruiterPlatform(payload)
	context = ActionContext(
		data_dir=tmp_path,
		platform="zhipin",
		role="recruiter",
		logger=Logger(),
		recruiter_factory=lambda name, auth, delay, cdp_url, browser_source=None: platform,
	)
	return DEFAULT_ACTIONS["recruiter_chat_history"](context, {"friend_id": 10001}, {})


def test_empty_first_container_matches_between_cli_and_wizard(tmp_path: Path) -> None:
	payload = {"messageList": [], "messages": [dict(_MESSAGE)], "hasMore": False}

	parsed = _invoke_cli(tmp_path, payload)
	result = _wizard_history(tmp_path, payload)

	assert parsed["pagination"]["total"] == 0
	assert result.data["total"] == 0
	assert result.data["items"] == []


def test_recruiter_only_container_is_visible_to_wizard(tmp_path: Path) -> None:
	payload = {"msgList": [dict(_MESSAGE)], "hasMore": False}

	result = _wizard_history(tmp_path, payload)

	assert result.data["total"] == 1
	assert result.data["items"] == [dict(_MESSAGE)]
