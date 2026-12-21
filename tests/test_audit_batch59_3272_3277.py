"""发布后窄范围审计回归：批次写结果、AI 配置/结果、向导停止与采集超时（Issue #3272–#3277）。"""

from __future__ import annotations

import io
import json
from contextlib import ExitStack
from pathlib import Path
from typing import Any
from unittest.mock import patch

from click.testing import CliRunner
from rich.console import Console

from boss_agent_cli import display
from boss_agent_cli.cache.store import CacheStore
from boss_agent_cli.commands import ai_cmd
from boss_agent_cli.main import cli
from boss_agent_cli.output import Logger
from boss_agent_cli.wizard import actions, renderer
from boss_agent_cli.wizard.models import StepResult, WorkflowPlan, WorkflowStatus
from boss_agent_cli.wizard.runner import WorkflowRunner
from boss_agent_cli.wizard.store import WorkflowStore

JOB = {
	"encryptJobId": "job-1",
	"securityId": "sec-1",
	"jobName": "后端开发",
	"brandName": "示例公司",
	"salaryDesc": "20K",
	"cityName": "北京",
	"jobExperience": "3-5年",
	"jobDegree": "本科",
	"bossName": "招聘者",
	"bossTitle": "HR",
}


class _UnknownGreetPlatform:
	name = "zhipin"

	def __init__(self) -> None:
		self.calls: list[str] = []

	def __enter__(self) -> "_UnknownGreetPlatform":
		return self

	def __exit__(self, *args: object) -> None:
		return None

	def search_jobs(self, query: str, **kwargs: Any) -> dict[str, Any]:
		return {"code": 0, "zpData": {"jobList": [dict(JOB)]}}

	def greet(self, security_id: str, job_id: str, message: str = "") -> dict[str, Any]:
		self.calls.append(job_id)
		return {"code": 1, "message": "无法判定操作结果"}

	@staticmethod
	def is_success(response: dict[str, Any]) -> bool:
		return response.get("code") == 0

	@staticmethod
	def parse_error(response: dict[str, Any]) -> tuple[str, str]:
		return "INTERNAL_ERROR", "无法判定操作结果"

	@staticmethod
	def unwrap_data(response: dict[str, Any]) -> Any:
		return response.get("zpData") or {}


def _pending_status(tmp_path: Path) -> str | None:
	with CacheStore(tmp_path / "cache" / "boss_agent.db") as cache:
		row = cache._conn.execute(
			"SELECT status FROM candidate_action_claims WHERE job_id='job-1'"
		).fetchone()
		return None if row is None else str(row[0])


def test_batch_greet_unknown_error_keeps_claim_and_does_not_retry(tmp_path: Path) -> None:
	platform = _UnknownGreetPlatform()
	with ExitStack() as stack:
		stack.enter_context(patch("boss_agent_cli.commands.greet.AuthManager"))
		stack.enter_context(
			patch("boss_agent_cli.commands.greet.get_platform_instance", return_value=platform)
		)
		stack.enter_context(patch("boss_agent_cli.commands.greet.time.sleep"))
		result = CliRunner().invoke(
			cli, ["--json", "--data-dir", str(tmp_path), "batch-greet", "后端", "--count", "1"]
		)

	envelope = json.loads(result.stdout)
	assert result.exit_code == 1
	assert envelope["ok"] is False
	assert envelope["error"]["code"] == "INTERNAL_ERROR"
	assert envelope["error"]["recoverable"] is False
	assert envelope["error"]["details"]["replay_safe"] is False
	assert platform.calls == ["job-1"]
	assert _pending_status(tmp_path) == "pending"


class _BoolScoreService:
	def chat(self, messages: Any, **kwargs: Any) -> str:
		return json.dumps({
			"match_score": True,
			"match_analysis": "说明",
			"matching_points": [],
			"gap_points": [],
			"suggestions": [],
			"risk_factors": [],
			"overall_recommendation": "建议",
		})


def test_ai_result_rejects_bool_as_int(tmp_path: Path) -> None:
	with (
		patch.object(ai_cmd, "_require_ai_service", return_value=_BoolScoreService()),
		patch.object(ai_cmd, "_load_resume_text", return_value="本地简历文本"),
	):
		result = CliRunner().invoke(
			cli,
			["--json", "--data-dir", str(tmp_path), "ai", "analyze-jd", "岗位描述", "--resume", "r"],
		)
	envelope = json.loads(result.stdout)
	assert result.exit_code == 1
	assert envelope["error"]["code"] == "AI_PARSE_ERROR"


