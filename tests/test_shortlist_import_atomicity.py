"""`crawl shortlist` 批量导入的事务原子性回归测试。

`import_crawl_shortlist` 曾逐条调用 `add_shortlist`（每条独立 commit）：中途
失败会留下「一半已入库」的部分提交，重试输出还把上次部分成功误报成早已存在。
现在整批写入收进单个事务，异常时整体回滚（与 `add_shortlist_batch` 的原子
契约同口径）。
"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest

from boss_agent_cli.cache.store import CacheStore
from boss_agent_cli.crawler.operations import import_crawl_shortlist

JOB_IDS = ["j1", "j2", "j3"]


def _make_store(tmp_path: Path, run_id: str = "run-1") -> CacheStore:
	store = CacheStore(tmp_path / "cache" / "boss_agent.db")
	store.create_crawl_run(run_id, {"query": "AI", "city": "hangzhou"}, str(tmp_path / "crawl" / "runs" / run_id))
	for index, job_id in enumerate(JOB_IDS, start=1):
		store.put_crawl_job(
			run_id,
			f"job-{index}",
			1,
			{
				"job_id": job_id,
				"security_id": f"s{index}",
				"jobName": f"T{index}",
				"brandName": f"C{index}",
				"cityName": "杭州",
				"salaryDesc": "20K",
			},
			detail_done=False,
		)
	return store


def test_import_rolls_back_everything_on_midway_failure(tmp_path: Path) -> None:
	store = _make_store(tmp_path)
	real_add = store.add_shortlist
	state = {"n": 0}

	def flaky(item):
		state["n"] += 1
		if state["n"] == 2:
			raise OSError("simulated IO failure")
		return real_add(item)

	with patch.object(store, "add_shortlist", side_effect=flaky):
		with pytest.raises(OSError):
			import_crawl_shortlist(store, "run-1", include_all=True)
	assert store.list_shortlist() == [], "中途失败必须整体回滚，不能留下部分提交"


def test_retry_after_failed_import_reports_full_import_not_existing(tmp_path: Path) -> None:
	store = _make_store(tmp_path)
	real_add = store.add_shortlist
	state = {"n": 0}

	def flaky(item):
		state["n"] += 1
		if state["n"] == 2:
			raise OSError("simulated")
		return real_add(item)

	with patch.object(store, "add_shortlist", side_effect=flaky):
		with pytest.raises(OSError):
			import_crawl_shortlist(store, "run-1", include_all=True)
	result = import_crawl_shortlist(store, "run-1", include_all=True)
	assert result["imported_count"] == 3
	assert result["existing_count"] == 0, "上次部分成功已回滚，重试不得把全新导入误报成早已存在"


def test_import_and_reimport_idempotence_unchanged(tmp_path: Path) -> None:
	store = _make_store(tmp_path)
	first = import_crawl_shortlist(store, "run-1", include_all=True)
	assert first["imported_count"] == 3
	second = import_crawl_shortlist(store, "run-1", include_all=True)
	assert second["imported_count"] == 0
	assert second["existing_count"] == 3


def test_transaction_nested_failure_rolls_back_outer_too(tmp_path: Path) -> None:
	store = _make_store(tmp_path)
	with pytest.raises(RuntimeError):
		with store.transaction():
			store.add_shortlist({"security_id": "x1", "job_id": "xj1"})
			with store.transaction():
				store.add_shortlist({"security_id": "x2", "job_id": "xj2"})
				raise RuntimeError("inner fail")
	assert store.list_shortlist() == []


def test_transaction_commits_on_success(tmp_path: Path) -> None:
	store = _make_store(tmp_path)
	with store.transaction():
		store.add_shortlist({"security_id": "x1", "job_id": "xj1"})
		store.add_shortlist({"security_id": "x2", "job_id": "xj2"})
	assert {row["job_id"] for row in store.list_shortlist()} == {"xj1", "xj2"}
