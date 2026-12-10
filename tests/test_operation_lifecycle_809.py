"""身份生命周期：真实本地子进程、嵌套 Click 与多轮向导；仅合成数据。"""
from __future__ import annotations

import asyncio
import json
import os
import sys
from unittest.mock import Mock

import click
import pytest
from click.testing import CliRunner

from boss_agent_cli import mcp_server
from boss_agent_cli.cli_operation import identity_for_name
from boss_agent_cli.main import cli
from boss_agent_cli.services.operation_identity import ENVELOPE_KEYS, current_identity, operation_scope


@pytest.fixture
def synthetic_process(tmp_path, monkeypatch):
	"""单一 POSIX 进程入口；输入、启动记录和结束记录都在用例私有目录。"""
	from pathlib import Path

	executable = Path(__file__).parent / "fixtures" / "operation_child.py"
	monkeypatch.setattr(mcp_server, "_BOSS_BIN", str(executable))
	monkeypatch.setenv("BOSS_TEST_OPERATION_DIR", str(tmp_path))

	def configure(**scenario):
		(tmp_path / "scenario.json").write_text(json.dumps(scenario), encoding="utf-8")
	return configure


@pytest.mark.parametrize("mode", ["timeout", "cancel", "old-risk", "new-risk"])
def test_real_local_child_interruption_and_risk_priority(tmp_path, monkeypatch, synthetic_process, mode):
	if os.name == "nt":
		pytest.skip("此测试依赖 POSIX 进程与信号语义；Windows 需独立进程验收")
	marker = tmp_path / "started.json"
	stopped = tmp_path / "stopped.json"
	synthetic_process(mode=mode)
	monkeypatch.setattr(mcp_server, "_BOSS_GLOBAL_ARGS", ["--data-dir", str(tmp_path), "--role", "candidate"])
	# 给真实 child 足够启动时间；改变宿主等待，不替换 spawn/communicate/stop。
	monkeypatch.setattr(mcp_server, "_cli_timeout", lambda args: 5.0)
	async def exercise():
		task = asyncio.create_task(mcp_server._run_boss_async("wizard", "--resume", "synthetic", may_write=True))
		if mode == "cancel":
			for _ in range(200):
				if marker.exists():
					break
				await asyncio.sleep(0.01)
			assert marker.exists(), "真实子进程必须先命中启动标记"
			task.cancel()
		return await task
	with operation_scope(identity_for_name("wizard.resume")):
		payload = asyncio.run(exercise())
	assert marker.is_file() and stopped.is_file(), payload
	started = json.loads(marker.read_text())
	assert started["argv"] == ["--json", "--data-dir", str(tmp_path), "--role", "candidate", "wizard", "--resume", "synthetic", "--timeout", "120.0"]
	with pytest.raises(ProcessLookupError):
		os.kill(started["pid"], 0)
	assert set(payload) == ENVELOPE_KEYS
	assert (payload["command"], payload["schema_version"], payload["ok"]) == ("wizard.resume", "2.0", False)
	if mode == "old-risk":
		from boss_agent_cli.display import risk_error_contract
		assert payload["error"]["code"] == "ACCOUNT_RISK"
		assert (payload["error"]["recovery_action"], payload["hints"]) == risk_error_contract("ACCOUNT_RISK")
		assert "checkpoint" not in payload["error"].get("details", {})
	elif mode == "new-risk":
		assert payload["error"]["code"] == "ACCOUNT_RISK"
		assert payload["error"]["details"] == {"checkpoint": "synthetic"}
		assert payload["error"]["recovery_action"] == "no retry"
		assert payload["hints"] == {"operator_actions": ["stop"]}
	else:
		assert payload["error"]["code"] == ("WORKFLOW_STOPPED" if mode == "cancel" else "WORKFLOW_TIMEOUT")
		assert payload["error"]["details"]["outcome_unknown"] is True
		assert payload["error"]["details"]["replay_safe"] is False
		assert payload["error"]["details"]["checkpoint_result"]["data"]["run_id"] == "synthetic-child-checkpoint"
	assert current_identity() is None


