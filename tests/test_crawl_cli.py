"""CLI-layer contract tests for the `boss crawl` command group.

`tests/test_crawl.py` covers the crawler service and hook machinery. This file covers
the command layer itself — argument validation, capability entry, and the JSON
envelope each subcommand emits — which previously shipped almost entirely untested
(`commands/crawl.py` sat at 49% line coverage).

Every test drives the real Click entry point through `CliRunner` and asserts on the
stdout envelope, so a regression in `code` / `data` / `hints` fails here rather than in
an agent's parser.
"""

import json
import shlex
import sqlite3
import subprocess
import sys
import types
from hashlib import sha256
from pathlib import Path

import pytest
from click.testing import CliRunner

from boss_agent_cli.cache.store import CacheStore
from boss_agent_cli.commands.crawl import (
	CrawlConfigInvalidError,
	_city_code,
	_launch_background_resume,
	_prepare_background_resume,
	_save_crawl_config,
)
from boss_agent_cli.crawler.hooks import HOOK_SCRIPT_NAMES, HookInjection, HookRegistrationError
from boss_agent_cli.crawler.service import CrawlService, CrawlSettings
from boss_agent_cli.main import cli
from boss_agent_cli.services.file_lock import exclusive_file_lock, run_lock_path
from boss_agent_cli.services.install_extras import extras_requirement


def _enable_research(runner: CliRunner, tmp_path: Path) -> None:
	result = runner.invoke(cli, ["--data-dir", str(tmp_path), "--json", "config", "set", "operating_mode", "research"])
	assert result.exit_code == 0, result.output


def _seed_login(tmp_path: Path) -> None:
	"""Crawl injects boss-login cookies into its isolated Chrome profile."""
	from boss_agent_cli.auth.token_store import TokenStore

	TokenStore(tmp_path / "auth").save(
		{
			"cookies": {"wt2": "test-wt2", "wbg": "1", "zp_at": "1"},
			"user_agent": "test-agent",
			"stoken": "",
		}
	)


def _invoke(runner: CliRunner, tmp_path: Path, *args: str):
	_seed_login(tmp_path)
	return runner.invoke(cli, ["--data-dir", str(tmp_path), "--json", *args])


def _envelope(result) -> dict:
	return json.loads(result.output)


def _assert_state_commands(actions: list[str], data_dir: Path, *commands: str) -> None:
	assert [shlex.split(action) for action in actions] == [
		["boss", "--data-dir", str(data_dir.resolve()), *shlex.split(command)] for command in commands
	]


def _seed_run(tmp_path: Path, run_id: str = "run-1", *, status: str = "completed", jobs: int = 2) -> list[str]:
	"""Create a crawl run plus job rows straight through CacheStore.

	Returns the generated selectors, which is what `crawl results` exposes and what
	`crawl shortlist --selector` consumes.
	"""
	db_path = tmp_path / "cache" / "boss_agent.db"
	db_path.parent.mkdir(parents=True, exist_ok=True)
	selectors: list[str] = []
	with CacheStore(db_path) as cache:
		cache.create_crawl_run(
			run_id,
			CrawlSettings(
				query="AI", city_code="101210100", pages=5, with_detail=False,
				profile_path=tmp_path / "crawl" / "chrome-profile", chrome_path=None,
				cdp_port=9222, hook_profile="none",
			).as_dict(),
			str(tmp_path / "crawl" / run_id),
			status=status,
		)
		for index in range(jobs):
			job_key = f"job-{index}"
			cache.put_crawl_job(
				run_id,
				job_key,
				page_no=index + 1,
				payload={
					"encryptJobId": job_key,
					"securityId": f"sec-{index}",
					"jobName": "AI 工程师",
					"salaryDesc": "20-30K",
					"cityName": "杭州",
					"brandName": "测试公司",
				},
				detail_done=index == 0,
			)
			stored = cache.get_crawl_job(run_id, job_key)
			assert stored is not None
			selectors.append(str(stored["selector"]))
	return selectors


# ── 纯函数 ────────────────────────────────────────────────────────────


def test_city_code_accepts_name_and_numeric_code_and_rejects_others():
	assert _city_code("杭州") == "101210100"
	assert _city_code("101210100") == "101210100"
	with pytest.raises(ValueError, match="city 必须是支持的城市名称或数字城市代码"):
		_city_code("不存在的城市")


def test_save_crawl_config_merges_and_drops_none(tmp_path):
	first = _save_crawl_config(tmp_path, {"cdp_port": 9333, "max_requests": None})
	assert first == {"cdp_port": 9333}

	second = _save_crawl_config(tmp_path, {"max_requests": 30, "cdp_port": None})
	assert second == {"cdp_port": 9333, "max_requests": 30}, "None 值不应清掉已有配置"

	saved = json.loads((tmp_path / "config.json").read_text(encoding="utf-8"))
	assert saved["crawl"] == {"cdp_port": 9333, "max_requests": 30}


def test_save_crawl_config_rejects_corrupted_config_file(tmp_path):
	# 损坏 JSON 不能以空配置为基础整文件覆盖（静默丢弃其他配置段）：
	# 写入前拒绝并保留原文件，与 ai/config.py 的写入前校验同口径（Issue #1706）。
	path = tmp_path / "config.json"
	path.write_text("{ not json", encoding="utf-8")
	with pytest.raises(CrawlConfigInvalidError):
		_save_crawl_config(tmp_path, {"cdp_port": 9444})
	assert path.read_text(encoding="utf-8") == "{ not json"


# ── configure ─────────────────────────────────────────────────────────


def test_configure_without_any_option_is_invalid_param(tmp_path):
	result = _invoke(CliRunner(), tmp_path, "crawl", "configure")
	assert result.exit_code == 1
	parsed = _envelope(result)
	assert parsed["error"]["code"] == "INVALID_PARAM"
	# 没给配置项时也要有可执行的下一步：列出可配置项，并保留当前数据目录。
	expected_help = f"boss --data-dir {tmp_path.resolve()} crawl configure --help"
	assert parsed["hints"]["next_actions"] == [expected_help]
	assert expected_help in parsed["error"]["recovery_action"]


def test_configure_persists_budget_overrides(tmp_path):
	result = _invoke(
		CliRunner(), tmp_path, "crawl", "configure",
		"--port", "9222", "--max-requests", "12", "--max-details", "8", "--max-seconds", "60", "--max-retries", "0",
	)
	assert result.exit_code == 0, result.output
	payload = _envelope(result)
	assert payload["ok"] is True
	assert payload["data"]["crawl"] == {
		"cdp_port": 9222,
		"max_requests": 12,
		"max_details": 8,
		"max_seconds": 60,
		"max_retries": 0,
	}
	saved = json.loads((tmp_path / "config.json").read_text(encoding="utf-8"))
	assert saved["crawl"]["max_retries"] == 0
	# 后继命令必须留在同一数据目录：配置只对当前目录生效。
	assert payload["hints"]["next_actions"] == [
		f"boss --data-dir {tmp_path.resolve()} crawl run --help"
	]


# ── 运行与参数校验 ────────────────────────────────────────────────────
# assisted/research 均可进入业务层；这里只覆盖 service 结果映射与参数校验。


def test_run_rejects_unknown_city_before_touching_the_browser(tmp_path, monkeypatch):
	def _explode(settings):  # pragma: no cover - 不应被调用
		raise AssertionError("非法城市不应进入 transport 构造")

	monkeypatch.setattr("boss_agent_cli.commands.crawl._transport_factory", _explode)
	runner = CliRunner()
	_enable_research(runner, tmp_path)
	result = _invoke(runner, tmp_path, "crawl", "run", "AI", "--city", "火星")
	assert result.exit_code == 1
	error = _envelope(result)["error"]
	assert error["code"] == "INVALID_PARAM"
	assert "城市" in error["message"]
	expected_help = f"boss --data-dir {tmp_path.resolve()} crawl configure --help"
	assert expected_help in error["recovery_action"]
	assert _envelope(result)["hints"]["next_actions"] == [expected_help]


@pytest.mark.skipif(sys.platform == "win32", reason="Windows 的 Path.expanduser 不解析 ~user")
def test_run_rejects_unknown_home_hook_dir_before_touching_the_browser(tmp_path, monkeypatch):
	"""`--hook-dir "~未知用户/…"` 是参数问题，不能兜成可重试的网络错误。"""

	def _explode(settings):  # pragma: no cover - 不应被调用
		raise AssertionError("非法 --hook-dir 不应进入 transport 构造")

	monkeypatch.setattr("boss_agent_cli.commands.crawl._transport_factory", _explode)
	runner = CliRunner()
	_enable_research(runner, tmp_path)
	result = _invoke(
		runner,
		tmp_path,
		"crawl",
		"run",
		"AI",
		"--city",
		"杭州",
		"--hook-profile",
		"screenshot-full",
		"--hook-dir",
		"~boss_cli_no_such_user_zzz/hooks",
	)
	assert result.exit_code == 1
	error = _envelope(result)["error"]
	assert error["code"] == "INVALID_PARAM"
	assert "无法展开 --hook-dir 的家目录写法" in error["message"]
	assert error["recoverable"] is False


def test_run_rejects_screenshot_profile_without_hook_dir(tmp_path, monkeypatch):
	"""`screenshot-full` 缺 `--hook-dir` 要在创建任务前拒绝（Issue #1116）。

	落到运行期时任务已经落盘：浏览器启动、首页导航之后才在注入阶段报错，
	被记成 status=stopped 的成功信封，而 resume 没有 --hook-dir 参数可补。
	"""

	def _explode(settings):  # pragma: no cover - 不应被调用
		raise AssertionError("缺少 --hook-dir 不应进入 transport 构造")

	monkeypatch.setattr("boss_agent_cli.commands.crawl._transport_factory", _explode)
	runner = CliRunner()
	_enable_research(runner, tmp_path)
	result = _invoke(
		runner,
		tmp_path,
		"crawl",
		"run",
		"AI",
		"--city",
		"杭州",
		"--hook-profile",
		"screenshot-full",
	)
	assert result.exit_code == 1
	error = _envelope(result)["error"]
	assert error["code"] == "INVALID_PARAM"
	assert "--hook-dir" in error["message"]
	assert error["recoverable"] is False
	assert not (tmp_path / "cache" / "boss_agent.db").exists()


def test_run_honors_configured_zero_max_retries(tmp_path, monkeypatch):
	"""configure 接受 --max-retries 0；运行时不能被 `or` 悄悄改回 1。"""
	from boss_agent_cli.commands import crawl as crawl_module

	captured = {}

	class _Outcome:
		run_id = "run-ok"
		status = "completed"

		def as_dict(self):
			return {"run_id": self.run_id, "status": self.status, "output_paths": {}}

	def _capture(self, settings):
		captured["settings"] = settings
		return _Outcome()

	monkeypatch.setattr(crawl_module.CrawlService, "create_and_run", _capture)
	runner = CliRunner()
	_enable_research(runner, tmp_path)
	configured = _invoke(runner, tmp_path, "crawl", "configure", "--max-retries", "0")
	assert configured.exit_code == 0, configured.output
	result = _invoke(runner, tmp_path, "crawl", "run", "AI", "--city", "杭州")
	assert result.exit_code == 0, result.output
	assert captured["settings"].max_retries == 0


@pytest.mark.parametrize(
	("crawl_config", "field"),
	[
		({"max_requests": [1]}, "max_requests"),
		({"max_requests": 0}, "max_requests"),
		({"max_retries": -1}, "max_retries"),
		({"cdp_port": "abc"}, "cdp_port"),
		({"cdp_port": 70000}, "cdp_port"),
		({"chrome_path": 5}, "chrome_path"),
	],
)
def test_run_rejects_invalid_crawl_config(tmp_path, crawl_config, field):
	"""手工 / config set 写入的错误值要按 INVALID_PARAM 返回，而不是 INTERNAL_ERROR。"""
	_save_crawl_config(tmp_path, crawl_config)
	runner = CliRunner()
	_enable_research(runner, tmp_path)
	result = _invoke(runner, tmp_path, "crawl", "run", "AI", "--city", "杭州")
	assert result.exit_code == 1
	error = _envelope(result)["error"]
	assert error["code"] == "INVALID_PARAM"
	assert field in error["message"]


def test_run_maps_service_runtime_error_to_crawl_unavailable(tmp_path, monkeypatch):
	from boss_agent_cli.commands import crawl as crawl_module

	def _raise(self, settings):
		raise RuntimeError("DrissionPage 未安装")

	monkeypatch.setattr(crawl_module.CrawlService, "create_and_run", _raise)
	runner = CliRunner()
	_enable_research(runner, tmp_path)
	result = _invoke(runner, tmp_path, "crawl", "run", "AI", "--city", "杭州")
	assert result.exit_code == 1
	error = _envelope(result)["error"]
	assert error["code"] == "CRAWL_UNAVAILABLE"
	assert error["recoverable"] is True
	assert f"boss --data-dir {tmp_path.resolve()} crawl configure" in error["recovery_action"]


def test_run_emits_resume_hint_when_run_stops_early(tmp_path, monkeypatch):
	from boss_agent_cli.commands import crawl as crawl_module

	class _Outcome:
		run_id = "run-stopped"
		status = "stopped"

		def as_dict(self):
			return {"run_id": self.run_id, "status": self.status, "output_paths": {}}

	monkeypatch.setattr(crawl_module.CrawlService, "create_and_run", lambda self, settings: _Outcome())
	runner = CliRunner()
	_enable_research(runner, tmp_path)
	result = _invoke(runner, tmp_path, "crawl", "run", "AI", "--city", "杭州")
	assert result.exit_code == 0, result.output
	payload = _envelope(result)
	assert payload["data"]["status"] == "stopped"
	_assert_state_commands(payload["hints"]["next_actions"], tmp_path, "crawl resume run-stopped")


def _stub_run_outcome(monkeypatch, run_status: str = "stopped") -> None:
	from boss_agent_cli.commands import crawl as crawl_module

	def _outcome():
		class _Outcome:
			run_id = "run-stopped"
			status = run_status

			def as_dict(self):
				return {"run_id": self.run_id, "status": self.status, "output_paths": {}}

		return _Outcome()

	monkeypatch.setattr(crawl_module.CrawlService, "create_and_run", lambda self, settings: _outcome())


