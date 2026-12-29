"""MCP 响应与参数边界回归（Issue #1375 / #1376 / #1377）。

- #1375：CLI 信封里的孤立代理转义（``\\udcff``）被 ``json.loads`` 还原后，
  工具结果用 ``ensure_ascii=False`` 写回，MCP SDK 序列化 ``TextContent`` 时抛
  ``PydanticSerializationError``，异常穿出 ``stdio_server()`` 让进程退出。
- #1376：空标签是任何标签名的子串，模糊匹配把它解析成「新招呼」并在平台上
  真的增删标签；MCP ``boss_mark`` 原样下发空 ``tag``。
- #1377：digest / stats 的显式空输出路径被映射层的真值判断当成「没传」，
  argv 缺 ``-o``，CLI 返回 ``ok:true`` 却不写文件。

真实 SDK 的序列化断言放在子进程里：``tests/test_mcp_server.py`` 会在导入时把
``mcp`` 换成 mock 模块，pytest 单进程内拿到的 ``TextContent`` 不一定是真类。
"""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
from pathlib import Path
from textwrap import dedent
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, patch

import click
from click.testing import CliRunner
import pytest

from boss_agent_cli import mcp_server
from boss_agent_cli.commands.mark import _resolve_label
from boss_agent_cli.main import cli
from boss_agent_cli.mcp_args import _build_args
from boss_agent_cli.mcp_tools import TOOLS


# ── 工具结果序列化（Issue #1375） ─────────────────────────────────


def _surrogate_wire() -> str:
	"""平台侧可能下发的 JSON：``bad\\udcffname`` 是合法的孤立代理转义。"""
	bad = "bad" + chr(0xDCFF) + "name"
	return json.dumps(
		{
			"ok": True,
			"schema_version": "2.0",
			"command": "status",
			"data": {"name": bad},
			"pagination": None,
			"error": None,
			"hints": None,
		},
		ensure_ascii=True,
	)


class _RecordedContent:
	def __init__(self, **kwargs: Any) -> None:
		self.__dict__.update(kwargs)


class _RecordedResult:
	def __init__(self, **kwargs: Any) -> None:
		self.__dict__.update(kwargs)


def _patch_result_types(monkeypatch: pytest.MonkeyPatch) -> None:
	monkeypatch.setattr(mcp_server, "TextContent", _RecordedContent)
	monkeypatch.setattr(mcp_server, "CallToolResult", _RecordedResult)


def test_parse_cli_output_surrogate_is_serialized_as_escape() -> None:
	"""``json.loads`` 还原出的孤立代理不能在序列化时原样写回。"""
	wire = _surrogate_wire()
	parsed = mcp_server._parse_cli_output(("status",), wire, "")

	assert parsed["ok"] is True
	assert parsed["data"]["name"] == "bad" + chr(0xDCFF) + "name"

	text = mcp_server._dumps_tool_result(parsed)
	# 字面转义（反斜杠 + udcff）而不是孤立代理本身：JSON 解析后的值不变，
	# 但结果一定能按 UTF-8 编码，SDK 不再抛 PydanticSerializationError。
	assert chr(92) + "udcff" in text
	text.encode("utf-8")
	assert json.loads(text)["data"]["name"] == parsed["data"]["name"]


def test_call_tool_surrogate_result_keeps_ok_envelope(monkeypatch: pytest.MonkeyPatch) -> None:
	"""进程级 ``call_tool`` 仍返回可编码的 ok 信封，而不是异常穿出 handler。"""
	_patch_result_types(monkeypatch)

	async def fake_run(*args: str, **kwargs: Any) -> dict[str, Any]:
		return mcp_server._parse_cli_output(args, _surrogate_wire(), "")

	monkeypatch.setattr(mcp_server, "_run_boss_async", fake_run)

	result = asyncio.run(
		mcp_server.call_tool(None, SimpleNamespace(name="boss_status", arguments={}))
	)

	assert result.is_error is False
	text = result.content[0].text
	assert chr(92) + "udcff" in text
	payload = json.loads(text)
	assert payload["ok"] is True
	assert payload["command"] == "status"
	assert result.structured_content["ok"] is True
	assert chr(92) + "udcff" in result.structured_content["data"]["name"]