def test_real_sdk_and_actual_child_launch_preserve_seven_keys(tmp_path, monkeypatch):
	from pathlib import Path
	from mcp.types import CallToolRequestParams

	entry = Path(sys.executable).parent / ("boss.exe" if os.name == "nt" else "boss")
	assert entry.is_file()
	monkeypatch.setattr(mcp_server, "_BOSS_BIN", str(entry))
	monkeypatch.setattr(mcp_server, "_BOSS_GLOBAL_ARGS", ["--data-dir", str(tmp_path)])
	for args in ({"action": "get", "key": "log_level"}, {"action": "get"}):
		request = CallToolRequestParams(name="boss_config", arguments=args)
		wire = json.loads(asyncio.run(mcp_server.call_tool(None, request)).model_dump_json(by_alias=True))
		payload = json.loads(wire["content"][0]["text"])
		assert set(payload) == ENVELOPE_KEYS
		assert (payload["schema_version"], payload["command"]) == ("2.0", "config.get")
		assert payload["ok"] is ("key" in args)
		assert wire["isError"] is (not payload["ok"])
		if not payload["ok"]:
			assert payload["error"]["code"] == "INVALID_PARAM"
		assert current_identity() is None


def test_launch_root_rejection_and_unsent_spawn_keep_original_evidence(tmp_path, monkeypatch):
	monkeypatch.setattr(mcp_server, "_BOSS_GLOBAL_ARGS", ["--unknown", "hr"])
	payload = mcp_server._cli_failure(("hr", "jobs", "list"), "INVALID_PARAM", "synthetic")
	assert payload["command"] == "boss"
	monkeypatch.setattr(mcp_server, "_BOSS_GLOBAL_ARGS", [])
	monkeypatch.setattr(mcp_server, "_BOSS_BIN", str(tmp_path / "missing-executable"))
	payload = asyncio.run(mcp_server._run_boss_async("hr", "jobs", "list", may_write=True))
	assert payload["command"] == "hr.jobs.list"
	assert payload["ok"] is False
	assert payload["error"]["details"]["outcome_unknown"] is False
	assert payload["error"]["details"]["replay_safe"] is True


def test_nested_cli_help_version_and_exception_restore_outer_scope(tmp_path, monkeypatch):
	outer = identity_for_name("hr.reply")
	with operation_scope(outer):
		for args in (("--help",), ("--version",), ("config", "get"), ("cities",)):
			result = CliRunner().invoke(cli, ["--data-dir", str(tmp_path), *args])
			assert current_identity() is outer
			assert result.exit_code in (0, 1)
		if result.exit_code == 0:
			assert json.loads(result.stdout)["command"] == "cities"
	assert current_identity() is None
	assert cli.context_class is not click.Context


def test_interactive_round_scope_only_after_choice_and_resets(tmp_path, monkeypatch):
	from boss_agent_cli.commands import wizard
	from boss_agent_cli.wizard.prompts import WizardControl
	from boss_agent_cli.wizard.store import WorkflowStore
	from boss_agent_cli.wizard.prompts import WizardCancelled
	from boss_agent_cli.wizard.preflight import GATE_LOCAL_ONLY

	monkeypatch.setattr("boss_agent_cli.wizard.preflight.ensure_login", lambda ctx: GATE_LOCAL_ONLY)
	seen = []
	choices = iter([WizardControl(action="status", run_id="missing"), WizardControl(action="stop", run_id="missing"), WizardControl(action="resume", run_id="missing"), WizardControl(action="retry", run_id="missing")])
	def choose(**kwargs):
		seen.append(("menu", current_identity().name))
		try:
			return next(choices)
		except StopIteration:
			raise WizardCancelled()
	def rendered(**kwargs):
		seen.append(("error", current_identity().name))
	monkeypatch.setattr(wizard, "collect_wizard_input", choose)
	monkeypatch.setattr(wizard, "render_error", rendered)
	monkeypatch.setattr(wizard, "render_cancelled", Mock())
	monkeypatch.setattr(wizard, "ask_continue_session", lambda **kwargs: True)
	ctx = click.Context(cli, obj={"data_dir": tmp_path, "role": "candidate", "platform": "zhipin"})
	with operation_scope(identity_for_name("wizard")), WorkflowStore(tmp_path) as store:
		wizard._run_interactive_session(ctx, store, timeout_seconds=None, max_retries=0)
		assert current_identity().name == "wizard"
	assert seen == [("menu", "wizard"), ("error", "wizard.status"), ("menu", "wizard"), ("error", "wizard.stop"), ("menu", "wizard"), ("error", "wizard.resume"), ("menu", "wizard"), ("error", "wizard.resume"), ("menu", "wizard")]
	assert current_identity() is None


