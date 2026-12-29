"""wizard 自由输入与本地配置边界必须在产生平台请求 / 本地写入之前失败（Issue #1330）。"""

from types import SimpleNamespace
from typing import Any, cast

import pytest

import boss_agent_cli.wizard.actions as actions
from boss_agent_cli.output import Logger
from boss_agent_cli.search_filters import match_all_welfare, resolve_welfare_keywords
from boss_agent_cli.wizard.actions import (
	ActionContext,
	DEFAULT_ACTIONS,
	execute_candidate_search,
)
from boss_agent_cli.wizard.models import WorkflowInputError, WorkflowPlan
from boss_agent_cli.wizard.runner import WorkflowActionError, WorkflowRunner
from boss_agent_cli.wizard.store import WorkflowStore


def _context(tmp_path, *, config: Any = None):
	return ActionContext(
		data_dir=tmp_path,
		platform="zhipin",
		role="candidate",
		logger=Logger(),
		config=config,
	)


def _search_must_not_run(*args, **kwargs):
	raise AssertionError("平台搜索不应在参数校验失败时被调用")


@pytest.mark.parametrize("raw_params", ["oops", ["a"], 123])
def test_candidate_search_rejects_non_mapping_raw_params(raw_params):
	with pytest.raises(WorkflowInputError) as exc_info:
		execute_candidate_search(
			None,
			None,
			None,
			{"query": "go", "raw_params": raw_params},
			pipeline=_search_must_not_run,
		)
	assert "raw_params" in str(exc_info.value)


def test_candidate_search_accepts_missing_or_null_raw_params():
	sentinel = object()
	assert (
		execute_candidate_search(
			None, None, None, {"query": "go", "raw_params": None}, pipeline=lambda *a, **k: sentinel
		)
		is sentinel
	)
	assert (
		execute_candidate_search(None, None, None, {"query": "go"}, pipeline=lambda *a, **k: sentinel)
		is sentinel
	)


def test_export_rejects_bad_format_before_search(tmp_path, monkeypatch):
	monkeypatch.setattr(actions, "execute_candidate_search", _search_must_not_run)
	with pytest.raises(WorkflowActionError) as exc_info:
		DEFAULT_ACTIONS["candidate_export"](_context(tmp_path), {"query": "go", "format": "xml"}, {})
	assert exc_info.value.code == "INVALID_PARAM"


def test_export_rejects_directory_output_before_search(tmp_path, monkeypatch):
	monkeypatch.setattr(actions, "execute_candidate_search", _search_must_not_run)
	output_dir = tmp_path / "out"
	output_dir.mkdir()
	with pytest.raises(WorkflowActionError) as exc_info:
		DEFAULT_ACTIONS["candidate_export"](
			_context(tmp_path), {"query": "go", "output": str(output_dir)}, {}
		)
	assert exc_info.value.code == "INVALID_PARAM"
	assert "目录" in str(exc_info.value)


def test_export_rejects_non_string_output_before_search(tmp_path, monkeypatch):
	monkeypatch.setattr(actions, "execute_candidate_search", _search_must_not_run)
	with pytest.raises(WorkflowActionError) as exc_info:
		DEFAULT_ACTIONS["candidate_export"](_context(tmp_path), {"query": "go", "output": ["x"]}, {})
	assert exc_info.value.code == "INVALID_PARAM"
	assert "output" in str(exc_info.value)


