"""batch-greet 自定义招呼语与投递前本地筛选（--message / --exclude-keyword / --skip-direct-post）。

全部离线：平台、登录态与缓存都走 mock 或临时目录。覆盖 CLI 透传、dry-run 重跑
转义、显式空值 / 不可编码字符拒绝、大小写不敏感排除、ATS 直投严格布尔判断，以及
schema / MCP 映射同步。
"""

from __future__ import annotations

import json
import shlex
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from click.testing import CliRunner

from boss_agent_cli.cache.store import CacheStore
from boss_agent_cli.main import cli
from boss_agent_cli.mcp_args import _build_args
from boss_agent_cli.schema.data import SCHEMA_DATA
from boss_agent_cli.schema.formats import format_openai_tools
from boss_agent_cli.schema.tool_catalog import build_tool_catalog
from boss_agent_cli.search_filters import parse_exclude_keywords


def _job(job_id: str, title: str = "Go 开发", **overrides: Any) -> dict[str, Any]:
	job: dict[str, Any] = {
		"encryptJobId": job_id,
		"securityId": f"sec_{job_id}",
		"jobName": title,
		"brandName": "演示公司",
		"salaryDesc": "20K-30K",
		"cityName": "北京",
		"jobExperience": "3-5年",
		"jobDegree": "本科",
	}
	job.update(overrides)
	return job


def _platform(jobs: list[dict[str, Any]]) -> MagicMock:
	platform = MagicMock()
	platform.__enter__ = lambda self: self
	platform.__exit__ = lambda self, *args: None
	platform.name = "zhipin"
	platform.is_success.return_value = True
	platform.unwrap_data.side_effect = lambda payload: payload.get("zpData", payload)
	platform.search_jobs.return_value = {"code": 0, "zpData": {"jobList": jobs}}
	platform.greet.return_value = {"code": 0, "zpData": {}}
	return platform


def _invoke(tmp_path: Any, platform: MagicMock, *args: str) -> tuple[Any, dict[str, Any]]:
	with (
		patch("boss_agent_cli.commands.greet.AuthManager"),
		patch("boss_agent_cli.commands.greet.get_platform_instance") as factory,
		patch("boss_agent_cli.commands.greet.time.sleep"),
	):
		factory.return_value.__enter__ = lambda self: platform
		factory.return_value.__exit__ = lambda self, *args: None
		result = CliRunner().invoke(cli, ["--json", "--data-dir", str(tmp_path), *args])
	return result, json.loads(result.output)


def test_message_is_passed_through_to_platform_greet(tmp_path: Any) -> None:
	platform = _platform([_job("j1")])
	_, payload = _invoke(
		tmp_path, platform, "batch-greet", "Go", "--count", "1", "--message", "您好，我对该岗位很感兴趣"
	)

	assert payload["ok"] is True, payload["error"]
	platform.greet.assert_called_once_with("sec_j1", "j1", "您好，我对该岗位很感兴趣")
	assert payload["data"]["skipped"] == []
	assert payload["data"]["skipped_count"] == 0


def test_dry_run_rerun_preserves_escaped_message_and_filters(tmp_path: Any) -> None:
	message = "您好 '世界' $HOME; 期待沟通"
	platform = _platform([_job("j1")])
	result, payload = _invoke(
		tmp_path,
		platform,
		"batch-greet",
		"Go",
		"--count",
		"1",
		"--message",
		message,
		"--exclude-keyword",
		"外包,驻场",
		"--skip-direct-post",
		"--dry-run",
	)
	assert result.exit_code == 0, result.output
	assert payload["ok"] is True
	hint = payload["hints"]["next_actions"][0]
	parts = shlex.split(hint)
	assert "--dry-run" not in parts
	assert parts[parts.index("--message") + 1] == message
	assert parts[parts.index("--exclude-keyword") + 1] == "外包,驻场"
	assert "--skip-direct-post" in parts

	# 照提示重放时自定义消息原样透传，不会被 shell 引用改写。
	replay = _platform([_job("j1")])
	replayed, replay_payload = _invoke(tmp_path, replay, *parts[1:])
	assert replayed.exit_code == 0, replayed.output
	assert replay_payload["ok"] is True
	replay.greet.assert_called_once_with("sec_j1", "j1", message)


