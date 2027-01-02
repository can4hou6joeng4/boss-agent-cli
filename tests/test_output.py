import ast
import errno
import json
from pathlib import Path

import pytest
from click.testing import CliRunner

from boss_agent_cli.main import cli
from boss_agent_cli.cli_operation import identity_for_name
from boss_agent_cli.output import (
	envelope_success,
	envelope_error,
	emit_error,
	emit_success,
	is_local_io_error,
	json_safe_value,
	Logger,
	_MAX_REDACTION_DEPTH,
	redact_sensitive,
	redact_sensitive_text,
)
from boss_agent_cli.schema.error_codes import ERROR_CODES


def _reject_json_constant(value: str) -> None:
	"""严格 JSON 解析器：遇到 NaN / Infinity / -Infinity 直接失败。"""
	raise ValueError(f"非严格 JSON 常量: {value}")


def _strict_json_loads(text: str):
	return json.loads(text, parse_constant=_reject_json_constant)


def test_envelope_success_minimal():
	result = envelope_success("status", {"logged_in": True}, identity=identity_for_name('status'))
	parsed = json.loads(result)
	assert parsed["ok"] is True
	assert parsed["schema_version"] == "2.0"
	assert parsed["command"] == "status"
	assert parsed["data"] == {"logged_in": True}
	assert parsed["pagination"] is None
	assert parsed["error"] is None
	assert parsed["hints"] is None


def test_envelope_success_with_pagination():
	result = envelope_success(
		"search",
		{
			"jobs": [],
			"auth": {
				"token": "secret-token",
				"api_key_set": False,
				"cookies": {"wt2": "secret-cookie"},
				"security_id": "sec_001",
			},
		},
		pagination={"page": 1, "total_pages": 5, "total_count": 50, "has_next": True},
		hints={"next_actions": ["boss search q --page 2"]},
	 identity=identity_for_name('search'))
	parsed = json.loads(result)
	assert parsed["ok"] is True
	assert parsed["pagination"]["has_next"] is True
	assert parsed["hints"]["next_actions"][0] == "boss search q --page 2"
	assert parsed["data"]["auth"]["token"] == "[REDACTED]"
	assert parsed["data"]["auth"]["api_key_set"] is False
	assert parsed["data"]["auth"]["cookies"] == "[REDACTED]"
	# security_id is a CLI routing identifier and must remain available in stdout envelopes.
	assert parsed["data"]["auth"]["security_id"] == "sec_001"


def test_redaction_preserves_public_error_code_metadata():
	result = envelope_success(
		"schema",
		{
			"error_codes": {
				"TOKEN_REFRESH_FAILED": {
					"message": "Token 刷新失败",
					"recoverable": True,
					"recovery_action": "boss login",
				},
			},
			"real_token": "secret-token",
		},
	 identity=identity_for_name('schema'))
	parsed = json.loads(result)
	assert parsed["data"]["error_codes"]["TOKEN_REFRESH_FAILED"]["message"] == "Token 刷新失败"
	assert parsed["data"]["error_codes"]["TOKEN_REFRESH_FAILED"]["recovery_action"] == "boss login"
	assert parsed["data"]["real_token"] == "[REDACTED]"


def test_redaction_preserves_public_private_fields_metadata():
	result = envelope_success(
		"export",
		{
			"private_fields": "omitted",
			"private_token": "secret-token",
		},
	 identity=identity_for_name('export'))
	parsed = json.loads(result)
	assert parsed["data"]["private_fields"] == "omitted"
	assert parsed["data"]["private_token"] == "[REDACTED]"


def test_schema_parameters_preserve_metadata_and_redact_payload_values():
	from boss_agent_cli.schema.formats import schema_parameter_paths

	data = {
		"format": "mcp-tools",
		"tools": [{
			"name": "boss_schema_fixture",
			"inputSchema": {
				"type": "object",
				"properties": {
					"include_private": {"type": "boolean", "description": "保留字段", "default": False},
					"access_token": {
						"type": "string", "description": "参数说明 cookie=test-cookie",
						"default": "test-default-token", "examples": ["test-example-token"],
					},
					"inputs": {
						"type": "object",
						"properties": {"session_id": {"type": "string", "description": "会话参数", "default": "test-session"}},
						"default": {"private_token": "test-nested-default", "type": "object"},
						"examples": [{"credentials": {"type": "object", "properties": {"token": "test-nested-example"}}}],
					},
					"cookies": {"type": "array", "items": {"type": "string", "default": "test-array-cookie", "examples": ["test-array-example"]}},
				},
			},
		}],
		"business": {"private_token": {"type": "object", "properties": {"token": "test-business-token"}}},
	}
	paths = schema_parameter_paths(data)
	assert ("tools", 0, "inputSchema", "properties", "inputs", "default", "private_token") not in paths
	parsed = json.loads(envelope_success("schema", data, schema_parameter_paths=paths, identity=identity_for_name('schema')))
	properties = parsed["data"]["tools"][0]["inputSchema"]["properties"]
	assert properties["include_private"] == data["tools"][0]["inputSchema"]["properties"]["include_private"]
	assert properties["access_token"]["type"] == "string"
	assert properties["access_token"]["description"] == "参数说明 cookie=[REDACTED]"
	assert properties["access_token"]["default"] == "[REDACTED]"
	assert properties["access_token"]["examples"] == "[REDACTED]"
	assert properties["inputs"]["properties"]["session_id"]["default"] == "[REDACTED]"
	assert properties["inputs"]["default"]["private_token"] == "[REDACTED]"
	assert properties["inputs"]["examples"][0]["credentials"] == "[REDACTED]"
	assert properties["cookies"]["items"]["type"] == "string"
	assert properties["cookies"]["items"]["default"] == "[REDACTED]"
	assert properties["cookies"]["items"]["examples"] == "[REDACTED]"
	assert parsed["data"]["business"]["private_token"] == "[REDACTED]"
	assert "test-default-token" not in json.dumps(parsed)
	assert "test-business-token" not in json.dumps(parsed)
	# 深拷贝脱敏不能改写源目录，否则下一次导出或 MCP 服务会跟着变化。
	assert data["tools"][0]["inputSchema"]["properties"]["access_token"]["default"] == "test-default-token"


