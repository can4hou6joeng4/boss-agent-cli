"""crawl 断点的范围 / 枚举 / 文本校验（Issue #1325）。

坏断点必须在读取边界抛 ``CacheRecordInvalid``，让 ``crawl status`` 与
``crawl resume`` 对同一行给出一致的确定性错误，而不是 status 报健康、
resume 被吞成 ``ok: true`` 的 stopped，或落成误导性的 ``INVALID_PARAM``。
"""

import json
from pathlib import Path

import pytest
from click.testing import CliRunner

from boss_agent_cli.cache.store import CacheRecordInvalid, CacheStore
from boss_agent_cli.crawler.service import CrawlService, CrawlSettings
from boss_agent_cli.main import cli


def _params(tmp_path, **overrides):
	params = {
		"query": "python",
		"city_code": "101210100",
		"pages": 1,
		"with_detail": False,
		"browser": {"profile_path": str(tmp_path / "profile"), "cdp_port": 9333},
		"chrome_path": None,
		"hook": {"profile": "none", "source": "user-supplied", "directory": None},
		"limits": {"max_requests": 20, "max_details": 50, "max_seconds": 600, "max_retries": 1},
		"operating_mode": "assisted",
	}
	params.update(overrides)
	return params


def _browser(tmp_path, **overrides):
	browser = {"profile_path": str(tmp_path / "profile"), "cdp_port": 9333}
	browser.update(overrides)
	return browser


def _seed_run(tmp_path, params):
	cache = CacheStore(tmp_path / "cache" / "boss_agent.db")
	try:
		cache.create_crawl_run("run-1", params, str(tmp_path / "crawl" / "run-1"))
	finally:
		cache.close()


def _exec(tmp_path, sql, values=()):
	cache = CacheStore(tmp_path / "cache" / "boss_agent.db")
	try:
		cache._conn.execute(sql, values)
		cache._conn.commit()
	finally:
		cache.close()


def _invoke(tmp_path, *args):
	return CliRunner().invoke(cli, ["--json", "--data-dir", str(tmp_path), "crawl", *args])


# ── from_dict：范围与枚举 ──────────────────────────────────────────


@pytest.mark.parametrize(
	("overrides", "field"),
	[
		({"pages": 0}, "params.pages"),
		({"pages": -1}, "params.pages"),
		({"limits": {"max_requests": 0, "max_details": 50, "max_seconds": 600, "max_retries": 1}},
		 "params.limits.max_requests"),
		({"limits": {"max_requests": 20, "max_details": 50, "max_seconds": -1, "max_retries": 1}},
		 "params.limits.max_seconds"),
		({"limits": {"max_requests": 20, "max_details": 50, "max_seconds": 600, "max_retries": -1}},
		 "params.limits.max_retries"),
		({"limits": {"max_requests": 20, "max_details": 50, "max_seconds": 600, "max_retries": 1, "saturation_pages": 0}},
		 "params.limits.saturation_pages"),
		({"limits": {"max_requests": 20, "max_details": 50, "max_seconds": 600, "max_retries": 1, "saturation_pages": True}},
		 "params.limits.saturation_pages"),
		({"hook": {"profile": "bogus", "directory": None}}, "params.hook.profile"),
		({"hook": {"profile": "screenshot-full", "directory": None}}, "params.hook.directory"),
	],
)
def test_from_dict_rejects_out_of_range_checkpoint(tmp_path, overrides, field):
	with pytest.raises(CacheRecordInvalid) as excinfo:
		CrawlSettings.from_dict(_params(tmp_path, **overrides), run_id="run-1")

	assert field in str(excinfo.value)


@pytest.mark.parametrize("cdp_port", [70000, 65536, -1, True, 3.7, "70000", "abc"])
def test_from_dict_rejects_invalid_cdp_port(tmp_path, cdp_port):
	params = _params(tmp_path, browser=_browser(tmp_path, cdp_port=cdp_port))

	with pytest.raises(CacheRecordInvalid) as excinfo:
		CrawlSettings.from_dict(params, run_id="run-1")

	assert "params.browser.cdp_port" in str(excinfo.value)


def test_from_dict_accepts_valid_ranges(tmp_path):
	params = _params(
		tmp_path,
		max_retries=0,
		browser=_browser(tmp_path, cdp_port="9333"),
		hook={"profile": "screenshot-full", "directory": str(tmp_path / "hooks")},
	)

	settings = CrawlSettings.from_dict(params, run_id="run-1")

	assert settings.cdp_port == 9333
	assert settings.max_retries == 0
	assert settings.hook_profile == "screenshot-full"
	assert settings.hook_dir == tmp_path / "hooks"