def test_run_stopped_after_user_stop_does_not_suggest_resume(tmp_path, monkeypatch):
	"""用户 stop 在 run 期间被消费后，next_actions 不能是会清标记的 resume（Issue #1238）。

	服务层把 CrawlStopRequested 落成 ``stopped`` 但保留 ``stop_requested``；
	前台 resume 默认 ``clear_stop=True``，跟随旧提示就等于撤销用户刚发出的停止。
	"""
	_seed_run(tmp_path, "run-stopped", status="stopped", jobs=0)
	with CacheStore(tmp_path / "cache" / "boss_agent.db") as cache:
		assert cache.request_crawl_stop("run-stopped") is True

	_stub_run_outcome(monkeypatch)
	runner = CliRunner()
	_enable_research(runner, tmp_path)
	result = _invoke(runner, tmp_path, "crawl", "run", "AI", "--city", "杭州")

	assert result.exit_code == 0, result.output
	payload = _envelope(result)
	assert payload["data"]["status"] == "stopped"
	_assert_state_commands(payload["hints"]["next_actions"], tmp_path, "crawl status run-stopped")
	assert any("清除停止标记" in action for action in payload["hints"]["operator_actions"])


def test_run_stopped_without_stop_marker_keeps_resume_hint(tmp_path, monkeypatch):
	"""意外中断落 stopped 且行上无停止标记时，resume 仍是正确的恢复指引。"""
	_seed_run(tmp_path, "run-stopped", status="stopped", jobs=0)

	_stub_run_outcome(monkeypatch)
	runner = CliRunner()
	_enable_research(runner, tmp_path)
	result = _invoke(runner, tmp_path, "crawl", "run", "AI", "--city", "杭州")

	assert result.exit_code == 0, result.output
	payload = _envelope(result)
	_assert_state_commands(payload["hints"]["next_actions"], tmp_path, "crawl resume run-stopped")


def test_run_stopped_with_corrupt_control_row_does_not_suggest_resume(tmp_path, monkeypatch):
	"""控制行读不出来时按有停止标记保守处理，不给会清标记的 resume。"""
	_seed_run(tmp_path, "run-stopped", status="stopped", jobs=0)
	with CacheStore(tmp_path / "cache" / "boss_agent.db") as cache:
		cache._conn.execute("UPDATE crawl_runs SET status = 'no-such-status' WHERE run_id = ?", ("run-stopped",))
		cache._conn.commit()

	_stub_run_outcome(monkeypatch)
	runner = CliRunner()
	_enable_research(runner, tmp_path)
	result = _invoke(runner, tmp_path, "crawl", "run", "AI", "--city", "杭州")

	assert result.exit_code == 0, result.output
	payload = _envelope(result)
	_assert_state_commands(payload["hints"]["next_actions"], tmp_path, "crawl status run-stopped")


@pytest.mark.parametrize("run_status", ["throttle_stopped", "timeout_stopped"])
def test_run_retryable_stop_with_pending_stop_marker_does_not_suggest_resume(tmp_path, monkeypatch, run_status):
	"""可重试终态带未消费停止标记时同样不能推 resume（Issue #2482 同口径）。

	执行器可能先因节流等待超时或整体超时自行退出并落 throttle_stopped /
	timeout_stopped，用户请求的停止标记仍留在行上；resume 默认
	clear_stop=True，跟随指引就会撤销用户刚发出的停止。
	"""
	_seed_run(tmp_path, "run-stopped", status=run_status, jobs=0)
	with CacheStore(tmp_path / "cache" / "boss_agent.db") as cache:
		assert cache.request_crawl_stop("run-stopped") is True

	_stub_run_outcome(monkeypatch, run_status)
	runner = CliRunner()
	_enable_research(runner, tmp_path)
	result = _invoke(runner, tmp_path, "crawl", "run", "AI", "--city", "杭州")

	assert result.exit_code == 0, result.output
	payload = _envelope(result)
	assert payload["data"]["status"] == run_status
	_assert_state_commands(payload["hints"]["next_actions"], tmp_path, "crawl status run-stopped")
	assert any("清除停止标记" in action for action in payload["hints"]["operator_actions"])


def test_run_throttle_stopped_without_stop_marker_keeps_resume_hint(tmp_path, monkeypatch):
	"""无停止标记的节流停止仍按可重试状态给 resume（Issue #1556 行为不变）。"""
	_seed_run(tmp_path, "run-stopped", status="throttle_stopped", jobs=0)

	_stub_run_outcome(monkeypatch, "throttle_stopped")
	runner = CliRunner()
	_enable_research(runner, tmp_path)
	result = _invoke(runner, tmp_path, "crawl", "run", "AI", "--city", "杭州")

	assert result.exit_code == 0, result.output
	payload = _envelope(result)
	_assert_state_commands(payload["hints"]["next_actions"], tmp_path, "crawl resume run-stopped")


def test_run_risk_stopped_warns_when_risk_lock_not_persisted(tmp_path, monkeypatch):
	"""风险锁没写盘时，成功信封必须说明新进程不再受保护（Issue #1281）。"""
	from boss_agent_cli.commands import crawl as crawl_module

	class _Outcome:
		run_id = "run-risk"
		status = "risk_stopped"
		risk_lock = {"locked_at": 1.0, "reason": "security page", "persisted": False}

		def as_dict(self):
			return {"run_id": self.run_id, "status": self.status, "risk_lock": self.risk_lock, "output_paths": {}}

	monkeypatch.setattr(crawl_module.CrawlService, "create_and_run", lambda self, settings: _Outcome())
	runner = CliRunner()
	_enable_research(runner, tmp_path)
	result = _invoke(runner, tmp_path, "crawl", "run", "AI", "--city", "杭州")
	assert result.exit_code == 0, result.output
	payload = _envelope(result)
	assert payload["data"]["risk_lock"]["persisted"] is False
	actions = payload["hints"]["operator_actions"]
	assert any("新的 boss 进程" in action for action in actions)


def test_run_risk_stopped_keeps_hints_when_risk_lock_persisted(tmp_path, monkeypatch):
	"""锁已写盘时只给解锁与 resume，不追加持久化警告。"""
	from boss_agent_cli.commands import crawl as crawl_module

	class _Outcome:
		run_id = "run-risk"
		status = "risk_stopped"
		risk_lock = {"locked_at": 1.0, "reason": "security page", "persisted": True}

		def as_dict(self):
			return {"run_id": self.run_id, "status": self.status, "risk_lock": self.risk_lock, "output_paths": {}}

	monkeypatch.setattr(crawl_module.CrawlService, "create_and_run", lambda self, settings: _Outcome())
	runner = CliRunner()
	_enable_research(runner, tmp_path)
	result = _invoke(runner, tmp_path, "crawl", "run", "AI", "--city", "杭州")
	assert result.exit_code == 0, result.output
	actions = _envelope(result)["hints"]["operator_actions"]
	assert all("新的 boss 进程" not in action for action in actions)
	assert any("clean --risk-lock" in action for action in actions)


def test_run_hints_point_at_output_files_when_completed(tmp_path, monkeypatch):
	from boss_agent_cli.commands import crawl as crawl_module

	class _Outcome:
		run_id = "run-done"
		status = "completed"

		def as_dict(self):
			return {"run_id": self.run_id, "status": self.status, "output_paths": {"json": "a.json"}}

	monkeypatch.setattr(crawl_module.CrawlService, "create_and_run", lambda self, settings: _Outcome())
	runner = CliRunner()
	_enable_research(runner, tmp_path)
	result = _invoke(runner, tmp_path, "crawl", "run", "AI", "--city", "杭州")
	assert result.exit_code == 0, result.output
	payload = _envelope(result)
	assert "output_paths" in payload["hints"]["operator_actions"][0]
	# 跑完后唯一能把结果落地的下一步就是按 run_id 读；空列表会让 Agent 自己猜命令。
	_assert_state_commands(payload["hints"]["next_actions"], tmp_path, "crawl results run-done")


# ── start ─────────────────────────────────────────────────────────────


def test_start_hints_cover_status_results_and_stop(tmp_path, monkeypatch):
	"""启动后 Agent 要能查看进度、取结果、必要时中止；终端 next_steps 与信封同口径。"""
	monkeypatch.setattr("boss_agent_cli.commands.crawl._launch_background_resume", lambda data_dir, run_id, **kwargs: None)
	runner = CliRunner()
	_enable_research(runner, tmp_path)
	result = _invoke(runner, tmp_path, "crawl", "start", "AI", "--city", "杭州")
	assert result.exit_code == 0, result.output
	run_id = _envelope(result)["data"]["run_id"]
	_assert_state_commands(
		_envelope(result)["hints"]["next_actions"], tmp_path,
		f"crawl status {run_id}", f"crawl results {run_id}", f"crawl stop {run_id}",
	)
	_assert_state_commands([_envelope(result)["data"]["checkpoint"]["resume_command"]], tmp_path, f"crawl resume {run_id}")


def test_start_marks_run_stopped_when_background_launch_fails(tmp_path, monkeypatch):
	monkeypatch.setattr(
		"boss_agent_cli.crawler.service.uuid",
		types.SimpleNamespace(uuid4=lambda: types.SimpleNamespace(hex="a1b2c3d4e5f6")),
	)

	def _fail(data_dir, run_id, **kwargs):
		raise OSError("no such executable")

	monkeypatch.setattr("boss_agent_cli.commands.crawl._launch_background_resume", _fail)
	runner = CliRunner()
	_enable_research(runner, tmp_path)
	result = _invoke(runner, tmp_path, "crawl", "start", "AI", "--city", "杭州")
	assert result.exit_code == 1
	error = _envelope(result)["error"]
	assert error["code"] == "CRAWL_UNAVAILABLE"
	assert error["recoverable"] is True
	# operating_mode 已不再限制能力，恢复指引不能要求用户改它。
	assert "operating_mode" not in error["recovery_action"]

	with CacheStore(tmp_path / "cache" / "boss_agent.db") as cache:
		run_ids = _all_run_ids(tmp_path)
		runs = [cache.get_crawl_run(run_id) for run_id in run_ids]
	assert runs and runs[0] is not None
	assert f"crawl resume {run_ids[0]}" in error["recovery_action"]
	assert str(tmp_path.resolve()) in error["recovery_action"]
	assert runs[0]["status"] == "stopped", "后台拉起失败必须把 run 落成 stopped，否则会留下永久 queued 的幽灵任务"
	assert "无法启动后台任务" in runs[0]["error"]


def _all_run_ids(tmp_path: Path) -> list[str]:
	with sqlite3.connect(tmp_path / "cache" / "boss_agent.db") as conn:
		return [str(row[0]) for row in conn.execute("SELECT run_id FROM crawl_runs")]


def _seed_incomplete_login(tmp_path: Path, state: str) -> None:
	from boss_agent_cli.auth.token_store import TokenStore

	if state == "no-cookies":
		TokenStore(tmp_path / "auth").save({"cookies": {}, "user_agent": "test-agent", "stoken": ""})
	elif state == "no-wt2":
		TokenStore(tmp_path / "auth").save({"cookies": {"wbg": "1"}, "user_agent": "test-agent", "stoken": ""})


@pytest.mark.parametrize("state", ["logged-out", "no-cookies", "no-wt2"])
def test_start_requires_login_before_creating_a_run(tmp_path, monkeypatch, state):
	"""worker 的信封写进空设备：登录态不足要由父进程报出，不能留下永久 queued 的任务（Issue #1042）。"""
	launched: list[str] = []
	monkeypatch.setattr(
		"boss_agent_cli.commands.crawl._launch_background_resume",
		lambda data_dir, run_id, **kwargs: launched.append(run_id),
	)
	_seed_incomplete_login(tmp_path, state)
	result = CliRunner().invoke(cli, ["--data-dir", str(tmp_path), "--json", "crawl", "start", "AI", "--city", "杭州"])
	assert result.exit_code == 1, result.output
	payload = _envelope(result)
	assert payload["command"] == "crawl.start"
	assert payload["error"]["code"] == "AUTH_REQUIRED"
	assert payload["error"]["recoverable"] is True
	assert shlex.split(payload["error"]["recovery_action"])[:3] == ["boss", "--data-dir", str(tmp_path.resolve())]
	assert launched == []
	db = tmp_path / "cache" / "boss_agent.db"
	if db.exists():
		assert _all_run_ids(tmp_path) == []


def test_start_reports_a_blank_query_before_the_login_check(tmp_path):
	"""参数写错的人不该先被送去登录。"""
	result = CliRunner().invoke(cli, ["--data-dir", str(tmp_path), "--json", "crawl", "start", " ", "--city", "杭州"])
	assert result.exit_code == 1
	assert _envelope(result)["error"]["code"] == "INVALID_PARAM"


def test_resume_background_requires_login_before_touching_the_run(tmp_path, monkeypatch):
	"""登录态失效时后台恢复不解除停止请求、不拉起注定失败的 worker（Issue #1042）。"""
	launched: list[str] = []
	monkeypatch.setattr(
		"boss_agent_cli.commands.crawl._launch_background_resume",
		lambda data_dir, run_id, **kwargs: launched.append(run_id),
	)
	_seed_run(tmp_path, "run-stopped", status="stopped")
	with CacheStore(tmp_path / "cache" / "boss_agent.db") as cache:
		cache.request_crawl_stop("run-stopped")
		before = cache.get_crawl_run("run-stopped")
		result = CliRunner().invoke(
			cli, ["--data-dir", str(tmp_path), "--json", "crawl", "resume", "run-stopped", "--background"]
		)
		assert cache.get_crawl_run("run-stopped") == before
	assert result.exit_code == 1, result.output
	payload = _envelope(result)
	assert payload["command"] == "crawl.resume"
	assert payload["error"]["code"] == "AUTH_REQUIRED"
	assert launched == []
	# 探测锁随失败一起交还：登录后可以立即恢复。
	with CacheStore(tmp_path / "cache" / "boss_agent.db") as cache:
		service = CrawlService(cache, data_dir=tmp_path, transport_factory=lambda settings: None)
		with service.execution_lock("run-stopped") as acquired:
			assert acquired