def test_candidate_search_invalid_active_is_not_retried_or_sent(tmp_path):
	action_calls = 0
	platform_calls = 0

	def candidate_factory(*args, **kwargs):
		nonlocal platform_calls
		platform_calls += 1
		raise AssertionError("非法 active 不应构造平台")

	def action(context, inputs, prior):
		nonlocal action_calls
		action_calls += 1
		return DEFAULT_ACTIONS["candidate_search"](context, inputs, prior)

	context = ActionContext(
		data_dir=tmp_path,
		platform="zhipin",
		role="candidate",
		logger=Logger(),
		candidate_factory=candidate_factory,
	)
	plan = WorkflowPlan(
		role="candidate",
		platform="zhipin",
		goal="job_search",
		inputs={"query": "Python", "active": "not-a-level"},
		requested_steps=("candidate_search",),
		mode="headless",
	)

	with WorkflowStore(tmp_path) as store:
		run = WorkflowRunner(store, {"candidate_search": action}).run(
			plan, context, run_id="invalid-active", max_retries=2
		)

	assert run["status"] == "failed"
	assert run["error"]["code"] == "INVALID_PARAM"
	assert run["error"]["recoverable"] is False
	assert action_calls == 1
	assert platform_calls == 0


def test_candidate_search_unencodable_query_is_nonrecoverable_invalid_param():
	with pytest.raises(WorkflowActionError) as exc_info:
		execute_candidate_search(
			None, None, None, {"query": "\udcff"}, pipeline=_search_must_not_run
		)

	assert exc_info.value.code == "INVALID_PARAM"
	assert exc_info.value.recoverable is False


@pytest.mark.parametrize("inputs", [{"query": "Python", "welfare": [123]}, {"query": "Python", "sort": "bogus"}])
def test_candidate_search_deterministic_invalid_inputs_are_not_retried_or_sent(tmp_path, inputs):
	action_calls = 0
	platform_calls = 0

	def candidate_factory(*args, **kwargs):
		nonlocal platform_calls
		platform_calls += 1
		raise AssertionError("确定性非法输入不应构造平台")

	def action(context, action_inputs, prior):
		nonlocal action_calls
		action_calls += 1
		return DEFAULT_ACTIONS["candidate_search"](context, action_inputs, prior)

	context = ActionContext(
		data_dir=tmp_path,
		platform="zhipin",
		role="candidate",
		logger=Logger(),
		candidate_factory=candidate_factory,
	)
	plan = WorkflowPlan(
		role="candidate",
		platform="zhipin",
		goal="job_search",
		inputs=inputs,
		requested_steps=("candidate_search",),
		mode="headless",
	)

	with WorkflowStore(tmp_path) as store:
		run = WorkflowRunner(store, {"candidate_search": action}).run(
			plan, context, run_id="deterministic-invalid", max_retries=2
		)

	assert run["status"] == "failed"
	assert run["error"]["code"] == "INVALID_PARAM"
	assert run["error"]["recoverable"] is False
	assert action_calls == 1
	assert platform_calls == 0


@pytest.mark.parametrize(
	"inputs",
	[
		{"preset": "bad-\udcff"},
		{"search_url": "not-a-url"},
	],
)
def test_candidate_search_invalid_source_is_not_retried_or_sent(tmp_path, inputs):
	action_calls = 0
	platform_calls = 0

	def candidate_factory(*args, **kwargs):
		nonlocal platform_calls
		platform_calls += 1
		raise AssertionError("非法搜索来源不应构造平台")

	def action(context, action_inputs, prior):
		nonlocal action_calls
		action_calls += 1
		return DEFAULT_ACTIONS["candidate_search"](context, action_inputs, prior)

	context = ActionContext(
		data_dir=tmp_path,
		platform="zhipin",
		role="candidate",
		logger=Logger(),
		candidate_factory=candidate_factory,
	)
	plan = WorkflowPlan(
		role="candidate",
		platform="zhipin",
		goal="job_search",
		inputs=inputs,
		requested_steps=("candidate_search",),
		mode="headless",
	)

	with WorkflowStore(tmp_path) as store:
		run = WorkflowRunner(store, {"candidate_search": action}).run(
			plan, context, run_id="invalid-search-source", max_retries=2
		)

	assert run["status"] == "failed"
	assert run["error"]["code"] == "INVALID_PARAM"
	assert run["error"]["recoverable"] is False
	assert action_calls == 1
	assert platform_calls == 0


