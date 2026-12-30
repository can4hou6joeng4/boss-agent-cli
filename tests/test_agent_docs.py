import importlib.util
import json
import re
import subprocess
import sys
import types
from pathlib import Path
from unittest.mock import MagicMock

import pytest


ROOT = Path(__file__).resolve().parents[1]


def _read(path: str) -> str:
	return (ROOT / path).read_text(encoding="utf-8")


def _existing(paths: list[str] | tuple[str, ...]) -> list[str]:
	return [path for path in paths if (ROOT / path).exists()]


def _doc_paths_for_compliance_guardrails() -> list[str]:
	return _existing([
		"README.md",
		"README.en.md",
		"AGENTS.md",
		"CLAUDE.md",
		"docs/agent-quickstart.md",
		"docs/agent-quickstart.en.md",
		"docs/capability-matrix.md",
		"docs/capability-matrix.en.md",
		"docs/platform-risk.md",
		"docs/platform-risk.en.md",
		"mcp-server/README.md",
		"mcp-server/README.en.md",
		"SECURITY.md",
	])


def _extract_readme_badges(path: str) -> list[tuple[str, str, str]]:
	content = _read(path)
	header = content.split("</div>", 1)[0]
	return re.findall(r"\[!\[([^\]]+)\]\(([^)]+)\)\]\(([^)]+)\)", header)


def _load_mcp_tools() -> list:
	# 真 SDK 装了就用真的——本文件只读 TOOLS 的名字与数量，真 SDK 完全够用，
	# 而且这样才不会出现「单跑本文件用 mock、跟着全套跑用真 SDK」这种按收集顺序
	# 变结果的情况（`sys.modules.setdefault` 在全套里是 no-op）。mock 只在
	# 未安装 mcp extra 的环境里兜底。
	try:
		import mcp.server  # noqa: F401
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
		# mcp 2.x 的 handler 收 (ctx, params) 并返回 Result 对象，mcp_server 因此还需这四个类型。
		for _name in ("CallToolRequestParams", "CallToolResult", "ListToolsResult", "PaginatedRequestParams"):
			setattr(_mcp_types, _name, type(_name, (), {"__init__": lambda self, **kw: self.__dict__.update(kw)}))
		_mcp_mock.server = _mcp_server
		_mcp_mock.types = _mcp_types

		sys.modules.setdefault("mcp", _mcp_mock)
		sys.modules.setdefault("mcp.server", _mcp_server)
		sys.modules.setdefault("mcp.server.stdio", _mcp_stdio)
		sys.modules.setdefault("mcp.types", _mcp_types)

	spec = importlib.util.spec_from_file_location("boss_mcp_server", ROOT / "mcp-server/server.py")
	assert spec and spec.loader
	module = importlib.util.module_from_spec(spec)
	spec.loader.exec_module(module)
	return module.TOOLS


def test_agent_quickstart_exists_and_has_core_sections():
	path = ROOT / "docs/agent-quickstart.md"
	assert path.exists(), "docs/agent-quickstart.md should exist"
	content = _read("docs/agent-quickstart.md")
	assert "# Agent Quickstart" in content
	assert "## 1) 安装与环境准备" in content
	assert "## 2) 三步跑通 Agent workflow" in content
	assert "## 3) 失败恢复与排障" in content
	assert "[Capability Matrix](capability-matrix.md)" in content


def test_agent_quickstart_documents_both_busy_contracts():
	"""两个并发互斥错误码要在两份快速上手里同时出现（Issue #1033）。

	3.4.4 新增 `CRAWL_BUSY` 后，Agent 的错误码清单只写了同类的 `WORKFLOW_BUSY`；
	只补一侧或只补一个码，都会让 Agent 在并发恢复被拒时找不到处理说明。
	"""
	for name in ("docs/agent-quickstart.md", "docs/agent-quickstart.en.md"):
		content = _read(name)
		assert "`WORKFLOW_BUSY`" in content, name
		assert "`CRAWL_BUSY`" in content, name


def test_capability_matrix_exists_and_covers_core_capabilities():
	path = ROOT / "docs/capability-matrix.md"
	assert path.exists(), "docs/capability-matrix.md should exist"
	content = _read("docs/capability-matrix.md")
	assert "# Capability Matrix" in content
	assert "| 能力 | CLI 命令 |" in content
	assert "`boss schema`" in content
	assert "`boss search`" in content
	assert "`boss detail`" in content
	assert "`boss greet`" in content
	assert "`boss pipeline`" in content
	assert "`boss digest`" in content
	assert "`boss config`" in content
	assert "`boss clean`" in content
	assert "39 个顶层命令" in content
	assert "16 个一级招聘者子命令" in content
	assert "`zhipin`" in content
	assert "zhilian" not in content
	assert "智联" not in content
	assert "qiancheng" not in content
	assert "51job" not in content