@pytest.mark.parametrize("status", ["completed", "queued"])
def test_resume_background_without_login_still_reports_state_that_needs_no_worker(tmp_path, monkeypatch, status):
	"""不需要启动 worker 的分支只读本地状态，登录态与它无关。"""
	monkeypatch.setattr(
		"boss_agent_cli.commands.crawl._launch_background_resume",
		lambda data_dir, run_id, **kwargs: pytest.fail("不该启动 worker"),
	)
	_seed_run(tmp_path, "run-1", status=status)
	result = CliRunner().invoke(cli, ["--data-dir", str(tmp_path), "--json", "crawl", "resume", "run-1", "--background"])
	assert result.exit_code == 0, result.output
	assert _envelope(result)["data"]["status"] == status


def test_queued_worker_records_why_it_could_not_start(tmp_path):
	"""登录态在启动瞬间失效：worker 的信封没人看得到，原因必须写回任务（Issue #1042）。"""
	_seed_run(tmp_path, "run-queued", status="queued", jobs=0)
	runner = CliRunner()
	worker = runner.invoke(cli, ["--data-dir", str(tmp_path), "--json", "crawl", "resume", "run-queued", "--from-queue"])
	assert worker.exit_code == 1, worker.output
	assert _envelope(worker)["error"]["code"] == "AUTH_REQUIRED"

	status = runner.invoke(cli, ["--data-dir", str(tmp_path), "--json", "crawl", "status", "run-queued"])
	payload = _envelope(status)
	assert payload["data"]["status"] == "stopped"
	assert "后台任务未能开始执行" in payload["data"]["error"]
	assert "AUTH_REQUIRED" in payload["data"]["error"]
	assert payload["data"]["next_page"] == 1
	# stopped 不再提示 stop；恢复命令仍指向同一数据目录的同一任务。
	_assert_state_commands(payload["hints"]["next_actions"], tmp_path, "crawl results run-queued")
	_assert_state_commands([payload["data"]["checkpoint"]["resume_command"]], tmp_path, "crawl resume run-queued")


def test_worker_resuming_a_leftover_running_run_records_why_it_could_not_start(tmp_path):
	"""恢复遗留 running 的 worker 没能接手时，任务不能继续显示无错误的 running（Issue #1042）。"""
	_seed_run(tmp_path, "run-left", status="running", jobs=0)
	with CacheStore(tmp_path / "cache" / "boss_agent.db") as cache:
		cache.update_crawl_run("run-left", status="running", next_page=3, list_finished=False)
	worker = CliRunner().invoke(cli, ["--data-dir", str(tmp_path), "--json", "crawl", "resume", "run-left", "--from-queue"])
	assert worker.exit_code == 1, worker.output
	assert _envelope(worker)["error"]["code"] == "AUTH_REQUIRED"
	with CacheStore(tmp_path / "cache" / "boss_agent.db") as cache:
		run = cache.get_crawl_run("run-left")
	assert run["status"] == "stopped"
	assert run["next_page"] == 3, "未接手的 worker 不能改动页面断点"
	assert "AUTH_REQUIRED" in run["error"]


@pytest.mark.parametrize("status", ["stopped", "budget_stopped", "risk_stopped"])
def test_worker_that_could_not_start_keeps_an_earlier_terminal_state(tmp_path, status):
	"""终态是上一次真实执行的结果：没接手的 worker 不改写它，也不覆盖原错误。

	``completed`` 已由 ``test_resume_completed_run_without_login_returns_existing_result``
	覆盖：没有恢复工作时 worker 直接返回既有结果，不需要登录（Issue #1412）。
	"""
	_seed_run(tmp_path, "run-ended", status=status, jobs=0)
	with CacheStore(tmp_path / "cache" / "boss_agent.db") as cache:
		cache.update_crawl_run("run-ended", status=status, next_page=2, error="上一次执行的原因", list_finished=False)
		before = cache.get_crawl_run("run-ended")
		worker = CliRunner().invoke(
			cli, ["--data-dir", str(tmp_path), "--json", "crawl", "resume", "run-ended", "--from-queue"]
		)
		assert cache.get_crawl_run("run-ended") == before
	assert worker.exit_code == 1, worker.output
	assert _envelope(worker)["error"]["code"] == "AUTH_REQUIRED"


def test_queued_worker_that_runs_to_completion_is_not_settled_as_unstarted(tmp_path, monkeypatch):
	class _Transport:
		def open(self):
			return []

		def fetch_page(self, query, city_code, page_no):
			return {"code": 0, "zpData": {"jobList": [], "hasMore": False}}

		def close(self):
			pass

	monkeypatch.setattr("boss_agent_cli.commands.crawl._transport_factory", lambda *args, **kwargs: _Transport())
	_seed_run(tmp_path, "run-queued", status="queued", jobs=0)
	with CacheStore(tmp_path / "cache" / "boss_agent.db") as cache:
		cache.update_crawl_run_params("run-queued", CrawlSettings(
			query="AI", city_code="101210100", pages=1, with_detail=False,
			profile_path=tmp_path / "crawl" / "chrome-profile", chrome_path=None,
			cdp_port=9222, hook_profile="none",
		).as_dict())
	worker = _invoke(CliRunner(), tmp_path, "crawl", "resume", "run-queued", "--from-queue")
	assert worker.exit_code == 0, worker.output
	with CacheStore(tmp_path / "cache" / "boss_agent.db") as cache:
		run = cache.get_crawl_run("run-queued")
	assert (run["status"], run["error"]) == ("completed", "")


def test_queued_worker_refused_as_busy_does_not_settle_the_run_after_the_lock_frees(tmp_path, monkeypatch):
	"""被拒绝后对方随即放锁也不改写：任务归对方负责，不能记成「本次未接手：CRAWL_BUSY」。"""
	from boss_agent_cli.crawler.service import CrawlBusyError

	def _busy(self, run_id, **kwargs):
		raise CrawlBusyError(run_id)

	monkeypatch.setattr(CrawlService, "resume", _busy)
	_seed_run(tmp_path, "run-queued", status="queued", jobs=0)
	with CacheStore(tmp_path / "cache" / "boss_agent.db") as cache:
		before = cache.get_crawl_run("run-queued")
		worker = _invoke(CliRunner(), tmp_path, "crawl", "resume", "run-queued", "--from-queue")
		assert cache.get_crawl_run("run-queued") == before
	assert worker.exit_code == 1, worker.output
	assert _envelope(worker)["error"]["code"] == "CRAWL_BUSY"


def test_queued_worker_blocked_by_the_risk_lock_records_only_the_error_code(tmp_path):
	from boss_agent_cli.api import cdp_risk_lock

	_seed_run(tmp_path, "run-queued", status="queued", jobs=0)
	cdp_risk_lock.write_lock(tmp_path, None, reason="ACCOUNT_RISK", platform_code=32)
	worker = _invoke(CliRunner(), tmp_path, "crawl", "resume", "run-queued", "--from-queue")
	assert worker.exit_code == 1, worker.output
	error = _envelope(worker)["error"]
	assert error["code"] == "ACCOUNT_RISK"
	with CacheStore(tmp_path / "cache" / "boss_agent.db") as cache:
		run = cache.get_crawl_run("run-queued")
	assert run["status"] == "stopped"
	assert run["error"] == "后台任务未能开始执行（ACCOUNT_RISK）"


def test_queued_worker_refused_by_a_live_executor_leaves_the_run_alone(tmp_path):
	"""另一个执行器持有执行权时，后到的 worker 不能把它的任务改成 stopped。"""
	_seed_run(tmp_path, "run-queued", status="queued", jobs=0)
	with CacheStore(tmp_path / "cache" / "boss_agent.db") as cache:
		service = CrawlService(cache, data_dir=tmp_path, transport_factory=lambda settings: None)
		with service.execution_lock("run-queued") as acquired:
			assert acquired
			before = cache.get_crawl_run("run-queued")
			worker = _invoke(CliRunner(), tmp_path, "crawl", "resume", "run-queued", "--from-queue")
			assert cache.get_crawl_run("run-queued") == before
	assert worker.exit_code == 1, worker.output
	assert _envelope(worker)["error"]["code"] == "CRAWL_BUSY"


def test_foreground_resume_failure_does_not_rewrite_a_queued_run(tmp_path):
	"""只有队列 worker 负责把没接手的任务落成 stopped；前台调用方已经看到信封。"""
	_seed_run(tmp_path, "run-queued", status="queued", jobs=0)
	with CacheStore(tmp_path / "cache" / "boss_agent.db") as cache:
		before = cache.get_crawl_run("run-queued")
		result = CliRunner().invoke(cli, ["--data-dir", str(tmp_path), "--json", "crawl", "resume", "run-queued"])
		assert cache.get_crawl_run("run-queued") == before
	assert result.exit_code == 1
	assert _envelope(result)["error"]["code"] == "AUTH_REQUIRED"


@pytest.mark.parametrize("query", ["", "   "])
def test_start_rejects_blank_query_without_creating_a_run(tmp_path, query):
	"""空关键词等于不筛选：会抓城市默认列表，消耗预算并放大风控面。"""
	runner = CliRunner()
	_enable_research(runner, tmp_path)
	result = _invoke(runner, tmp_path, "crawl", "start", query, "--city", "杭州")
	assert result.exit_code == 1
	error = _envelope(result)["error"]
	assert error["code"] == "INVALID_PARAM"
	assert "关键词" in error["message"]
	assert f"boss --data-dir {tmp_path.resolve()} crawl configure --help" in error["recovery_action"]
	db = tmp_path / "cache" / "boss_agent.db"
	if db.exists():
		assert _all_run_ids(tmp_path) == [], "空关键词不该留下 run 或拉起后台进程"


def test_run_rejects_blank_query(tmp_path):
	runner = CliRunner()
	_enable_research(runner, tmp_path)
	result = _invoke(runner, tmp_path, "crawl", "run", "", "--city", "杭州")
	assert result.exit_code == 1
	assert _envelope(result)["error"]["code"] == "INVALID_PARAM"
	assert "关键词" in _envelope(result)["error"]["message"]
	assert _envelope(result)["hints"]["next_actions"] == [
		f"boss --data-dir {tmp_path.resolve()} crawl configure --help"
	]


# ── resume ────────────────────────────────────────────────────────────


def test_resume_background_reports_run_not_found(tmp_path):
	runner = CliRunner()
	_enable_research(runner, tmp_path)
	result = _invoke(runner, tmp_path, "crawl", "resume", "missing", "--background")
	assert result.exit_code == 1
	assert _envelope(result)["error"]["code"] == "CRAWL_RUN_NOT_FOUND"


def test_resume_missing_run_reports_not_found_before_requiring_login(tmp_path):
	"""run 记录在本地：ID 不存在时不该先把人送去登录。

	`_run_service` 会先注入登录 Cookie；登录态缺失时，一个写错的 run_id 会报
	``AUTH_REQUIRED``，登录回来才发现任务不存在。
	"""
	runner = CliRunner()
	_enable_research(runner, tmp_path)

	result = runner.invoke(cli, ["--data-dir", str(tmp_path), "--json", "crawl", "resume", "missing"])

	assert result.exit_code == 1
	payload = _envelope(result)
	assert payload["error"]["code"] == "CRAWL_RUN_NOT_FOUND"
	assert "missing" in payload["error"]["message"]
	_assert_state_commands(payload["hints"]["next_actions"], tmp_path, "crawl start --help", "crawl status --help")


def test_resume_existing_run_without_login_still_requires_auth(tmp_path):
	"""存在性检查不能把「已登录才可恢复」这条前置条件吞掉。"""
	_seed_run(tmp_path, status="stopped")
	runner = CliRunner()
	_enable_research(runner, tmp_path)

	result = runner.invoke(cli, ["--data-dir", str(tmp_path), "--json", "crawl", "resume", "run-1"])

	assert result.exit_code == 1
	assert _envelope(result)["error"]["code"] == "AUTH_REQUIRED"


def test_resume_completed_run_without_login_returns_existing_result(tmp_path, monkeypatch):
	"""已完成的 run 没有恢复工作：先要求登录只会把调用方送去无意义的 boss login（Issue #1412）。"""
	_seed_run(tmp_path, "run-done", status="completed", jobs=2)
	monkeypatch.setattr(
		"boss_agent_cli.commands.crawl._crawl_preflight",
		lambda ctx: pytest.fail("已完成的 run 不应触发登录 / transport 预检"),
	)
	runner = CliRunner()
	_enable_research(runner, tmp_path)

	result = runner.invoke(cli, ["--data-dir", str(tmp_path), "--json", "crawl", "resume", "run-done"])

	assert result.exit_code == 0, result.output
	payload = _envelope(result)
	assert payload["data"]["status"] == "completed"
	assert payload["data"]["jobs_seen"] == 2
	_assert_state_commands(payload["hints"]["next_actions"], tmp_path, "crawl results run-done")


def test_empty_run_id_is_invalid_param_not_run_not_found(tmp_path):
	"""空 run_id 是 argv 少传了值，不是「任务不存在」。

	原样查缓存会报 ``CRAWL_RUN_NOT_FOUND``「未找到 crawl run: 」（冒号后面空着），
	Agent 会以为 run 丢了而重建；``crawl resume ""`` 更会因为先做登录校验而报
	``AUTH_REQUIRED``，把参数写错的人送去重新登录。
	"""
	runner = CliRunner()
	for command in ("status", "stop", "results", "resume"):
		result = _invoke(runner, tmp_path, "crawl", command, "")
		assert result.exit_code == 1, command
		payload = _envelope(result)
		assert payload["error"]["code"] == "INVALID_PARAM", command
		assert "run_id 不能为空" in payload["error"]["message"], command
		_assert_state_commands(payload["hints"]["next_actions"], tmp_path, "crawl start --help", "crawl status --help")
		# 恢复动作要说明「补上已存在的 run_id」或新建任务，而不是「修正参数」。
		assert "run_id" in payload["error"]["recovery_action"], command


