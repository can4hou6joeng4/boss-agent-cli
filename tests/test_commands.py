
from cli_runner_helpers import separated_cli_runner
import json
import shlex
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch, MagicMock

import pytest
from click.testing import CliRunner
from boss_agent_cli.display import risk_error_message
from boss_agent_cli.index_cache import save_index
from boss_agent_cli.main import cli
from boss_agent_cli.search_filters import SearchPipelinePlatformError

_DEFAULT_DATA_DIR = str((Path.home() / ".boss-agent").resolve())


def _ctx_mock(mock_cls):
	"""Make mock class support context manager (with ... as client:)."""
	instance = mock_cls.return_value
	instance.__enter__ = lambda self: self
	instance.__exit__ = lambda self, *a: None
	instance.unwrap_data.side_effect = lambda response: response.get("zpData") if "zpData" in response else response.get("data")
	instance.is_success.side_effect = lambda response: response.get("code", 0) in (0, 200)
	instance.claim_candidate_action.return_value = None
	return instance


def test_schema_command():
	runner = CliRunner()
	result = runner.invoke(cli, ["schema"])
	assert result.exit_code == 0
	parsed = json.loads(result.output)
	assert parsed["ok"] is True
	assert parsed["command"] == "schema"
	assert "search" in parsed["data"]["commands"]
	assert "login" in parsed["data"]["commands"]
	assert "greet" in parsed["data"]["commands"]
	assert "AUTH_EXPIRED" in parsed["data"]["error_codes"]
	assert "stdout" in parsed["data"]["conventions"]


@patch("boss_agent_cli.commands.login.AuthManager")
def test_login_cdp_connection_error_returns_json_envelope(mock_auth_cls):
	mock_auth_cls.return_value.login.side_effect = ConnectionError("CDP 不可用")
	runner = separated_cli_runner()
	result = runner.invoke(cli, ["login", "--cdp"])
	assert result.exit_code == 1
	assert result.stderr == ""
	parsed = json.loads(result.output)
	assert parsed["ok"] is False
	assert parsed["command"] == "login"
	assert parsed["error"]["code"] == "CDP_UNAVAILABLE"
	assert "Chrome 调试连接不可用" in parsed["error"]["message"]
	assert parsed["error"]["recoverable"] is True
	assert shlex.split(parsed["error"]["recovery_action"]) == [
		"boss", "--data-dir", _DEFAULT_DATA_DIR, "login",
	]


@patch("boss_agent_cli.commands.status.AuthManager")
def test_status_not_logged_in(mock_auth_cls):
	mock_auth_cls.return_value.check_status.return_value = None
	runner = CliRunner()
	result = runner.invoke(cli, ["status"])
	assert result.exit_code == 1
	parsed = json.loads(result.output)
	assert parsed["ok"] is False
	assert parsed["error"]["code"] == "AUTH_REQUIRED"
	assert parsed["hints"]["auth_health"]["primary_name"] == "wt2"
	assert parsed["hints"]["auth_health"]["secondary_name"] == "stoken"


@patch("boss_agent_cli.commands.status.AuthManager")
def test_status_logged_in_happy_path(mock_auth_cls):
	"""默认状态检查只读取本地健康状态，不请求平台。"""
	mock_auth_cls.return_value.check_status.return_value = {"cookies": {"wt2": "x"}, "stoken": "s"}

	runner = CliRunner()
	result = runner.invoke(cli, ["--json", "status"])
	assert result.exit_code == 0
	parsed = json.loads(result.output)
	assert parsed["ok"] is True
	assert parsed["data"]["logged_in"] is True
	assert parsed["data"]["live"] is False
	assert parsed["data"]["auth_state"] == "complete"
	assert parsed["data"]["user_name"] is None
	assert "checks" in parsed["data"]


@patch("boss_agent_cli.commands.status.AuthManager")
def test_status_tty_risk_lock_hint_keeps_custom_data_dir(mock_auth_cls, tmp_path, monkeypatch):
	"""风控锁提示必须指向本次 --data-dir（Issue #1087）。"""
	import io

	from rich.console import Console

	from boss_agent_cli.api import cdp_risk_lock
	from boss_agent_cli.display import shell_argument

	mock_auth_cls.return_value.check_status.return_value = {"cookies": {"wt2": "x"}, "stoken": "s"}
	cdp_risk_lock.write_lock(tmp_path, cdp_risk_lock.hash_stoken("synthetic-stoken"), reason="ENVIRONMENT_RISK")
	stream = io.StringIO()
	monkeypatch.setattr("boss_agent_cli.display.console", Console(file=stream, force_terminal=False, width=400))
	monkeypatch.setattr("boss_agent_cli.display.is_json_mode", lambda ctx: False)

	result = CliRunner().invoke(cli, ["--data-dir", str(tmp_path), "status"])

	assert result.exit_code == 0
	expected = f"boss --data-dir {shell_argument(str(tmp_path.resolve()))} clean --risk-lock"
	output = stream.getvalue()
	assert expected in output
	assert "执行 boss clean --risk-lock" not in output


@patch("boss_agent_cli.commands.status.get_platform_instance")
@patch("boss_agent_cli.commands.status.AuthManager")
def test_status_live_logged_in_unknown_user(mock_auth_cls, mock_client_cls):
	"""user_info 缺失 name 字段时应回退到默认占位"""
	mock_auth_cls.return_value.check_status.return_value = {"cookies": {"wt2": "x"}, "stoken": "s"}
	mock_client = mock_client_cls.return_value
	mock_client.__enter__ = lambda self: self
	mock_client.__exit__ = lambda self, *a: None
	mock_client.is_success.return_value = True
	mock_client.user_info.return_value = {"zpData": {}}
	mock_client.unwrap_data.return_value = {}

	runner = CliRunner()
	result = runner.invoke(cli, ["--json", "status", "--live"])
	assert result.exit_code == 0
	parsed = json.loads(result.output)
	assert parsed["data"]["live"] is True
	assert parsed["data"]["user_name"] == "未知用户"


@patch("boss_agent_cli.commands.status.get_platform_instance")
@patch("boss_agent_cli.commands.status.AuthManager")
def test_status_live_success_points_at_business_commands(mock_auth_cls, mock_client_cls):
	"""在线验证通过不是终点：非 live 的下一步就是 --live，live 成功后
	信封必须给出可直接执行的业务命令，终端也要说明可以开始了。"""
	mock_auth_cls.return_value.check_status.return_value = {"cookies": {"wt2": "x"}, "stoken": "s"}
	mock_client = mock_client_cls.return_value
	mock_client.__enter__ = lambda self: self
	mock_client.__exit__ = lambda self, *a: None
	mock_client.is_success.return_value = True
	mock_client.user_info.return_value = {"zpData": {"name": "tester"}}
	mock_client.unwrap_data.return_value = {"name": "tester"}

	runner = CliRunner()
	result = runner.invoke(cli, ["--json", "status", "--live"])

	assert result.exit_code == 0
	parsed = json.loads(result.output)
	assert parsed["data"]["user_name"] == "tester"
	assert [shlex.split(action) for action in parsed["hints"]["next_actions"]] == [
		["boss", "--data-dir", _DEFAULT_DATA_DIR, "recommend"],
		["boss", "--data-dir", _DEFAULT_DATA_DIR, "search", "<关键词>"],
	]
	assert parsed["hints"]["operator_actions"]


@patch("boss_agent_cli.commands.status.get_platform_instance")
@patch("boss_agent_cli.commands.status.AuthManager")
def test_status_reports_user_info_error(mock_auth_cls, mock_client_cls):
	mock_auth_cls.return_value.check_status.return_value = {"cookies": {"wt2": "x"}, "stoken": "s"}
	mock_client = mock_client_cls.return_value
	mock_client.__enter__ = lambda self: self
	mock_client.__exit__ = lambda self, *a: None
	mock_client.is_success.return_value = False
	mock_client.user_info.return_value = {"code": 37, "message": "stoken expired"}
	mock_client.parse_error.return_value = ("TOKEN_REFRESH_FAILED", "stoken expired")
	runner = CliRunner()
	result = runner.invoke(cli, ["--json", "status", "--live"])
	assert result.exit_code == 1
	parsed = json.loads(result.output)
	assert parsed["error"]["code"] == "TOKEN_REFRESH_FAILED"
	assert parsed["error"]["message"] == "stoken expired"
	assert parsed["error"]["recoverable"] is True
	assert shlex.split(parsed["error"]["recovery_action"]) == [
		"boss", "--data-dir", _DEFAULT_DATA_DIR, "login",
	]
	assert parsed["hints"]["auth_health"]["primary_name"] == "wt2"


@patch("boss_agent_cli.commands.status.get_platform_instance")
@patch("boss_agent_cli.commands.status.AuthManager")
def test_status_live_risk_uses_stop_contract_and_keeps_auth_health(mock_auth_cls, mock_client_cls):
	"""风控码要带回停止指引，同时保留 status 自己的诊断字段。"""
	mock_auth_cls.return_value.check_status.return_value = {"cookies": {"wt2": "x"}, "stoken": "s"}
	mock_client = mock_client_cls.return_value
	mock_client.__enter__ = lambda self: self
	mock_client.__exit__ = lambda self, *a: None
	mock_client.is_success.return_value = False
	mock_client.user_info.return_value = {"code": 36, "message": "risk"}
	mock_client.parse_error.return_value = ("ACCOUNT_RISK", "risk")

	runner = CliRunner()
	result = runner.invoke(cli, ["--json", "status", "--live"])

	assert result.exit_code == 1
	parsed = json.loads(result.output)
	assert parsed["error"]["code"] == "ACCOUNT_RISK"
	assert parsed["error"]["recoverable"] is False
	assert "停止自动化访问" in parsed["error"]["recovery_action"]
	assert parsed["hints"]["next_actions"]
	assert parsed["hints"]["auth_health"]["primary_name"] == "wt2"
	assert "checks" in parsed["hints"]


@patch("boss_agent_cli.commands.search.CacheStore")
@patch("boss_agent_cli.commands.search.AuthManager")
@patch("boss_agent_cli.commands.search.get_platform_instance")
def test_search_invalid_city(mock_client_cls, mock_auth_cls, mock_cache_cls):
	runner = CliRunner()
	result = runner.invoke(cli, ["search", "golang", "--city", "火星"])
	assert result.exit_code == 1
	parsed = json.loads(result.output)
	assert parsed["error"]["code"] == "INVALID_PARAM"


@patch("boss_agent_cli.commands.greet.get_platform_instance")
@patch("boss_agent_cli.commands.greet.AuthManager")
@patch("boss_agent_cli.commands.greet.CacheStore")
def test_greet_already_greeted(mock_cache_cls, mock_auth_cls, mock_client_cls):
	_ctx_mock(mock_cache_cls)
	mock_cache_cls.return_value.is_greeted.return_value = True
	runner = CliRunner()
	result = runner.invoke(cli, ["greet", "sec_001", "job_001"])
	assert result.exit_code == 1
	parsed = json.loads(result.output)
	assert parsed["error"]["code"] == "ALREADY_GREETED"
	# 已打招呼不是死胡同：恢复指引要给出跟进会话的路径。
	assert f"boss --data-dir {_DEFAULT_DATA_DIR} chat" in parsed["error"]["recovery_action"]


@patch("boss_agent_cli.commands.greet.get_platform_instance")
@patch("boss_agent_cli.commands.greet.AuthManager")
@patch("boss_agent_cli.commands.greet.CacheStore")
def test_greet_limit_reports_recovery_action(mock_cache_cls, mock_auth_cls, mock_client_cls):
	"""额度用完不是死胡同：信封要说明停止自动招呼、等待权益恢复。"""
	mock_cache = _ctx_mock(mock_cache_cls)
	mock_cache.is_greeted.return_value = False
	mock_client = _ctx_mock(mock_client_cls)
	mock_client.greet.return_value = {"code": 99}
	mock_client.is_success.return_value = False
	mock_client.parse_error.return_value = ("GREET_LIMIT", "今日主动沟通人数已达上限")
	runner = CliRunner()
	result = runner.invoke(cli, ["greet", "sec_001", "job_001"])
	assert result.exit_code == 1
	parsed = json.loads(result.output)
	assert parsed["error"]["code"] == "GREET_LIMIT"
	assert "不要自动重发" in parsed["error"]["recovery_action"]


def test_greet_rejects_blank_identifiers():
	"""空 security_id / job_id 是 argv 构造错误，不该发平台请求。"""
	runner = CliRunner()
	result = runner.invoke(cli, ["greet", "", "job_001"])
	assert result.exit_code == 1
	parsed = json.loads(result.output)
	assert parsed["error"]["code"] == "INVALID_PARAM"
	assert parsed["hints"]["next_actions"] == [f"boss --data-dir {_DEFAULT_DATA_DIR} search <关键词>"]
	assert f"boss --data-dir {_DEFAULT_DATA_DIR} search <关键词>" in parsed["error"]["recovery_action"]


def test_detail_rejects_blank_security_id():
	"""空 security_id 不该换来一次无意义的平台往返。"""
	runner = CliRunner()
	result = runner.invoke(cli, ["detail", ""])
	assert result.exit_code == 1
	parsed = json.loads(result.output)
	assert parsed["error"]["code"] == "INVALID_PARAM"
	assert parsed["hints"]["next_actions"] == [
		f"boss --data-dir {_DEFAULT_DATA_DIR} search <关键词>",
		f"boss --data-dir {_DEFAULT_DATA_DIR} show <编号>",
	]
	assert f"boss --data-dir {_DEFAULT_DATA_DIR} search <关键词>" in parsed["error"]["recovery_action"]


def test_apply_rejects_blank_identifiers():
	"""空标识的投递是 argv 构造错误，必须在碰本地缓存和平台之前拒绝。"""
	runner = CliRunner()
	result = runner.invoke(cli, ["apply", "", "job_001"])
	assert result.exit_code == 1
	parsed = json.loads(result.output)
	assert parsed["error"]["code"] == "INVALID_PARAM"
	assert parsed["hints"]["next_actions"] == [f"boss --data-dir {_DEFAULT_DATA_DIR} search <关键词>"]


@patch("boss_agent_cli.commands.greet.time")
@patch("boss_agent_cli.commands.greet.get_platform_instance")
@patch("boss_agent_cli.commands.greet.AuthManager")
@patch("boss_agent_cli.commands.greet.CacheStore")
def test_batch_greet_dry_run(mock_cache_cls, mock_auth_cls, mock_client_cls, mock_time):
	mock_cache = _ctx_mock(mock_cache_cls)
	mock_cache.is_greeted.return_value = False
	mock_client = _ctx_mock(mock_client_cls)
	mock_client.search_jobs.return_value = {
		"zpData": {
			"jobList": [
				{
					"encryptJobId": "j1",
					"jobName": "Golang",
					"brandName": "ByteDance",
					"salaryDesc": "30K",
					"cityName": "北京",
					"jobExperience": "3-5年",
					"jobDegree": "本科",
					"bossName": "张",
					"bossTitle": "CTO",
					"bossOnline": True,
					"securityId": "sec_1",
				},
			],
		},
	}
	runner = CliRunner()
	result = runner.invoke(cli, ["batch-greet", "golang", "--dry-run"])
	assert result.exit_code == 0
	parsed = json.loads(result.output)
	assert parsed["ok"] is True
	assert parsed["data"]["dry_run"] is True
	assert parsed["data"]["count"] == 1


