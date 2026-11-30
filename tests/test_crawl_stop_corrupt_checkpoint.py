"""crawl stop 的控制路径：断点内容损坏也要先写停止标记（Issue #3410）。

对照 wizard --stop 的 #1128 / #1186：控制操作只需要 status / stop_requested /
updated_at，params / hook_results / 计数列损坏不应阻止停止一个可能仍在发请求的
执行器。状态本身无法识别时按记录损坏 fail-closed，不能伪装成终态。
"""

import json

import pytest
from click.testing import CliRunner

from boss_agent_cli.cache.store import CRAWL_RUN_STATUSES, CacheRecordInvalid, CacheStore
from boss_agent_cli.crawler.service import CrawlSettings
from boss_agent_cli.main import cli
from boss_agent_cli.output import Logger
from boss_agent_cli.wizard.actions import ActionContext, DEFAULT_ACTIONS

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


def _seed(tmp_path, *, status: str = "running") -> None:
	with CacheStore(_db(tmp_path)) as cache:
		cache.create_crawl_run(RUN_ID, _params(tmp_path), str(tmp_path / "crawl" / "runs" / RUN_ID), status=status)


def _corrupt(tmp_path, column: str, value: str) -> None:
	with CacheStore(_db(tmp_path)) as cache:
		cache._conn.execute(f"UPDATE crawl_runs SET {column} = ? WHERE run_id = ?", (value, RUN_ID))
		cache._conn.commit()


def _stop_requested(tmp_path) -> int:
	with CacheStore(_db(tmp_path)) as cache:
		row = cache._conn.execute("SELECT stop_requested FROM crawl_runs WHERE run_id = ?", (RUN_ID,)).fetchone()
	return int(row[0])


def _run_cli(tmp_path, *args: str):
	return CliRunner().invoke(cli, ["--data-dir", str(tmp_path), "--json", *args])


def _context(tmp_path) -> ActionContext:
	return ActionContext(data_dir=tmp_path, platform="zhipin", role="candidate", logger=Logger())


@pytest.mark.parametrize(
	("column", "value"),
	[
		("params", "{not json"),
		("hook_results", "not-a-list"),
		("requests_attempted", "-1"),
	],
)
def test_stop_writes_marker_when_checkpoint_content_is_corrupt(tmp_path, column, value):
	_seed(tmp_path, status="running")
	_corrupt(tmp_path, column, value)

	result = _run_cli(tmp_path, "crawl", "stop", RUN_ID)

	assert result.exit_code == 0, result.output
	payload = json.loads(result.stdout)
	assert payload["ok"] is True, payload
	assert payload["data"]["status"] == "stop_requested"
	assert payload["data"]["checkpoint_corrupt"] is True
	assert _stop_requested(tmp_path) == 1
	operator_actions = payload["hints"]["operator_actions"]
	assert any("不能 resume" in action for action in operator_actions)
	# 不能把 Agent 引向「新建任务」：执行器可能仍在运行。
	assert not any("crawl start" in action for action in payload["hints"]["next_actions"])


def test_stop_does_not_mask_corrupt_checkpoint_on_finished_run(tmp_path):
	_seed(tmp_path, status="completed")
	_corrupt(tmp_path, "params", "{not json")

	result = _run_cli(tmp_path, "crawl", "stop", RUN_ID)

	assert result.exit_code == 1, result.output
	payload = json.loads(result.stdout)
	assert payload["error"]["code"] == "CACHE_RECORD_INVALID"
	assert _stop_requested(tmp_path) == 0


@pytest.mark.parametrize("status", ["RUNNING", "unknown", "Completed"])
def test_status_rejects_unknown_status(tmp_path, status):
	_seed(tmp_path, status="running")
	_corrupt(tmp_path, "status", status)

	result = _run_cli(tmp_path, "crawl", "status", RUN_ID)

	assert result.exit_code == 1, result.output
	payload = json.loads(result.stdout)
	assert payload["error"]["code"] == "CACHE_RECORD_INVALID"


@pytest.mark.parametrize("status", ["RUNNING", "unknown", "Completed"])
def test_stop_rejects_unknown_status_instead_of_finished(tmp_path, status):
	_seed(tmp_path, status="running")
	_corrupt(tmp_path, "status", status)

	result = _run_cli(tmp_path, "crawl", "stop", RUN_ID)

	assert result.exit_code == 1, result.output
	payload = json.loads(result.stdout)
	assert payload["error"]["code"] == "CACHE_RECORD_INVALID"
	assert _stop_requested(tmp_path) == 0


def test_control_reader_ignores_broken_checkpoint_content(tmp_path):
	_seed(tmp_path, status="running")
	_corrupt(tmp_path, "params", "{not json")

	with CacheStore(_db(tmp_path)) as cache:
		control = cache.get_crawl_run_control(RUN_ID)

	assert control is not None
	assert control["status"] == "running"
	assert control["stop_requested"] is False
	with pytest.raises(CacheRecordInvalid):
		with CacheStore(_db(tmp_path)) as cache:
			cache.get_crawl_run(RUN_ID)


def test_control_reader_rejects_unknown_status(tmp_path):
	_seed(tmp_path, status="running")
	_corrupt(tmp_path, "status", "RUNNING")

	with pytest.raises(CacheRecordInvalid):
		with CacheStore(_db(tmp_path)) as cache:
			cache.get_crawl_run_control(RUN_ID)


def test_get_crawl_run_accepts_every_known_status(tmp_path):
	_seed(tmp_path, status="running")

	for status in CRAWL_RUN_STATUSES:
		_corrupt(tmp_path, "status", status)
		with CacheStore(_db(tmp_path)) as cache:
			run = cache.get_crawl_run(RUN_ID)
		assert run is not None
		assert run["status"] == status


def test_wizard_crawl_stop_writes_marker_when_params_corrupt(tmp_path):
	_seed(tmp_path, status="running")
	_corrupt(tmp_path, "params", "{not json")

	result = DEFAULT_ACTIONS["crawl_stop"](_context(tmp_path), {"run_id": RUN_ID}, {})

	assert result.data["status"] == "stop_requested"
	assert result.data["checkpoint_corrupt"] is True
	assert _stop_requested(tmp_path) == 1
