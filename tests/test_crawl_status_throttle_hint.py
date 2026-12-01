"""throttle_stopped 的状态指引：等待后 resume 从断点继续（Issue #3416）。

``docs/commands.md`` 承诺：本地共享请求预算等待超时会落成 ``throttle_stopped``，
run 自身预算没有耗尽，等待后用 ``crawl resume`` 从断点继续。此前 ``crawl status``
只给 ``crawl results``，Agent 跟随 next_actions 会误以为任务结束并新建任务、丢掉
可恢复进度；向导的 ``crawl_status`` 步骤同样缺这条指引。

有未消费的停止标记时不能提示 resume：resume 会先清除标记，跟随指引就等于撤销
用户已受理的停止请求（Issue #2482 同口径）。
"""

import json

import pytest
from click.testing import CliRunner

from boss_agent_cli.cache.store import CacheStore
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


def _seed(tmp_path, *, status: str = "throttle_stopped", stop_requested: int = 0) -> None:
	with CacheStore(_db(tmp_path)) as cache:
		cache.create_crawl_run(RUN_ID, _params(tmp_path), str(tmp_path / "crawl" / RUN_ID), status="running")
		cache.update_crawl_run(RUN_ID, status=status, next_page=2, error="请求节流等待超时，请求未发出")
		if stop_requested:
			cache._conn.execute("UPDATE crawl_runs SET stop_requested = 1 WHERE run_id = ?", (RUN_ID,))
			cache._conn.commit()


def _status_actions(tmp_path) -> list[str]:
	result = CliRunner().invoke(cli, ["--data-dir", str(tmp_path), "--json", "crawl", "status", RUN_ID])
	assert result.exit_code == 0, result.output
	payload = json.loads(result.stdout)
	assert payload["data"]["status"] == "throttle_stopped"
	return payload["hints"]["next_actions"]


def _context(tmp_path) -> ActionContext:
	return ActionContext(data_dir=tmp_path, platform="zhipin", role="candidate", logger=Logger())


def _wizard_status(tmp_path):
	return DEFAULT_ACTIONS["crawl_status"](_context(tmp_path), {"run_id": RUN_ID}, {})


def test_cli_status_offers_resume_after_throttle_stop(tmp_path):
	_seed(tmp_path)

	actions = _status_actions(tmp_path)

	assert any(action.endswith(f"crawl resume --background {RUN_ID}") for action in actions), actions
	assert any("crawl results" in action for action in actions), "已采集结果仍要可读"


def test_cli_status_does_not_offer_resume_with_pending_stop(tmp_path):
	_seed(tmp_path, stop_requested=1)

	actions = _status_actions(tmp_path)

	assert not any("crawl resume" in action for action in actions), actions


@pytest.mark.parametrize(
	"status",
	["budget_stopped", "stopped", "completed", "timeout_stopped", "workflow_stopped"],
)
def test_cli_status_does_not_offer_resume_for_other_terminal_statuses(tmp_path, status):
	_seed(tmp_path, status=status)

	result = CliRunner().invoke(cli, ["--data-dir", str(tmp_path), "--json", "crawl", "status", RUN_ID])

	assert result.exit_code == 0, result.output
	actions = json.loads(result.stdout)["hints"]["next_actions"]
	assert not any("crawl resume" in action for action in actions), actions


def test_wizard_status_offers_resume_after_throttle_stop(tmp_path):
	_seed(tmp_path)

	result = _wizard_status(tmp_path)

	assert result.data["status"] == "throttle_stopped"
	assert result.next_action is not None
	assert result.next_action.endswith(f"crawl resume --background {RUN_ID}")


def test_wizard_status_does_not_offer_resume_with_pending_stop(tmp_path):
	_seed(tmp_path, stop_requested=1)

	result = _wizard_status(tmp_path)

	assert result.next_action is None or "crawl resume" not in result.next_action