# ── 严格 JSON 工具结果（Issue #1391）──────────────────────────────


def _reject_json_constant(value: str) -> None:
	"""严格 JSON 解析器：遇到 NaN / Infinity / -Infinity 直接失败。"""
	raise ValueError(f"非严格 JSON 常量: {value}")


def _strict_json_loads(text: str):
	return json.loads(text, parse_constant=_reject_json_constant)


def test_dumps_tool_result_normalizes_non_finite_floats() -> None:
	payload = {
		"ok": True,
		"schema_version": "2.0",
		"command": "status",
		"data": {"score": float("nan"), "limits": [float("inf"), float("-inf"), 1]},
		"pagination": None,
		"error": None,
		"hints": {"confidence": float("nan")},
	}

	text = mcp_server._dumps_tool_result(payload)

	assert "NaN" not in text
	assert "Infinity" not in text
	parsed = _strict_json_loads(text)
	assert parsed["data"]["score"] is None
	assert parsed["data"]["limits"] == [None, None, 1]
	assert parsed["hints"]["confidence"] is None


def test_dumps_tool_result_normalizes_oversized_integer() -> None:
	payload = {
		"ok": True,
		"schema_version": "2.0",
		"command": "status",
		"data": {"value": 10**5000},
		"pagination": None,
		"error": None,
		"hints": None,
	}

	parsed = _strict_json_loads(mcp_server._dumps_tool_result(payload))
	assert parsed["data"]["value"] is None


def test_dumps_tool_result_last_resort_returns_error_envelope_for_nan_key() -> None:
	"""NaN 键无法归一：出口返回可解析的 INTERNAL_ERROR 信封，而不是抛异常。"""
	parsed = _strict_json_loads(
		mcp_server._dumps_tool_result({"ok": True, "schema_version": "2.0", "command": "status", "data": {float("nan"): 1}})
	)
	assert parsed["ok"] is False
	assert parsed["command"] == "status"
	assert parsed["error"]["code"] == "INTERNAL_ERROR"


def test_call_tool_normalizes_nan_from_cli_wire(monkeypatch: pytest.MonkeyPatch) -> None:
	"""旧版 CLI 输出里的 NaN 被 ``json.loads`` 接受后，MCP 结果仍必须是严格 JSON。"""
	_patch_result_types(monkeypatch)
	wire = (
		'{"ok": true, "schema_version": "2.0", "command": "status", '
		'"data": {"score": NaN}, "pagination": null, "error": null, "hints": null}'
	)

	async def fake_run(*args: str, **kwargs: Any) -> dict[str, Any]:
		return mcp_server._parse_cli_output(args, wire, "")

	monkeypatch.setattr(mcp_server, "_run_boss_async", fake_run)

	result = asyncio.run(
		mcp_server.call_tool(None, SimpleNamespace(name="boss_status", arguments={}))
	)

	assert result.is_error is False
	text = result.content[0].text
	assert "NaN" not in text
	assert result.structured_content == _strict_json_loads(text)
	assert _strict_json_loads(text)["data"]["score"] is None


def test_call_tool_marks_serialization_fallback_as_error(monkeypatch: pytest.MonkeyPatch) -> None:
	"""序列化兜底后的 INTERNAL_ERROR 必须同步到 MCP 的 ``is_error``。"""
	_patch_result_types(monkeypatch)

	async def fake_run(*args: str, **kwargs: Any) -> dict[str, Any]:
		return {
			"ok": True,
			"schema_version": "1.0",
			"command": "status",
			"data": {float("nan"): 1},
			"pagination": None,
			"error": None,
			"hints": None,
		}

	monkeypatch.setattr(mcp_server, "_run_boss_async", fake_run)

	result = asyncio.run(
		mcp_server.call_tool(None, SimpleNamespace(name="boss_status", arguments={}))
	)

	payload = _strict_json_loads(result.content[0].text)
	assert payload["ok"] is False
	assert payload["error"]["code"] == "INTERNAL_ERROR"
	assert result.is_error is True


