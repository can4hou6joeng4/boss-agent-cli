"""模型上下文协议服务测试 — 覆盖工具定义、参数构建和调用逻辑。"""
import asyncio
import inspect
import json
import re
import signal
import subprocess
import sys
import types
from pathlib import Path
from unittest.mock import patch, MagicMock

import click
import pytest
from click.testing import CliRunner


# 只有在未安装 mcp extra 时（未 `pip install .[mcp]`）才用轻量替身，让 server.py 可导入。
# 装了真 SDK 就直接用真的，绝不注入替身：无条件 sys.modules.setdefault 会在全局抢占
# mcp.*，让同批次里 `from mcp.types import CallToolRequestParams` 的测试拿到没有 .arguments
# 的假类型，制造与产品无关的假红灯（Issue #3625）。此惯例与 tests/test_agent_docs.py
# 的 _load_mcp_tools 一致——真 SDK 优先，替身仅在 ImportError 时兜底，不产生全局污染。
try:
	import mcp.server.stdio  # noqa: F401
	import mcp.types  # noqa: F401
except ImportError:
	_mcp_mock = types.ModuleType("mcp")
	_mcp_server = types.ModuleType("mcp.server")
	_mcp_stdio = types.ModuleType("mcp.server.stdio")
	_mcp_types = types.ModuleType("mcp.types")
	_mcp_server.Server = MagicMock()
	_mcp_stdio.stdio_server = MagicMock()
	_mcp_types.TextContent = MagicMock()
	_mcp_types.Tool = type("Tool", (), {"__init__": lambda self, **kw: self.__dict__.update(kw)})
	_mcp_types.ToolAnnotations = type(
		"ToolAnnotations", (), {"__init__": lambda self, **kw: self.__dict__.update(kw)}
	)
	# mcp 2.x 的 handler 收 (ctx, params) 并返回 Result 对象，故 mcp_server 还需要这四个类型。
	# 用能接受任意关键字的轻量替身即可——本文件不断言它们的行为，只需让 import 成立。
	for _name in ("CallToolRequestParams", "CallToolResult", "ListToolsResult", "PaginatedRequestParams"):
		setattr(_mcp_types, _name, type(_name, (), {"__init__": lambda self, **kw: self.__dict__.update(kw)}))
	_mcp_mock.server = _mcp_server
	_mcp_mock.types = _mcp_types

	sys.modules.setdefault("mcp", _mcp_mock)
	sys.modules.setdefault("mcp.server", _mcp_server)
	sys.modules.setdefault("mcp.server.stdio", _mcp_stdio)
	sys.modules.setdefault("mcp.types", _mcp_types)

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "mcp-server"))
import server  # noqa: E402
from server import (  # noqa: E402
	SERVER_INSTRUCTIONS,
	TOOLS,
	_build_args,
	_configure_boss_invocation,
	_compliance_command_for_tool,
	_LOW_RISK_BLOCKED_TOOLS,
	_tool_availability,
	_parse_cli_args,
	_run_boss,
	_run_http_server,
	_run_sse_server,
	run,
)
from boss_agent_cli.schema.availability import inject_availability  # noqa: E402
from boss_agent_cli.schema.data import SCHEMA_DATA  # noqa: E402
from boss_agent_cli.schema.formats import format_mcp_tools  # noqa: E402
from boss_agent_cli.mcp_tools import _decorate_tool_descriptions  # noqa: E402
from boss_agent_cli.compliance import low_risk_blocked_commands  # noqa: E402
from boss_agent_cli.main import cli  # noqa: E402


ROOT = Path(__file__).resolve().parents[1]
_ENVELOPE_KEYS = {"ok", "schema_version", "command", "data", "pagination", "error", "hints"}


def _read(path: str) -> str:
	return (ROOT / path).read_text(encoding="utf-8")


def _placeholder_value(schema: dict) -> object:
	if "default" in schema:
		return schema["default"]
	if schema.get("enum"):
		return schema["enum"][0]
	if schema.get("type") == "integer":
		return 1
	if schema.get("type") == "boolean":
		return False
	if schema.get("type") == "array":
		item_schema = schema.get("items") or {}
		return [_placeholder_value(item_schema)]
	return "placeholder"


def _required_arguments(tool) -> dict[str, object]:
	properties = tool.input_schema.get("properties", {})
	return {
		name: _placeholder_value(properties.get(name, {}))
		for name in tool.input_schema.get("required", [])
	}


# ── 工具定义完整性 ──────────────────────────────────────────────────


def test_tools_not_empty():
	"""工具列表不应为空。"""
	assert len(TOOLS) > 0


def test_all_tools_have_name_and_description():
	"""每个工具都应有名称和描述。"""
	for tool in TOOLS:
		assert tool.name, "工具缺少名称"
		assert tool.description, f"{tool.name} 缺少描述"


# JSON Schema 规范定义的全部合法 type 值。注意没有 "int"——那是 Python 的写法，
# 严格的 MCP 宿主会拒绝或误处理这样的参数 schema。
_JSON_SCHEMA_TYPES = frozenset({"null", "boolean", "object", "array", "number", "string", "integer"})


def test_all_tool_parameter_types_are_valid_json_schema():
	"""参数 type 必须是 JSON Schema 合法值。

	曾出现 `boss_favorites_list.page` 写成 `"int"`（其余 105 个参数都写对了）。
	这类笔误不会让任何现有测试变红，却会让严格校验 schema 的 MCP 宿主拒掉该工具。
	"""
	invalid = []
	for tool in TOOLS:
		for name, spec in (tool.input_schema or {}).get("properties", {}).items():
			declared = spec.get("type")
			if declared is not None and declared not in _JSON_SCHEMA_TYPES:
				invalid.append(f"{tool.name}.{name} = {declared!r}")
	assert not invalid, "非法的 JSON Schema type：\n" + "\n".join(invalid)


def test_all_tool_parameters_are_described_for_agents():
	"""每个参数都要有 description——Agent 靠它决定传什么值。"""
	missing = [
		f"{tool.name}.{name}"
		for tool in TOOLS
		for name, spec in (tool.input_schema or {}).get("properties", {}).items()
		if not spec.get("description")
	]
	assert not missing, "参数缺少 description：\n" + "\n".join(missing)


def test_all_tool_schemas_are_well_formed_objects():
	"""顶层必须是 object、required 只能引用已声明的属性、array 必须带 items。"""
	problems = []
	for tool in TOOLS:
		schema = tool.input_schema or {}
		properties = schema.get("properties", {})
		if schema.get("type") != "object":
			problems.append(f"{tool.name}: 顶层 type 应为 object，实际 {schema.get('type')!r}")
		for name in schema.get("required", []):
			if name not in properties:
				problems.append(f"{tool.name}: required 引用了未声明的属性 {name!r}")
		for name, spec in properties.items():
			if spec.get("type") == "array" and "items" not in spec:
				problems.append(f"{tool.name}.{name}: array 缺少 items")
	assert not problems, "工具 schema 结构问题：\n" + "\n".join(problems)


def test_every_tool_schema_rejects_unknown_top_level_arguments():
	"""inputSchema 必须与 call_tool 的未知参数拒绝保持一致。

	服务端在 #776 之后会拒绝 inputSchema 之外的顶层参数；schema 不声明
	additionalProperties: false 时，客户端按 schema 校验不会拦下拼错的参数，
	Agent 只能通过一次失败的调用才知道契约。
	"""
	missing = [
		tool.name
		for tool in TOOLS
		if (tool.input_schema or {}).get("additionalProperties") is not False
	]
	assert not missing, "工具 schema 未声明 additionalProperties: false：\n" + "\n".join(missing)


def test_nested_tool_objects_are_not_marked_strict():
	"""只约束顶层：wizard 的 inputs 由各 goal 自行解释，不能误标为封闭对象。"""
	wizard = next(t for t in TOOLS if t.name == "boss_wizard")
	assert "additionalProperties" not in wizard.input_schema["properties"]["inputs"]


def test_candidate_tool_description_includes_availability():
	search = next(t for t in TOOLS if t.name == "boss_search")
	assert "可用性:" in search.description
	assert search.description.count("可用性:") == 1
	assert "可用性: 可用性:" not in search.description
	assert "roles=candidate" in search.description
	assert "zhilian" not in search.description
	assert "zhipin" in search.description


def test_recruiter_tool_description_includes_availability():
	tool = next(t for t in TOOLS if t.name == "boss_hr_jobs")
	assert "可用性:" in tool.description
	assert tool.description.count("可用性:") == 1
	assert "可用性: 可用性:" not in tool.description
	assert "roles=recruiter" in tool.description
	assert "zhipin-recruiter" in tool.description


def test_no_tool_description_repeats_availability_prefix():
	"""可用性前缀由 availability_note 自带，装饰时不能再拼一次。"""
	broken = [tool.name for tool in TOOLS if "可用性: 可用性:" in tool.description]
	assert not broken, "可用性前缀重复：" + ", ".join(broken)


def test_decorate_tool_descriptions_is_idempotent():
	"""兼容入口重复调用不得叠加可用性说明。"""
	before = {tool.name: tool.description for tool in TOOLS}
	_decorate_tool_descriptions()
	assert {tool.name: tool.description for tool in TOOLS} == before


def test_all_tools_have_input_schema():
	"""每个工具都应有输入模式定义。"""
	for tool in TOOLS:
		schema = tool.input_schema
		assert isinstance(schema, dict), f"{tool.name} 缺少输入模式"
		assert schema.get("type") == "object", f"{tool.name} 输入模式类型应为 object"


def test_exposed_tools_have_schema_availability_metadata():
	"""每个暴露的 MCP 工具都必须能回溯到 boss schema 可用性元数据。"""
	missing = [tool.name for tool in TOOLS if not _tool_availability(tool.name)]
	assert not missing


def test_tool_names_follow_convention():
	"""所有工具名应以 boss_ 开头。"""
	for tool in TOOLS:
		assert tool.name.startswith("boss_"), f"{tool.name} 不符合命名规范"


def test_required_tools_present():
	"""核心工具应存在。"""
	names = {t.name for t in TOOLS}
	required = {
		"boss_status", "boss_doctor", "boss_search", "boss_detail",
		"boss_me", "boss_cities",
		"boss_show", "boss_export", "boss_config", "boss_clean",
		"boss_stats", "boss_agent_run", "boss_agent_history", "boss_agent_review_approve",
		"boss_agent_review_reject", "boss_agent_stop", "boss_ai_reply",
		"boss_ai_interview_prep", "boss_ai_chat_coach",
		"boss_resume_list", "boss_resume_show",
		"boss_ai_analyze_jd", "boss_ai_optimize", "boss_ai_suggest",
		"boss_ai_fit",
		"boss_watch_list",
		"boss_preset_list", "boss_shortlist_list",
		"boss_shortlist_annotate", "boss_shortlist_compare",
		"boss_hr_jobs",
		"boss_hr_jobs_detail",
	}
	missing = required - names
	assert not missing, f"缺少核心工具: {missing}"


def test_call_tool_rejects_missing_required_arguments_for_every_tool(monkeypatch):
	"""schema 声明的 required 参数，漏传一律 INVALID_PARAM（Issue #960）。

	boss_config 的 action 曾在映射层私自默认成 list：schema 说 required、实现却
	补默认值，绕过客户端校验的调用拿到 ok:true 的全量配置。这条守卫逐工具漏传
	全部 required 参数，任何一处 schema/实现漂移都会在这里现形。
	"""
	from types import SimpleNamespace

	from boss_agent_cli import mcp_server
	from mcp.types import CallToolRequestParams

	monkeypatch.setattr(mcp_server, "TextContent", SimpleNamespace)
	monkeypatch.setattr(mcp_server, "CallToolResult", SimpleNamespace)

	async def fake_run(*args, **kwargs):
		raise AssertionError("required 漏传不应触达 CLI")

	monkeypatch.setattr(mcp_server, "_run_boss_async", fake_run)

	for tool in TOOLS:
		if not tool.input_schema.get("required"):
			continue
		result = asyncio.run(
			mcp_server.call_tool(None, CallToolRequestParams(name=tool.name, arguments={}))
		)
		payload = json.loads(result.content[0].text)
		assert result.is_error is True, f"{tool.name} 漏传 required 应返回工具错误"
		err = payload.get("error") or {}
		assert payload["ok"] is False, f"{tool.name} 漏传 required 不应成功"
		assert err.get("code") == "INVALID_PARAM", f"{tool.name}: {err.get('code')}"
		assert "缺少必填参数" in err.get("message", ""), f"{tool.name}: {err.get('message')}"


def test_crawl_tools_only_read_or_locally_shortlist_existing_runs():
	names = {tool.name for tool in TOOLS}
	assert {"boss_crawl_status", "boss_crawl_results", "boss_crawl_shortlist"} <= names
	assert not {"boss_crawl_start", "boss_crawl_resume", "boss_crawl_stop"} & names
	assert _build_args("boss_crawl_status", {"run_id": "run-1"}) == ["crawl", "status", "run-1"]
	assert _build_args("boss_crawl_results", {"run_id": "run-1", "page": 2, "detail_status": "pending"}) == [
		"crawl", "results", "run-1", "--page", "2", "--detail-status", "pending",
	]
	assert _build_args("boss_crawl_shortlist", {"run_id": "run-1", "selectors": ["csel_1"], "tags": "AI"}) == [
		"crawl", "shortlist", "run-1", "--selector", "csel_1", "--tags", "AI",
	]
	server_tools = {tool.name: tool.input_schema for tool in TOOLS if tool.name.startswith("boss_crawl_")}
	schema_tools = {
		tool["name"]: tool["inputSchema"]
		for tool in format_mcp_tools(inject_availability({
			"commands": dict(SCHEMA_DATA["commands"]),
			"supported_recruiter_platforms": [],
		}))
		if tool["name"].startswith("boss_crawl_")
	}
	assert server_tools == schema_tools


def test_tool_count():
	"""工具总数应与当前注册一致。"""
	assert len(TOOLS) == 92