def test_schema_parameter_paths_are_ignored_for_business_commands():
	data = {"private_token": {"type": "object", "description": "业务字典"}}
	parsed = json.loads(envelope_success("search", data, schema_parameter_paths={("private_token",): "private_token"}, identity=identity_for_name('search')))
	assert parsed["data"]["private_token"] == "[REDACTED]"


def test_schema_shape_alone_cannot_bypass_redaction():
	data = {"private_token": {"type": "object", "properties": {"token": "test-token"}}}
	parsed = json.loads(envelope_success("schema", data, identity=identity_for_name('schema')))
	assert parsed["data"]["private_token"] == "[REDACTED]"


def test_native_schema_parameter_metadata_remains_visible_with_private_defaults_redacted():
	from boss_agent_cli.schema.formats import schema_parameter_paths

	data = {
		"commands": {"fixture": {
			"args": [{"name": "session_id", "description": "会话参数", "default": "test-session"}],
			"options": {"group": {"--include-private": {"type": "bool", "default": False, "description": "保留字段"},
				"--api-key": {"type": "string", "default": "test-api-key", "description": "参数说明"}}},
		}},
		"global_options": {},
		"credentials": {"type": "object", "properties": {"token": "test-business"}},
	}
	parsed = json.loads(envelope_success("schema", data, schema_parameter_paths=schema_parameter_paths(data), identity=identity_for_name('schema')))
	command = parsed["data"]["commands"]["fixture"]
	assert command["options"]["group"]["--include-private"]["default"] is False
	assert command["options"]["group"]["--api-key"]["type"] == "string"
	assert command["options"]["group"]["--api-key"]["default"] == "[REDACTED]"
	assert command["args"][0]["default"] == "[REDACTED]"
	assert parsed["data"]["credentials"] == "[REDACTED]"


def test_envelope_error():
	result = envelope_error(
		"search",
		code="AUTH_EXPIRED",
		message="登录态已过期 token=secret-token",
		recoverable=True,
		recovery_action="boss login",
		hints={"cookie": "secret-cookie"},
	)
	parsed = json.loads(result)
	assert parsed["ok"] is False
	assert parsed["data"] is None
	assert parsed["error"]["code"] == "AUTH_EXPIRED"
	assert parsed["error"]["message"] == "登录态已过期 token=[REDACTED]"
	assert parsed["error"]["recoverable"] is True
	assert parsed["error"]["recovery_action"] == "boss login"
	assert parsed["hints"]["cookie"] == "[REDACTED]"


def test_envelope_error_fills_contract_from_registry():
	"""只传 code / message 时按错误码登记表补齐元数据。"""
	from boss_agent_cli.schema.error_codes import ERROR_CODES

	parsed = json.loads(envelope_error("search", code="NETWORK_ERROR", message="请求失败"))
	assert parsed["error"]["recoverable"] is ERROR_CODES["NETWORK_ERROR"]["recoverable"]
	assert parsed["error"]["recovery_action"] == ERROR_CODES["NETWORK_ERROR"]["recovery_action"]


def test_envelope_error_explicit_contract_wins_over_registry():
	"""显式 False 表示调用方判定不可重试，不能被登记表的 True 覆盖。"""
	from boss_agent_cli.schema.error_codes import ERROR_CODES

	assert ERROR_CODES["NETWORK_ERROR"]["recoverable"] is True
	parsed = json.loads(
		envelope_error(
			"search",
			code="NETWORK_ERROR",
			message="请求失败",
			recoverable=False,
			recovery_action="不要自动重试",
		)
	)
	assert parsed["error"]["recoverable"] is False
	assert parsed["error"]["recovery_action"] == "不要自动重试"


def test_envelope_error_unknown_code_keeps_empty_contract():
	parsed = json.loads(envelope_error("search", code="NOT_REGISTERED_CODE", message="未知错误"))
	assert parsed["error"]["recoverable"] is False
	assert parsed["error"]["recovery_action"] is None


def test_envelope_error_redacts_sensitive_values_inside_message():
	result = envelope_error(
		"search",
		code="NETWORK_ERROR",
		message="请求失败 token=secret-token cookie: wt2=secret-cookie session_id=abc123 password=hunter2 authorization: Bearer auth-secret",
		recoverable=True,
		recovery_action="重试",
	)
	parsed = json.loads(result)
	message = parsed["error"]["message"]
	assert "secret-token" not in message
	assert "secret-cookie" not in message
	assert "abc123" not in message
	assert "hunter2" not in message
	assert "auth-secret" not in message
	assert message.count("[REDACTED]") == 5


def test_redaction_stops_at_cjk_punctuation() -> None:
	"""凭据值在全角标点处结束，标点及其后的中文说明必须保留。

	旧实现用 ``[^\\s,;]+`` 匹配值，全角标点不是终止符：``stoken=abc）`` 会把
	右括号吞进 ``[REDACTED]``，``Bearer x，然后`` 连后续中文一起消失，
	``boss status`` 的就绪详情里因此出现过缺右括号的文案。
	"""
	from boss_agent_cli.output import redact_sensitive_text

	assert redact_sensitive_text("（cookies=14, stoken=abc123）") == "（cookies=14, stoken=[REDACTED]）"
	assert redact_sensitive_text("token=abc.def。") == "token=[REDACTED]。"
	assert redact_sensitive_text("Authorization: Bearer eyJ.payload.sig，然后") == "Authorization: [REDACTED]，然后"
	assert redact_sensitive_text("cookie: sessionid=xyz；继续") == "cookie: [REDACTED]；继续"


