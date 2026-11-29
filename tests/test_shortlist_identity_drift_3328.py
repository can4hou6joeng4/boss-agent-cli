"""Issue #3328：候选池 BLOB 标识与收藏状态漂移。"""

import time
from pathlib import Path

import pytest

from boss_agent_cli.cache.store import CacheStore
from boss_agent_cli.commands.favorites import _normalize_job_status


def _insert_shortlist(cache: CacheStore, *, security_id: bytes, job_id: bytes, title: object, note: str = "") -> None:
	cache._conn.execute(
		"INSERT INTO shortlist_records "
		"(security_id, job_id, title, company, city, salary, source, tags, note, lid, created_at) "
		"VALUES (?, ?, ?, '', '', '', 'manual', '[]', ?, '', ?)",
		(security_id, job_id, title, note, time.time()),
	)
	cache._conn.commit()


def test_shortlist_add_normalizes_blob_identity_instead_of_duplicating(tmp_path: Path) -> None:
	data_dir = tmp_path / "data"
	with CacheStore(data_dir / "cache" / "boss_agent.db") as cache:
		_insert_shortlist(cache, security_id=b"S1", job_id=b"J1", title="old", note="keep")
		stored = cache.add_shortlist({"security_id": "S1", "job_id": "J1", "title": "new"})

		assert stored["job_id"] == "J1"
		assert stored["title"] == "new"
		assert stored["note"] == "keep"
		rows = cache._conn.execute(
			"SELECT typeof(security_id), typeof(job_id), title, note FROM shortlist_records"
		).fetchall()
		assert rows == [("text", "text", "new", "keep")]
		assert cache.remove_shortlist("S1", "J1") is True
		assert cache._conn.execute("SELECT count(*) FROM shortlist_records").fetchone()[0] == 0


def test_shortlist_corrupt_hint_uses_decoded_job_id(tmp_path: Path) -> None:
	data_dir = tmp_path / "data"
	with CacheStore(data_dir / "cache" / "boss_agent.db") as cache:
		_insert_shortlist(cache, security_id=b"S2", job_id=b"J2", title=b"\xff")
		items, corrupt = cache.list_shortlist_with_corrupt()

		assert items == []
		assert corrupt == ["J2"]
		assert cache.remove_shortlist("S2", corrupt[0]) is True
		assert cache._conn.execute("SELECT count(*) FROM shortlist_records").fetchone()[0] == 0


@pytest.mark.parametrize(
	("raw", "expected"),
	[
		(1, "active"),
		(2, "inactive"),
		("1", "active"),
		("2", "inactive"),
		(1.0, "unknown"),
		(2.0, "unknown"),
		(True, "unknown"),
		(False, "unknown"),
		("1.0", "unknown"),
		(1.5, "unknown"),
	],
)
def test_favorite_job_status_rejects_float_and_bool(raw: object, expected: str) -> None:
	assert _normalize_job_status({"jobValidStatus": raw}) == expected