def test_interactive_new_runs_keep_scope_through_real_runner_and_persistence(tmp_path, monkeypatch):
	from boss_agent_cli.commands import wizard
	from boss_agent_cli.wizard.models import WizardInput
	from boss_agent_cli.wizard.preflight import GATE_LOCAL_ONLY
	from boss_agent_cli.wizard.prompts import WizardCancelled
	from boss_agent_cli.wizard.store import WorkflowStore

	menus, rendered, events = [], [], []
	choices = iter([WizardInput(role="candidate", platform="zhipin", goal=goal, inputs={}, mode="tty") for goal in ("shortlist", "resumes")])
	def choose(**kwargs):
		menus.append(current_identity().name)
		try:
			return next(choices)
		except StopIteration:
			raise WizardCancelled()
	monkeypatch.setattr("boss_agent_cli.wizard.preflight.ensure_login", lambda ctx: GATE_LOCAL_ONLY)
	monkeypatch.setattr(wizard, "_is_interactive", lambda ctx: True)
	monkeypatch.setattr(wizard, "collect_wizard_input", choose)
	monkeypatch.setattr(wizard, "render_run", lambda run, **kwargs: rendered.append((current_identity().name, run["status"])))
	monkeypatch.setattr(wizard, "render_event", lambda *args, **kwargs: events.append(current_identity().name))
	monkeypatch.setattr(wizard, "render_cancelled", Mock())
	monkeypatch.setattr(wizard, "ask_continue_session", lambda **kwargs: True)
	monkeypatch.setattr(wizard, "collect_result_follow_up", lambda *args, **kwargs: None)
	monkeypatch.setattr(wizard, "collect_entity_follow_up", lambda *args, **kwargs: None)
	result = CliRunner().invoke(cli, ["--data-dir", str(tmp_path), "wizard"])
	assert result.exit_code == 0, result.output
	assert menus == ["wizard", "wizard", "wizard"]
	assert rendered == [("wizard.run", "completed"), ("wizard.run", "completed")]
	assert events and set(events) == {"wizard.run"}
	with WorkflowStore(tmp_path) as store:
		runs = store.list_recent()
		assert len(runs) == 2 and {run["goal"] for run in runs} == {"shortlist", "resumes"}
		assert all(run["status"] == "completed" for run in runs)
	assert current_identity() is None


def test_direct_make_context_rejection_does_not_create_invocation_scope():
	assert current_identity() is None
	for command, args in ((cli, ["--unknown"]), (cli.commands["config"].commands["get"], [])):
		with pytest.raises(click.ClickException):
			command.make_context(command.name, args)
		assert current_identity() is None


def test_args_none_and_nonstandalone_exception_restore_scope(tmp_path, monkeypatch):
	monkeypatch.setattr(sys, "argv", ["boss", "--data-dir", str(tmp_path), "--role", "invalid", "config", "get", "log_level"])
	outer = identity_for_name("status")
	with operation_scope(outer), pytest.raises(click.BadParameter):
		try:
			cli.main(args=None, standalone_mode=False)
		finally:
			assert current_identity() is outer
	assert current_identity() is None