def test_redaction_covers_composite_credential_keys() -> None:
	"""复合键里的凭据段不能因为前面有 `_` / `-` 就漏掉（Issue #1765）。"""
	from boss_agent_cli.output import envelope_error, redact_sensitive, redact_sensitive_text

	for key in ("access_token", "refresh_token", "auth_token", "session_token", "x-api-key", "client_secret"):
		assert redact_sensitive_text(f"{key}=SUPERSECRET") == f"{key}=[REDACTED]"

	assert redact_sensitive({"x-api-key": "SUPERSECRET", "client_secret": "SUPERSECRET"}) == {
		"x-api-key": "[REDACTED]",
		"client_secret": "[REDACTED]",
	}
	message = json.loads(
		envelope_error("config", code="INVALID_PARAM", message="必须是整数，收到 'access_token=SUPERSECRET'")
	)["error"]["message"]
	assert "SUPERSECRET" not in message
	assert "access_token=[REDACTED]" in message


def test_logger_filters_by_level(capsys):
	logger = Logger("warning")
	logger.debug("debug msg")
	logger.info("info msg")
	logger.warning("warn msg")
	logger.error("error msg")
	captured = capsys.readouterr()
	assert "debug msg" not in captured.err
	assert "info msg" not in captured.err
	assert "warn msg" in captured.err
	assert "error msg" in captured.err


def test_logger_redacts_sensitive_values_inside_message(capsys):
	logger = Logger("debug")
	logger.error("refresh failed token=secret-token cookie: wt2=secret-cookie session=abc123")
	captured = capsys.readouterr()
	assert "secret-token" not in captured.err
	assert "secret-cookie" not in captured.err
	assert "abc123" not in captured.err
	assert "token=[REDACTED]" in captured.err
	assert "cookie: [REDACTED]" in captured.err
	assert "session=[REDACTED]" in captured.err


@pytest.mark.parametrize(
	"level",
	["debug", "info", "warning", "error"],
)
def test_logger_strips_terminal_control_characters(capsys, level):
	payload = "正常\x1b]0;pwned\x07\x1b[2J\x9b31m文本"
	logger = Logger(level)
	getattr(logger, level)(payload)

	captured = capsys.readouterr()
	assert captured.out == ""
	assert captured.err.count("正常") == 1
	assert captured.err.count("文本") == 1
	assert all(char not in captured.err for char in ("\x1b", "\x07", "\x9b"))
	assert "正常" in captured.err and "文本" in captured.err


def test_logger_strips_controls_after_redaction(capsys):
	Logger("info").info("token=\x1b[31msecret-token\x1b[0m email=/tmp/alice@example.com")

	err = capsys.readouterr().err
	assert "secret-token" not in err
	assert "alice@example.com" not in err
	assert "token=[REDACTED]" in err
	assert "/tmp/[REDACTED]" in err
	assert "\x1b" not in err


def test_emit_success_redacts_sensitive_text_at_stdout_boundary(capsys):
	emit_success("status", {"message": "token=secret-token", "cookie": "secret-cookie"}, identity=identity_for_name('status'))
	captured = capsys.readouterr()
	assert "secret-token" not in captured.out
	assert "secret-cookie" not in captured.out
	parsed = json.loads(captured.out)
	assert parsed["data"]["message"] == "token=[REDACTED]"
	assert parsed["data"]["cookie"] == "[REDACTED]"


def test_emit_error_redacts_sensitive_text_at_stdout_boundary(capsys):
	with pytest.raises(SystemExit):
		emit_error("status", code="NETWORK_ERROR", message="cookie: wt2=secret-cookie")
	captured = capsys.readouterr()
	assert "secret-cookie" not in captured.out
	parsed = json.loads(captured.out)
	assert parsed["error"]["message"] == "cookie: [REDACTED]"


def test_config_defaults():
	from boss_agent_cli.config import load_config
	cfg = load_config(None)
	assert cfg["request_delay"] == [30.0, 60.0]
	assert cfg["log_level"] == "error"


def test_config_from_file(tmp_path):
	import json as json_mod
	from boss_agent_cli.config import load_config
	cfg_file = tmp_path / "config.json"
	cfg_file.write_text(json_mod.dumps({"export_dir": "/tmp/exports", "log_level": "debug"}))
	cfg = load_config(cfg_file)
	assert cfg["export_dir"] == "/tmp/exports"
	assert cfg["log_level"] == "debug"
	assert cfg["request_delay"] == [30.0, 60.0]


# --- hints 双受众通道契约（operator_actions） ---


def test_envelope_success_preserves_operator_actions():
	"""operator_actions 是面向真人的通道，不得被脱敏抹掉。"""
	result = envelope_success(
		"wizard",
		{"authenticated": False},
		hints={
			"next_actions": ["boss wizard --resume wrn_x9k2"],
			"operator_actions": ["扫码登录后回到终端"],
		},
	 identity=identity_for_name('wizard.run'))
	parsed = json.loads(result)
	assert parsed["hints"]["operator_actions"] == ["扫码登录后回到终端"]
	assert parsed["hints"]["next_actions"] == ["boss wizard --resume wrn_x9k2"]


def test_envelope_error_preserves_operator_actions():
	result = envelope_error(
		"login",
		code="LOGIN_TIMEOUT",
		message="登录等待超时",
		recoverable=True,
		hints={
			"next_actions": ["boss login --timeout 180"],
			"operator_actions": ["确认二维码已完成扫码并在网页端授权登录"],
		},
	)
	parsed = json.loads(result)
	assert parsed["hints"]["operator_actions"] == ["确认二维码已完成扫码并在网页端授权登录"]
	assert parsed["hints"]["next_actions"] == ["boss login --timeout 180"]