@pytest.mark.parametrize("message", ["", "   "])
def test_blank_message_is_rejected_before_platform(tmp_path: Any, message: str) -> None:
	with patch("boss_agent_cli.commands.greet.get_platform_instance") as platform:
		result = CliRunner().invoke(
			cli,
			["--json", "--data-dir", str(tmp_path), "batch-greet", "Go", "--message", message],
		)
	assert result.exit_code == 1, result.output
	payload = json.loads(result.output)
	assert payload["error"]["code"] == "INVALID_PARAM"
	assert payload["error"]["message"] == "--message 不能只有空白字符"
	platform.assert_not_called()


@pytest.mark.parametrize("value", ["", "   ", ","])
def test_blank_or_separator_only_exclude_keyword_is_rejected_before_platform(tmp_path: Any, value: str) -> None:
	with patch("boss_agent_cli.commands.greet.get_platform_instance") as platform:
		result = CliRunner().invoke(
			cli,
			["--json", "--data-dir", str(tmp_path), "batch-greet", "Go", "--exclude-keyword", value],
		)
	assert result.exit_code == 1, result.output
	payload = json.loads(result.output)
	assert payload["error"]["code"] == "INVALID_PARAM"
	if value == ",":
		assert "排除关键词" in payload["error"]["message"]
	else:
		assert "--exclude-keyword" in payload["error"]["message"]
	platform.assert_not_called()


@pytest.mark.parametrize(
	("flag", "expected_label"),
	[("--message", "--message"), ("--exclude-keyword", "--exclude-keyword")],
)
def test_unencodable_filter_text_is_rejected_before_platform(tmp_path: Any, flag: str, expected_label: str) -> None:
	with patch("boss_agent_cli.commands.greet.get_platform_instance") as platform:
		result = CliRunner().invoke(
			cli,
			["--json", "--data-dir", str(tmp_path), "batch-greet", "Go", flag, "\ud800"],
		)
	assert result.exit_code == 1, result.output
	payload = json.loads(result.output)
	assert payload["error"]["code"] == "INVALID_PARAM"
	assert expected_label in payload["error"]["message"]
	assert "UTF-8" in payload["error"]["message"]
	platform.assert_not_called()


def test_exclude_keyword_is_case_insensitive_and_runs_before_count(tmp_path: Any) -> None:
	assert parse_exclude_keywords("外包, 驻场,外包") == ("外包", "驻场")
	platform = _platform([
		_job("j1", "Python 外包开发"),
		_job("j2", "Senior outsource engineer"),
		_job("j3", "Python 后端"),
	])
	_, payload = _invoke(
		tmp_path,
		platform,
		"batch-greet",
		"Go",
		"--count",
		"1",
		"--exclude-keyword",
		"外包,OUTSOURCE",
		"--dry-run",
	)
	assert payload["ok"] is True
	assert payload["data"]["dry_run"] is True
	# 被排除的两个岗位不会占用 --count 名额：过滤发生在截断之前。
	assert [item["job_id"] for item in payload["data"]["candidates"]] == ["j3"]
	assert payload["data"]["count"] == 1
	assert payload["data"]["skipped_count"] == 2
	reasons = {entry["job_id"]: entry["reason"] for entry in payload["data"]["skipped"]}
	assert "排除关键词: 外包" in reasons["j1"]
	assert "排除关键词: OUTSOURCE" in reasons["j2"]
	platform.greet.assert_not_called()


def test_excluded_jobs_are_counted_as_skipped_and_never_greeted_or_recorded(tmp_path: Any) -> None:
	platform = _platform([
		_job("excluded", "Python 外包开发"),
		_job("wanted", "Python 后端"),
	])
	_, payload = _invoke(
		tmp_path,
		platform,
		"batch-greet",
		"Go",
		"--count",
		"5",
		"--exclude-keyword",
		"外包",
		"--message",
		"你好",
	)
	assert payload["ok"] is True, payload["error"]
	platform.greet.assert_called_once_with("sec_wanted", "wanted", "你好")
	assert payload["data"]["skipped_count"] == 1
	assert payload["data"]["skipped"] == [
		{
			"security_id": "sec_excluded",
			"job_id": "excluded",
			"title": "Python 外包开发",
			"company": "演示公司",
			"reason": "职位标题命中排除关键词: 外包",
		}
	]
	with CacheStore(tmp_path / "cache" / "boss_agent.db") as cache:
		assert cache.is_greeted("sec_excluded") is False
		assert cache.is_greeted("sec_wanted") is True