@pytest.mark.parametrize(("tool", "arguments", "globals_", "expected"), [
	("boss_hr_jobs", {}, [], "hr.jobs.list"),
	("boss_hr_jobs", {}, ["--unknown", "hr"], "boss"),
	("boss_wizard", {"action": "resume", "run_id": "synthetic"}, [], "wizard.resume"),
])
def test_actual_launch_scope_overrides_plan_when_host_rejects(monkeypatch, tool, arguments, globals_, expected):
	from mcp.types import CallToolRequestParams

	monkeypatch.setattr(mcp_server, "_BOSS_GLOBAL_ARGS", globals_)
	seen = []
	async def launch(*args, may_write):
		seen.append((args, current_identity().name))
		assert mcp_server._launch_identity(mcp_server._async_launch_args(args)).name == expected
		return {"ok": False, "schema_version": "2.0", "command": "unregistered-synthetic", "data": None,
			"pagination": None, "error": {"code": "ACTION_UNCONFIRMED", "recoverable": False,
			"recovery_action": "synthetic", "details": {"outcome_unknown": True, "replay_safe": False, "value": b"synthetic"}}, "hints": None}
	monkeypatch.setattr(mcp_server, "_run_boss_async", launch)
	result = asyncio.run(mcp_server.call_tool(None, CallToolRequestParams(name=tool, arguments=arguments)))
	payload = json.loads(result.content[0].text)
	assert len(seen) == 1 and seen[0][1] == expected
	assert payload["command"] == expected and payload["schema_version"] == "2.0"
	assert result.is_error is True and payload["ok"] is False
	assert payload["error"]["code"] == "INTERNAL_ERROR"
	assert payload["error"]["details"] == {"outcome_unknown": True, "replay_safe": False}
	assert current_identity() is None


