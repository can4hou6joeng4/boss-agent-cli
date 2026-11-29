"""Issue #3255 / #3256：最近消息归属与无游标分页指引。"""

import json
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

from click.testing import CliRunner

from boss_agent_cli.main import cli
from boss_agent_cli.services.recruiter_last_messages import friend_id_for, message_items


def _invoke_chatmsg(tmp_path: Path, payload: dict[str, Any]) -> dict[str, Any]:
	platform = MagicMock()
	platform.__enter__.return_value = platform
	platform.__exit__.return_value = None
	platform.is_success.return_value = True
	platform.unwrap_data.return_value = payload
	platform.chat_history.return_value = {"code": 200, "data": payload}
	with (
		patch("boss_agent_cli.commands.recruiter.chat.AuthManager"),
		patch("boss_agent_cli.commands.recruiter.chat.get_recruiter_platform_instance", return_value=platform),
	):
		result = CliRunner().invoke(
			cli, ["--json", "--role", "recruiter", "--data-dir", str(tmp_path), "hr", "chatmsg", "7"]
		)
	assert result.exit_code == 0, result.output
	return json.loads(result.stdout)


def test_mapping_key_wins_over_null_friend_id() -> None:
	items = message_items({"7": {"friendId": None, "lastMsg": "hi"}})

	assert items == [{"friendId": 7, "lastMsg": "hi"}]


def test_known_ids_win_over_unverified_top_level_uid() -> None:
	item = {"uid": 999, "from": {"uid": 7}, "lastMsg": "hi"}

	assert friend_id_for(item, {7}) == 7
	assert friend_id_for(item) == 999


def test_known_top_level_friend_id_still_works() -> None:
	assert friend_id_for({"friendId": 7, "uid": 999}, {7}) == 7


def test_has_more_without_cursor_gives_operator_action(tmp_path: Path) -> None:
	payload = {"hasMore": True, "messages": [{"mid": None, "content": "hi"}]}

	result = _invoke_chatmsg(tmp_path, payload)

	assert result["pagination"]["has_more"] is True
	assert result["pagination"]["next_max_msg_id"] is None
	assert result["hints"]["operator_actions"]
	assert all("--max-msg-id" not in action for action in result["hints"]["next_actions"])


def test_has_more_with_cursor_keeps_next_page_command(tmp_path: Path) -> None:
	payload = {"hasMore": True, "messages": [{"mid": 42, "content": "hi"}]}

	result = _invoke_chatmsg(tmp_path, payload)

	assert result["pagination"]["next_max_msg_id"] == 42
	assert any("--max-msg-id 42" in action for action in result["hints"]["next_actions"])
