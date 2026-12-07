import io
import json
from pathlib import Path
from unittest.mock import Mock

import pytest
from click.testing import CliRunner
from rich.console import Console

from boss_agent_cli import display
from boss_agent_cli.cache.store import CacheStore
from boss_agent_cli.main import cli
from boss_agent_cli.wizard.live_crawl import enrich_run_with_live_crawl
from boss_agent_cli.wizard.models import WorkflowPlan
from boss_agent_cli.wizard.prompts import has_result_follow_up
from boss_agent_cli.wizard.renderer import render_run
from boss_agent_cli.wizard.runner import WorkflowControl
from boss_agent_cli.wizard.store import WorkflowStore


@pytest.mark.parametrize(
	("parent_status", "child_status", "parent_label"),
	[
		("running", "running", "正在运行"),
		("running", "completed", "正在运行"),
		("stopped", "completed", "已停止"),
		("failed", "completed", None),
	],
)
def test_wizard_status_reads_step_bound_crawl(tmp_path, monkeypatch, parent_status, child_status, parent_label):
	plan = WorkflowPlan(
		role="candidate",
		platform="zhipin",
		goal="crawl_start",
		inputs={"query": "synthetic", "city": "synthetic"},
		requested_steps=("crawl_start",),
		mode="headless",
	)
	output_dir = tmp_path / "artifacts"
	output_dir.mkdir()
	artifact = output_dir / "jobs.json"
	artifact.write_text("[]", encoding="utf-8")
	with WorkflowStore(tmp_path) as store:
		store.create("fixture-parent", plan)
		store.update_run("fixture-parent", status="running", current_step="crawl_start")
		store.cache.create_crawl_run("fixture-child", {"query": "synthetic"}, str(output_dir), status=child_status)
		for index in range(7):
			store.cache.put_crawl_job(
				"fixture-child", f"fixture-job-{index}", 1, {"title": f"Synthetic role {index}"}, detail_done=False
			)
		WorkflowControl("fixture-parent", "crawl_start", store).bind_inner_run("fixture-child")
		store.update_run("fixture-parent", status=parent_status, current_step="crawl_start")
		original = store.get_checkpoint("fixture-parent")
		original_child = store.cache.get_crawl_run("fixture-child")
		assert original["last_result"] is None
		assert original["steps"][0]["result"] == {"inner_run_id": "fixture-child"}

	response = CliRunner().invoke(
		cli, ["--json", "--data-dir", str(tmp_path), "wizard", "--status", "fixture-parent"], catch_exceptions=False
	)
	assert response.exit_code == 0, response.output
	envelope = json.loads(response.stdout)
	state = envelope["data"]
	assert state["status"] == state["display_status"] == parent_status
	assert state["effective_completed"] is False
	assert not has_result_follow_up(state)
	assert state["live_crawl_status"] == child_status
	assert state["live_jobs_seen"] == 7
	result = state["last_result"]["data"]
	assert result["run_id"] == "fixture-child"
	assert {job["title"] for job in result["jobs"]} == {f"Synthetic role {index}" for index in range(7)}
	assert Path(result["output_paths"]["json"]) == artifact

	with WorkflowStore(tmp_path) as store:
		[listed] = store.list_recent()
		assert listed["display_status"] == parent_status
		assert listed["live_crawl_status"] == child_status
		assert listed["live_jobs_seen"] == 7
		assert listed["last_result"]["data"]["jobs"] == []
		assert store.get_checkpoint("fixture-parent") == original
		assert store.cache.get_crawl_run("fixture-child") == original_child

	if parent_label is not None:
		terminal = io.StringIO()
		monkeypatch.setattr(display, "console", Console(file=terminal, width=112, force_terminal=False))
		render_run(state)
		output = terminal.getvalue()
		rows = output.splitlines()
		child_label = {"running": "正在运行", "completed": "已完成"}[child_status]
		assert any("工作流状态" in row and parent_label in row for row in rows)
		assert any("采集状态" in row and child_label in row for row in rows)
		assert "职位预览" in output and "另有 2 条" in output
		assert "选下方" not in output and "浏览职位列表" not in output


def test_completed_crawl_still_offers_available_browse_hint(monkeypatch):
	terminal = io.StringIO()
	monkeypatch.setattr(display, "console", Console(file=terminal, width=112, force_terminal=False))
	run = {
		"role": "candidate",
		"goal": "crawl_start",
		"status": "completed",
		"last_result": {
			"data": {"status": "completed", "jobs_seen": 7, "jobs": [{"title": f"Synthetic role {index}"} for index in range(7)]}
		},
	}
	assert has_result_follow_up(run)
	render_run(run)
	assert "选「浏览职位列表」分页查看" in terminal.getvalue()


@pytest.mark.parametrize(
	("goal", "status", "step_names", "inner_id"),
	[
		("job_search", "running", ["crawl_start"], "fixture-child"),
		("crawl_resume", "running", ["crawl_start"], "fixture-child"),
		("crawl_start", "waiting_input", ["crawl_start"], "fixture-child"),
		("crawl_start", "running", ["crawl_status"], "fixture-child"),
		("crawl_start", "running", ["crawl_start", "crawl_start"], "fixture-child"),
		("crawl_start", "running", ["crawl_start"], ["fixture-child"]),
		("crawl_start", "running", ["crawl_start"], "\ud800"),
	],
)
def test_step_binding_is_used_only_for_unambiguous_crawl_start(goal, status, step_names, inner_id):
	cache = Mock(spec=CacheStore)
	run = {
		"goal": goal,
		"status": status,
		"steps": [{"step_name": name, "result": {"inner_run_id": inner_id}} for name in step_names],
	}
	assert enrich_run_with_live_crawl(run, cache) == run
	cache.get_crawl_run.assert_not_called()


@pytest.mark.parametrize(
	("last_result", "inputs", "expected"),
	[
		({"data": {"run_id": "from-result"}}, {"run_id": "from-inputs"}, "from-result"),
		({"data": {"run_id": []}}, {"run_id": "from-inputs"}, "from-inputs"),
	],
)
def test_existing_crawl_references_keep_priority(last_result, inputs, expected):
	cache = Mock(spec=CacheStore)
	cache.get_crawl_run.return_value = None
	run = {
		"goal": "crawl_start",
		"status": "running",
		"last_result": last_result,
		"params": {"inputs": inputs},
		"steps": [{"step_name": "crawl_start", "result": {"inner_run_id": "from-step"}}],
	}
	assert enrich_run_with_live_crawl(run, cache) == run
	cache.get_crawl_run.assert_called_once_with(expected)