def test_operator_actions_key_is_not_sensitive():
	"""字段名不得命中 _SENSITIVE_KEY_PARTS，否则整个数组会变成 [REDACTED]。"""
	from boss_agent_cli.output import redact_sensitive

	redacted = redact_sensitive({"operator_actions": ["去浏览器里确认筛选条件"]})
	assert redacted["operator_actions"] == ["去浏览器里确认筛选条件"]


def test_operator_actions_values_still_redact_credentials():
	"""值仍走 redact_sensitive_text——文案里别写「键：值」形式。"""
	result = envelope_success(
		"wizard",
		{},
		hints={"operator_actions": ["把 token=abc123 填进去"]},
	 identity=identity_for_name('wizard.run'))
	parsed = json.loads(result)
	assert parsed["hints"]["operator_actions"] == ["把 token=[REDACTED] 填进去"]


def test_step_result_carries_operator_actions():
	from boss_agent_cli.wizard.models import StepResult, WorkflowStatus

	result = StepResult(
		{"authenticated": False},
		status=WorkflowStatus.WAITING_INPUT,
		next_action="boss wizard --resume wrn_x9k2",
		operator_actions=("扫码登录后回到终端",),
	)
	payload = result.to_dict()
	assert payload["operator_actions"] == ["扫码登录后回到终端"]
	assert payload["status"] == "waiting_input"


def test_step_result_operator_actions_defaults_empty():
	from boss_agent_cli.wizard.models import StepResult

	assert StepResult({}).to_dict()["operator_actions"] == []


# ── 脱敏精度：数值 / None 不可能是凭据 ──────────────────────────


def test_numeric_values_are_not_credentials_even_with_sensitive_key():
	"""凭据必然是字符串或容器；数值命中关键词属误报。

	`ai_max_tokens` / `max_tokens` 是 AI 生成长度上限（进 OpenAI 兼容请求体的
	`max_tokens` 字段），`token_expires_in` 是过期秒数——都不是凭据，
	却因为键名含子串 `token` 被脱敏，用户永远看不到自己配的值。
	"""
	from boss_agent_cli.output import redact_sensitive

	result = redact_sensitive({
		"ai_max_tokens": 4096,
		"max_tokens": 512,
		"token_expires_in": 3600,
		"session_timeout": 30.5,
	})

	assert result["ai_max_tokens"] == 4096
	assert result["max_tokens"] == 512
	assert result["token_expires_in"] == 3600
	assert result["session_timeout"] == 30.5


def test_none_values_are_not_redacted():
	"""None 里没有秘密可泄漏；把它说成 [REDACTED] 是误导。"""
	from boss_agent_cli.output import redact_sensitive

	result = redact_sensitive({"token_expires_in": None, "api_key": None, "stoken": None})

	assert result["token_expires_in"] is None
	assert result["api_key"] is None
	assert result["stoken"] is None


def test_real_string_credentials_still_redacted():
	"""回归护栏：放宽数值不得放过真凭据。"""
	from boss_agent_cli.output import redact_sensitive

	result = redact_sensitive({
		"stoken": "real-stoken-value",
		"api_key": "sk-live-xxxx",
		"access_token": "at-xxxx",
		"refresh_token": "rt-xxxx",
		"zp_token": "zp-xxxx",
		"cookies": {"wt2": "cookie-value"},
		"authorization": "Bearer abc",
		"password": "hunter2",
		"session_id": "sess-xxxx",
	})

	for key in result:
		assert result[key] == "[REDACTED]", f"{key} 是真凭据，必须仍被脱敏"


def test_bool_exemption_still_holds():
	"""既有的 bool 豁免不受影响。"""
	from boss_agent_cli.output import redact_sensitive

	result = redact_sensitive({"api_key_set": False, "token_present": True})

	assert result["api_key_set"] is False
	assert result["token_present"] is True


def test_status_envelope_exposes_token_expiry():
	"""端到端：boss status 的过期时间必须能被用户看到。"""
	import json

	from boss_agent_cli.output import envelope_success

	payload = json.loads(envelope_success("status", {"logged_in": True, "token_expires_in": 7200}, identity=identity_for_name('status')))

	assert payload["data"]["token_expires_in"] == 7200


def test_error_details_normalize_retry_safety_across_cli_and_mcp_shapes():
	cli_shape = json.loads(
		envelope_error(
			"greet",
			code="ACTION_UNCONFIRMED",
			message="请求结果未确认",
			details={"outcome": "unknown", "replay_safe": False, "reason": "transport_error"},
		)
	)
	details = cli_shape["error"]["details"]
	assert details["outcome"] == "unknown"
	assert details["replay_safe"] is False
	assert details["outcome_unknown"] is True

	mcp_shape = json.loads(
		envelope_error(
			"wizard",
			code="WORKFLOW_TIMEOUT",
			message="底层 CLI 超时",
			details={"outcome_unknown": True},
		)
	)
	details = mcp_shape["error"]["details"]
	assert details["outcome_unknown"] is True
	assert details["replay_safe"] is False


def test_error_details_leave_replay_safe_reads_without_unknown_flag():
	# 读取被中断时重试没有副作用：outcome 未知但 replay_safe=true，不应被标成禁止重试。
	payload = json.loads(
		envelope_error(
			"detail",
			code="NETWORK_ERROR",
			message="浏览器读取请求中断",
			details={"outcome": "unknown", "replay_safe": True},
		)
	)
	details = payload["error"]["details"]
	assert details["replay_safe"] is True
	assert "outcome_unknown" not in details