_SDK_PROBE = dedent(
	"""\
	import asyncio
	import json

	from mcp.types import CallToolRequestParams

	import boss_agent_cli.mcp_server as mcp_server

	bad = "bad" + chr(0xDCFF) + "name"
	wire = json.dumps({
		"ok": True,
		"schema_version": "2.0",
		"command": "status",
		"data": {"name": bad},
		"pagination": None,
		"error": None,
		"hints": None,
	}, ensure_ascii=True)


	async def fake_run(*args, **kwargs):
		return mcp_server._parse_cli_output(args, wire, "")


	mcp_server._run_boss_async = fake_run
	result = asyncio.run(mcp_server.call_tool(
		None, CallToolRequestParams(name="boss_status", arguments={}),
	))
	text = result.content[0].text
	dumped = result.model_dump_json()
	print(json.dumps({
		"ok": json.loads(text)["ok"],
		"contains_escape": (chr(92) + "udcff") in text,
		"dumped_is_str": isinstance(dumped, str),
	}))
	"""
)


def test_real_sdk_serializes_surrogate_tool_result() -> None:
	""".model_dump_json() 在真实 mcp SDK 下不抛异常，text 含字面转义。"""
	root = Path(__file__).resolve().parents[1]
	env = dict(os.environ)
	existing = env.get("PYTHONPATH")
	env["PYTHONPATH"] = str(root / "src") + (os.pathsep + existing if existing else "")
	completed = subprocess.run(
		[sys.executable, "-c", _SDK_PROBE],
		capture_output=True,
		text=True,
		encoding="utf-8",
		timeout=60,
		env=env,
	)
	assert completed.returncode == 0, completed.stderr
	assert json.loads(completed.stdout) == {
		"ok": True,
		"contains_escape": True,
		"dumped_is_str": True,
	}