def test_resume_background_relaunches_stopped_run(tmp_path, monkeypatch):
	launched: list[tuple[str, int | None, bool]] = []
	monkeypatch.setattr(
		"boss_agent_cli.commands.crawl._launch_background_resume",
		lambda data_dir, run_id, **kwargs: launched.append((run_id, kwargs.get("pages"), kwargs.get("with_detail", False))),
	)
	_seed_run(tmp_path, "run-stopped", status="stopped")
	runner = CliRunner()
	_enable_research(runner, tmp_path)
	result = _invoke(runner, tmp_path, "crawl", "resume", "run-stopped", "--background", "--pages", "3", "--with-detail")
	assert result.exit_code == 0, result.output
	payload = _envelope(result)
	assert payload["data"] == {"run_id": "run-stopped", "status": "queued", "background": True}
	assert launched == [("run-stopped", 3, True)]


@pytest.mark.parametrize("stop_during_launch", [False, True], ids=["resume-stopped", "stop-during-launch"])
def test_resume_background_resets_old_stop_and_honors_stop_during_launch(tmp_path, monkeypatch, stop_during_launch):
	"""显式后台恢复要解除旧停止；启动途中新的 stop 仍须阻止 worker 打开浏览器。"""
	class _Transport:
		def __init__(self):
			self.opened = False
			self.page_calls: list[int] = []

		def open(self):
			self.opened = True
			return []

		def fetch_page(self, query, city_code, page_no):
			self.page_calls.append(page_no)
			return {"code": 0, "zpData": {"jobList": [], "hasMore": False}}

		def close(self):
			pass

	def _launch(data_dir, run_id, **kwargs):
		if stop_during_launch:
			with CacheStore(data_dir / "cache" / "boss_agent.db") as cache:
				cache.request_crawl_stop(run_id)

	transport = _Transport()
	monkeypatch.setattr("boss_agent_cli.commands.crawl._launch_background_resume", _launch)
	monkeypatch.setattr("boss_agent_cli.commands.crawl._transport_factory", lambda *args, **kwargs: transport)
	_seed_run(tmp_path, "run-stopped", status="stopped", jobs=0)
	with CacheStore(tmp_path / "cache" / "boss_agent.db") as cache:
		cache.update_crawl_run_params("run-stopped", CrawlSettings(
			query="AI", city_code="101210100", pages=5, with_detail=False,
			profile_path=tmp_path / "crawl" / "chrome-profile", chrome_path=None,
			cdp_port=9222, hook_profile="none",
		).as_dict())
	runner = CliRunner()
	# 旧停止标记直接写库构造：终态 run 上的 `crawl stop` 现在会被拒绝
	# （Issue #1574），而本测试关心的是后台恢复是否清除旧标记。
	with CacheStore(tmp_path / "cache" / "boss_agent.db") as cache:
		assert cache.request_crawl_stop("run-stopped") is True
	resumed = _invoke(runner, tmp_path, "crawl", "resume", "run-stopped", "--background")
	assert resumed.exit_code == 0, resumed.output
	assert _envelope(resumed)["data"]["status"] == "queued"

	# 执行真实的队列入口与 CrawlService，仅替换浏览器传输；不访问平台。
	worker = _invoke(runner, tmp_path, "crawl", "resume", "run-stopped", "--from-queue")
	assert worker.exit_code == 0, worker.output
	assert _envelope(worker)["data"]["status"] == ("stopped" if stop_during_launch else "completed")
	assert transport.opened is not stop_during_launch
	assert transport.page_calls == ([] if stop_during_launch else [1])
	with CacheStore(tmp_path / "cache" / "boss_agent.db") as cache:
		assert cache.get_crawl_run("run-stopped")["stop_requested"] is stop_during_launch


@pytest.mark.parametrize("status", ["running", "stopped"])
def test_resume_background_does_not_relaunch_an_already_running_job(tmp_path, monkeypatch, status):
	launched: list[str] = []
	monkeypatch.setattr(
		"boss_agent_cli.commands.crawl._launch_background_resume",
		lambda data_dir, run_id, **kwargs: launched.append(run_id),
	)
	_seed_run(tmp_path, "run-active", status=status)
	runner = CliRunner()
	_enable_research(runner, tmp_path)
	with CacheStore(tmp_path / "cache" / "boss_agent.db") as cache:
		cache.request_crawl_stop("run-active")
		service = CrawlService(cache, data_dir=tmp_path, transport_factory=lambda settings: None)
		with service.execution_lock("run-active") as acquired:
			assert acquired
			before = cache.get_crawl_run("run-active")
			result = _invoke(runner, tmp_path, "crawl", "resume", "run-active", "--background")
			assert cache.get_crawl_run("run-active") == before
	# 本次 resume 的意图（清除 stop 让任务继续）没有生效：执行锁被另一执行器
	# 持有，不能以 ok:true 的 running 静默丢弃；报可重试的忙碌（Issue #2410）。
	assert result.exit_code == 1, result.output
	assert _envelope(result)["error"]["code"] == "CRAWL_BUSY"
	assert launched == [], "已在运行的任务重复拉起会产生并发采集，属风控风险"


def test_resume_background_defers_stop_clearing_during_handoff(tmp_path, monkeypatch):
	launched: list[str] = []
	monkeypatch.setattr(
		"boss_agent_cli.commands.crawl._launch_background_resume",
		lambda data_dir, run_id, **kwargs: launched.append(run_id),
	)
	def forbidden_probe(*args, **kwargs):
		raise AssertionError("排队中的 worker 可能即将取锁，父进程不能抢占其执行权")

	monkeypatch.setattr(CrawlService, "execution_lock", forbidden_probe)
	_seed_run(tmp_path, "run-queued", status="queued")
	with CacheStore(tmp_path / "cache" / "boss_agent.db") as cache:
		cache.request_crawl_stop("run-queued")
		before = cache.get_crawl_run("run-queued")
		result = _invoke(CliRunner(), tmp_path, "crawl", "resume", "run-queued", "--background")
		# 交接窗口内的默认 clear_stop 无法应用：不能静默返回 queued 让调用方
		# 误以为 stop 已清除（Issue #2243）；状态与停止标记保持不动。
		assert cache.get_crawl_run("run-queued") == before
	assert result.exit_code == 1, result.output
	assert _envelope(result)["error"]["code"] == "CRAWL_BUSY"
	assert launched == []


@pytest.mark.parametrize("previous_stop", [False, True])
def test_prepare_background_resume_keeps_a_stop_that_arrives_during_preflight(tmp_path, previous_stop):
	"""预检窗口内到达的 stop 不能被当成启动前残留清掉（Issue #1115）。

	父进程持有执行锁、先清旧 stop 再预检；这个窗口里的新 stop 由 worker 的
	`--from-queue` 路径保留，最终在下一个安全点停止。
	"""
	_seed_run(tmp_path, "run-1", status="stopped", jobs=0)
	db_path = tmp_path / "cache" / "boss_agent.db"
	with CacheStore(db_path) as cache:
		if previous_stop:
			assert cache.request_crawl_stop("run-1")

		def preflight() -> None:
			# 另一个进程在预检期间请求停止。
			with CacheStore(db_path) as other:
				assert other.request_crawl_stop("run-1")

		status, should_launch = _prepare_background_resume(
			tmp_path, "run-1", pages=None, with_detail=False, clear_stop=True, preflight=preflight
		)
		assert (status, should_launch) == ("queued", True)
		assert cache.get_crawl_run("run-1")["stop_requested"] is True, "预检期间到达的停止请求必须保留"


def test_prepare_background_resume_restores_the_old_stop_when_preflight_fails(tmp_path):
	"""失败的调用不改动任务：先清后预检也必须把旧 stop 放回去（Issue #1042 / #1115）。"""
	_seed_run(tmp_path, "run-1", status="stopped", jobs=0)
	with CacheStore(tmp_path / "cache" / "boss_agent.db") as cache:
		assert cache.request_crawl_stop("run-1")
		before = cache.get_crawl_run("run-1")

		def failing_preflight() -> None:
			raise RuntimeError("crawl 依赖缺失")

		with pytest.raises(RuntimeError, match="依赖缺失"):
			_prepare_background_resume(
				tmp_path, "run-1", pages=None, with_detail=False, clear_stop=True, preflight=failing_preflight
			)
		assert cache.get_crawl_run("run-1") == before


def test_prepare_background_resume_restores_saturation_metadata_when_preflight_fails(tmp_path):
	_seed_run(tmp_path, "run-1", status="stopped", jobs=0)
	db_path = tmp_path / "cache" / "boss_agent.db"
	with CacheStore(db_path) as cache:
		cache.update_crawl_run(
			"run-1",
			status="stopped",
			next_page=2,
			list_stop_reason="saturation_guard",
			zero_new_pages=2,
			error="连续 2 页没有新增职位，已触发饱和保护",
		)
		before = cache.get_crawl_run("run-1")

		def failing_preflight() -> None:
			raise RuntimeError("crawl 依赖缺失")

		with pytest.raises(RuntimeError, match="依赖缺失"):
			_prepare_background_resume(
				tmp_path, "run-1", pages=None, with_detail=False, clear_stop=False, preflight=failing_preflight
			)
		after = cache.get_crawl_run("run-1")
		assert after["status"] == before["status"] == "stopped"
		assert after["list_stop_reason"] == "saturation_guard"
		assert after["zero_new_pages"] == 2
		assert after["error"] == before["error"]


def test_prepare_background_resume_preserves_a_new_stop_when_preflight_fails(tmp_path):
	_seed_run(tmp_path, "run-1", status="stopped", jobs=0)
	db_path = tmp_path / "cache" / "boss_agent.db"
	with CacheStore(db_path) as cache:
		assert cache.request_crawl_stop("run-1")
		new_stops = []

		def failing_preflight() -> None:
			with CacheStore(db_path) as other:
				assert other.request_crawl_stop("run-1")
				new_stops.append(other.get_crawl_run("run-1"))
			raise RuntimeError("crawl 依赖缺失")

		with pytest.raises(RuntimeError, match="依赖缺失"):
			_prepare_background_resume(
				tmp_path, "run-1", pages=None, with_detail=False, clear_stop=True, preflight=failing_preflight
			)
		after = cache.get_crawl_run("run-1")
		# 失败调用还原恢复前的状态，但预检窗口内到达的新 stop 及其时间戳保留：
		# 不能把比本次标记更新的停止时间回拨（Issue #1115 / #2240）。
		assert after["status"] == "stopped"
		assert after["error"] == ""
		assert after["stop_requested"] is True
		assert after["updated_at"] == new_stops[0]["updated_at"]


def _age_run(tmp_path: Path, run_id: str, seconds: float) -> None:
	"""把任务的最近更新时间往前拨，模拟排队已久。"""
	with sqlite3.connect(tmp_path / "cache" / "boss_agent.db") as conn:
		conn.execute("UPDATE crawl_runs SET updated_at = updated_at - ? WHERE run_id = ?", (seconds, run_id))


@pytest.mark.parametrize("previous_stop", [False, True])
def test_resume_background_relaunches_a_queue_whose_worker_never_took_over(tmp_path, monkeypatch, previous_stop):
	"""worker 被强制终止后任务停在 queued：过了启动窗口，后台恢复要能重新启动（Issue #1045）。"""
	launched: list[str] = []
	monkeypatch.setattr(
		"boss_agent_cli.commands.crawl._launch_background_resume",
		lambda data_dir, run_id, **kwargs: launched.append(run_id),
	)
	_seed_run(tmp_path, "run-queued", status="queued")
	if previous_stop:
		with CacheStore(tmp_path / "cache" / "boss_agent.db") as cache:
			cache.request_crawl_stop("run-queued")
	_age_run(tmp_path, "run-queued", 3600)
	result = _invoke(CliRunner(), tmp_path, "crawl", "resume", "run-queued", "--background")
	assert result.exit_code == 0, result.output
	assert _envelope(result)["data"] == {"run_id": "run-queued", "status": "queued", "background": True}
	assert launched == ["run-queued"]
	with CacheStore(tmp_path / "cache" / "boss_agent.db") as cache:
		assert cache.get_crawl_run("run-queued")["stop_requested"] is False, "显式恢复解除旧停止请求"
	# 重新启动后任务回到启动窗口内：紧接着再恢复一次不会再起一个进程。
	again = _invoke(CliRunner(), tmp_path, "crawl", "resume", "run-queued", "--background")
	assert again.exit_code == 0, again.output
	assert _envelope(again)["data"]["status"] == "queued"
	assert launched == ["run-queued"]


def test_resume_background_leaves_an_overdue_queue_alone_while_an_executor_holds_it(tmp_path, monkeypatch):
	"""排队再久，只要执行锁被占用就有执行器（例如仍在打开浏览器），不能再起一个。"""
	launched: list[str] = []
	monkeypatch.setattr(
		"boss_agent_cli.commands.crawl._launch_background_resume",
		lambda data_dir, run_id, **kwargs: launched.append(run_id),
	)
	_seed_run(tmp_path, "run-queued", status="queued")
	with CacheStore(tmp_path / "cache" / "boss_agent.db") as cache:
		cache.request_crawl_stop("run-queued")
		_age_run(tmp_path, "run-queued", 3600)
		service = CrawlService(cache, data_dir=tmp_path, transport_factory=lambda settings: None)
		with service.execution_lock("run-queued") as acquired:
			assert acquired
			before = cache.get_crawl_run("run-queued")
			result = _invoke(CliRunner(), tmp_path, "crawl", "resume", "run-queued", "--background")
			assert cache.get_crawl_run("run-queued") == before
	# 执行器仍持有锁：本次 resume 的清 stop 意图没有生效，报可重试的忙碌
	# （Issue #2410）。
	assert result.exit_code == 1, result.output
	assert _envelope(result)["error"]["code"] == "CRAWL_BUSY"
	assert launched == []


