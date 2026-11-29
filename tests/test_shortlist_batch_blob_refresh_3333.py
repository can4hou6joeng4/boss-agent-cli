"""Issue #3333：favorites sync 必须刷新 BLOB 旧行的轮换标识。

历史版本把候选池主键写成 BLOB。批量导入的去重表按解码后的值认出这些行，
后续 TEXT 参数的 UPDATE 却匹配不到 BLOB 存储类，`existing_count` 虚报、
轮换后的 security_id / lid 永远停在旧值。全部离线。
"""

from __future__ import annotations

import time
from pathlib import Path

from boss_agent_cli.cache.store import CacheStore


def _insert_blob_shortlist(
	cache: CacheStore,
	*,
	security_id: bytes = b"old-sid",
	job_id: bytes = b"job-1",
	source: str = "favorites",
	title: str = "旧标题",
	tags: str = '["keep"]',
	note: str = "备注",
	lid: str = "old-lid",
) -> None:
	cache._conn.execute(
		"INSERT INTO shortlist_records "
		"(security_id, job_id, title, company, city, salary, source, tags, note, lid, created_at) "
		"VALUES (?, ?, ?, '公司', '城市', '薪资', ?, ?, ?, ?, ?)",
		(security_id, job_id, title, source, tags, note, lid, time.time()),
	)
	cache._conn.commit()


def _stored_rows(cache: CacheStore) -> list[tuple[object, ...]]:
	return cache._conn.execute(
		"SELECT typeof(security_id), security_id, typeof(job_id), job_id, lid, tags, note FROM shortlist_records"
	).fetchall()


def test_batch_refreshes_rotated_identity_on_blob_row(tmp_path: Path) -> None:
	with CacheStore(tmp_path / "cache" / "boss_agent.db") as cache:
		_insert_blob_shortlist(cache)

		result = cache.add_shortlist_batch(
			[{"security_id": "new-sid", "job_id": "job-1", "lid": "new-lid"}],
			source="favorites",
		)

		assert result == {"imported_count": 0, "existing_count": 1, "skipped_count": 0}
		assert _stored_rows(cache) == [
			("text", "new-sid", "text", "job-1", "new-lid", '["keep"]', "备注")
		]
		assert cache.list_shortlist()[0]["security_id"] == "new-sid"


def test_batch_refreshes_lid_when_identity_unchanged_on_blob_row(tmp_path: Path) -> None:
	with CacheStore(tmp_path / "cache" / "boss_agent.db") as cache:
		_insert_blob_shortlist(cache, security_id=b"sid-x", job_id=b"job-x")

		result = cache.add_shortlist_batch(
			[{"security_id": "sid-x", "job_id": "job-x", "lid": "new-lid"}],
			source="favorites",
		)

		assert result == {"imported_count": 0, "existing_count": 1, "skipped_count": 0}
		assert _stored_rows(cache) == [
			("text", "sid-x", "text", "job-x", "new-lid", '["keep"]', "备注")
		]


def test_batch_is_idempotent_after_blob_normalization(tmp_path: Path) -> None:
	with CacheStore(tmp_path / "cache" / "boss_agent.db") as cache:
		_insert_blob_shortlist(cache)
		item = {"security_id": "new-sid", "job_id": "job-1", "lid": "new-lid"}

		first = cache.add_shortlist_batch([item], source="favorites")
		second = cache.add_shortlist_batch([item], source="favorites")

		assert first == second == {"imported_count": 0, "existing_count": 1, "skipped_count": 0}
		assert len(_stored_rows(cache)) == 1


def test_batch_leaves_other_source_blob_row_untouched(tmp_path: Path) -> None:
	with CacheStore(tmp_path / "cache" / "boss_agent.db") as cache:
		_insert_blob_shortlist(cache, security_id=b"manual-sid", job_id=b"job-m", source="manual")

		result = cache.add_shortlist_batch(
			[{"security_id": "new-sid", "job_id": "job-m", "lid": "new-lid"}],
			source="favorites",
		)

		assert result == {"imported_count": 0, "existing_count": 1, "skipped_count": 0}
		assert _stored_rows(cache) == [
			("blob", b"manual-sid", "blob", b"job-m", "old-lid", '["keep"]', "备注")
		]