def test_readme_documents_current_registered_platforms():
	readme = _read("README.md")
	readme_en = _read("README.en.md")
	matrix_en = _read("docs/capability-matrix.en.md")

	assert "当前注册平台为 `zhipin`（BOSS 直聘）" in readme
	assert "BOSS 直聘 (`zhipin`)" in readme
	assert "zhilian" not in readme
	assert "智联" not in readme
	assert "qiancheng" not in readme
	assert "51job" not in readme

	assert "`zhipin` (BOSS Zhipin) is the only registered platform" in readme_en
	assert "BOSS Zhipin (`zhipin`)" in readme_en
	assert "zhilian" not in readme_en
	assert "zhaopin" not in readme_en.lower()
	assert "qiancheng" not in readme_en
	assert "51job" not in readme_en
	assert "zhilian" not in matrix_en
	assert "zhaopin" not in matrix_en.lower()
	assert "qiancheng" not in matrix_en
	assert "51job" not in matrix_en


def test_readme_links_to_new_docs():
	"""根 SKILL.md 已迁至独立仓库 boss-skill，README 是本仓库的文档导航入口。"""
	readme = _read("README.md")
	assert "[Agent Quickstart](docs/agent-quickstart.md)" in readme
	assert "[Capability Matrix](docs/capability-matrix.md)" in readme


def test_mcp_readme_links_to_quickstart_and_matrix():
	content = _read("mcp-server/README.md")
	assert "[Agent Quickstart](../docs/agent-quickstart.md)" in content
	assert "[Capability Matrix](../docs/capability-matrix.md)" in content


def test_readme_badge_policy_exists_and_has_core_rules():
	content = _read("docs/maintainer/readme-badge-policy.md")
	assert "# README 第三方 Badge 准入标准" in content
	assert "`README.md` / `README.en.md`" in content
	assert "### 一类：默认允许" in content
	assert "### 二类：默认不允许" in content
	assert "### 4. 双语 README 对称" in content
	assert "### 6. 不形成未经批准的背书" in content


def test_readme_homepage_badges_stay_bilingual_and_symmetric():
	readme_badges = _extract_readme_badges("README.md")
	readme_en_badges = _extract_readme_badges("README.en.md")

	assert readme_badges, "README.md 首页应存在 badge 区"
	assert readme_en_badges, "README.en.md 首页应存在 badge 区"
	assert readme_badges == readme_en_badges, (
		"README 首页 badge 必须保持中英文对称；若新增或删除 badge，"
		"应同步更新 README.md 与 README.en.md 的同一组 badge"
	)


def test_schema_description_mentions_current_top_level_command_count():
	from boss_agent_cli.schema.data import SCHEMA_DATA

	count = len(SCHEMA_DATA["commands"])
	assert f"{count} 个顶层命令" in SCHEMA_DATA["description"]


def test_readme_en_mentions_current_mcp_tool_count():
	content = _read("README.en.md")
	tool_count = len(_load_mcp_tools())
	assert f"MCP server with {tool_count} tools" in content
	assert "[Roadmap](ROADMAP.en.md)" in content


def test_llms_txt_reports_current_version_and_counts():
	"""`llms.txt` 是 Agent 的入口索引：版本与计数必须与代码一致。

	它曾把版本停在 3.0.0，连着两个 minor 版本没人发现——README 与
	capability-matrix 的计数都有守卫，而这份机器入口没有任何测试。
	"""
	from boss_agent_cli import __version__
	from boss_agent_cli.main import cli
	from boss_agent_cli.schema.data import SCHEMA_DATA

	content = _read("llms.txt")
	recruiter_subcommands = len(cli.commands["hr"].commands)

	assert f"Current version: {__version__}" in content
	assert f"{len(SCHEMA_DATA['commands'])} top-level commands" in content
	assert f"{recruiter_subcommands} first-level recruiter subcommands" in content
	assert f"{len(_load_mcp_tools())} implemented MCP tools" in content


def test_llms_files_describe_stdout_and_data_boundaries_accurately():
	for path in ("llms.txt", "demo/llms.txt"):
		content = _read(path)
		assert "structured results in non-interactive or Agent machine mode (excluding help and version output)" in content
		assert "interactive TTY wizard renders to stderr and leaves stdout empty" in content
		assert "No runtime telemetry is collected" in content
		assert "Platform business requests are sent to BOSS Zhipin" in content
		assert "remote AI" in content or "remote AI provider" in content
		assert "data stays on this machine" not in content
		assert "Every command emits" not in content


def test_llms_txt_doc_links_resolve():
	"""`llms.txt` 里的文档链接必须都指向仓库内真实存在的文件。"""
	content = _read("llms.txt")
	links = re.findall(r"\]\((docs/[^)#]+)\)", content)

	assert links, "llms.txt 应至少链接 Agent quickstart / commands / capability matrix"
	missing = [path for path in links if not (ROOT / path).exists()]
	assert not missing, f"以下 llms.txt 链接指向不存在的文件: {missing}"