def test_resume_background_on_an_overdue_queue_still_requires_login(tmp_path, monkeypatch):
	launched: list[str] = []
	monkeypatch.setattr(
		"boss_agent_cli.commands.crawl._launch_background_resume",
		lambda data_dir, run_id, **kwargs: launched.append(run_id),
	)
	_seed_run(tmp_path, "run-queued", status="queued")
	_age_run(tmp_path, "run-queued", 3600)
	with CacheStore(tmp_path / "cache" / "boss_agent.db") as cache:
		before = cache.get_crawl_run("run-queued")
		result = CliRunner().invoke(
			cli, ["--data-dir", str(tmp_path), "--json", "crawl", "resume", "run-queued", "--background"]
		)
		assert cache.get_crawl_run("run-queued") == before
	assert result.exit_code == 1, result.output
	assert _envelope(result)["error"]["code"] == "AUTH_REQUIRED"
	assert launched == []


@pytest.mark.parametrize("age, overdue", [(0, False), (3600, True)], ids=["just-queued", "overdue"])
def test_status_offers_background_resume_only_for_an_overdue_queue(tmp_path, age, overdue):
	"""只轮询 status 等不到已经消失的 worker；刚排队时不提示，避免催着抢占正在启动的进程。"""
	_seed_run(tmp_path, "run-queued", status="queued")
	_age_run(tmp_path, "run-queued", age)
	payload = _envelope(_invoke(CliRunner(), tmp_path, "crawl", "status", "run-queued"))
	assert payload["data"]["status"] == "queued"
	expected = ["crawl results run-queued", "crawl stop run-queued"]
	if overdue:
		expected.append("crawl resume --background run-queued")
	_assert_state_commands(payload["hints"]["next_actions"], tmp_path, *expected)


def test_resume_background_returns_completed_without_relaunch(tmp_path, monkeypatch):
	launched: list[str] = []
	monkeypatch.setattr(
		"boss_agent_cli.commands.crawl._launch_background_resume",
		lambda data_dir, run_id, **kwargs: launched.append(run_id),
	)
	_seed_run(tmp_path, "run-done", status="completed")
	runner = CliRunner()
	_enable_research(runner, tmp_path)
	result = _invoke(runner, tmp_path, "crawl", "resume", "run-done", "--background")
	assert result.exit_code == 0, result.output
	payload = _envelope(result)
	assert payload["data"] == {"run_id": "run-done", "status": "completed", "background": True}
	_assert_state_commands(payload["hints"]["next_actions"], tmp_path, "crawl results run-done")
	assert launched == [], "已完成的 run 没有可恢复的工作，拉起后台进程只会立即退出并谎报 queued"


def test_resume_background_relaunches_completed_run_when_detail_pending(tmp_path, monkeypatch):
	launched: list[tuple[str, bool]] = []
	monkeypatch.setattr(
		"boss_agent_cli.commands.crawl._launch_background_resume",
		lambda data_dir, run_id, **kwargs: launched.append((run_id, bool(kwargs.get("with_detail")))),
	)
	_seed_run(tmp_path, "run-done", status="completed", jobs=2)
	runner = CliRunner()
	_enable_research(runner, tmp_path)
	result = _invoke(runner, tmp_path, "crawl", "resume", "run-done", "--background", "--with-detail")
	assert result.exit_code == 0, result.output
	assert _envelope(result)["data"]["status"] == "queued"
	assert launched == [("run-done", True)], "还有待补详情时必须真正恢复"


def test_resume_background_relaunches_completed_run_when_more_pages_requested(tmp_path, monkeypatch):
	launched: list[tuple[str, int | None]] = []
	monkeypatch.setattr(
		"boss_agent_cli.commands.crawl._launch_background_resume",
		lambda data_dir, run_id, **kwargs: launched.append((run_id, kwargs.get("pages"))),
	)
	_seed_run(tmp_path, "run-done", status="completed")
	runner = CliRunner()
	_enable_research(runner, tmp_path)
	result = _invoke(runner, tmp_path, "crawl", "resume", "run-done", "--background", "--pages", "10")
	assert result.exit_code == 0, result.output
	assert _envelope(result)["data"]["status"] == "queued"
	assert launched == [("run-done", 10)], "列表未采完且请求了更多页时必须真正恢复"


# ── status / stop / results ───────────────────────────────────────────


@pytest.mark.parametrize(
	"directory_name, run_id",
	[("custom-state", "run-1"), ("state 'one'; $STATE", "run 'one'; $RUN")],
)
def test_task_actions_stay_in_original_data_directory(tmp_path, monkeypatch, directory_name, run_id):
	"""默认目录中即使有同名任务，结果、停止和状态链仍要指向原任务。"""
	data_dir = tmp_path / directory_name
	default_home = tmp_path / "default-home"
	default_dir = default_home / ".boss-agent"
	_seed_run(data_dir, run_id, status="running", jobs=2)
	_seed_run(default_dir, run_id, status="running", jobs=1)
	monkeypatch.setenv("HOME", str(default_home))
	runner = CliRunner()
	# running 且持有执行锁才是「真的在跑」，status 才提示 stop（Issue #2465）。
	with exclusive_file_lock(run_lock_path(data_dir / "cache" / "crawl-locks", run_id)) as acquired:
		assert acquired
		result = runner.invoke(cli, ["--data-dir", str(data_dir), "--json", "crawl", "status", run_id])
		assert result.exit_code == 0, result.output
		payload = _envelope(result)
		results_action, stop_action = payload["hints"]["next_actions"]
		results = runner.invoke(cli, shlex.split(results_action)[1:])
		assert results.exit_code == 0, results.output
		assert _envelope(results)["data"]["count"] == 2
		stopped = runner.invoke(cli, shlex.split(stop_action)[1:])
		assert stopped.exit_code == 0, stopped.output
		status_action = _envelope(stopped)["hints"]["next_actions"][0]
		status = runner.invoke(cli, shlex.split(status_action)[1:])
		assert status.exit_code == 0, status.output
	assert _envelope(status)["data"]["jobs_seen"] == 2
	assert shlex.split(payload["data"]["checkpoint"]["resume_command"]) == [
		"boss", "--data-dir", str(data_dir.resolve()), "crawl", "resume", run_id,
	]
	with CacheStore(data_dir / "cache" / "boss_agent.db") as cache:
		assert cache.get_crawl_run(run_id)["stop_requested"] is True
	with CacheStore(default_dir / "cache" / "boss_agent.db") as cache:
		assert cache.get_crawl_run(run_id)["stop_requested"] is False


@pytest.mark.parametrize("directory_name", ["custom-state", "state 'one'; $STATE"])
def test_checkpoint_resume_uses_original_directory_after_chdir(tmp_path, monkeypatch, directory_name):
	"""相对目录的断点命令换到其他工作目录后仍读取原任务。"""
	data_dir = tmp_path / directory_name
	default_home = tmp_path / "default-home"
	_seed_login(data_dir)
	_seed_run(data_dir, "run-1", jobs=2)
	with CacheStore(data_dir / "cache" / "boss_agent.db") as cache:
		cache.update_crawl_run_params("run-1", CrawlSettings(
			query="AI", city_code="101210100", pages=5, with_detail=False,
			profile_path=data_dir / "crawl" / "chrome-profile", chrome_path=None,
			cdp_port=9222, hook_profile="none",
		).as_dict())
	_seed_run(default_home / ".boss-agent", "run-1", jobs=1)
	monkeypatch.setenv("HOME", str(default_home))
	monkeypatch.chdir(tmp_path)
	runner = CliRunner()
	result = runner.invoke(cli, ["--data-dir", directory_name, "--json", "crawl", "status", "run-1"])
	assert result.exit_code == 0, result.output
	resume_command = _envelope(result)["data"]["checkpoint"]["resume_command"]
	other_directory = tmp_path / "elsewhere"
	other_directory.mkdir()
	monkeypatch.chdir(other_directory)
	resumed = runner.invoke(cli, shlex.split(resume_command)[1:])
	assert resumed.exit_code == 0, resumed.output
	payload = _envelope(resumed)
	assert payload["data"]["jobs_seen"] == 2
	_assert_state_commands([payload["data"]["checkpoint"]["resume_command"]], data_dir, "crawl resume run-1")


def test_status_returns_checkpoint_and_detail_progress(tmp_path):
	_seed_run(tmp_path, "run-1", jobs=2)
	runner = CliRunner()
	result = _invoke(runner, tmp_path, "crawl", "status", "run-1")
	assert result.exit_code == 0, result.output
	payload = _envelope(result)
	data = payload["data"]
	assert data["run_id"] == "run-1"
	assert data["query"] == "AI"
	assert data["status"] == "completed"
	# 已结束的 run 上 stop 什么都不会停：只提示读取结果。
	_assert_state_commands(payload["hints"]["next_actions"], tmp_path, "crawl results run-1")


def test_status_running_points_to_results_and_stop(tmp_path):
	_seed_run(tmp_path, "run-1", status="running")
	# 执行器持有执行锁才算在跑；否则 status 会按 stale 提示 resume（Issue #2465）。
	with exclusive_file_lock(run_lock_path(tmp_path / "cache" / "crawl-locks", "run-1")) as acquired:
		assert acquired
		payload = _envelope(_invoke(CliRunner(), tmp_path, "crawl", "status", "run-1"))
	_assert_state_commands(payload["hints"]["next_actions"], tmp_path, "crawl results run-1", "crawl stop run-1")


def test_status_quotes_run_id_in_checkpoint_resume_command(tmp_path):
	"""checkpoint.resume_command 也是可执行提示，run_id 必须按 shell 参数转义。"""
	_seed_run(tmp_path, "run; echo pwn", status="running")
	payload = _envelope(_invoke(CliRunner(), tmp_path, "crawl", "status", "run; echo pwn"))
	assert payload["ok"] is True
	_assert_state_commands([payload["data"]["checkpoint"]["resume_command"]], tmp_path, "crawl resume 'run; echo pwn'")


def test_status_reports_run_not_found(tmp_path):
	result = _invoke(CliRunner(), tmp_path, "crawl", "status", "missing")
	assert result.exit_code == 1
	assert _envelope(result)["error"]["code"] == "CRAWL_RUN_NOT_FOUND"


def test_run_not_found_hint_checks_the_original_directory(tmp_path, monkeypatch):
	"""run_id 打错时，核对提示不能在默认目录里找到同名任务。"""
	data_dir = tmp_path / "custom-state"
	default_dir = tmp_path / "default-home" / ".boss-agent"
	_seed_run(data_dir, "run-1", jobs=2)
	_seed_run(default_dir, "run-1", jobs=1)
	monkeypatch.setenv("HOME", str(tmp_path / "default-home"))
	runner = CliRunner()
	result = runner.invoke(cli, ["--data-dir", str(data_dir), "--json", "crawl", "status", "missing"])
	assert result.exit_code == 1, result.output
	actions = _envelope(result)["hints"]["next_actions"]
	_assert_state_commands(actions, data_dir, "crawl start --help", "crawl status --help")
	status_hint = actions[1].removesuffix(" --help") + " run-1"
	status = runner.invoke(cli, shlex.split(status_hint)[1:])
	assert status.exit_code == 0, status.output
	assert _envelope(status)["data"]["jobs_seen"] == 2, "核对提示应读到原目录的任务，而不是默认目录的同名任务"


def test_status_risk_stopped_reports_operator_unlock(tmp_path, monkeypatch):
	"""risk_stopped 的 checkpoint 不能只给 resume 命令：风险锁会先阻断它。"""
	from boss_agent_cli.api import cdp_risk_lock

	default_dir = tmp_path.parent / "default-home" / ".boss-agent"
	_seed_run(tmp_path, "run-1", status="risk_stopped")
	_seed_run(default_dir, "run-1", status="risk_stopped")
	monkeypatch.setenv("HOME", str(tmp_path.parent / "default-home"))
	cdp_risk_lock.write_lock(tmp_path, None, now=1, reason="ENVIRONMENT_RISK", platform_code=37)
	cdp_risk_lock.write_lock(default_dir, None, now=1, reason="ENVIRONMENT_RISK", platform_code=37)
	runner = CliRunner()
	payload = _envelope(runner.invoke(cli, ["--data-dir", str(tmp_path), "--json", "crawl", "status", "run-1"]))
	data = payload["data"]
	assert data["status"] == "risk_stopped"
	assert data["checkpoint"]["resume_requires_operator_unlock"] is True
	_assert_state_commands([data["checkpoint"]["resume_command"]], tmp_path, "crawl resume run-1")

	actions = payload["hints"]["operator_actions"]
	clean_action = next(action for action in actions if "clean --risk-lock" in action)
	assert "boss clean --risk-lock" not in clean_action
	clean_command = clean_action.split("执行 ", 1)[1].split(" 解除本地阻断", 1)[0]
	_assert_state_commands([clean_command], tmp_path, "clean --risk-lock")
	assert any(data["checkpoint"]["resume_command"] in action for action in actions)
	assert "next_actions" not in payload["hints"]
	# 照人工指引先解锁再恢复：两步都必须作用于原目录，否则会清掉/续跑默认目录的同名任务。
	unlocked = runner.invoke(cli, shlex.split(clean_command)[1:])
	assert unlocked.exit_code == 0, unlocked.output
	assert cdp_risk_lock.read_lock(tmp_path) is None
	assert cdp_risk_lock.read_lock(default_dir) is not None
	resumed = runner.invoke(cli, shlex.split(data["checkpoint"]["resume_command"])[1:])
	assert resumed.exit_code == 1, resumed.output
	assert _envelope(resumed)["error"]["code"] == "AUTH_REQUIRED", "解锁后应继续走到登录前置条件，而不是再次撞本地锁"


def test_status_completed_has_no_unlock_flag(tmp_path):
	_seed_run(tmp_path, "run-1")
	payload = _envelope(_invoke(CliRunner(), tmp_path, "crawl", "status", "run-1"))
	assert "resume_requires_operator_unlock" not in payload["data"]["checkpoint"]
	assert "hints" not in payload or "operator_actions" not in (payload.get("hints") or {})


def test_stop_reports_run_not_found(tmp_path):
	result = _invoke(CliRunner(), tmp_path, "crawl", "stop", "missing")
	assert result.exit_code == 1
	assert _envelope(result)["error"]["code"] == "CRAWL_RUN_NOT_FOUND"


