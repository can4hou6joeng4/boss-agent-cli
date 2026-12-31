"""search --exclude-company 本地排除公司过滤。

全部离线：平台响应走测试替身，缓存使用临时数据目录。覆盖解析 helper、
过滤 helper、CLI 集成（分页总数、快照、下一页命令转义、缓存一致性）、
显式空值拒绝与 MCP schema / argv 映射。
"""

from __future__ import annotations

import io
import json
import shlex
from typing import Any
from unittest.mock import MagicMock

import pytest
from click.testing import CliRunner
from rich.console import Console

from boss_agent_cli.main import cli
from boss_agent_cli.mcp_args import _build_args
from boss_agent_cli.schema.data import SCHEMA_DATA
from boss_agent_cli.schema.tool_catalog import build_tool_catalog
from boss_agent_cli.search_filters import filter_jobs_by_company, parse_company_filters


class _NoWaitBudget:
	def __init__(self, *args: Any, **kwargs: Any) -> None:
		pass

	def wait(self, *args: Any, **kwargs: Any) -> None:
		return None


class _FakePlatform:
	name = "zhipin"

	def __init__(self, jobs: list[dict[str, Any]]) -> None:
		self.jobs = jobs
		self.calls: list[tuple[str, dict[str, Any]]] = []

	def __enter__(self) -> _FakePlatform:
		return self

	def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> bool:
		return False

	def search_jobs(self, query: str, **filters: Any) -> dict[str, Any]:
		self.calls.append((query, dict(filters)))
		return {
			"code": 0,
			"zpData": {
				"page": 1,
				"hasMore": True,
				"jobList": list(self.jobs),
			},
		}

	def is_success(self, response: dict[str, Any]) -> bool:
		return response.get("code") == 0

	def unwrap_data(self, response: dict[str, Any]) -> dict[str, Any]:
		data = response.get("zpData")
		return data if isinstance(data, dict) else {}

	def parse_error(self, response: dict[str, Any]) -> tuple[str, str]:
		return ("UNKNOWN", "")

	def job_card(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
		raise AssertionError("--exclude-company 不应触发详情请求")


def _raw_job(job_id: str, company: str) -> dict[str, Any]:
	return {
		"encryptJobId": f"job_{job_id}",
		"jobName": f"Golang 开发 {job_id}",
		"brandName": company,
		"salaryDesc": "20-30K",
		"cityName": "北京",
		"areaDistrict": "海淀区",
		"jobExperience": "3-5年",
		"jobDegree": "本科",
		"skills": ["Go"],
		"welfareList": ["五险一金"],
		"brandIndustry": "互联网",
		"brandScaleName": "100-499人",
		"brandStageName": "A轮",
		"bossName": "HR",
		"bossTitle": "招聘经理",
		"bossOnline": False,
		"securityId": f"sec_{job_id}",
		"lid": f"lid_{job_id}",
	}


def _patch_runtime(
	monkeypatch: pytest.MonkeyPatch,
	platform: _FakePlatform,
	snapshots: list[dict[str, Any]],
) -> None:
	def fake_save_index(data_dir: Any, items: list[dict[str, Any]], **kwargs: Any) -> dict[str, Any]:
		snapshots.append({"data_dir": data_dir, "items": list(items), **kwargs})
		return {
			"source": kwargs.get("source"),
			"page": kwargs.get("page"),
			"count": len(items),
			"saved_at": "2026-11-15T00:00:00+00:00",
		}

	monkeypatch.setattr("boss_agent_cli.commands.search.AuthManager", MagicMock())
	monkeypatch.setattr(
		"boss_agent_cli.commands.search.get_platform_instance",
		lambda *args, **kwargs: platform,
	)
	monkeypatch.setattr("boss_agent_cli.commands.search.CrawlBudget", _NoWaitBudget)
	monkeypatch.setattr("boss_agent_cli.commands.search.try_save_index", fake_save_index)


def _invoke(
	tmp_path: Any,
	args: list[str],
	platform: _FakePlatform,
	monkeypatch: pytest.MonkeyPatch,
	snapshots: list[dict[str, Any]],
) -> dict[str, Any]:
	_patch_runtime(monkeypatch, platform, snapshots)
	result = CliRunner().invoke(
		cli,
		["--data-dir", str(tmp_path), "--json", "search", *args],
	)
	assert result.exit_code == 0, result.output
	return json.loads(result.stdout)


def _companies(payload: dict[str, Any]) -> list[str]:
	return [item["company"] for item in payload["data"]]


def _next_page_command(payload: dict[str, Any]) -> str:
	actions = [
		action
		for action in payload["hints"]["next_actions"]
		if isinstance(action, str) and "search" in action and "--page" in action
	]
	assert len(actions) == 1, payload["hints"]
	return actions[0]


def test_parse_company_filters_splits_normalizes_and_dedupes() -> None:
	assert parse_company_filters(None) == ()
	assert parse_company_filters(" Acme, acme，腾讯 、 字节 ,, ") == ("Acme", "腾讯", "字节")
	assert parse_company_filters("ACME,acme,Acme") == ("ACME",)
	assert parse_company_filters("腾讯、腾讯科技，腾讯") == ("腾讯", "腾讯科技")


@pytest.mark.parametrize("raw", ["", "   ", ",,，、 ，", "、"])
def test_parse_company_filters_rejects_blank(raw: str) -> None:
	with pytest.raises(ValueError, match="排除公司名不能为空"):
		parse_company_filters(raw)


def test_parse_company_filters_rejects_non_string() -> None:
	with pytest.raises(ValueError, match="必须是字符串"):
		parse_company_filters(123)  # type: ignore[arg-type]


def test_filter_jobs_by_company_casefold_substring_and_company_only() -> None:
	items = [
		{"job_id": "1", "title": "Go 开发", "company": "Acme 科技"},
		{"job_id": "2", "title": "Acme 招聘", "company": "美团"},
		{"job_id": "3", "title": "Go 开发", "company": "ByteDance"},
		{"job_id": "4", "title": "Go 开发", "company": "Straße GmbH"},
		{"job_id": "5", "title": "Go 开发", "company": "腾讯科技"},
	]
	filtered = filter_jobs_by_company(items, ["acme", "腾讯", "STRASSE"])
	assert [item["job_id"] for item in filtered] == ["2", "3"]

	assert filter_jobs_by_company(items, []) == items


def test_filter_jobs_by_company_handles_missing_or_invalid_company() -> None:
	items = [
		{"job_id": "1", "title": "Go 开发"},
		{"job_id": "2", "title": "Go 开发", "company": None},
		{"job_id": "3", "title": "Go 开发", "company": 123},
		{"job_id": "4", "company": "Acme"},
	]
	assert [item["job_id"] for item in filter_jobs_by_company(items, ["acme"])] == ["1", "2", "3"]
	assert filter_jobs_by_company([], ["acme"]) == []


def test_filter_jobs_by_company_returns_empty_when_all_excluded() -> None:
	items = [{"job_id": "1", "company": "Acme"}, {"job_id": "2", "company": "ACME 2"}]
	assert filter_jobs_by_company(items, ["acme"]) == []


def test_cli_exclude_company_filters_data_total_snapshot_and_next_page(
	tmp_path: Any,
	monkeypatch: pytest.MonkeyPatch,
) -> None:
	platform = _FakePlatform([
		_raw_job("1", "Acme 科技"),
		_raw_job("2", "腾讯科技"),
		_raw_job("3", "字节跳动"),
	])
	snapshots: list[dict[str, Any]] = []
	raw_exclude = "Acme 科技, 腾讯科技"

	payload = _invoke(
		tmp_path,
		["golang", "--exclude-company", raw_exclude],
		platform,
		monkeypatch,
		snapshots,
	)

	assert _companies(payload) == ["字节跳动"]
	assert payload["pagination"]["total"] == 1
	assert payload["pagination"]["total_kind"] == "returned_page_count"
	assert len(platform.calls) == 1
	_, platform_filters = platform.calls[0]
	assert "exclude_company" not in platform_filters
	assert "--exclude-company" not in platform_filters

	assert len(snapshots) == 1
	assert [item["company"] for item in snapshots[0]["items"]] == ["字节跳动"]
	assert snapshots[0]["source"] == "search:golang"
	assert snapshots[0]["page"] == 1

	next_command = _next_page_command(payload)
	tokens = shlex.split(next_command)
	flag_index = tokens.index("--exclude-company")
	assert tokens[flag_index + 1] == raw_exclude
	assert tokens[tokens.index("--page") + 1] == "2"


def test_cli_without_exclude_company_keeps_all_items(
	tmp_path: Any,
	monkeypatch: pytest.MonkeyPatch,
) -> None:
	platform = _FakePlatform([
		_raw_job("1", "Acme 科技"),
		_raw_job("2", "腾讯科技"),
		_raw_job("3", "字节跳动"),
	])
	snapshots: list[dict[str, Any]] = []

	payload = _invoke(tmp_path, ["golang"], platform, monkeypatch, snapshots)

	assert _companies(payload) == ["Acme 科技", "腾讯科技", "字节跳动"]
	assert payload["pagination"]["total"] == 3
	assert len(snapshots[0]["items"]) == 3
	assert "--exclude-company" not in _next_page_command(payload)


def test_cli_filtered_search_bypasses_cached_unfiltered_results(
	tmp_path: Any,
	monkeypatch: pytest.MonkeyPatch,
) -> None:
	platform = _FakePlatform([
		_raw_job("1", "Acme 科技"),
		_raw_job("2", "腾讯科技"),
		_raw_job("3", "字节跳动"),
	])
	snapshots: list[dict[str, Any]] = []

	unfiltered_first = _invoke(tmp_path, ["golang"], platform, monkeypatch, snapshots)
	assert _companies(unfiltered_first) == ["Acme 科技", "腾讯科技", "字节跳动"]
	assert unfiltered_first["pagination"]["total"] == 3
	assert len(platform.calls) == 1

	filtered = _invoke(
		tmp_path,
		["golang", "--exclude-company", "acme"],
		platform,
		monkeypatch,
		snapshots,
	)
	assert _companies(filtered) == ["腾讯科技", "字节跳动"]
	assert filtered["pagination"]["total"] == 2
	assert len(platform.calls) == 2
	assert [item["company"] for item in snapshots[-1]["items"]] == ["腾讯科技", "字节跳动"]

	# 带过滤的调用仍按原有缓存键写入完整结果；随后无过滤调用命中缓存，
	# 不会调用平台，且 total 按完整数据重算。
	unfiltered_cached = _invoke(tmp_path, ["golang"], platform, monkeypatch, snapshots)
	assert _companies(unfiltered_cached) == ["Acme 科技", "腾讯科技", "字节跳动"]
	assert unfiltered_cached["pagination"]["total"] == 3
	assert len(platform.calls) == 2
	assert [item["company"] for item in snapshots[-1]["items"]] == ["Acme 科技", "腾讯科技", "字节跳动"]


@pytest.mark.parametrize("raw", ["", "   ", ",,，、"])
def test_cli_rejects_explicit_blank_exclude_company(
	raw: str,
	tmp_path: Any,
	monkeypatch: pytest.MonkeyPatch,
) -> None:
	platform = _FakePlatform([_raw_job("1", "Acme 科技")])
	snapshots: list[dict[str, Any]] = []
	_patch_runtime(monkeypatch, platform, snapshots)

	result = CliRunner().invoke(
		cli,
		["--data-dir", str(tmp_path), "--json", "search", "golang", "--exclude-company", raw],
	)

	assert result.exit_code == 1, result.output
	payload = json.loads(result.stdout)
	assert payload["ok"] is False
	assert payload["error"]["code"] == "INVALID_PARAM"
	assert platform.calls == []


def test_cli_tty_renders_only_filtered_rows(
	tmp_path: Any,
	monkeypatch: pytest.MonkeyPatch,
) -> None:
	platform = _FakePlatform([
		_raw_job("1", "Acme 科技"),
		_raw_job("2", "腾讯科技"),
		_raw_job("3", "字节跳动"),
	])
	snapshots: list[dict[str, Any]] = []
	_patch_runtime(monkeypatch, platform, snapshots)
	monkeypatch.setattr("boss_agent_cli.display.is_json_mode", lambda ctx: False)
	monkeypatch.setattr("boss_agent_cli.commands.search.is_json_mode", lambda ctx: False)
	stream = io.StringIO()
	console = Console(file=stream, force_terminal=False, width=120)
	monkeypatch.setattr("boss_agent_cli.display.console", console)

	result = CliRunner().invoke(
		cli,
		["--data-dir", str(tmp_path), "search", "golang", "--exclude-company", "Acme 科技"],
	)

	assert result.exit_code == 0, result.output
	rendered = stream.getvalue()
	assert "search: golang (2 results)" in rendered
	assert "Golang 开发 1" not in rendered
	assert "Golang 开发 2" in rendered
	assert "Golang 开发 3" in rendered
	assert "腾讯科技" in rendered
	assert "字节跳动" in rendered


def test_exclude_company_schema_and_mcp_mapping_are_synced() -> None:
	options = SCHEMA_DATA["commands"]["search"]["options"]
	assert "--exclude-company" in options
	assert options["--exclude-company"]["type"] == "string"

	catalog_tool = next(tool for tool in build_tool_catalog(SCHEMA_DATA) if tool.name == "boss_search")
	properties = catalog_tool.input_schema["properties"]
	assert properties["exclude_company"]["type"] == "string"
	assert "排除" in properties["exclude_company"]["description"]

	assert _build_args(
		"boss_search",
		{"query": "golang", "exclude_company": "Acme,腾讯"},
	) == ["search", "golang", "--exclude-company", "Acme,腾讯"]
	assert _build_args("boss_search", {"query": "golang"}) == ["search", "golang"]
	assert _build_args(
		"boss_search",
		{"query": "golang", "exclude_company": ""},
	) == ["search", "golang", "--exclude-company", ""]