def test_ai_assist_invalid_resume_is_not_retried_or_sent(tmp_path, monkeypatch):
	action_calls = 0
	ai_calls = 0

	def ai_service(*args, **kwargs):
		nonlocal ai_calls
		ai_calls += 1
		raise AssertionError("非法简历名不应构造 AI 服务")

	monkeypatch.setattr(actions, "AIService", ai_service)

	def action(context, action_inputs, prior):
		nonlocal action_calls
		action_calls += 1
		return DEFAULT_ACTIONS["ai_assist"](context, action_inputs, prior)

	context = _context(tmp_path)
	plan = WorkflowPlan(
		role="candidate",
		platform="zhipin",
		goal="ai_assist",
		inputs={"resume": "a" * 300, "prompt": "优化"},
		requested_steps=("ai_assist",),
		mode="headless",
	)

	with WorkflowStore(tmp_path) as store:
		run = WorkflowRunner(store, {"ai_assist": action}).run(
			plan, context, run_id="invalid-resume-name", max_retries=2
		)

	assert run["status"] == "failed"
	assert run["error"]["code"] == "INVALID_PARAM"
	assert run["error"]["recoverable"] is False
	assert action_calls == 1
	assert ai_calls == 0


@pytest.mark.parametrize(
	"action_name, inputs",
	[
		("recruiter_reply", {"friend_id": 42, "message": "bad-\udcff"}),
		("recruiter_resume", {"geek_id": "geek-\udcff", "job_id": "job-1"}),
	],
)
def test_recruiter_unencodable_inputs_are_not_retried_or_sent(tmp_path, action_name, inputs):
	action_calls = 0
	platform_calls = 0

	def recruiter_factory(*args, **kwargs):
		nonlocal platform_calls
		platform_calls += 1
		raise AssertionError("不可编码招聘者输入不应构造平台")

	def action(context, action_inputs, prior):
		nonlocal action_calls
		action_calls += 1
		return DEFAULT_ACTIONS[action_name](context, action_inputs, prior)

	context = ActionContext(
		data_dir=tmp_path,
		platform="zhipin",
		role="recruiter",
		logger=Logger(),
		recruiter_factory=recruiter_factory,
	)
	plan = WorkflowPlan(
		role="recruiter",
		platform="zhipin",
		goal=action_name,
		inputs=inputs,
		requested_steps=(action_name,),
		mode="headless",
	)

	with WorkflowStore(tmp_path) as store:
		run = WorkflowRunner(store, {action_name: action}).run(
			plan, context, run_id=f"unencodable-{action_name}", max_retries=2
		)

	assert run["status"] == "failed"
	assert run["error"]["code"] == "INVALID_PARAM"
	assert run["error"]["recoverable"] is False
	assert action_calls == 1
	assert platform_calls == 0


def test_export_rejects_blocked_parent_before_search(tmp_path, monkeypatch):
	monkeypatch.setattr(actions, "execute_candidate_search", _search_must_not_run)
	blocker = tmp_path / "blocker"
	blocker.write_text("not a directory", encoding="utf-8")
	with pytest.raises(WorkflowActionError) as exc_info:
		DEFAULT_ACTIONS["candidate_export"](
			_context(tmp_path), {"query": "go", "output": str(blocker / "result.json")}, {}
		)
	assert exc_info.value.code == "LOCAL_IO_ERROR"


def test_crawl_start_rejects_non_mapping_crawl_config(tmp_path):
	with pytest.raises(WorkflowActionError) as exc_info:
		DEFAULT_ACTIONS["crawl_start"](
			_context(tmp_path, config={"crawl": "oops"}), {"city": "北京"}, {}
		)
	assert exc_info.value.code == "CONFIG_INVALID"
	assert exc_info.value.recoverable is True
	assert exc_info.value.auto_retry is False
	assert "config reset crawl" in exc_info.value.recovery_action
	assert str(tmp_path.resolve()) in exc_info.value.recovery_action


