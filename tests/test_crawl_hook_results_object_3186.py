"""crawl status / resume 对 hook_results 非对象元素必须 fail-closed（Issue #3186）。

``hook_results`` 里 ``success`` 非布尔一直按 ``CACHE_RECORD_INVALID`` 上报
（#1484 / #1874），但非对象元素却被静默跳过，``crawl status`` / 已完成 run 的
``crawl resume`` 会返回 ``ok=true``、``hooks=[]``。两种类型漂移同一契约：本地
记录损坏必须显式报错，不能伪装成「没有 Hook 记录」。
"""

import json
from pathlib import Path

import pytest
from click.testing import CliRunner

from boss_agent_cli.cache.store import CacheRecordInvalid, CacheStore
from boss_agent_cli.crawler.exporter import write_run_outputs
from boss_agent_cli.crawler.operations import crawl_status
from boss_agent_cli.crawler.service import CrawlService, CrawlSettings, _hook_injections
from boss_agent_cli.main import cli


def _params(tmp_path: Path) -> dict:
	settings = CrawlSettings(
		query="示例",
		city_code="101210100",
		pages=1,
		with_detail=False,
		profile_path=tmp_path / "profile",
		chrome_path=None,
		cdp_port=9222,
		hook_profile="none",
	)
	return settings.as_dict()


def _seed_broken_run(tmp_path: Path, hook_results: list) -> CacheStore:
	cache = CacheStore(tmp_path / "cache" / "boss_agent.db")
	cache.create_crawl_run("run_demo", _params(tmp_path), str(tmp_path / "out"))
	cache.update_crawl_run(
		"run_demo",
		status="completed",
		next_page=2,
		list_finished=True,
		hook_results=hook_results,
	)
	return cache


def test_hook_injections_rejects_non_object_item() -> None:
	with pytest.raises(CacheRecordInvalid) as caught:
		_hook_injections(["garbage"], run_id="run_demo")

	assert caught.value.column == "hook_results"


def test_crawl_status_rejects_non_object_hook_result(tmp_path: Path) -> None:
	cache = _seed_broken_run(tmp_path, ["garbage"])
	with cache:
		with pytest.raises(CacheRecordInvalid):
			crawl_status(cache, "run_demo")


def test_crawl_status_cli_reports_record_invalid(tmp_path: Path) -> None:
	cache = _seed_broken_run(tmp_path, [{"name": "ok", "success": True}, "garbage"])
	cache.close()

	result = CliRunner().invoke(
		cli, ["--json", "--data-dir", str(tmp_path), "crawl", "status", "run_demo"]
	)

	assert result.exit_code == 1, result.output
	envelope = json.loads(result.stdout)
	assert envelope["ok"] is False
	assert envelope["error"]["code"] == "CACHE_RECORD_INVALID"


def test_crawl_resume_completed_run_rejects_non_object_hook_result(tmp_path: Path) -> None:
	cache = _seed_broken_run(tmp_path, [None])
	write_run_outputs(tmp_path / "out", [])

	def _no_transport(settings: CrawlSettings) -> object:
		raise AssertionError("completed 快速路径不应构造 transport")

	service = CrawlService(cache, data_dir=tmp_path, transport_factory=_no_transport)
	with cache:
		with pytest.raises(CacheRecordInvalid):
			service.resume("run_demo")