def test_unknown_outcome_details_always_declare_replay_safety():
	"""``outcome="unknown"`` 必须与显式的 ``replay_safe`` 一起出现。

	Agent 只能依据 ``replay_safe`` 判断写操作能否重试；只写 ``outcome`` 时
	``envelope_error`` 无法补出 ``outcome_unknown``，调用方会误以为可以重试。
	"""
	source_root = Path(__file__).resolve().parents[1] / "src" / "boss_agent_cli"
	checked = 0
	failures: list[str] = []
	for path in sorted(source_root.rglob("*.py")):
		tree = ast.parse(path.read_text(encoding="utf-8"))
		for node in ast.walk(tree):
			if not isinstance(node, ast.Dict):
				continue
			entries = {
				key.value: value.value
				for key, value in zip(node.keys, node.values)
				if isinstance(key, ast.Constant) and isinstance(key.value, str) and isinstance(value, ast.Constant)
			}
			if entries.get("outcome") != "unknown":
				continue
			checked += 1
			if "replay_safe" not in entries:
				failures.append(f"{path.relative_to(source_root.parents[1])}:{node.lineno}")
	assert checked >= 1, "没有找到 outcome=unknown 的 details 字面量，AST 扫描可能失效"
	assert failures == [], f"这些位置缺少 replay_safe：{failures}"


def test_unregistered_unknown_result_codes_still_declare_replay_safety():
	"""登记表里「结果未确认」的码，信封必须自带 ``replay_safe: false``。

	招聘者侧 ``GREET_RESULT_UNKNOWN`` / ``LOCATION_RESULT_UNKNOWN`` /
	``RESUME_ACCEPT_RESULT_UNKNOWN`` 的 details 原先只有 ``sent: null`` /
	``accepted: null``，与文档承诺的「未知结果都带 replay_safe」不一致（Issue #988）。
	``LOCAL_STATE_WRITE_FAILED`` 的平台结果已确认，只缺 ``replay_safe``，不能
	被顺手标成 ``outcome_unknown``；该码也覆盖已证明未发出与结果未知路径，
	由具体调用方在 details 中提供精确的 ``outcome_unknown`` / ``request_sent``。
	"""
	unknown_codes = [
		"ACTION_UNCONFIRMED",
		"RESUME_ACCEPT_RESULT_UNKNOWN",
		"GREET_RESULT_UNKNOWN",
		"LOCATION_RESULT_UNKNOWN",
	]
	for code in unknown_codes:
		assert ERROR_CODES[code].get("replay_safe") is False, code
		assert ERROR_CODES[code].get("outcome_unknown") is True, code
		payload = json.loads(
			envelope_error("hr", code=code, message="未确认", details={"friend_id": 1})
		)
		details = payload["error"]["details"]
		assert details["replay_safe"] is False, code
		assert details["outcome_unknown"] is True, code
		assert details["friend_id"] == 1, code

	assert ERROR_CODES["LOCAL_STATE_WRITE_FAILED"].get("replay_safe") is False
	payload = json.loads(
		envelope_error(
			"recruiter-location",
			code="LOCAL_STATE_WRITE_FAILED",
			message="已发送，但本地记录保存失败",
			details={"friend_id": 1, "sent": True},
		)
	)
	details = payload["error"]["details"]
	assert details["replay_safe"] is False
	assert details["sent"] is True
	assert "outcome_unknown" not in details

	unknown = json.loads(
		envelope_error(
			"recruiter-location",
			code="LOCAL_STATE_WRITE_FAILED",
			message="状态保存失败",
			details={"outcome_unknown": True, "replay_safe": False, "request_sent": False},
		)
	)
	assert unknown["error"]["details"] == {
		"outcome_unknown": True,
		"replay_safe": False,
		"request_sent": False,
	}

	confirmed = json.loads(
		envelope_error(
			"recruiter-location",
			code="LOCAL_STATE_WRITE_FAILED",
			message="状态保存失败",
			details={"outcome_unknown": False, "sent": True},
		)
	)
	assert confirmed["error"]["details"] == {
		"replay_safe": False,
		"outcome_unknown": False,
		"sent": True,
	}


def test_caller_supplied_replay_safe_wins_over_registry():
	"""调用方掌握更精确的判定时，登记表的 ``replay_safe: false`` 不能覆盖它。"""
	payload = json.loads(
		envelope_error(
			"hr",
			code="ACTION_UNCONFIRMED",
			message="读取被中断",
			details={"replay_safe": True, "outcome_unknown": False},
		)
	)
	details = payload["error"]["details"]
	assert details["replay_safe"] is True
	assert details["outcome_unknown"] is False


# ── 严格 JSON 出口（Issue #1391）──────────────────────────────────


def test_envelope_success_normalizes_non_finite_floats_to_null() -> None:
	"""NaN / ±Infinity 不能写成裸字面量，归一为 null 后 stdout 仍是严格 JSON。"""
	result = envelope_success(
		"config",
		{"value": [float("nan"), 5.0, float("inf"), float("-inf")]},
		hints={"next_actions": ["boss config list"], "score": float("nan")},
	 identity=identity_for_name('config.list'))

	parsed = _strict_json_loads(result)
	assert parsed["data"]["value"] == [None, 5.0, None, None]
	assert parsed["hints"]["score"] is None
	assert "NaN" not in result
	assert "Infinity" not in result


def test_envelope_success_normalizes_nested_tuple_and_keeps_regular_values() -> None:
	result = envelope_success(
		"status",
		{
			"pair": (1, float("nan")),
			"nested": {"items": [float("inf"), (2, float("-inf"))]},
			"flag": True,
			"count": 0,
			"big_but_safe": 2**63,
			"zero": 0.0,
		},
	 identity=identity_for_name('status'))

	parsed = _strict_json_loads(result)
	assert parsed["data"]["pair"] == [1, None]
	assert parsed["data"]["nested"]["items"] == [None, [2, None]]
	assert parsed["data"]["flag"] is True
	assert parsed["data"]["count"] == 0
	assert parsed["data"]["big_but_safe"] == 2**63
	assert parsed["data"]["zero"] == 0.0


