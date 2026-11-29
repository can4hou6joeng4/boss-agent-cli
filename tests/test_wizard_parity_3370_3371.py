"""向导与命令层口径漂移：shortlist 坏记录通道、active 详情节流（Issue #3370 / #3371）。"""

from __future__ import annotations

import time
from types import SimpleNamespace
from typing import Any

from boss_agent_cli.cache.store import CacheStore
from boss_agent_cli.output import Logger
from boss_agent_cli.wizard.actions import DEFAULT_ACTIONS, ActionContext, execute_candidate_search


def _open_cache(tmp_path):
	return CacheStore(tmp_path / "cache" / "boss_agent.db")


def test_shortlist_action_reports_corrupt_rows(tmp_path):
	"""向导 shortlist 与 `boss shortlist list` 同口径：坏记录不能静默消失。"""
	with _open_cache(tmp_path) as cache:
		cache._conn.execute(
			"INSERT INTO shortlist_records "
			"(security_id, job_id, title, company, city, salary, source, tags, note, created_at, lid) "
			"VALUES ('sid-bad', 'job-bad', x'fffe', '某公司', '杭州', '20-30K', 'search', '[]', '', ?, '')",
			(time.time(),),
		)
		cache._conn.execute(
			"INSERT INTO shortlist_records "
			"(security_id, job_id, title, company, city, salary, source, tags, note, created_at, lid) "
			"VALUES ('sid-good', 'job-good', 'Python 工程师', '某公司', '杭州', '20-30K', 'search', '[]', '', ?, '')",
			(time.time(),),
		)
		cache._conn.commit()
	context = ActionContext(
		data_dir=tmp_path,
		platform="zhipin",
		role="candidate",
		logger=Logger(),
	)
	step = DEFAULT_ACTIONS["local_shortlist"](context, {}, {})
	assert [item["job_id"] for item in step.data["items"]] == ["job-good"]
	assert step.data["total"] == 1
	assert len(step.data["corrupt"]) == 1
	assert "job-bad" in step.data["corrupt"][0]


def test_active_search_passes_shared_detail_pacing(tmp_path):
	"""active 档位逐个查详情时必须带跨进程节流回调（与 commands/search 同口径）。"""
	platform = SimpleNamespace(name="zhipin")
	captured: dict[str, Any] = {}

	def fake_pipeline(*args: Any, **kwargs: Any) -> Any:
		captured.update(kwargs)
		return SimpleNamespace(items=[], has_more=False, stats=None)

	with _open_cache(tmp_path) as cache:
		execute_candidate_search(
			platform,
			cache,
			Logger(),
			{"query": "python", "active": "3d"},
			pipeline=fake_pipeline,
		)
	assert captured["active"] == "3d"
	assert callable(captured.get("before_detail_request"))


def test_plain_search_keeps_test_double_signature(tmp_path):
	"""无 active / 非浏览器模式不新增回调，保持既有测试替身签名。"""
	platform = SimpleNamespace(name="zhipin")
	captured: dict[str, Any] = {}

	def fake_pipeline(*args: Any, **kwargs: Any) -> Any:
		captured.update(kwargs)
		return SimpleNamespace(items=[], has_more=False, stats=None)

	with _open_cache(tmp_path) as cache:
		execute_candidate_search(platform, cache, Logger(), {"query": "python"}, pipeline=fake_pipeline)
	assert "before_detail_request" not in captured or captured["before_detail_request"] is None