def _batch_greet_job(index: int) -> dict:
	return {
		"encryptJobId": f"j{index}",
		"jobName": f"Golang {index}",
		"brandName": f"Company {index}",
		"salaryDesc": "30K",
		"cityName": "北京",
		"jobExperience": "3-5年",
		"jobDegree": "本科",
		"bossName": "张",
		"bossTitle": "CTO",
		"bossOnline": True,
		"securityId": f"sec_{index}",
	}


@patch("boss_agent_cli.commands.greet.time")
@patch("boss_agent_cli.commands.greet.get_platform_instance")
@patch("boss_agent_cli.commands.greet.AuthManager")
@patch("boss_agent_cli.commands.greet.CacheStore")
def test_batch_greet_keyboard_interrupt_emits_partial_progress(
	mock_cache_cls, mock_auth_cls, mock_client_cls, mock_time,
):
	"""SIGINT 中断批打招呼时必须给出部分结果与「不要原样重试」的七键信封（Issue #1491）。

	MCP 超时后发送 SIGINT：stdout 为空时调用方只能报结果未知。这里确认 CLI
	自己输出已完成列表、在途候选人，并明确 ``replay_safe=false``。
	"""
	mock_cache = _ctx_mock(mock_cache_cls)
	mock_cache.is_greeted.return_value = False
	mock_client = _ctx_mock(mock_client_cls)
	mock_client.search_jobs.return_value = {
		"zpData": {"jobList": [_batch_greet_job(1), _batch_greet_job(2), _batch_greet_job(3)]},
	}
	# 第一个候选人成功，第二个请求收到 SIGINT（等价于 MCP 超时信号）。
	mock_client.greet.side_effect = [{"code": 0}, KeyboardInterrupt()]

	runner = CliRunner()
	result = runner.invoke(cli, ["--json", "batch-greet", "golang", "--count", "3"])

	assert result.exit_code == 1
	# stdout 必须恰好是一个信封；多余输出会让 MCP 的 json.loads 失败。
	parsed = json.loads(result.output)
	assert set(parsed) == {
		"ok", "schema_version", "command", "data", "pagination", "error", "hints",
	}
	assert parsed["ok"] is False
	assert parsed["command"] == "batch-greet"
	assert parsed["data"] is None
	assert parsed["error"]["code"] == "WORKFLOW_STOPPED"
	assert parsed["error"]["recoverable"] is False
	assert parsed["error"]["details"]["outcome_unknown"] is True
	assert parsed["error"]["details"]["replay_safe"] is False
	# 第一个招呼已完成；第二个在途未知；第三个尚未触碰。
	assert parsed["error"]["details"]["processed"] == 1
	assert parsed["error"]["details"]["remaining"] == 2
	assert parsed["error"]["details"]["total_greeted"] == 1
	assert [item["security_id"] for item in parsed["error"]["details"]["completed"]] == ["sec_1"]
	assert [item["security_id"] for item in parsed["error"]["details"]["greeted"]] == ["sec_1"]
	assert parsed["error"]["details"]["unconfirmed"]["security_id"] == "sec_2"
	assert parsed["error"]["details"]["unconfirmed"]["status"] == "unconfirmed"
	assert "不要原样重试" in parsed["error"]["recovery_action"]
	assert parsed["hints"]["operator_actions"]
	assert "核对" in parsed["hints"]["operator_actions"][0]
	assert "不要原样重试" in parsed["hints"]["operator_actions"][0]


def test_cities_command():
	runner = CliRunner()
	result = runner.invoke(cli, ["cities"])
	assert result.exit_code == 0
	parsed = json.loads(result.output)
	assert parsed["ok"] is True
	assert parsed["command"] == "cities"
	assert parsed["data"]["count"] == 44
	assert "全国" in parsed["data"]["cities"]
	assert "广州" in parsed["data"]["cities"]
	assert "北京" in parsed["data"]["cities"]
	assert parsed["hints"] is not None


def test_schema_includes_new_commands():
	runner = CliRunner()
	result = runner.invoke(cli, ["schema"])
	parsed = json.loads(result.output)
	commands = parsed["data"]["commands"]
	assert "recommend" in commands
	assert "export" in commands
	assert "cities" in commands
	assert "me" in commands
	assert "show" in commands
	assert "history" in commands
	assert "chat" in commands
	assert "interviews" in commands
	assert "logout" in commands
	assert "doctor" in commands
	assert "watch" in commands
	assert "pipeline" in commands
	assert "follow-up" in commands
	assert "apply" in commands
	assert "shortlist" in commands
	assert "chat-summary" in commands
	assert "preset" in commands
	assert "digest" in commands
	assert len(commands) >= 26


@patch("boss_agent_cli.commands.doctor.extract_cookies")
@patch("boss_agent_cli.commands.doctor.httpx.get")
@patch("boss_agent_cli.commands.doctor.probe_cdp")
@patch("boss_agent_cli.commands.doctor.AuthManager")
def test_doctor_command(mock_auth_cls, mock_probe_cdp, mock_httpx_get, mock_extract_cookies):
	mock_auth_cls.return_value.check_status.return_value = None
	mock_probe_cdp.return_value = None
	mock_extract_cookies.return_value = None
	mock_httpx_get.return_value = MagicMock(status_code=200)

	runner = CliRunner()
	# doctor 读取数据目录里的风险锁：不隔离时，命中过风控的本机真实
	# ~/.boss-agent 会让 risk_locked 为真、按 #2935 清空 next_actions，
	# 本地门禁在干净机器之外假红（Issue #3027）。
	with tempfile.TemporaryDirectory() as data_dir:
		result = runner.invoke(cli, ["--data-dir", data_dir, "doctor"])
	assert result.exit_code == 0
	parsed = json.loads(result.output)
	assert parsed["ok"] is True
	assert parsed["command"] == "doctor"
	# 守卫：doctor 必须真的使用隔离数据目录，否则本机风险锁会再次改变 hints（Issue #3027）。
	assert Path(parsed["data"]["data_dir"]).resolve() == Path(data_dir).resolve()
	assert parsed["data"]["check_count"] >= 8
	assert "checks" in parsed["data"]
	assert any(item["name"] == "network" for item in parsed["data"]["checks"])
	assert any(item["name"] == "cookie_extract" for item in parsed["data"]["checks"])
	mock_extract_cookies.assert_not_called()
	assert any(item["name"] == "auth_token_quality" for item in parsed["data"]["checks"])
	assert any(item["name"] == "credential_file" for item in parsed["data"]["checks"])
	assert any(item["name"] == "candidate_search_health" for item in parsed["data"]["checks"])
	assert parsed["hints"]["next_actions"]
	assert any("官方页面" in action and "手动完成" in action for action in parsed["hints"]["operator_actions"])


@patch("boss_agent_cli.commands.doctor.extract_cookies")
@patch("boss_agent_cli.commands.doctor.httpx.get")
@patch("boss_agent_cli.commands.doctor.probe_cdp")
@patch("boss_agent_cli.commands.doctor.AuthManager")
def test_doctor_with_partial_token_quality_warn(mock_auth_cls, mock_probe_cdp, mock_httpx_get, mock_extract_cookies):
	mock_auth_cls.return_value.check_status.return_value = {"cookies": {"wt2": "ok"}, "stoken": ""}
	mock_probe_cdp.return_value = None
	mock_extract_cookies.return_value = {"cookies": {"wt2": "ok"}}
	mock_httpx_get.return_value = MagicMock(status_code=200)

	runner = CliRunner()
	# 与 test_doctor_command 同口径：隔离数据目录，避免本机风险锁改变 hints（Issue #3027）。
	with tempfile.TemporaryDirectory() as data_dir:
		result = runner.invoke(cli, ["--data-dir", data_dir, "doctor"])
	assert result.exit_code == 0
	parsed = json.loads(result.output)
	# 守卫：doctor 必须真的使用隔离数据目录，否则本机风险锁会再次改变 hints（Issue #3027）。
	assert Path(parsed["data"]["data_dir"]).resolve() == Path(data_dir).resolve()
	quality = next(item for item in parsed["data"]["checks"] if item["name"] == "auth_token_quality")
	assert quality["status"] == "warn"
	assert "stoken 缺失" in quality["detail"]
	assert any(action.endswith(" status --live") for action in parsed["hints"]["next_actions"])


@patch("boss_agent_cli.commands.recommend.CacheStore")
@patch("boss_agent_cli.commands.recommend.get_platform_instance")
@patch("boss_agent_cli.commands.recommend.AuthManager")
def test_recommend_success(mock_auth_cls, mock_client_cls, mock_cache_cls):
	mock_cache = _ctx_mock(mock_cache_cls)
	mock_cache.is_greeted.return_value = False
	mock_client = _ctx_mock(mock_client_cls)
	mock_client.recommend_jobs.return_value = {
		"zpData": {
			"hasMore": True,
			"jobList": [
				{
					"encryptJobId": "j1",
					"jobName": "Go 开发",
					"brandName": "TestCo",
					"salaryDesc": "20K",
					"cityName": "广州",
					"areaDistrict": "天河区",
					"jobExperience": "3-5年",
					"jobDegree": "本科",
					"skills": ["Golang"],
					"welfareList": ["五险一金"],
					"brandIndustry": "互联网",
					"brandScaleName": "100-499人",
					"brandStageName": "A轮",
					"bossName": "李",
					"bossTitle": "HR",
					"bossOnline": True,
					"securityId": "sec_r1",
				},
			],
		},
	}
	mock_client.unwrap_data.return_value = mock_client.recommend_jobs.return_value["zpData"]
	runner = CliRunner()
	result = runner.invoke(cli, ["recommend"])
	assert result.exit_code == 0
	parsed = json.loads(result.output)
	assert parsed["ok"] is True
	assert len(parsed["data"]) == 1
	assert parsed["data"][0]["company"] == "TestCo"
	assert parsed["pagination"]["has_more"] is True
	assert parsed["hints"] is not None


@patch("boss_agent_cli.commands.recommend.CacheStore")
@patch("boss_agent_cli.commands.recommend.get_platform_instance")
@patch("boss_agent_cli.commands.recommend.AuthManager")
def test_recommend_pagination_reports_index_snapshot_for_show(mock_auth_cls, mock_client_cls, mock_cache_cls, tmp_path):
	from boss_agent_cli.index_cache import get_index_info

	mock_cache = _ctx_mock(mock_cache_cls)
	mock_cache.is_greeted.return_value = False
	mock_client = _ctx_mock(mock_client_cls)
	mock_client.recommend_jobs.return_value = {
		"zpData": {
			"hasMore": False,
			"jobList": [{"encryptJobId": "j1", "securityId": "sec_r1", "jobName": "Go 开发"}],
		},
	}
	runner = CliRunner()
	result = runner.invoke(cli, ["--data-dir", str(tmp_path), "--json", "recommend"])
	assert result.exit_code == 0, result.output
	snapshot = json.loads(result.output)["pagination"]["index_snapshot"]
	info = get_index_info(tmp_path)
	assert snapshot == {
		"source": info["source"], "page": info["page"], "count": info["count"], "saved_at": info["saved_at"],
	}
	assert snapshot["source"] == "recommend"
	assert snapshot["page"] == 1
	assert snapshot["count"] == 1


@patch("boss_agent_cli.commands.recommend.CacheStore")
@patch("boss_agent_cli.commands.recommend.get_platform_instance")
@patch("boss_agent_cli.commands.recommend.AuthManager")
def test_recommend_with_score(mock_auth_cls, mock_client_cls, mock_cache_cls):
	mock_cache = _ctx_mock(mock_cache_cls)
	mock_cache.is_greeted.return_value = False
	mock_client = _ctx_mock(mock_client_cls)
	mock_client.resume_expect.return_value = {"zpData": {"city": "广州", "salary": "20-50K", "degree": "本科"}}
	mock_client.recommend_jobs.return_value = {
		"zpData": {
			"hasMore": False,
			"jobList": [
				{
					"encryptJobId": "j1",
					"jobName": "Go 开发",
					"brandName": "TestCo",
					"salaryDesc": "20-30K",
					"cityName": "广州",
					"areaDistrict": "天河区",
					"jobExperience": "3-5年",
					"jobDegree": "本科",
					"skills": ["Golang"],
					"welfareList": ["双休"],
					"brandIndustry": "互联网",
					"brandScaleName": "100-499人",
					"brandStageName": "A轮",
					"bossName": "李",
					"bossTitle": "HR",
					"bossOnline": True,
					"securityId": "sec_r1",
				},
			],
		},
	}
	def unwrap_data_side_effect(payload):
		return payload.get("zpData")
	mock_client.unwrap_data.side_effect = unwrap_data_side_effect
	runner = CliRunner()
	result = runner.invoke(cli, ["recommend", "--with-score"])
	assert result.exit_code == 0
	parsed = json.loads(result.output)
	assert parsed["data"][0]["match_score"] >= 0
	assert "match_reasons" in parsed["data"][0]


@patch("boss_agent_cli.commands.recommend.CacheStore")
@patch("boss_agent_cli.commands.recommend.get_platform_instance")
@patch("boss_agent_cli.commands.recommend.AuthManager")
def test_recommend_next_page_hint_keeps_with_score(mock_auth_cls, mock_client_cls, mock_cache_cls):
	"""翻页提示必须保留 --with-score：否则下一页的 match_score 静默消失。"""
	mock_cache = _ctx_mock(mock_cache_cls)
	mock_cache.is_greeted.return_value = False
	mock_client = _ctx_mock(mock_client_cls)
	mock_client.resume_expect.return_value = {"zpData": {"city": "广州"}}
	mock_client.recommend_jobs.return_value = {
		"zpData": {
			"hasMore": True,
			"jobList": [{"encryptJobId": "j1", "securityId": "sec_r1", "jobName": "Go 开发"}],
		},
	}

	result = CliRunner().invoke(cli, ["--json", "recommend", "--with-score", "--page", "2"])

	assert result.exit_code == 0, result.output
	next_pages = [a for a in json.loads(result.stdout)["hints"]["next_actions"] if "recommend --page" in a]
	assert next_pages == [f"boss --data-dir {_DEFAULT_DATA_DIR} recommend --page 3 --with-score"]


@patch("boss_agent_cli.commands.recommend.CacheStore")
@patch("boss_agent_cli.commands.recommend.get_platform_instance")
@patch("boss_agent_cli.commands.recommend.AuthManager")
def test_recommend_supports_data_envelope(mock_auth_cls, mock_client_cls, mock_cache_cls):
	mock_cache = _ctx_mock(mock_cache_cls)
	mock_cache.is_greeted.return_value = False
	mock_client = _ctx_mock(mock_client_cls)
	mock_client.recommend_jobs.return_value = {
		"code": 200,
		"data": {
			"hasMore": False,
			"jobList": [
				{
					"encryptJobId": "j1",
					"jobName": "Go 开发",
					"brandName": "TestCo",
					"salaryDesc": "20K",
					"cityName": "广州",
					"areaDistrict": "天河区",
					"jobExperience": "3-5年",
					"jobDegree": "本科",
					"skills": ["Golang"],
					"welfareList": ["五险一金"],
					"brandIndustry": "互联网",
					"brandScaleName": "100-499人",
					"brandStageName": "A轮",
					"bossName": "李",
					"bossTitle": "HR",
					"bossOnline": True,
					"securityId": "sec_r1",
				},
			],
		},
	}
	mock_client.unwrap_data.return_value = mock_client.recommend_jobs.return_value["data"]
	runner = CliRunner()
	result = runner.invoke(cli, ["recommend"])
	assert result.exit_code == 0
	parsed = json.loads(result.output)
	assert parsed["ok"] is True
	assert parsed["pagination"]["has_more"] is False