def test_envelope_success_normalizes_oversized_integer_to_null() -> None:
	"""超过 int→str 上限的整数不能让出口抛 ValueError（默认上限 4300 位）。"""
	huge = 10**5000
	result = envelope_success("status", {"value": huge, "items": [huge, 1]}, identity=identity_for_name('status'))

	parsed = _strict_json_loads(result)
	assert parsed["ok"] is True
	assert parsed["data"]["value"] is None
	assert parsed["data"]["items"] == [None, 1]
	# 归一为 null 而不是把 5000 位数字写进 stdout。
	assert "0" * 1000 not in result


def test_envelope_success_keeps_largest_serializable_integer() -> None:
	"""4300 位以内（bit_length <= 14284）的整数仍按原值输出。"""
	value = 10**4300 - 1
	parsed = _strict_json_loads(envelope_success("status", {"value": value}, identity=identity_for_name('status')))
	assert parsed["data"]["value"] == value


def test_json_safe_value_preserves_bool_before_int_branch() -> None:
	assert json_safe_value(True) is True
	assert json_safe_value(False) is False
	assert json_safe_value({"ok": True}) == {"ok": True}


def test_envelope_success_last_resort_returns_error_envelope_for_nan_key() -> None:
	"""NaN 作为 dict 键时键保持原样，归一无法救回——出口返回可解析的错误信封。"""
	result = envelope_success("status", {float("nan"): "value"}, identity=identity_for_name('status'))

	parsed = _strict_json_loads(result)
	assert parsed["ok"] is False
	assert parsed["command"] == "status"
	assert parsed["error"]["code"] == "INTERNAL_ERROR"
	assert parsed["error"]["recoverable"] is False
	assert parsed["error"]["recovery_action"]


def test_envelope_success_last_resort_handles_unserializable_type() -> None:
	result = envelope_success("status", {"blob": b"not-json"}, identity=identity_for_name('status'))

	parsed = _strict_json_loads(result)
	assert parsed["ok"] is False
	assert parsed["error"]["code"] == "INTERNAL_ERROR"


def test_error_serialization_fallback_keeps_safety_evidence(monkeypatch) -> None:
	"""真实 helper 的最终兜底不得丢掉结果未知写操作的安全证据。"""
	from boss_agent_cli import output

	fallback_calls = []
	original = output.serialization_failure_envelope

	def recorded_fallback(*args, **kwargs):
		fallback_calls.append(1)
		return original(*args, **kwargs)

	monkeypatch.setattr(output, "serialization_failure_envelope", recorded_fallback)
	text = envelope_error(
		"recruiter-reply", code="ACTION_UNCONFIRMED", message="合成写结果未确认",
		details={"outcome_unknown": True, "replay_safe": False, "request_sent": True, "probe": b"synthetic"},
		hints={"next_actions": ["不可回填的合成恢复文案"]},
	)
	parsed = _strict_json_loads(text)
	assert fallback_calls == [1]
	assert set(parsed) == {"ok", "schema_version", "command", "data", "pagination", "error", "hints"}
	assert parsed["ok"] is False
	assert parsed["schema_version"] == "2.0"
	assert parsed["command"] == "boss"
	assert parsed["error"]["code"] == "INTERNAL_ERROR"
	assert parsed["error"].get("details") == {"outcome_unknown": True, "replay_safe": False, "request_sent": True}
	assert parsed["hints"] is None
	assert "不可回填" not in text


@pytest.mark.parametrize("behavior", ["raises", "changes-value"])
def test_error_details_dict_subclass_preserves_underlying_boolean(behavior) -> None:
	"""原本接受的 dict 子类不应因新增 sidecar 调用自定义 get 而逃逸。"""
	class CustomGet(dict):
		calls = 0

		def get(self, key, default=None):
			self.calls += 1
			if behavior == "raises":
				raise TypeError("合成自定义 get 失败")
			return True

		def __getitem__(self, key):
			self.calls += 1
			return "false"

	details = CustomGet({"request_sent": False})
	text = envelope_error("status", code="INVALID_PARAM", message="合成说明", details=details)
	parsed = _strict_json_loads(text)
	assert set(parsed) == {"ok", "schema_version", "command", "data", "pagination", "error", "hints"}
	assert parsed["error"]["code"] == "INVALID_PARAM"
	assert parsed["error"]["details"] == {"request_sent": False}
	assert details.calls == 0


@pytest.mark.parametrize(
	("code", "details", "expected"),
	[
		("INVALID_PARAM", {}, {}),
		("INVALID_PARAM", {"outcome_unknown": False, "replay_safe": True, "request_sent": False},
		 {"outcome_unknown": False, "replay_safe": True, "request_sent": False}),
		("NETWORK_ERROR", {"request_sent": True}, {"request_sent": True}),
		("NETWORK_ERROR", {"request_sent": False}, {"request_sent": False}),
		("LOCAL_STATE_WRITE_FAILED", {"request_sent": True}, {"replay_safe": False, "request_sent": True}),
		("ACTION_UNCONFIRMED", {"outcome_unknown": False, "replay_safe": True},
		 {"outcome_unknown": False, "replay_safe": True}),
		("NETWORK_ERROR", {"outcome": "unknown", "replay_safe": False},
		 {"outcome_unknown": True, "replay_safe": False}),
		("INVALID_PARAM", {"outcome_unknown": 0, "replay_safe": "false", "request_sent": None}, {}),
		("INVALID_PARAM", {"outcome_unknown": "false", "replay_safe": None, "request_sent": 0}, {}),
		("INVALID_PARAM", {"outcome_unknown": None, "replay_safe": 0, "request_sent": "true"}, {}),
		("LOCAL_STATE_WRITE_FAILED", {"replay_safe": "false", "request_sent": 0}, {"replay_safe": False}),
	],
)
def test_error_fallback_only_keeps_normalized_boolean_evidence(code, details, expected) -> None:
	"""仅兜底改变字段集，正常错误原有字段与精确布尔覆盖保持。"""
	normal = _strict_json_loads(envelope_error("recruiter-reply", code=code, message="合成错误", details=details))
	assert normal["error"]["code"] == code
	for key, value in details.items():
		assert normal["error"]["details"][key] == value
	fallback = _strict_json_loads(envelope_error(
		"recruiter-reply", code=code, message="合成错误", details={**details, "probe": b"synthetic"},
	))
	assert fallback["error"]["code"] == "INTERNAL_ERROR"
	assert fallback["error"].get("details", {}) == expected
	assert fallback["data"] is None
	assert fallback["hints"] is None
	assert "不要直接重试" in fallback["error"]["recovery_action"]


