"""`boss schema` native 输出携带文档指针，指向仓库内真实存在的文档。

宿主 Agent 从契约直接跳到对应文档，不必记住 URL（open-vetta「契约随包发布」思想）。
指针只做「新增键」的加法：不改七键信封、不改 schema_version，也不进 openai/anthropic/
mcp 三种工具导出（它们的契约是逐工具参数，文档指针只在 native 顶层提供一次）。
"""

import json
from pathlib import Path

from click.testing import CliRunner

from boss_agent_cli.main import cli
from boss_agent_cli.schema.data import SCHEMA_DATA


ROOT = Path(__file__).resolve().parents[1]


def _doc_pointer_paths() -> dict[str, str]:
	docs = SCHEMA_DATA.get("docs")
	assert isinstance(docs, dict), "SCHEMA_DATA 应含 docs 文档指针段"
	return {key: value for key, value in docs.items() if isinstance(value, str)}


def test_schema_data_declares_doc_pointers():
	"""顶层 docs 段必须覆盖入口、快速上手、能力矩阵、排障四个核心指针。"""
	paths = _doc_pointer_paths()
	for key in ("readme", "agent_quickstart", "capability_matrix", "troubleshooting"):
		assert key in paths, f"docs 缺少 {key} 指针"


def test_schema_doc_pointers_resolve_to_existing_files():
	"""每个文档指针都指向仓库内真实存在的文件（离线存在性断言）。"""
	missing = [
		f"{key} -> {path}"
		for key, path in _doc_pointer_paths().items()
		if not (ROOT / path).exists()
	]
	assert not missing, f"以下 docs 指针指向不存在的文件: {missing}"


def test_schema_doc_pointers_are_repo_relative():
	"""指针用仓库相对路径，宿主可自行拼接在线站点；不接受绝对路径或 URL。"""
	for key, path in _doc_pointer_paths().items():
		assert not path.startswith("/"), f"{key} 应为仓库相对路径，实际为绝对路径"
		assert "://" not in path, f"{key} 不应写死 URL（相对路径可由站点拼接）"


def test_native_schema_output_carries_doc_pointers():
	"""native 输出的 data 里能直接读到 docs 指针，且与 SCHEMA_DATA 一致。"""
	result = CliRunner().invoke(cli, ["schema"])
	assert result.exit_code == 0, result.output
	data = json.loads(result.output)["data"]
	assert data["docs"] == SCHEMA_DATA["docs"]


def test_tool_export_formats_stay_doc_pointer_free():
	"""三种工具导出仍是纯工具列表：文档指针只在 native 顶层提供一次。"""
	runner = CliRunner()
	for output_format in ("openai-tools", "anthropic-tools", "mcp-tools"):
		result = runner.invoke(cli, ["schema", "--format", output_format])
		assert result.exit_code == 0, result.output
		data = json.loads(result.output)["data"]
		assert "docs" not in data, f"{output_format} 不应携带 docs 指针"