def test_stop_records_the_kill_switch(tmp_path):
	_seed_run(tmp_path, "run-1", status="running")
	# running 且持有执行锁才是「真的在跑」：stop 只写标记（Issue #2465）。
	with exclusive_file_lock(run_lock_path(tmp_path / "cache" / "crawl-locks", "run-1")) as acquired:
		assert acquired
		result = _invoke(CliRunner(), tmp_path, "crawl", "stop", "run-1")
	assert result.exit_code == 0, result.output
	assert _envelope(result)["data"] == {"run_id": "run-1", "status": "stop_requested"}
	with CacheStore(tmp_path / "cache" / "boss_agent.db") as cache:
		assert cache.get_crawl_run("run-1")["stop_requested"] is True


def test_results_filters_by_page_and_detail_status(tmp_path):
	_seed_run(tmp_path, "run-1", jobs=2)
	runner = CliRunner()

	everything = _envelope(_invoke(runner, tmp_path, "crawl", "results", "run-1"))["data"]
	assert everything["count"] == 2
	assert len(everything["jobs"]) == 2

	page_one = _envelope(_invoke(runner, tmp_path, "crawl", "results", "run-1", "--page", "1"))["data"]
	assert page_one["page"] == 1
	assert [job["crawl_page"] for job in page_one["jobs"]] == [1]

	pending = _envelope(_invoke(runner, tmp_path, "crawl", "results", "run-1", "--detail-status", "pending"))["data"]
	assert [job["detail_done"] for job in pending["jobs"]] == [False]

	completed = _envelope(_invoke(runner, tmp_path, "crawl", "results", "run-1", "--detail-status", "completed"))["data"]
	assert [job["detail_done"] for job in completed["jobs"]] == [True]


@pytest.mark.parametrize("run_id", ["run-1", "run 'quoted'; $HOME"])
@pytest.mark.parametrize(
	"filters, selected_indexes",
	[
		((), [0, 1, 2]),
		(("--page", "2"), [1]),
		(("--detail-status", "completed"), [0]),
		(("--page", "2", "--detail-status", "pending"), [1]),
	],
)
def test_results_import_hint_runs_with_visible_selection(tmp_path, monkeypatch, run_id, filters, selected_indexes):
	"""直接执行后继命令：使用原目录，只导入当前结果中的职位。"""
	data_dir = tmp_path / "saved 'crawl'; $STATE"
	_seed_run(data_dir, run_id, jobs=0)
	with CacheStore(data_dir / "cache" / "boss_agent.db") as cache:
		for index in range(3):
			cache.put_crawl_job(
				run_id,
				f"job-{index}",
				page_no=index + 1,
				payload={"security_id": f"sec-{index}", "job_id": f"job-{index}", "title": f"测试职位 {index}"},
				detail_done=index == 0,
			)
	default_home = tmp_path / "default-home"
	monkeypatch.setenv("HOME", str(default_home))
	runner = CliRunner()
	result = runner.invoke(cli, ["--data-dir", str(data_dir), "--json", "crawl", "results", run_id, *filters])
	assert result.exit_code == 0, result.output
	payload = _envelope(result)
	assert len(payload["hints"]["next_actions"]) == 1
	argv = shlex.split(payload["hints"]["next_actions"][0])

	follow = runner.invoke(cli, argv[1:])
	assert follow.exit_code == 0, follow.output
	imported = _envelope(follow)["data"]
	assert imported["selected_count"] == imported["imported_count"] == len(selected_indexes)
	# 选项放在 run_id 之前：run_id 以 ``-`` 开头时 positional_hint 会前置
	# ``--``，写在后面的选项会变成普通参数（Issue #3165）。
	assert argv[:5] == ["boss", "--data-dir", str(data_dir), "crawl", "shortlist"]
	assert argv[5:-1] == [part for job in payload["data"]["jobs"] for part in ("--selector", job["selector"])]
	assert argv[-1] == run_id
	with CacheStore(data_dir / "cache" / "boss_agent.db") as cache:
		assert {job["job_id"] for job in cache.list_shortlist()} == {f"job-{index}" for index in selected_indexes}
	assert not (default_home / ".boss-agent" / "cache" / "boss_agent.db").exists()


@pytest.mark.parametrize("jobs, filters", [(0, ()), (2, ("--page", "99"))])
def test_results_empty_hint_runs_status_in_same_directory(tmp_path, monkeypatch, jobs, filters):
	"""没有返回职位时查看同一任务状态，不能建议空选择的导入。"""
	data_dir = tmp_path / "saved 'crawl'"
	run_id = "empty 'run';"
	_seed_run(data_dir, run_id, jobs=jobs)
	monkeypatch.setenv("HOME", str(tmp_path / "default-home"))
	runner = CliRunner()
	result = runner.invoke(cli, ["--data-dir", str(data_dir), "--json", "crawl", "results", run_id, *filters])
	assert result.exit_code == 0, result.output
	payload = _envelope(result)
	assert payload["data"]["jobs"] == []
	assert len(payload["hints"]["next_actions"]) == 1
	argv = shlex.split(payload["hints"]["next_actions"][0])
	assert argv == ["boss", "--data-dir", str(data_dir), "crawl", "status", run_id]
	follow = runner.invoke(cli, argv[1:])
	assert follow.exit_code == 0, follow.output
	status = _envelope(follow)
	assert status["command"] == "crawl.status"
	assert status["data"]["run_id"] == run_id
	with CacheStore(data_dir / "cache" / "boss_agent.db") as cache:
		assert cache.list_shortlist() == []


@pytest.mark.parametrize("jobs", [0, 2])
def test_results_tty_next_steps_match_envelope(tmp_path, monkeypatch, jobs):
	"""终端 renderer 与信封接收同一条完整后继命令。"""
	_seed_run(tmp_path, jobs=jobs)
	runner = CliRunner()
	args = ["--data-dir", str(tmp_path), "crawl", "results", "run-1"]
	result = runner.invoke(cli, args)
	assert result.exit_code == 0, result.output
	expected = _envelope(result)["hints"]["next_actions"]
	shown = []
	monkeypatch.setattr("boss_agent_cli.display.is_json_mode", lambda ctx: False)
	monkeypatch.setattr(
		"boss_agent_cli.commands.crawl.render_record_result",
		lambda data, *, title, next_steps: shown.extend(next_steps),
	)
	tty_result = runner.invoke(cli, args)
	assert tty_result.exit_code == 0, tty_result.output
	assert shown == expected


def test_results_never_leaks_platform_identifiers(tmp_path):
	_seed_run(tmp_path, "run-1", jobs=1)
	payload = _envelope(_invoke(CliRunner(), tmp_path, "crawl", "results", "run-1"))
	raw = json.dumps(payload, ensure_ascii=False)
	assert "sec-0" not in raw, "security_id 不得出现在 crawl results 输出里"
	assert "job-0" not in raw, "平台职位 ID 不得出现在 crawl results 输出里"


def test_results_reports_run_not_found(tmp_path):
	result = _invoke(CliRunner(), tmp_path, "crawl", "results", "missing")
	assert result.exit_code == 1
	assert _envelope(result)["error"]["code"] == "CRAWL_RUN_NOT_FOUND"


# ── shortlist ─────────────────────────────────────────────────────────


def test_shortlist_requires_exactly_one_selection_mode(tmp_path):
	selectors = _seed_run(tmp_path, "run-1", jobs=1)
	runner = CliRunner()

	neither = _invoke(runner, tmp_path, "crawl", "shortlist", "run-1")
	assert neither.exit_code == 1
	neither_error = _envelope(neither)["error"]
	assert neither_error["code"] == "INVALID_PARAM"
	assert "--all" in neither_error["recovery_action"]
	assert "--selector" in neither_error["recovery_action"]
	_assert_state_commands(_envelope(neither)["hints"]["next_actions"], tmp_path, "crawl results run-1")

	both = _invoke(runner, tmp_path, "crawl", "shortlist", "run-1", "--all", "--selector", selectors[0])
	assert both.exit_code == 1
	assert _envelope(both)["error"]["code"] == "INVALID_PARAM"


def test_shortlist_hint_quotes_run_id_with_shell_metacharacters(tmp_path):
	"""run_id 是自由文本，拼进 next_actions 前必须按 shell 参数转义。

	``boss crawl shortlist 'run; echo pwn'`` 原先把这段原样拼成
	``boss crawl results run; echo pwn``，Agent 照抄会把后半段当成独立命令执行。
	"""
	result = _invoke(CliRunner(), tmp_path, "crawl", "shortlist", "run; echo pwn")
	assert result.exit_code == 1
	payload = _envelope(result)
	assert payload["error"]["code"] == "INVALID_PARAM"
	_assert_state_commands(payload["hints"]["next_actions"], tmp_path, "crawl results 'run; echo pwn'")
	assert payload["hints"]["next_actions"][0] in payload["error"]["recovery_action"]


def test_shortlist_imports_selected_rows_with_tags_and_note(tmp_path):
	selectors = _seed_run(tmp_path, "run-1", jobs=2)
	result = _invoke(
		CliRunner(), tmp_path, "crawl", "shortlist", "run-1",
		"--selector", selectors[0], "--tags", "远程, 大模型 ,", "--note", "值得跟进",
	)
	assert result.exit_code == 0, result.output
	payload = _envelope(result)
	assert payload["ok"] is True
	_assert_state_commands(payload["hints"]["next_actions"][:1], tmp_path, "shortlist list")


def test_shortlist_rejects_unknown_selector(tmp_path):
	_seed_run(tmp_path, "run-1", jobs=1)
	result = _invoke(CliRunner(), tmp_path, "crawl", "shortlist", "run-1", "--selector", "csel_不存在")
	assert result.exit_code == 1
	error = _envelope(result)["error"]
	assert error["code"] == "INVALID_PARAM"
	actions = _envelope(result)["hints"]["next_actions"]
	_assert_state_commands(actions, tmp_path, "crawl results run-1")
	assert actions[0] in error["recovery_action"]


def test_shortlist_reports_run_not_found(tmp_path):
	result = _invoke(CliRunner(), tmp_path, "crawl", "shortlist", "missing", "--all")
	assert result.exit_code == 1
	assert _envelope(result)["error"]["code"] == "CRAWL_RUN_NOT_FOUND"


# ── 后台拉起的命令拼装 ────────────────────────────────────────────────
# `crawl start` 的实际执行靠这段 subprocess 命令；拼错了不会在别处暴露。


def test_background_resume_builds_a_self_contained_resume_command(tmp_path, monkeypatch):
	captured: dict = {}

	class _Popen:
		def __init__(self, command, **kwargs):
			captured["command"] = command
			captured["kwargs"] = kwargs

	monkeypatch.setattr("boss_agent_cli.commands.crawl.subprocess.Popen", _Popen)
	_launch_background_resume(tmp_path, "run-9", pages=3, with_detail=True)

	command = captured["command"]
	assert command[0] == sys.executable, "必须用当前解释器，避免落到系统 python 缺依赖"
	assert command[1:3] == ["-c", "from boss_agent_cli.main import cli; cli()"]
	assert command[command.index("--data-dir") + 1] == str(tmp_path)
	assert command[-5:] == ["resume", "run-9", "--from-queue", "--pages", "3"] or "--with-detail" in command
	assert "--json" in command
	assert "--from-queue" in command, "后台恢复必须带 --from-queue，否则会清掉用户刚下的停止请求"
	assert "--pages" in command and "3" in command
	assert "--with-detail" in command

	assert captured["kwargs"]["stdin"] is subprocess.DEVNULL
	assert captured["kwargs"]["stdout"] is subprocess.DEVNULL
	assert captured["kwargs"]["stderr"] is subprocess.DEVNULL


def test_background_resume_omits_optional_flags_when_not_requested(tmp_path, monkeypatch):
	captured: dict = {}
	monkeypatch.setattr(
		"boss_agent_cli.commands.crawl.subprocess.Popen",
		lambda command, **kwargs: captured.setdefault("command", command),
	)
	_launch_background_resume(tmp_path, "run-9")
	assert "--pages" not in captured["command"]
	assert "--with-detail" not in captured["command"]


# ── _run_service 的错误映射 ───────────────────────────────────────────


def test_resume_maps_missing_run_to_run_not_found(tmp_path, monkeypatch):
	from boss_agent_cli.commands import crawl as crawl_module

	def _missing(self, run_id, **kwargs):
		raise KeyError(run_id)

	monkeypatch.setattr(crawl_module.CrawlService, "resume", _missing)
	runner = CliRunner()
	_enable_research(runner, tmp_path)
	result = _invoke(runner, tmp_path, "crawl", "resume", "run-missing")
	assert result.exit_code == 1
	error = _envelope(result)["error"]
	assert error["code"] == "CRAWL_RUN_NOT_FOUND"
	assert "run-missing" in error["message"]


def test_resume_maps_value_error_to_invalid_param(tmp_path, monkeypatch):
	from boss_agent_cli.commands import crawl as crawl_module

	def _invalid(self, run_id, **kwargs):
		raise ValueError("run 已完成，无需恢复")

	monkeypatch.setattr(crawl_module.CrawlService, "resume", _invalid)
	_seed_run(tmp_path)
	runner = CliRunner()
	_enable_research(runner, tmp_path)
	result = _invoke(runner, tmp_path, "crawl", "resume", "run-1")
	assert result.exit_code == 1
	error = _envelope(result)["error"]
	assert error["code"] == "INVALID_PARAM"
	assert error["message"] == "run 已完成，无需恢复"


def test_resume_foreground_clears_the_stop_request_but_queue_resume_does_not(tmp_path, monkeypatch):
	"""用户手动 resume 应解除停止开关；后台队列恢复不得覆盖用户刚下的 stop。"""
	from boss_agent_cli.commands import crawl as crawl_module

	seen: list[bool] = []

	class _Outcome:
		run_id = "run-1"
		status = "completed"

		def as_dict(self):
			return {"run_id": self.run_id, "status": self.status}

	def _resume(self, run_id, **kwargs):
		seen.append(kwargs["clear_stop"])
		return _Outcome()

	monkeypatch.setattr(crawl_module.CrawlService, "resume", _resume)
	_seed_run(tmp_path)
	runner = CliRunner()
	_enable_research(runner, tmp_path)

	assert _invoke(runner, tmp_path, "crawl", "resume", "run-1").exit_code == 0
	assert _invoke(runner, tmp_path, "crawl", "resume", "run-1", "--from-queue").exit_code == 0
	assert seen == [True, False]


