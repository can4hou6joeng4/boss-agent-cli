"""Issue #3381 / #3382 / #3386：本地输出与本地写工具的中断语义、恢复文案。"""

from __future__ import annotations

import pytest

from boss_agent_cli import mcp_server
from boss_agent_cli.mcp_args import _build_args
from boss_agent_cli.mcp_server import _interrupted_failure, _tool_may_write


@pytest.mark.parametrize(
	("tool_name", "arguments"),
	[
		("boss_chat", {"format": "md"}),
		("boss_chat", {"format": "md", "output_file": "/tmp/boss-chat.md"}),
		("boss_chat", {"output_file": "/tmp/boss-chat.md"}),
		("boss_export", {"query": "python", "output_file": "/tmp/boss-export.csv"}),
		("boss_digest", {"output": "/tmp/boss-digest.md"}),
		("boss_stats", {"output_file": "/tmp/boss-stats.html"}),
	],
)
def test_tools_with_local_outputs_are_not_replay_safe(tool_name, arguments):
	assert _tool_may_write(tool_name, arguments) is True


@pytest.mark.parametrize(
	("tool_name", "arguments"),
	[
		("boss_chat", {}),
		("boss_chat", {"format": ""}),
		("boss_export", {"query": "python"}),
		("boss_digest", {}),
		("boss_stats", {}),
		("boss_search", {"query": "python"}),
	],
)
def test_read_only_tools_without_local_outputs_stay_replay_safe(tool_name, arguments):
	assert _tool_may_write(tool_name, arguments) is False


def test_interrupted_chat_export_reports_local_file_uncertainty():
	may_write = _tool_may_write("boss_chat", {"format": "md", "output_file": "/tmp/x.md"})
	envelope = _interrupted_failure(
		("chat", "--export", "md", "--output", "/tmp/x.md"), "WORKFLOW_TIMEOUT", b"", may_write=may_write
	)

	error = envelope["error"]
	assert error["details"]["outcome_unknown"] is True
	assert error["details"]["replay_safe"] is False
	assert "输出文件" in error["recovery_action"]
	assert "平台实际结果" not in error["recovery_action"]


def test_interrupted_chat_export_without_output_path_uses_local_text():
	# 不带 -o 的 --export 也会写默认导出目录，恢复文案不能指向平台现场。
	envelope = _interrupted_failure(("chat", "--export", "md"), "WORKFLOW_TIMEOUT", b"", may_write=True)

	assert "输出文件" in envelope["error"]["recovery_action"]


@pytest.mark.parametrize(
	("args", "expected_hint"),
	[
		(("shortlist", "add", "s1", "j1"), "boss_shortlist_list"),
		(("shortlist", "annotate", "s1", "j1", "--note", "n"), "boss_shortlist_list"),
		(("shortlist", "remove", "s1", "j1"), "boss_shortlist_list"),
		(("preset", "add", "p", "q"), "boss_preset_list"),
		(("preset", "remove", "p"), "boss_preset_list"),
		(("watch", "add", "w", "q"), "boss_watch_list"),
		(("watch", "remove", "w"), "boss_watch_list"),
		(("watch", "run", "daily"), "boss_stats"),
		(("watch", "run", "--all"), "boss_stats"),
		(("clean", "--days", "30"), "boss clean --dry-run"),
		(("crawl", "shortlist", "run-1", "--all"), "boss_shortlist_list"),
		(("hr", "download-resume", "f1", "--message-id", "m1", "--output", "resume.pdf"), "输出目录"),
		(("agent", "stop", "--reason", "manual-stop"), "boss_agent_stats"),
		(("agent", "review", "approve", "rid"), "boss_agent_review"),
		(("agent", "review", "reject", "rid", "--reason", "human-rejected"), "boss_agent_review"),
	],
)
def test_local_write_tools_use_local_recovery_text(args, expected_hint):
	envelope = _interrupted_failure(args, "WORKFLOW_TIMEOUT", b"", may_write=True)

	action = envelope["error"]["recovery_action"]
	assert expected_hint in action
	assert "不产生平台写入" in action
	assert "平台实际结果" not in action
	assert "checkpoint" not in action


def test_platform_write_tools_keep_platform_recovery_text():
	envelope = _interrupted_failure(("greet", "s1", "j1"), "WORKFLOW_TIMEOUT", b"", may_write=True)

	assert "平台实际结果" in envelope["error"]["recovery_action"]


def test_agent_stop_interrupt_does_not_claim_latch_was_written():
	envelope = _interrupted_failure(
		("agent", "stop", "--reason", "manual-stop"), "WORKFLOW_TIMEOUT", b"", may_write=True
	)

	error = envelope["error"]
	assert error["details"]["outcome_unknown"] is True
	assert error["details"]["replay_safe"] is False
	assert "停止请求已写入本机" not in error["recovery_action"]
	assert "可能已写入" in error["recovery_action"]
	assert "也可能尚未写入" in error["recovery_action"]
	assert "boss_agent_stats" in error["recovery_action"]
	assert "不产生平台写入" in error["recovery_action"]
	assert "平台实际结果" not in error["recovery_action"]
	assert "checkpoint" not in error["recovery_action"]


def test_bad_cli_output_uses_local_recovery_for_clean_and_watch_run():
	for argv, expected_hint in (
		(("clean", "--days", "30"), "boss clean --dry-run"),
		(("watch", "run", "daily"), "boss_stats"),
		(("agent", "stop", "--reason", "manual-stop"), "boss_agent_stats"),
	):
		result = mcp_server._parse_cli_output(argv, "not a JSON envelope\n", "", returncode=0)

		action = result["error"]["recovery_action"]
		assert result["error"]["details"]["outcome_unknown"] is True
		assert result["error"]["details"]["replay_safe"] is False
		assert expected_hint in action
		assert "不产生平台写入" in action
		assert "平台实际结果" not in action
		assert "checkpoint" not in action


@pytest.mark.parametrize(
	("tool_name", "arguments", "expected"),
	[
		("boss_chat", {"days": None, "page": None}, ["chat"]),
		("boss_chatmsg", {"security_id": "s1", "friend_uid": None, "page": None, "count": None}, ["chatmsg", "s1"]),
		("boss_export", {"query": "q", "count": None}, ["export", "q"]),
		("boss_search", {"query": "q", "page": None}, ["search", "q"]),
		("boss_recommend", {"page": None}, ["recommend"]),
		("boss_follow_up", {"days_stale": None}, ["follow-up"]),
		("boss_hr_last_messages", {"friend_ids": ["f1"], "page": None, "limit": None}, ["hr", "last-messages", "--friend-id", "f1"]),
	],
)
def test_build_args_treats_explicit_null_as_omitted(tool_name, arguments, expected):
	assert _build_args(tool_name, arguments) == expected


def test_build_args_null_value_is_treated_as_missing():
	# config set 的 value 为 null 时按缺参上报，不能把 "None" 当成要写入的值。
	with pytest.raises(KeyError):
		_build_args("boss_config", {"action": "set", "key": "k", "value": None})


def test_null_arguments_do_not_change_call_tool_write_classification():
	assert mcp_server._tool_may_write("boss_export", {"query": "q", "output_file": None}) is False
