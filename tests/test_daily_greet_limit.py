"""本地每日打招呼上限（daily_greet_limit）测试。

全部离线：登录态与平台走 mock，缓存使用临时目录里的真实 SQLite。
覆盖配置默认/校验、本地日边界与共享计数、单条 greet 拦截、batch-greet
额度截断与 skipped、dry-run 例外、错误信封字段与错误码登记。
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from click.testing import CliRunner

from boss_agent_cli.cache.store import CacheStore
from boss_agent_cli.commands import stats as stats_module
from boss_agent_cli.config import DEFAULTS, validate_request_config
from boss_agent_cli.main import cli
from boss_agent_cli.schema.error_codes import ERROR_CODES
from boss_agent_cli.services.local_day import count_greeted_since, local_day_start_ts

ENVELOPE_KEYS = {"ok", "schema_version", "command", "data", "pagination", "error", "hints"}


def _write_config(tmp_path: Path, **values: Any) -> None:
	cfg = {"operating_mode": "research", **values}
	(tmp_path / "config.json").write_text(json.dumps(cfg), encoding="utf-8")


def _seed_greet(tmp_path: Path, security_id: str = "sec_old", job_id: str = "job_old") -> None:
	with CacheStore(tmp_path / "cache" / "boss_agent.db") as cache:
		cache.record_greet(security_id, job_id, account="")


def _job(job_id: str, title: str = "Go 开发") -> dict[str, Any]:
	return {
		"encryptJobId": job_id,
		"securityId": f"sec_{job_id}",
		"jobName": title,
		"brandName": "演示公司",
		"salaryDesc": "20K-30K",
		"cityName": "北京",
		"jobExperience": "3-5年",
		"jobDegree": "本科",
	}


def _platform(jobs: list[dict[str, Any]] | None = None) -> MagicMock:
	platform = MagicMock()
	platform.__enter__ = lambda self: self
	platform.__exit__ = lambda self, *args: None
	platform.name = "zhipin"
	platform.is_success.return_value = True
	platform.unwrap_data.side_effect = lambda payload: payload.get("zpData", payload)
	platform.search_jobs.return_value = {"code": 0, "zpData": {"jobList": jobs or []}}
	platform.greet.return_value = {"code": 0, "zpData": {}}
	return platform


def _invoke_greet(
	tmp_path: Path, *args: str
) -> tuple[Any, dict[str, Any], MagicMock, MagicMock]:
	platform = _platform()
	with (
		patch("boss_agent_cli.commands.greet.AuthManager"),
		patch("boss_agent_cli.commands.greet.get_platform_instance") as factory,
	):
		factory.return_value.__enter__ = lambda self: platform
		factory.return_value.__exit__ = lambda self, *args: None
		result = CliRunner().invoke(cli, ["--json", "--data-dir", str(tmp_path), *args])
	return result, json.loads(result.output), platform, factory


def _invoke_batch(
	tmp_path: Path, jobs: list[dict[str, Any]], *args: str
) -> tuple[Any, dict[str, Any], MagicMock]:
	platform = _platform(jobs)
	with (
		patch("boss_agent_cli.commands.greet.AuthManager"),
		patch("boss_agent_cli.commands.greet.get_platform_instance") as factory,
		patch("boss_agent_cli.commands.greet.time.sleep"),
	):
		factory.return_value.__enter__ = lambda self: platform
		factory.return_value.__exit__ = lambda self, *args: None
		result = CliRunner().invoke(cli, ["--json", "--data-dir", str(tmp_path), *args])
	return result, json.loads(result.output), platform


# ── 配置默认值与校验 ─────────────────────────────────────────


def test_daily_greet_limit_defaults_to_zero_unlimited() -> None:
	assert DEFAULTS["daily_greet_limit"] == 0
	validate_request_config(dict(DEFAULTS))


@pytest.mark.parametrize("value", [-1, True, False, 1.5, "3", None, [1]])
def test_validate_request_config_rejects_invalid_daily_greet_limit(value: Any) -> None:
	with pytest.raises(ValueError, match="daily_greet_limit 必须是非负整数"):
		validate_request_config({**DEFAULTS, "daily_greet_limit": value})


@pytest.mark.parametrize("raw", ["-1", "1.5", "true", "abc"])
def test_config_set_rejects_invalid_daily_greet_limit(tmp_path: Path, raw: str) -> None:
	result = CliRunner().invoke(
		cli,
		["--json", "--data-dir", str(tmp_path), "config", "set", "daily_greet_limit", "--", raw],
	)
	assert result.exit_code == 1, result.output
	payload = json.loads(result.output)
	assert payload["error"]["code"] == "INVALID_PARAM"
	assert "daily_greet_limit" in payload["error"]["message"]
	config_path = tmp_path / "config.json"
	if config_path.exists():
		written = json.loads(config_path.read_text(encoding="utf-8"))
		assert "daily_greet_limit" not in written


def test_config_set_accepts_valid_daily_greet_limit(tmp_path: Path) -> None:
	result = CliRunner().invoke(
		cli,
		["--json", "--data-dir", str(tmp_path), "config", "set", "daily_greet_limit", "3"],
	)
	assert result.exit_code == 0, result.output
	assert json.loads(result.output)["ok"] is True
	written = json.loads((tmp_path / "config.json").read_text(encoding="utf-8"))
	assert written["daily_greet_limit"] == 3


def test_startup_rejects_persisted_invalid_daily_greet_limit(tmp_path: Path) -> None:
	_write_config(tmp_path, daily_greet_limit=-1)
	result = CliRunner().invoke(cli, ["--json", "--data-dir", str(tmp_path), "stats"])
	assert result.exit_code == 1, result.output
	payload = json.loads(result.output)
	assert payload["error"]["code"] == "INVALID_PARAM"
	assert "daily_greet_limit" in payload["error"]["message"]


# ── 本地日与共享计数 ─────────────────────────────────────────


def test_local_day_start_ts_uses_local_calendar_midnight_not_utc() -> None:
	utc = timezone.utc
	cst = timezone(timedelta(hours=8))
	# UTC 还是 1 月 1 日时，UTC+8 已经是 1 月 2 日凌晨。
	now = datetime(2026, 1, 1, 16, 30, tzinfo=utc)
	assert local_day_start_ts(now, tz=utc) == datetime(2026, 1, 1, 0, 0, tzinfo=utc).timestamp()
	assert local_day_start_ts(now, tz=cst) == datetime(2026, 1, 1, 16, 0, tzinfo=utc).timestamp()
	assert local_day_start_ts(now, tz=cst) != local_day_start_ts(now, tz=utc)
	# UTC+8 的 1 月 1 日 23:30 仍属于 1 月 1 日（UTC 零点 = 本地 08:00）。
	before_local_midnight = datetime(2026, 1, 1, 15, 30, tzinfo=utc)
	assert (
		local_day_start_ts(before_local_midnight, tz=cst)
		== datetime(2025, 12, 31, 16, 0, tzinfo=utc).timestamp()
	)
	assert stats_module._local_day_start_ts is local_day_start_ts


def test_count_greeted_since_missing_table_returns_zero() -> None:
	conn = sqlite3.connect(":memory:")
	try:
		conn.execute("CREATE TABLE other (value INTEGER)")
		assert count_greeted_since(conn, 0.0) == 0
	finally:
		conn.close()


def test_cache_store_count_greeted_since_ignores_malformed_timestamps(tmp_path: Path) -> None:
	db = tmp_path / "cache" / "boss_agent.db"
	with CacheStore(db) as cache:
		assert cache.count_greeted_since(0.0) == 0

	conn = sqlite3.connect(db)
	try:
		conn.executemany(
			"INSERT INTO greet_records (account, job_id, security_id, greeted_at) VALUES (?, ?, ?, ?)",
			[
				("", "j1", "s1", 100.0),
				("", "j2", "s2", 200),
				("", "j3", "s3", "not-a-timestamp"),
				("", "j4", "s4", b"\x00\x01"),
				("", "j5", "s5", 99.5),
			],
		)
		conn.commit()
	finally:
		conn.close()

	with CacheStore(db) as cache:
		assert cache.count_greeted_since(100.0) == 2
		assert cache.count_greeted_since(100.5) == 1
		with cache.transaction():
			cache.record_greet("s6", "j6", account="")
			# 同一连接/事务快照中可立即读到未提交的新记录。
			assert cache.count_greeted_since(100.5) == 2
		assert cache.count_greeted_since(100.5) == 2


# ── 单条 greet ───────────────────────────────────────────────


def test_single_greet_at_limit_is_rejected_without_platform_request(tmp_path: Path) -> None:
	_write_config(tmp_path, daily_greet_limit=1)
	_seed_greet(tmp_path)

	result, payload, platform, factory = _invoke_greet(tmp_path, "greet", "sec_new", "job_new")

	assert result.exit_code == 1, result.output
	assert set(payload) == ENVELOPE_KEYS
	assert payload["ok"] is False
	error = payload["error"]
	assert error["code"] == "LOCAL_GREET_LIMIT"
	assert error["recoverable"] is True
	assert "明日再试" in error["recovery_action"]
	assert "本地日历日" in error["recovery_action"]
	assert "daily_greet_limit" in error["recovery_action"]
	details = error["details"]
	assert details["limit"] == 1
	assert details["used"] == 1
	assert details["outcome_unknown"] is False
	assert details["request_sent"] is False
	factory.assert_not_called()
	platform.greet.assert_not_called()
	with CacheStore(tmp_path / "cache" / "boss_agent.db") as cache:
		assert cache.count_greeted_since(0.0) == 1
		assert not cache.is_greeted("sec_new", job_id="job_new")


def test_single_greet_within_limit_succeeds_and_records(tmp_path: Path) -> None:
	_write_config(tmp_path, daily_greet_limit=2)
	_seed_greet(tmp_path)

	result, payload, platform, _ = _invoke_greet(
		tmp_path, "greet", "sec_new", "job_new", "--message", "你好"
	)

	assert result.exit_code == 0, result.output
	assert payload["ok"] is True
	platform.greet.assert_called_once_with("sec_new", "job_new", "你好")
	with CacheStore(tmp_path / "cache" / "boss_agent.db") as cache:
		assert cache.count_greeted_since(0.0) == 2
		assert cache.is_greeted("sec_new", job_id="job_new")


def test_single_greet_default_zero_is_unlimited(tmp_path: Path) -> None:
	_write_config(tmp_path)
	_seed_greet(tmp_path, "sec_1", "job_1")
	_seed_greet(tmp_path, "sec_2", "job_2")

	result, payload, platform, _ = _invoke_greet(tmp_path, "greet", "sec_new", "job_new")

	assert result.exit_code == 0, result.output
	assert payload["ok"] is True
	platform.greet.assert_called_once_with("sec_new", "job_new", "")


# ── batch-greet ──────────────────────────────────────────────


def test_batch_greet_at_limit_is_rejected_before_any_request(tmp_path: Path) -> None:
	_write_config(tmp_path, daily_greet_limit=1)
	_seed_greet(tmp_path)
	jobs = [_job("j1"), _job("j2"), _job("j3")]

	result, payload, platform = _invoke_batch(
		tmp_path, jobs, "batch-greet", "Go", "--count", "3"
	)

	assert result.exit_code == 1, result.output
	assert set(payload) == ENVELOPE_KEYS
	assert payload["ok"] is False
	error = payload["error"]
	assert error["code"] == "LOCAL_GREET_LIMIT"
	assert error["recoverable"] is True
	assert error["details"]["limit"] == 1
	assert error["details"]["used"] == 1
	assert error["details"]["outcome_unknown"] is False
	assert error["details"]["request_sent"] is False
	platform.search_jobs.assert_not_called()
	platform.greet.assert_not_called()
	with CacheStore(tmp_path / "cache" / "boss_agent.db") as cache:
		assert cache.count_greeted_since(0.0) == 1


def test_batch_greet_truncates_to_remaining_quota_and_skips_excess(tmp_path: Path) -> None:
	_write_config(tmp_path, daily_greet_limit=2)
	_seed_greet(tmp_path)
	jobs = [_job("j1"), _job("j2"), _job("j3")]

	result, payload, platform = _invoke_batch(
		tmp_path, jobs, "batch-greet", "Go", "--count", "3", "--message", "你好"
	)

	assert result.exit_code == 0, result.output
	assert payload["ok"] is True
	platform.greet.assert_called_once_with("sec_j1", "j1", "你好")
	data = payload["data"]
	assert data["total_greeted"] == 1
	assert data["total_failed"] == 0
	assert data["skipped_count"] == len(data["skipped"]) == 2
	assert [entry["job_id"] for entry in data["skipped"]] == ["j2", "j3"]
	for entry in data["skipped"]:
		assert set(entry) == {"security_id", "job_id", "title", "company", "reason"}
		assert "本地每日打招呼上限" in entry["reason"]
		assert "daily_greet_limit=2" in entry["reason"]
		assert "今日已用 1" in entry["reason"]
		assert "本次剩余额度 1" in entry["reason"]
	with CacheStore(tmp_path / "cache" / "boss_agent.db") as cache:
		assert cache.count_greeted_since(0.0) == 2
		assert cache.is_greeted("sec_j1", job_id="j1")
		assert not cache.is_greeted("sec_j2", job_id="j2")
		assert not cache.is_greeted("sec_j3", job_id="j3")


def test_batch_greet_dry_run_bypasses_limit_and_does_not_record(tmp_path: Path) -> None:
	_write_config(tmp_path, daily_greet_limit=1)
	_seed_greet(tmp_path)
	jobs = [_job("j1"), _job("j2")]

	result, payload, platform = _invoke_batch(
		tmp_path, jobs, "batch-greet", "Go", "--count", "2", "--dry-run"
	)

	assert result.exit_code == 0, result.output
	assert payload["ok"] is True
	data = payload["data"]
	assert data["dry_run"] is True
	assert data["count"] == 2
	assert [item["job_id"] for item in data["candidates"]] == ["j1", "j2"]
	assert data["skipped"] == []
	assert data["skipped_count"] == 0
	platform.greet.assert_not_called()
	with CacheStore(tmp_path / "cache" / "boss_agent.db") as cache:
		assert cache.count_greeted_since(0.0) == 1
		assert not cache.is_greeted("sec_j1", job_id="j1")
		assert not cache.is_greeted("sec_j2", job_id="j2")


# ── 错误码登记 ───────────────────────────────────────────────


def test_local_greet_limit_error_code_is_registered() -> None:
	entry = ERROR_CODES["LOCAL_GREET_LIMIT"]
	assert entry["message"] == "已达到本地每日打招呼上限"
	assert entry["recoverable"] is True
	action = entry["recovery_action"]
	assert "明日再试" in action
	assert "本地日历日" in action
	assert "daily_greet_limit" in action


# ── wizard candidate_greet ───────────────────────────────────


class _WizardGreetPlatform:
	def __init__(self) -> None:
		self.calls: list[tuple[Any, ...]] = []

	def __enter__(self) -> _WizardGreetPlatform:
		return self

	def __exit__(self, *args: Any) -> None:
		return None

	def greet(self, security_id: str, job_id: str, message: str = "") -> dict[str, Any]:
		self.calls.append(("greet", security_id, job_id, message))
		return {"code": 0, "data": {"greeted": True}}

	def is_success(self, response: dict[str, Any]) -> bool:
		return response["code"] == 0

	def unwrap_data(self, response: dict[str, Any]) -> Any:
		return response["data"]

	def parse_error(self, response: dict[str, Any]) -> tuple[str, str]:
		return "UNKNOWN", "unknown"


def _wizard_context(
	tmp_path: Path,
	platform: _WizardGreetPlatform,
	*,
	limit: int | None,
	factory_calls: list[str] | None = None,
) -> Any:
	from boss_agent_cli.output import Logger
	from boss_agent_cli.wizard.actions import ActionContext

	def factory(name: str, auth: Any, delay: Any, cdp_url: Any, browser_source: Any = None) -> _WizardGreetPlatform:
		if factory_calls is not None:
			factory_calls.append(name)
		return platform

	config = None if limit is None else {"daily_greet_limit": limit}
	return ActionContext(
		data_dir=tmp_path,
		platform="zhipin",
		role="candidate",
		logger=Logger(),
		config=config,
		candidate_factory=factory,
	)


def test_wizard_candidate_greet_at_limit_raises_without_platform_or_record(tmp_path: Path) -> None:
	from boss_agent_cli.wizard.actions import DEFAULT_ACTIONS
	from boss_agent_cli.wizard.runner import WorkflowActionError

	_seed_greet(tmp_path)
	platform = _WizardGreetPlatform()
	factory_calls: list[str] = []
	context = _wizard_context(tmp_path, platform, limit=1, factory_calls=factory_calls)

	with pytest.raises(WorkflowActionError) as exc_info:
		DEFAULT_ACTIONS["candidate_greet"](
			context, {"security_id": "sec_new", "job_id": "job_new"}, {}
		)

	error = exc_info.value
	assert error.code == "LOCAL_GREET_LIMIT"
	assert str(error) == "已达到本地每日打招呼上限"
	assert error.recoverable is True
	assert error.auto_retry is False
	assert error.replay_safe is True
	assert "config set daily_greet_limit 20" in (error.recovery_action or "")
	assert str(tmp_path) in (error.recovery_action or "")
	assert error.details == {
		"limit": 1,
		"used": 1,
		"outcome_unknown": False,
		"request_sent": False,
	}
	assert error.details["outcome_unknown"] is False
	assert error.details["request_sent"] is False
	assert platform.calls == []
	assert factory_calls == []
	with CacheStore(tmp_path / "cache" / "boss_agent.db") as cache:
		assert cache.count_greeted_since(0.0) == 1
		assert not cache.is_greeted("sec_new", job_id="job_new")


def test_wizard_candidate_greet_below_limit_succeeds_and_records(tmp_path: Path) -> None:
	from boss_agent_cli.wizard.actions import DEFAULT_ACTIONS

	_seed_greet(tmp_path)
	platform = _WizardGreetPlatform()
	context = _wizard_context(tmp_path, platform, limit=2)

	result = DEFAULT_ACTIONS["candidate_greet"](
		context, {"security_id": "sec_new", "job_id": "job_new"}, {}
	)

	assert result.data["security_id"] == "sec_new"
	assert result.data["job_id"] == "job_new"
	assert platform.calls == [("greet", "sec_new", "job_new", "")]
	with CacheStore(tmp_path / "cache" / "boss_agent.db") as cache:
		assert cache.count_greeted_since(0.0) == 2
		assert cache.is_greeted("sec_new", job_id="job_new")


def test_wizard_candidate_greet_limit_persists_checkpoint_without_retry(tmp_path: Path) -> None:
	from boss_agent_cli.wizard.actions import DEFAULT_ACTIONS
	from boss_agent_cli.wizard.models import WorkflowPlan, WorkflowStatus
	from boss_agent_cli.wizard.runner import WorkflowRunner
	from boss_agent_cli.wizard.store import WorkflowStore

	_seed_greet(tmp_path)
	platform = _WizardGreetPlatform()
	factory_calls: list[str] = []
	context = _wizard_context(tmp_path, platform, limit=1, factory_calls=factory_calls)
	action_calls: list[str] = []
	base_action = DEFAULT_ACTIONS["candidate_greet"]

	def counted_action(ctx: Any, inputs: Any, prior: Any) -> Any:
		action_calls.append("candidate_greet")
		return base_action(ctx, inputs, prior)

	plan = WorkflowPlan(
		role="candidate",
		platform="zhipin",
		goal="greet",
		inputs={"security_id": "sec_new", "job_id": "job_new"},
		requested_steps=("candidate_greet",),
		mode="headless",
	)
	with WorkflowStore(tmp_path) as store:
		run = WorkflowRunner(store, {"candidate_greet": counted_action}).run(
			plan, context, run_id="run-local-greet-limit", max_retries=2
		)

	assert run["status"] == WorkflowStatus.FAILED.value
	assert run["error"]["code"] == "LOCAL_GREET_LIMIT"
	assert run["error"]["recoverable"] is True
	assert run["error"]["details"] == {
		"limit": 1,
		"used": 1,
		"outcome_unknown": False,
		"request_sent": False,
	}
	assert run["steps"][0]["status"] == "failed"
	assert run["steps"][0]["error"]["code"] == "LOCAL_GREET_LIMIT"
	assert action_calls == ["candidate_greet"]
	assert platform.calls == []
	assert factory_calls == []
	with CacheStore(tmp_path / "cache" / "boss_agent.db") as cache:
		assert cache.count_greeted_since(0.0) == 1
		assert not cache.is_greeted("sec_new", job_id="job_new")


def test_wizard_local_greet_limit_labels_and_dynamic_recovery(tmp_path: Path) -> None:
	from boss_agent_cli.wizard.renderer import error_message, recovery_message

	assert error_message("LOCAL_GREET_LIMIT") == "已达到本地每日打招呼上限"
	static_recovery = recovery_message("LOCAL_GREET_LIMIT") or ""
	assert "明日再试" in static_recovery
	assert "daily_greet_limit" in static_recovery
	dynamic = (
		"明日再试（按本地日历日），或提高配置 daily_greet_limit"
		f"（如 boss --data-dir '{tmp_path}' config set daily_greet_limit 20；0 表示不限制）"
	)
	assert recovery_message("LOCAL_GREET_LIMIT", dynamic) == dynamic