def test_resume_background_maps_launch_failure_to_crawl_unavailable(tmp_path, monkeypatch):
	def _fail(data_dir, run_id, **kwargs):
		raise OSError("spawn failed")

	monkeypatch.setattr("boss_agent_cli.commands.crawl._launch_background_resume", _fail)
	_seed_run(tmp_path, "run-1", status="stopped")
	runner = CliRunner()
	_enable_research(runner, tmp_path)
	result = _invoke(runner, tmp_path, "crawl", "resume", "run-1", "--background")
	assert result.exit_code == 1
	error = _envelope(result)["error"]
	assert error["code"] == "CRAWL_UNAVAILABLE"
	assert error["recoverable"] is True
	assert "crawl resume run-1" in error["recovery_action"]
	assert str(tmp_path.resolve()) in error["recovery_action"]
	# OSError 多来自磁盘满或目录权限，指引必须先查这两项，与 crawl start 一致。
	assert "检查磁盘空间与数据目录权限" in error["recovery_action"]


# ── 本地记录损坏 ──────────────────────────────────────────────────────


def _break_column(
	tmp_path: Path, table: str, column: str, run_id: str = "run-1", *, value: str = "{not json"
) -> None:
	db_path = tmp_path / "cache" / "boss_agent.db"
	with sqlite3.connect(db_path) as conn:
		conn.execute(f"UPDATE {table} SET {column} = ? WHERE run_id = ?", (value, run_id))


@pytest.mark.parametrize(
	"command",
	[
		("crawl", "status", "run-1"),
		("crawl", "results", "run-1"),
		("crawl", "resume", "run-1", "--background"),
		("crawl", "shortlist", "run-1", "--all"),
	],
)
def test_corrupt_run_params_reports_envelope_instead_of_traceback(tmp_path, command):
	"""run 的 params 写坏后，每个只读子命令都要给信封，而不是 json.loads traceback。"""
	_seed_run(tmp_path, "run-1", status="stopped")
	_break_column(tmp_path, "crawl_runs", "params")
	runner = CliRunner()
	_enable_research(runner, tmp_path)
	result = _invoke(runner, tmp_path, *command)
	assert result.exit_code == 1, result.output
	error = _envelope(result)["error"]
	assert error["code"] == "CACHE_RECORD_INVALID"
	assert error["recoverable"] is True
	assert "params" in error["message"]
	_assert_state_commands(_envelope(result)["hints"]["next_actions"][:1], tmp_path, "crawl start --help")


def test_corrupt_hook_results_reports_envelope(tmp_path):
	_seed_run(tmp_path, "run-1")
	_break_column(tmp_path, "crawl_runs", "hook_results")
	result = _invoke(CliRunner(), tmp_path, "crawl", "status", "run-1")
	assert result.exit_code == 1, result.output
	assert _envelope(result)["error"]["code"] == "CACHE_RECORD_INVALID"


def test_corrupt_job_payload_reports_envelope(tmp_path):
	"""职位行写坏时 results 也要给信封：payload 是唯一真源，读不出就不能假装成功。"""
	_seed_run(tmp_path, "run-1")
	db_path = tmp_path / "cache" / "boss_agent.db"
	with sqlite3.connect(db_path) as conn:
		conn.execute("UPDATE crawl_jobs SET payload = ? WHERE rowid = 1", ("{not json",))
	result = _invoke(CliRunner(), tmp_path, "crawl", "results", "run-1")
	assert result.exit_code == 1, result.output
	error = _envelope(result)["error"]
	assert error["code"] == "CACHE_RECORD_INVALID"
	assert "payload" in error["message"]


def test_corrupt_run_record_in_foreground_resume_is_not_invalid_param(tmp_path, monkeypatch):
	"""CacheRecordInvalid 是 ValueError 子类，必须排在 INVALID_PARAM 兜底之前。"""
	_seed_run(tmp_path, "run-1", status="stopped")
	_break_column(tmp_path, "crawl_runs", "params")
	runner = CliRunner()
	_enable_research(runner, tmp_path)
	result = _invoke(runner, tmp_path, "crawl", "resume", "run-1")
	assert result.exit_code == 1, result.output
	assert _envelope(result)["error"]["code"] == "CACHE_RECORD_INVALID"


def test_structurally_drifted_params_reports_envelope(tmp_path):
	"""合法 JSON 但不是 object 时，后续 .get() 会抛 AttributeError，同样必须在读取边界拦下。"""
	_seed_run(tmp_path, "run-1")
	_break_column(tmp_path, "crawl_runs", "params", value='"not-an-object"')
	result = _invoke(CliRunner(), tmp_path, "crawl", "status", "run-1")
	assert result.exit_code == 1, result.output
	error = _envelope(result)["error"]
	assert error["code"] == "CACHE_RECORD_INVALID"
	assert "JSON object" in error["message"]


_BASE_PARAMS = {"query": "AI", "city_code": "101210100", "pages": 5, "with_detail": False}


@pytest.mark.parametrize(
	("overrides", "field"),
	[
		({"query": "<missing>"}, "query"),
		({"city_code": "<missing>"}, "city_code"),
		({"pages": "<missing>"}, "pages"),
		({"with_detail": "<missing>"}, "with_detail"),
		({"query": 5}, "query"),
		({"city_code": ["101210100"]}, "city_code"),
		({"pages": "abc"}, "pages"),
		({"pages": None}, "pages"),
		({"pages": True}, "pages"),
		({"with_detail": "yes"}, "with_detail"),
	],
)
@pytest.mark.parametrize("background", [False, True])
def test_drifted_run_params_report_cache_record_invalid(tmp_path, monkeypatch, overrides, field, background):
	"""缺键与类型漂移属于记录损坏，不能报成「未找到 crawl run: <字段名>」（Issue #1117）。"""
	_seed_run(tmp_path, "run-1", status="stopped")
	params = dict(_BASE_PARAMS)
	for key, value in overrides.items():
		if value == "<missing>":
			params.pop(key)
		else:
			params[key] = value
	_break_column(tmp_path, "crawl_runs", "params", value=json.dumps(params))
	with CacheStore(tmp_path / "cache" / "boss_agent.db") as cache:
		cache.request_crawl_stop("run-1")
		before = cache.get_crawl_run("run-1")
	probes = []
	launches = []
	if background:
		monkeypatch.setattr(
			"boss_agent_cli.commands.crawl._crawl_preflight", lambda ctx: probes.append("preflight") or ({}, "")
		)
		monkeypatch.setattr(
			"boss_agent_cli.commands.crawl._launch_background_resume", lambda *args, **kwargs: launches.append("launch")
		)
	runner = CliRunner()
	_enable_research(runner, tmp_path)
	args = ["crawl", "resume", "run-1", *(["--background"] if background else [])]
	result = _invoke(runner, tmp_path, *args)
	assert result.exit_code == 1, result.output
	error = _envelope(result)["error"]
	assert error["code"] == "CACHE_RECORD_INVALID"
	assert field in error["message"]
	assert error["recoverable"] is True
	# 记录损坏不是「任务不存在」：恢复指引必须是重建任务，而不是换一个 run_id。
	assert "未找到 crawl run" not in error["message"]
	_assert_state_commands(_envelope(result)["hints"]["next_actions"][:1], tmp_path, "crawl start --help")
	assert probes == [] and launches == [], "损坏断点必须在预检和启动 worker 之前拒绝（Issue #1125）"
	with CacheStore(tmp_path / "cache" / "boss_agent.db") as cache:
		assert cache.get_crawl_run("run-1") == before, "失败恢复不能清 stop 或刷新时间戳"


def test_structurally_drifted_hook_results_reports_envelope(tmp_path):
	_seed_run(tmp_path, "run-1")
	_break_column(tmp_path, "crawl_runs", "hook_results", value='{"not": "a list"}')
	result = _invoke(CliRunner(), tmp_path, "crawl", "status", "run-1")
	assert result.exit_code == 1, result.output
	assert "JSON array" in _envelope(result)["error"]["message"]


def test_run_not_found_carries_recovery_and_hints(tmp_path):
	"""run_id 写错时给出新建与核对两条可执行下一步，而不是「职位不存在」。"""
	result = _invoke(CliRunner(), tmp_path, "crawl", "status", "missing")

	assert result.exit_code == 1
	payload = _envelope(result)
	assert payload["error"]["code"] == "CRAWL_RUN_NOT_FOUND"
	assert payload["error"]["recovery_action"]
	_assert_state_commands(payload["hints"]["next_actions"], tmp_path, "crawl start --help", "crawl status --help")


def _block_crawl_runtime(monkeypatch, *names: str) -> None:
	"""让 crawl 可选依赖表现为未安装：默认安装不带 `[crawl]`。"""
	for name in names or ("DrissionPage", "openpyxl"):
		monkeypatch.setitem(sys.modules, name, None)


def _run_count(tmp_path: Path) -> int:
	return len(_all_run_ids(tmp_path)) if (tmp_path / "cache" / "boss_agent.db").exists() else 0


def _assert_runtime_missing(payload: dict, tmp_path: Path, command: str) -> None:
	assert payload["ok"] is False
	assert payload["command"] == command
	error = payload["error"]
	assert error["code"] == "CRAWL_UNAVAILABLE"
	assert error["recoverable"] is True
	assert extras_requirement("crawl") in error["recovery_action"]
	assert f"boss --data-dir {tmp_path.resolve()} crawl configure" in error["recovery_action"]
	# 恢复同一个任务只会复现：不能给出 Agent 可以照抄的后继命令。
	assert "next_actions" not in payload["hints"]
	assert any(
		f'uv tool install "{extras_requirement("crawl")}"' in action
		for action in payload["hints"]["operator_actions"]
	)


@pytest.mark.parametrize("missing", ["DrissionPage", "openpyxl"])
def test_run_without_crawl_dependencies_fails_before_creating_a_run(tmp_path, monkeypatch, missing):
	"""默认安装下不能回成功信封加恢复指引，也不能留下执行不了的任务（Issue #1050）。"""
	_block_crawl_runtime(monkeypatch, missing)
	runner = CliRunner()
	_enable_research(runner, tmp_path)
	result = _invoke(runner, tmp_path, "crawl", "run", "AI", "--city", "杭州")
	assert result.exit_code == 1, result.output
	payload = _envelope(result)
	_assert_runtime_missing(payload, tmp_path, "crawl.run")
	assert missing in payload["error"]["message"]
	assert _run_count(tmp_path) == 0


def test_run_reports_missing_crawl_dependencies_before_asking_for_login(tmp_path, monkeypatch):
	"""没装依赖时登录也无法采集：不应先把调用方送去登录。"""
	_block_crawl_runtime(monkeypatch)
	result = CliRunner().invoke(cli, ["--data-dir", str(tmp_path), "--json", "crawl", "run", "AI", "--city", "杭州"])
	assert result.exit_code == 1, result.output
	_assert_runtime_missing(_envelope(result), tmp_path, "crawl.run")


def test_run_reports_a_blank_query_before_the_dependency_check(tmp_path, monkeypatch):
	"""参数写错的人不该先被要求安装依赖。"""
	_block_crawl_runtime(monkeypatch)
	result = _invoke(CliRunner(), tmp_path, "crawl", "run", " ", "--city", "杭州")
	assert result.exit_code == 1, result.output
	assert _envelope(result)["error"]["code"] == "INVALID_PARAM"


def test_start_without_crawl_dependencies_creates_no_run_and_starts_no_worker(tmp_path, monkeypatch):
	launched: list[str] = []
	monkeypatch.setattr(
		"boss_agent_cli.commands.crawl._launch_background_resume",
		lambda data_dir, run_id, **kwargs: launched.append(run_id),
	)
	_block_crawl_runtime(monkeypatch)
	result = _invoke(CliRunner(), tmp_path, "crawl", "start", "AI", "--city", "杭州")
	assert result.exit_code == 1, result.output
	_assert_runtime_missing(_envelope(result), tmp_path, "crawl.start")
	assert launched == []
	assert _run_count(tmp_path) == 0


def test_resume_background_without_crawl_dependencies_leaves_the_run_untouched(tmp_path, monkeypatch):
	launched: list[str] = []
	monkeypatch.setattr(
		"boss_agent_cli.commands.crawl._launch_background_resume",
		lambda data_dir, run_id, **kwargs: launched.append(run_id),
	)
	_seed_run(tmp_path, "run-1", status="stopped", jobs=0)
	with CacheStore(tmp_path / "cache" / "boss_agent.db") as cache:
		assert cache.request_crawl_stop("run-1")
	_block_crawl_runtime(monkeypatch)
	result = _invoke(CliRunner(), tmp_path, "crawl", "resume", "run-1", "--background")
	assert result.exit_code == 1, result.output
	_assert_runtime_missing(_envelope(result), tmp_path, "crawl.resume")
	assert launched == []
	with CacheStore(tmp_path / "cache" / "boss_agent.db") as cache:
		run = cache.get_crawl_run("run-1")
	assert run["status"] == "stopped"
	assert run["stop_requested"] is True, "失败的调用不解除停止请求"


def test_resume_background_without_crawl_dependencies_still_reports_a_completed_run(tmp_path, monkeypatch):
	"""没有待恢复工作的任务不需要采集依赖。"""
	_seed_run(tmp_path, "run-1", status="completed")
	_block_crawl_runtime(monkeypatch)
	result = _invoke(CliRunner(), tmp_path, "crawl", "resume", "run-1", "--background")
	assert result.exit_code == 0, result.output
	assert _envelope(result)["data"]["status"] == "completed"


def test_foreground_resume_without_crawl_dependencies_reports_unavailable(tmp_path, monkeypatch):
	_seed_run(tmp_path, "run-1", status="stopped", jobs=0)
	_block_crawl_runtime(monkeypatch)
	result = _invoke(CliRunner(), tmp_path, "crawl", "resume", "run-1")
	assert result.exit_code == 1, result.output
	_assert_runtime_missing(_envelope(result), tmp_path, "crawl.resume")
	with CacheStore(tmp_path / "cache" / "boss_agent.db") as cache:
		run = cache.get_crawl_run("run-1")
	assert (run["status"], run["error"]) == ("stopped", "")


