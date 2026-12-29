"""MCP 只接受结构和退出状态一致的 CLI 信封。"""

import asyncio
import json
from types import SimpleNamespace

import pytest

from boss_agent_cli import mcp_server
from mcp.types import CallToolRequestParams


def _success_wire(**overrides):
	return json.dumps({
		"ok": True, "schema_version": "2.0", "command": "wizard.resume", "data": {"state": "complete"},
		"pagination": None, "error": None, "hints": None, **overrides,
	})


@pytest.mark.parametrize(("stdout", "returncode"), [
	("{}", 0),
	(_success_wire(ok=0), 0),
	(_success_wire(ok=False), 1),
	(_success_wire(), 1),
	(_success_wire(extra=None), 0),
	(_success_wire(ok=False, error={"code": "INVALID_PARAM"}), 1),
])
@pytest.mark.parametrize("may_write", [False, True])
def test_invalid_cli_envelope_retains_write_uncertainty(stdout, returncode, may_write):
	result = mcp_server._parse_cli_output(
		("wizard",), stdout, "", returncode=returncode, may_write=may_write,
	)
	assert result["ok"] is False
	assert result["error"]["code"] == "CLI_ERROR"
	details = result["error"]["details"]
	assert details["outcome_unknown"] is may_write
	assert details["replay_safe"] is (not may_write)


@pytest.mark.parametrize("exit_code", [0, 1])
def test_async_host_checks_exit_code(exit_code, monkeypatch):
	async def communicate():
		return _success_wire().encode(), b""

	async def spawn(*args, **kwargs):
		return SimpleNamespace(communicate=communicate, returncode=exit_code)

	monkeypatch.setattr(mcp_server.asyncio, "create_subprocess_exec", spawn)
	result = asyncio.run(mcp_server._run_boss_async("wizard", "--resume", "wrn_demo"))
	assert result["ok"] is (exit_code == 0)
	if exit_code:
		assert result["error"]["code"] == "CLI_ERROR"
		assert result["error"]["details"]["replay_safe"] is False


def test_sync_host_checks_exit_code(monkeypatch):
	def run(*args, **kwargs):
		return SimpleNamespace(stdout=_success_wire(), stderr="", returncode=1)

	monkeypatch.setattr(mcp_server.subprocess, "run", run)
	assert mcp_server._run_boss("wizard")["error"]["code"] == "CLI_ERROR"


def test_valid_error_envelope_retains_recovery_fields():
	error = {"code": "INVALID_PARAM", "message": "参数无效", "recoverable": False, "recovery_action": "修正参数"}
	wire = _success_wire(ok=False, error=error)
	assert mcp_server._parse_cli_output(("wizard", "--resume", "synthetic"), wire, "", returncode=1) == json.loads(wire)


@pytest.mark.parametrize("wire", [
	'{"ok":true,"ok":false}',
	'{"ok":false,"schema_version":"2.0","command":"wizard.resume","data":null,"pagination":null,"error":{"code":"ACTION_UNCONFIRMED","code":"NETWORK_ERROR","message":"结果未确认","recoverable":false,"recovery_action":"不要自动重试","details":{"replay_safe":false,"replay_safe":true,"outcome_unknown":true,"outcome_unknown":false}},"hints":null}',
])
@pytest.mark.parametrize("may_write", [False, True])
def test_duplicate_json_keys_are_rejected_with_write_uncertainty(wire, may_write):
	result = mcp_server._parse_cli_output(
		("wizard",), wire, "", returncode=1 if may_write else 0, may_write=may_write,
	)
	assert result["ok"] is False
	assert result["error"]["code"] == "CLI_ERROR"
	details = result["error"]["details"]
	assert details["outcome_unknown"] is may_write
	assert details["replay_safe"] is (not may_write)


@pytest.mark.parametrize("pagination", [[], "bad", 1])
def test_malformed_pagination_degrades_to_cli_error(pagination):
	wire = _success_wire(pagination=pagination)
	result = mcp_server._parse_cli_output(("wizard",), wire, "", returncode=0, may_write=False)
	assert result["ok"] is False
	assert result["error"]["code"] == "CLI_ERROR"
	assert result["error"]["details"]["replay_safe"] is True