def test_mcp_tool_count_matches_readme():
	content = _read("README.en.md")
	match = re.search(r"MCP server with (\d+) tools", content)
	assert match
	assert int(match.group(1)) == len(TOOLS)


def test_server_instructions_carry_doctrine():
	assert SERVER_INSTRUCTIONS
	assert "all implemented" in SERVER_INSTRUCTIONS
	assert "boss schema" in SERVER_INSTRUCTIONS
	assert "NOT_SUPPORTED" in SERVER_INSTRUCTIONS


def test_server_instructions_cover_hr_collect_consent_and_unknown_outcome():
	instructions = SERVER_INSTRUCTIONS

	assert "hr_collect" in instructions
	assert "For hr_collect, preview with dry_run" in instructions
	assert "explicit operator approval for that geek_id and security_id" in instructions
	assert "before setting yes=true" in instructions
	assert "favorite star" in instructions
	assert "official recommended-candidate detail page" in instructions
	assert "never retry automatically" in instructions
	assert "Do not call it while the automation stop switch is open" in instructions


def test_every_tool_maps_to_registered_command():
	registered_commands = set(cli.commands)
	for tool in TOOLS:
		arguments = _required_arguments(tool)
		args = _build_args(tool.name, arguments)
		assert args, tool.name
		assert args[0] in registered_commands, tool.name


def _resolve_click_command(argv: list[str]):
	"""沿 argv 走到最深一层的 Click 命令，返回 (命令, 名称, 剩余参数)。"""
	command = cli
	name = command.name
	remaining = list(argv)
	while isinstance(command, click.Group) and remaining and not remaining[0].startswith("-"):
		candidate = remaining[0]
		if candidate not in command.commands:
			break
		command = command.commands[candidate]
		name = candidate
		remaining = remaining[1:]
	return command, name, remaining


def test_every_tool_generated_argv_parses_on_click_tree():
	"""工具生成的 argv 必须能被 Click 实际解析，而不只是首个子命令名存在。

	boss_mark 曾把 CLI 的 `--label` 写成 `--tag`：只查 args[0] 的测试看不出问题，
	任何一次真实工具调用都会被 Click 以 NoSuchOption 拒绝。
	"""
	for tool in TOOLS:
		args = _build_args(tool.name, _required_arguments(tool))
		command, name, remaining = _resolve_click_command(args)
		try:
			command.make_context(name, remaining)
		except click.UsageError as exc:
			pytest.fail(f"{tool.name} 生成的 argv {args} 无法被 Click 解析：{exc}")


# 部分操作类型会要求额外参数；校验枚举值时补上，避免把条件必填误报成取值非法。
# action 的兼容参数随取值变化（Issue #1493）：`run_id` 只配 resume/status/stop，
# `key`/`value` 只配 get/set/reset，`job_id`/`page` 只配对应的 hr jobs 子命令。
_ACTION_ENUM_ARGS = {
	("boss_wizard", "run"): {"goal": "search"},
	("boss_wizard", "resume"): {"run_id": "run-1"},
	("boss_wizard", "status"): {"run_id": "run-1"},
	("boss_wizard", "stop"): {"run_id": "run-1"},
	("boss_hr_jobs", "list"): {"page": 2},
	("boss_hr_jobs", "online"): {"job_id": "job-1"},
	("boss_hr_jobs", "offline"): {"job_id": "job-1"},
	("boss_config", "list"): {},
	("boss_config", "get"): {"key": "platform"},
	("boss_config", "set"): {"key": "platform", "value": "zhipin"},
	("boss_config", "reset"): {"key": "platform"},
}


def _enum_test_arguments(tool, name, value):
	"""枚举取值对应的合法参数组合（action 取不同值时条件参数不同）。"""
	conditional = _ACTION_ENUM_ARGS.get((tool.name, value), {}) if name == "action" else {}
	return {
		**_required_arguments(tool),
		**conditional,
		name: value,
	}


def test_every_tool_enum_value_parses_on_click_tree():
	"""工具 schema 声明的每个枚举值都必须能被对应 CLI 接受。

	boss_me 曾把 `--section user` 写成 `info`：客户端按 schema 选第一个枚举值就会被
	Click 拒绝。只校验必填参数或首个枚举值都看不出这类漂移。
	"""
	for tool in TOOLS:
		properties = tool.input_schema.get("properties", {})
		for name, schema in properties.items():
			for value in schema.get("enum") or ():
				arguments = _enum_test_arguments(tool, name, value)
				args = _build_args(tool.name, arguments)
				command, command_name, remaining = _resolve_click_command(args)
				try:
					command.make_context(command_name, remaining)
				except click.UsageError as exc:
					pytest.fail(
						f"{tool.name}.{name}={value!r} 生成的 argv {args} 无法被 Click 解析：{exc}"
					)


@pytest.mark.parametrize("arguments", [[1, 2], "x", 3])
def test_call_tool_rejects_non_object_arguments(monkeypatch, arguments):
	"""非对象 arguments 也必须返回七键 INVALID_PARAM 信封。"""
	from types import SimpleNamespace

	from boss_agent_cli import mcp_server

	monkeypatch.setattr(mcp_server, "TextContent", SimpleNamespace)
	monkeypatch.setattr(mcp_server, "CallToolResult", SimpleNamespace)

	params = SimpleNamespace(name="boss_status", arguments=arguments)
	result = asyncio.run(mcp_server.call_tool(None, params))

	assert result.is_error is True
	payload = json.loads(result.content[0].text)
	assert payload["ok"] is False
	assert payload["command"] == "boss"
	assert payload["error"]["code"] == "INVALID_PARAM"
	assert payload["error"]["message"] == "arguments 必须是对象"


@pytest.mark.parametrize(
	("tool_name", "arguments", "missing"),
	[
		("boss_wizard", {"action": "status"}, "run_id"),
		("boss_hr_jobs", {"action": "offline"}, "job_id"),
		# action 在 boss_config 的 schema 里是 required（Issue #960）：映射层曾
		# 私自默认成 list，漏传拿到 ok:true 的全量配置，schema 契约形同虚设。
		("boss_config", {}, "action"),
	],
)
def test_call_tool_reports_missing_conditional_argument(monkeypatch, tool_name, arguments, missing):
	"""漏传条件必填参数时返回 INVALID_PARAM 工具错误，而不是 JSON-RPC 内部错误。"""
	from types import SimpleNamespace

	from boss_agent_cli import mcp_server
	from mcp.types import CallToolRequestParams

	# 本文件顶部的 mcp 替身只用来让 import 成立，TextContent 是 MagicMock 实例，
	# 调用它不会保留 kwargs；换成可读的轻量替身来断言结果形状。
	monkeypatch.setattr(mcp_server, "TextContent", SimpleNamespace)
	monkeypatch.setattr(mcp_server, "CallToolResult", SimpleNamespace)

	result = asyncio.run(mcp_server.call_tool(None, CallToolRequestParams(name=tool_name, arguments=arguments)))

	assert result.is_error is True
	payload = json.loads(result.content[0].text)
	assert payload["ok"] is False
	assert payload["error"]["code"] == "INVALID_PARAM"
	assert missing in payload["error"]["message"]
	assert payload["error"]["recoverable"] is False
	assert payload["error"]["recovery_action"] == "修正参数"


@pytest.mark.parametrize(
	("tool_name", "arguments"),
	[
		("boss_search", {}),
		("boss_export", {}),
		("boss_watch_run", {}),
		("boss_ai_resume_optimize", {"resume": "synthetic-resume", "jd_text": "synthetic-job-description", "job_id": "synthetic-job"}),
		("boss_ai_cover_letter", {"resume": "synthetic-resume", "jd_text": "synthetic-job-description", "job_id": "synthetic-job"}),
		("boss_shortlist_annotate", {"security_id": "synthetic-security", "job_id": "synthetic-job"}),
		("boss_wizard", {}),
		("boss_clean", {"pending_claims": "a" * 32, "all": True}),
		("boss_clean", {"pending_claims": "a" * 32, "days": 7}),
		("boss_clean", {"pending_claims": "a" * 32, "all": False, "days": 7}),
	],
)
def test_call_tool_rejects_schema_condition_failures_before_cli(monkeypatch, tool_name, arguments):
	"""组合 schema 约束失败时必须在 MCP 边界拒绝，不启动 CLI 子进程（Issue #2175）。"""
	from types import SimpleNamespace

	from boss_agent_cli import mcp_server
	from mcp.types import CallToolRequestParams

	monkeypatch.setattr(mcp_server, "TextContent", SimpleNamespace)
	monkeypatch.setattr(mcp_server, "CallToolResult", SimpleNamespace)

	async def fake_run(*args, **kwargs):
		raise AssertionError("schema 条件约束失败的参数不应触达 CLI")

	monkeypatch.setattr(mcp_server, "_run_boss_async", fake_run)

	result = asyncio.run(
		mcp_server.call_tool(None, CallToolRequestParams(name=tool_name, arguments=arguments))
	)

	payload = json.loads(result.content[0].text)
	assert result.is_error is True
	assert payload["ok"] is False
	assert payload["error"]["code"] == "INVALID_PARAM"
	assert "条件约束" in payload["error"]["message"]


@pytest.mark.parametrize(
	("arguments", "expected_args"),
	[
		({"pending_claims": "a" * 32}, ("clean", "--pending-claims", "a" * 32)),
		({"all": True}, ("clean", "--all")),
		({"days": 7}, ("clean", "--days", "7")),
	],
)
def test_call_tool_allows_valid_clean_argument_combinations(monkeypatch, arguments, expected_args):
	"""定向清理单独使用与 all/days 单独使用都必须到达 CLI 映射层。"""
	from types import SimpleNamespace

	from boss_agent_cli import mcp_server
	from mcp.types import CallToolRequestParams

	monkeypatch.setattr(mcp_server, "TextContent", SimpleNamespace)
	monkeypatch.setattr(mcp_server, "CallToolResult", SimpleNamespace)

	seen: list[tuple[str, ...]] = []

	async def fake_run(*args, **kwargs):
		seen.append(args)
		return {"ok": True, "error": None}

	monkeypatch.setattr(mcp_server, "_run_boss_async", fake_run)

	result = asyncio.run(
		mcp_server.call_tool(None, CallToolRequestParams(name="boss_clean", arguments=arguments))
	)

	assert result.is_error is False
	assert seen == [expected_args]


@pytest.mark.parametrize(
	("arguments", "shown"),
	[
		({"action": "resum", "run_id": "run-1"}, "resum"),
		({"action": "STOP", "run_id": "run-1"}, "STOP"),
		({"action": ""}, "''"),
	],
)
def test_call_tool_rejects_unknown_wizard_action(monkeypatch, arguments, shown):
	"""未识别的 action 不能静默新建 workflow run（Issue #1002）。

	旧实现把 `resum` / `STOP` / 空串全落进 run 分支：调用方以为恢复或停止
	已生效，实际却新建了一次执行，`run_id` 也被丢弃。
	"""
	from types import SimpleNamespace

	from boss_agent_cli import mcp_server
	from mcp.types import CallToolRequestParams

	monkeypatch.setattr(mcp_server, "TextContent", SimpleNamespace)
	monkeypatch.setattr(mcp_server, "CallToolResult", SimpleNamespace)

	async def fake_run(*args, **kwargs):
		raise AssertionError("非法 action 不应触达 CLI")

	monkeypatch.setattr(mcp_server, "_run_boss_async", fake_run)

	result = asyncio.run(
		mcp_server.call_tool(None, CallToolRequestParams(name="boss_wizard", arguments=arguments))
	)

	assert result.is_error is True
	payload = json.loads(result.content[0].text)
	assert payload["ok"] is False
	assert payload["error"]["code"] == "INVALID_PARAM"
	# 入口按 inputSchema 的 enum 拒绝（Issue #2553）：非法 action 到不了映射层，
	# 错误信息直接给出全部合法取值。
	assert "参数无效" in payload["error"]["message"]
	assert shown in payload["error"]["message"]
	assert "run、resume、status、stop" in payload["error"]["message"]


@patch("server.subprocess.run")
def test_wizard_unknown_action_never_builds_run_payload(mock_run):
	"""映射层直接拒绝，不能退化成 `wizard --input-json`（Issue #1002）。"""
	with pytest.raises(ValueError, match="action 应为"):
		_build_args("boss_wizard", {"action": "resum", "run_id": "run-1", "goal": "daily_apply"})
	mock_run.assert_not_called()


@pytest.mark.parametrize(("ok", "expected"), [(True, False), (False, True)])
def test_call_tool_is_error_mirrors_envelope_ok(monkeypatch, ok, expected):
	"""CLI 返回 ok:false 时，工具结果必须标成 is_error，否则客户端会当成成功调用。"""
	from types import SimpleNamespace

	from boss_agent_cli import mcp_server
	from mcp.types import CallToolRequestParams

	monkeypatch.setattr(mcp_server, "TextContent", SimpleNamespace)
	monkeypatch.setattr(mcp_server, "CallToolResult", SimpleNamespace)

	async def fake_run(*args, **kwargs):
		return {"ok": ok, "error": None if ok else {"code": "AUTH_REQUIRED"}}

	monkeypatch.setattr(mcp_server, "_run_boss_async", fake_run)

	result = asyncio.run(mcp_server.call_tool(None, CallToolRequestParams(name="boss_status", arguments={})))

	assert result.is_error is expected
	assert result.structured_content == json.loads(result.content[0].text)
	assert json.loads(result.content[0].text)["ok"] is ok


def test_call_tool_rejects_unknown_arguments(monkeypatch):
	"""未知参数必须拒绝，不能被静默丢弃。

	`boss_apply` 的 schema 没有 `dry_run`，过去多传这个参数会被忽略并真实提交投递。
	"""
	from types import SimpleNamespace

	from boss_agent_cli import mcp_server
	from mcp.types import CallToolRequestParams

	monkeypatch.setattr(mcp_server, "TextContent", SimpleNamespace)
	monkeypatch.setattr(mcp_server, "CallToolResult", SimpleNamespace)

	async def fake_run(*args, **kwargs):
		raise AssertionError("未知参数不应触达 CLI")

	monkeypatch.setattr(mcp_server, "_run_boss_async", fake_run)

	result = asyncio.run(
		mcp_server.call_tool(
			None,
			CallToolRequestParams(
				name="boss_apply",
				arguments={"security_id": "s", "job_id": "j", "dry_run": True},
			),
		)
	)

	payload = json.loads(result.content[0].text)
	assert result.is_error is True
	assert payload["error"]["code"] == "INVALID_PARAM"
	assert result.structured_content == payload
	assert "dry_run" in payload["error"]["message"]


