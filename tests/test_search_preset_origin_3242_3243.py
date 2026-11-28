"""Issue #3242 / #3243：显式页码优先于链接，预设失效指引按字段来源。"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

from click.testing import CliRunner

from boss_agent_cli.cache.store import CacheStore
from boss_agent_cli.main import cli

_URL_PAGE3 = "https://www.zhipin.com/web/geek/jobs?query=go&page=3"


def _job() -> dict[str, Any]:
	return {"job_id": "j1", "title": "Go 开发", "company": "TestCo", "salary": "20K", "city": "北京", "security_id": "sec_001", "greeted": False}


def _invoke(tmp_path: Path, args: list[str]) -> tuple[dict[str, Any], dict[str, Any]]:
	captured: dict[str, Any] = {}

	def fake_search(platform: Any, cache: Any, logger: Any, inputs: dict[str, Any], **kwargs: Any) -> Any:
		captured.update(inputs)
		return SimpleNamespace(
			items=[_job()], has_more=True, has_more_reported=True,
			last_page=inputs.get("page", 1), last_page_reported=None, total=1,
			stats=SimpleNamespace(pages_scanned=1, jobs_seen=1, jobs_prefiltered=0, detail_checks=0),
		)

	with (
		patch("boss_agent_cli.commands.search.AuthManager"),
		patch("boss_agent_cli.commands.search.get_platform_instance"),
		patch("boss_agent_cli.commands.search.CacheStore") as cache_cls,
		patch("boss_agent_cli.commands.search.execute_candidate_search", side_effect=fake_search),
		patch("boss_agent_cli.commands.search.try_save_index", return_value=None),
	):
		cache = cache_cls.return_value
		cache.__enter__ = lambda _self: cache
		cache.__exit__ = lambda _self, *_args: None
		cache.get_search.return_value = None
		cache.is_greeted.return_value = False
		result = CliRunner().invoke(cli, ["--json", "--data-dir", str(tmp_path), *args])

	assert result.exit_code == 0, result.output
	return json.loads(result.stdout), captured


def test_explicit_page_one_overrides_url_page(tmp_path: Path) -> None:
	payload, captured = _invoke(tmp_path, ["search", "--url", _URL_PAGE3, "--page", "1"])

	assert captured["page"] == 1
	assert payload["pagination"]["page"] == 1
	assert any("--page 2" in action for action in payload["hints"]["next_actions"])


def test_url_page_still_applies_without_explicit_page(tmp_path: Path) -> None:
	payload, captured = _invoke(tmp_path, ["search", "--url", _URL_PAGE3])

	assert captured["page"] == 3
	assert payload["pagination"]["page"] == 3


def test_explicit_page_two_overrides_url_page(tmp_path: Path) -> None:
	_payload, captured = _invoke(tmp_path, ["search", "--url", _URL_PAGE3, "--page", "2"])

	assert captured["page"] == 2


def _save_preset(tmp_path: Path, name: str, params: dict[str, Any]) -> None:
	with CacheStore(tmp_path / "cache" / "boss_agent.db") as cache:
		cache.save_saved_search(name, params)


def _invoke_failing(tmp_path: Path, args: list[str]) -> dict[str, Any]:
	with patch("boss_agent_cli.commands.search.AuthManager"):
		result = CliRunner().invoke(cli, ["--json", "--data-dir", str(tmp_path), *args])
	assert result.exit_code == 1, result.output
	return json.loads(result.stdout)


def test_cli_bad_active_does_not_blame_clean_preset(tmp_path: Path) -> None:
	_save_preset(tmp_path, "p", {"query": "go"})

	payload = _invoke_failing(tmp_path, ["search", "--preset", "p", "--active", "bogus"])

	assert payload["error"]["code"] == "INVALID_PARAM"
	assert "未知活跃度" in payload["error"]["message"]
	assert "来自 preset" not in payload["error"]["message"]


def test_bad_preset_salary_keeps_hint_with_explicit_city(tmp_path: Path) -> None:
	_save_preset(tmp_path, "p", {"query": "go", "salary": "天价"})

	payload = _invoke_failing(tmp_path, ["search", "--preset", "p", "--city", "北京"])

	assert "未知薪资范围" in payload["error"]["message"]
	assert "来自 preset 'p'" in payload["error"]["message"]
	assert "preset remove" in payload["error"]["message"]


def test_explicit_salary_overrides_bad_preset_salary(tmp_path: Path) -> None:
	_save_preset(tmp_path, "p", {"query": "go", "salary": "一百块"})

	payload = _invoke_failing(tmp_path, ["search", "--preset", "p", "--salary", "天价"])

	assert "未知薪资范围: 天价" in payload["error"]["message"]
	assert "来自 preset" not in payload["error"]["message"]