@patch("boss_agent_cli.commands.recommend.CacheStore")
@patch("boss_agent_cli.commands.recommend.get_platform_instance")
@patch("boss_agent_cli.commands.recommend.AuthManager")
def test_recommend_reports_recommend_jobs_error(mock_auth_cls, mock_client_cls, mock_cache_cls):
	mock_cache = _ctx_mock(mock_cache_cls)
	mock_cache.is_greeted.return_value = False
	mock_client = _ctx_mock(mock_client_cls)
	mock_client.recommend_jobs.return_value = {"code": 9, "message": "too fast"}
	mock_client.parse_error.return_value = ("RATE_LIMITED", "too fast")
	runner = CliRunner()
	result = runner.invoke(cli, ["recommend"])
	assert result.exit_code == 1
	parsed = json.loads(result.output)
	assert parsed["error"]["code"] == "RATE_LIMITED"
	assert parsed["error"]["message"] == "too fast"
	assert parsed["error"]["recoverable"] is True
	assert parsed["error"]["recovery_action"] == "等待后重试"


@patch("boss_agent_cli.commands.recommend.CacheStore")
@patch("boss_agent_cli.commands.recommend.get_platform_instance")
@patch("boss_agent_cli.commands.recommend.AuthManager")
def test_recommend_with_score_reports_expect_error(mock_auth_cls, mock_client_cls, mock_cache_cls):
	mock_cache = _ctx_mock(mock_cache_cls)
	mock_cache.is_greeted.return_value = False
	mock_client = _ctx_mock(mock_client_cls)
	mock_client.resume_expect.return_value = {"code": 37, "message": "stoken expired"}
	mock_client.parse_error.return_value = ("TOKEN_REFRESH_FAILED", "stoken expired")
	runner = CliRunner()
	result = runner.invoke(cli, ["recommend", "--with-score"])
	assert result.exit_code == 1
	parsed = json.loads(result.output)
	assert parsed["error"]["code"] == "TOKEN_REFRESH_FAILED"
	assert parsed["error"]["message"] == "stoken expired"
	assert parsed["error"]["recoverable"] is True
	assert shlex.split(parsed["error"]["recovery_action"]) == ["boss", "--data-dir", _DEFAULT_DATA_DIR, "login"]


@patch("boss_agent_cli.commands.recommend.CacheStore")
@patch("boss_agent_cli.commands.recommend.get_platform_instance")
@patch("boss_agent_cli.commands.recommend.AuthManager")
def test_recommend_with_score_reports_not_supported(mock_auth_cls, mock_client_cls, mock_cache_cls):
	mock_cache = _ctx_mock(mock_cache_cls)
	mock_cache.is_greeted.return_value = False
	mock_client = _ctx_mock(mock_client_cls)
	mock_client.resume_expect.side_effect = NotImplementedError("当前平台不支持求职期望能力")
	runner = CliRunner()
	result = runner.invoke(cli, ["recommend", "--with-score"])
	assert result.exit_code == 1
	parsed = json.loads(result.output)
	assert parsed["error"]["code"] == "NOT_SUPPORTED"
	assert parsed["error"]["message"] == "当前平台不支持求职期望能力"
	assert parsed["error"]["recoverable"] is True
	assert parsed["error"]["recovery_action"] == "切换平台或调整命令参数后重试"
	mock_client.recommend_jobs.assert_not_called()


@patch("boss_agent_cli.commands.search.CrawlBudget")
@patch("boss_agent_cli.commands.search.run_search_pipeline")
@patch("boss_agent_cli.commands.search.CacheStore")
@patch("boss_agent_cli.commands.search.AuthManager")
@patch("boss_agent_cli.commands.search.get_platform_instance")
def test_search_with_score(mock_client_cls, mock_auth_cls, mock_cache_cls, mock_pipeline, mock_budget_cls):
	mock_cache = _ctx_mock(mock_cache_cls)
	mock_cache.get_search.return_value = None
	_ctx_mock(mock_client_cls)
	mock_pipeline.return_value = SimpleNamespace(
		items=[{
			"job_id": "j1",
			"title": "Go 开发",
			"company": "TestCo",
			"salary": "20-30K",
			"city": "广州",
			"district": "天河区",
			"experience": "3-5年",
			"education": "本科",
			"skills": ["Golang"],
			"welfare": ["双休"],
			"industry": "互联网",
			"scale": "100-499人",
			"stage": "A轮",
			"boss_name": "李",
			"boss_title": "HR",
			"boss_active": "在线",
			"security_id": "sec_001",
			"greeted": False,
		}],
		has_more=False,
		has_more_reported=False,
		total=1,
		stats=SimpleNamespace(
			pages_scanned=1,
			jobs_seen=1,
			jobs_prefiltered=0,
			detail_checks=0,
		),
	)
	runner = CliRunner()
	result = runner.invoke(cli, ["search", "golang", "--city", "广州", "--salary", "20-50K", "--with-score"])
	assert result.exit_code == 0
	parsed = json.loads(result.output)
	assert parsed["data"][0]["match_score"] >= 0
	assert "match_reasons" in parsed["data"][0]
	before_list_request = mock_pipeline.call_args.kwargs["before_list_request"]
	before_list_request()
	mock_budget_cls.assert_called_once_with(mock_cache)
	mock_budget_cls.return_value.wait.assert_called_once_with("list")


@patch("boss_agent_cli.commands.search.run_search_pipeline")
@patch("boss_agent_cli.commands.search.CacheStore")
@patch("boss_agent_cli.commands.search.AuthManager")
@patch("boss_agent_cli.commands.search.get_platform_instance")
def test_search_sort_score_orders_by_local_match_score(mock_client_cls, mock_auth_cls, mock_cache_cls, mock_pipeline):
	mock_cache = _ctx_mock(mock_cache_cls)
	mock_cache.get_search.return_value = None
	_ctx_mock(mock_client_cls)
	mock_pipeline.return_value = SimpleNamespace(
		items=[
			{"job_id": "low", "title": "低分", "security_id": "s1", "match_score": 10},
			{"job_id": "high", "title": "高分", "security_id": "s2", "match_score": 90},
		],
		has_more=False,
		has_more_reported=False,
		total=2,
		stats=SimpleNamespace(
			pages_scanned=1,
			jobs_seen=2,
			jobs_prefiltered=0,
			detail_checks=0,
		),
	)

	runner = CliRunner()
	result = runner.invoke(cli, ["search", "golang", "--sort", "score"])

	assert result.exit_code == 0
	parsed = json.loads(result.output)
	assert [item["job_id"] for item in parsed["data"]] == ["high", "low"]
	assert mock_pipeline.call_count == 1
	assert mock_pipeline.call_args.kwargs["max_pages"] == 1


@patch("boss_agent_cli.commands.search.run_search_pipeline")
@patch("boss_agent_cli.commands.search.CacheStore")
@patch("boss_agent_cli.commands.search.AuthManager")
@patch("boss_agent_cli.commands.search.get_platform_instance")
def test_search_supports_url_and_multiselect_filters(mock_client_cls, mock_auth_cls, mock_cache_cls, mock_pipeline):
	mock_cache = _ctx_mock(mock_cache_cls)
	mock_cache.get_search.return_value = None
	_ctx_mock(mock_client_cls)
	mock_pipeline.return_value = SimpleNamespace(
		items=[],
		has_more=False,
		has_more_reported=False,
		total=0,
		stats=SimpleNamespace(
			pages_scanned=1,
			jobs_seen=0,
			jobs_prefiltered=0,
			detail_checks=0,
		),
	)

	runner = CliRunner()
	result = runner.invoke(cli, [
		"search",
		"--url",
		"https://www.zhipin.com/web/geek/jobs?query=Python&city=101280100&degree=203",
		"--experience",
		"应届,3-5年",
	])

	assert result.exit_code == 0
	criteria = mock_pipeline.call_args.kwargs["criteria"]
	assert criteria.query == "Python"
	assert criteria.raw_params == {
		"city": "101280100",
		"degree": "203",
		"experience": "102,105",
	}


@patch("boss_agent_cli.commands.search.run_search_pipeline")
@patch("boss_agent_cli.commands.search.CacheStore")
@patch("boss_agent_cli.commands.search.AuthManager")
@patch("boss_agent_cli.commands.search.get_platform_instance")
def test_search_cache_key_includes_current_result_schema(mock_client_cls, mock_auth_cls, mock_cache_cls, mock_pipeline):
	mock_cache = _ctx_mock(mock_cache_cls)
	mock_cache.get_search.return_value = json.dumps({"data": [], "pagination": None, "hints": None})

	result = CliRunner().invoke(cli, ["search", "产品", "--job-type", "实习"])

	assert result.exit_code == 0
	cache_params = mock_cache.get_search.call_args.args[0]
	assert cache_params["cache_schema"] == 7
	assert "account" in cache_params
	mock_pipeline.assert_not_called()


@patch("boss_agent_cli.commands.search.run_search_pipeline")
@patch("boss_agent_cli.commands.search.CacheStore")
@patch("boss_agent_cli.commands.search.AuthManager")
@patch("boss_agent_cli.commands.search.get_platform_instance")
def test_search_cache_schema_bump_invalidates_pre_887_entries(
	mock_client_cls, mock_auth_cls, mock_cache_cls, mock_pipeline
):
	"""修复前写入的缓存 has_more 恒为布尔值，复用会让 Agent 继续读到谎报的 false（Issue #887）。"""
	from boss_agent_cli.commands.search import _SEARCH_CACHE_SCHEMA

	mock_cache = _ctx_mock(mock_cache_cls)
	mock_cache.get_search.return_value = None
	mock_pipeline.return_value = SimpleNamespace(
		items=[],
		has_more=False,
		has_more_reported=None,
		total=0,
		stats=SimpleNamespace(pages_scanned=1, jobs_seen=0, jobs_prefiltered=0, detail_checks=0),
	)
	with patch("boss_agent_cli.index_cache.save_index"):
		result = CliRunner().invoke(cli, ["--json", "search", "产品"])

	assert result.exit_code == 0, result.output
	# 缓存键必须带新版本：旧条目（schema < 7）不会再被 get_search 命中。
	assert _SEARCH_CACHE_SCHEMA >= 7
	assert mock_cache.get_search.call_args.args[0]["cache_schema"] == _SEARCH_CACHE_SCHEMA
	assert json.loads(result.stdout)["pagination"]["has_more"] is None


@patch("boss_agent_cli.commands.search.run_search_pipeline")
@patch("boss_agent_cli.commands.search.CacheStore")
@patch("boss_agent_cli.commands.search.AuthManager")
@patch("boss_agent_cli.commands.search.get_platform_instance")
def test_search_corrupt_cache_entry_falls_back_to_live_search(
	mock_client_cls, mock_auth_cls, mock_cache_cls, mock_pipeline,
):
	"""缓存条目损坏或结构漂移时按未命中处理，而不是 traceback。"""
	mock_cache = _ctx_mock(mock_cache_cls)
	_ctx_mock(mock_client_cls)
	mock_auth_cls.return_value.account_fingerprint.return_value = "acct_a"
	mock_pipeline.return_value = SimpleNamespace(
		items=[],
		has_more=False,
		has_more_reported=False,
		total=0,
		stats=SimpleNamespace(
			pages_scanned=1,
			jobs_seen=0,
			jobs_prefiltered=0,
			detail_checks=0,
		),
	)

	for cached in ("{not json", json.dumps({"items": []}), json.dumps({"data": {}})):
		mock_cache.get_search.return_value = cached
		mock_pipeline.reset_mock()

		result = CliRunner().invoke(cli, ["search", "产品"])

		assert result.exit_code == 0, result.output
		mock_pipeline.assert_called_once()
		# 重新搜索会用新结果覆盖同键的坏条目。
		mock_cache.put_search.assert_called()


@patch("boss_agent_cli.commands.search.run_search_pipeline")
@patch("boss_agent_cli.commands.search.CacheStore")
@patch("boss_agent_cli.commands.search.AuthManager")
@patch("boss_agent_cli.commands.search.get_platform_instance")
def test_search_cache_scope_uses_current_account(mock_client_cls, mock_auth_cls, mock_cache_cls, mock_pipeline):
	mock_cache = _ctx_mock(mock_cache_cls)
	mock_cache.get_search.return_value = None
	_ctx_mock(mock_client_cls)
	mock_auth_cls.return_value.account_fingerprint.return_value = "acct_a"
	mock_pipeline.return_value = SimpleNamespace(
		items=[],
		has_more=False,
		has_more_reported=False,
		total=0,
		stats=SimpleNamespace(
			pages_scanned=1,
			jobs_seen=0,
			jobs_prefiltered=0,
			detail_checks=0,
		),
	)

	result = CliRunner().invoke(cli, ["search", "产品"])

	assert result.exit_code == 0
	assert mock_cache.get_search.call_args.args[0]["account"] == "acct_a"
	assert mock_cache.put_search.call_args.args[0]["account"] == "acct_a"
	# 只缓存结果与分页证据：hints 取决于调用上下文，写入后会在别的调用下失效。
	assert "hints" not in json.loads(mock_cache.put_search.call_args.args[1])


@patch("boss_agent_cli.commands.search.run_search_pipeline")
@patch("boss_agent_cli.commands.search.CacheStore")
@patch("boss_agent_cli.commands.search.AuthManager")
@patch("boss_agent_cli.commands.search.get_platform_instance")
def test_search_cache_hit_recomputes_greeted_for_current_account(
	mock_client_cls, mock_auth_cls, mock_cache_cls, mock_pipeline,
):
	mock_cache = _ctx_mock(mock_cache_cls)
	mock_cache.get_search.return_value = json.dumps({
		"data": [
			{"security_id": "sec_1", "job_id": "job_1", "greeted": False},
			{"security_id": "sec_2", "job_id": "job_2", "greeted": True},
		],
		"pagination": {"page": 1, "has_more": False, "total": 2},
		"hints": None,
	})
	mock_auth_cls.return_value.account_fingerprint.return_value = "acct_a"
	mock_cache.is_greeted.side_effect = lambda sid, *, job_id="", account="": job_id == "job_1"

	result = CliRunner().invoke(cli, ["search", "产品"])

	assert result.exit_code == 0
	assert [item["greeted"] for item in json.loads(result.output)["data"]] == [True, False]
	assert mock_cache.is_greeted.call_args_list[0].kwargs == {"job_id": "job_1", "account": "acct_a"}
	mock_pipeline.assert_not_called()