def test_call_tool_rejects_non_boolean_flags(monkeypatch):
	"""布尔参数传成字符串时必须拒绝，不能被 truthiness 静默改写。

	`_build_args` 对 `dry_run` 用 truthiness、对 `yes` 用 `is True`：传 `"true"`
	会同时丢掉预览与确认标志，写操作可能直接执行。
	"""
	from types import SimpleNamespace

	from boss_agent_cli import mcp_server
	from mcp.types import CallToolRequestParams

	monkeypatch.setattr(mcp_server, "TextContent", SimpleNamespace)
	monkeypatch.setattr(mcp_server, "CallToolResult", SimpleNamespace)

	async def fake_run(*args, **kwargs):
		raise AssertionError("类型错误不应触达 CLI")

	monkeypatch.setattr(mcp_server, "_run_boss_async", fake_run)

	base = {
		"geek_id": "g",
		"job_id": "j",
		"expect_id": "e",
		"lid": "l",
		"security_id": "s",
		"message": "m",
	}
	for field in ("dry_run", "yes"):
		result = asyncio.run(
			mcp_server.call_tool(
				None,
				CallToolRequestParams(name="boss_hr_greet", arguments={**base, field: "true"}),
			)
		)
		payload = json.loads(result.content[0].text)
		assert result.is_error is True
		assert payload["error"]["code"] == "INVALID_PARAM"
		assert field in payload["error"]["message"]
		assert "boolean" in payload["error"]["message"]


def test_call_tool_accepts_boolean_flags(monkeypatch):
	"""布尔标志仍按原样翻译成 CLI 选项。"""
	from types import SimpleNamespace

	from boss_agent_cli import mcp_server
	from mcp.types import CallToolRequestParams

	monkeypatch.setattr(mcp_server, "TextContent", SimpleNamespace)
	monkeypatch.setattr(mcp_server, "CallToolResult", SimpleNamespace)

	seen: list[tuple[str, ...]] = []

	async def fake_run(*args, **kwargs):
		seen.append(args)
		return {"ok": True, "error": None}

	monkeypatch.setattr(mcp_server, "_run_boss_async", fake_run)

	arguments = {
		"geek_id": "g",
		"job_id": "j",
		"expect_id": "e",
		"lid": "l",
		"security_id": "s",
		"message": "m",
		"dry_run": True,
		"yes": True,
	}
	result = asyncio.run(
		mcp_server.call_tool(None, CallToolRequestParams(name="boss_hr_greet", arguments=arguments))
	)

	assert result.is_error is False
	assert seen == [
		(
			"hr",
			"greet",
			"--geek-id",
			"g",
			"--job-id",
			"j",
			"--expect-id",
			"e",
			"--lid",
			"l",
			"--security-id",
			"s",
			"--message",
			"m",
			"--yes",
			"--dry-run",
		)
	]


def test_call_tool_rejects_unknown_tool_name(monkeypatch):
	"""未知工具名直接返回 INVALID_PARAM，而不是执行 `boss <name>`。"""
	from types import SimpleNamespace

	from boss_agent_cli import mcp_server
	from mcp.types import CallToolRequestParams

	monkeypatch.setattr(mcp_server, "TextContent", SimpleNamespace)
	monkeypatch.setattr(mcp_server, "CallToolResult", SimpleNamespace)

	async def fake_run(*args, **kwargs):
		raise AssertionError("未知工具不应触达 CLI")

	monkeypatch.setattr(mcp_server, "_run_boss_async", fake_run)

	result = asyncio.run(
		mcp_server.call_tool(None, CallToolRequestParams(name="boss_no_such_tool", arguments={}))
	)

	payload = json.loads(result.content[0].text)
	assert result.is_error is True
	assert payload["error"]["code"] == "INVALID_PARAM"
	assert "未知工具" in payload["error"]["message"]
	assert "tools/list" in payload["error"]["message"]


def test_search_tool_requires_query_or_alternative_source():
	"""query / url / preset 至少给一个（Issue #1648）。"""
	search = next(t for t in TOOLS if t.name == "boss_search")
	alternatives = {item["required"][0] for item in search.input_schema.get("anyOf", [])}
	assert {"query", "url", "preset"} <= alternatives


def test_all_implemented_tools_are_exposed():
	"""历史模式不再从 MCP 目录隐藏已实现工具。"""
	names = {t.name for t in TOOLS}
	assert {
		"boss_greet",
		"boss_batch_greet",
		"boss_chat",
		"boss_pipeline",
		"boss_watch_run",
		"boss_hr_candidates",
		"boss_hr_reply",
	} <= names


def test_legacy_blocked_tool_export_is_empty():
	"""保留旧导出符号，但开放策略下不能过滤任何工具。"""
	assert low_risk_blocked_commands() == set()
	assert _LOW_RISK_BLOCKED_TOOLS == set()
	assert _compliance_command_for_tool("boss_hr_exchange") == "recruiter-resume"
	assert _compliance_command_for_tool("boss_watch_run") == "watch-run"


def test_low_risk_blocked_tools_match_schema_blocked_commands():
	"""历史 MCP 和 schema 阻断集合在开放策略下均为空。"""
	blocked_commands = low_risk_blocked_commands()
	assert {
		_compliance_command_for_tool(tool_name)
		for tool_name in _LOW_RISK_BLOCKED_TOOLS
	} <= blocked_commands


def test_no_exposed_tool_maps_to_schema_blocked_command():
	"""开放后的 MCP 工具不映射到任何模式阻断命令。"""
	blocked_commands = low_risk_blocked_commands()
	leaked = [
		tool.name
		for tool in TOOLS
		if _compliance_command_for_tool(tool.name) in blocked_commands
	]
	assert not leaked


# ── 参数构建 ────────────────────────────────────────────────────────


def test_build_args_status():
	"""无参数命令应只返回命令名。"""
	assert _build_args("boss_status", {}) == ["status"]


def test_build_args_status_forwards_live():
	"""--live 会发一次只读在线验证请求，显式传 true 才下发。"""
	assert _build_args("boss_status", {"live": True}) == ["status", "--live"]
	assert _build_args("boss_status", {"live": False}) == ["status"]


def test_build_args_wizard_run_and_controls():
	args = _build_args("boss_wizard", {
		"role": "candidate",
		"platform": "zhipin",
		"goal": "job_search",
		"inputs": {"query": "Python"},
		"max_retries": 2,
	})
	assert args[:2] == ["wizard", "--input-json"]
	assert json.loads(args[2]) == {
		"role": "candidate",
		"platform": "zhipin",
		"goal": "job_search",
		"inputs": {"query": "Python"},
	}
	assert args[3:] == ["--max-retries", "2"]
	assert _build_args("boss_wizard", {"action": "status", "run_id": "run-1"}) == [
		"wizard", "--status", "run-1",
	]
	assert _build_args("boss_wizard", {"action": "resume", "run_id": "run-1", "timeout": 30}) == [
		"wizard", "--resume", "run-1", "--timeout", "30",
	]
	assert _build_args("boss_wizard", {"action": "stop", "run_id": "run-1"}) == [
		"wizard", "--stop", "run-1",
	]


def test_build_args_doctor():
	assert _build_args("boss_doctor", {}) == ["doctor"]


def test_build_args_cities():
	assert _build_args("boss_cities", {}) == ["cities"]


def test_build_args_interviews():
	assert _build_args("boss_interviews", {}) == ["interviews"]


def test_build_args_history():
	assert _build_args("boss_history", {}) == ["history"]


def test_build_args_history_forwards_page():
	assert _build_args("boss_history", {"page": 3}) == ["history", "--page", "3"]


def test_build_args_history_forwards_explicit_zero_page():
	"""page=0 原样下发，由 CLI 的 IntRange(1) 拒绝，不静默换成第 1 页。"""
	assert _build_args("boss_history", {"page": 0}) == ["history", "--page", "0"]


def test_build_args_search_basic():
	"""搜索只传 query 时应返回最小参数。"""
	args = _build_args("boss_search", {"query": "python"})
	assert args == ["search", "python"]


def test_build_args_search_with_options():
	"""搜索传多个选项时应正确拼接。"""
	args = _build_args("boss_search", {
		"query": "golang",
		"city": "北京",
		"salary": "20-40K",
		"page": 2,
	})
	assert "search" in args
	assert "golang" in args
	assert "--city" in args
	assert "北京" in args
	assert "--salary" in args
	assert "20-40K" in args
	assert "--page" in args
	assert "2" in args


def test_build_args_search_with_score_sort():
	args = _build_args("boss_search", {"query": "python", "sort": "score"})
	assert args == ["search", "python", "--sort", "score"]


def test_build_args_search_forwards_industry_scale_stage_job_type():
	"""CLI 已支持的筛选参数必须都能从 MCP 透传，否则 Agent 只能加大结果集再自行过滤。"""
	args = _build_args("boss_search", {
		"query": "golang",
		"industry": "互联网",
		"scale": "100-499人",
		"stage": "A轮",
		"job_type": "全职",
		"welfare": "双休",
		"active": "online",
	})
	assert args == [
		"search", "golang",
		"--industry", "互联网",
		"--scale", "100-499人",
		"--stage", "A轮",
		"--welfare", "双休",
		"--active", "online",
		"--job-type", "全职",
	]


def test_build_args_search_forwards_cache_and_score_flags():
	args = _build_args("boss_search", {"query": "python", "no_cache": True, "with_score": True})
	assert args == ["search", "python", "--no-cache", "--with-score"]


def test_build_args_search_forwards_empty_filter_and_drops_null():
	"""显式空串是「关闭该项筛选」信号，null 仍等价于未传（Issue #2023）。"""
	args = _build_args("boss_search", {"query": "java", "city": "", "salary": None})
	assert args == ["search", "java", "--city", ""]
	assert "--salary" not in args


def test_build_args_search_forwards_empty_query_verbatim():
	"""schema 里 query 是 required，空串原样下发（Issue #958）。

	CLI 把纯空白关键词归为 None 后报「未提供 query，请传入搜索关键词、--preset
	或 --url」；这里钉住映射层不下场改写——至少 argv 必须如实反映 Agent 传了
	空 query，而不是把它化装成没传。
	"""
	assert _build_args("boss_search", {"query": ""}) == ["search", ""]


def test_build_args_recommend_no_page():
	args = _build_args("boss_recommend", {})
	assert args == ["recommend"]


def test_build_args_recommend_with_page():
	args = _build_args("boss_recommend", {"page": 3})
	assert args == ["recommend", "--page", "3"]


def test_build_args_recommend_forwards_with_score():
	args = _build_args("boss_recommend", {"page": 3, "with_score": True})
	assert args == ["recommend", "--page", "3", "--with-score"]


def test_build_args_detail_basic():
	args = _build_args("boss_detail", {"security_id": "abc123"})
	assert args == ["detail", "abc123"]


def test_build_args_detail_with_job_id():
	args = _build_args("boss_detail", {"security_id": "abc", "job_id": "j456"})
	assert "--job-id" in args
	assert "j456" in args


def test_build_args_detail_with_lid():
	args = _build_args("boss_detail", {"security_id": "abc", "lid": "lid-1"})
	assert args == ["detail", "abc", "--lid", "lid-1"]


def test_build_args_greet():
	args = _build_args("boss_greet", {"security_id": "s1", "job_id": "j1"})
	assert args == ["greet", "s1", "j1"]


def test_build_args_greet_forwards_message():
	"""自定义招呼语必须落到 --message；空串原样下发交给 CLI 拒绝（Issue #2615）。"""
	args = _build_args("boss_greet", {"security_id": "s1", "job_id": "j1", "message": "您好"})
	assert args == ["greet", "s1", "j1", "--message", "您好"]
	assert _build_args("boss_greet", {"security_id": "s1", "job_id": "j1", "message": ""}) == [
		"greet",
		"s1",
		"j1",
		"--message",
		"",
	]


def test_build_args_chat_no_options():
	args = _build_args("boss_chat", {})
	assert args == ["chat"]


def test_build_args_chat_with_all_options():
	args = _build_args("boss_chat", {"from_who": "boss", "days": 7, "page": 2})
	assert "--from" in args
	assert "boss" in args
	assert "--days" in args
	assert "7" in args
	assert "--page" in args


def test_build_args_chat_forwards_export_options():
	"""导出走 CLI 的 --export / --output，MCP 侧用 format / output_file 命名。"""
	args = _build_args("boss_chat", {"format": "md", "output_file": "/tmp/chat.md"})
	assert args == ["chat", "--export", "md", "--output", "/tmp/chat.md"]


def test_build_args_me_no_section():
	args = _build_args("boss_me", {})
	assert args == ["me"]


def test_build_args_me_with_section():
	args = _build_args("boss_me", {"section": "resume"})
	assert args == ["me", "--section", "resume"]


def test_build_args_me_forwards_deliver_page():
	assert _build_args("boss_me", {"section": "deliver", "deliver_page": 2}) == [
		"me", "--section", "deliver", "--deliver-page", "2",
	]


# ── 新增工具参数构建 ────────────────────────────────────────────────


def test_build_args_chatmsg():
	args = _build_args("boss_chatmsg", {"security_id": "s1", "page": 2})
	assert args == ["chatmsg", "s1", "--page", "2"]


def test_build_args_chatmsg_raw():
	args = _build_args("boss_chatmsg", {"security_id": "s1", "page": 2, "count": 50, "raw": True})
	assert args == ["chatmsg", "s1", "--page", "2", "--count", "50", "--raw"]


def test_build_args_chat_summary():
	args = _build_args("boss_chat_summary", {"security_id": "s1"})
	assert args == ["chat-summary", "s1"]