# ── get_crawl_run：负页码 / 负计数器 / 非文本列 ─────────────────────


@pytest.mark.parametrize("value", [True, 1.5])
def test_crawl_settings_rejects_saturation_pages_type_drift(tmp_path, value):
	params = _params(
		tmp_path,
		limits={"max_requests": 20, "max_details": 50, "max_seconds": 600, "max_retries": 1, "saturation_pages": value},
	)

	with pytest.raises(CacheRecordInvalid) as excinfo:
		CrawlSettings.from_dict(params, run_id="run-1")

	assert "params.limits.saturation_pages" in str(excinfo.value)


@pytest.mark.parametrize("method", ["update", "restore"])
def test_crawl_checkpoint_writers_reject_saturation_type_drift(tmp_path, method):
	_seed_run(tmp_path, _params(tmp_path))
	cache = CacheStore(tmp_path / "cache" / "boss_agent.db")
	try:
		with pytest.raises(ValueError, match="zero_new_pages"):
			if method == "update":
				cache.update_crawl_run("run-1", status="stopped", next_page=1, zero_new_pages=1.5)
			else:
				cache.restore_crawl_run_state(
					"run-1",
					status="stopped",
					error="",
					updated_at=1.0,
					zero_new_pages=1.5,
				)
	finally:
		cache.close()


def test_crawl_checkpoint_writers_reject_completed_saturation_state(tmp_path):
	_seed_run(tmp_path, _params(tmp_path))
	cache = CacheStore(tmp_path / "cache" / "boss_agent.db")
	try:
		with pytest.raises(ValueError, match="completed 状态"):
			cache.update_crawl_run(
				"run-1", status="completed", next_page=1, list_stop_reason="saturation_guard"
			)
		with pytest.raises(ValueError, match="completed 状态"):
			cache.restore_crawl_run_state(
				"run-1",
				status="completed",
				error="",
				updated_at=1.0,
				list_stop_reason="saturation_guard",
			)
	finally:
		cache.close()


def test_get_crawl_run_rejects_completed_saturation_state(tmp_path):
	_seed_run(tmp_path, _params(tmp_path))
	_exec(
		tmp_path,
		"UPDATE crawl_runs SET status = 'completed', list_stop_reason = 'saturation_guard' WHERE run_id = 'run-1'",
	)

	cache = CacheStore(tmp_path / "cache" / "boss_agent.db")
	try:
		with pytest.raises(CacheRecordInvalid, match="completed 状态"):
			cache.get_crawl_run("run-1")
	finally:
		cache.close()


def test_partial_completed_update_clears_previous_saturation_reason(tmp_path):
	_seed_run(tmp_path, _params(tmp_path))
	_exec(
		tmp_path,
		"UPDATE crawl_runs SET status = 'stopped', list_stop_reason = 'saturation_guard' WHERE run_id = 'run-1'",
	)
	cache = CacheStore(tmp_path / "cache" / "boss_agent.db")
	try:
		cache.update_crawl_run("run-1", status="completed", next_page=2)
		run = cache.get_crawl_run("run-1")
	finally:
		cache.close()

	assert run is not None
	assert run["status"] == "completed"
	assert run["list_stop_reason"] == ""


@pytest.mark.parametrize(
	("column", "value"),
	[
		("next_page", -3),
		("requests_attempted", -1),
		("detail_requests_attempted", -2),
		("elapsed_seconds", -5),
	],
)
def test_crawl_status_rejects_negative_numeric_columns(tmp_path, column, value):
	_seed_run(tmp_path, _params(tmp_path))
	_exec(tmp_path, f"UPDATE crawl_runs SET {column} = ? WHERE run_id = 'run-1'", (value,))

	result = _invoke(tmp_path, "status", "run-1")

	assert result.exit_code == 1, result.output
	payload = json.loads(result.stdout)
	assert payload["error"]["code"] == "CACHE_RECORD_INVALID"
	assert column in payload["error"]["message"]


@pytest.mark.parametrize("column", ["status", "output_dir", "error"])
def test_crawl_status_rejects_blob_text_columns(tmp_path, column):
	_seed_run(tmp_path, _params(tmp_path))
	_exec(tmp_path, f"UPDATE crawl_runs SET {column} = x'00ff' WHERE run_id = 'run-1'")

	result = _invoke(tmp_path, "status", "run-1")

	assert result.exit_code == 1, result.output
	payload = json.loads(result.stdout)
	assert payload["error"]["code"] == "CACHE_RECORD_INVALID"
	assert column in payload["error"]["message"]