@pytest.mark.parametrize("case", ["plain", "nan", "bytes", "error", "error-bytes", "cycle", "deep", "success-markers"])
def test_real_call_tool_uses_final_serialization_status(case: str) -> None:
	"""使用真实 SDK/handler/helper，只替换业务边界并记录兜底次数。"""
	probe = dedent(
		"""\
		import asyncio
		import json
		import sys
		from mcp.types import CallToolRequestParams, CallToolResult, TextContent
		from boss_agent_cli import mcp_server

		case = sys.argv[1]
		counts = {"boundary": 0, "serialize": 0, "fallback": 0}
		data = {"plain": {"value": 1}, "nan": {"value": float("nan")}}.get(case, b"synthetic")
		payload = {"ok": True, "schema_version": "2.0", "command": "status", "data": data,
		           "pagination": None, "error": None, "hints": None}
		if case in {"error", "error-bytes", "cycle", "deep", "success-markers"}:
		    payload["ok"] = case == "success-markers"
		    details = {"outcome_unknown": True, "replay_safe": False, "request_sent": True}
		    payload["error"] = {"code": "ACTION_UNCONFIRMED", "details": details}
		    if case != "success-markers":
		        payload["data"] = None
		    if case == "error-bytes":
		        details["probe"] = b"synthetic"
		    elif case == "cycle":
		        details["child"] = details
		    elif case == "deep":
		        child = {"value": float("nan")}
		        for _ in range(sys.getrecursionlimit() + 100):
		            child = {"child": child}
		        details["child"] = child
		async def boundary(*args, **kwargs):
		    counts["boundary"] += 1
		    return payload
		mcp_server._run_boss_async = boundary
		# 兼容未修复源码；修复后实际 handler 必须命中新内部接口。
		serialize_name = "_serialize_tool_result" if hasattr(mcp_server, "_serialize_tool_result") else "_dumps_tool_result"
		original_serialize = getattr(mcp_server, serialize_name)
		def serialize(*args, **kwargs):
		    counts["serialize"] += 1
		    return original_serialize(*args, **kwargs)
		setattr(mcp_server, serialize_name, serialize)
		original_fallback = mcp_server.serialization_failure_envelope
		def fallback(*args, **kwargs):
		    counts["fallback"] += 1
		    return original_fallback(*args, **kwargs)
		mcp_server.serialization_failure_envelope = fallback
		result = asyncio.run(mcp_server.call_tool(None, CallToolRequestParams(name="boss_status", arguments={})))
		assert isinstance(result, CallToolResult)
		assert isinstance(result.content[0], TextContent)
		result.model_dump_json()
		def reject(value):
		    raise ValueError(value)
		wire = json.loads(result.content[0].text, parse_constant=reject)
		print(json.dumps({"counts": counts, "wire": wire, "is_error": result.is_error}))
		"""
	)
	root = Path(__file__).resolve().parents[1]
	env = dict(os.environ)
	env["PYTHONPATH"] = str(root / "src")
	completed = subprocess.run(
		[sys.executable, "-c", probe, case], capture_output=True, text=True, timeout=60, env=env,
	)
	assert completed.returncode == 0, completed.stderr
	result = json.loads(completed.stdout)
	degraded = case not in {"plain", "nan", "error"}
	assert result["counts"] == {"boundary": 1, "serialize": 1, "fallback": int(degraded)}
	wire = result["wire"]
	assert set(wire) == {"ok", "schema_version", "command", "data", "pagination", "error", "hints"}
	assert wire["schema_version"] == "2.0"
	assert wire["command"] == "status"
	final_error = degraded or case == "error"
	assert wire["ok"] is not final_error
	assert result["is_error"] is final_error
	if degraded:
		assert wire["error"]["code"] == "INTERNAL_ERROR"
		assert wire["error"].get("details", {}) == (
			{"outcome_unknown": True, "replay_safe": False, "request_sent": True}
			if case in {"error-bytes", "cycle", "deep"} else {}
		)
	elif case == "error":
		assert wire["error"]["code"] == "ACTION_UNCONFIRMED"
		assert wire["error"]["details"] == {"outcome_unknown": True, "replay_safe": False, "request_sent": True}
	elif case == "nan":
		assert wire["data"] == {"value": None}
	else:
		assert wire["data"] == {"value": 1}


