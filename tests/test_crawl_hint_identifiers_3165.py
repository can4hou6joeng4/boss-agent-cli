"""crawl run_id 的后继提示必须可直接重放（Issue #3165）。

run_id 以 ``-`` 开头时，裸拼进后继命令会被 click 当成选项；追加在位置参数
之后的选项则会被 ``--`` 归为普通参数。提示必须走 ``positional_hint`` 并把
选项放在 run_id 之前。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from click.testing import CliRunner

from boss_agent_cli.cache.store import CacheStore
from boss_agent_cli.display import boss_command
from boss_agent_cli.main import cli
from boss_agent_cli.output import Logger
from boss_agent_cli.wizard.actions import DEFAULT_ACTIONS, ActionContext

_RUN_ID = "-dash"


def _params() -> dict[str, Any]:
	return {
		"query": "AI",
		"city_code": "101210100",
		"pages": 1,
		"with_detail": False,
		"browser": {"profile_path": "/tmp/profile", "cdp_port": 9333},
		"chrome_path": None,
		"hook": {"profile": "none", "source": "user-supplied", "directory": None},
		"limits": {"max_requests": 20, "max_details": 50, "max_seconds": 600, "max_retries": 1},
		"operating_mode": "assisted",
	}


def _seed(tmp_path: Path, *, status: str, job: bool = False) -> None:
	db_path = tmp_path / "cache" / "boss_agent.db"
	db_path.parent.mkdir(parents=True, exist_ok=True)
	with CacheStore(db_path) as cache:
		cache.create_crawl_run(_RUN_ID, _params(), str(tmp_path / "crawl" / "run"), status=status)
		if job:
			cache.put_crawl_job(
				_RUN_ID, "job-1", 1, {"title": "后端工程师", "company": "示例公司"}, detail_done=False
			)


def _invoke(tmp_path: Path, *args: str) -> Any:
	return CliRunner().invoke(cli, ["--data-dir", str(tmp_path), "--json", *args])


def _envelope(result: Any) -> dict[str, Any]:
	assert result.exit_code == 0, result.output
	payload = json.loads(result.stdout)
	assert payload["ok"] is True
	return payload


def _hint(command: str, tmp_path: Path) -> str:
	return boss_command(command, platform_name="zhipin", data_dir=tmp_path.resolve())


def test_crawl_status_hints_replay_leading_dash_run(tmp_path: Path) -> None:
	_seed(tmp_path, status="stopped")

	payload = _envelope(_invoke(tmp_path, "crawl", "status", "--", _RUN_ID))

	assert payload["data"]["checkpoint"]["resume_command"] == _hint("crawl resume -- -dash", tmp_path)
	assert payload["hints"]["next_actions"] == [_hint("crawl results -- -dash", tmp_path)]


def test_crawl_status_stale_resume_keeps_option_before_run_id(tmp_path: Path) -> None:
	_seed(tmp_path, status="running")

	payload = _envelope(_invoke(tmp_path, "crawl", "status", "--", _RUN_ID))

	assert payload["data"]["running_stale"] is True
	assert _hint("crawl resume --background -- -dash", tmp_path) in payload["hints"]["next_actions"]


def test_crawl_stop_settled_hint_keeps_option_before_run_id(tmp_path: Path) -> None:
	_seed(tmp_path, status="running")

	payload = _envelope(_invoke(tmp_path, "crawl", "stop", "--", _RUN_ID))

	assert payload["data"]["status"] == "stopped"
	# 结算写入的停止标记没有执行器会消费：与前台 run / resume 同口径，不再把
	# 会清除标记的 resume 列为机器下一步（Issue #2482 / #3421 / #3428）；只读
	# status 指引仍要保护前导减号的 run_id（Issue #3165）。
	assert payload["hints"]["next_actions"] == [_hint("crawl status -- -dash", tmp_path)]


def test_crawl_results_shortlist_hint_puts_options_first(tmp_path: Path) -> None:
	_seed(tmp_path, status="stopped", job=True)

	payload = _envelope(_invoke(tmp_path, "crawl", "results", "--", _RUN_ID))

	selector = payload["data"]["jobs"][0]["selector"]
	expected = _hint(f"crawl shortlist --selector {selector} -- -dash", tmp_path)
	assert payload["hints"]["next_actions"] == [expected]


def test_crawl_results_empty_hint_points_to_status(tmp_path: Path) -> None:
	_seed(tmp_path, status="stopped")

	payload = _envelope(_invoke(tmp_path, "crawl", "results", "--", _RUN_ID))

	assert payload["hints"]["next_actions"] == [_hint("crawl status -- -dash", tmp_path)]


def test_wizard_crawl_status_action_protects_run_id(tmp_path: Path) -> None:
	_seed(tmp_path, status="running")
	context = ActionContext(
		data_dir=tmp_path,
		platform="zhipin",
		role="candidate",
		logger=Logger(),
	)

	result = DEFAULT_ACTIONS["crawl_status"](context, {"run_id": _RUN_ID}, {})

	assert result.next_action == _hint("crawl resume --background -- -dash", tmp_path)