def _write_bad_base_url(tmp_path: Path) -> Path:
	data_dir = tmp_path / "bad-config"
	(data_dir / "ai").mkdir(parents=True)
	(data_dir / "ai" / "config.json").write_text(
		json.dumps({"ai_provider": "openai", "ai_model": "gpt-4o", "ai_base_url": 123})
	)
	return data_dir


def test_ai_config_invalid_recovery_action_keeps_data_dir(tmp_path: Path) -> None:
	data_dir = _write_bad_base_url(tmp_path)
	result = CliRunner().invoke(cli, ["--json", "--data-dir", str(data_dir), "ai", "config"])
	envelope = json.loads(result.stdout)
	assert result.exit_code == 1
	recovery = str(envelope["error"]["recovery_action"])
	assert f"boss --data-dir {data_dir}" in recovery
	assert recovery == f"boss --data-dir {data_dir} ai config --base-url <值> 修正后重试"
	assert envelope["hints"]["next_actions"] == [f"boss --data-dir {data_dir} ai config --help"]


def test_ai_config_clear_base_url_ignores_bad_stored_value(tmp_path: Path) -> None:
	data_dir = _write_bad_base_url(tmp_path)
	result = CliRunner().invoke(
		cli,
		["--json", "--data-dir", str(data_dir), "ai", "config", "--provider", "openai", "--clear-base-url"],
	)
	assert result.exit_code == 0, result.stdout
	assert json.loads(result.stdout)["ok"] is True
	config = json.loads((data_dir / "ai" / "config.json").read_text())
	assert config["ai_base_url"] is None


class _TimeoutOutcome:
	def __init__(self, status: str) -> None:
		self.status = status
		self.run_id = "crawl-1"
		self.error = "超过设定时限" if status == "timeout_stopped" else ""
		self.output_paths: dict[str, Any] = {}
		self.data_dir = None

	def as_dict(self) -> dict[str, Any]:
		return {"status": self.status, "run_id": self.run_id}


class _FakeCrawlService:
	def __init__(self) -> None:
		self.calls = 0

	def create_and_run(self, *args: Any, **kwargs: Any) -> _TimeoutOutcome:
		self.calls += 1
		return _TimeoutOutcome("timeout_stopped" if self.calls == 1 else "completed")


def test_crawl_timeout_is_terminal_even_with_retry_budget(tmp_path: Path, monkeypatch: Any) -> None:
	service = _FakeCrawlService()
	monkeypatch.setattr(actions, "_crawl_service", lambda *args, **kwargs: service)
	monkeypatch.setattr(actions, "_attach_wizard_jobs", lambda data, cache, run_id: data)
	context = actions.ActionContext(
		data_dir=tmp_path, platform="zhipin", role="candidate", logger=Logger("error")
	)
	plan = WorkflowPlan(
		role="candidate", platform="zhipin", goal="crawl_start",
		inputs={"query": "后端", "city": "北京"},
		requested_steps=("crawl_start",), mode="headless",
	)
	with WorkflowStore(tmp_path) as store:
		out = WorkflowRunner(store, actions.DEFAULT_ACTIONS).run(
			plan, context, run_id="crawl-timeout", max_retries=1
		)
	assert service.calls == 1
	assert out["status"] == "failed"
	assert out["error"]["code"] == "WORKFLOW_TIMEOUT"


def test_stopped_inflight_write_renders_error_panel(tmp_path: Path, monkeypatch: Any) -> None:
	context = actions.ActionContext(
		data_dir=tmp_path, platform="zhipin", role="candidate", logger=Logger("error")
	)
	plan = WorkflowPlan(
		role="candidate", platform="zhipin", goal="greet", inputs={},
		requested_steps=("candidate_greet",), mode="headless",
	)

	def act(action_context: Any, inputs: Any, prior: Any) -> StepResult:
		action_context.workflow_control.begin_write("操作可能已生效：先用 boss chat 核对平台记录，不要自动重试")
		store.request_stop("wr-stopwrite")
		return StepResult(
			{"security_id": "s1", "job_id": "j1", "result": {"code": 0}},
			status=WorkflowStatus.FAILED,
		)

	with WorkflowStore(tmp_path) as store:
		out = WorkflowRunner(store, {"candidate_greet": act}).run(plan, context, run_id="wr-stopwrite")

	assert out["status"] == "stopped"
	assert out["error"]["replay_safe"] is False
	buffer = io.StringIO()
	monkeypatch.setattr(
		display, "console", Console(file=buffer, width=110, force_terminal=False, color_system=None)
	)
	renderer.render_run(out)
	text = buffer.getvalue()
	assert "操作未完成" in text
	assert "核对平台记录" in text
	assert "操作成功" not in text