@patch("boss_agent_cli.index_cache.save_index")
@patch("boss_agent_cli.commands.search.run_search_pipeline")
@patch("boss_agent_cli.commands.search.CacheStore")
@patch("boss_agent_cli.commands.search.AuthManager")
@patch("boss_agent_cli.commands.search.get_platform_instance")
def test_search_cache_hit_rebuilds_hints_for_current_call(
	mock_client_cls, mock_auth_cls, mock_cache_cls, mock_pipeline, mock_save_index, tmp_path,
):
	"""缓存命中不能复用别次调用的提示（Issue #919）。

	缓存键不含 ``--sort``：旧实现把 hints 一起缓存，按相关度排序的调用会拿到
	上次 ``--sort score`` 的翻页命令，提示里的数据目录也会丢失。命中时按本次
	调用重建，翻页条件与数据目录都跟本次一致。
	"""
	mock_cache = _ctx_mock(mock_cache_cls)
	mock_cache.get_search.return_value = json.dumps({
		"data": [],
		"pagination": {"page": 1, "has_more": True, "total": 0},
		"hints": {"next_actions": ["boss search 产品 --sort score --page 2"]},
	})
	mock_auth_cls.return_value.account_fingerprint.return_value = "acct_a"

	result = CliRunner().invoke(cli, ["--data-dir", str(tmp_path), "--json", "search", "产品"])

	assert result.exit_code == 0, result.output
	actions = json.loads(result.output)["hints"]["next_actions"]
	assert "boss search 产品 --sort score --page 2" not in actions
	assert actions[-1] == f"boss --data-dir {tmp_path.resolve()} search 产品 --page 2"
	mock_pipeline.assert_not_called()


@patch("boss_agent_cli.commands.search.run_search_pipeline")
@patch("boss_agent_cli.commands.search.CacheStore")
@patch("boss_agent_cli.commands.search.AuthManager")
@patch("boss_agent_cli.commands.search.get_platform_instance")
def test_search_cache_hit_reports_fresh_index_snapshot(mock_client_cls, mock_auth_cls, mock_cache_cls, mock_pipeline, tmp_path):
	mock_cache = _ctx_mock(mock_cache_cls)
	mock_cache.get_search.return_value = json.dumps({
		"data": [{"security_id": "sec_1", "job_id": "job_1", "greeted": False}],
		"pagination": {"page": 1, "has_more": False, "total": 1},
		"hints": None,
	})
	mock_auth_cls.return_value.account_fingerprint.return_value = "acct_a"
	mock_cache.is_greeted.return_value = False

	result = CliRunner().invoke(cli, ["--data-dir", str(tmp_path), "--json", "search", "产品"])

	assert result.exit_code == 0, result.output
	snapshot = json.loads(result.output)["pagination"]["index_snapshot"]
	assert snapshot["source"] == "search:产品"
	assert snapshot["page"] == 1
	assert snapshot["count"] == 1
	assert snapshot["saved_at"] > 0
	mock_pipeline.assert_not_called()


def test_search_rejects_non_boss_url():
	runner = CliRunner()
	result = runner.invoke(cli, ["search", "--url", "https://example.com/jobs?query=Python"])

	assert result.exit_code == 1
	parsed = json.loads(result.output)
	assert parsed["error"]["code"] == "INVALID_PARAM"


def test_search_rejects_blank_query():
	"""纯空白的 query 等于没给关键词，不能变成一次无关键词搜索。"""
	for query in ("", " ", "\t"):
		result = CliRunner().invoke(cli, ["search", query])
		assert result.exit_code == 1, repr(query)
		parsed = json.loads(result.output)
		assert parsed["error"]["code"] == "INVALID_PARAM", repr(query)


@patch("boss_agent_cli.index_cache.save_index", side_effect=PermissionError("readonly"))
@patch("boss_agent_cli.commands.recommend.CacheStore")
@patch("boss_agent_cli.commands.recommend.get_platform_instance")
@patch("boss_agent_cli.commands.recommend.AuthManager")
def test_recommend_ignores_index_cache_write_failure(mock_auth_cls, mock_client_cls, mock_cache_cls, mock_save_index):
	mock_cache = _ctx_mock(mock_cache_cls)
	mock_cache.is_greeted.return_value = False
	mock_client = _ctx_mock(mock_client_cls)
	mock_client.recommend_jobs.return_value = {
		"zpData": {
			"hasMore": False,
			"jobList": [
				{
					"encryptJobId": "j1",
					"jobName": "Go 开发",
					"brandName": "TestCo",
					"salaryDesc": "20K",
					"cityName": "广州",
					"areaDistrict": "天河区",
					"jobExperience": "3-5年",
					"jobDegree": "本科",
					"skills": ["Golang"],
					"welfareList": ["五险一金"],
					"brandIndustry": "互联网",
					"brandScaleName": "100-499人",
					"brandStageName": "A轮",
					"bossName": "李",
					"bossTitle": "HR",
					"bossOnline": True,
					"securityId": "sec_r1",
				},
			],
		},
	}
	mock_client.unwrap_data.return_value = mock_client.recommend_jobs.return_value["zpData"]
	runner = CliRunner()
	result = runner.invoke(cli, ["recommend"])
	assert result.exit_code == 0
	parsed = json.loads(result.output)
	assert parsed["ok"] is True
	mock_save_index.assert_called_once()


@patch("boss_agent_cli.index_cache.save_index", side_effect=PermissionError("readonly"))
@patch("boss_agent_cli.commands.search.run_search_pipeline")
@patch("boss_agent_cli.commands.search.CacheStore")
@patch("boss_agent_cli.commands.search.AuthManager")
@patch("boss_agent_cli.commands.search.get_platform_instance")
def test_search_ignores_index_cache_write_failure(mock_client_cls, mock_auth_cls, mock_cache_cls, mock_pipeline, mock_save_index):
	mock_cache = _ctx_mock(mock_cache_cls)
	mock_cache.get_search.return_value = None
	_ctx_mock(mock_client_cls)
	mock_pipeline.return_value = SimpleNamespace(
		items=[{
			"job_id": "j1",
			"title": "Go 开发",
			"company": "TestCo",
			"salary": "20K",
			"city": "广州",
			"experience": "3-5年",
			"education": "本科",
			"security_id": "sec_001",
			"greeted": False,
		}],
		has_more=False,
		has_more_reported=False,
		total=1,
		stats=SimpleNamespace(
			pages_scanned=1,
			jobs_seen=1,
			jobs_prefiltered=0,
			detail_checks=0,
		),
	)
	runner = CliRunner()
	result = runner.invoke(cli, ["search", "golang"])
	assert result.exit_code == 0
	parsed = json.loads(result.output)
	assert parsed["ok"] is True
	mock_save_index.assert_called_once()


@patch("boss_agent_cli.index_cache.save_index")
@patch("boss_agent_cli.commands.search.run_search_pipeline")
@patch("boss_agent_cli.commands.search.CacheStore")
@patch("boss_agent_cli.commands.search.AuthManager")
@patch("boss_agent_cli.commands.search.get_platform_instance")
def test_search_json_hints_expose_available_candidate_actions(mock_client_cls, mock_auth_cls, mock_cache_cls, mock_pipeline, mock_save_index, tmp_path):
	mock_cache = _ctx_mock(mock_cache_cls)
	mock_cache.get_search.return_value = None
	_ctx_mock(mock_client_cls)
	mock_pipeline.return_value = SimpleNamespace(
		items=[{
			"job_id": "j1",
			"title": "Go 开发",
			"company": "TestCo",
			"salary": "20K",
			"city": "广州",
			"experience": "3-5年",
			"education": "本科",
			"security_id": "sec_001",
			"greeted": False,
		}],
		has_more=False,
		has_more_reported=False,
		total=1,
		stats=SimpleNamespace(
			pages_scanned=1,
			jobs_seen=1,
			jobs_prefiltered=0,
			detail_checks=0,
		),
	)

	runner = CliRunner()
	result = runner.invoke(cli, ["--data-dir", str(tmp_path), "--json", "search", "golang"])

	assert result.exit_code == 0
	parsed = json.loads(result.output)
	assert parsed["ok"] is True
	actions = parsed["hints"]["next_actions"]
	# next_actions 的每条都必须能直接执行：说明性文字放 operator_actions；
	# 且必须在同一数据目录里执行（Issue #919）。
	prefix = f"boss --data-dir {tmp_path.resolve()}"
	assert actions == [
		f"{prefix} detail <security_id>",
		f"{prefix} apply <security_id> <job_id>",
		f"{prefix} greet <security_id> <job_id>",
	]
	assert all("使用 " not in action and " — " not in action for action in actions)
	mock_save_index.assert_called_once()


@patch("boss_agent_cli.commands.search.run_search_pipeline")
@patch("boss_agent_cli.commands.search.CacheStore")
@patch("boss_agent_cli.commands.search.AuthManager")
@patch("boss_agent_cli.commands.search.get_platform_instance")
def test_search_pagination_reports_index_snapshot_for_show(mock_client_cls, mock_auth_cls, mock_cache_cls, mock_pipeline, tmp_path):
	from boss_agent_cli.index_cache import get_index_info

	mock_cache = _ctx_mock(mock_cache_cls)
	mock_cache.get_search.return_value = None
	_ctx_mock(mock_client_cls)
	mock_pipeline.return_value = SimpleNamespace(
		items=[{
			"job_id": "j1",
			"title": "Go 开发",
			"company": "TestCo",
			"salary": "20K",
			"city": "广州",
			"security_id": "sec_001",
			"greeted": False,
		}],
		has_more=False,
		has_more_reported=False,
		total=1,
		stats=SimpleNamespace(
			pages_scanned=1,
			jobs_seen=1,
			jobs_prefiltered=0,
			detail_checks=0,
		),
	)

	result = CliRunner().invoke(cli, ["--data-dir", str(tmp_path), "--json", "search", "golang"])

	assert result.exit_code == 0, result.output
	parsed = json.loads(result.output)
	snapshot = parsed["pagination"]["index_snapshot"]
	info = get_index_info(tmp_path)
	assert snapshot == {
		"source": info["source"], "page": info["page"], "count": info["count"], "saved_at": info["saved_at"],
	}
	assert snapshot["source"] == "search:golang"
	assert snapshot["page"] == 1
	assert snapshot["count"] == 1


@patch("boss_agent_cli.commands.export.get_platform_instance")
@patch("boss_agent_cli.commands.export.AuthManager")
def test_export_to_stdout(mock_auth_cls, mock_client_cls):
	mock_client =	_ctx_mock(mock_client_cls)
	mock_client.search_jobs.return_value = {
		"zpData": {
			"hasMore": False,
			"jobList": [
				{
					"encryptJobId": "j1",
					"jobName": "Go 开发",
					"brandName": "TestCo",
					"salaryDesc": "20K",
					"cityName": "广州",
					"areaDistrict": "天河区",
					"jobExperience": "3-5年",
					"jobDegree": "本科",
					"skills": ["Golang"],
					"welfareList": ["五险一金"],
					"brandIndustry": "互联网",
					"brandScaleName": "100-499人",
					"brandStageName": "A轮",
					"bossName": "李",
					"bossTitle": "HR",
					"bossOnline": True,
					"securityId": "sec_e1",
				},
			],
		},
	}
	runner = CliRunner()
	result = runner.invoke(cli, ["export", "golang", "--count", "1"])
	assert result.exit_code == 0
	parsed = json.loads(result.output)
	assert parsed["ok"] is True
	assert parsed["data"]["count"] == 1
	assert parsed["data"]["format"] == "csv"
	assert len(parsed["data"]["jobs"]) == 1


@patch("boss_agent_cli.commands.export.get_platform_instance")
@patch("boss_agent_cli.commands.export.AuthManager")
def test_export_supports_data_envelope(mock_auth_cls, mock_client_cls):
	mock_client = _ctx_mock(mock_client_cls)
	mock_client.search_jobs.return_value = {
		"code": 200,
		"data": {
			"hasMore": False,
			"jobList": [
				{
					"encryptJobId": "j1",
					"jobName": "Go 开发",
					"brandName": "示例科技",
					"salaryDesc": "20K-30K",
					"cityName": "上海",
					"areaDistrict": "浦东",
					"jobExperience": "3-5年",
					"jobDegree": "本科",
					"skills": ["Go"],
					"welfareList": ["双休"],
					"brandIndustry": "互联网",
					"brandScaleName": "100-499人",
					"brandStageName": "A轮",
					"bossName": "王经理",
					"bossTitle": "HRBP",
					"bossOnline": True,
					"securityId": "sec_z1",
				},
			],
		},
	}
	runner = CliRunner()
	result = runner.invoke(cli, ["--json", "export", "golang", "--count", "1"])
	assert result.exit_code == 0
	parsed = json.loads(result.output)
	assert parsed["ok"] is True
	assert parsed["data"]["jobs"][0]["company"] == "示例科技"


@patch("boss_agent_cli.commands.export.get_platform_instance")
@patch("boss_agent_cli.commands.export.AuthManager")
def test_export_reports_search_error(mock_auth_cls, mock_client_cls):
	mock_client = _ctx_mock(mock_client_cls)
	mock_client.search_jobs.return_value = {"code": 36, "message": "account risk"}
	mock_client.parse_error.return_value = ("ACCOUNT_RISK", "account risk")
	runner = CliRunner()
	result = runner.invoke(cli, ["export", "golang", "--count", "1"])
	assert result.exit_code == 1
	parsed = json.loads(result.output)
	assert parsed["error"]["code"] == "ACCOUNT_RISK"
	assert parsed["error"]["message"] == risk_error_message("ACCOUNT_RISK")
	assert "account risk" not in parsed["error"]["message"]


def test_export_rejects_blank_query():
	"""纯空白的 query 不能变成一次无关键词的全量导出。"""
	for query in ("", " "):
		result = CliRunner().invoke(cli, ["export", query])
		assert result.exit_code == 1, repr(query)
		parsed = json.loads(result.output)
		assert parsed["error"]["code"] == "INVALID_PARAM", repr(query)


def _make_friend_item(name, brand, relation_type, last_ts):
	"""构造 friend_list API 返回的单条记录"""
	return {
		"name": name,
		"title": "HR",
		"brandName": brand,
		"lastMsg": "你好",
		"lastTime": "今天 10:00",
		"lastTS": last_ts,
		"securityId": f"sec_{name}",
		"encryptJobId": f"job_{name}",
		"unreadMsgCount": 0,
		"relationType": relation_type,
		"friendSource": 0,
		"sourceType": 0,
		"lastMessageInfo": {"status": 2},
	}


@patch("boss_agent_cli.commands.chat.get_platform_instance")
@patch("boss_agent_cli.commands.chat.AuthManager")
def test_chat_does_not_require_stored_credentials_before_platform_read(mock_auth_cls, mock_client_cls):
	"""显式现有浏览器读取不应被命令层的本地凭据预检阻止。"""
	mock_auth_cls.return_value.check_status.return_value = None
	_ctx_mock(mock_client_cls)
	mock_client_cls.return_value.friend_list.return_value = {"zpData": {"result": []}}

	result = CliRunner().invoke(cli, ["--browser-source", "existing-browser", "chat"])

	assert result.exit_code == 0
	mock_auth_cls.return_value.check_status.assert_not_called()
	mock_client_cls.return_value.friend_list.assert_called_once_with(page=1)