def test_build_args_chat_summary_forwards_paging():
	"""摘要也读聊天记录，页码与条数决定请求预算与上下文长度。"""
	args = _build_args("boss_chat_summary", {"security_id": "s1", "page": 2, "count": 50})
	assert args == ["chat-summary", "s1", "--page", "2", "--count", "50"]


def test_build_args_mark():
	"""MCP 参数名是 tag，CLI 选项名是 --label，映射必须落到真实选项上。"""
	args = _build_args("boss_mark", {"security_id": "s1", "tag": "收藏"})
	assert args == ["mark", "s1", "--label", "收藏"]


def test_build_args_mark_remove():
	args = _build_args("boss_mark", {"security_id": "s1", "tag": "收藏", "remove": True})
	assert "--remove" in args


def test_build_args_exchange():
	assert _build_args("boss_exchange", {"security_id": "s1"}) == ["exchange", "s1"]
	# 省略 type 与显式 phone 都等价于 CLI 默认值，不额外下发选项。
	assert _build_args("boss_exchange", {"security_id": "s1", "type": "phone"}) == ["exchange", "s1"]


def test_build_args_exchange_forwards_wechat():
	"""工具描述承诺「手机号或微信」，微信交换必须真的落到 --type（Issue #1200）。"""
	assert _build_args("boss_exchange", {"security_id": "s1", "type": "wechat"}) == [
		"exchange", "s1", "--type", "wechat",
	]


def test_build_args_exchange_empty_type_reaches_cli():
	# 空串是写错的取值：原样下发给 CLI 的 Choice 拒绝（Issue #982），不能化装成「没传」。
	assert _build_args("boss_exchange", {"security_id": "s1", "type": ""}) == [
		"exchange", "s1", "--type", "",
	]


def test_build_args_apply():
	assert _build_args("boss_apply", {"security_id": "s1", "job_id": "j1"}) == ["apply", "s1", "j1"]


def test_build_args_apply_forwards_lid():
	"""列表项访问上下文与 detail 的 lid 同口径：可选、空串按未传处理（Issue #1202）。"""
	args = _build_args("boss_apply", {"security_id": "s1", "job_id": "j1", "lid": "lid-1"})
	assert args == ["apply", "s1", "j1", "--lid", "lid-1"]
	assert _build_args("boss_apply", {"security_id": "s1", "job_id": "j1", "lid": ""}) == ["apply", "s1", "j1"]


def test_build_args_batch_greet():
	"""MCP 的 limit 要落到 CLI 的 --count，并按 schema 默认值显式下发。"""
	args = _build_args("boss_batch_greet", {"query": "python", "limit": 3, "dry_run": True})
	assert args == ["batch-greet", "python", "--count", "3", "--dry-run"]

	default_args = _build_args("boss_batch_greet", {"query": "python"})
	assert default_args == ["batch-greet", "python", "--count", "5"]


def test_build_args_batch_greet_forwards_filters():
	"""批量招呼必须能带全筛选条件：漏传会把范围放大到整页搜索结果。"""
	args = _build_args("boss_batch_greet", {
		"query": "golang",
		"city": "北京",
		"salary": "20-40K",
		"experience": "3-5年",
		"education": "本科",
		"industry": "电子商务",
		"scale": "100-499人",
		"stage": "A轮",
		"job_type": "全职",
	})
	assert args == [
		"batch-greet", "golang",
		"--city", "北京",
		"--salary", "20-40K",
		"--experience", "3-5年",
		"--education", "本科",
		"--industry", "电子商务",
		"--scale", "100-499人",
		"--stage", "A轮",
		"--job-type", "全职",
		"--count", "5",
	]


def test_build_args_show():
	assert _build_args("boss_show", {"number": 5}) == ["show", "5"]


def test_build_args_pipeline():
	assert _build_args("boss_pipeline", {}) == ["pipeline"]


def test_build_args_pipeline_forwards_days_stale():
	assert _build_args("boss_pipeline", {"days_stale": 7}) == ["pipeline", "--days-stale", "7"]


def test_build_args_follow_up():
	args = _build_args("boss_follow_up", {"days_stale": 7})
	assert args == ["follow-up", "--days-stale", "7"]


def test_build_args_digest():
	args = _build_args("boss_digest", {"days_stale": 5})
	assert args == ["digest", "--days-stale", "5"]


def test_build_args_digest_format_md():
	args = _build_args("boss_digest", {"format": "md"})
	assert args == ["digest", "--format", "md"]


def test_build_args_digest_format_md_with_output():
	args = _build_args("boss_digest", {"format": "md", "output": "/tmp/d.md"})
	assert args == ["digest", "--format", "md", "-o", "/tmp/d.md"]


def test_build_args_config_list():
	assert _build_args("boss_config", {"action": "list"}) == ["config", "list"]


def test_build_args_config_set():
	args = _build_args("boss_config", {"action": "set", "key": "log_level", "value": "debug"})
	assert args == ["config", "set", "log_level", "debug"]


def test_build_args_clean():
	args = _build_args("boss_clean", {"dry_run": True, "all": True})
	assert "clean" in args
	assert "--dry-run" in args
	assert "--all" in args


def test_build_args_clean_forwards_days():
	"""保留天数要能下发；显式 0 也必须原样交给 CLI，不能被真值判断丢掉。"""
	assert _build_args("boss_clean", {"days": 7}) == ["clean", "--days", "7"]
	assert _build_args("boss_clean", {"days": 0}) == ["clean", "--days", "0"]


# ── CLI 调用逻辑 ───────────────────────────────────────────────────


@patch("server.subprocess.run")
def test_run_boss_parses_json_output(mock_run, monkeypatch):
	"""正常 JSON 输出应被正确解析。"""
	# 默认入口在模块加载时解析成安装路径（Issue #2088）；这里固定裸名字，
	# 断言的是 subprocess 收到什么，而不是入口探测结果。
	monkeypatch.setattr(server._impl, "_BOSS_BIN", "boss")
	mock_run.return_value = MagicMock(
		stdout=json.dumps({
			"ok": True, "schema_version": "2.0", "command": "status", "data": {"status": "logged_in"},
			"pagination": None, "error": None, "hints": None,
		}),
		stderr="",
		returncode=0,
	)
	result = _run_boss("status")
	assert result["ok"] is True
	mock_run.assert_called_once()
	cmd = mock_run.call_args[0][0]
	assert cmd[0] == "boss"
	assert "--json" in cmd


@patch("server.subprocess.run")
def test_run_boss_handles_invalid_json(mock_run):
	"""非 JSON 输出应返回错误信封。"""
	mock_run.return_value = MagicMock(stdout="not json", stderr="some error")
	result = _run_boss("status")
	assert result["ok"] is False
	assert result["error"]["code"] == "CLI_ERROR"


@patch("server.subprocess.run")
def test_run_boss_handles_empty_output(mock_run):
	"""空输出应返回错误信封。"""
	mock_run.return_value = MagicMock(stdout="", stderr="command not found")
	result = _run_boss("status")
	assert result["ok"] is False
	assert "command not found" in result["error"]["message"]


@patch("server.subprocess.run")
def test_run_boss_passes_args(mock_run, monkeypatch):
	"""参数应正确传递给 subprocess。"""
	monkeypatch.setattr(server._impl, "_BOSS_BIN", "boss")
	mock_run.return_value = MagicMock(stdout='{"ok": true}', stderr="")
	_run_boss("search", "python", "--city", "北京")
	cmd = mock_run.call_args[0][0]
	assert cmd == ["boss", "--json", "search", "python", "--city", "北京"]


@patch("server.subprocess.run")
def test_run_boss_export_empty_url_reaches_cli_dedicated_error(mock_run, monkeypatch):
	"""`boss_export {"url": ""}` 要把 CLI 的专门诊断原样带回（Issue #958）。

	CLI 对 `export --url ""` 报「--url 的值不能为空」；映射层若用真值判断把
	空串吞掉，Agent 收到的是误导性的「未提供 query，请传入搜索关键词或 --url」。
	"""
	monkeypatch.setattr(server._impl, "_BOSS_BIN", "boss")
	empty_url_envelope = json.dumps(
		{
			"ok": False,
			"schema_version": "2.0",
			"command": "export",
			"data": None,
			"pagination": None,
			"error": {
				"code": "INVALID_PARAM",
				"message": "--url 的值不能为空",
				"recoverable": False,
				"recovery_action": "boss export <query> 或 boss export --url <搜索页URL>",
			},
			"hints": {"next_actions": []},
		},
		ensure_ascii=False,
	)
	mock_run.return_value = MagicMock(stdout=empty_url_envelope, stderr="", returncode=1)
	result = _run_boss("export", "--url", "")
	assert result["ok"] is False
	assert result["error"]["message"] == "--url 的值不能为空"
	# 子进程 argv 里空 url 必须原样存在，不能在映射层被丢弃
	cmd = mock_run.call_args[0][0]
	assert cmd == ["boss", "--json", "export", "--url", ""]


@patch("server.subprocess.run")
def test_run_boss_passes_configured_global_args_before_command(mock_run):
	"""MCP 宿主配置的全局参数应传给底层 boss CLI。"""
	mock_run.return_value = MagicMock(stdout='{"ok": true}', stderr="")
	_configure_boss_invocation(
		boss_bin="/opt/boss",
		data_dir="./.boss-agent",
		platform="zhipin",
		role="recruiter",
	)
	try:
		_run_boss("agent", "stats")
		cmd = mock_run.call_args[0][0]
		assert cmd == [
			"/opt/boss", "--json",
			"--data-dir", "./.boss-agent",
			"--platform", "zhipin",
			"--role", "recruiter",
			"agent", "stats",
		]
	finally:
		_configure_boss_invocation()


@patch("server.subprocess.run")
def test_run_boss_passes_browser_source_before_command(mock_run):
	"""--browser-source 与其他全局参数一样透传给底层 boss CLI，且位于子命令之前。"""
	mock_run.return_value = MagicMock(stdout='{"ok": true}', stderr="")
	_configure_boss_invocation(browser_source="stored-cookie")
	try:
		_run_boss("status")
		cmd = mock_run.call_args[0][0]
		assert cmd == ["boss", "--json", "--browser-source", "stored-cookie", "status"]
	finally:
		_configure_boss_invocation()


@pytest.mark.parametrize(
	"kwargs,expected_global_args",
	[
		({"data_dir": ""}, ["--data-dir", ""]),
		({"platform": ""}, ["--platform", ""]),
		({"role": ""}, ["--role", ""]),
		({"browser_source": ""}, ["--browser-source", ""]),
	],
)
@patch("server.subprocess.run")
def test_run_boss_forwards_explicit_empty_global_option(mock_run, kwargs, expected_global_args):
	"""显式空串是调用方的取值，不能在映射层被真值判断吞掉（Issue #1471）。

	空 ``--data-dir`` 若被丢弃，子进程会静默回落到 ``~/.boss-agent``；空平台 /
	角色 / 浏览器来源同理。原样进 argv，由 CLI 参数校验报 INVALID_PARAM。
	"""
	mock_run.return_value = MagicMock(stdout='{"ok": true}', stderr="")
	_configure_boss_invocation(**kwargs)
	try:
		_run_boss("status")
		cmd = mock_run.call_args[0][0]
		assert cmd == ["boss", "--json", *expected_global_args, "status"]
	finally:
		_configure_boss_invocation()


def test_run_keeps_explicit_empty_boss_bin(monkeypatch):
	"""run() 不能把显式空 --boss-bin 替换成默认值（Issue #1471）。"""
	from boss_agent_cli import mcp_server

	async def fake_main() -> None:
		return None

	def unexpected_default() -> str:
		raise AssertionError("显式空 --boss-bin 不应触发默认值探测")

	monkeypatch.setattr(mcp_server, "main", fake_main)
	monkeypatch.setattr(mcp_server, "_default_boss_bin", unexpected_default)
	try:
		mcp_server.run(["--boss-bin", ""])
		assert mcp_server._BOSS_BIN == ""
	finally:
		_configure_boss_invocation()


@patch("server.subprocess.run")
def test_run_boss_timeout(mock_run):
	"""应设置 120 秒超时。"""
	mock_run.return_value = MagicMock(stdout='{"ok": true}', stderr="")
	_run_boss("doctor")
	assert mock_run.call_args[1]["timeout"] == 120


@pytest.mark.parametrize(
	"argv, minimum, maximum",
	[
		# batch-greet = 1 次搜索 + count 次招呼，每次 65s + 30s 固定余量。
		(("batch-greet", "golang", "--count", "5"), 400, 900),
		(("batch-greet", "golang", "--count", "10"), 700, 900),
		(("batch-greet", "golang", "--count", "1"), 150, 300),
		# 没有写请求（0 个候选 / dry-run）时只剩一次搜索，保持默认 120s。
		(("batch-greet", "golang", "--count", "0"), 120, 120),
		(("batch-greet", "golang", "--count", "5", "--dry-run"), 120, 120),
		# 详情筛选逐条请求：welfare 5 页、active 非 online 3 页，都会顶到 900s 封顶。
		(("search", "golang", "--welfare", "双休"), 600, 900),
		(("search", "golang", "--active", "3day"), 600, 900),
		# 普通搜索 / active=online 只翻一页列表，与默认一致。
		(("search", "golang"), 120, 120),
		(("search", "golang", "--active", "online"), 120, 120),
		# preset 可能保存福利 / 活跃度筛选；watch run 同样逐条查详情（Issue #1860）。
		(("search", "golang", "--preset", "p1"), 600, 900),
		(("watch", "run", "w1"), 600, 900),
		# export 默认 50 条 = ceil(50/15)=4 页，每页一次列表请求。
		(("export", "golang"), 200, 400),
		# export 带福利 / 活跃度时与 search 走同一条详情管线：按
		# detail_filter_max_pages 估计逐条详情请求，不能只按 count 数列表页
		# （Issue #2725）。active=online 只看列表，仍按 count 估。
		(("export", "golang", "--welfare", "双休"), 600, 900),
		(("export", "golang", "--active", "3day"), 600, 900),
		(("export", "golang", "--active", "online"), 200, 400),
		(("export", "golang", "--count", "300"), 600, 900),
		# hr chat = 1 次好友列表 + 来源 0/1 分组后的最大摘要批次。
		(("hr", "chat"), 200, 300),
		(("hr", "chat", "--summary-limit", "300"), 400, 600),
		(("hr", "last-messages"), 120, 300),
		(("hr", "last-messages", "--limit", "300"), 300, 600),
		# 好友列表聚合按 collector 上限（50 页）+ 面试请求估算，超时封顶 900s
		# （Issue #2024）。
		(("pipeline",), 900, 900),
		(("follow-up",), 900, 900),
		(("digest",), 900, 900),
	],
)
def test_cli_timeout_estimates_from_arguments(argv, minimum, maximum):
	"""超时必须按最坏请求数放宽，同时不超过 900s 封顶（Issue #1491 / #1492）。"""
	from boss_agent_cli import mcp_server

	timeout = mcp_server._cli_timeout(argv)

	assert minimum <= timeout <= maximum
	assert timeout <= 900


