"""Issue #3335：候选池标注必须能写入 BLOB 主键旧行。

历史版本把候选池主键写成 BLOB。`shortlist annotate` 先在解码后的列表里找到
条目，随后 TEXT 参数的 UPDATE 匹配不到 BLOB 存储类，返回 rowcount=0，命令
报 SHORTLIST_ENTRY_NOT_FOUND；但 `shortlist list` 仍能看到该条目，指引里的
「核对后重新 add」也不是必须动作。全部离线。
"""

from __future__ import annotations

import json
import time
from pathlib import Path

from click.testing import CliRunner

from boss_agent_cli.cache.store import CacheStore
from boss_agent_cli.main import cli


def _seed_blob_row(tmp_path: Path) -> Path:
	db = tmp_path / "cache" / "boss_agent.db"
	with CacheStore(db) as cache:
		cache._conn.execute(
			"INSERT INTO shortlist_records "
			"(security_id, job_id, title, company, city, salary, source, tags, note, lid, created_at) "
			"VALUES (CAST(? AS BLOB), CAST(? AS BLOB), '职位', '公司', '城市', '薪资', 'manual', '[\"old\"]', '旧备注', '', ?)",
			("S1", "J1", time.time()),
		)
		cache._conn.commit()
	return db


def _invoke(tmp_path: Path, *args: str):
	return CliRunner().invoke(cli, ["--json", "--data-dir", str(tmp_path), *args])


def test_store_updates_tags_and_note_on_blob_row(tmp_path: Path) -> None:
	db = _seed_blob_row(tmp_path)
	with CacheStore(db) as cache:
		assert cache.set_shortlist_tags("S1", "J1", ["new"]) is True
		assert cache.set_shortlist_note("S1", "J1", "新备注") is True
		rows = cache._conn.execute(
			"SELECT typeof(security_id), typeof(job_id), tags, note FROM shortlist_records"
		).fetchall()
		assert rows == [("text", "text", '["new"]', "新备注")]


def test_store_still_reports_missing_entries(tmp_path: Path) -> None:
	db = _seed_blob_row(tmp_path)
	with CacheStore(db) as cache:
		assert cache.set_shortlist_tags("S1", "missing", ["x"]) is False
		assert cache.set_shortlist_note("missing", "J1", "x") is False


def test_annotate_command_writes_blob_row(tmp_path: Path) -> None:
	_seed_blob_row(tmp_path)

	result = _invoke(tmp_path, "shortlist", "annotate", "S1", "J1", "--add-tag", "new", "--note", "新备注")

	assert result.exit_code == 0, result.output
	data = json.loads(result.output)["data"]
	assert data["updated"] is True
	assert data["item"]["tags"] == ["old", "new"]
	assert data["item"]["note"] == "新备注"