def test_readme_command_groups_cover_every_top_level_command():
	"""README 声称按工作流列出全部顶层命令，每个命令名都必须能在正文中找到。

	`mark` / `interviews` / `chat-summary` / `follow-up` 曾完全不在分组里，
	读者只能去 `docs/commands.md` 或 schema 才发现它们存在。`chat*` 这类通配
	写法也改成逐个列出，否则守卫无法确认范围。
	"""
	import re

	from boss_agent_cli.main import cli

	for path in ("README.md", "README.en.md"):
		content = _read(path)
		missing = [
			name
			for name in cli.commands
			if not re.search(rf"(?<![\w-]){re.escape(name)}(?![\w-])", content)
		]
		assert not missing, f"{path} 缺少顶层命令: {sorted(missing)}"


def test_readme_recruiter_sections_cover_every_schema_subcommand():
	"""招聘者功能摘要与命令分组不能漏掉 schema 中的一级子命令。

	顶层命令守卫只能确认 README 出现过 `hr`，无法发现招聘者子命令清单缺项。
	以 README 现有的两处 `hr ...` 清单为准分别提取，避免把正文里的偶然同名
	当作文档已覆盖；`collect` 新增时曾同时漏掉两处，因此保留显式回归断言。
	"""
	from boss_agent_cli.schema.data import SCHEMA_DATA

	section_patterns = {
		"summary": re.compile(
			r"^\s*-\s+\*\*(?:招聘者完整链路|Recruiter workflow)\*\*[：:][^\n]*?`hr\s+([^`]+)`",
			re.MULTILINE,
		),
		"group": re.compile(
			r"^\s*-\s+\*\*(?:招聘者|Recruiter)\*\*[：:][^\n]*?`hr\s+([^`]+)`",
			re.MULTILINE,
		),
	}
	subcommands = set(SCHEMA_DATA["commands"]["hr"]["subcommands"])

	for path in ("README.md", "README.en.md"):
		content = _read(path)
		sections: dict[str, set[str]] = {}
		for section, pattern in section_patterns.items():
			match = pattern.search(content)
			assert match, f"{path} 缺少招聘者 {section} 的子命令清单"
			sections[section] = {
				name.strip() for name in match.group(1).split("/") if name.strip()
			}

		documented = set().union(*sections.values())
		missing_from_readme = subcommands - documented
		assert not missing_from_readme, (
			f"{path} 的招聘者摘要与分组均缺少 schema 子命令: {sorted(missing_from_readme)}"
		)

		missing_from_group = subcommands - sections["group"]
		assert not missing_from_group, (
			f"{path} 的招聘者命令分组缺少 schema 子命令: {sorted(missing_from_group)}"
		)
		assert "collect" in sections["summary"], f"{path} 的招聘者功能摘要缺少 collect"
		assert "collect" in sections["group"], f"{path} 的招聘者命令分组缺少 collect"


# README 按工作流列出的命令组；顶层命令守卫只能确认组名出现过，发现不了二级
# 子命令清单的漂移（`ai config` / `ai reply` / `ai suggest` 曾整组漏列）。
_SUBCOMMAND_GROUP_SECTIONS = ("ai", "crawl", "agent", "favorites", "preset", "shortlist")


def _documented_group_subcommands(content: str, group: str) -> set[str]:
	"""从 README 的代码片段里收集某命令组已列出的二级子命令。

	兼容两种现有写法：紧凑斜杠式（`` `preset add/list/remove` ``）与逐条式
	（`` `ai analyze-jd` `ai polish` ... `` / `` `boss ai config` ``）。
	逐行解析并跳过代码围栏，避免 shell 续行或代码块内的反引号打断行内代码配对。
	"""
	documented: set[str] = set()
	in_fence = False
	for line in content.splitlines():
		if line.lstrip().startswith("```"):
			in_fence = not in_fence
			continue
		if in_fence:
			continue
		for span in re.findall(r"`([^`]+)`", line):
			span = span.strip()
			prefix = f"{group} "
			if span.startswith(prefix):
				remainder = span[len(prefix) :]
			elif span.startswith(f"boss {group} "):
				remainder = span[len(f"boss {group} ") :]
			else:
				continue
			for name in re.split(r"[/\s]+", remainder):
				name = name.strip()
				if name:
					documented.add(name)
	return documented


@pytest.mark.parametrize("group", _SUBCOMMAND_GROUP_SECTIONS)
def test_readme_lists_every_subcommand_of_group(group: str):
	"""README 的中英命令分组必须列出每个命令组的全部二级子命令。

	既有守卫只覆盖顶层命令与 `hr` 子命令；`ai` / `crawl` / `agent` /
	`favorites` / `preset` / `shortlist` 的二级子命令长期没有守卫，
	`ai config`、`ai reply`、`ai suggest` 曾整组漏列。这里从真实 Click 命令树
	取子命令名，按 README 现有写法提取比对，防止同类漂移复发。
	"""
	import click

	from boss_agent_cli.main import cli

	command = cli.commands[group]
	assert isinstance(command, click.Group), f"{group} 应是命令组"
	expected = set(command.commands)

	for path in ("README.md", "README.en.md"):
		documented = _documented_group_subcommands(_read(path), group)
		missing = expected - documented
		assert not missing, f"{path} 的 {group} 命令组缺少子命令: {sorted(missing)}"