@pytest.mark.parametrize(
	"argv, filter_recovery",
	[
		(("export", "golang", "--welfare", "双休"), True),
		(("export", "golang", "--active", "3day"), True),
		(("export", "golang", "--active", "online"), False),
		(("export", "golang", "--active", "在线"), False),
		(("export", "golang", "--welfare", " , "), False),
		(("export", "golang"), False),
	],
)
def test_read_interrupt_recovery_export_detail_filters(argv, filter_recovery):
	"""带筛选的 export 与 search 共用福利 / 活跃度中断文案（Issue #2725）。"""
	from boss_agent_cli import mcp_server

	recovery = mcp_server._read_interrupt_recovery(argv)

	if filter_recovery:
		assert "active=online" in recovery
	else:
		assert "减少 count" in recovery
		assert "active=" not in recovery
	assert "limit" not in recovery


@pytest.mark.parametrize(
	"argv",
	[
		("doctor",),
		("apply", "sec_1", "job_1"),
		("greet", "sec_1", "job_1"),
		("hr", "whoami"),
		# 参数解析失败：不猜，回退默认 120s。
		("batch-greet", "golang", "--count", "abc"),
		("export", "golang", "--count", "0"),
		("hr", "last-messages", "--limit", "abc"),
		(),
	],
)
def test_cli_timeout_unknown_commands_and_bad_values_stay_default(argv):
	from boss_agent_cli import mcp_server

	assert mcp_server._cli_timeout(argv) == 120.0


def test_cli_timeout_wizard_deadline_is_unchanged():
	"""wizard 仍按子进程自己的 --timeout 加落盘宽限，不参与请求数估算。"""
	from boss_agent_cli import mcp_server

	assert mcp_server._cli_timeout(("wizard", "--timeout", "60")) == 65.0


@patch("server.subprocess.run")
def test_run_boss_read_only_timeout_is_replay_safe(mock_run):
	"""只读命令超时不能继承写操作的「结果未知」：读取没有副作用，可以直接重试。"""
	mock_run.side_effect = subprocess.TimeoutExpired("boss", 120)

	result = _run_boss("show", "3", may_write=False)

	assert result["ok"] is False
	assert result["error"]["code"] == "WORKFLOW_TIMEOUT"
	assert result["error"]["recoverable"] is True
	assert result["error"]["details"]["outcome_unknown"] is False
	assert result["error"]["details"]["replay_safe"] is True
	recovery = result["error"]["recovery_action"]
	assert "按原参数重新调用" in recovery
	assert all(option not in recovery for option in ("limit", "count", "active="))


@patch("server.subprocess.run")
def test_run_boss_write_timeout_still_requires_outcome_check(mock_run):
	"""未声明只读的工具默认按写操作处理：超时后必须先核对平台结果。"""
	mock_run.side_effect = subprocess.TimeoutExpired("boss", 120)

	result = _run_boss("apply", "s", "j")

	assert result["error"]["recoverable"] is False
	assert result["error"]["details"]["outcome_unknown"] is True
	assert result["error"]["details"]["replay_safe"] is False
	assert "未确认的写操作不要直接重试" in result["error"]["recovery_action"]


_COLLECT_ARGS = ("hr", "collect", "--geek-id", "geek-1", "--security-id", "sec-1")


def test_hr_collect_interrupt_recovery_checks_official_favorite_star():
	from boss_agent_cli import mcp_server

	recovery = mcp_server._write_interrupt_recovery(_COLLECT_ARGS)

	assert "本地 checkpoint" in recovery
	assert "官方页面" in recovery
	assert "官方推荐牛人详情页" in recovery
	assert "收藏星标" in recovery
	assert "outcome_unknown=true" in recovery
	assert "replay_safe=false" in recovery
	assert "chatmsg" not in recovery


@patch("server.subprocess.run")
def test_mcp_timeout_for_hr_collect_marks_outcome_unknown(mock_run):
	"""hr collect 超时没有本地 checkpoint，只能按官方页面星标核对结果。"""
	from boss_agent_cli import mcp_server

	mock_run.side_effect = subprocess.TimeoutExpired("boss", 120)
	may_write = mcp_server._tool_may_write(
		"boss_hr_collect",
		{"geek_id": "geek-1", "security_id": "sec-1", "yes": True},
	)
	assert may_write is True

	result = _run_boss(*_COLLECT_ARGS, may_write=may_write)

	assert result["ok"] is False
	assert result["error"]["code"] == "WORKFLOW_TIMEOUT"
	assert result["error"]["recoverable"] is False
	assert result["error"]["details"]["outcome_unknown"] is True
	assert result["error"]["details"]["replay_safe"] is False
	recovery = result["error"]["recovery_action"]
	assert "本地 checkpoint" in recovery
	assert "官方页面" in recovery
	assert "官方推荐牛人详情页" in recovery
	assert "收藏星标" in recovery
	assert "chatmsg" not in recovery


def test_mcp_cancel_for_hr_collect_marks_outcome_unknown(monkeypatch):
	"""取消 hr collect 与超时同口径：先核对官方收藏星标，不自动重试。"""
	from boss_agent_cli import mcp_server

	class CollectProcess:
		def __init__(self):
			self.returncode = None
			self.started = asyncio.Event()
			self.finished = asyncio.Event()
			self.signals = []

		async def communicate(self):
			self.started.set()
			await self.finished.wait()
			self.returncode = 0
			return b"", b""

		def send_signal(self, sig):
			self.signals.append(sig)
			self.finished.set()

		def terminate(self):
			self.signals.append("terminate")
			self.finished.set()

		def kill(self):
			self.signals.append("kill")
			self.finished.set()

	process = CollectProcess()

	async def spawn(*args, **kwargs):
		return process

	monkeypatch.setattr(mcp_server.asyncio, "create_subprocess_exec", spawn)

	async def scenario():
		task = asyncio.create_task(mcp_server._run_boss_async(*_COLLECT_ARGS, may_write=True))
		await asyncio.wait_for(process.started.wait(), 1)
		task.cancel()
		return await asyncio.wait_for(task, 1)

	result = asyncio.run(scenario())

	assert result["ok"] is False
	assert result["error"]["code"] == "WORKFLOW_STOPPED"
	assert result["error"]["recoverable"] is False
	assert result["error"]["details"]["outcome_unknown"] is True
	assert result["error"]["details"]["replay_safe"] is False
	recovery = result["error"]["recovery_action"]
	assert "本地 checkpoint" in recovery
	assert "官方页面" in recovery
	assert "官方推荐牛人详情页" in recovery
	assert "收藏星标" in recovery
	assert "chatmsg" not in recovery
	assert process.signals == [signal.SIGINT]


@pytest.mark.parametrize("may_write", [True, False])
@patch("server.subprocess.run")
def test_run_boss_spawn_failure_points_at_install_not_platform_state(mock_run, may_write):
	"""子进程没能启动时不能让 Agent 去核对 checkpoint 与平台结果（Issue #962）。

	进程从未运行，写工具也不可能产生平台操作；要处理的是安装 / --boss-bin。
	"""
	mock_run.side_effect = FileNotFoundError(2, "No such file or directory", "boss")

	result = _run_boss("apply", "s", "j", may_write=may_write)

	assert result["ok"] is False
	assert result["error"]["code"] == "CLI_ERROR"
	assert result["error"]["recoverable"] is False
	assert "无法启动底层 boss CLI" in result["error"]["message"]
	assert "--boss-bin" in result["error"]["recovery_action"]
	assert "未产生任何平台操作" in result["error"]["recovery_action"]
	assert "checkpoint" not in result["error"]["recovery_action"]
	assert result["error"]["details"]["outcome_unknown"] is False
	assert result["error"]["details"]["replay_safe"] is True


def test_run_boss_async_spawn_failure_points_at_install_not_platform_state(monkeypatch):
	"""MCP handler 实际走异步路径，启动失败的指引要与同步路径一致（Issue #962）。"""
	from boss_agent_cli import mcp_server

	async def fail_spawn(*args, **kwargs):
		raise PermissionError(13, "Permission denied", "boss")

	monkeypatch.setattr(mcp_server.asyncio, "create_subprocess_exec", fail_spawn)

	result = asyncio.run(mcp_server._run_boss_async("status", may_write=False))

	assert result["error"]["code"] == "CLI_ERROR"
	assert "--boss-bin" in result["error"]["recovery_action"]
	assert "checkpoint" not in result["error"]["recovery_action"]
	assert result["error"]["details"]["outcome_unknown"] is False


class _InterruptibleProcess:
	"""创建阶段取消用的进程替身：收到 SIGINT 后返回带 checkpoint 的信封。"""

	def __init__(self):
		self.returncode = None
		self.started = asyncio.Event()
		self.finished = asyncio.Event()
		self.signals = []

	async def communicate(self):
		self.started.set()
		await self.finished.wait()
		self.returncode = 0
		return (
			json.dumps(
				{
					"ok": False,
					"schema_version": "2.0",
					"command": "wizard",
					"data": None,
					"pagination": None,
					"error": {
						"code": "WORKFLOW_STOPPED",
						"message": "fixture 中断",
						"recoverable": True,
						"recovery_action": "boss wizard --resume fixture-run",
						"details": {"run_id": "fixture-checkpoint"},
					},
					"hints": None,
				}
			).encode(),
			b"",
		)

	def send_signal(self, sig):
		self.signals.append(sig)
		self.finished.set()

	def terminate(self):
		self.signals.append("terminate")
		self.finished.set()

	def kill(self):
		self.signals.append("kill")
		self.finished.set()


@pytest.mark.parametrize("may_write", [True, False])
def test_run_boss_async_spawn_cancel_preserves_child_checkpoint(monkeypatch, may_write):
	"""创建子进程期间取消与运行期间取消必须给出同一份恢复信息（Issue #998）。

	子进程已保存 checkpoint 并输出 run_id 时，两种取消时机都要把它放进
	``error.details.checkpoint_result``；写工具仍标结果未知，只读工具可直接重调。
	"""
	from boss_agent_cli import mcp_server

	async def scenario():
		process = _InterruptibleProcess()
		spawn_started = asyncio.Event()
		allow_spawn = asyncio.Event()

		async def spawn(*args, **kwargs):
			spawn_started.set()
			await allow_spawn.wait()
			return process

		monkeypatch.setattr(mcp_server.asyncio, "create_subprocess_exec", spawn)
		task = asyncio.create_task(mcp_server._run_boss_async("wizard", "--resume", "fixture-run", may_write=may_write))
		await asyncio.wait_for(spawn_started.wait(), 1)
		task.cancel()
		await asyncio.sleep(0)
		allow_spawn.set()
		return await asyncio.wait_for(task, 1), process

	result, process = asyncio.run(scenario())

	assert set(result) == _ENVELOPE_KEYS
	assert result["error"]["code"] == "WORKFLOW_STOPPED"
	assert result["error"]["recoverable"] is (not may_write)
	assert result["error"]["details"]["outcome_unknown"] is may_write
	assert result["error"]["details"]["replay_safe"] is (not may_write)
	assert result["error"]["details"]["checkpoint_result"]["error"]["details"]["run_id"] == "fixture-checkpoint"
	assert process.signals == [signal.SIGINT]
	assert process.returncode == 0


def test_run_boss_async_spawn_cancel_without_child_start_points_at_install(monkeypatch):
	"""创建失败且同时被取消时，子进程从未运行（Issue #1000）。

	错误码仍是取消，但恢复指引必须指向安装 / ``--boss-bin``：去核对平台
	checkpoint 只会把 Agent 引向不存在的现场。
	"""
	from boss_agent_cli import mcp_server

	spawn_started = asyncio.Event()
	allow_spawn = asyncio.Event()

	async def spawn(*args, **kwargs):
		spawn_started.set()
		await allow_spawn.wait()
		raise FileNotFoundError(2, "No such file or directory", "boss")

	monkeypatch.setattr(mcp_server.asyncio, "create_subprocess_exec", spawn)

	async def scenario():
		task = asyncio.create_task(mcp_server._run_boss_async("apply", "s", "j"))
		await asyncio.wait_for(spawn_started.wait(), 1)
		task.cancel()
		await asyncio.sleep(0)
		allow_spawn.set()
		return await asyncio.wait_for(task, 1)

	result = asyncio.run(scenario())

	assert result["error"]["code"] == "WORKFLOW_STOPPED"
	assert result["error"]["details"]["outcome_unknown"] is False
	assert "checkpoint_result" not in result["error"]["details"]
	assert "--boss-bin" in result["error"]["recovery_action"]
	assert "未产生任何平台操作" in result["error"]["recovery_action"]
	assert "checkpoint" not in result["error"]["recovery_action"]


@patch("server.subprocess.run")
def test_run_boss_read_only_unparseable_output_is_not_described_as_write(mock_run):
	"""只读工具输出不可解析时没有平台写入，不能套用写操作的中断文案（Issue #962）。"""
	mock_run.return_value = MagicMock(stdout="Traceback ...", stderr="boom")

	result = _run_boss("status", may_write=False)

	assert result["error"]["code"] == "CLI_ERROR"
	assert result["error"]["message"] == "boom"
	assert result["error"]["recoverable"] is False
	assert "不产生平台写入" in result["error"]["recovery_action"]
	assert "未确认的写操作" not in result["error"]["recovery_action"]
	assert result["error"]["details"]["outcome_unknown"] is False
	assert result["error"]["details"]["replay_safe"] is True