@pytest.mark.parametrize("case", ["action-default", "local-default", "action-override", "local-override", "no-evidence", "invalid-markers", "success", "network-unsent"])
def test_parser_to_real_handler_fallback_preserves_registry_evidence(case: str) -> None:
	"""合法 JSON 的深层 1e400 经真实 parser/SDK 降级，登记表证据不得丢失。"""
	probe = dedent(
		"""\
		import asyncio
		import json
		import sys
		from mcp.types import CallToolRequestParams, CallToolResult, TextContent
		from boss_agent_cli import mcp_server

		case = sys.argv[1]
		invalid = {"outcome_unknown": False, "replay_safe": "false", "request_sent": 0}
		registered_invalid = {"outcome_unknown": False, "replay_safe": False, "request_sent": 0}
		override = {"outcome_unknown": False, "replay_safe": True, "request_sent": False}
		cases = {
		    "action-default": ("ACTION_UNCONFIRMED", registered_invalid, False),
		    "local-default": ("LOCAL_STATE_WRITE_FAILED", registered_invalid, False),
		    "action-override": ("ACTION_UNCONFIRMED", override, False),
		    "local-override": ("LOCAL_STATE_WRITE_FAILED", override, False),
		    "no-evidence": ("INVALID_PARAM", None, False),
		    "invalid-markers": ("INVALID_PARAM", invalid, False),
		    "success": ("ACTION_UNCONFIRMED", override, True),
		    "network-unsent": ("NETWORK_ERROR", {"request_sent": False}, False),
		}
		code, details, ok = cases[case]
		rows = []
		original_serialize = mcp_server._serialize_tool_result
		original_fallback = mcp_server.serialization_failure_envelope
		for degraded in (False, True):
		    counts = {"boundary": 0, "serializer": 0, "fallback": 0}
		    error = None if ok else {"code": code, "message": "合成错误说明", "recoverable": code == "NETWORK_ERROR",
		               "recovery_action": "合成恢复说明", "details": details}
		    if isinstance(error, dict) and details is None:
		        error.pop("details")
		    payload = {"ok": ok, "schema_version": "2.0", "command": "status", "data": None,
		               "pagination": None, "error": error, "hints": None}
		    raw_plain = json.dumps(payload)
		    depth = 0
		    if degraded:
		        # 用真实 parser 选择当前调用栈下能接受的最大附近深度，随后必须命中兜底。
		        for depth in range(sys.getrecursionlimit() - 1, sys.getrecursionlimit() - 51, -1):
		            nested = '{"child":' * depth + '1e400' + '}' * depth
		            raw = raw_plain.replace('"hints": null', '"hints": ' + nested)
		            parsed = mcp_server._parse_cli_output(("status",), raw, "", returncode=0 if ok else 1, may_write=False)
		            if parsed["ok"] is ok and (ok or parsed["error"]["code"] == code):
		                break
		        else:
		            raise AssertionError("当前环境没有可接受的临界 JSON 深度")
		    else:
		        parsed = mcp_server._parse_cli_output(("status",), raw_plain, "", returncode=0 if ok else 1, may_write=False)
		    assert parsed["ok"] is ok
		    if not ok:
		        assert parsed["error"]["code"] == code
		    async def boundary(*args, **kwargs):
		        counts["boundary"] += 1
		        assert kwargs["may_write"] is False
		        return parsed
		    def serializer(*args, **kwargs):
		        counts["serializer"] += 1
		        return original_serialize(*args, **kwargs)
		    def fallback(*args, **kwargs):
		        counts["fallback"] += 1
		        return original_fallback(*args, **kwargs)
		    mcp_server._run_boss_async = boundary
		    mcp_server._serialize_tool_result = serializer
		    mcp_server.serialization_failure_envelope = fallback
		    result = asyncio.run(mcp_server.call_tool(None, CallToolRequestParams(name="boss_status", arguments={})))
		    assert isinstance(result, CallToolResult) and isinstance(result.content[0], TextContent)
		    result.model_dump_json()
		    def reject(value):
		        raise ValueError(value)
		    wire = json.loads(result.content[0].text, parse_constant=reject)
		    if not degraded:
		        assert result.content[0].text == json.dumps(parsed, ensure_ascii=False, indent=2, allow_nan=False)
		    rows.append({"wire": wire, "counts": counts, "is_error": result.is_error, "depth": depth})
		print(json.dumps(rows))
		"""
	)
	root = Path(__file__).resolve().parents[1]
	env = dict(os.environ)
	env["PYTHONPATH"] = str(root / "src")
	completed = subprocess.run([sys.executable, "-c", probe, case], capture_output=True, text=True, timeout=60, env=env)
	assert completed.returncode == 0, completed.stderr
	normal, degraded = json.loads(completed.stdout)
	assert normal["counts"] == {"boundary": 1, "serializer": 1, "fallback": 0}
	assert degraded["counts"] == {"boundary": 1, "serializer": 1, "fallback": 1}
	assert normal["is_error"] is (case != "success")
	wire = degraded["wire"]
	assert set(wire) == {"ok", "schema_version", "command", "data", "pagination", "error", "hints"}
	assert wire["schema_version"] == "2.0" and wire["command"] == "status"
	assert wire["ok"] is False and degraded["is_error"] is True
	assert wire["error"]["code"] == "INTERNAL_ERROR"
	expected = {
		"action-default": {"outcome_unknown": False, "replay_safe": False},
		"local-default": {"outcome_unknown": False, "replay_safe": False},
		"action-override": {"outcome_unknown": False, "replay_safe": True, "request_sent": False},
		"local-override": {"outcome_unknown": False, "replay_safe": True, "request_sent": False},
		"network-unsent": {"request_sent": False},
		"invalid-markers": {"outcome_unknown": False},
	}.get(case, {})
	assert wire["error"].get("details", {}) == expected
	assert all(type(value) is bool for value in wire["error"].get("details", {}).values())