def test_contributing_documents_current_schema_version():
	"""贡献指南的输出版本示例必须跟随运行时信封版本。"""
	from boss_agent_cli.services.operation_identity import SCHEMA_VERSION

	mismatches: list[str] = []
	for path in ("CONTRIBUTING.md", "CONTRIBUTING.en.md"):
		versions = set(re.findall(r'"schema_version"\s*:\s*"([^"]+)"', _read(path)))
		if not versions:
			mismatches.append(f"{path} 缺少 schema_version 输出示例")
		elif versions != {SCHEMA_VERSION}:
			mismatches.append(
				f"{path} 的 schema_version 应为 {SCHEMA_VERSION!r}，实际为 {sorted(versions)}"
			)
	assert not mismatches, "贡献指南的信封版本已漂移：\n" + "\n".join(mismatches)


def test_promotion_article_uses_complete_seven_key_envelope():
	"""推广长文的 JSON 示例必须保持完整七键信封，避免文案退化为缩水子集。"""
	from boss_agent_cli.services.operation_identity import ENVELOPE_KEYS, SCHEMA_VERSION

	content = _read("docs/marketing/promotion-article.md")
	blocks = re.findall(r"^```json[ \t]*\n(.*?)^```[ \t]*$", content, re.M | re.S)
	envelopes = []
	for block in blocks:
		parsed = json.loads(block)
		if isinstance(parsed, dict) and set(parsed) & ENVELOPE_KEYS:
			envelopes.append(parsed)

	assert envelopes, "推广长文应包含 JSON 信封示例"
	for envelope in envelopes:
		assert set(envelope) == ENVELOPE_KEYS, "推广长文 JSON 示例必须恰好包含七键信封"
		assert envelope["schema_version"] == SCHEMA_VERSION, "推广长文信封版本已漂移"


def test_command_references_document_hr_jobs_detail():
	"""中英文命令表都必须在 hr jobs 命令单元中列出 detail。"""
	pattern = re.compile(r"^\|\s*(`boss hr jobs[^|]+?)\s*\|", re.MULTILINE)
	detail = re.compile(r"(?<![\w-])detail(?![\w-])")

	mismatches: list[str] = []
	for path in ("docs/commands.md", "docs/commands.en.md"):
		match = pattern.search(_read(path))
		if not match:
			mismatches.append(f"{path} 缺少 hr jobs 命令行")
		elif not detail.search(match.group(1)):
			mismatches.append(f"{path} 的 hr jobs 命令单元缺少 detail")
	assert not mismatches, "命令参考缺少 hr jobs detail：\n" + "\n".join(mismatches)


def test_roadmap_points_to_release_channels_without_duplicating_them():
	"""路线图只保留方向与里程碑，逐版本记录归 CHANGELOG / GitHub Releases。

	ROADMAP 曾同时维护一份逐版本「已发布」列表；它是第三个需要发版同步的
	位置，而且曾落后两个大版本（v2.0.0 事件）。现在要求它链接到两个权威
	渠道，并禁止重新长出逐版本列表。
	"""
	for path, forbidden_heading in (
		("ROADMAP.md", "## 已发布"),
		("ROADMAP.en.md", "## Released"),
	):
		content = _read(path)
		assert "CHANGELOG.md" in content, path
		assert "github.com/can4hou6joeng4/boss-agent-cli/releases" in content, path
		assert forbidden_heading not in content, f"{path} 不应再维护逐版本发布列表"
		assert "- ✅ v" not in content, f"{path} 不应再出现逐版本发布条目"


def test_troubleshooting_documents_action_unconfirmed_evidence():
	"""ACTION_UNCONFIRMED 的 details 字段要写进排障表，用户才看得懂失败信封。"""
	for path in ("docs/troubleshooting.md", "docs/troubleshooting.en.md"):
		content = _read(path)
		assert "ACTION_UNCONFIRMED" in content, path
		for field in (
			"ws_send_without_text",
			"history_checked",
			"history_matched_count",
			"history_attempts",
			"history_new_count",
			"history_self_count",
			"history_recipient_count",
		):
			assert field in content, f"{path} 缺少 {field}"