@pytest.mark.parametrize("shape", ["cycle", "deep", "redaction-message", "redaction-details"])
def test_error_safety_evidence_survives_all_fallback_paths(shape, monkeypatch) -> None:
	from boss_agent_cli import output

	details = {"outcome": "unknown", "replay_safe": False, "request_sent": True}
	if shape == "cycle":
		details["child"] = details
	elif shape == "deep":
		details["child"] = _nested_mapping(1100, {"value": "synthetic"})
	# 循环和超深子树原本由有界脱敏截断，不能把截断误报成序列化失败。
	if shape in {"cycle", "deep"}:
		normal = _strict_json_loads(envelope_error("recruiter-reply", code="ACTION_UNCONFIRMED", message="合成错误", details=details))
		assert normal["error"]["code"] == "ACTION_UNCONFIRMED"
		details["probe"] = b"synthetic"
	else:
		def fail_redaction(value):
			if shape == "redaction-details" and isinstance(value, dict):
				# 脱敏过程中即使输入被改动，冻结的 sidecar 也不得跟着丢失。
				value.clear()
			raise ValueError("合成脱敏失败")

		monkeypatch.setattr(output, "redact_sensitive_text" if shape == "redaction-message" else "redact_sensitive", fail_redaction)
	fallback_calls = []
	original = output.serialization_failure_envelope

	def recorded_fallback(*args, **kwargs):
		fallback_calls.append(1)
		return original(*args, **kwargs)

	monkeypatch.setattr(output, "serialization_failure_envelope", recorded_fallback)
	parsed = _strict_json_loads(envelope_error("recruiter-reply", code="ACTION_UNCONFIRMED", message="合成错误", details=details))
	assert fallback_calls == [1]
	assert parsed["error"]["code"] == "INTERNAL_ERROR"
	assert parsed["error"]["details"] == {"outcome_unknown": True, "replay_safe": False, "request_sent": True}
	assert parsed["command"] == "boss"
	assert parsed["schema_version"] == "2.0"


@pytest.mark.parametrize("shape", ["cycle", "deep"])
def test_strict_envelope_recursive_fallback_keeps_sidecar(shape) -> None:
	from boss_agent_cli import output

	child = {}
	if shape == "cycle":
		child["child"] = child
	else:
		# 先由 NaN 触发归一，再超过当前 Python 递归上限，不依赖 dumps 的实现版本。
		import sys

		child = _nested_mapping(sys.getrecursionlimit() + 100, {"value": float("nan")})
	text, degraded = output._dumps_envelope(
		{"ok": False, "command": "recruiter-reply", "error": {"details": child}},
		safety_markers=(("outcome_unknown", True), ("replay_safe", False), ("request_sent", True)),
	)
	assert degraded is True
	assert _strict_json_loads(text)["error"]["details"] == {"outcome_unknown": True, "replay_safe": False, "request_sent": True}


def test_config_get_with_non_finite_value_emits_strict_json(tmp_path: Path) -> None:
	"""真实路径：config.json 手写 NaN 后，config get 的 stdout 仍是严格 JSON。"""
	(tmp_path / "config.json").write_text('{"request_delay": [NaN, 5]}', encoding="utf-8")

	result = CliRunner().invoke(
		cli, ["--data-dir", str(tmp_path), "config", "get", "request_delay"]
	)

	assert result.exit_code == 0
	parsed = _strict_json_loads(result.output)
	assert parsed["ok"] is True
	assert parsed["data"]["value"] == [None, 5]
	assert "NaN" not in result.output


# ── 本地 IO 分类：fd 级失败不带 filename（Issue #1400） ────────────────


# Windows 的 errno 模块不一定定义 EDQUOT；缺失时该用例不参与参数化。
_LOCAL_IO_ERRNOS = [errno.ENOSPC, errno.EIO]
if hasattr(errno, "EDQUOT"):
	_LOCAL_IO_ERRNOS.append(errno.EDQUOT)


@pytest.mark.parametrize("code", _LOCAL_IO_ERRNOS)
def test_filename_less_local_io_errnos_are_local(code: int) -> None:
	"""write / flush / fsync 在 fd 层失败时异常没有 filename，仍是本地写失败。"""
	exc = OSError(code, "local io failure")

	assert exc.filename is None
	assert is_local_io_error(exc) is True


def test_filename_less_socket_reset_stays_network_error() -> None:
	"""扩展 errno 判定不能把普通套接字错误也算成本地文件问题。"""
	exc = OSError(errno.ECONNRESET, "Connection reset by peer")

	assert exc.filename is None
	assert is_local_io_error(exc) is False


@pytest.mark.parametrize("exc", [ConnectionResetError(errno.ECONNRESET, "reset"), TimeoutError("timed out")])
def test_network_error_types_stay_network_even_with_no_filename(exc: OSError) -> None:
	assert is_local_io_error(exc) is False


# ── 脱敏深度上限：深层本地数据不能丢掉整个信封（Issue #1474） ────────


def _nested_mapping(depth: int, leaf: dict) -> dict:
	value: dict = leaf
	for _ in range(depth):
		value = {"child": value}
	return value


def _follow_child_chain(node: object) -> int:
	depth = 0
	while isinstance(node, dict) and "child" in node:
		node = node["child"]
		depth += 1
	return depth


