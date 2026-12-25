"""工具目录完备性守卫：文档里点名的工具必须真实存在，四个工具表面必须同源。

分工说明（避免与既有守卫重复）：

- ``tests/test_agent_docs.py`` 校验文档中的**能力计数**（顶层命令数 / MCP 工具数）
  与 ``SCHEMA_DATA`` / 运行时 ``TOOLS`` 一致；本文件不重复计数断言。
- ``tests/test_tool_usage_metadata.py`` 校验 ``usage`` 登记键与 ``alternatives``
  引用的工具名真实存在、指引文本跨格式一致；本文件不重复 usage 语义断言。
- ``tests/test_schema_tool_annotations_2997.py`` / ``test_mcp_tool_annotations_2993.py``
  校验只读注解跨表面一致；本文件不重复注解断言。

本文件补上三个此前无人守护的维度（参考 deepseek-harness 的生成式工具目录 +
完备性守卫思路，最小侵入落地）：

1. ``docs/tool-usage-metadata.md`` / ``.en.md`` 表格里点名的工具名必须真实
   存在——拼写漂移（如 ``boss_hr_collectt``）不会破坏任何现有守卫，文档却已
   在误导宿主 Agent。
2. 两份 llms.txt 声明的信封版本必须与运行时信封 ``SCHEMA_VERSION`` 一致——
   信封升版而文档不动的漂移此前无人拦截。
3. ``boss schema`` 的四种工具格式（native 内嵌目录 / openai / anthropic /
   mcp-tools）与运行时 MCP ``TOOLS`` 必须是**同一目录的同一批工具**（名称集合
   与顺序一致）——「新工具不可能静默缺席某个导出表面」。
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from click.testing import CliRunner

from boss_agent_cli.main import cli
from boss_agent_cli.mcp_tools import TOOLS
from boss_agent_cli.schema.data import SCHEMA_DATA
from boss_agent_cli.schema.formats import (
	format_anthropic_tools,
	format_mcp_tools,
	format_openai_tools,
)
from boss_agent_cli.schema.tool_catalog import native_crawl_mcp_tools
from boss_agent_cli.services.operation_identity import SCHEMA_VERSION


ROOT = Path(__file__).resolve().parents[1]

# 文档「覆盖范围」表格行首点名的工具：``| `boss_search` | …`` 形态。
# 只取表格行首列，避免把正文里引用的 Python 包名（boss_agent_cli）等误当工具名。
_USAGE_TABLE_ROW = re.compile(r"^\|\s*`boss_[a-z0-9_]+`\s*\|", re.MULTILINE)
_TOOL_NAME_TOKEN = re.compile(r"\bboss_[a-z0-9_]+\b")


def _catalog_tool_names() -> list[str]:
	"""共享工具目录的工具名（含顺序）。"""
	return [tool.name for tool in TOOLS]


def test_usage_metadata_docs_only_name_real_tools() -> None:
	"""tool-usage-metadata 双语文档表格里的工具名必须真实存在。

	只核对「文档点名的工具名都在目录里」这一方向：文档不应引用已删除或不存在的
	工具。``USAGE_METADATA`` 登记键与 ``alternatives`` 引用由
	``test_tool_usage_metadata.py`` 守护，这里补的是 Markdown 表格文本维度
	（只取「覆盖范围」表格行首的工具名列）。
	"""
	catalog = set(_catalog_tool_names())
	for relative in ("docs/tool-usage-metadata.md", "docs/tool-usage-metadata.en.md"):
		content = (ROOT / relative).read_text(encoding="utf-8")
		named = {
			_TOOL_NAME_TOKEN.search(row).group(0)
			for row in _USAGE_TABLE_ROW.findall(content)
		}
		unknown = sorted(named - catalog)
		assert not unknown, f"{relative} 点名了目录中不存在的工具: {unknown}"
		assert named, f"{relative} 应至少点名一个工具"


def test_llms_txt_envelope_version_matches_runtime() -> None:
	"""两份 llms.txt 声明的信封版本必须与运行时 SCHEMA_VERSION 一致。

	``test_agent_docs.py`` 守护 llms.txt 的版本与能力计数，但 ``(envelope X.Y)``
	这一处此前没有守卫：信封 schema 升版时文档很容易停留在旧值。
	"""
	for relative in ("llms.txt", "demo/llms.txt"):
		content = (ROOT / relative).read_text(encoding="utf-8")
		match = re.search(r"\(envelope (\d+\.\d+)\)", content)
		assert match, f"{relative} 缺少 (envelope X.Y) 版本声明"
		assert match.group(1) == SCHEMA_VERSION, (
			f"{relative} 写着 envelope {match.group(1)}，运行时信封实为 {SCHEMA_VERSION}"
		)


def test_native_schema_embedded_tools_match_shared_catalog() -> None:
	"""native schema 内嵌的 crawl 工具必须是共享目录的真实子集（同名同序）。

	``commands.crawl.mcp_tools`` 与 ``--format mcp-tools`` 导出共用同一份规范化
	结果（Issue #1536）；名称必须能在共享目录中找到且保持目录顺序，防止内嵌
	目录引用已改名/已删除的工具或顺序漂移。
	"""
	catalog = _catalog_tool_names()
	embedded = [tool["name"] for tool in native_crawl_mcp_tools(SCHEMA_DATA)]
	assert embedded, "native schema 应内嵌 crawl 工具目录条目"
	positions = [catalog.index(name) for name in embedded]
	assert positions == sorted(positions), "native 内嵌工具在共享目录中的顺序发生漂移"
	unknown = sorted(set(embedded) - set(catalog))
	assert not unknown, f"native schema 内嵌了共享目录之外的工具: {unknown}"


def test_all_tool_export_surfaces_share_one_catalog() -> None:
	"""四种工具格式导出与运行时 TOOLS 是同一目录的同一批工具（名称与顺序）。

	``test_schema_tool_annotations_2997.py`` 已核对 mcp-tools 导出与运行时
	``tools/list`` 的注解一致；这里补名称集合维度的全表面守卫：openai /
	anthropic / mcp-tools 三种导出与运行时 ``TOOLS`` 必须逐位同名，任何新工具
	漏进某个导出表面都会红灯。
	"""
	runtime = _catalog_tool_names()

	openai = [tool["function"]["name"] for tool in format_openai_tools(SCHEMA_DATA)]
	anthropic = [tool["name"] for tool in format_anthropic_tools(SCHEMA_DATA)]
	mcp = [tool["name"] for tool in format_mcp_tools(SCHEMA_DATA)]

	assert openai == runtime, "openai-tools 导出与共享目录不一致"
	assert anthropic == runtime, "anthropic-tools 导出与共享目录不一致"
	assert mcp == runtime, "mcp-tools 导出与共享目录不一致"


def test_schema_cli_mcp_tools_output_lists_catalog(tmp_path: Path) -> None:
	"""``boss schema --format mcp-tools`` 的 CLI 输出与共享目录同名同序。"""
	runner = CliRunner()
	result = runner.invoke(
		cli,
		["--data-dir", str(tmp_path), "schema", "--format", "mcp-tools"],
	)
	assert result.exit_code == 0, result.output
	envelope = json.loads(result.output)
	exported = [tool["name"] for tool in envelope["data"]["tools"]]
	assert exported == _catalog_tool_names(), "CLI mcp-tools 输出与共享目录不一致"