@patch("boss_agent_cli.commands.chat.get_platform_instance")
@patch("boss_agent_cli.commands.chat.AuthManager")
def test_chat_from_boss_filter(mock_auth_cls, mock_client_cls):
	"""--from boss 只返回 relationType=1 的记录"""
	import time
	now_ms = int(time.time() * 1000)
	mock_auth_cls.return_value.check_status.return_value = {"cookies": {}}
	_ctx_mock(mock_client_cls)
	mock_client_cls.return_value.friend_list.return_value = {
		"zpData": {
			"result": [
				_make_friend_item("张HR", "阿里", 1, now_ms),
				_make_friend_item("我自己", "腾讯", 2, now_ms),
				_make_friend_item("李HR", "字节", 1, now_ms),
			],
		},
	}
	runner = CliRunner()
	result = runner.invoke(cli, ["chat", "--from", "boss"])
	assert result.exit_code == 0
	parsed = json.loads(result.output)
	assert parsed["ok"] is True
	assert len(parsed["data"]) == 2
	assert all(f["initiated_by"] == "对方主动" for f in parsed["data"])


@patch("boss_agent_cli.commands.chat.get_platform_instance")
@patch("boss_agent_cli.commands.chat.AuthManager")
def test_chat_boolean_codes_are_not_labels_or_counts(mock_auth_cls, mock_client_cls, tmp_path):
	"""JSON 布尔不是平台数值编码：不能变成「对方主动」「未读」或未读数（Issue #915）。"""
	mock_auth_cls.return_value.check_status.return_value = {"cookies": {}}
	_ctx_mock(mock_client_cls)
	item = _make_friend_item("联系人甲", "示例公司甲", True, 1700000000000)
	item["lastMessageInfo"] = {"status": True}
	item["unreadMsgCount"] = True
	mock_client_cls.return_value.friend_list.return_value = {"zpData": {"result": [item]}}

	result = CliRunner().invoke(cli, ["--data-dir", str(tmp_path), "chat"])

	assert result.exit_code == 0, result.output
	row = json.loads(result.output)["data"][0]
	assert row["initiated_by"] == "未知"
	assert row["msg_status"] == "未知"
	assert row["unread"] == 0
	assert row["last_ts"] == 1700000000000


@patch("boss_agent_cli.commands.chat.get_platform_instance")
@patch("boss_agent_cli.commands.chat.AuthManager")
def test_chat_hints_preserve_data_dir(mock_auth_cls, mock_client_cls, tmp_path):
	"""沟通列表的后继命令必须在同一数据目录执行（Issue #917）。"""
	mock_auth_cls.return_value.check_status.return_value = {"cookies": {}}
	_ctx_mock(mock_client_cls)
	mock_client_cls.return_value.friend_list.return_value = {
		"zpData": {
			"result": [_make_friend_item("联系人甲", "示例公司甲", 1, 1700000000000)],
			"hasMore": True,
		},
	}

	result = CliRunner().invoke(cli, ["--data-dir", str(tmp_path), "chat"])

	assert result.exit_code == 0, result.output
	prefix = f"boss --data-dir {tmp_path.resolve()}"
	assert json.loads(result.output)["hints"]["next_actions"] == [
		f"{prefix} detail <security_id>",
		f"{prefix} chatmsg <uid>",
		f"{prefix} chat --page 2",
	]


@patch("boss_agent_cli.commands.chat.get_platform_instance")
@patch("boss_agent_cli.commands.chat.AuthManager")
def test_chat_pagination_reports_platform_page_evidence(mock_auth_cls, mock_client_cls):
	"""--page 必须有分页证据：只有平台 hasMore=true 才提示下一页。"""
	import time
	now_ms = int(time.time() * 1000)
	_ctx_mock(mock_client_cls)
	runner = CliRunner()
	for raw_has_more, expected in ((True, True), (False, False), ("missing", None)):
		platform_data = {"result": [_make_friend_item("张HR", "阿里", 1, now_ms)]}
		if raw_has_more != "missing":
			platform_data["hasMore"] = raw_has_more
		mock_client_cls.return_value.friend_list.reset_mock()
		mock_client_cls.return_value.friend_list.return_value = {"zpData": platform_data}

		result = runner.invoke(cli, ["chat", "--page", "2", "--from", "boss", "--days", "7"])

		assert result.exit_code == 0, result.output
		payload = json.loads(result.output)
		pagination = payload["pagination"]
		assert pagination["page"] == 2
		assert pagination["has_more"] is expected
		assert pagination["has_more_source"] == ("unknown" if expected is None else "platform_hasMore")
		assert pagination["total"] == 1
		assert pagination["total_kind"] == "returned_page_count"
		next_pages = [action for action in payload["hints"]["next_actions"] if "chat --page" in action]
		assert len(next_pages) == (1 if expected is True else 0)
		if expected is True:
			assert next_pages[0] == f"boss --data-dir {_DEFAULT_DATA_DIR} chat --page 3 --from boss --days 7"
		if expected is None:
			assert payload["hints"]["operator_actions"]
		mock_client_cls.return_value.friend_list.assert_called_once_with(page=2)


@patch("boss_agent_cli.commands.chat.get_platform_instance")
@patch("boss_agent_cli.commands.chat.AuthManager")
def test_chat_days_filter(mock_auth_cls, mock_client_cls):
	"""--days 3 只返回最近 3 天的记录"""
	import time
	now_ms = int(time.time() * 1000)
	old_ms = now_ms - 5 * 86400 * 1000  # 5 天前
	mock_auth_cls.return_value.check_status.return_value = {"cookies": {}}
	_ctx_mock(mock_client_cls)
	mock_client_cls.return_value.friend_list.return_value = {
		"zpData": {
			"result": [
				_make_friend_item("新HR", "阿里", 1, now_ms),
				_make_friend_item("旧HR", "腾讯", 1, old_ms),
			],
		},
	}
	runner = CliRunner()
	result = runner.invoke(cli, ["chat", "--days", "3"])
	assert result.exit_code == 0
	parsed = json.loads(result.output)
	assert parsed["ok"] is True
	assert len(parsed["data"]) == 1
	assert parsed["data"][0]["brand_name"] == "阿里"


def test_chat_rejects_overflowing_days():
	"""天数值大到 timedelta / float 转换溢出时，参数错误在 fetch 前就返回信封。"""
	runner = CliRunner()
	result = runner.invoke(cli, ["chat", "--days", "9" * 400])
	assert result.exit_code == 1
	parsed = json.loads(result.output)
	assert parsed["ok"] is False
	assert parsed["error"]["code"] == "INVALID_PARAM"


@patch("boss_agent_cli.commands.chat.get_platform_instance")
@patch("boss_agent_cli.commands.chat.AuthManager")
def test_chat_handles_null_last_message_info(mock_auth_cls, mock_client_cls):
	"""BOSS 可能返回 lastMessageInfo=null，chat 应兜底而不是崩溃。"""
	import time
	now_ms = int(time.time() * 1000)
	mock_auth_cls.return_value.check_status.return_value = {"cookies": {}}
	_ctx_mock(mock_client_cls)
	item = _make_friend_item("HR", "腾讯", 2, now_ms)
	item["lastMsg"] = None
	item["lastMessageInfo"] = None
	mock_client_cls.return_value.friend_list.return_value = {
		"zpData": {
			"result": [item],
		},
	}
	runner = CliRunner()
	result = runner.invoke(cli, ["chat"])
	assert result.exit_code == 0
	parsed = json.loads(result.output)
	assert parsed["ok"] is True
	assert parsed["data"][0]["last_msg"] == "-"
	assert parsed["data"][0]["msg_status"] == "未知"


@patch("boss_agent_cli.commands.chat.get_platform_instance")
@patch("boss_agent_cli.commands.chat.AuthManager")
def test_chat_combined_filter(mock_auth_cls, mock_client_cls):
	"""--from boss --days 3 组合筛选"""
	import time
	now_ms = int(time.time() * 1000)
	old_ms = now_ms - 5 * 86400 * 1000
	mock_auth_cls.return_value.check_status.return_value = {"cookies": {}}
	_ctx_mock(mock_client_cls)
	mock_client_cls.return_value.friend_list.return_value = {
		"zpData": {
			"result": [
				_make_friend_item("新HR", "阿里", 1, now_ms),       # 命中
				_make_friend_item("新我", "腾讯", 2, now_ms),       # from 不匹配
				_make_friend_item("旧HR", "字节", 1, old_ms),       # days 不匹配
			],
		},
	}
	runner = CliRunner()
	result = runner.invoke(cli, ["chat", "--from", "boss", "--days", "3"])
	assert result.exit_code == 0
	parsed = json.loads(result.output)
	assert parsed["ok"] is True
	assert len(parsed["data"]) == 1
	assert parsed["data"][0]["brand_name"] == "阿里"
	assert parsed["data"][0]["initiated_by"] == "对方主动"


@patch("boss_agent_cli.commands.chat.get_platform_instance")
@patch("boss_agent_cli.commands.chat.AuthManager")
def test_chat_reports_friend_list_error(mock_auth_cls, mock_client_cls):
	mock_auth_cls.return_value.check_status.return_value = {"cookies": {}}
	_ctx_mock(mock_client_cls)
	mock_client_cls.return_value.friend_list.return_value = {"code": 37, "message": "stoken expired"}
	mock_client_cls.return_value.parse_error.return_value = ("TOKEN_REFRESH_FAILED", "stoken expired")
	runner = CliRunner()
	result = runner.invoke(cli, ["chat"])
	assert result.exit_code == 1
	parsed = json.loads(result.output)
	assert parsed["error"]["code"] == "TOKEN_REFRESH_FAILED"
	assert parsed["error"]["message"] == "stoken expired"
	assert parsed["error"]["recoverable"] is True
	assert shlex.split(parsed["error"]["recovery_action"]) == ["boss", "--data-dir", _DEFAULT_DATA_DIR, "login"]


@patch("boss_agent_cli.commands.chat.get_platform_instance")
@patch("boss_agent_cli.commands.chat.AuthManager")
def test_chat_reports_not_supported_when_friend_list_missing(mock_auth_cls, mock_client_cls):
	mock_auth_cls.return_value.check_status.return_value = {"cookies": {}}
	_ctx_mock(mock_client_cls)
	mock_client_cls.return_value.friend_list.side_effect = NotImplementedError("friend_list is not supported")
	runner = CliRunner()
	result = runner.invoke(cli, ["chat"])
	assert result.exit_code == 1
	parsed = json.loads(result.output)
	assert parsed["error"]["code"] == "NOT_SUPPORTED"
	assert parsed["error"]["message"] == "friend_list is not supported"
	assert parsed["error"]["recoverable"] is True
	assert parsed["error"]["recovery_action"] == "切换平台或调整命令参数后重试"


@patch("boss_agent_cli.commands.chat.get_platform_instance")
@patch("boss_agent_cli.commands.chat.AuthManager")
def test_chat_export_md(mock_auth_cls, mock_client_cls, tmp_path):
	"""--export md 导出包含联系人标识映射表和 diff 摘要"""
	import time
	now_ms = int(time.time() * 1000)
	mock_auth_cls.return_value.check_status.return_value = {"cookies": {}}
	_ctx_mock(mock_client_cls)
	mock_client_cls.return_value.friend_list.return_value = {
		"zpData": {
			"result": [
				_make_friend_item("张HR", "阿里", 1, now_ms),
				_make_friend_item("我自己", "腾讯", 2, now_ms),
			],
		},
	}
	out_file = str(tmp_path / "chat.md")
	runner = CliRunner()
	result = runner.invoke(cli, [
		"--data-dir", str(tmp_path),
		"chat", "--export", "md", "-o", out_file,
	])
	assert result.exit_code == 0
	with open(out_file, encoding="utf-8") as f:
		content = f.read()
	# 映射表标题已改为「联系人标识」：展示的是可跨请求复用的 uid
	assert "联系人标识映射表" in content
	assert "sec_张HR" in content    # 无 uid 时回退展示 security_id
	assert "S1" in content          # 主表用短编号
	assert "BOSS 直聘沟通列表" in content
	assert "对方主动" in content
	# 快照应已保存
	snapshot_dir = tmp_path / "chat-history"
	assert snapshot_dir.exists()
	json_files = list(snapshot_dir.glob("*.json"))
	assert len(json_files) == 1


@pytest.mark.parametrize("filters", [["--from", "boss"], ["--days", "7"]], ids=["from", "days"])
@patch("boss_agent_cli.commands.chat.get_platform_instance")
@patch("boss_agent_cli.commands.chat.AuthManager")
def test_chat_export_filtering_does_not_mark_unselected_contacts_removed(mock_auth_cls, mock_client_cls, tmp_path, filters):
	"""快照记录全部观察，导出正文与变化摘要使用相同筛选范围（Issue #911）。"""
	import datetime
	import time
	now_ms = int(time.time() * 1000)
	old_ms = now_ms - 14 * 24 * 3600 * 1000
	mock_auth_cls.return_value.check_status.return_value = {"cookies": {}}
	_ctx_mock(mock_client_cls)
	selected = {**_make_friend_item("联系人甲", "示例公司甲", 1, now_ms), "uid": 101, "unreadMsgCount": 2}
	unselected = {**_make_friend_item("联系人乙", "示例公司乙", 2, old_ms), "uid": 202, "unreadMsgCount": 3}
	new_unselected = {**_make_friend_item("联系人丙", "示例公司丙", 2, old_ms), "uid": 303}
	mock_client_cls.return_value.friend_list.return_value = {
		"zpData": {"hasMore": False, "result": [selected, unselected, new_unselected]},
	}
	history = tmp_path / "chat-history"
	history.mkdir()
	yesterday = (datetime.date.today() - datetime.timedelta(days=1)).isoformat()
	(history / f"{yesterday}.json").write_text(
		json.dumps([{"uid": 101, "name": "联系人甲"}, {"uid": 202, "name": "联系人乙"}]),
		encoding="utf-8",
	)

	out_file = tmp_path / "chat.md"
	result = CliRunner().invoke(cli, [
		"--json", "--data-dir", str(tmp_path),
		"chat", *filters, "--export", "md", "-o", str(out_file),
	])

	assert result.exit_code == 0, result.output
	payload = json.loads(result.output)
	assert payload["data"]["count"] == 1
	assert payload["data"]["diff"]["removed"] == []
	assert payload["data"]["diff"]["added"] == []
	assert [row["uid"] for row in payload["data"]["diff"]["new_unread"]] == [101]
	assert payload["data"]["diff"]["complete"] is True
	content = out_file.read_text(encoding="utf-8")
	assert "已消失" not in content
	assert "联系人乙" not in content
	assert "联系人丙" not in content
	today = datetime.date.today().isoformat()
	saved = json.loads((history / f"{today}.json").read_text(encoding="utf-8"))
	assert {str(item["uid"]) for item in saved} == {"101", "202", "303"}