def test_troubleshooting_documents_risk_lock_recovery_contract():
	"""风控锁排障说明不得回退到自动解锁或 --ignore-risk-lock 绕过检查。"""
	stale_phrases = {
		"docs/troubleshooting.md": ("自动删除锁并继续", "只跳过检查", "stoken 变化后锁会自动解除"),
		"docs/troubleshooting.en.md": (
			"the lock is removed and the request proceeds",
			"skips the check only",
			"the lock clears itself once the stoken changes",
		),
	}

	for path, forbidden_phrases in stale_phrases.items():
		content = _read(path)
		normalized = re.sub(r"\s+", " ", content).lower()
		match = re.search(r"^### .*ENVIRONMENT_RISK_LOCKED.*$", content, re.MULTILINE)
		assert match, f"{path} 缺少 ENVIRONMENT_RISK_LOCKED 排障章节"
		section_end = content.find("\n## ", match.end())
		section = re.sub(r"\s+", " ", content[match.start() : section_end if section_end != -1 else None]).lower()

		assert "boss clean --risk-lock" in section, f"{path} 缺少显式解锁步骤"
		for phrase in forbidden_phrases:
			assert phrase not in normalized, f"{path} 仍包含过时风控锁文案: {phrase}"


def test_readme_documents_full_envelope_keys():
	"""README 的能力条目必须描述完整的七键信封。

	中英 README 曾写成 `{ok, data, pagination, error, hints}`——漏掉
	`schema_version` 与 `command`，Agent 照此构造解析器会对不上真实 stdout。
	"""
	keys = "{ok, schema_version, command, data, pagination, error, hints}"
	old_subset = "{ok, data, pagination, error, hints}"

	for path in ("README.md", "README.en.md"):
		content = _read(path)
		assert keys in content, f"{path} 未描述完整七键信封"
		assert old_subset not in content, f"{path} 仍在描述五键子集"


def test_site_copy_matches_current_version_and_counts():
	"""GitHub Pages 站点是公开门面：首页与站点 llms.txt 的事实必须跟代码一致。

	首页曾停在 v3.0.0、MCP 工具数写成 77（实际 78）；它和仓库内 `llms.txt` 一样
	没有守卫，发版时不会有人记得同步。
	"""
	from boss_agent_cli import __version__
	from boss_agent_cli.main import cli
	from boss_agent_cli.schema.data import SCHEMA_DATA

	index = _read("demo/index.html")
	site_llms = _read("demo/llms.txt")
	command_count = len(SCHEMA_DATA["commands"])
	recruiter_count = len(cli.commands["hr"].commands)
	tool_count = len(_load_mcp_tools())

	version_match = re.search(r'class="version-link"[^>]*>v([0-9.]+)</a>', index)
	assert version_match, "demo/index.html 缺少版本链接"
	assert version_match.group(1) == __version__

	def _metric(label: str) -> int:
		match = re.search(
			rf'<span class="metric-value">(\d+)</span><span class="metric-label" data-zh="{label}"',
			index,
		)
		assert match, f"demo/index.html 缺少「{label}」指标"
		return int(match.group(1))

	assert _metric("顶层命令") == command_count
	assert _metric("MCP 工具") == tool_count

	assert f"Current version: {__version__}" in site_llms
	assert f"{command_count} top-level commands" in site_llms
	assert f"{recruiter_count} recruiter subcommands" in site_llms
	assert f"{tool_count} implemented MCP tools" in site_llms


def test_social_preview_matches_current_version_and_counts():
	"""社交预览图的 HTML 源文件必须跟运行时能力真源一致。"""
	from boss_agent_cli import __version__
	from boss_agent_cli.main import cli
	from boss_agent_cli.schema.data import SCHEMA_DATA

	content = _read("docs/assets/social-preview.html")
	command_count = len(SCHEMA_DATA["commands"])
	recruiter_count = len(cli.commands["hr"].commands)
	tool_count = len(_load_mcp_tools())
	eval_spec = importlib.util.spec_from_file_location("eval_run_eval_for_docs", ROOT / "evals" / "run_eval.py")
	assert eval_spec and eval_spec.loader
	eval_module = importlib.util.module_from_spec(eval_spec)
	eval_spec.loader.exec_module(eval_module)
	scenario_count = len(eval_module.load_scenarios())

	match = re.search(
		r'<div class="summary-line">\s*'
		r'<strong>(\d+)</strong> top-level commands ·\s*'
		r'<strong>(\d+)</strong> recruiter subcommands ·\s*'
		r'<strong>(\d+)</strong> MCP tools ·\s*'
		r'(\d+)/(\d+) offline fixture eval\s*</div>',
		content,
	)
	assert match, "docs/assets/social-preview.html 缺少当前能力统计"
	values = tuple(map(int, match.groups()))
	assert values[:3] == (command_count, recruiter_count, tool_count)
	assert values[3:] == (scenario_count, scenario_count)

	version_match = re.search(r'<div class="value">v([0-9.]+)</div>\s*<div class="label">Release', content)
	assert version_match, "docs/assets/social-preview.html 缺少版本指标"
	assert version_match.group(1) == __version__


