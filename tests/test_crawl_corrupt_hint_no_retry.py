"""损坏记录的 next_actions 不得指向必然复现同一错误的命令（Issue #3418）。

``CACHE_RECORD_INVALID`` 来自本地缓存行写坏：``crawl status`` / ``results`` /
``resume`` 读同一批行会稳定复现同一错误，记录不会自愈。把 status 留在
next_actions 等于让 Agent 无限重试确定性失败（与 Issue #2567 同口径）。
可执行动作只剩新建任务；损坏详情与「不要反复重试」交给 operator_actions。
"""

import json

import pytest
from click.testing import CliRunner

from boss_agent_cli.cache.store import CacheStore
from boss_agent_cli.crawler.service import CrawlSettings
from boss_agent_cli.main import cli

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


def _seed_corrupt_run(tmp_path) -> None:
	with CacheStore(_db(tmp_path)) as cache:
		cache.create_crawl_run(RUN_ID, _params(tmp_path), str(tmp_path / "crawl" / RUN_ID), status="stopped")
		cache._conn.execute("UPDATE crawl_runs SET params = '{not json' WHERE run_id = ?", (RUN_ID,))
		cache._conn.commit()


def _seed_corrupt_job(tmp_path) -> None:
	with CacheStore(_db(tmp_path)) as cache:
		cache.create_crawl_run(RUN_ID, _params(tmp_path), str(tmp_path / "crawl" / RUN_ID), status="stopped")
		cache.put_crawl_job(RUN_ID, "jobkey_abc", 1, {"job_key": "jobkey_abc"}, detail_done=False)
		cache._conn.execute("UPDATE crawl_jobs SET payload = '{not json' WHERE run_id = ?", (RUN_ID,))
		cache._conn.commit()


def _invoke(tmp_path, *args: str):
	return CliRunner().invoke(cli, ["--data-dir", str(tmp_path), "--json", *args])


@pytest.mark.parametrize(
	("seed", "command"),
	[
		(_seed_corrupt_run, ("crawl", "status", RUN_ID)),
		(_seed_corrupt_job, ("crawl", "results", RUN_ID)),
	],
)
def test_corrupt_record_hints_only_offer_recreation(tmp_path, seed, command):
	seed(tmp_path)

	result = _invoke(tmp_path, *command)

	assert result.exit_code == 1, result.output
	payload = json.loads(result.stdout)
	assert payload["error"]["code"] == "CACHE_RECORD_INVALID"
	next_actions = payload["hints"]["next_actions"]
	assert len(next_actions) == 1, next_actions
	assert "crawl start" in next_actions[0]
	assert not any("crawl status" in action for action in next_actions), (
		"status 读同一批行，会稳定复现同一个 CACHE_RECORD_INVALID"
	)


def test_corrupt_record_operator_actions_explain_no_retry(tmp_path):
	_seed_corrupt_run(tmp_path)

	payload = json.loads(_invoke(tmp_path, "crawl", "status", RUN_ID).stdout)

	operator_actions = payload["hints"]["operator_actions"]
	assert any(f"任务 {RUN_ID}" in action for action in operator_actions)
	assert any("无法通过重试修复" in action and "crawl status" in action for action in operator_actions)
	assert any("不会自动删除" in action for action in operator_actions)


def test_corrupt_job_operator_actions_do_not_leak_job_key(tmp_path):
	_seed_corrupt_job(tmp_path)

	payload = json.loads(_invoke(tmp_path, "crawl", "results", RUN_ID).stdout)

	operator_actions = payload["hints"]["operator_actions"]
	assert any(f"任务 {RUN_ID}" in action for action in operator_actions)
	assert not any("jobkey_abc" in action for action in operator_actions)
