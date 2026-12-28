"""工具 usage 元数据的契约守卫（全部离线）。

usage 指引是「纯新增」的可选字段：未登记的工具导出的描述与结构必须保持不变；
登记了的工具在三种工具格式导出与运行时 tools/list 里看到同一份指引文本；
指引引用的替代工具名必须真实存在。语义说明见 docs/tool-usage-metadata.md。
"""

import json
import re

import pytest
from click.testing import CliRunner

from boss_agent_cli import mcp_server
from boss_agent_cli.main import cli
from boss_agent_cli.mcp_tools import TOOLS
from boss_agent_cli.schema.data import SCHEMA_DATA
from boss_agent_cli.schema.formats import (
	format_anthropic_tools,
	format_mcp_tools,
	format_openai_tools,
)
from boss_agent_cli.schema.tool_catalog import build_tool_catalog
from boss_agent_cli.schema.usage_metadata import (
	USAGE_METADATA,
	render_usage_section,
	usage_for,
)


def _catalog_by_name() -> dict[str, object]:
	return {tool.name: tool for tool in build_tool_catalog()}


def test_usage_metadata_only_covers_shipped_tools():
	"""登记的 usage 键与替代方案里引用的工具名都必须是真实工具名。"""
	names = {tool.name for tool in build_tool_catalog()}
	unknown = sorted(set(USAGE_METADATA) - names)
	assert not unknown, f"usage 登记了不存在的工具: {unknown}"

	boundaries = re.compile(r"boss_[a-z0-9_]+")
	unknown_references: list[str] = []
	for tool_name, usage in USAGE_METADATA.items():
		for token in boundaries.findall(str(usage.get("alternatives", ""))):
			if token not in names:
				unknown_references.append(f"{tool_name}: {token}")
	assert not unknown_references, f"替代方案引用了不存在的工具: {unknown_references}"


def test_usage_metadata_covers_high_value_pairs():
	"""本轮高价值易混对必须登记；新增登记时同步更新本清单。"""
	expected = {
		"boss_search",
		"boss_greet",
		"boss_apply",
		"boss_batch_greet",
		"boss_hr_collect",
		"boss_hr_greet",
		"boss_wizard",
		"boss_ai_suggest",
		"boss_hr_location",
		"boss_clean",
		"boss_agent_run",
		"boss_resume_delete",
		"boss_hr_accept_resume",
		"boss_hr_request_resume",
	}
	assert expected <= set(USAGE_METADATA), f"缺少高价值工具的 usage: {sorted(expected - set(USAGE_METADATA))}"
	for tool_name, usage in USAGE_METADATA.items():
		assert usage, tool_name
		assert set(usage) <= {"target", "use_when", "avoid_when", "alternatives"}, tool_name
		assert str(usage.get("target", "")).strip(), f"{tool_name} 缺少 target"
		assert str(usage.get("use_when", "")).strip(), f"{tool_name} 缺少 use_when"
		assert str(usage.get("avoid_when", "")).strip(), f"{tool_name} 缺少 avoid_when"


def test_unregistered_tools_keep_byte_identical_description():
	"""未登记 usage 的工具描述保持原样：不以指引小节结尾。"""
	for tool in build_tool_catalog():
		if tool.name not in USAGE_METADATA:
			assert tool.usage is None, tool.name
			assert "工具选择指引" not in tool.description, tool.name


def test_registered_tools_carry_usage_field_and_appended_section():
	"""登记的工具带 usage 字段，描述末尾有指引小节且不重复可用性前缀。"""
	for tool_name, usage in USAGE_METADATA.items():
		tool = _catalog_by_name()[tool_name]
		assert tool.usage == usage, tool_name
		assert tool.description.endswith(render_usage_section(usage)), tool_name
		assert tool.description.count("可用性:") <= 1, tool_name


def test_usage_section_renders_only_given_keys_in_order():
	"""只渲染给出的键，按固定顺序；空 usage 渲染为空文本。"""
	assert render_usage_section({}) == ""
	section = render_usage_section({"avoid_when": "只答避免", "target": "只答适用"})
	assert section.startswith("\n工具选择指引：")
	assert section.index("【适用范围】") < section.index("【何时避免】")
	assert "【何时使用】" not in section and "【替代方案】" not in section


def test_usage_for_returns_none_for_unknown_tools():
	assert usage_for("boss_cities") is None
	assert usage_for("boss_search") is not None


@pytest.mark.parametrize("output_format", ["openai-tools", "anthropic-tools", "mcp-tools"])
def test_every_tool_format_carries_the_same_usage_section(output_format):
	"""三种导出格式的指引文本与共享目录逐工具一致（纯描述文本，不加新键）。"""
	shared = _catalog_by_name()
	if output_format == "openai-tools":
		exported = {tool["function"]["name"]: tool["function"]["description"] for tool in format_openai_tools(SCHEMA_DATA)}
	elif output_format == "anthropic-tools":
		exported = {tool["name"]: tool["description"] for tool in format_anthropic_tools(SCHEMA_DATA)}
	else:
		exported = {tool["name"]: tool["description"] for tool in format_mcp_tools(SCHEMA_DATA)}
	for tool_name in USAGE_METADATA:
		assert exported[tool_name].startswith(shared[tool_name].description), f"{output_format}: {tool_name}"
		assert exported[tool_name].count(render_usage_section(USAGE_METADATA[tool_name])) == 1, f"{output_format}: {tool_name}"
	for tool_name, tool in shared.items():
		if tool_name not in USAGE_METADATA:
			assert "工具选择指引" not in exported[tool_name], f"{output_format}: {tool_name}"


def test_runtime_tools_list_matches_exported_usage_section():
	"""运行时 TOOLS 与 mcp-tools 导出的指引文本同源。"""
	exported = {tool["name"]: tool["description"] for tool in format_mcp_tools(SCHEMA_DATA)}
	runtime = {tool.name: tool.description for tool in mcp_server.TOOLS}
	for tool_name in USAGE_METADATA:
		assert runtime[tool_name] == exported[tool_name], tool_name


def test_schema_cli_output_carries_usage_in_descriptions(tmp_path):
	"""`boss schema --format mcp-tools` 的 CLI 输出带指引；native 顶层不带 usage 键。"""
	runner = CliRunner()
	result = runner.invoke(cli, ["--data-dir", str(tmp_path), "schema", "--format", "mcp-tools"])
	assert result.exit_code == 0, result.output
	assert "工具选择指引" in result.output
	payload = json.loads(result.output)["data"]["tools"]
	assert set(payload[0]) == {"name", "description", "inputSchema", "outputSchema", "annotations"}
	native = runner.invoke(cli, ["--data-dir", str(tmp_path), "schema"])
	assert native.exit_code == 0, native.output
	assert '"usage"' not in native.output
	assert "工具选择指引" not in native.output


def test_tool_count_is_unchanged_by_usage_metadata():
	"""usage 是纯新增：工具计数不变，全部工具仍可从 TOOLS 回溯。"""
	assert len(build_tool_catalog()) == len(TOOLS) == 92