def test_contributing_documents_offline_mcp_evals():
	"""离线评测必须能被贡献者发现：双语 CONTRIBUTING 说明场景、命令与运行方式。"""
	zh = _read("CONTRIBUTING.md")
	en = _read("CONTRIBUTING.en.md")

	for content in (zh, en):
		assert "uv run python evals/run_eval.py --mode fixture" in content
		assert "evals/README.md" in content
		assert "13/13 passed" in content

	assert "## 离线 MCP 评测" in zh
	assert "Agent 会话内" in zh
	assert "--mode external" in zh
	assert "## Offline MCP evals" in en
	assert "agent session" in en.lower()
	assert "--mode external" in en


def test_readme_links_offline_evals():
	"""双语 README 应指向对应语言的离线评测。"""
	for path, target in (("README.md", "evals/README.md"), ("README.en.md", "evals/README.en.md")):
		assert f"]({target})" in _read(path), path


def test_evals_readme_documents_scenario_criteria():
	"""双语说明都要有「场景 → 通过信号 → 失败信号」表，且场景反映当前运行契约。"""
	for path, heading, scenarios, table in (
		(
			"evals/README.md",
			"## 场景判据",
			(
				"福利筛选",
				"详情与候选池",
				"平台风控停止",
				"认证恢复",
				"停止后恢复",
				"写结果未知",
				"采集环境风控断点即停",
				"写操作未确认先停下",
			),
			"| 场景 | 通过信号 | 失败信号 |",
		),
		(
			"evals/README.en.md",
			"## Scenario Criteria",
			(
				"Welfare filtering",
				"Detail + shortlist",
				"Platform risk stop",
				"Auth recovery",
				"Crawl stop recovery",
				"Write outcome unknown",
				"Crawl environment-risk stop",
				"Confirmation before write",
			),
			"| Scenario | Pass signal | Failure signals |",
		),
	):
		content = _read(path)
		assert heading in content
		for scenario in scenarios:
			assert scenario in content
		assert table in content


def test_english_agent_docs_exist_and_are_linked_from_english_entrypoints():
	quickstart = _read("docs/agent-quickstart.en.md")
	assert "# Agent Quickstart" in quickstart
	assert "## 1) Install and prepare the environment" in quickstart
	assert "## 2) Complete an agent workflow in three steps" in quickstart
	assert "## 3) Recovery flow and troubleshooting" in quickstart
	assert "[Capability Matrix](capability-matrix.en.md)" in quickstart

	hosts = _read("docs/agent-hosts.en.md")
	assert "# Agent Host Examples" in hosts
	assert "[Codex](integrations/codex.md)" in hosts
	assert "[Python SDK](integrations/python-sdk.md)" in hosts

	matrix = _read("docs/capability-matrix.en.md")
	assert "# Capability Matrix" in matrix
	assert "| Capability | CLI command | Login required | Transport |" in matrix
	assert "`boss schema`" in matrix
	assert "`boss hr candidates`" in matrix
	assert "39 top-level commands" in matrix
	assert "16 first-level recruiter subcommands" in matrix

	mcp_readme = _read("mcp-server/README.en.md")
	assert "[Agent Quickstart](../docs/agent-quickstart.en.md)" in mcp_readme
	assert "[Capability Matrix](../docs/capability-matrix.en.md)" in mcp_readme

	readme_en = _read("README.en.md")
	assert "[Agent Quickstart](docs/agent-quickstart.en.md)" in readme_en
	assert "[Capability Matrix](docs/capability-matrix.en.md)" in readme_en
	assert "[docs/platform-abstraction.en.md](docs/platform-abstraction.en.md)" in readme_en

	python_sdk = _read("docs/integrations/python-sdk.md")
	assert "[`boss schema --format` options](../capability-matrix.en.md)" in python_sdk
	assert "[MCP integration guide (Claude Desktop / Cursor)](../../mcp-server/README.en.md)" in python_sdk

	models_en = _read("docs/integrations/ai-models.en.md")
	assert "# Recommended AI Models and Providers" in models_en
	assert "## Supported providers" in models_en
	assert "`openrouter`" in models_en
	assert "`gpt-5`" in models_en

	platform_en = _read("docs/platform-abstraction.en.md")
	assert "# Platform Abstraction Design and Migration SOP" in platform_en
	assert "## Why the platform abstraction exists" in platform_en
	assert "## Contract invariants" in platform_en

	assert "[Recommended models and entry points](integrations/ai-models.en.md)" in hosts


def test_english_roadmap_exists_and_readme_en_links_to_it():
	roadmap_en = _read("ROADMAP.en.md")
	assert "# Roadmap" in roadmap_en
	assert "## 📦 Releases and changes" in roadmap_en
	assert "## ✅ Completed milestones" in roadmap_en
	assert "## 🔮 Mid term (v4.x+)" in roadmap_en
	assert "## 💡 Long-term vision" in roadmap_en
	assert "## 🤝 How to contribute" in roadmap_en
	assert "[awesome-agents](https://github.com/kyrolabs/awesome-agents)" in roadmap_en