def test_crawl_start_rejects_non_mapping_config(tmp_path):
	with pytest.raises(WorkflowActionError) as exc_info:
		DEFAULT_ACTIONS["crawl_start"](
			_context(tmp_path, config=cast(Any, ["oops"])), {"city": "北京"}, {}
		)
	assert exc_info.value.code == "CONFIG_INVALID"
	assert exc_info.value.recoverable is True
	assert exc_info.value.auto_retry is False
	assert "config.json" in exc_info.value.recovery_action


def _capture_welfare_conditions(**inputs: Any) -> list[tuple[str, list[str]]] | None:
	"""跑一次 execute_candidate_search，返回传进 pipeline 的 welfare_conditions。"""
	captured: dict[str, Any] = {}
	sentinel = SimpleNamespace(items=[], has_more=False, has_more_reported=False, total=0)

	def pipeline(platform, cache, logger, **kwargs):
		captured.update(kwargs)
		return sentinel

	execute_candidate_search(None, None, None, {"query": "go", **inputs}, pipeline=pipeline)
	return cast("list[tuple[str, list[str]]] | None", captured["welfare_conditions"])


def test_candidate_search_normalizes_welfare_condition_labels():
	"""文档示例 ["双休"] 必须归一成 (label, keywords)，不能按单字透传（Issue #1383）。"""
	assert _capture_welfare_conditions(welfare_conditions=["双休"]) == [
		("双休", resolve_welfare_keywords("双休"))
	]


@pytest.mark.parametrize("labels", [["五险一金"], ["双休", "五险一金"]])
def test_candidate_search_multi_welfare_conditions_use_normalized_pairs(labels):
	"""多条件列表在真实 pipeline 的 match_all_welfare 解包处不再抛 ValueError。"""
	captured: dict[str, Any] = {}

	def pipeline(platform, cache, logger, **kwargs):
		captured.update(kwargs)
		# 真实 pipeline 会在 match_all_welfare 里按 (label, keywords) 解包；归一后
		# 这里必须能直接消费，而不是把字符串拆成单字或抛 ValueError。
		results = match_all_welfare(kwargs["welfare_conditions"], labels, "")
		assert results == [f"{label}(标签)" for label in labels]
		return SimpleNamespace(items=[], has_more=False, has_more_reported=False, total=0)

	execute_candidate_search(None, None, None, {"query": "go", "welfare_conditions": labels}, pipeline=pipeline)
	assert captured["welfare_conditions"] == [(label, resolve_welfare_keywords(label)) for label in labels]


def test_candidate_search_accepts_legacy_welfare_pair_shape():
	assert _capture_welfare_conditions(welfare_conditions=[["双休", ["周末双休", "五天工作制"]]]) == [
		("双休", ["周末双休", "五天工作制"])
	]


@pytest.mark.parametrize(
	"raw",
	[
		{"双休": ["周末双休"]},
		3,
		[1],
		[["x"]],
		"双休",
		[["双休", [1]]],
		[[" ", ["周末双休"]]],
	],
)
def test_candidate_search_rejects_malformed_welfare_conditions(raw):
	with pytest.raises(WorkflowActionError) as exc_info:
		execute_candidate_search(
			None, None, None, {"query": "go", "welfare_conditions": raw}, pipeline=_search_must_not_run
		)
	assert exc_info.value.code == "INVALID_PARAM"
	message = str(exc_info.value)
	assert "welfare_conditions" in message
	assert "字符串数组" in message
	assert "[[标签, [关键词...]], ...]" in message


def test_welfare_and_welfare_conditions_are_equivalent():
	assert _capture_welfare_conditions(welfare="双休") == _capture_welfare_conditions(
		welfare_conditions=["双休"]
	)
	assert _capture_welfare_conditions(welfare="双休") == [
		("双休", resolve_welfare_keywords("双休"))
	]
	assert _capture_welfare_conditions(welfare="双休,五险一金") == _capture_welfare_conditions(
		welfare_conditions=["双休", "五险一金"]
	)