# ── 空标签（Issue #1376） ─────────────────────────────────────────


def test_boss_mark_schema_rejects_empty_tag() -> None:
	tool = next(item for item in TOOLS if item.name == "boss_mark")
	tag = tool.input_schema["properties"]["tag"]
	assert tag["minLength"] == 1


@pytest.mark.parametrize("label", ["", " ", "\t"], ids=["empty", "space", "tab"])
def test_resolve_label_rejects_blank_input(label: str) -> None:
	with pytest.raises(click.BadParameter) as exc_info:
		_resolve_label(label)
	message = str(exc_info.value)
	assert "标签不能为空" in message
	# 与既有「未知标签」诊断一样列出可用标签，Agent 能直接改正。
	assert "新招呼" in message


@patch("boss_agent_cli.commands.mark.get_platform_instance")
@patch("boss_agent_cli.commands.mark.AuthManager")
def test_mark_empty_label_returns_invalid_param_without_platform(
	mock_auth_cls: MagicMock, mock_platform_cls: MagicMock, tmp_path: Path,
) -> None:
	"""``mark <uid> --label ""`` 必须在触达平台之前返回 INVALID_PARAM。"""
	result = CliRunner().invoke(
		cli, ["--data-dir", str(tmp_path), "mark", "sec_001", "--label", ""]
	)

	assert result.exit_code == 1, result.output
	payload = json.loads(result.output)
	assert payload["ok"] is False
	assert payload["error"]["code"] == "INVALID_PARAM"
	assert "标签不能为空" in payload["error"]["message"]
	mock_platform_cls.assert_not_called()