@patch("server.subprocess.run")
def test_run_boss_write_unparseable_output_marks_outcome_unknown(mock_run):
	"""写工具跑过却没给信封：结果未知，要与超时 / 取消一样带 outcome_unknown。"""
	mock_run.return_value = MagicMock(stdout="", stderr="boom")

	result = _run_boss("apply", "s", "j")

	assert result["error"]["code"] == "CLI_ERROR"
	assert result["error"]["recoverable"] is False
	assert "未确认的写操作不要直接重试" in result["error"]["recovery_action"]
	assert result["error"]["details"]["outcome_unknown"] is True
	assert result["error"]["details"]["replay_safe"] is False


def test_read_only_tool_classification_covers_real_tools_only():
	"""只读白名单不能引用不存在的工具，也不能把已知写工具放进去。"""
	from boss_agent_cli import mcp_server

	catalog = {tool.name for tool in TOOLS}
	assert mcp_server._READ_ONLY_TOOL_NAMES <= catalog
	write_tools = {
		"boss_apply", "boss_greet", "boss_batch_greet", "boss_mark", "boss_exchange",
		"boss_clean", "boss_crawl_shortlist", "boss_agent_run",
		"boss_agent_review_approve", "boss_agent_review_reject",
		"boss_shortlist_add", "boss_shortlist_annotate", "boss_shortlist_remove",
		"boss_preset_add", "boss_preset_remove", "boss_watch_add", "boss_watch_remove",
		"boss_hr_greet", "boss_hr_collect", "boss_hr_location", "boss_hr_reply", "boss_hr_request_resume",
		"boss_hr_accept_resume", "boss_hr_exchange",
		# boss_view_geek 声明 effect: unknown：查看简历同样不能承诺超时后可重放。
		"boss_hr_resume",
	}
	# boss_wizard 只有 status 只读，写模式按 action 单独登记（Issue #2552）。
	assert not (mcp_server._READ_ONLY_TOOL_NAMES & write_tools)
	# 按参数判写的工具同样必须在只读白名单里，否则规则本身就没机会生效。
	assert mcp_server._TOOL_WRITE_MODES.keys() <= mcp_server._READ_ONLY_TOOL_NAMES


def test_write_modes_only_reference_declared_enum_actions():
	"""写模式必须是 schema 里真实存在的 action 枚举值，不能凭工具名猜。"""
	from boss_agent_cli import mcp_server

	by_name = {tool.name: tool for tool in TOOLS}
	for tool_name, modes in mcp_server._TOOL_WRITE_MODES.items():
		tool = by_name[tool_name]
		allowance = tool.input_schema["properties"]["action"]
		assert set(allowance["enum"]) >= modes
		default_action = allowance.get("default", "list")
		# 缺省 action 是只读的常规情况不允许出现在写模式；wizard 的缺省 run 本身
		# 是写，必须同时在 _DEFAULT_ACTION_BY_TOOL 显式登记（Issue #2552）。
		assert (default_action in modes) == (tool_name in mcp_server._DEFAULT_ACTION_BY_TOOL)
		assert mcp_server._DEFAULT_ACTION_BY_TOOL.get(tool_name, default_action) == default_action


def test_read_only_tools_with_action_dimension_are_explicitly_classified():
	"""只读白名单里带 action 的工具必须登记写模式，读写不能靠猜（Issue #968）。"""
	from boss_agent_cli import mcp_server

	unclassified = (
		mcp_server._READ_ONLY_TOOL_NAMES
		& mcp_server._ACTION_DIMENSION_TOOL_NAMES
	) - mcp_server._TOOL_WRITE_MODES.keys()
	assert unclassified == set()
	# 带 action 维度的只读工具（hr_jobs 的 online/offline、config 的 set/reset）
	# 都必须在 _TOOL_WRITE_MODES 登记写模式（Issue #968、#2177）。
	assert {"boss_hr_jobs", "boss_config"} <= mcp_server._ACTION_DIMENSION_TOOL_NAMES


def test_unregistered_action_dimension_defaults_to_write(monkeypatch):
	"""写模式漏登记时保守按写处理，不能回落到 #869 的只读判定。"""
	from boss_agent_cli import mcp_server

	monkeypatch.setattr(mcp_server, "_TOOL_WRITE_MODES", {})
	assert mcp_server._tool_may_write("boss_hr_jobs", {"action": "list"}) is True
	assert mcp_server._tool_may_write("boss_hr_jobs", {}) is True
	# 无 action 维度的只读工具不受影响。
	assert mcp_server._tool_may_write("boss_search", {"query": "x"}) is False


@pytest.mark.parametrize(
	"arguments,may_write",
	[
		({"action": "online", "job_id": "j"}, True),
		({"action": "offline", "job_id": "j"}, True),
		({"action": "list"}, False),
		({}, False),
	],
)
def test_hr_jobs_write_classification_depends_on_action(arguments, may_write):
	"""`boss_hr_jobs` 的 online/offline 会 POST 平台状态变更，不能整体算只读（Issue #869）。"""
	from boss_agent_cli import mcp_server

	assert mcp_server._tool_may_write("boss_hr_jobs", arguments) is may_write


def test_hr_jobs_offline_timeout_requires_outcome_check(monkeypatch):
	"""超时信封必须与参数级写判定一致：offline 不能说自己「不产生平台写入」。"""
	from boss_agent_cli import mcp_server
	from mcp.types import CallToolRequestParams

	monkeypatch.setattr(mcp_server, "TextContent", MagicMock())
	monkeypatch.setattr(mcp_server, "CallToolResult", MagicMock())
	captured: dict[str, bool] = {}

	async def fake_run(*args, **kwargs):
		captured["may_write"] = kwargs["may_write"]
		return {"ok": True}

	monkeypatch.setattr(mcp_server, "_run_boss_async", fake_run)
	asyncio.run(
		mcp_server.call_tool(
			None,
			CallToolRequestParams(name="boss_hr_jobs", arguments={"action": "offline", "job_id": "j"}),
		)
	)
	assert captured == {"may_write": True}


def test_call_tool_passes_per_tool_write_classification(monkeypatch):
	"""超时 / 取消的保守程度必须按工具区分，而不是所有工具一律「结果未知」。"""
	from types import SimpleNamespace

	from boss_agent_cli import mcp_server
	from mcp.types import CallToolRequestParams

	monkeypatch.setattr(mcp_server, "TextContent", SimpleNamespace)
	monkeypatch.setattr(mcp_server, "CallToolResult", SimpleNamespace)
	captured: dict[str, bool] = {}

	async def fake_run(*args, **kwargs):
		captured["may_write"] = kwargs["may_write"]
		return {"ok": True}

	monkeypatch.setattr(mcp_server, "_run_boss_async", fake_run)

	asyncio.run(
		mcp_server.call_tool(None, CallToolRequestParams(name="boss_show", arguments={"number": 1}))
	)
	assert captured == {"may_write": False}

	asyncio.run(
		mcp_server.call_tool(
			None,
			CallToolRequestParams(name="boss_apply", arguments={"security_id": "s", "job_id": "j"}),
		)
	)
	assert captured == {"may_write": True}


def test_agent_history_call_maps_argv_and_read_only_semantics(monkeypatch):
	"""历史工具必须映射完整筛选参数，并以只读语义调用子进程。"""
	from types import SimpleNamespace

	from boss_agent_cli import mcp_server
	from mcp.types import CallToolRequestParams

	monkeypatch.setattr(mcp_server, "TextContent", SimpleNamespace)
	monkeypatch.setattr(mcp_server, "CallToolResult", SimpleNamespace)
	captured: dict[str, object] = {}

	async def fake_run(*args, **kwargs):
		captured["args"] = args
		captured["may_write"] = kwargs["may_write"]
		return {"ok": True, "error": None}

	monkeypatch.setattr(mcp_server, "_run_boss_async", fake_run)
	result = asyncio.run(
		mcp_server.call_tool(
			None,
			CallToolRequestParams(
				name="boss_agent_history",
				arguments={"limit": 7, "status": "DRY_RUN"},
			),
		)
	)

	assert result.is_error is False
	assert captured == {
		"args": ("agent", "history", "--limit", "7", "--status", "DRY_RUN"),
		"may_write": False,
	}


@patch("server.subprocess.run")
def test_run_boss_detaches_child_stdin_from_mcp_stdio(mock_run):
	"""boss 子进程不应继承 MCP stdio 协议输入流。"""
	mock_run.return_value = MagicMock(stdout='{"ok": true}', stderr="")

	_run_boss("status")

	assert mock_run.call_args[1]["stdin"] is server.subprocess.DEVNULL


def test_parse_cli_args_defaults():
	args = _parse_cli_args([])
	assert args.transport == "stdio"
	assert args.host == "127.0.0.1"
	assert args.port == 8765
	assert args.path == "/mcp"
	assert args.sse_path == "/sse"
	assert args.message_path == "/messages/"
	assert args.boss_bin is None
	assert args.data_dir is None
	assert args.platform is None
	assert args.role is None
	assert args.browser_source is None


def test_default_boss_bin_prefers_entry_point_next_to_interpreter(tmp_path):
	"""boss 与 boss-mcp 同属一次安装：默认用解释器旁的入口，不依赖主机 PATH（Issue #1066）。"""
	from boss_agent_cli.mcp_server import _default_boss_bin

	bin_dir = tmp_path / "bin"
	bin_dir.mkdir()
	(bin_dir / "boss").write_text("#!/bin/sh\n", encoding="utf-8")

	assert _default_boss_bin(executable=str(bin_dir / "python"), windows=False) == str(bin_dir / "boss")


def test_default_boss_bin_prefers_exe_on_windows(tmp_path):
	from boss_agent_cli.mcp_server import _default_boss_bin

	bin_dir = tmp_path / "Scripts"
	bin_dir.mkdir()
	(bin_dir / "boss.exe").write_bytes(b"")

	assert _default_boss_bin(executable=str(bin_dir / "python.exe"), windows=True) == str(bin_dir / "boss.exe")


def test_default_boss_bin_falls_back_to_path_lookup(tmp_path):
	"""解释器旁没有入口（嵌入式运行、自定义打包）时保持原行为：按 PATH 查找。"""
	from boss_agent_cli.mcp_server import _default_boss_bin

	assert _default_boss_bin(executable=str(tmp_path / "python"), windows=False) == "boss"


def test_default_boss_bin_ignores_cwd_when_interpreter_is_unknown(tmp_path, monkeypatch):
	"""sys.executable 为空时不得把当前目录下的同名文件当成 CLI。"""
	from boss_agent_cli.mcp_server import _default_boss_bin

	(tmp_path / "boss").write_text("#!/bin/sh\n", encoding="utf-8")
	monkeypatch.chdir(tmp_path)

	assert _default_boss_bin(executable="", windows=False) == "boss"


def test_run_uses_sibling_boss_unless_boss_bin_is_given(monkeypatch):
	"""显式 --boss-bin 原样生效；未传时落到同安装入口。"""
	import boss_agent_cli.mcp_server as impl

	seen: list[str] = []
	monkeypatch.setattr(impl, "_default_boss_bin", lambda: "/tool/bin/boss")
	monkeypatch.setattr(impl.asyncio, "run", lambda coro: (seen.append(impl._BOSS_BIN), coro.close()))
	try:
		impl.run([])
		impl.run(["--boss-bin", "/opt/boss"])
	finally:
		_configure_boss_invocation()

	assert seen == ["/tool/bin/boss", "/opt/boss"]


def test_parse_cli_args_browser_source_choices_come_from_policy_table():
	"""--browser-source 的取值域只从策略表推导：每个策略名都能解析，未知值被 argparse 拒绝。"""
	from boss_agent_cli.api.browser_source import POLICIES

	for name in POLICIES:
		assert _parse_cli_args(["--browser-source", name]).browser_source == name
	with pytest.raises(SystemExit):
		_parse_cli_args(["--browser-source", "bridge"])


def test_parse_cli_args_accepts_boss_global_options():
	args = _parse_cli_args([
		"--transport", "stdio",
		"--boss-bin", "/opt/boss",
		"--data-dir", "./.boss-agent",
		"--platform", "zhipin",
		"--role", "recruiter",
		"--browser-source", "existing-browser",
	])
	assert args.boss_bin == "/opt/boss"
	assert args.data_dir == "./.boss-agent"
	assert args.platform == "zhipin"
	assert args.role == "recruiter"
	assert args.browser_source == "existing-browser"


def test_parse_cli_args_http_overrides():
	args = _parse_cli_args([
		"--transport", "http",
		"--host", "0.0.0.0",
		"--port", "9000",
		"--path", "/rpc",
	])
	assert args.transport == "http"
	assert args.host == "0.0.0.0"
	assert args.port == 9000
	assert args.path == "/rpc"


@patch("boss_agent_cli.mcp_server.asyncio.run")
@patch("boss_agent_cli.mcp_server.main")
def test_run_defaults_to_stdio(mock_main, mock_asyncio_run):
	mock_main.return_value = "stdio-coro"
	run([])
	mock_main.assert_called_once_with()
	mock_asyncio_run.assert_called_once()
	coro = mock_asyncio_run.call_args.args[0]
	assert inspect.iscoroutine(coro)
	coro.close()


@patch("boss_agent_cli.mcp_server._run_sse_server")
def test_run_dispatches_sse_transport(mock_run_sse):
	run(["--transport", "sse", "--host", "0.0.0.0", "--port", "9001", "--sse-path", "/events", "--message-path", "/inbox"])
	mock_run_sse.assert_called_once_with(
		host="0.0.0.0",
		port=9001,
		sse_path="/events",
		message_path="/inbox",
	)