@pytest.mark.parametrize(
	("page", "paging", "fmt", "complete"),
	[
		pytest.param(1, {"hasMore": False}, "md", True, id="complete"),
		pytest.param(1, {"hasMore": True}, "md", False, id="more-pages"),
		pytest.param(2, {"hasMore": False}, "md", False, id="last-page-only"),
		pytest.param(1, {}, "md", False, id="missing-marker"),
		pytest.param(1, {"hasMore": None}, "md", False, id="null-marker"),
		pytest.param(1, {"hasMore": "false"}, "md", False, id="ambiguous-marker"),
		pytest.param(1, {"hasMore": True}, "html", False, id="html-partial"),
	],
)
@patch("boss_agent_cli.commands.chat.get_platform_instance")
@patch("boss_agent_cli.commands.chat.AuthManager")
def test_chat_export_removal_requires_complete_list(mock_auth_cls, mock_client_cls, tmp_path, page, paging, fmt, complete):
	"""只有完整列表能证明联系人消失；部分观察在信封和正文说明局限（Issue #911）。"""
	import datetime
	import time
	now_ms = int(time.time() * 1000)
	mock_auth_cls.return_value.check_status.return_value = {"cookies": {}}
	_ctx_mock(mock_client_cls)
	first = {**_make_friend_item("联系人甲", "示例公司甲", 1, now_ms), "uid": 101}
	mock_client_cls.return_value.friend_list.return_value = {
		"zpData": {**paging, "result": [first]},
	}
	history = tmp_path / "chat-history"
	history.mkdir()
	yesterday = (datetime.date.today() - datetime.timedelta(days=1)).isoformat()
	(history / f"{yesterday}.json").write_text(
		json.dumps([{"uid": 101, "name": "联系人甲"}, {"uid": 202, "name": "联系人乙"}]),
		encoding="utf-8",
	)

	out_file = tmp_path / f"chat.{fmt}"
	result = CliRunner().invoke(cli, [
		"--json", "--data-dir", str(tmp_path),
		"chat", "--page", str(page), "--export", fmt, "-o", str(out_file),
	])

	assert result.exit_code == 0, result.output
	payload = json.loads(result.output)
	assert payload["data"]["diff"]["complete"] is complete
	content = out_file.read_text(encoding="utf-8")
	if complete:
		assert [row["uid"] for row in payload["data"]["diff"]["removed"]] == [202]
		assert "已消失" in content
		assert "本次采集不完整" not in content
	else:
		assert payload["data"]["diff"]["removed"] == []
		assert "已消失" not in content
		assert "本次采集不完整" in content
	mock_client_cls.return_value.friend_list.assert_called_once_with(page=page)


@patch("boss_agent_cli.commands.chat.get_platform_instance")
@patch("boss_agent_cli.commands.chat.AuthManager")
def test_chat_export_csv(mock_auth_cls, mock_client_cls, tmp_path):
	"""--export csv 导出 CSV 格式"""
	import time
	now_ms = int(time.time() * 1000)
	mock_auth_cls.return_value.check_status.return_value = {"cookies": {}}
	_ctx_mock(mock_client_cls)
	mock_client_cls.return_value.friend_list.return_value = {
		"zpData": {
			"result": [
				_make_friend_item("张HR", "阿里", 1, now_ms),
			],
		},
	}
	out_file = str(tmp_path / "chat.csv")
	runner = CliRunner()
	result = runner.invoke(cli, [
		"--data-dir", str(tmp_path),
		"chat", "--export", "csv", "-o", out_file,
	])
	assert result.exit_code == 0
	with open(out_file, encoding="utf-8") as f:
		content = f.read()
	assert "name,title,brand_name" in content
	assert "张HR" in content


@patch("boss_agent_cli.commands.chat.get_platform_instance")
@patch("boss_agent_cli.commands.chat.AuthManager")
def test_chat_export_unwritable_export_dir_returns_local_io_error(mock_auth_cls, mock_client_cls, tmp_path):
	"""export_dir 指向同名文件时是本地 IO 错误，不能报成可重试的 NETWORK_ERROR。"""
	import time
	now_ms = int(time.time() * 1000)
	mock_auth_cls.return_value.check_status.return_value = {"cookies": {}}
	_ctx_mock(mock_client_cls)
	mock_client_cls.return_value.friend_list.return_value = {
		"zpData": {
			"result": [
				_make_friend_item("张HR", "阿里", 1, now_ms),
			],
		},
	}
	blocker = tmp_path / "blocked"
	blocker.write_text("not a directory", encoding="utf-8")
	(tmp_path / "config.json").write_text(json.dumps({"export_dir": str(blocker)}), encoding="utf-8")

	result = CliRunner().invoke(cli, ["--data-dir", str(tmp_path), "chat", "--export", "json"])
	parsed = json.loads(result.output)
	assert result.exit_code == 1
	assert parsed["error"]["code"] == "LOCAL_IO_ERROR"
	assert parsed["error"]["recoverable"] is False
	assert "父路径不是目录" in parsed["error"]["message"]
	assert str(blocker) in parsed["error"]["message"]
	mock_auth_cls.assert_not_called()
	mock_client_cls.assert_not_called()
	assert not (tmp_path / "chat-history").exists()


@patch("boss_agent_cli.commands.chat.get_platform_instance")
@patch("boss_agent_cli.commands.chat.AuthManager")
def test_chat_export_non_string_export_dir_returns_config_invalid(mock_auth_cls, mock_client_cls, tmp_path):
	"""config.json 的 export_dir 不是字符串时不能抛 os.path.expanduser 的 TypeError。"""
	import time
	now_ms = int(time.time() * 1000)
	mock_auth_cls.return_value.check_status.return_value = {"cookies": {}}
	_ctx_mock(mock_client_cls)
	mock_client_cls.return_value.friend_list.return_value = {
		"zpData": {
			"result": [
				_make_friend_item("张HR", "阿里", 1, now_ms),
			],
		},
	}
	(tmp_path / "config.json").write_text(json.dumps({"export_dir": 9}), encoding="utf-8")

	result = CliRunner().invoke(cli, ["--data-dir", str(tmp_path), "chat", "--export", "json"])
	parsed = json.loads(result.output)
	assert result.exit_code == 1
	assert parsed["error"]["code"] == "CONFIG_INVALID"
	assert "export_dir" in parsed["error"]["message"]
	assert "9" in parsed["error"]["message"]
	assert parsed["error"]["recoverable"] is True
	assert "config reset export_dir" in parsed["error"]["recovery_action"]


@patch("boss_agent_cli.commands.chat.get_platform_instance")
@patch("boss_agent_cli.commands.chat.AuthManager")
def test_chat_export_container_export_dir_returns_config_invalid(mock_auth_cls, mock_client_cls, tmp_path):
	"""数组 / 对象形态的 export_dir 同样按配置损坏处理。"""
	import time
	now_ms = int(time.time() * 1000)
	mock_auth_cls.return_value.check_status.return_value = {"cookies": {}}
	_ctx_mock(mock_client_cls)
	mock_client_cls.return_value.friend_list.return_value = {
		"zpData": {"result": [_make_friend_item("张HR", "阿里", 1, now_ms)]},
	}
	for value in (["/tmp/exports"], {"path": "/tmp/exports"}, [], {}, False, 0):
		(tmp_path / "config.json").write_text(json.dumps({"export_dir": value}), encoding="utf-8")

		result = CliRunner().invoke(cli, ["--data-dir", str(tmp_path), "chat", "--export", "json"])
		parsed = json.loads(result.output)
		assert result.exit_code == 1
		assert parsed["error"]["code"] == "CONFIG_INVALID"
		assert repr(value) in parsed["error"]["message"]

	mock_auth_cls.assert_not_called()
	mock_client_cls.assert_not_called()
	assert not (tmp_path / "chat-export").exists()
	assert not (tmp_path / "chat-history").exists()


@patch("boss_agent_cli.commands.chat.get_platform_instance")
@patch("boss_agent_cli.commands.chat.AuthManager")
def test_chat_export_output_path_outside_data_dir_is_written(mock_auth_cls, mock_client_cls, tmp_path):
	"""-o 指定的绝对路径不在当前目录或数据目录下时也要照写，不能报「输出路径不安全」。"""
	import time
	now_ms = int(time.time() * 1000)
	mock_auth_cls.return_value.check_status.return_value = {"cookies": {}}
	_ctx_mock(mock_client_cls)
	mock_client_cls.return_value.friend_list.return_value = {
		"zpData": {"result": [_make_friend_item("张HR", "阿里", 1, now_ms)]},
	}
	data_dir = tmp_path / "data"
	data_dir.mkdir()
	output_path = tmp_path / "elsewhere" / "chat.json"

	result = CliRunner().invoke(cli, [
		"--data-dir", str(data_dir), "chat", "--export", "json", "-o", str(output_path),
	])
	parsed = json.loads(result.output)
	assert result.exit_code == 0
	assert parsed["ok"] is True
	assert parsed["data"]["path"] == str(output_path)
	assert output_path.exists()


@patch("boss_agent_cli.commands.chat.get_platform_instance")
@patch("boss_agent_cli.commands.chat.AuthManager")
def test_chat_export_output_path_expands_home(mock_auth_cls, mock_client_cls, tmp_path, monkeypatch):
	"""-o ~/chat.json 要展开到用户主目录，而不是在当前目录建一个名叫 ~ 的目录。"""
	import time
	now_ms = int(time.time() * 1000)
	mock_auth_cls.return_value.check_status.return_value = {"cookies": {}}
	_ctx_mock(mock_client_cls)
	mock_client_cls.return_value.friend_list.return_value = {
		"zpData": {"result": [_make_friend_item("张HR", "阿里", 1, now_ms)]},
	}
	home = tmp_path / "home"
	home.mkdir()
	monkeypatch.setenv("HOME", str(home))

	result = CliRunner().invoke(cli, [
		"--data-dir", str(tmp_path / "data"), "chat", "--export", "json", "-o", "~/chat.json",
	])
	parsed = json.loads(result.output)
	assert result.exit_code == 0
	assert parsed["data"]["path"] == str(home / "chat.json")
	assert (home / "chat.json").exists()
	assert not (tmp_path / "~").exists()


@patch("boss_agent_cli.commands.chat.get_platform_instance")
@patch("boss_agent_cli.commands.chat.AuthManager")
def test_chat_export_json_default_path(mock_auth_cls, mock_client_cls, tmp_path):
	"""--export json 不指定 -o 时自动保存到 export_dir"""
	import time
	now_ms = int(time.time() * 1000)
	mock_auth_cls.return_value.check_status.return_value = {"cookies": {}}
	_ctx_mock(mock_client_cls)
	mock_client_cls.return_value.friend_list.return_value = {
		"zpData": {
			"result": [
				_make_friend_item("张HR", "阿里", 1, now_ms),
			],
		},
	}
	# 写 config 让 export_dir 指向 tmp_path 下
	export_dir = tmp_path / "exports"
	config_path = tmp_path / "config.json"
	config_path.write_text(json.dumps({"export_dir": str(export_dir)}))

	runner = CliRunner()
	result = runner.invoke(cli, [
		"--data-dir", str(tmp_path),
		"chat", "--export", "json",
	])
	assert result.exit_code == 0
	parsed = json.loads(result.output)
	assert parsed["ok"] is True
	assert parsed["data"]["format"] == "json"
	# 文件应已写入 export_dir
	import datetime
	today = datetime.date.today().isoformat()
	expected = export_dir / f"沟通列表-{today}.json"
	assert expected.exists()
	with open(expected, encoding="utf-8") as f:
		items = json.load(f)
	assert items[0]["security_id"] == "sec_张HR"


@patch("boss_agent_cli.commands.chat.get_platform_instance")
@patch("boss_agent_cli.commands.chat.AuthManager")
def test_chat_snapshot_diff(mock_auth_cls, mock_client_cls, tmp_path):
	"""第二次导出时 diff 能检测新增条目"""
	import time
	now_ms = int(time.time() * 1000)

	# 先手动写入一份"昨天"的快照
	import datetime
	snapshot_dir = tmp_path / "chat-history"
	snapshot_dir.mkdir(parents=True)
	yesterday = (datetime.date.today() - datetime.timedelta(days=1)).isoformat()
	prev_snapshot = [
		{"name": "张HR", "brand_name": "阿里", "uid": "uid_张HR",
		 "security_id": "sec_张HR", "unread": 0, "last_time": "昨天"},
	]
	with open(snapshot_dir / f"{yesterday}.json", "w") as f:
		json.dump(prev_snapshot, f)

	# 现在 API 返回多了一条
	mock_auth_cls.return_value.check_status.return_value = {"cookies": {}}
	_ctx_mock(mock_client_cls)
	# 跨天 diff 必须靠稳定 uid；security_id 每次请求轮换（Issue #2887）。
	zhangs = _make_friend_item("张HR", "阿里", 1, now_ms)
	zhangs["uid"] = "uid_张HR"
	new_hr = _make_friend_item("新HR", "字节", 1, now_ms)
	new_hr["uid"] = "uid_新HR"
	mock_client_cls.return_value.friend_list.return_value = {
		"zpData": {
			"result": [zhangs, new_hr],
		},
	}
	out_file = str(tmp_path / "chat.md")
	runner = CliRunner()
	result = runner.invoke(cli, [
		"--data-dir", str(tmp_path),
		"chat", "--export", "md", "-o", out_file,
	])
	assert result.exit_code == 0
	with open(out_file, encoding="utf-8") as f:
		content = f.read()
	assert "新增 1 条" in content
	assert "NEW" in content


# ── 负面路径 / 安全测试 ──────────────────────────────────────────


def test_csv_formula_injection_sanitized(tmp_path):
	"""CSV 导出时以 =+@- 开头的值应被前置单引号"""
	from boss_agent_cli.commands.chat import _sanitize_csv_cell
	assert _sanitize_csv_cell("=cmd|' /C calc'!A0") == "'=cmd|' /C calc'!A0"
	assert _sanitize_csv_cell("+SUM(A1:A2)") == "'+SUM(A1:A2)"
	assert _sanitize_csv_cell("-1+2") == "'-1+2"
	assert _sanitize_csv_cell("@risk") == "'@risk"
	assert _sanitize_csv_cell("正常文本") == "正常文本"
	assert _sanitize_csv_cell("") == ""


def test_md_escape_pipe_and_newline():
	"""Markdown 表格中管道符和换行应被转义"""
	from boss_agent_cli.commands.chat import _escape_md_cell
	assert _escape_md_cell("消息|含管道符") == "消息\\|含管道符"
	assert _escape_md_cell("多行\n消息") == "多行 消息"
	assert _escape_md_cell("正常") == "正常"


@patch("boss_agent_cli.commands.chat.get_platform_instance")
@patch("boss_agent_cli.commands.chat.AuthManager")
def test_chat_export_none_fields(mock_auth_cls, mock_client_cls, tmp_path):
	"""API 返回 None 字段时不应 crash"""
	import time
	now_ms = int(time.time() * 1000)
	mock_auth_cls.return_value.check_status.return_value = {"cookies": {}}
	_ctx_mock(mock_client_cls)
	mock_client_cls.return_value.friend_list.return_value = {
		"zpData": {
			"result": [{
				"name": None,
				"title": None,
				"brandName": None,
				"lastMsg": None,
				"lastTime": "今天",
				"lastTS": now_ms,
				"securityId": "sec_null",
				"encryptJobId": None,
				"unreadMsgCount": None,
				"relationType": 1,
				"lastMessageInfo": {"status": None},
			}],
		},
	}
	out_file = str(tmp_path / "chat.md")
	runner = CliRunner()
	result = runner.invoke(cli, [
		"--data-dir", str(tmp_path),
		"chat", "--export", "md", "-o", out_file,
	])
	assert result.exit_code == 0