def test_error_unknown_field_degrades_to_cli_error():
	error = {
		"code": "INVALID_PARAM",
		"message": "参数无效",
		"recoverable": False,
		"recovery_action": "修正参数",
		"secret": "leak",
	}
	wire = _success_wire(ok=False, error=error)
	result = mcp_server._parse_cli_output(("wizard", "--resume", "synthetic"), wire, "", returncode=1)
	assert result["ok"] is False
	assert result["error"]["code"] == "CLI_ERROR"
	assert "secret" not in result["error"]


@pytest.mark.parametrize("code", [
	"ACTION_UNCONFIRMED",
	"RESUME_ACCEPT_RESULT_UNKNOWN",
	"GREET_RESULT_UNKNOWN",
	"LOCATION_RESULT_UNKNOWN",
	"UNKNOWN",
	"LOCAL_STATE_WRITE_FAILED",
])
@pytest.mark.parametrize("replay_safe", [None, True, "false", 0, 1, [], {}])
def test_non_replay_safe_registered_error_requires_strict_false(code, replay_safe):
	details = {} if replay_safe is None else {"replay_safe": replay_safe}
	error = {
		"code": code,
		"message": "结果未确认",
		"recoverable": False,
		"recovery_action": "不要自动重试",
		"details": details,
	}
	wire = _success_wire(ok=False, error=error)
	result = mcp_server._parse_cli_output(("wizard", "--resume", "synthetic"), wire, "", returncode=1)
	assert result["error"]["code"] == "CLI_ERROR"
	assert result["error"]["details"]["replay_safe"] is False


@pytest.mark.parametrize("code", [
	"ACTION_UNCONFIRMED",
	"RESUME_ACCEPT_RESULT_UNKNOWN",
	"GREET_RESULT_UNKNOWN",
	"LOCATION_RESULT_UNKNOWN",
	"UNKNOWN",
	"LOCAL_STATE_WRITE_FAILED",
])
def test_non_replay_safe_registered_error_accepts_proven_unsent_override(code):
	error = {
		"code": code,
		"message": "结果未确认",
		"recoverable": False,
		"recovery_action": "不要自动重试",
		"details": {
			"replay_safe": True,
			"request_sent": False,
			"outcome_unknown": False,
		},
	}
	wire = _success_wire(ok=False, error=error)
	assert mcp_server._parse_cli_output(("wizard", "--resume", "synthetic"), wire, "", returncode=1) == json.loads(wire)


@pytest.mark.parametrize(
	"details",
	[
		{"replay_safe": True, "outcome_unknown": False},
		{"replay_safe": True, "request_sent": False},
		{"replay_safe": True, "request_sent": True, "outcome_unknown": False},
		{"replay_safe": True, "request_sent": False, "outcome_unknown": True},
		{"replay_safe": True, "request_sent": 0, "outcome_unknown": False},
		{"replay_safe": True, "request_sent": False, "outcome_unknown": "false"},
	],
)
def test_non_replay_safe_registered_error_rejects_unproven_safe_override(details):
	error = {
		"code": "ACTION_UNCONFIRMED",
		"message": "结果未确认",
		"recoverable": False,
		"recovery_action": "不要自动重试",
		"details": details,
	}
	wire = _success_wire(ok=False, error=error)
	result = mcp_server._parse_cli_output(("wizard", "--resume", "synthetic"), wire, "", returncode=1)
	assert result["error"]["code"] == "CLI_ERROR"


@pytest.mark.parametrize("success_key", ["sent", "applied", "greeted"])
def test_local_state_write_failed_rejects_success_evidence_with_safe_override(success_key):
	error = {
		"code": "LOCAL_STATE_WRITE_FAILED",
		"message": "本地状态写入失败",
		"recoverable": False,
		"recovery_action": "核对平台实际状态",
		"details": {
			"replay_safe": True,
			"request_sent": False,
			"outcome_unknown": False,
			success_key: True,
		},
	}
	wire = _success_wire(ok=False, error=error)
	result = mcp_server._parse_cli_output(("wizard", "--resume", "synthetic"), wire, "", returncode=1)
	assert result["error"]["code"] == "CLI_ERROR"