@patch("boss_agent_cli.mcp_server._run_http_server")
def test_run_dispatches_http_transport(mock_run_http):
	run(["--transport", "http", "--host", "127.0.0.1", "--port", "9002", "--path", "/rpc"])
	mock_run_http.assert_called_once_with(host="127.0.0.1", port=9002, path="/rpc")


@patch("boss_agent_cli.mcp_server._serve_asgi_app")
@patch("boss_agent_cli.mcp_server._create_sse_app")
def test_run_sse_server_builds_app_and_serves(mock_create_app, mock_serve):
	fake_app = object()
	mock_create_app.return_value = fake_app
	_run_sse_server(host="127.0.0.1", port=8765, sse_path="/sse", message_path="/messages/")
	mock_create_app.assert_called_once_with(sse_path="/sse", message_path="/messages/")
	mock_serve.assert_called_once_with(fake_app, host="127.0.0.1", port=8765)


@patch("boss_agent_cli.mcp_server._serve_asgi_app")
@patch("boss_agent_cli.mcp_server._create_streamable_http_app")
def test_run_http_server_builds_app_and_serves(mock_create_app, mock_serve):
	fake_app = object()
	mock_create_app.return_value = fake_app
	_run_http_server(host="127.0.0.1", port=8765, path="/mcp")
	mock_create_app.assert_called_once_with(path="/mcp")
	mock_serve.assert_called_once_with(fake_app, host="127.0.0.1", port=8765)


# ── 新增工具 _build_args 覆盖（PR #41 扩展）─────────────────


def test_build_args_stats_default():
	assert _build_args("boss_stats", {}) == ["stats"]


def test_build_args_stats_with_days():
	args = _build_args("boss_stats", {"days": 7})
	assert args == ["stats", "--days", "7"]


def test_build_args_stats_forwards_html_export():
	args = _build_args("boss_stats", {"format": "html", "output_file": "/tmp/report.html"})
	assert args == ["stats", "--format", "html", "--output", "/tmp/report.html"]


def test_build_args_agent_run_and_stop():
	assert _build_args("boss_agent_run", {"dry_run": True, "limit": 2}) == [
		"agent", "run", "--dry-run", "--limit", "2",
	]
	assert _build_args("boss_agent_review_approve", {"id": "abc"}) == [
		"agent", "review", "approve", "abc",
	]
	assert _build_args(
		"boss_agent_review_reject",
		{"id": "abc", "reason": "not-fit"},
	) == ["agent", "review", "reject", "abc", "--reason", "not-fit"]
	assert _build_args("boss_agent_stop", {"reason": "manual"}) == [
		"agent", "stop", "--reason", "manual",
	]


def test_build_args_ai_reply_minimal():
	args = _build_args("boss_ai_reply", {"recruiter_message": "请问到岗时间？"})
	assert args == ["ai", "reply", "请问到岗时间？"]


def test_build_args_ai_reply_full():
	args = _build_args("boss_ai_reply", {
		"recruiter_message": "hello",
		"context": "previous chat",
		"resume": "test",
		"tone": "热情积极",
	})
	assert "--context" in args
	assert "previous chat" in args
	assert "--resume" in args
	assert "test" in args


def test_build_args_ai_interview_prep_minimal():
	args = _build_args("boss_ai_interview_prep", {"jd_text": "后端工程师 JD"})
	assert args == ["ai", "interview-prep", "后端工程师 JD"]


def test_build_args_ai_interview_prep_full():
	args = _build_args("boss_ai_interview_prep", {
		"jd_text": "JD",
		"resume": "r1",
		"count": 5,
	})
	assert args[:3] == ["ai", "interview-prep", "JD"]
	assert "--resume" in args and "r1" in args
	assert "--count" in args and "5" in args


def test_build_args_ai_chat_coach_minimal():
	args = _build_args("boss_ai_chat_coach", {"chat_text": "聊天记录"})
	assert args == ["ai", "chat-coach", "聊天记录"]


def test_build_args_ai_chat_coach_full():
	args = _build_args("boss_ai_chat_coach", {
		"chat_text": "对话",
		"resume": "r1",
		"style": "积极主动",
	})
	assert args[:3] == ["ai", "chat-coach", "对话"]
	assert "--resume" in args and "r1" in args
	assert "--style" in args and "积极主动" in args


def test_build_args_resume_list():
	assert _build_args("boss_resume_list", {}) == ["resume", "list"]


def test_build_args_resume_show():
	assert _build_args("boss_resume_show", {"name": "default"}) == ["resume", "show", "default"]


def test_build_args_ai_analyze_jd():
	args = _build_args("boss_ai_analyze_jd", {"jd_text": "需要 Python", "resume": "my"})
	assert args == ["ai", "analyze-jd", "需要 Python", "--resume", "my"]


def test_build_args_ai_analyze_jd_with_job_id():
	args = _build_args("boss_ai_analyze_jd", {"job_id": "job-123", "resume": "my"})
	assert args == ["ai", "analyze-jd", "--job-id", "job-123", "--resume", "my"]


def test_build_args_ai_optimize():
	args = _build_args("boss_ai_optimize", {"resume": "my", "jd_text": "后端岗位"})
	assert args == ["ai", "optimize", "my", "--jd", "后端岗位"]


def test_build_args_ai_suggest():
	args = _build_args("boss_ai_suggest", {"resume": "my", "jd_text": "后端岗位"})
	assert args == ["ai", "suggest", "my", "--jd", "后端岗位"]


def test_build_args_ai_fit():
	args = _build_args("boss_ai_fit", {"resume": "my", "limit": 3})
	assert args == ["ai", "fit", "--resume", "my", "--limit", "3"]


def test_build_args_watch_list():
	assert _build_args("boss_watch_list", {}) == ["watch", "list"]


def test_build_args_watch_run():
	assert _build_args("boss_watch_run", {"name": "daily"}) == ["watch", "run", "daily"]


@pytest.mark.parametrize(
	("arguments", "expected"),
	[
		# `--all` 与 CLI 同口径：只认布尔 true，字符串漂移不生成开关（#2695）。
		({"all": True}, ["watch", "run", "--all"]),
		({"all": False}, ["watch", "run"]),
		({"all": "false"}, ["watch", "run"]),
		# 两者同时给出时原样下发，由 CLI 按 #1561 拒绝；MCP 不吞参数。
		({"name": "daily", "all": True}, ["watch", "run", "--all", "daily"]),
		# 以连字符开头的名称仍由 `_literal_positionals` 放到 `--` 之后（#1102）。
		({"name": "--daily"}, ["watch", "run", "--", "--daily"]),
		({"name": "--daily", "all": True}, ["watch", "run", "--all", "--", "--daily"]),
	],
)
def test_build_args_watch_run_all(arguments, expected):
	assert _build_args("boss_watch_run", arguments) == expected


def test_build_args_preset_list():
	assert _build_args("boss_preset_list", {}) == ["preset", "list"]


def test_build_args_shortlist_list():
	assert _build_args("boss_shortlist_list", {}) == ["shortlist", "list"]


def test_build_args_favorites_list_is_fixed_to_job_favorites():
	assert _build_args("boss_favorites_list", {"page": 2, "tag": 99}) == ["favorites", "list", "--page", "2"]


def test_build_args_favorites_list_forwards_explicit_zero_page():
	"""page=0 要原样下发交给 Click 拒绝，不能被真值判断换成默认第 1 页。"""
	assert _build_args("boss_favorites_list", {"page": 0}) == ["favorites", "list", "--page", "0"]


def test_build_args_favorites_list_omits_page_when_absent():
	assert _build_args("boss_favorites_list", {}) == ["favorites", "list"]


def test_tool_count_after_pr41():
	"""协议服务工具总数应与当前 MCP 暴露能力完全一致。"""
	assert len(TOOLS) == 92


def test_build_args_shortlist_add():
	args = _build_args("boss_shortlist_add", {"security_id": "s1", "job_id": "j1", "tags": "远程,双休", "note": "优先"})
	assert args == ["shortlist", "add", "s1", "j1", "--tags", "远程,双休", "--note", "优先"]


def test_build_args_shortlist_add_forwards_metadata():
	"""候选池元数据要能随添加写入，否则 MCP 侧列表只能看到空标题/空公司。"""
	args = _build_args("boss_shortlist_add", {
		"security_id": "s1", "job_id": "j1",
		"title": "后端工程师", "company": "某公司", "city": "北京",
		"salary": "30-50K", "source": "search",
	})
	assert args == [
		"shortlist", "add", "s1", "j1",
		"--title", "后端工程师", "--company", "某公司", "--city", "北京",
		"--salary", "30-50K", "--source", "search",
	]


def test_build_args_shortlist_annotate():
	args = _build_args(
		"boss_shortlist_annotate",
		{"security_id": "s1", "job_id": "j1", "add_tags": ["远程", "双休"], "remove_tags": ["外包"], "note": "优先"},
	)
	assert args == [
		"shortlist", "annotate", "s1", "j1",
		"--add-tag", "远程", "--add-tag", "双休",
		"--remove-tag", "外包",
		"--note", "优先",
	]


def test_build_args_shortlist_annotate_forwards_empty_note_to_clear_it():
	"""空串是「清空备注」的显式意图，不能在映射层被当成未传（Issue #872）。"""
	assert _build_args(
		"boss_shortlist_annotate", {"security_id": "s1", "job_id": "j1", "note": ""}
	) == ["shortlist", "annotate", "s1", "j1", "--note", ""]
	assert _build_args(
		"boss_shortlist_annotate", {"security_id": "s1", "job_id": "j1"}
	) == ["shortlist", "annotate", "s1", "j1"]


def test_build_args_shortlist_compare():
	args = _build_args("boss_shortlist_compare", {"tag": "远程"})
	assert args == ["shortlist", "compare", "--tag", "远程"]


def test_build_args_shortlist_remove():
	args = _build_args("boss_shortlist_remove", {"security_id": "s1", "job_id": "j1"})
	assert args == ["shortlist", "remove", "s1", "j1"]


def test_build_args_preset_add_minimal():
	args = _build_args("boss_preset_add", {"name": "p1", "query": "python"})
	assert args == ["preset", "add", "p1", "python"]


def test_build_args_preset_add_full():
	args = _build_args("boss_preset_add", {
		"name": "p1", "query": "golang",
		"city": "上海", "salary": "30-50K", "welfare": "双休",
	})
	assert "--city" in args and "上海" in args
	assert "--salary" in args and "30-50K" in args
	assert "--welfare" in args and "双休" in args


def test_build_args_preset_add_forwards_structured_filters():
	"""预设要能保存行业/规模/阶段/职位类型，否则 search --preset 拿不到完整条件。"""
	args = _build_args("boss_preset_add", {
		"name": "p1", "query": "golang",
		"industry": "电子商务", "scale": "100-499人", "stage": "A轮", "job_type": "全职",
	})
	assert args == [
		"preset", "add", "p1", "golang",
		"--industry", "电子商务", "--scale", "100-499人",
		"--stage", "A轮", "--job-type", "全职",
	]


def test_build_args_preset_remove():
	assert _build_args("boss_preset_remove", {"name": "p1"}) == ["preset", "remove", "p1"]


def test_build_args_watch_add():
	args = _build_args("boss_watch_add", {"name": "w1", "query": "rust", "city": "北京"})
	assert args[:4] == ["watch", "add", "w1", "rust"]
	assert "--city" in args and "北京" in args


def test_build_args_watch_add_forwards_filters():
	"""监控保存的筛选条件必须完整，否则增量结果会在每次运行时被放大。"""
	args = _build_args("boss_watch_add", {
		"name": "w1", "query": "rust",
		"experience": "3-5年", "education": "本科", "industry": "电子商务",
		"scale": "100-499人", "stage": "A轮", "job_type": "全职", "welfare": "双休",
	})
	assert args == [
		"watch", "add", "w1", "rust",
		"--experience", "3-5年", "--education", "本科", "--industry", "电子商务",
		"--scale", "100-499人", "--stage", "A轮", "--job-type", "全职", "--welfare", "双休",
	]


def test_build_args_watch_remove():
	assert _build_args("boss_watch_remove", {"name": "w1"}) == ["watch", "remove", "w1"]


def test_build_args_hr_applications():
	args = _build_args("boss_hr_applications", {"job_id": "123", "label_id": 2, "page": 3})
	assert args == ["hr", "applications", "--job-id", "123", "--label-id", "2", "--page", "3"]


def test_build_args_hr_candidates():
	args = _build_args("boss_hr_candidates", {
		"query": "golang",
		"city": "广州",
		"job_id": "42",
		"experience": "3-5年",
		"degree": "本科",
		"age": "20,25",
		"school_level": "1101",
		"activeness": "2",
		"source": "4",
		"salary": "-1,3",
		"select": True,
		"page": 2,
	})
	assert args == [
		"hr", "candidates", "golang",
		"--city", "广州",
		"--job-id", "42",
		"--experience", "3-5年",
		"--degree", "本科",
		"--age", "20,25",
		"--school-level", "1101",
		"--activeness", "2",
		"--source", "4",
		"--salary", "-1,3",
		"--select",
		"--page", "2",
	]


def test_build_args_hr_candidates_minimal():
	args = _build_args("boss_hr_candidates", {"query": "golang"})
	assert args == ["hr", "candidates", "golang"]


def test_build_args_hr_candidates_select_false_omitted():
	args = _build_args("boss_hr_candidates", {"query": "golang", "select": False})
	assert "--select" not in args


def test_build_args_hr_chat():
	args = _build_args("boss_hr_chat", {"page": 2, "job_id": "55", "label_id": 1})
	assert args == ["hr", "chat", "--page", "2", "--job-id", "55", "--label-id", "1"]


def test_build_args_hr_chat_forwards_summary_limit():
	# 0 = 只读沟通列表、不额外请求最近消息，MCP 调用方能显式关闭补充请求。
	args = _build_args("boss_hr_chat", {"page": 2, "summary_limit": 0})
	assert args == ["hr", "chat", "--page", "2", "--summary-limit", "0"]


def test_build_args_hr_chat_omits_unset_summary_limit():
	args = _build_args("boss_hr_chat", {"page": 2})
	assert "--summary-limit" not in args