def test_boss_mark_empty_tag_call_tool_returns_invalid_param(
	monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
	"""MCP ``boss_mark`` 传空 ``tag`` 时，CLI 的 INVALID_PARAM 原样回到 Agent。"""
	from boss_agent_cli.commands import mark as mark_cmd_module

	_patch_result_types(monkeypatch)
	platform_calls: list[tuple[Any, Any]] = []

	def unexpected_platform(*args: Any, **kwargs: Any) -> Any:
		platform_calls.append((args, kwargs))
		raise AssertionError("空标签不应触达平台")

	monkeypatch.setattr(mark_cmd_module, "AuthManager", MagicMock())
	monkeypatch.setattr(mark_cmd_module, "get_platform_instance", unexpected_platform)

	async def fake_run(*args: str, **kwargs: Any) -> dict[str, Any]:
		completed = CliRunner().invoke(
			cli, ["--data-dir", str(tmp_path), *args]
		)
		return json.loads(completed.output)

	monkeypatch.setattr(mcp_server, "_run_boss_async", fake_run)

	result = asyncio.run(
		mcp_server.call_tool(
			None,
			SimpleNamespace(
				name="boss_mark", arguments={"security_id": "sec_001", "tag": ""}
			),
		)
	)

	payload = json.loads(result.content[0].text)
	assert payload["ok"] is False
	assert payload["error"]["code"] == "INVALID_PARAM"
	assert result.is_error is True
	assert platform_calls == []


# ── 显式空输出路径（Issue #1377） ─────────────────────────────────


@pytest.mark.parametrize(
	("tool_name", "arguments", "expected"),
	[
		(
			"boss_digest",
			{"format": "md", "output": ""},
			["digest", "--format", "md", "-o", ""],
		),
		(
			"boss_stats",
			{"format": "html", "output_file": ""},
			["stats", "--format", "html", "--output", ""],
		),
		(
			"boss_chat",
			{"format": "md", "output_file": ""},
			["chat", "--export", "md", "--output", ""],
		),
		(
			"boss_export",
			{"query": "python", "format": "md", "output_file": ""},
			["export", "python", "--format", "md", "-o", ""],
		),
	],
	ids=["digest-output", "stats-output-file", "chat", "export"],
)
def test_empty_output_path_reaches_cli_verbatim(
	tool_name: str, arguments: dict[str, Any], expected: list[str],
) -> None:
	"""显式空串的输出路径必须留在 argv 里，让 CLI 自己给出错误信封。

	chat / export 的 ``-o ""`` 也不再按未传处理：CLI 会对空路径返回
	``INVALID_PARAM``，映射层丢弃空串会让 MCP 调用方以为文件已写出（Issue #1501）。
	"""
	assert _build_args(tool_name, arguments) == expected


def test_stats_empty_output_call_tool_returns_error_without_file(
	monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
	"""``boss_stats`` 空输出路径不再返回 ok=true：CLI 写盘失败并给出错误信封。"""
	_patch_result_types(monkeypatch)
	captured: dict[str, Any] = {}
	workdir = tmp_path / "cwd"
	workdir.mkdir()
	monkeypatch.chdir(workdir)

	async def fake_run(*args: str, **kwargs: Any) -> dict[str, Any]:
		captured["args"] = args
		completed = CliRunner().invoke(
			cli, ["--data-dir", str(tmp_path), *args]
		)
		captured["files"] = sorted(path.name for path in Path.cwd().iterdir())
		return json.loads(completed.output)

	monkeypatch.setattr(mcp_server, "_run_boss_async", fake_run)

	result = asyncio.run(
		mcp_server.call_tool(
			None,
			SimpleNamespace(
				name="boss_stats",
				arguments={"format": "html", "output_file": ""},
			),
		)
	)

	assert captured["args"] == ("stats", "--format", "html", "--output", "")
	payload = json.loads(result.content[0].text)
	assert payload["ok"] is False
	assert result.is_error is True
	assert captured["files"] == []


@pytest.mark.parametrize(("code", "details", "expected"), [
	("ACTION_UNCONFIRMED", {"request_sent": True},
	 {"request_sent": True, "outcome_unknown": True, "replay_safe": False}),
	("LOCAL_STATE_WRITE_FAILED", {"replay_safe": "false"}, {"replay_safe": False}),
	("NETWORK_ERROR", {"request_sent": False}, {"request_sent": False}),
	("ACTION_UNCONFIRMED", {"outcome_unknown": False, "replay_safe": True},
	 {"outcome_unknown": False, "replay_safe": True}),
	("INVALID_PARAM", {"request_sent": 1, "outcome_unknown": "false", "replay_safe": 0}, {}),
])
def test_serialization_failure_preserves_boolean_evidence(code, details, expected) -> None:
	from boss_agent_cli.cli_operation import identity_for_name
	from boss_agent_cli.output import envelope_error
	from boss_agent_cli.services.operation_identity import operation_scope

	with operation_scope(identity_for_name("status")):
		wire = envelope_error("status", code=code, message="合成错误", details=details, hints={"bad": b"x"})
		payload = {"ok": False, "command": "status", "error": {"code": code, "details": details}, "hints": b"x"}
		mcp_wire, final_ok, structured = mcp_server._serialize_tool_result(payload)
	assert final_ok is False
	parsed_structured = _strict_json_loads(json.dumps(structured, ensure_ascii=False, allow_nan=False))
	assert parsed_structured == _strict_json_loads(mcp_wire)
	for text in (wire, mcp_wire):
		parsed = _strict_json_loads(text)
		assert (parsed["ok"], parsed["command"], parsed["schema_version"]) == (False, "status", "2.0")
		assert parsed["error"]["code"] == "INTERNAL_ERROR"
		assert parsed["error"].get("details", {}) == expected
		assert all(type(v) is bool for v in parsed["error"].get("details", {}).values())
		assert parsed["hints"] is None