@patch("boss_agent_cli.commands.chat.get_platform_instance")
@patch("boss_agent_cli.commands.chat.AuthManager")
def test_chat_export_unknown_relation_type(mock_auth_cls, mock_client_cls, tmp_path):
	"""未知 relationType 应渲染到「未知」分组，不被丢弃"""
	import time
	now_ms = int(time.time() * 1000)
	mock_auth_cls.return_value.check_status.return_value = {"cookies": {}}
	_ctx_mock(mock_client_cls)
	mock_client_cls.return_value.friend_list.return_value = {
		"zpData": {
			"result": [
				{**_make_friend_item("张HR", "阿里", 1, now_ms), "relationType": 99},
			],
		},
	}
	out_file = str(tmp_path / "chat.md")
	runner = CliRunner()
	result = runner.invoke(cli, [
		"--data-dir", str(tmp_path),
		"chat", "--export", "md", "-o", out_file,
	])
	assert result.exit_code == 0
	with open(out_file, encoding="utf-8") as f:
		content = f.read()
	assert "未知" in content
	assert "S1" in content  # 应该被渲染到


def test_snapshot_corrupted_structure(tmp_path):
	"""快照文件结构损坏时应安全降级，不 crash"""
	from boss_agent_cli.commands.chat import _load_snapshot
	from boss_agent_cli.output import Logger
	logger = Logger("error")

	# 非数组
	bad_file = tmp_path / "bad.json"
	bad_file.write_text('{"not": "a list"}')
	assert _load_snapshot(str(bad_file), logger) is None

	# 数组含非 dict
	bad_file2 = tmp_path / "bad2.json"
	bad_file2.write_text('[1, "string", {"security_id": "ok"}]')
	result = _load_snapshot(str(bad_file2), logger)
	assert result == [{"security_id": "ok"}]


@patch("boss_agent_cli.commands.chat.get_platform_instance")
@patch("boss_agent_cli.commands.chat.AuthManager")
def test_chat_snapshot_page_merge(mock_auth_cls, mock_client_cls, tmp_path):
	"""同天不同页的快照应合并，而非覆盖"""
	import datetime
	import time
	now_ms = int(time.time() * 1000)

	# 模拟第一次 page=1 的快照
	snapshot_dir = tmp_path / "chat-history"
	snapshot_dir.mkdir(parents=True)
	today = datetime.date.today().isoformat()
	page1_data = [
		{"name": "P1_HR", "brand_name": "公司A", "security_id": "sid_a", "unread": 0},
	]
	with open(snapshot_dir / f"{today}.json", "w") as f:
		json.dump(page1_data, f)

	# 现在 API 返回 page=2 的不同记录
	mock_auth_cls.return_value.check_status.return_value = {"cookies": {}}
	_ctx_mock(mock_client_cls)
	mock_client_cls.return_value.friend_list.return_value = {
		"zpData": {
			"result": [
				_make_friend_item("P2_HR", "公司B", 1, now_ms),
			],
		},
	}
	runner = CliRunner()
	result = runner.invoke(cli, [
		"--data-dir", str(tmp_path),
		"chat", "--export", "json", "-o", str(tmp_path / "out.json"),
	])
	assert result.exit_code == 0

	# 验证快照包含两页的数据
	with open(snapshot_dir / f"{today}.json", encoding="utf-8") as f:
		merged = json.load(f)
	sids = {item["security_id"] for item in merged}
	assert "sid_a" in sids      # page 1 保留
	assert "sec_P2_HR" in sids  # page 2 新增


@patch("boss_agent_cli.commands.chat.get_platform_instance")
@patch("boss_agent_cli.commands.chat.AuthManager")
def test_chat_export_html(mock_auth_cls, mock_client_cls, tmp_path):
	"""--export html 导出 HTML 格式，包含表格、分组和映射表"""
	import time
	now_ms = int(time.time() * 1000)
	mock_auth_cls.return_value.check_status.return_value = {"cookies": {}}
	_ctx_mock(mock_client_cls)
	mock_client_cls.return_value.friend_list.return_value = {
		"zpData": {
			"result": [
				_make_friend_item("张HR", "阿里", 1, now_ms),
				_make_friend_item("我自己", "腾讯", 2, now_ms),
			],
		},
	}
	out_file = str(tmp_path / "chat.html")
	runner = CliRunner()
	result = runner.invoke(cli, [
		"--data-dir", str(tmp_path),
		"chat", "--export", "html", "-o", out_file,
	])
	assert result.exit_code == 0
	with open(out_file, encoding="utf-8") as f:
		content = f.read()
	assert "<!DOCTYPE html>" in content
	assert "BOSS 直聘沟通列表" in content
	assert "对方主动" in content
	assert "S1" in content  # 编号
	assert "sec_张HR" in content  # 映射表中的 security_id
	assert "阿里" in content
	assert "<table>" in content


@patch("boss_agent_cli.commands.chat.get_platform_instance")
@patch("boss_agent_cli.commands.chat.AuthManager")
def test_chat_export_html_xss_prevention(mock_auth_cls, mock_client_cls, tmp_path):
	"""HTML 导出应转义特殊字符，防止 XSS"""
	import time
	now_ms = int(time.time() * 1000)
	mock_auth_cls.return_value.check_status.return_value = {"cookies": {}}
	xss_item = _make_friend_item("<script>alert(1)</script>", "公司&名", 1, now_ms)
	xss_item["lastMsg"] = '<img onerror="alert(1)">'
	_ctx_mock(mock_client_cls)
	mock_client_cls.return_value.friend_list.return_value = {
		"zpData": {"result": [xss_item]},
	}
	out_file = str(tmp_path / "chat_xss.html")
	runner = CliRunner()
	result = runner.invoke(cli, [
		"--data-dir", str(tmp_path),
		"chat", "--export", "html", "-o", out_file,
	])
	assert result.exit_code == 0
	with open(out_file, encoding="utf-8") as f:
		content = f.read()
	# 原始 HTML 标签不能出现（已被转义为实体）
	assert "<script>" not in content
	assert '<img onerror' not in content
	# 转义后的实体应该存在
	assert "&lt;script&gt;" in content
	assert "&amp;名" in content


@patch("boss_agent_cli.commands.chat_summary.get_platform_instance")
@patch("boss_agent_cli.commands.chat_summary.AuthManager")
def test_chat_summary_supports_data_envelope(mock_auth_cls, mock_client_cls):
	mock_client = _ctx_mock(mock_client_cls)
	mock_client.friend_list.return_value = {
		"code": 200,
		"data": {"result": [_make_friend_item("张HR", "示例科技", 1, 1700000000000) | {"uid": 12345}]},
	}
	mock_client.chat_history.return_value = {
		"code": 200,
		"data": {
			"messages": [
				{"from": {"uid": 12345, "name": "张HR"}, "text": "您好", "type": 1, "time": 1700000000000},
				{"from": {"uid": 88888, "name": "我"}, "text": "收到", "type": 1, "time": 1700000001000},
			],
		},
	}
	runner = CliRunner()
	result = runner.invoke(cli, ["--json", "chat-summary", "sec_张HR"])
	assert result.exit_code == 0
	parsed = json.loads(result.output)
	assert parsed["ok"] is True
	assert parsed["data"]["security_id"] == "sec_张HR"


@patch("boss_agent_cli.commands.chat_summary.get_platform_instance")
@patch("boss_agent_cli.commands.chat_summary.AuthManager")
def test_chat_summary_finds_contact_on_second_page(mock_auth_cls, mock_client_cls):
	mock_client = _ctx_mock(mock_client_cls)
	mock_client.friend_list.side_effect = [
		{"code": 200, "data": {"result": [_make_friend_item("其他HR", "别家公司", 1, 1700000000000) | {"securityId": "sec_other", "uid": 99999}]}},
		{"code": 200, "data": {"result": [_make_friend_item("张HR", "示例科技", 1, 1700000000000) | {"uid": 12345}]}},
	]
	mock_client.chat_history.return_value = {
		"code": 200,
		"data": {
			"messages": [
				{"from": {"uid": 12345, "name": "张HR"}, "text": "您好", "type": 1, "time": 1700000000000},
				{"from": {"uid": 88888, "name": "我"}, "text": "第二页摘要", "type": 1, "time": 1700000001000},
			],
		},
	}
	runner = CliRunner()
	result = runner.invoke(cli, ["--json", "chat-summary", "sec_张HR"])
	assert result.exit_code == 0
	parsed = json.loads(result.output)
	assert parsed["ok"] is True
	assert parsed["data"]["security_id"] == "sec_张HR"
	assert mock_client.friend_list.call_args_list[0].kwargs == {"page": 1}
	assert mock_client.friend_list.call_args_list[1].kwargs == {"page": 2}


@patch("boss_agent_cli.commands.chat_summary.get_platform_instance")
@patch("boss_agent_cli.commands.chat_summary.AuthManager")
def test_chat_summary_not_found_keeps_contact_not_found(mock_auth_cls, mock_client_cls):
	mock_client = _ctx_mock(mock_client_cls)
	mock_client.friend_list.return_value = {"code": 200, "data": {"result": []}}
	runner = CliRunner()
	result = runner.invoke(cli, ["--json", "chat-summary", "sec_missing"])
	assert result.exit_code == 1
	parsed = json.loads(result.output)
	assert parsed["error"]["code"] == "CONTACT_NOT_FOUND"


@patch("boss_agent_cli.commands.chat_summary.get_platform_instance")
@patch("boss_agent_cli.commands.chat_summary.AuthManager")
def test_chat_summary_not_found_after_second_page_keeps_contact_not_found(mock_auth_cls, mock_client_cls):
	mock_client = _ctx_mock(mock_client_cls)
	mock_client.friend_list.side_effect = [
		{"code": 200, "data": {"result": [_make_friend_item("其他HR", "别家公司", 1, 1700000000000) | {"securityId": "sec_other", "uid": 99999}]}},
		{"code": 200, "data": {"result": [], "hasMore": False}},
	]
	runner = CliRunner()
	result = runner.invoke(cli, ["--json", "chat-summary", "sec_missing"])
	assert result.exit_code == 1
	parsed = json.loads(result.output)
	assert parsed["error"]["code"] == "CONTACT_NOT_FOUND"


@patch("boss_agent_cli.commands.pipeline.get_platform_instance")
@patch("boss_agent_cli.commands.pipeline.AuthManager")
def test_pipeline_supports_data_envelope(mock_auth_cls, mock_client_cls):
	mock_client = _ctx_mock(mock_client_cls)
	mock_client.friend_list.return_value = {
		"code": 200,
		"data": {
			"result": [
				{
					"name": "张HR",
					"title": "后端工程师",
					"brandName": "示例科技",
					"lastMsg": "你好",
					"lastTime": "今天 10:00",
					"lastTS": 1700000000000,
					"securityId": "sec_001",
					"encryptJobId": "job_001",
					"unreadMsgCount": 1,
					"relationType": 1,
					"friendSource": 0,
				},
			],
		},
	}
	mock_client.interview_data.return_value = {
		"code": 200,
		"data": {
			"interviewList": [
				{"jobName": "后端工程师", "brandName": "示例科技", "interviewTimeDesc": "明天 10:00"},
			],
		},
	}
	runner = CliRunner()
	result = runner.invoke(cli, ["--json", "pipeline", "--now-ts-ms", "1700000000000"])
	assert result.exit_code == 0
	parsed = json.loads(result.output)
	assert parsed["ok"] is True
	assert len(parsed["data"]) >= 1


@patch("boss_agent_cli.commands.pipeline.get_platform_instance")
@patch("boss_agent_cli.commands.pipeline.AuthManager")
def test_pipeline_reports_friend_list_error_contract(mock_auth_cls, mock_client_cls):
	mock_client = _ctx_mock(mock_client_cls)
	mock_client.friend_list.return_value = {"code": 37, "message": "stoken expired"}
	mock_client.parse_error.return_value = ("TOKEN_REFRESH_FAILED", "stoken expired")
	runner = CliRunner()
	result = runner.invoke(cli, ["--json", "pipeline"])
	assert result.exit_code == 1
	parsed = json.loads(result.output)
	assert parsed["error"]["code"] == "TOKEN_REFRESH_FAILED"
	assert parsed["error"]["message"] == "stoken expired"
	assert parsed["error"]["recoverable"] is True
	assert shlex.split(parsed["error"]["recovery_action"]) == ["boss", "--data-dir", _DEFAULT_DATA_DIR, "login"]


@patch("boss_agent_cli.commands.pipeline.get_platform_instance")
@patch("boss_agent_cli.commands.pipeline.AuthManager")
def test_pipeline_reports_interview_error_contract(mock_auth_cls, mock_client_cls):
	mock_client = _ctx_mock(mock_client_cls)
	mock_client.friend_list.return_value = {"code": 0, "zpData": {"result": []}}
	mock_client.interview_data.return_value = {"code": 9, "message": "too fast"}
	mock_client.parse_error.return_value = ("RATE_LIMITED", "too fast")
	runner = CliRunner()
	result = runner.invoke(cli, ["--json", "pipeline"])
	assert result.exit_code == 1
	parsed = json.loads(result.output)
	assert parsed["error"]["code"] == "RATE_LIMITED"
	assert parsed["error"]["message"] == "too fast"
	assert parsed["error"]["recoverable"] is True
	assert parsed["error"]["recovery_action"] == "等待后重试"


@patch("boss_agent_cli.commands.digest.get_platform_instance")
@patch("boss_agent_cli.commands.digest.AuthManager")
def test_digest_supports_data_envelope(mock_auth_cls, mock_client_cls):
	mock_client = _ctx_mock(mock_client_cls)
	mock_client.friend_list.return_value = {
		"code": 200,
		"data": {
			"result": [
				{
					"name": "张HR",
					"title": "后端工程师",
					"brandName": "示例科技",
					"lastMsg": "你好",
					"lastTime": "今天 10:00",
					"lastTS": 1700000000000,
					"securityId": "sec_001",
					"encryptJobId": "job_001",
					"unreadMsgCount": 1,
					"relationType": 1,
					"friendSource": 0,
				},
			],
		},
	}
	mock_client.interview_data.return_value = {
		"code": 200,
		"data": {"interviewList": []},
	}
	runner = CliRunner()
	result = runner.invoke(cli, ["--json", "digest", "--now-ts-ms", "1700000000000"])
	assert result.exit_code == 0
	parsed = json.loads(result.output)
	assert parsed["ok"] is True
	assert "follow_ups" in parsed["data"]


@patch("boss_agent_cli.commands.digest.get_platform_instance")
@patch("boss_agent_cli.commands.digest.AuthManager")
def test_digest_reports_friend_list_error_contract(mock_auth_cls, mock_client_cls):
	mock_client = _ctx_mock(mock_client_cls)
	mock_client.friend_list.return_value = {"code": 37, "message": "stoken expired"}
	mock_client.parse_error.return_value = ("TOKEN_REFRESH_FAILED", "stoken expired")
	runner = CliRunner()
	result = runner.invoke(cli, ["--json", "digest"])
	assert result.exit_code == 1
	parsed = json.loads(result.output)
	assert parsed["error"]["code"] == "TOKEN_REFRESH_FAILED"
	assert parsed["error"]["message"] == "stoken expired"
	assert parsed["error"]["recoverable"] is True
	assert shlex.split(parsed["error"]["recovery_action"]) == ["boss", "--data-dir", _DEFAULT_DATA_DIR, "login"]


