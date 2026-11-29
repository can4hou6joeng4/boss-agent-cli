"""Issue #3367：单行 TEXT 非法 UTF-8 只按该行损坏处理，不能升级为整库损坏。"""

from __future__ import annotations

import time

import pytest

from boss_agent_cli.cache.store import CacheDatabaseInvalid, CacheRecordInvalid, CacheStore

_INVALID_TEXT = "CAST(X'80FF' AS TEXT)"


def _open_cache(tmp_path):
	return CacheStore(tmp_path / "cache" / "boss_agent.db")


def test_get_job_desc_deletes_undecodable_row(tmp_path):
	with _open_cache(tmp_path) as cache:
		cache._conn.execute(
			f"INSERT INTO job_desc_cache (job_id, description, created_at) VALUES (?, {_INVALID_TEXT}, ?)",
			("job-1", time.time()),
		)
		cache._conn.commit()
		assert cache.get_job_desc("job-1") is None
		remaining = cache._conn.execute("SELECT COUNT(*) FROM job_desc_cache").fetchone()[0]
		assert remaining == 0


def test_list_shortlist_with_corrupt_isolates_undecodable_row(tmp_path):
	with _open_cache(tmp_path) as cache:
		for job_id, title in (("job-bad", _INVALID_TEXT), ("job-good", "'Python 工程师'")):
			cache._conn.execute(
				"INSERT INTO shortlist_records "
				"(security_id, job_id, title, company, city, salary, source, tags, note, created_at, lid) "
				f"VALUES (?, ?, {title}, '某公司', '杭州', '20-30K', 'search', '[]', '', ?, '')",
				(f"sid-{job_id}", job_id, time.time()),
			)
		cache._conn.commit()
		items, corrupt = cache.list_shortlist_with_corrupt()
		assert [item["job_id"] for item in items] == ["job-good"]
		assert len(corrupt) == 1
		assert "job-bad" in corrupt[0]


def test_list_saved_searches_with_corrupt_isolates_undecodable_row(tmp_path):
	with _open_cache(tmp_path) as cache:
		cache._conn.execute(
			f"INSERT INTO saved_searches (name, params, created_at, updated_at) "
			f"VALUES ('bad', {_INVALID_TEXT}, ?, ?)",
			(time.time(), time.time()),
		)
		cache._conn.execute(
			"INSERT INTO saved_searches (name, params, created_at, updated_at) VALUES (?, ?, ?, ?)",
			("good", '{"query": "python"}', time.time(), time.time()),
		)
		cache._conn.commit()
		items, corrupt = cache.list_saved_searches_with_corrupt()
		assert [item["name"] for item in items] == ["good"]
		assert corrupt == ["bad"]


def test_list_workflow_runs_with_corrupt_isolates_undecodable_row(tmp_path):
	with _open_cache(tmp_path) as cache:
		cache.create_workflow_run(
			"run-good",
			role="jobseeker",
			platform="zhipin",
			goal="candidate_watch",
			mode="headless",
			params={},
			steps=("collect",),
		)
		cache.create_workflow_run(
			"run-bad",
			role="jobseeker",
			platform="zhipin",
			goal="candidate_watch",
			mode="headless",
			params={},
			steps=("collect",),
		)
		cache._conn.execute(
			f"UPDATE workflow_runs SET goal = {_INVALID_TEXT} WHERE run_id = 'run-bad'"
		)
		cache._conn.commit()
		runs, corrupt = cache.list_workflow_runs_with_corrupt()
		assert [run["run_id"] for run in runs] == ["run-good"]
		assert corrupt == ["run-bad"]


def test_get_resume_applications_reports_record_not_database_corruption(tmp_path):
	with _open_cache(tmp_path) as cache:
		cache._conn.execute(
			"INSERT INTO resume_job_links "
			"(resume_name, security_id, job_id, job_title, company, status, notes, linked_at, updated_at) "
			f"VALUES ('我的简历', 'sid-1', 'job-1', {_INVALID_TEXT}, '某公司', 'prepared', '', ?, ?)",
			(time.time(), time.time()),
		)
		cache._conn.commit()
		with pytest.raises(CacheRecordInvalid) as exc_info:
			cache.get_resume_applications("我的简历")
		assert not isinstance(exc_info.value, CacheDatabaseInvalid)