@pytest.mark.parametrize(("tool", "arguments", "globals_", "expected", "child_name", "schema", "code", "accepted"), [
	("boss_config", {"action": "get", "key": "log_level"}, [], "config.get", "config.get", "2.0", None, True),
	("boss_config", {"action": "get", "key": "log_level"}, [], "config.get", "cities", "2.0", None, False),
	("boss_config", {"action": "get", "key": "log_level"}, [], "config.get", "hr.reply", "2.0", "AUTH_REQUIRED", False),
	("boss_config", {"action": "get", "key": "log_level"}, [], "config.get", "hr.reply", "2.0", "INVALID_PARAM", False),
	("boss_config", {"action": "get", "key": "log_level"}, [], "config.get", "config.get", "2.0", "AUTH_REQUIRED", True),
	("boss_config", {"action": "get", "key": "log_level"}, [], "config.get", "config", "2.0", "INVALID_PARAM", True),
	("boss_config", {"action": "get", "key": "log_level"}, ["--role", "invalid"], "config.get", "boss", "2.0", "INVALID_PARAM", True),
	("boss_hr_jobs", {}, [], "hr.jobs.list", "hr.jobs", "2.0", "INVALID_PARAM", True),
	("boss_hr_jobs", {}, [], "hr.jobs.list", "hr", "2.0", "INVALID_PARAM", True),
	("boss_hr_jobs", {}, [], "hr.jobs.list", "hr.jobs", "2.0", "AUTH_REQUIRED", False),
	("boss_hr_jobs", {}, [], "hr.jobs.list", "config", "2.0", "INVALID_PARAM", False),
	("boss_hr_jobs", {}, ["--unknown", "hr"], "boss", "hr.jobs.list", "2.0", None, False),
	("boss_hr_jobs", {}, ["--unknown", "hr"], "boss", "boss", "2.0", "INVALID_PARAM", True),
	("boss_wizard", {"action": "resume", "run_id": "synthetic"}, [], "wizard.resume", "wizard.run", "2.0", None, False),
	("boss_wizard", {"action": "resume", "run_id": "synthetic"}, [], "wizard.resume", "wizard.resume", "2.0", None, True),
	("boss_wizard", {"action": "resume", "run_id": "synthetic"}, [], "wizard.resume", "wizard", "2.0", "INVALID_PARAM", True),
	("boss_hr_resume", {"geek_id": "synthetic", "job_id": "synthetic", "security_id": "synthetic"}, [], "hr.resume.show", "hr.resume.exchange", "2.0", None, False),
	("boss_hr_resume", {"geek_id": "synthetic", "job_id": "synthetic", "security_id": "synthetic"}, [], "hr.resume.show", "hr.resume", "2.0", "INVALID_PARAM", True),
	("boss_config", {"action": "get", "key": "log_level"}, [], "config.get", "config", "2.0", None, False),
	("boss_config", {"action": "get", "key": "log_level"}, [], "config.get", "config.get", "1.0", None, False),
	("boss_config", {"action": "get", "key": "log_level"}, [], "config.get", "config.get", "99.0", None, False),
	("boss_config", {"action": "get", "key": "log_level"}, [], "config.get", "legacy-risk", "1.0", "ACCOUNT_RISK", True),
	("boss_hr_jobs", {}, [], "hr.jobs.list", "cities", "99.0", "ENVIRONMENT_RISK", True),
	("boss_wizard", {"action": "resume", "run_id": "synthetic"}, [], "wizard.resume", "cities", "2.0", "ACCOUNT_RISK", True),
])
def test_child_request_attribution_through_real_parser_handler_sdk(monkeypatch, tool, arguments, globals_, expected, child_name, schema, code, accepted):
	from mcp.types import CallToolRequestParams

	monkeypatch.setattr(mcp_server, "_BOSS_GLOBAL_ARGS", globals_)
	child = {"ok": code is None, "schema_version": schema, "command": child_name,
		"data": {"synthetic": "child"} if code is None else None, "pagination": None,
		"error": None if code is None else {"code": code, "message": "synthetic", "recoverable": False,
			"recovery_action": "synthetic stop", "details": {"request_sent": False, "checkpoint": "synthetic"}},
		"hints": {"operator_actions": ["synthetic stop"]} if code else None}
	counts = {"launch_boundary": 0, "parse_cli_output": 0, "serialize_tool_result": 0, "scope": 0}
	original_parse, original_serialize = mcp_server._parse_cli_output, mcp_server._serialize_tool_result
	def parse(*args, **kwargs):
		counts["parse_cli_output"] += 1
		return original_parse(*args, **kwargs)
	def serialize(*args, **kwargs):
		counts["serialize_tool_result"] += 1
		return original_serialize(*args, **kwargs)
	async def launch(*args, may_write):
		counts["launch_boundary"] += 1
		counts["scope"] += current_identity().name == expected
		launch_args = mcp_server._async_launch_args(args)
		assert mcp_server._launch_identity(launch_args).name == expected
		return mcp_server._parse_cli_output(launch_args, json.dumps(child), "", returncode=0 if code is None else 1, may_write=may_write)
	monkeypatch.setattr(mcp_server, "_parse_cli_output", parse)
	monkeypatch.setattr(mcp_server, "_serialize_tool_result", serialize)
	monkeypatch.setattr(mcp_server, "_run_boss_async", launch)
	result = asyncio.run(mcp_server.call_tool(None, CallToolRequestParams(name=tool, arguments=arguments)))
	wire = json.loads(result.model_dump_json(by_alias=True))
	payload = json.loads(wire["content"][0]["text"])
	assert counts == {"launch_boundary": 1, "parse_cli_output": 1, "serialize_tool_result": 1, "scope": 1}
	assert current_identity() is None
	assert set(payload) == ENVELOPE_KEYS and wire["isError"] is (not payload["ok"])
	if accepted:
		if code in ("ACCOUNT_RISK", "ENVIRONMENT_RISK"):
			from boss_agent_cli.display import risk_error_contract
			assert (payload["schema_version"], payload["command"]) == ("2.0", expected)
			assert payload["error"]["code"] == code and payload["error"]["recoverable"] is False
			assert (payload["error"]["recovery_action"], payload["hints"]) == risk_error_contract(code)
			assert payload["data"] is None and payload["pagination"] is None
			assert "checkpoint" not in payload["error"].get("details", {})
			assert "request_sent" not in payload["error"].get("details", {})
		else:
			assert payload == child
	else:
		assert payload["ok"] is False and payload["command"] == expected
		assert payload["error"]["code"] == "CLI_ERROR"
		may_write = mcp_server._tool_may_write(tool, arguments)
		assert payload["error"]["details"] == {"outcome_unknown": may_write, "replay_safe": not may_write}
		assert "request_sent" not in payload["error"]["details"]