@patch("boss_agent_cli.commands.digest.get_platform_instance")
@patch("boss_agent_cli.commands.digest.AuthManager")
def test_digest_reports_interview_error_contract(mock_auth_cls, mock_client_cls):
	mock_client = _ctx_mock(mock_client_cls)
	mock_client.friend_list.return_value = {"code": 0, "zpData": {"result": []}}
	mock_client.interview_data.return_value = {"code": 9, "message": "too fast"}
	mock_client.parse_error.return_value = ("RATE_LIMITED", "too fast")
	runner = CliRunner()
	result = runner.invoke(cli, ["--json", "digest"])
	assert result.exit_code == 1
	parsed = json.loads(result.output)
	assert parsed["error"]["code"] == "RATE_LIMITED"
	assert parsed["error"]["message"] == "too fast"
	assert parsed["error"]["recoverable"] is True
	assert parsed["error"]["recovery_action"] == "等待后重试"


@patch("boss_agent_cli.commands.search.run_search_pipeline")
@patch("boss_agent_cli.commands.search.CacheStore")
@patch("boss_agent_cli.commands.search.AuthManager")
@patch("boss_agent_cli.commands.search.get_platform_instance")
def test_search_account_risk_returns_error(mock_client_cls, mock_auth_cls, mock_cache_cls, mock_pipeline):
	"""搜索触发风控 code 36 时应返回 ACCOUNT_RISK 错误码"""
	from boss_agent_cli.api.client import AccountRiskError

	mock_cache = _ctx_mock(mock_cache_cls)
	mock_cache.get_search.return_value = None
	_ctx_mock(mock_client_cls)
	mock_pipeline.side_effect = AccountRiskError(
		"BOSS 直聘风控拦截 (code 36): 您的账户存在异常行为。当前浏览器模式: headless patchright。"
		"建议：停止自动化访问并回到 BOSS 直聘官方页面手动处理。",
		is_cdp=False,
	)
	runner = CliRunner()
	result = runner.invoke(cli, ["search", "golang"])
	assert result.exit_code == 1
	parsed = json.loads(result.output)
	assert parsed["ok"] is False
	assert parsed["error"]["code"] == "ACCOUNT_RISK"
	assert "风控拦截" in parsed["error"]["message"]
	assert parsed["error"]["recoverable"] is False
	assert "停止自动化访问" in parsed["error"]["recovery_action"]
	assert parsed["hints"]["next_actions"]


@patch("boss_agent_cli.commands.search.run_search_pipeline")
@patch("boss_agent_cli.commands.search.CacheStore")
@patch("boss_agent_cli.commands.search.AuthManager")
@patch("boss_agent_cli.commands.search.get_platform_instance")
def test_search_reports_pipeline_platform_error(mock_client_cls, mock_auth_cls, mock_cache_cls, mock_pipeline):
	mock_cache = _ctx_mock(mock_cache_cls)
	mock_cache.get_search.return_value = None
	_ctx_mock(mock_client_cls)
	mock_pipeline.side_effect = SearchPipelinePlatformError("UPSTREAM_ERROR", "service unavailable")

	runner = CliRunner()
	result = runner.invoke(cli, ["search", "golang"])
	assert result.exit_code == 1
	parsed = json.loads(result.output)
	assert parsed["ok"] is False
	assert parsed["error"]["code"] == "UPSTREAM_ERROR"
	assert parsed["error"]["message"] == "service unavailable"


@patch("boss_agent_cli.commands.search.run_search_pipeline")
@patch("boss_agent_cli.commands.search.CacheStore")
@patch("boss_agent_cli.commands.search.AuthManager")
@patch("boss_agent_cli.commands.search.get_platform_instance")
def test_search_pipeline_risk_uses_stop_contract(mock_client_cls, mock_auth_cls, mock_cache_cls, mock_pipeline):
	"""响应字典形态的风控码被包成 SearchPipelinePlatformError 时也要停止。"""
	mock_cache = _ctx_mock(mock_cache_cls)
	mock_cache.get_search.return_value = None
	_ctx_mock(mock_client_cls)
	mock_pipeline.side_effect = SearchPipelinePlatformError("ACCOUNT_RISK", "fixture-platform-response-token")

	runner = CliRunner()
	result = runner.invoke(cli, ["search", "golang"])
	assert result.exit_code == 1
	parsed = json.loads(result.output)
	assert parsed["error"]["code"] == "ACCOUNT_RISK"
	assert parsed["error"]["message"] == risk_error_message("ACCOUNT_RISK")
	assert "fixture-platform-response-token" not in parsed["error"]["message"]
	assert parsed["error"]["recoverable"] is False
	assert "停止自动化访问" in parsed["error"]["recovery_action"]
	assert parsed["hints"]["next_actions"]


@patch("boss_agent_cli.commands.search.run_search_pipeline")
@patch("boss_agent_cli.commands.search.CacheStore")
@patch("boss_agent_cli.commands.search.AuthManager")
@patch("boss_agent_cli.commands.search.get_platform_instance")
def test_search_pipeline_auth_expired_is_recoverable(mock_client_cls, mock_auth_cls, mock_cache_cls, mock_pipeline):
	"""登录过期是可恢复错误，不能硬编码成不可恢复。"""
	mock_cache = _ctx_mock(mock_cache_cls)
	mock_cache.get_search.return_value = None
	_ctx_mock(mock_client_cls)
	mock_pipeline.side_effect = SearchPipelinePlatformError("AUTH_EXPIRED", "expired")

	runner = CliRunner()
	result = runner.invoke(cli, ["search", "golang"])
	assert result.exit_code == 1
	parsed = json.loads(result.output)
	assert parsed["error"]["code"] == "AUTH_EXPIRED"
	assert parsed["error"]["recoverable"] is True
	assert shlex.split(parsed["error"]["recovery_action"]) == ["boss", "--data-dir", _DEFAULT_DATA_DIR, "login"]


@patch("boss_agent_cli.commands.search.CacheStore")
@patch("boss_agent_cli.commands.search.AuthManager")
@patch("boss_agent_cli.commands.search.get_platform_instance")
def test_search_reports_welfare_not_supported(mock_client_cls, mock_auth_cls, mock_cache_cls):
	mock_cache = _ctx_mock(mock_cache_cls)
	mock_cache.get_search.return_value = None
	mock_cache.reserve_crawl_budget.return_value = 0.0
	mock_client = _ctx_mock(mock_client_cls)
	mock_client.search_jobs.return_value = {
		"code": 0,
		"zpData": {
			"hasMore": False,
			"jobList": [
				{
					"encryptJobId": "j1",
					"jobName": "Go 开发",
					"brandName": "TestCo",
					"salaryDesc": "20K",
					"cityName": "广州",
					"areaDistrict": "天河区",
					"jobExperience": "3-5年",
					"jobDegree": "本科",
					"skills": ["Golang"],
					"welfareList": [],
					"brandIndustry": "互联网",
					"brandScaleName": "100-499人",
					"brandStageName": "A轮",
					"bossName": "李",
					"bossTitle": "HR",
					"bossOnline": True,
					"securityId": "sec_001",
				},
			],
		},
	}
	mock_client.job_card.side_effect = NotImplementedError("unsupported")

	runner = CliRunner()
	result = runner.invoke(cli, ["search", "golang", "--welfare", "双休"])
	assert result.exit_code == 1
	parsed = json.loads(result.output)
	assert parsed["ok"] is False
	assert parsed["error"]["code"] == "NOT_SUPPORTED"

@patch("boss_agent_cli.commands.detail.CacheStore")
@patch("boss_agent_cli.commands.detail.AuthManager")
@patch("boss_agent_cli.commands.detail.get_platform_instance")
def test_detail_json_hints_expose_available_candidate_actions(mock_client_cls, mock_auth_cls, mock_cache_cls):
	mock_cache = _ctx_mock(mock_cache_cls)
	mock_cache.is_greeted.return_value = False
	mock_client = _ctx_mock(mock_client_cls)
	mock_client.job_detail.return_value = {
		"zpData": {
			"jobInfo": {
				"jobName": "Go 开发",
				"salaryDesc": "20K",
				"cityName": "广州",
				"experienceName": "3-5年",
				"degreeName": "本科",
				"address": "天河",
			},
			"bossInfo": {"name": "王经理", "title": "HRBP"},
			"brandComInfo": {"brandName": "TestCo"},
		},
	}

	runner = CliRunner()
	result = runner.invoke(cli, ["detail", "sec_001", "--job-id", "j1"])

	assert result.exit_code == 0
	parsed = json.loads(result.output)
	assert parsed["ok"] is True
	actions = parsed["hints"]["next_actions"]
	assert f"boss --data-dir {_DEFAULT_DATA_DIR} apply <security_id> <job_id>" in actions
	assert f"boss --data-dir {_DEFAULT_DATA_DIR} greet <security_id> <job_id>" in actions


@patch("boss_agent_cli.commands.show.CacheStore")
@patch("boss_agent_cli.commands.show.AuthManager")
@patch("boss_agent_cli.commands.show.get_platform_instance")
@patch("boss_agent_cli.commands.show.get_index_entry")
def test_show_json_hints_expose_available_candidate_actions(
	mock_get_entry, mock_client_cls, mock_auth_cls, mock_cache_cls,
):
	mock_get_entry.return_value = (
		{"exists": True, "source": "search:Go", "page": None, "count": 1, "saved_at": 1700000000.0},
		{"security_id": "sec_001"},
	)
	mock_cache = _ctx_mock(mock_cache_cls)
	mock_cache.is_greeted.return_value = False
	mock_client = _ctx_mock(mock_client_cls)
	mock_client.job_card.return_value = {
		"zpData": {
			"jobCard": {
				"encryptJobId": "j1",
				"jobName": "Go 开发",
				"brandName": "TestCo",
				"salaryDesc": "20K",
				"cityName": "广州",
				"experienceName": "3-5年",
				"degreeName": "本科",
				"address": "天河",
				"bossName": "王经理",
				"bossTitle": "HRBP",
			},
		},
	}

	runner = CliRunner()
	result = runner.invoke(cli, ["show", "1"])

	assert result.exit_code == 0
	parsed = json.loads(result.output)
	assert parsed["ok"] is True
	actions = parsed["hints"]["next_actions"]
	assert f"boss --data-dir {_DEFAULT_DATA_DIR} apply <security_id> <job_id>" in actions
	assert f"boss --data-dir {_DEFAULT_DATA_DIR} greet <security_id> <job_id>" in actions


@patch("boss_agent_cli.commands.show.CacheStore")
@patch("boss_agent_cli.commands.show.AuthManager")
@patch("boss_agent_cli.commands.show.get_platform_instance")
def test_show_json_data_binds_number_to_its_search_snapshot(mock_client_cls, mock_auth_cls, mock_cache_cls, tmp_path):
	"""编号只对某一次 search / recommend 的快照有效，show 必须同时返回快照身份。"""
	save_index(
		tmp_path,
		[
			{"security_id": "sec_001", "job_id": "j1", "title": "Go 开发"},
			{"security_id": "sec_002", "job_id": "j2", "title": "Python 后端"},
		],
		source="search:Golang",
		page=2,
	)
	mock_cache = _ctx_mock(mock_cache_cls)
	mock_cache.is_greeted.return_value = False
	mock_client = _ctx_mock(mock_client_cls)
	mock_client.job_card.return_value = {
		"zpData": {"jobCard": {"encryptJobId": "j2", "jobName": "Python 后端", "brandName": "TestCo"}},
	}

	result = CliRunner().invoke(cli, ["--data-dir", str(tmp_path), "show", "2"])

	assert result.exit_code == 0
	parsed = json.loads(result.output)
	assert parsed["data"]["index"] == 2
	snapshot = parsed["data"]["index_snapshot"]
	assert snapshot["source"] == "search:Golang"
	assert snapshot["page"] == 2
	assert snapshot["count"] == 2
	assert snapshot["saved_at"] > 0


@patch("boss_agent_cli.commands.stats._collect_stats")
def test_stats_json_hints_expose_available_application_action(mock_collect_stats):
	mock_collect_stats.return_value = {
		"window_days": 30,
		"funnel": {"greeted": 1, "applied": 0, "shortlist": 0},
		"window": {"greeted": 1, "applied": 0, "shortlist": 0, "watch_hits": 0},
		"conversion": {"apply_rate": 0, "shortlist_rate": 0, "apply_rate_window": 0},
	}

	runner = CliRunner()
	result = runner.invoke(cli, ["stats"])

	assert result.exit_code == 0
	parsed = json.loads(result.output)
	assert parsed["ok"] is True
	actions = parsed["hints"]["next_actions"]
	assert f"boss --data-dir {_DEFAULT_DATA_DIR} apply <security_id> <job_id>" in actions


def test_corrupt_cache_database_returns_envelope_not_traceback(tmp_path):
	"""库文件被写坏时，异常发生在命令自己的 try 之外，启动期兜底也要给信封。"""
	db = tmp_path / "cache" / "boss_agent.db"
	db.parent.mkdir(parents=True)
	db.write_bytes(b"not a sqlite database")
	result = CliRunner().invoke(cli, ["--data-dir", str(tmp_path), "--json", "preset", "list"])
	assert result.exit_code == 1, result.output
	payload = json.loads(result.output)
	assert payload["ok"] is False
	assert payload["command"] == "preset.list"
	assert payload["error"]["code"] == "CACHE_DATABASE_INVALID"
	assert payload["error"]["recoverable"] is True
	assert str(db) in payload["error"]["message"]
	assert str(db) in payload["hints"]["operator_actions"][0]
	assert "备份" in payload["error"]["recovery_action"]


@patch("boss_agent_cli.commands.mark.get_platform_instance")
@patch("boss_agent_cli.commands.mark.AuthManager")
def test_mark_rejects_blank_identifier(mock_auth_cls, mock_client_cls):
	"""mark 与其他联系人命令共用解析：空标识在拉取沟通列表之前就被拒绝。"""
	mock_client = _ctx_mock(mock_client_cls)
	runner = CliRunner()
	result = runner.invoke(cli, ["mark", "", "--label", "沟通中"])
	assert result.exit_code == 1
	parsed = json.loads(result.output)
	assert parsed["error"]["code"] == "INVALID_PARAM"
	assert parsed["hints"]["next_actions"] == [f"boss --data-dir {_DEFAULT_DATA_DIR} chat"]
	assert f"boss --data-dir {_DEFAULT_DATA_DIR} chat" in parsed["error"]["recovery_action"]
	mock_client.friend_list.assert_not_called()


@patch("boss_agent_cli.commands.mark.get_platform_instance")
@patch("boss_agent_cli.commands.mark.AuthManager")
@patch("boss_agent_cli.commands.mark.resolve_friend_or_emit")
@patch("boss_agent_cli.commands.mark.current_friend_uid_or_emit")
def test_mark_normalizes_drifted_friend_source_to_zero(
	mock_uid, mock_resolve, mock_auth_cls, mock_platform_cls, tmp_path
):
	"""friendSource 漂移成对象 / 字符串时按 0 处理，不把坏值原样发给标签写接口
	（与向导侧 Issue #1314 同口径，Issue #1439）。"""
	platform = _ctx_mock(mock_platform_cls)
	platform.friend_label.return_value = {"code": 0, "zpData": {}}
	mock_resolve.return_value = {"uid": "u1", "name": "候选人", "securityId": "s1", "friendSource": {"bad": 1}}
	mock_uid.return_value = "u1"

	runner = CliRunner()
	result = runner.invoke(
		cli, ["--json", "--data-dir", str(tmp_path), "mark", "u1", "--label", "沟通中"]
	)

	assert result.exit_code == 0, result.output
	platform.friend_label.assert_called_once_with("u1", 2, 0, remove=False)