# ── 输出目录必须是绝对路径（Issue #1481） ──────────────────────────


@pytest.mark.parametrize("output_dir", ["", "   ", "crawl/run-1", "."])
def test_get_crawl_run_rejects_non_absolute_output_dir(tmp_path, output_dir):
	"""旧断点的相对 / 空输出目录会随 cwd 漂移，按记录损坏 fail-closed 并提示重建。"""
	_seed_run(tmp_path, _params(tmp_path))
	_exec(tmp_path, "UPDATE crawl_runs SET output_dir = ? WHERE run_id = 'run-1'", (output_dir,))

	with pytest.raises(CacheRecordInvalid) as excinfo:
		cache = CacheStore(tmp_path / "cache" / "boss_agent.db")
		try:
			cache.get_crawl_run("run-1")
		finally:
			cache.close()

	assert "output_dir" in str(excinfo.value)
	# 旧断点无法推断原始位置：错误信息必须给出「重新 crawl start」这一恢复路径。
	assert "crawl start" in str(excinfo.value)


def test_crawl_status_reports_cache_record_invalid_for_relative_output_dir(tmp_path):
	_seed_run(tmp_path, _params(tmp_path))
	_exec(tmp_path, "UPDATE crawl_runs SET output_dir = 'crawl/run-1' WHERE run_id = 'run-1'")

	result = _invoke(tmp_path, "status", "run-1")

	assert result.exit_code == 1, result.output
	payload = json.loads(result.stdout)
	assert payload["error"]["code"] == "CACHE_RECORD_INVALID"
	assert "output_dir" in payload["error"]["message"]
	assert "crawl start" in payload["error"]["message"]


def test_create_persists_resolved_absolute_output_dir(tmp_path, monkeypatch):
	"""相对 --data-dir 创建的任务也必须落盘绝对输出目录。"""
	monkeypatch.chdir(tmp_path)
	cache = CacheStore(tmp_path / "cache" / "boss_agent.db")
	service = CrawlService(cache, data_dir=Path("state"), transport_factory=lambda settings: None)
	settings = CrawlSettings(
		query="python",
		city_code="101210100",
		pages=1,
		with_detail=False,
		profile_path=(tmp_path / "profile").resolve(),
		chrome_path=None,
		cdp_port=9333,
		hook_profile="none",
		operating_mode="research",
	)

	with cache:
		run_id = service.create(settings)
		run = cache.get_crawl_run(run_id)

	assert Path(run["output_dir"]).is_absolute()
	assert Path(run["output_dir"]) == (tmp_path / "state" / "crawl" / "runs" / run_id).resolve()


# ── hook_results.success 只认布尔值（Issue #1484） ─────────────────


@pytest.mark.parametrize("success", ["false", "true", 1, 0, None, [], {}])
def test_completed_run_rejects_drifted_hook_success(tmp_path, success):
	"""bool("false") / bool(1) 会把状态漂移显示成成功；断点里只认真布尔值。"""
	_seed_run(tmp_path, _params(tmp_path))
	_exec(
		tmp_path,
		"UPDATE crawl_runs SET status = 'completed', hook_results = ? WHERE run_id = 'run-1'",
		(json.dumps([{"name": "hook_clear.js", "success": success}]),),
	)

	result = _invoke(tmp_path, "resume", "run-1")

	assert result.exit_code == 1, result.output
	payload = json.loads(result.stdout)
	assert payload["error"]["code"] == "CACHE_RECORD_INVALID"
	assert "hook_results" in payload["error"]["message"]
	assert "布尔值" in payload["error"]["message"]


def test_completed_run_accepts_boolean_hook_success(tmp_path):
	_seed_run(tmp_path, _params(tmp_path))
	_exec(
		tmp_path,
		"UPDATE crawl_runs SET status = 'completed', hook_results = ? WHERE run_id = 'run-1'",
		(json.dumps([{"name": "hook_clear.js", "success": False, "reason": "blocked"}]),),
	)

	result = _invoke(tmp_path, "resume", "run-1")

	assert result.exit_code == 0, result.output
	payload = json.loads(result.stdout)
	assert payload["data"]["hooks"] == [
		{"name": "hook_clear.js", "success": False, "sha256": "", "reason": "blocked"}
	]
