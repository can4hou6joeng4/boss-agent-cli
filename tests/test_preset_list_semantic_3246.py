"""Issue #3246：预设列表把语义损坏的条目也标记为 corrupt。"""

import json
from pathlib import Path
from typing import Any

from click.testing import CliRunner

from boss_agent_cli.cache.store import CacheStore
from boss_agent_cli.main import cli
from boss_agent_cli.services.saved_searches import split_unusable_saved_searches


def _db(tmp_path: Path) -> Path:
	return tmp_path / "cache" / "boss_agent.db"


def _save(tmp_path: Path, name: str, params: dict[str, Any]) -> None:
	with CacheStore(_db(tmp_path)) as cache:
		cache.save_saved_search(name, params)


def _preset_list(tmp_path: Path) -> dict[str, Any]:
	result = CliRunner().invoke(cli, ["--json", "--data-dir", str(tmp_path), "preset", "list"])
	assert result.exit_code == 0, result.output
	return json.loads(result.stdout)


def test_blank_query_preset_is_corrupt(tmp_path: Path) -> None:
	_save(tmp_path, "bad", {"query": "   ", "city": "北京"})

	payload = _preset_list(tmp_path)

	assert payload["data"] == []
	assert payload["hints"]["corrupt"] == ["bad"]
	assert "search --preset bad" not in " ".join(payload["hints"]["next_actions"])
	assert "preset remove" in " ".join(payload["hints"]["operator_actions"])


def test_unknown_salary_preset_is_corrupt(tmp_path: Path) -> None:
	_save(tmp_path, "bad", {"query": "go", "salary": "天价"})

	payload = _preset_list(tmp_path)

	assert payload["data"] == []
	assert payload["hints"]["corrupt"] == ["bad"]


def test_valid_preset_stays_listed(tmp_path: Path) -> None:
	_save(tmp_path, "good", {"query": "go", "city": "北京"})

	payload = _preset_list(tmp_path)

	assert [item["name"] for item in payload["data"]] == ["good"]
	assert "corrupt" not in payload["hints"]


def test_legacy_welfare_array_is_migrated_before_validation(tmp_path: Path) -> None:
	_save(tmp_path, "legacy", {"query": "go", "welfare": ["五险", "对齐"]})

	payload = _preset_list(tmp_path)

	assert [item["name"] for item in payload["data"]] == ["legacy"]
	assert payload["data"][0]["params"]["welfare"] == "五险,对齐"
	assert "corrupt" not in payload["hints"]


def test_semantic_split_keeps_valid_rows_and_reports_bad_names(tmp_path: Path) -> None:
	_save(tmp_path, "bad", {"query": ""})
	_save(tmp_path, "good", {"query": "go"})

	with CacheStore(_db(tmp_path)) as cache:
		items, _ = cache.list_saved_searches_with_corrupt()
	usable, corrupt = split_unusable_saved_searches(items)

	assert [item["name"] for item in usable] == ["good"]
	assert corrupt == ["bad"]