def test_build_args_hr_chatmsg():
	args = _build_args("boss_hr_chatmsg", {"friend_id": 12345, "count": 10, "max_msg_id": 9001})
	assert args == ["hr", "chatmsg", "12345", "--count", "10", "--max-msg-id", "9001"]


def test_build_args_hr_chatmsg_forwards_zero_cursor():
	"""0 不是合法游标但必须原样下发，由 CLI 的 IntRange(min=1) 拒绝。

	真值判断会把它化装成「没传」，调用方拿到默认最新一页却以为翻页生效（Issue #1199）。
	"""
	args = _build_args("boss_hr_chatmsg", {"friend_id": 12345, "max_msg_id": 0})
	assert args == ["hr", "chatmsg", "12345", "--max-msg-id", "0"]


def test_build_args_hr_last_messages():
	args = _build_args("boss_hr_last_messages", {"friend_ids": [12345, 67790], "page": 2})
	assert args == ["hr", "last-messages", "--friend-id", "12345", "--friend-id", "67790", "--page", "2"]


def test_build_args_hr_last_messages_forwards_limit():
	# limit 控制串行请求批次数量，默认 100 时不下发，显式值原样透传。
	args = _build_args("boss_hr_last_messages", {"page": 2, "limit": 40})
	assert args == ["hr", "last-messages", "--page", "2", "--limit", "40"]
	assert "--limit" not in _build_args("boss_hr_last_messages", {"page": 2})


def test_build_args_hr_resume():
	args = _build_args("boss_hr_resume", {"geek_id": "g1", "job_id": "99", "security_id": "s1", "raw": True})
	assert args == ["hr", "resume", "g1", "--job-id", "99", "--security-id", "s1", "--raw"]


def test_build_args_hr_exchange():
	args = _build_args("boss_hr_exchange", {"friend_id": 12345, "type": "wechat"})
	assert args == ["hr", "resume", "--exchange", "--friend-id", "12345", "--type", "wechat"]


def test_build_args_hr_reply():
	args = _build_args("boss_hr_reply", {"friend_id": 12345, "message": "你好"})
	assert args == ["hr", "reply", "12345", "你好"]


def test_build_args_hr_request_resume():
	args = _build_args("boss_hr_request_resume", {"friend_id": 12345})
	assert args == ["hr", "request-resume", "12345"]


def test_build_args_hr_jobs_list():
	assert _build_args("boss_hr_jobs", {"action": "list"}) == ["hr", "jobs", "list"]


def test_build_args_hr_jobs_online():
	assert _build_args("boss_hr_jobs", {"action": "online", "job_id": "77"}) == ["hr", "jobs", "online", "77"]


def test_build_args_hr_jobs_detail():
	assert _build_args("boss_hr_jobs_detail", {"enc_job_id": "abc123"}) == ["hr", "jobs", "detail", "abc123"]


def test_build_args_export_minimal():
	args = _build_args("boss_export", {"query": "python"})
	assert args == ["export", "python"]


def test_build_args_export_full():
	args = _build_args("boss_export", {
		"query": "golang",
		"url": "https://www.zhipin.com/web/geek/job?query=golang",
		"city": "深圳",
		"salary": "20-50K",
		"experience": "3-5年",
		"education": "本科",
		"industry": "互联网",
		"scale": "100-499人",
		"stage": "B轮",
		"job_type": "全职",
		"count": 100,
		"format": "json",
		"output_file": "/tmp/out.json",
		"include_private": True,
	})
	assert args[0] == "export"
	assert "golang" in args
	assert "--url" in args
	assert "--city" in args and "深圳" in args
	assert "--salary" in args and "20-50K" in args
	assert "--experience" in args
	assert "--education" in args
	assert "--industry" in args
	assert "--scale" in args
	assert "--stage" in args
	assert "--job-type" in args
	assert "--count" in args and "100" in args
	assert "--format" in args and "json" in args
	assert "-o" in args and "/tmp/out.json" in args
	assert "--include-private" in args


def test_build_args_export_url_only():
	args = _build_args("boss_export", {"url": "https://www.zhipin.com/web/geek/job?query=java"})
	assert args[0] == "export"
	assert "--url" in args
	assert "https://www.zhipin.com/web/geek/job?query=java" in args
	# query 未传，不应出现裸位置参数（url 值跟在 --url 后面不算）
	url_idx = args.index("--url")
	positional = [a for i, a in enumerate(args) if not a.startswith("--") and a != "export" and i != url_idx + 1]
	assert len(positional) == 0


def test_build_args_export_forwards_empty_query_and_url_to_cli_diagnostics():
	"""显式空串要原样下发（Issue #958）：CLI 对 `export --url ""` 有专门诊断
	（「--url 的值不能为空」），真值判断会把空值化装成没传，Agent 收到的就是
	误导性的「未提供 query」。与 #872 空备注清空同一取舍。"""
	assert _build_args("boss_export", {"query": ""}) == ["export", ""]
	assert _build_args("boss_export", {"url": ""}) == ["export", "--url", ""]
	assert _build_args("boss_export", {"query": "python", "url": ""}) == ["export", "python", "--url", ""]
	# 未传与传 None 仍等价：不出现裸位置参数 / --url
	assert _build_args("boss_export", {}) == ["export"]
	assert _build_args("boss_export", {"query": None, "url": None}) == ["export"]


def test_build_args_export_format_default_omitted():
	args = _build_args("boss_export", {"query": "前端"})
	assert "--format" not in args


def test_build_args_export_include_private_false_omitted():
	args = _build_args("boss_export", {"query": "前端", "include_private": False})
	assert "--include-private" not in args


def test_hr_last_messages_friend_ids_declares_min_items():
	"""空数组与不传必须在 schema 上可区分（Issue #1218）。"""
	tool = next(item for item in TOOLS if item.name == "boss_hr_last_messages")
	assert tool.input_schema["properties"]["friend_ids"]["minItems"] == 1


def test_batch_greet_query_declares_non_empty():
	"""空关键词与不传必须在 schema 上可区分（Issue #1490）。"""
	tool = next(item for item in TOOLS if item.name == "boss_batch_greet")
	assert tool.input_schema["properties"]["query"]["minLength"] == 1


def test_call_tool_rejects_empty_friend_ids_array(monkeypatch):
	"""friend_ids=[] 不能退化成抓取当前页候选人并发起平台请求（Issue #1218）。"""
	from types import SimpleNamespace

	from boss_agent_cli import mcp_server
	from mcp.types import CallToolRequestParams

	monkeypatch.setattr(mcp_server, "TextContent", SimpleNamespace)
	monkeypatch.setattr(mcp_server, "CallToolResult", SimpleNamespace)

	async def fake_run(*args, **kwargs):
		raise AssertionError("空数组不应触达 CLI")

	monkeypatch.setattr(mcp_server, "_run_boss_async", fake_run)

	result = asyncio.run(
		mcp_server.call_tool(
			None,
			CallToolRequestParams(name="boss_hr_last_messages", arguments={"friend_ids": []}),
		)
	)

	payload = json.loads(result.content[0].text)
	assert result.is_error is True
	assert payload["error"]["code"] == "INVALID_PARAM"
	assert "friend_ids" in payload["error"]["message"]
	assert "至少" in payload["error"]["message"]


# ── Issue #1490 / #1494：batch-greet 的空关键词与数量上限 ────────────


def _run_cli_in_process(tmp_path: Path):
	"""把 MCP 映射出的 argv 交给真实 Click 入口解析，返回 CLI 信封。"""

	async def fake_run(*args, **kwargs):
		result = CliRunner().invoke(cli, ["--json", "--data-dir", str(tmp_path), *args])
		return json.loads(result.output)

	return fake_run


@pytest.mark.parametrize("query, expected", [("", "至少需要 1 个字符"), ("   ", "搜索关键词不能为空")])
def test_call_tool_batch_greet_rejects_blank_query(monkeypatch, tmp_path, query, expected):
	"""空 / 纯空白 query 被拒，不能进入无关键词搜索（Issue #1490 / #1533）。

	空串在入口按 schema 的 `minLength: 1` 拦下；纯空白能过 minLength，仍由
	CLI 命令层拒绝。
	"""
	from types import SimpleNamespace

	from boss_agent_cli import mcp_server
	from mcp.types import CallToolRequestParams

	monkeypatch.setattr(mcp_server, "TextContent", SimpleNamespace)
	monkeypatch.setattr(mcp_server, "CallToolResult", SimpleNamespace)
	monkeypatch.setattr(mcp_server, "_run_boss_async", _run_cli_in_process(tmp_path))

	result = asyncio.run(
		mcp_server.call_tool(
			None,
			CallToolRequestParams(name="boss_batch_greet", arguments={"query": query}),
		)
	)

	payload = json.loads(result.content[0].text)
	assert result.is_error is True
	assert payload["ok"] is False
	assert payload["error"]["code"] == "INVALID_PARAM"
	assert expected in payload["error"]["message"]


def test_call_tool_batch_greet_rejects_limit_above_schema_maximum(monkeypatch, tmp_path):
	"""limit 越界不能交给 CLI 静默截断到 10（Issue #1494）。"""
	from types import SimpleNamespace

	from boss_agent_cli import mcp_server
	from mcp.types import CallToolRequestParams

	monkeypatch.setattr(mcp_server, "TextContent", SimpleNamespace)
	monkeypatch.setattr(mcp_server, "CallToolResult", SimpleNamespace)
	monkeypatch.setattr(mcp_server, "_run_boss_async", _run_cli_in_process(tmp_path))

	result = asyncio.run(
		mcp_server.call_tool(
			None,
			CallToolRequestParams(
				name="boss_batch_greet", arguments={"query": "g", "limit": 50},
			),
		)
	)

	payload = json.loads(result.content[0].text)
	assert result.is_error is True
	assert payload["ok"] is False
	assert payload["error"]["code"] == "INVALID_PARAM"
	assert "50" in payload["error"]["message"]


# ── Issue #1236：wizard 空步骤与 argv 文本边界 ────────────────────────


def test_wizard_schema_declares_non_empty_requested_steps():
	tool = next(item for item in TOOLS if item.name == "boss_wizard")
	requested = tool.input_schema["properties"]["requested_steps"]

	assert requested["minItems"] == 1
	assert "空数组非法" in requested["description"]


def test_call_tool_rejects_empty_wizard_steps_before_spawn(monkeypatch):
	from boss_agent_cli import mcp_server
	from types import SimpleNamespace

	from mcp.types import CallToolRequestParams

	monkeypatch.setattr(mcp_server, "TextContent", SimpleNamespace)
	monkeypatch.setattr(mcp_server, "CallToolResult", SimpleNamespace)

	called = []

	async def fake_run(*args, **kwargs):
		called.append(args)
		raise AssertionError("空 requested_steps 不应触达 CLI")

	monkeypatch.setattr(mcp_server, "_run_boss_async", fake_run)
	result = asyncio.run(
		mcp_server.call_tool(
			None,
			CallToolRequestParams(
				name="boss_wizard",
				arguments={
					"action": "run",
					"role": "candidate",
					"platform": "zhipin",
					"goal": "greet",
					"inputs": {"security_id": "sec-1", "job_id": "job-1", "message": "您好"},
					"requested_steps": [],
				},
			),
		)
	)

	payload = json.loads(result.content[0].text)
	assert result.is_error is True
	assert payload["ok"] is False
	assert payload["error"]["code"] == "INVALID_PARAM"
	assert "至少需要 1 个元素" in payload["error"]["message"]
	assert called == []


@pytest.mark.parametrize(
	("value", "expected"),
	[("a\x00b", "NUL"), ("\ud800", "代理项")],
	ids=["nul", "surrogate"],
)
def test_call_tool_rejects_unsafe_argv_text(monkeypatch, value, expected):
	from boss_agent_cli import mcp_server
	from types import SimpleNamespace

	from mcp.types import CallToolRequestParams

	monkeypatch.setattr(mcp_server, "TextContent", SimpleNamespace)
	monkeypatch.setattr(mcp_server, "CallToolResult", SimpleNamespace)

	called = []

	async def fake_run(*args, **kwargs):
		called.append(args)
		raise AssertionError("非法文本不应触达 CLI")

	monkeypatch.setattr(mcp_server, "_run_boss_async", fake_run)
	result = asyncio.run(
		mcp_server.call_tool(
			None, CallToolRequestParams(name="boss_search", arguments={"query": value})
		)
	)

	payload = json.loads(result.content[0].text)
	assert result.is_error is True
	assert payload["error"]["code"] == "INVALID_PARAM"
	assert expected in payload["error"]["message"]
	assert called == []


def test_call_tool_rejects_surrogate_nested_in_wizard_inputs(monkeypatch):
	from boss_agent_cli import mcp_server
	from types import SimpleNamespace

	from mcp.types import CallToolRequestParams

	monkeypatch.setattr(mcp_server, "TextContent", SimpleNamespace)
	monkeypatch.setattr(mcp_server, "CallToolResult", SimpleNamespace)

	called = []

	async def fake_run(*args, **kwargs):
		called.append(args)
		raise AssertionError("非法文本不应触达 CLI")

	monkeypatch.setattr(mcp_server, "_run_boss_async", fake_run)
	result = asyncio.run(
		mcp_server.call_tool(
			None,
			CallToolRequestParams(
				name="boss_wizard",
				arguments={
					"action": "run",
					"role": "candidate",
					"platform": "zhipin",
					"goal": "ai_assist",
					"inputs": {"resume": "default", "prompt": "\ud800"},
				},
			),
		)
	)

	payload = json.loads(result.content[0].text)
	assert result.is_error is True
	assert payload["error"]["code"] == "INVALID_PARAM"
	assert "代理项" in payload["error"]["message"]
	assert called == []


def test_sync_run_boss_rejects_unsafe_text_before_spawn(monkeypatch):
	def fail(*args, **kwargs):
		raise AssertionError("非法文本不应启动子进程")

	monkeypatch.setattr(subprocess, "run", fail)
	result = _run_boss("search", "a\x00b")

	assert result["ok"] is False
	assert result["error"]["code"] == "INVALID_PARAM"
	assert "NUL" in result["error"]["message"]