def test_queued_worker_without_crawl_dependencies_records_the_cause(tmp_path, monkeypatch):
	"""worker 的信封没人看得到：依赖缺失也要把原因写回任务。"""
	_seed_run(tmp_path, "run-queued", status="queued", jobs=0)
	_block_crawl_runtime(monkeypatch)
	worker = _invoke(CliRunner(), tmp_path, "crawl", "resume", "run-queued", "--from-queue")
	assert worker.exit_code == 1, worker.output
	assert _envelope(worker)["error"]["code"] == "CRAWL_UNAVAILABLE"
	with CacheStore(tmp_path / "cache" / "boss_agent.db") as cache:
		run = cache.get_crawl_run("run-queued")
	assert run["status"] == "stopped"
	assert "CRAWL_UNAVAILABLE" in run["error"]
	assert extras_requirement("crawl") in run["error"]


@pytest.mark.parametrize(
	("args", "status"),
	[
		(("status", "run-1"), "stopped"),
		(("results", "run-1"), "stopped"),
		# 停止只对 queued / running 生效；终态 run 的 CRAWL_RUN_FINISHED 同样
		# 不依赖 crawl 运行依赖（Issue #1574）。
		(("stop", "run-1"), "running"),
	],
)
def test_local_crawl_commands_do_not_need_crawl_dependencies(tmp_path, monkeypatch, args, status):
	_seed_run(tmp_path, "run-1", status=status)
	_block_crawl_runtime(monkeypatch)
	result = _invoke(CliRunner(), tmp_path, "crawl", *args)
	assert result.exit_code == 0, result.output


def test_run_whose_browser_reports_missing_dependencies_is_not_offered_a_resume(tmp_path, monkeypatch):
	"""模块可定位但导入失败（安装损坏）：预检放行后也不能落成成功信封加恢复指引。"""
	from boss_agent_cli.crawler.controls import CrawlRuntimeUnavailable

	class _BrokenSession:
		def __init__(self, **kwargs):
			pass

		def open(self):
			raise CrawlRuntimeUnavailable("crawl 需要 DrissionPage；请安装 boss-agent-cli[crawl]")

		def close(self, **kwargs):
			pass

	monkeypatch.setattr("boss_agent_cli.commands.crawl.DrissionCrawlerSession", _BrokenSession)
	runner = CliRunner()
	_enable_research(runner, tmp_path)
	result = _invoke(runner, tmp_path, "crawl", "run", "AI", "--city", "杭州")
	assert result.exit_code == 1, result.output
	_assert_runtime_missing(_envelope(result), tmp_path, "crawl.run")
	# 任务此时已经创建：断点保留为 stopped 并带原因，装好依赖后按原 run_id 恢复。
	[run_id] = _all_run_ids(tmp_path)
	with CacheStore(tmp_path / "cache" / "boss_agent.db") as cache:
		run = cache.get_crawl_run(run_id)
	assert run["status"] == "stopped"
	assert "DrissionPage" in run["error"]
	assert run["next_page"] == 1


def test_crawl_status_rewrites_bare_commands_in_stored_error(tmp_path):
	"""``data.error`` 里嵌的裸命令要指向本次运行的数据目录（Issue #1097）。

	``CrawlRiskError`` 在 ``crawler/`` 层构造时没有 CLI 上下文，文案里是裸
	``boss clean --risk-lock``；出口要按与 ``hints`` 相同的口径改写。
	"""
	_seed_run(tmp_path, "run-risk", status="risk_stopped")
	with CacheStore(tmp_path / "cache" / "boss_agent.db") as cache:
		cache.update_crawl_run(
			"run-risk",
			status="risk_stopped",
			next_page=1,
			error="当前采集已停止并保存断点；由用户执行 boss clean --risk-lock 再显式继续。",
		)
	result = _invoke(CliRunner(), tmp_path, "crawl", "status", "run-risk")
	assert result.exit_code == 0, result.output
	error = _envelope(result)["data"]["error"]
	assert f"boss --data-dir {tmp_path.resolve()} clean --risk-lock" in error
	assert "由用户执行 boss clean --risk-lock" not in error


# ── 本地失败路径：Cookie 注入 / Hook 目录 / 导出目录（Issue #1405/#1408/#1409） ──


class _RunOptions:
	def set_local_port(self, port: int) -> None:
		pass

	def set_user_data_path(self, path: str) -> None:
		pass

	def existing_only(self, on_off: bool = True) -> None:
		pass

	def set_browser_path(self, path: str) -> None:
		pass

	def set_user_agent(self, user_agent: str) -> None:
		pass


class _InjectionFailPage:
	url = "https://www.zhipin.com/web/user/?ka=header-login"
	html = "<html><body>扫码登录</body></html>"

	def get(self, url: str) -> None:
		pass

	def quit(self) -> None:
		pass

	class set:
		@staticmethod
		def cookies(items) -> None:
			raise RuntimeError("fixture cdp cookie denied")


class _SecurityPage:
	url = "https://www.zhipin.com/web/passport/zp/403.html?code=31"
	html = "<html><title>访问受限</title></html>"

	def get(self, url: str) -> None:
		pass

	def quit(self) -> None:
		pass


def _fake_drissionpage(monkeypatch, page) -> None:
	monkeypatch.setitem(
		sys.modules,
		"DrissionPage",
		types.SimpleNamespace(ChromiumOptions=_RunOptions, ChromiumPage=lambda options: page),
	)


def test_cookie_injection_failure_returns_auth_required_without_risk_lock(tmp_path, monkeypatch):
	"""本地 set.cookies 失败 + 登录页：ok:false、AUTH_REQUIRED，且不得写风险锁（Issue #1405）。"""
	from boss_agent_cli.api import cdp_risk_lock

	_fake_drissionpage(monkeypatch, _InjectionFailPage())
	runner = CliRunner()
	_enable_research(runner, tmp_path)

	result = _invoke(runner, tmp_path, "crawl", "run", "AI", "--city", "杭州")

	assert result.exit_code == 1, result.output
	payload = _envelope(result)
	assert payload["ok"] is False
	error = payload["error"]
	assert error["code"] == "AUTH_REQUIRED"
	assert error["recoverable"] is True
	assert "Cookie 注入失败" in error["message"]
	assert cdp_risk_lock.read_lock(tmp_path) is None, "本地注入失败不能落平台风险锁"
	with CacheStore(tmp_path / "cache" / "boss_agent.db") as cache:
		run = cache.get_crawl_run(_all_run_ids(tmp_path)[0])
	assert run["status"] == "stopped"
	assert run["status"] != "risk_stopped"


def test_real_security_page_still_risk_stops_and_writes_the_lock(tmp_path, monkeypatch):
	"""真正的安全页仍是 risk_stopped 硬边界：保持 Chrome 并写风险锁（Issue #1405 的对照）。"""
	from boss_agent_cli.api import cdp_risk_lock

	_fake_drissionpage(monkeypatch, _SecurityPage())
	runner = CliRunner()
	_enable_research(runner, tmp_path)

	result = _invoke(runner, tmp_path, "crawl", "run", "AI", "--city", "杭州")

	assert result.exit_code == 0, result.output
	payload = _envelope(result)
	assert payload["data"]["status"] == "risk_stopped"
	lock = cdp_risk_lock.read_lock(tmp_path)
	assert lock is not None
	assert lock.reason == "ENVIRONMENT_RISK"


class _HookFailureTransport:
	def open(self):
		raise HookRegistrationError(
			[HookInjection(name="hook_clear", success=False, reason="fixture cdp denied")],
			hook_dir=Path("/fixture/hooks"),
		)

	def close(self, **kwargs) -> None:
		pass


def test_runtime_hook_registration_failure_is_local_io_error(tmp_path, monkeypatch):
	"""Hook 注入失败不能被兜成可重试的 stopped + resume 指引（Issue #1408）。"""
	monkeypatch.setattr(
		"boss_agent_cli.commands.crawl._seeded_transport_factory",
		lambda ctx: lambda settings: _HookFailureTransport(),
	)
	runner = CliRunner()
	_enable_research(runner, tmp_path)

	result = _invoke(runner, tmp_path, "crawl", "run", "AI", "--city", "杭州")

	assert result.exit_code == 1, result.output
	error = _envelope(result)["error"]
	assert error["code"] == "LOCAL_IO_ERROR"
	assert error["recoverable"] is False
	assert "/fixture/hooks" in error["message"]
	assert "hook_clear" in error["message"]
	assert "/fixture/hooks" in error["recovery_action"]


def test_resume_rejects_invalid_hook_dir_before_opening_browser(tmp_path, monkeypatch):
	"""resume 没有 --hook-dir 可修复坏目录：打开浏览器前按确定性本地失败拒绝（Issue #1460）。"""
	missing = tmp_path / "missing-hooks"
	db_path = tmp_path / "cache" / "boss_agent.db"
	db_path.parent.mkdir(parents=True, exist_ok=True)
	with CacheStore(db_path) as cache:
		cache.create_crawl_run(
			"run-hook",
			CrawlSettings(
				query="AI", city_code="101210100", pages=1, with_detail=False,
				profile_path=tmp_path / "profile", chrome_path=None, cdp_port=9222,
				hook_profile="screenshot-full", hook_dir=missing,
				operating_mode="research",
			).as_dict(),
			str(tmp_path / "crawl" / "runs" / "run-hook"),
			status="stopped",
		)
		before = cache.get_crawl_run("run-hook")

	def forbidden(*args, **kwargs):
		raise AssertionError("坏 Hook 目录不应构造浏览器")

	monkeypatch.setattr("boss_agent_cli.commands.crawl._transport_factory", forbidden)
	runner = CliRunner()
	_enable_research(runner, tmp_path)

	result = _invoke(runner, tmp_path, "crawl", "resume", "run-hook")

	assert result.exit_code == 1, result.output
	error = _envelope(result)["error"]
	assert error["code"] == "LOCAL_IO_ERROR"
	assert error["recoverable"] is False
	assert str(missing) in error["message"]
	assert str(missing) in error["recovery_action"]
	assert "SHA256SUMS" in error["recovery_action"]
	assert "crawl configure" not in error["recovery_action"]
	with CacheStore(db_path) as cache:
		assert cache.get_crawl_run("run-hook") == before, "预检失败不能改动断点"


def _write_hook_dir(root: Path) -> Path:
	root.mkdir(parents=True, exist_ok=True)
	lines: list[str] = []
	for index, (_, filename) in enumerate(HOOK_SCRIPT_NAMES, 1):
		payload = f"globalThis.hook{index} = true;\n".encode()
		(root / filename).write_bytes(payload)
		lines.append(f"{filename} {sha256(payload).hexdigest()}")
	(root / "SHA256SUMS").write_text("\n".join(lines) + "\n", encoding="ascii")
	return root


def test_relative_hook_dir_is_stored_as_an_absolute_path(tmp_path, monkeypatch):
	"""--hook-dir 相对路径必须 resolve：断点换 cwd 后仍指向同一目录（Issue #1408）。"""
	captured: dict[str, CrawlSettings] = {}

	class _Outcome:
		run_id = "run-hook"
		status = "completed"
		output_paths: dict[str, str] = {}

		def as_dict(self) -> dict:
			return {"run_id": self.run_id, "status": self.status, "output_paths": {}}

	def _capture(self, settings):
		captured["settings"] = settings
		return _Outcome()

	monkeypatch.setattr(CrawlService, "create_and_run", _capture)
	monkeypatch.setattr("boss_agent_cli.commands.crawl._seeded_transport_factory", lambda ctx: lambda settings: None)
	monkeypatch.chdir(tmp_path)
	_write_hook_dir(tmp_path / "hooks")
	runner = CliRunner()
	_enable_research(runner, tmp_path)

	result = _invoke(
		runner, tmp_path, "crawl", "run", "AI", "--city", "杭州",
		"--hook-profile", "screenshot-full", "--hook-dir", "hooks",
	)

	assert result.exit_code == 0, result.output
	hook_dir = captured["settings"].hook_dir
	assert hook_dir == (tmp_path / "hooks").resolve()
	assert hook_dir.is_absolute()
	assert Path(str(captured["settings"].as_dict()["hook"]["directory"])).is_absolute()


class _OnePageTransport:
	def open(self) -> list:
		return []

	def fetch_page(self, query: str, city_code: str, page_no: int) -> dict:
		return {"code": 0, "zpData": {"jobList": [], "hasMore": False}}

	def close(self, **kwargs) -> None:
		pass


def test_export_directory_blocked_by_a_file_returns_local_io_error(tmp_path, monkeypatch):
	"""输出目录被同名文件占用：ok:false + LOCAL_IO_ERROR，不再提示可以 resume 修好（Issue #1409）。"""
	cache = CacheStore(tmp_path / "cache" / "boss_agent.db")
	with cache:
		service = CrawlService(cache, data_dir=tmp_path, transport_factory=lambda settings: None)
		run_id = service.create(
			CrawlSettings(
				query="AI", city_code="101210100", pages=1, with_detail=False,
				profile_path=tmp_path / "profile", chrome_path=None, cdp_port=9222,
				hook_profile="none", operating_mode="research",
			)
		)
	output_dir = tmp_path / "crawl" / "runs" / run_id
	output_dir.parent.mkdir(parents=True, exist_ok=True)
	output_dir.write_text("not a directory", encoding="utf-8")
	monkeypatch.setattr(
		"boss_agent_cli.commands.crawl._seeded_transport_factory",
		lambda ctx: lambda settings: _OnePageTransport(),
	)
	runner = CliRunner()
	_enable_research(runner, tmp_path)

	result = _invoke(runner, tmp_path, "crawl", "resume", run_id)

	assert result.exit_code == 1, result.output
	error = _envelope(result)["error"]
	assert error["code"] == "LOCAL_IO_ERROR"
	assert error["recoverable"] is False
	assert str(output_dir.parent) in error["message"]
	assert "FileExistsError" in error["message"]
	with CacheStore(tmp_path / "cache" / "boss_agent.db") as cache:
		assert cache.get_crawl_run(run_id)["status"] == "stopped"