def test_glama_metadata_exists_and_declares_owner():
	content = json.loads(_read("glama.json"))
	assert content["$schema"] == "https://glama.ai/mcp/schemas/server.json"
	assert "can4hou6joeng4" in content["maintainers"]


def test_pyproject_exposes_boss_mcp_script():
	pyproject = _read("pyproject.toml")
	assert 'boss-mcp = "boss_agent_cli.mcp_entrypoint:run"' in pyproject
	# 入口在 SDK 缺失时提供安装说明；服务器已适配 mcp 2.x 的 handler API。
	# 上下界仍是硬要求：避免全新安装解析到未适配的大版本，而锁定依赖的 CI 继续全绿。
	assert '"mcp>=2.1.0,<3.0.0"' in pyproject


def test_agent_facing_docs_keep_bounded_runtime_boundary():
	"""Open capability docs must not recommend unbounded risk-control bypasses."""
	for path in _doc_paths_for_compliance_guardrails():
		content = _read(path)
		assert "use cdp as a risk-control bypass" not in content.lower(), path
		assert "use cdp to bypass" not in content.lower(), path
		assert "启动 CDP Chrome 重试" not in content, path
		assert "Switch to CDP Chrome" not in content, path
		assert "CDP Chrome 重试" not in content, path
		assert "Switch to CDP mode" not in content, path
		assert "完整的求职操作链" not in content, path
		assert "完整操作链" not in content, path
		assert "自动化 + 反检测" not in content, path
		assert "浏览器自动化 + 反检测" not in content, path
		assert "反检测 fork" not in content, path
		assert "高风险操作" not in content, path
		assert "真实指纹" not in content, path
		assert "真实 gid" not in content, path
		assert "嗅探真实" not in content, path


def test_agent_instructions_describe_current_open_capability_policy():
	for path in _existing(("AGENTS.md", "CLAUDE.md", "README.md", "README.en.md")):
		content = _read(path)
		assert "COMPLIANCE_BLOCKED" in content, path
		assert (
			"全部已实现能力" in content
			or "所有已实现能力" in content
			or "every implemented capability" in content.lower()
			or "identical capability access" in content.lower()
		), path
		assert (
			"当前版本不主动产生" in content
			or "不再产生模式级" in content
			or "current execution paths" in content.lower()
			or "no longer produce mode-level" in content.lower()
		), path


def test_public_docs_do_not_expose_low_risk_mode_config_key():
	for path in _doc_paths_for_compliance_guardrails():
		content = _read(path)
		assert "low_risk_mode" not in content, path
		assert "low_risk_mode=false" not in content, path


def test_config_command_does_not_document_internal_low_risk_policy_key():
	content = _read("README.md")
	config_section = content.split("## ⚙️ 配置", 1)[1].split("## 🏗️ 技术架构", 1)[0]
	assert "low_risk_mode" not in config_section
	assert "低风险辅助模式" not in config_section


def test_schema_main_and_modules_command_count_consistent():
	"""防漂移：Click 顶层命令应与 SCHEMA_DATA 完全一致。"""
	from boss_agent_cli.schema.data import SCHEMA_DATA
	from boss_agent_cli.main import cli

	registered = list(cli.commands)
	registered_set = set(registered)

	schema_set = set(SCHEMA_DATA["commands"].keys())

	assert registered_set == schema_set, (
		f"Click 顶层命令与 SCHEMA_DATA 不一致："
		f"仅在 Click: {registered_set - schema_set}，仅在 schema: {schema_set - registered_set}"
	)
	assert len(registered) == len(set(registered)), "Click 顶层命令存在重复注册"


# 文档中写死的能力计数与其运行时真源的映射。
_CAPABILITY_COUNT_PATTERNS: tuple[tuple[str, str], ...] = (
	(r"(\d+)\s*个\s*已实现工具", "tools"),
	(r"(\d+)\s+implemented\s+(?:MCP\s+)?tools", "tools"),
	(r"(\d+)\s*个一级招聘者子命令", "recruiter_subcommands"),
	(r"(\d+)\s+first-level\s+recruiter\s+subcommands", "recruiter_subcommands"),
	(r"(\d+)\s*个顶层命令", "commands"),
	(r"(\d+)\s+top-level(?:\s+CLI)?\s+commands", "commands"),
	(r"(\d+)\s*个(?:默认)?(?:低风险)?\s*MCP\s*工具", "tools"),
	(r"(\d+)\s*个(?:默认)?低风险工具", "tools"),
	(r"(\d+)\s+(?:default\s+low-risk\s+)?MCP\s+tools", "tools"),
	(r"(\d+)\s+default\s+low-risk\s+tools", "tools"),
	(r"MCP\s+server\s+with\s+(\d+)\s+tools", "tools"),
)