@pytest.mark.parametrize("code", [
	"ACTION_UNCONFIRMED",
	"RESUME_ACCEPT_RESULT_UNKNOWN",
	"GREET_RESULT_UNKNOWN",
	"LOCATION_RESULT_UNKNOWN",
	"UNKNOWN",
	"LOCAL_STATE_WRITE_FAILED",
])
def test_non_replay_safe_registered_error_accepts_strict_false(code):
	error = {
		"code": code,
		"message": "结果未确认",
		"recoverable": False,
		"recovery_action": "不要自动重试",
		"details": {"replay_safe": False},
	}
	wire = _success_wire(ok=False, error=error)
	assert mcp_server._parse_cli_output(("wizard", "--resume", "synthetic"), wire, "", returncode=1) == json.loads(wire)


@pytest.mark.parametrize("code", [
	"ACTION_UNCONFIRMED",
	"RESUME_ACCEPT_RESULT_UNKNOWN",
	"GREET_RESULT_UNKNOWN",
	"LOCATION_RESULT_UNKNOWN",
	"UNKNOWN",
	"LOCAL_STATE_WRITE_FAILED",
])
def test_non_replay_safe_registered_error_rejects_recoverable_true(code):
	error = {
		"code": code,
		"message": "结果未确认",
		"recoverable": True,
		"recovery_action": "重试",
		"details": {
			"replay_safe": True,
			"request_sent": False,
			"outcome_unknown": False,
		},
	}
	wire = _success_wire(ok=False, error=error)
	result = mcp_server._parse_cli_output(("wizard", "--resume", "synthetic"), wire, "", returncode=1)
	assert result["error"]["code"] == "CLI_ERROR"
	assert result["error"]["details"]["replay_safe"] is False


@pytest.mark.parametrize("code", [
	"ACTION_UNCONFIRMED",
	"RESUME_ACCEPT_RESULT_UNKNOWN",
	"GREET_RESULT_UNKNOWN",
	"LOCATION_RESULT_UNKNOWN",
	"UNKNOWN",
	"LOCAL_STATE_WRITE_FAILED",
])
def test_non_replay_safe_registered_error_requires_details_object(code):
	error = {
		"code": code,
		"message": "结果未确认",
		"recoverable": False,
		"recovery_action": "不要自动重试",
	}
	wire = _success_wire(ok=False, error=error)
	result = mcp_server._parse_cli_output(("wizard", "--resume", "synthetic"), wire, "", returncode=1)
	assert result["error"]["code"] == "CLI_ERROR"
	assert result["error"]["details"]["replay_safe"] is False


@pytest.mark.parametrize(("code", "outcome_unknown", "expected_recoverable"), [
	("INVALID_PARAM", False, False),
	("NETWORK_ERROR", False, True),
	("NETWORK_ERROR", True, False),
	("ACTION_UNCONFIRMED", False, False),
	("CLI_ERROR", False, False),
	("CUSTOM", False, False),
])
def test_cli_failure_recoverable_uses_error_code_registry(code, outcome_unknown, expected_recoverable):
	error = mcp_server._cli_failure(
		("wizard",), code, "失败", outcome_unknown=outcome_unknown,
	)
	assert error["error"]["recoverable"] is expected_recoverable


