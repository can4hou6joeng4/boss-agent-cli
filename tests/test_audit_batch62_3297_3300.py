"""Issue #3297–#3300：clean 部分完成、候选池 BLOB 标识与本地提示。"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

from click.testing import CliRunner

from boss_agent_cli.api.cdp_risk_lock import read_lock, write_lock
from boss_agent_cli.cache.store import CacheStore
from boss_agent_cli.main import cli


def _invoke(data_dir: Path, *args: str) -> Any:
	return CliRunner().invoke(cli, ["--json", "--data-dir", str(data_dir), *args])


def test_clean_risk_lock_with_privacy_keeps_lock_result_on_broken_cache(tmp_path: Path) -> None:
	data_dir = tmp_path / "data"
	(data_dir / "cache").mkdir(parents=True)
	write_lock(data_dir, "a" * 64)
	(data_dir / "cache" / "boss_agent.db").write_bytes(b"this is not a sqlite database")

	result = _invoke(data_dir, "clean", "--risk-lock", "--privacy")

	assert result.exit_code == 1
	payload = json.loads(result.stdout)
	assert payload["error"]["code"] == "CACHE_DATABASE_INVALID"
	assert payload["data"] is not None
	assert any(
		item["target"] == "CDP 风控锁" and item["cleaned"] == 1 for item in payload["data"]["results"]
	)
	assert payload["data"]["risk_lock"]["local_lock_removed"] is True
	assert read_lock(data_dir) is None


def test_shortlist_remove_matches_blob_security_id(tmp_path: Path) -> None:
	data_dir = tmp_path / "data"
	assert _invoke(data_dir, "shortlist", "add", "sec_blob", "job_blob", "--title", "Go 开发").exit_code == 0
	db_path = data_dir / "cache" / "boss_agent.db"
	with sqlite3.connect(str(db_path)) as conn:
		conn.execute(
			"UPDATE shortlist_records SET security_id = CAST(security_id AS BLOB) WHERE job_id = ?",
			("job_blob",),
		)

	removed = _invoke(data_dir, "shortlist", "remove", "sec_blob", "job_blob")
	assert removed.exit_code == 0
	assert json.loads(removed.stdout)["data"]["removed"] is True
	listed = _invoke(data_dir, "shortlist", "list")
	assert json.loads(listed.stdout)["data"] == []


def test_preset_list_only_corrupt_points_remove_first(tmp_path: Path) -> None:
	data_dir = tmp_path / "data"
	with CacheStore(data_dir / "cache" / "boss_agent.db") as cache:
		cache.save_saved_search("bad", {"query": "   ", "city": "北京"})

	result = _invoke(data_dir, "preset", "list")

	assert result.exit_code == 0
	payload = json.loads(result.stdout)
	assert payload["data"] == []
	assert payload["hints"]["corrupt"] == ["bad"]
	assert any("preset remove" in action for action in payload["hints"]["next_actions"])
	assert not any("preset add" in action for action in payload["hints"]["next_actions"])


def test_clean_privacy_dry_run_warns_about_login_state(tmp_path: Path) -> None:
	data_dir = tmp_path / "data"
	(data_dir / "auth").mkdir(parents=True)
	(data_dir / "auth" / "session.enc").write_text("secret", encoding="utf-8")

	result = _invoke(data_dir, "clean", "--privacy", "--dry-run")

	assert result.exit_code == 0
	payload = json.loads(result.stdout)
	operator_actions = payload["hints"]["operator_actions"]
	assert any("清除本地登录态" in action for action in operator_actions)
	assert any("重新登录" in action for action in operator_actions)