def test_skip_direct_post_only_skips_strict_boolean_true(tmp_path: Any) -> None:
	platform = _platform([
		_job("direct", "ATS 直投", atsDirectPost=True),
		_job("missing", "缺失字段"),
		_job("false", "布尔 False", atsDirectPost=False),
		_job("string", "字符串 true", atsDirectPost="true"),
		_job("integer", "整数 1", atsDirectPost=1),
	])
	_, payload = _invoke(
		tmp_path, platform, "batch-greet", "Go", "--count", "10", "--skip-direct-post", "--dry-run"
	)
	assert payload["ok"] is True
	assert [item["job_id"] for item in payload["data"]["candidates"]] == [
		"missing",
		"false",
		"string",
		"integer",
	]
	assert payload["data"]["skipped"] == [
		{
			"security_id": "sec_direct",
			"job_id": "direct",
			"title": "ATS 直投",
			"company": "演示公司",
			"reason": "ATS 直投岗位已跳过",
		}
	]
	assert payload["data"]["skipped_count"] == 1
	platform.greet.assert_not_called()

	real_platform = _platform([
		_job("direct", "ATS 直投", atsDirectPost=True),
		_job("missing", "缺失字段"),
		_job("false", "布尔 False", atsDirectPost=False),
		_job("string", "字符串 true", atsDirectPost="true"),
		_job("integer", "整数 1", atsDirectPost=1),
	])
	_, real_payload = _invoke(
		tmp_path,
		real_platform,
		"batch-greet",
		"Go",
		"--count",
		"10",
		"--skip-direct-post",
		"--message",
		"你好",
	)
	assert real_payload["ok"] is True, real_payload["error"]
	assert real_platform.greet.call_count == 4
	assert {call.args[1] for call in real_platform.greet.call_args_list} == {
		"missing",
		"false",
		"string",
		"integer",
	}
	assert real_payload["data"]["skipped_count"] == 1
	with CacheStore(tmp_path / "cache" / "boss_agent.db") as cache:
		assert cache.is_greeted("sec_direct") is False


def test_batch_greet_new_options_are_synced_to_schema_tool_catalog_and_mcp_args() -> None:
	options = SCHEMA_DATA["commands"]["batch-greet"]["options"]
	assert {"--message", "--exclude-keyword", "--skip-direct-post"} <= set(options)
	assert options["--skip-direct-post"]["default"] is False

	catalog_tool = next(tool for tool in build_tool_catalog(SCHEMA_DATA) if tool.name == "boss_batch_greet")
	properties = catalog_tool.input_schema["properties"]
	assert properties["message"]["type"] == "string"
	assert properties["exclude_keyword"]["type"] == "string"
	assert properties["skip_direct_post"] == {
		"type": "boolean",
		"description": "跳过 ATS 直投岗位（仅当 atsDirectPost 为布尔 true 时跳过）",
		"default": False,
	}

	openai_tool = next(
		tool for tool in format_openai_tools(SCHEMA_DATA) if tool["function"]["name"] == "boss_batch_greet"
	)
	assert {"message", "exclude_keyword", "skip_direct_post"} <= set(openai_tool["function"]["parameters"]["properties"])

	assert _build_args(
		"boss_batch_greet",
		{
			"query": "Go",
			"exclude_keyword": "外包,驻场",
			"skip_direct_post": True,
			"message": "你好",
			"limit": 2,
		},
	) == [
		"batch-greet",
		"Go",
		"--message",
		"你好",
		"--exclude-keyword",
		"外包,驻场",
		"--skip-direct-post",
		"--count",
		"2",
	]
	assert _build_args("boss_batch_greet", {"query": "Go", "skip_direct_post": False, "limit": 1}) == [
		"batch-greet",
		"Go",
		"--count",
		"1",
	]