def test_envelope_success_truncates_deeply_nested_data() -> None:
	"""200+ 层 data 不能再让脱敏阶段爆栈、丢掉七键信封。"""
	deep = _nested_mapping(_MAX_REDACTION_DEPTH * 3, {"token": "token-secret", "value": "value-secret"})

	result = envelope_success("deep", deep, identity=identity_for_name('status'))

	parsed = json.loads(result)
	assert set(parsed) == {"ok", "schema_version", "command", "data", "pagination", "error", "hints"}
	assert parsed["ok"] is True
	# 超出上限的子树整体按 [REDACTED] 截断：既不走递归，也不把深层值带进 stdout。
	assert _follow_child_chain(parsed["data"]) == _MAX_REDACTION_DEPTH
	assert "token-secret" not in result
	assert "value-secret" not in result


def test_envelope_error_truncates_deeply_nested_details() -> None:
	deep = _nested_mapping(_MAX_REDACTION_DEPTH * 3, {"token": "token-secret", "value": "value-secret"})

	result = envelope_error("deep", code="NETWORK_ERROR", message="请求失败", details=deep)

	parsed = json.loads(result)
	assert set(parsed) == {"ok", "schema_version", "command", "data", "pagination", "error", "hints"}
	assert parsed["ok"] is False
	assert parsed["error"]["code"] == "NETWORK_ERROR"
	assert _follow_child_chain(parsed["error"]["details"]) == _MAX_REDACTION_DEPTH
	assert "token-secret" not in result
	assert "value-secret" not in result


@pytest.mark.parametrize("wrap", [lambda value: [value], lambda value: (value,)])
def test_redact_sensitive_truncates_deep_list_and_tuple(wrap) -> None:
	"""list / tuple 两条递归路径同样受深度上限约束。"""
	value: object = {"token": "deep-secret"}
	for _ in range(_MAX_REDACTION_DEPTH * 3):
		value = wrap(value)

	redacted = redact_sensitive(value)

	assert "deep-secret" not in json.dumps(redacted)


@pytest.mark.parametrize(
	("text", "expected"),
	[
		("https://alice:s3cretPass@proxy.example/v1", "https://alice:[REDACTED]@proxy.example/v1"),
		("连接 http://:pw@127.0.0.1:8080 失败", "连接 http://:[REDACTED]@127.0.0.1:8080 失败"),
		("socks5://u:p@h:1080，然后重试", "socks5://u:[REDACTED]@h:1080，然后重试"),
		("https://alice:secret@[::1]:8080/v1", "https://alice:[REDACTED]@[::1]:8080/v1"),
		("https://token@[2001:db8::1]/v1", "https://[REDACTED]@[2001:db8::1]/v1"),
		("https://alice:secret@[fe80::1%25eth0]/v1", "https://alice:[REDACTED]@[fe80::1%25eth0]/v1"),
		("https://alice:secret@[::ffff:192.0.2.1]/v1", "https://alice:[REDACTED]@[::ffff:192.0.2.1]/v1"),
		("https://token@[::ffff:192.0.2.1]:8443/v1", "https://[REDACTED]@[::ffff:192.0.2.1]:8443/v1"),
		("https://alice:secret@例子.测试/v1", "https://alice:[REDACTED]@例子.测试/v1"),
		("https://token@例子.测试:8443/v1", "https://[REDACTED]@例子.测试:8443/v1"),
	],
)
def test_redaction_masks_url_userinfo_password(text, expected):
	"""URL 里的 Basic Auth 口令没有 key=value 形态，也要遮掉（Issue #1779）。"""
	assert redact_sensitive_text(text) == expected
	assert redact_sensitive({"ai_base_url": text, "nested": [text]}) == {"ai_base_url": expected, "nested": [expected]}


@pytest.mark.parametrize(
	"text",
	["http://host:8080/a@b", "https://example.com/users/@me", "https://cdn.example.com/assets/logo@2x.png", "http://[::1]:9222/json", "邮箱 a:b@c 不是 URL"],
)
def test_redaction_leaves_urls_without_userinfo_password(text):
	assert redact_sensitive_text(text) == text


@pytest.mark.parametrize(
	"text",
	[
		"https://user:pass@foo_bar.例子/",
		"https://user:pass@例子.测试:１２３/",
		"https://token@foo_bar.例子/",
		"https://token@例子.测试:１２３/",
	],
)
def test_redaction_rejects_nonstandard_unicode_authority(text):
	assert redact_sensitive_text(text) == text


@pytest.mark.parametrize(
	"text",
	[
		"https://user:pass@例え.jp:" + "9" * 5000 + "/api",
		"https://token@例え.jp:" + "9" * 5000,
	],
)
def test_redaction_rejects_overlong_port_without_overflow(text):
	"""超长数字端口不能让脱敏阶段抛 ValueError（4300 位整数解析上限）。"""
	assert redact_sensitive_text(text) == text


@pytest.mark.parametrize(
	("text", "expected"),
	[
		("https://user:pass@example.com/a@b", "https://user:[REDACTED]@example.com/a@b"),
		("https://user:pass@例子.测试/a@b", "https://user:[REDACTED]@例子.测试/a@b"),
	],
)
def test_redaction_preserves_at_in_url_path(text, expected):
	assert redact_sensitive_text(text) == expected


def test_redaction_failure_preserves_normalized_evidence(monkeypatch) -> None:
	from boss_agent_cli import output

	def fail(_):
		raise ValueError("合成脱敏失败")

	monkeypatch.setattr(output, "redact_sensitive_text", fail)
	wire = envelope_error("status", code="NETWORK_ERROR", message="合成错误",
	                      details={"outcome": "unknown", "replay_safe": False, "request_sent": True})
	error = _strict_json_loads(wire)["error"]
	assert error["code"] == "INTERNAL_ERROR"
	assert error.get("details") == {"outcome_unknown": True, "replay_safe": False, "request_sent": True}