@pytest.mark.skipif(os.name == "nt", reason="本测试依赖 POSIX 进程语义；Windows 需独立进程验收")
@pytest.mark.parametrize("tool, arguments, expected", [
	("boss_config", {"action": "get", "key": "log_level"}, "config.get"),
	("boss_hr_jobs", {}, "hr.jobs.list"),
	("boss_wizard", {"action": "resume", "run_id": "synthetic"}, "wizard.resume"),
])
@pytest.mark.parametrize("child_error", [False, True])
def test_real_child_unrelated_result_rejected_once(tmp_path, monkeypatch, tool, arguments, expected, child_error, synthetic_process):
	from mcp.types import CallToolRequestParams

	marker = tmp_path / "started.jsonl"
	finished = tmp_path / "finished.json"
	payload = {"ok": not child_error, "schema_version": "2.0", "command": "cities",
		"data": {"synthetic": "child"} if not child_error else None, "pagination": None,
		"error": {"code": "INVALID_PARAM", "message": "synthetic", "recoverable": False,
			"recovery_action": "synthetic", "details": {"request_sent": False}} if child_error else None, "hints": None}
	synthetic_process(mode="fixed", payload=payload)
	monkeypatch.setattr(mcp_server, "_BOSS_GLOBAL_ARGS", ["--data-dir", str(tmp_path), "--role", "candidate"])
	original_parse, original_serialize = mcp_server._parse_cli_output, mcp_server._serialize_tool_result
	counts = {"parse": 0, "serialize": 0, "scope": 0}
	observed = []
	def parse(args, stdout, stderr, **kwargs):
		counts["parse"] += 1
		counts["scope"] += current_identity().name == expected
		observed.append((args, kwargs["returncode"], json.loads(stdout)))
		return original_parse(args, stdout, stderr, **kwargs)
	def serialize(*args, **kwargs):
		counts["serialize"] += 1
		return original_serialize(*args, **kwargs)
	monkeypatch.setattr(mcp_server, "_parse_cli_output", parse)
	monkeypatch.setattr(mcp_server, "_serialize_tool_result", serialize)
	# 保留真实 _run_boss_async、spawn、communicate 和 OS 退出回收。
	result = asyncio.run(mcp_server.call_tool(None, CallToolRequestParams(name=tool, arguments=arguments)))
	wire = json.loads(result.model_dump_json(by_alias=True))
	actual = json.loads(wire["content"][0]["text"])
	started = [json.loads(line) for line in marker.read_text().splitlines()]
	assert len(started) == 1 and finished.is_file()
	args = mcp_server._async_launch_args(tuple(mcp_server._build_args(tool, arguments)))
	assert started[0]["argv"] == ["--json", "--data-dir", str(tmp_path), "--role", "candidate", *args]
	assert json.loads(finished.read_text()) == {"exit": int(child_error)}
	assert observed == [(args, int(child_error), payload)]
	assert counts == {"parse": 1, "serialize": 1, "scope": 1}
	with pytest.raises(ProcessLookupError):
		os.kill(started[0]["pid"], 0)
	assert actual["ok"] is False and wire["isError"] is True
	assert actual["command"] == expected and actual["error"]["code"] == "CLI_ERROR"
	may_write = mcp_server._tool_may_write(tool, arguments)
	assert actual["error"]["details"] == {"outcome_unknown": may_write, "replay_safe": not may_write}
	assert current_identity() is None
