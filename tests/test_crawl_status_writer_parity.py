"""crawl_runs.status 的写入方与读取枚举必须同源（3.9.74 回归，Issue #3413）。

``CrawlService._run`` 会把本地共享请求预算的等待超时落成 ``throttle_stopped``
（Issue #1556）。3.9.74 的读取边界枚举漏了这个状态，``crawl status`` / ``stop`` /
``resume`` 会把执行器自己写下的合法断点当成损坏记录，并引导用户丢弃可恢复进度。
写入边界现在用同一集合校验：新增状态未登记时在落库前失败，而不是等读路径炸开。
"""

import json

import pytest
from click.testing import CliRunner

from boss_agent_cli.cache.store import CRAWL_RUN_STATUSES, CacheStore
from boss_agent_cli.crawler.service import CrawlSettings
from boss_agent_cli.main import cli
from boss_agent_cli.wizard.renderer import crawl_status_label

#: ``CrawlService`` 会写入 ``crawl_runs.status`` 的全部取值：
#: ``create_crawl_run`` 的 queued / running，``_resume_locked`` / ``_run`` 的
#: 活跃态，以及 ``_run`` finally 的终态。新增写入状态时必须同步此表与
#: ``CRAWL_RUN_STATUSES``。
WRITER_STATUSES = frozenset(
	{
		"queued",
		"running",
		"completed",
		"stopped",
		"risk_stopped",
		"budget_stopped",
		"timeout_stopped",
		"workflow_stopped",
		"throttle_stopped",
	}
)

RUN_ID = "run-1"


def _db(tmp_path):
	return tmp_path / "cache" / "boss_agent.db"


def _params(tmp_path) -> dict:
	return CrawlSettings(
		query="Python",
		city_code="101010100",
		pages=2,
		with_detail=False,
		profile_path=tmp_path / "crawl" / "chrome-profile",
		chrome_path=None,
		cdp_port=9333,
		hook_profile="none",
	).as_dict()


def _seed(tmp_path, status: str) -> None:
	"""走真实写入边界种下记录（create 只接受已知状态，故先建 running 再更新）。"""
	with CacheStore(_db(tmp_path)) as cache:
		cache.create_crawl_run(RUN_ID, _params(tmp_path), str(tmp_path / "crawl" / RUN_ID), status="running")
		if status != "running":
			cache.update_crawl_run(RUN_ID, status=status, next_page=2, error="请求节流等待超时，请求未发出")


def _run_cli(tmp_path, *args: str):
	return CliRunner().invoke(cli, ["--data-dir", str(tmp_path), "--json", *args])


def test_enum_covers_every_writer_status():
	assert WRITER_STATUSES <= CRAWL_RUN_STATUSES, (
		"写入方会产生 CRAWL_RUN_STATUSES 之外的状态；读取边界会把合法断点当成损坏记录"
	)


@pytest.mark.parametrize("status", sorted(WRITER_STATUSES))
def test_reader_accepts_every_writer_status(tmp_path, status):
	_seed(tmp_path, status)

	with CacheStore(_db(tmp_path)) as cache:
		run = cache.get_crawl_run(RUN_ID)
		control = cache.get_crawl_run_control(RUN_ID)

	assert run is not None
	assert run["status"] == status
	assert control is not None
	assert control["status"] == status


def test_crawl_status_reads_back_throttle_stopped(tmp_path):
	_seed(tmp_path, "throttle_stopped")

	result = _run_cli(tmp_path, "crawl", "status", RUN_ID)

	assert result.exit_code == 0, result.output
	payload = json.loads(result.stdout)
	assert payload["ok"] is True
	assert payload["data"]["status"] == "throttle_stopped"
	assert payload["data"]["next_page"] == 2


def test_crawl_stop_on_throttle_stopped_reports_finished_not_corruption(tmp_path):
	_seed(tmp_path, "throttle_stopped")

	result = _run_cli(tmp_path, "crawl", "stop", RUN_ID)

	assert result.exit_code == 1, result.output
	payload = json.loads(result.stdout)
	# 终态任务的停止请求不生效；关键是不能再被误报成记录损坏。
	assert payload["error"]["code"] == "CRAWL_RUN_FINISHED"
	assert "throttle_stopped" in payload["error"]["message"]


def test_update_crawl_run_rejects_unknown_status_before_persisting(tmp_path):
	_seed(tmp_path, "running")

	with pytest.raises(ValueError, match="CRAWL_RUN_STATUSES"):
		with CacheStore(_db(tmp_path)) as cache:
			cache.update_crawl_run(RUN_ID, status="RUNNING", next_page=1)

	with CacheStore(_db(tmp_path)) as cache:
		assert cache.get_crawl_run(RUN_ID)["status"] == "running"


def test_create_crawl_run_rejects_unknown_status(tmp_path):
	with pytest.raises(ValueError, match="CRAWL_RUN_STATUSES"):
		with CacheStore(_db(tmp_path)) as cache:
			cache.create_crawl_run(RUN_ID, _params(tmp_path), str(tmp_path / "crawl" / RUN_ID), status="failed")


@pytest.mark.parametrize("status", ["throttle_stopped", "timeout_stopped", "workflow_stopped"])
def test_tty_labels_cover_writer_statuses(status):
	assert crawl_status_label(status) != "状态未知"