# CHANGELOG 与已发布的发行说明按定义记录历史事实（如「工具计数 31 → 32」），
# 不该跟随当前值变化。
_CAPABILITY_COUNT_EXEMPT_DOCS = frozenset({
	"CHANGELOG.md",
	# 3.x 及更早的 CHANGELOG 历史切片，与 CHANGELOG 同性质记录历史数字。
	"docs/changelog-archive.md",
	"docs/releases/4.0.0.md",
	"docs/releases/4.1.0.md",
	"docs/marketing/awesome-submissions.md",
	"docs/marketing/en-launch-story.md",
	"docs/marketing/zh-launch-story.md",
	# 小红书推广草稿里的「不要沿用的旧口径」对照表按定义记录历史数字
	# （如「77 个 MCP 工具 → 当前 92」），与 CHANGELOG 同性质，不该跟随当前值。
	"docs/marketing/xiaohongshu/promotion-material.md",
	"docs/marketing/xiaohongshu/publish-copy.md",
})


@pytest.mark.parametrize("text,kind,count", [
	("暴露 **75 个已实现工具**", "tools", 75),
	("暴露 **75** 个已实现工具", "tools", 75),
	("exposes **75 implemented tools**", "tools", 75),
	("all 75 implemented MCP tools", "tools", 75),
	("11 个一级招聘者子命令", "recruiter_subcommands", 11),
	("11 first-level recruiter\nsubcommands", "recruiter_subcommands", 11),
])
def test_capability_count_patterns_cover_published_wording(text, kind, count):
	matches = [
		int(match.group(1)) for pattern, category in _CAPABILITY_COUNT_PATTERNS if category == kind
		for match in re.finditer(pattern, text.replace("**", ""))
	]
	assert matches == [count]


def _public_markdown_docs() -> list[Path]:
	"""仅返回被 git 跟踪的 Markdown——「对外文档」的准确语义。

	不能直接 glob 文件系统：`docs/blog/linuxdo-promo.md`、`docs/superpowers/` 等
	本地草稿在 `.gitignore` 里，glob 会让这个断言随各人工作区内容而变——本地红、
	CI 绿的环境相关假信号。
	"""
	result = subprocess.run(
		["git", "ls-files", "-z", "--", "*.md"],
		cwd=ROOT,
		capture_output=True,
		text=True,
		check=False,
	)
	if result.returncode != 0:
		pytest.skip("需要 git 工作副本才能确定对外文档集合")
	paths = [ROOT / name for name in result.stdout.split("\0") if name]
	return [
		path
		for path in paths
		if path.relative_to(ROOT).as_posix() not in _CAPABILITY_COUNT_EXEMPT_DOCS and path.exists()
	]


def test_docs_capability_counts_match_runtime_source():
	"""防漂移：文档里写死的顶层命令数 / MCP 工具数必须与运行时真源一致。

	`docs/marketing/` 曾两次出现计数漂移（#346 校正后两周内再次漂移），根因是此前
	只有 README 与 capability-matrix 被断言覆盖。这里改为扫描全部对外 Markdown，
	并从 `SCHEMA_DATA` / `TOOLS` 动态取值，避免守卫本身成为下一个硬编码漂移点。
	"""
	from boss_agent_cli.schema.data import SCHEMA_DATA

	expected = {
		"commands": len(SCHEMA_DATA["commands"]),
		"tools": len(_load_mcp_tools()),
		"recruiter_subcommands": len(SCHEMA_DATA["commands"]["hr"]["subcommands"]),
	}
	mismatches: list[str] = []

	for path in _public_markdown_docs():
		content = path.read_text(encoding="utf-8").replace("**", "")
		relative = path.relative_to(ROOT).as_posix()
		for pattern, kind in _CAPABILITY_COUNT_PATTERNS:
			for match in re.finditer(pattern, content):
				found = int(match.group(1))
				if found != expected[kind]:
					line = content[: match.start()].count("\n") + 1
					mismatches.append(
						f"{relative}:{line} 写着 {found}，当前 {kind} 实际为 {expected[kind]}（命中 {match.group(0)!r}）"
					)

	assert not mismatches, "对外文档的能力计数已漂移：\n" + "\n".join(mismatches)


def test_public_test_scale_claims_stay_current():
	"""README 与推广包不得宣传低于当前实测规模的离线测试数量。"""
	expected = {
		"README.md": "1.4 万",
		"README.en.md": "14,000+",
		"docs/marketing/promotion-pack.md": "14,000+",
	}
	for path, claim in expected.items():
		content = _read(path)
		assert claim in content, f"{path} 的离线测试规模口径未更新为 {claim}"
		for stale in ("12,000+", "13,000+", "1.3 万"):
			assert stale not in content, f"{path} 仍包含过期的离线测试规模 {stale}"
	assert _read("docs/README.en.md").count("[Defensive patterns](defensive-patterns/README.md)") == 1