@pytest.mark.parametrize(
	"error",
	[
		{"code": "CLI_ERROR", "recoverable": False, "recovery_action": "修正"},
		{"code": "CLI_ERROR", "message": 1, "recoverable": False, "recovery_action": "修正"},
		{"code": "CLI_ERROR", "message": "失败", "recoverable": False},
		{"code": "CLI_ERROR", "message": "失败", "recoverable": False, "recovery_action": []},
		{"code": "CLI_ERROR", "message": "失败", "recoverable": False, "recovery_action": " "},
		{"code": "CLI_ERROR", "message": "失败", "recoverable": False, "recovery_action": None},
		{"code": "CLI_ERROR", "message": "失败", "recoverable": False, "recovery_action": "修正", "details": []},
	],
)
@pytest.mark.parametrize("may_write", [False, True])
def test_malformed_error_fields_degrade_to_cli_error(error, may_write):
	wire = _success_wire(ok=False, error=error)
	result = mcp_server._parse_cli_output(
		("hr", "reply", "friend-1", "hello"),
		wire,
		"",
		returncode=1,
		may_write=may_write,
	)
	assert result["ok"] is False
	assert result["error"]["code"] == "CLI_ERROR"
	assert result["error"]["details"]["outcome_unknown"] is may_write
	assert result["error"]["details"]["replay_safe"] is (not may_write)


def test_unknown_error_code_degrades_to_cli_error():
	error = {"code": "CUSTOM", "message": "失败", "recoverable": False, "recovery_action": None}
	wire = _success_wire(ok=False, error=error)
	result = mcp_server._parse_cli_output(("wizard", "--resume", "synthetic"), wire, "", returncode=1)
	assert result["error"]["code"] == "CLI_ERROR"


@pytest.mark.parametrize(
	("code", "recoverable", "recovery_action"),
	[("NETWORK_ERROR", False, "上下文决定不重试"), ("INVALID_PARAM", True, "具体修正参数")],
)
def test_registered_error_metadata_allows_context_recoverability_override(code, recoverable, recovery_action):
	error = {
		"code": code,
		"message": "失败",
		"recoverable": recoverable,
		"recovery_action": recovery_action,
	}
	wire = _success_wire(ok=False, error=error)
	result = mcp_server._parse_cli_output(("wizard", "--resume", "synthetic"), wire, "", returncode=1)
	assert result == json.loads(wire)


def test_registered_network_error_allows_dynamic_recovery_action():
	error = {"code": "NETWORK_ERROR", "message": "失败", "recoverable": True, "recovery_action": "重试当前 run_id"}
	wire = _success_wire(ok=False, error=error)
	assert mcp_server._parse_cli_output(("wizard", "--resume", "synthetic"), wire, "", returncode=1) == json.loads(wire)


@pytest.mark.parametrize("outcome_unknown", [None, "true", 1])
def test_invalid_outcome_unknown_metadata_degrades_to_cli_error(outcome_unknown):
	error = {
		"code": "NETWORK_ERROR",
		"message": "失败",
		"recoverable": True,
		"recovery_action": "重试",
		"details": {"outcome_unknown": outcome_unknown},
	}
	wire = _success_wire(ok=False, error=error)
	result = mcp_server._parse_cli_output(("wizard", "--resume", "synthetic"), wire, "", returncode=1)
	assert result["error"]["code"] == "CLI_ERROR"


@pytest.mark.parametrize(("value", "problem"), [("bad\0path", "NUL"), ("bad\ud800path", "代理项")])
@pytest.mark.parametrize("source", ["executable", "global_option"])
def test_invalid_host_arguments_do_not_spawn_cli(value, problem, source, monkeypatch):
	async def unexpected_spawn(*args, **kwargs):
		pytest.fail("无效的宿主参数不应启动子进程")

	monkeypatch.setattr(mcp_server.asyncio, "create_subprocess_exec", unexpected_spawn)
	if source == "executable":
		monkeypatch.setattr(mcp_server, "_BOSS_BIN", value)
	else:
		monkeypatch.setattr(mcp_server, "_BOSS_GLOBAL_ARGS", ["--data-dir", value])
	result = asyncio.run(mcp_server.call_tool(None, CallToolRequestParams(name="boss_schema")))
	assert result.is_error is True
	error = json.loads(result.content[0].text)["error"]
	assert error["code"] == "INVALID_PARAM"
	assert error["details"]["outcome_unknown"] is False
	assert problem in error["message"]
	assert "子进程未启动" in error["recovery_action"]
