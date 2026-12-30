"""scripts/check_changed.py 的映射规则测试。

离线、快速：不真跑全量 pytest，只验证「改动文件 -> 选中了哪些检查」的映射，
以及聚合去重、命中原因记录、无改动空跑等行为。
"""

from __future__ import annotations

import argparse
import importlib.util
import os
import re
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import ModuleType

import pytest


ROOT = Path(__file__).resolve().parents[1]


def _load_module() -> ModuleType:
	spec = importlib.util.spec_from_file_location(
		"check_changed",
		ROOT / "scripts" / "check_changed.py",
	)
	assert spec is not None
	assert spec.loader is not None
	module = importlib.util.module_from_spec(spec)
	sys.modules["check_changed"] = module
	spec.loader.exec_module(module)
	return module


def _selected_labels(module: ModuleType, files: list[str]) -> list[str]:
	hits = module.match_rules(files)
	return [check.label for check in module.select_checks(hits).checks]


def test_output_change_selects_contract_checks() -> None:
	"""改 output.py -> 命中契约面，跑契约测试 + quality_baseline。"""
	module = _load_module()
	labels = _selected_labels(module, ["src/boss_agent_cli/output.py"])
	joined = " ".join(labels)
	assert "test_cli_invariants.py" in joined
	assert "test_schema_contract.py" in joined
	assert "test_output.py" in joined
	assert "quality_baseline.py" in joined
	# 契约面不应误触命令面 / 文档面检查。
	assert "smoke_p0.py" not in joined
	assert "test_agent_docs.py" not in joined


def test_display_and_schema_also_hit_contract() -> None:
	"""display.py 与 schema/ 下的文件同属契约 / 输出层。"""
	module = _load_module()
	for path in ("src/boss_agent_cli/display.py", "src/boss_agent_cli/schema/models.py"):
		hits = module.match_rules([path])
		assert "contract" in hits, path
		assert "command" not in hits, path


def test_readme_change_selects_docs_guard() -> None:
	"""改 README / docs / llms.txt -> 文档守卫测试 + git diff --check。"""
	module = _load_module()
	for path in (
		"README.md",
		"docs/getting-started.md",
		"llms.txt",
		"CONTRIBUTING.md",
		".github/PULL_REQUEST_TEMPLATE.md",
	):
		hits = module.match_rules([path])
		assert "docs" in hits, path
	labels = _selected_labels(module, ["README.md"])
	joined = " ".join(labels)
	assert "test_agent_docs.py" in joined
	assert "test_open_source_docs.py" in joined
	assert "git diff --check" in joined


def test_command_change_selects_smoke_and_tests() -> None:
	"""改 commands/ -> smoke_p0 + 命令测试；不触发契约 / 文档面。"""
	module = _load_module()
	labels = _selected_labels(module, ["src/boss_agent_cli/commands/search.py"])
	joined = " ".join(labels)
	assert "smoke_p0.py" in joined
	assert "test_commands.py" in joined
	assert "test_recruiter_commands.py" in joined
	# 非 MCP 文件不追加 MCP 测试。
	assert "test_mcp_server_protocol.py" not in joined


def test_mcp_files_add_extra_tests() -> None:
	"""命令面改动含 MCP 实现或 wrapper -> 追加 MCP 协议测试。"""
	module = _load_module()
	for path in (
		"src/boss_agent_cli/mcp_tools.py",
		"src/boss_agent_cli/mcp_server.py",
		"mcp-server/server.py",
	):
		labels = _selected_labels(module, [path])
		joined = " ".join(labels)
		assert "test_mcp_server_protocol.py" in joined, path
		assert "test_mcp_handler_registration.py" in joined, path
		assert "smoke_p0.py" in joined, path


def test_release_change_selects_release_tests_and_receipt_tags() -> None:
	"""改回执 / verify_release -> 发布测试 + 回执 tag 校验。"""
	module = _load_module()
	for path in (
		".github/workflows/ci.yml",
		"release-receipts/v1.0.0.toml",
		"scripts/verify_release.py",
		"scripts/check_receipt_tags.py",
		"scripts/build_accepted_dist.sh",
		"scripts/release_receipt.py",
		"scripts/_release_probe.py",
	):
		hits = module.match_rules([path])
		assert "release" in hits, path
	labels = _selected_labels(module, ["release-receipts/v1.0.0.toml"])
	joined = " ".join(labels)
	assert "test_workflow_receipt_gate.py" in joined
	assert "check_receipt_tags.py" in joined
	labels = _selected_labels(module, ["scripts/build_accepted_dist.sh"])
	assert "tests/test_release_receipt.py" in " ".join(labels)


def test_workflow_only_change_selects_release_tests_without_receipt_tags() -> None:
	"""非回执 workflow 改动跑发布测试，但不误触回执 tag 校验。"""
	module = _load_module()
	labels = _selected_labels(module, [".github/workflows/ci.yml"])
	joined = " ".join(labels)
	assert "test_workflow_receipt_gate.py" in joined
	assert "test_release_verification.py" in joined
	assert "check_receipt_tags.py" not in joined


def test_constraints_change_selects_release_and_dependency_checks() -> None:
	"""constraints 改动同时跑依赖锁定、发布测试和回执 tag 校验。"""
	module = _load_module()
	labels = _selected_labels(module, ["release-receipts/v1.0.0.constraints"])
	joined = " ".join(labels)
	assert "uv lock --check" in joined
	assert "test_workflow_receipt_gate.py" in joined
	assert "test_release_verification.py" in joined
	assert "check_receipt_tags.py" in joined


def test_toml_receipt_tests_are_deduplicated() -> None:
	"""回执 TOML 同时命中发布面与回执面时，pytest 参数不重复。"""
	module = _load_module()
	labels = _selected_labels(module, ["release-receipts/v1.0.0.toml"])
	pytest_labels = [label for label in labels if label.startswith("pytest ")]
	assert len(pytest_labels) == 1, labels
	paths = pytest_labels[0].removeprefix("pytest ").split()
	assert len(paths) == len(set(paths))
	assert paths == [
		"tests/test_workflow_receipt_gate.py",
		"tests/test_release_verification.py",
		"tests/test_release_workflow_invariants.py",
		"tests/test_release_receipt.py",
	]


def test_dependency_change_selects_lock_check_only() -> None:
	"""改 pyproject.toml / uv.lock -> uv lock --check。"""
	module = _load_module()
	for path in ("pyproject.toml", "uv.lock", "release-receipts/v1.0.0.constraints"):
		hits = module.match_rules([path])
		assert "dependency" in hits, path
	labels = _selected_labels(module, ["uv.lock"])
	assert labels == ["uv lock --check"]


def test_root_docs_select_docs_guards() -> None:
	"""根文档改动选中双语文档守卫与 git diff --check。"""
	module = _load_module()
	for path in (
		"CHANGELOG.md",
		"ROADMAP.md",
		"ROADMAP.en.md",
		"SECURITY.md",
		"SUPPORT.md",
		"SUPPORT.en.md",
		"CODE_OF_CONDUCT.md",
		".github/PULL_REQUEST_TEMPLATE.md",
	):
		assert "docs" in module.match_rules([path]), path
		joined = " ".join(_selected_labels(module, [path]))
		assert "tests/test_agent_docs.py" in joined, path
		assert "tests/test_open_source_docs.py" in joined, path
		assert "git diff --check" in joined, path


def test_changelog_and_archive_select_structure_guards() -> None:
	"""CHANGELOG 选中结构守卫与发布不变量；归档选中结构守卫。"""
	module = _load_module()
	changelog_labels = _selected_labels(module, ["CHANGELOG.md"])
	changelog_joined = " ".join(changelog_labels)
	assert "tests/test_changelog_structure.py" in changelog_joined
	assert "tests/test_release_workflow_invariants.py" in changelog_joined
	assert "tests/test_agent_docs.py" in changelog_joined
	assert "tests/test_open_source_docs.py" in changelog_joined
	assert len([label for label in changelog_labels if label.startswith("pytest ")]) == 1

	archive_joined = " ".join(_selected_labels(module, ["docs/changelog-archive.md"]))
	assert "tests/test_changelog_structure.py" in archive_joined
	assert "tests/test_agent_docs.py" in archive_joined
	assert "tests/test_open_source_docs.py" in archive_joined


def test_decision_notes_select_decision_notes_guard() -> None:
	"""决策笔记改动选中决策笔记守卫，同时保留文档守卫。"""
	module = _load_module()
	for path in ("docs/notes/README.md", "docs/notes/2026-01-01-example.md"):
		assert "notes" in module.match_rules([path]), path
		joined = " ".join(_selected_labels(module, [path]))
		assert "tests/test_decision_notes_guard.py" in joined, path
		assert "tests/test_agent_docs.py" in joined, path
		assert "tests/test_open_source_docs.py" in joined, path


def test_release_notes_select_release_workflow_invariants() -> None:
	"""docs/releases 与双语发布说明索引改动选中发布工作流不变量。"""
	module = _load_module()
	for path in (
		"docs/releases/4.2.29.md",
		"docs/release-notes.md",
		"docs/release-notes.en.md",
	):
		joined = " ".join(_selected_labels(module, [path]))
		assert "tests/test_release_workflow_invariants.py" in joined, path
		assert "tests/test_agent_docs.py" in joined, path
		assert "tests/test_open_source_docs.py" in joined, path


def test_tooling_scripts_select_their_guard_tests() -> None:
	"""增量门禁与质量基线脚本改动选中各自守卫测试。"""
	module = _load_module()
	for path in (
		"scripts/check_changed.py",
		"scripts/quality_baseline.py",
		"scripts/check_diff_whitespace.py",
	):
		assert "tooling" in module.match_rules([path]), path
	check_joined = " ".join(_selected_labels(module, ["scripts/check_changed.py"]))
	assert "tests/test_check_changed.py" in check_joined
	assert "tests/test_open_source_docs.py" in check_joined
	assert "tests/test_check_diff_whitespace.py" in check_joined
	baseline_joined = " ".join(_selected_labels(module, ["scripts/quality_baseline.py"]))
	assert "tests/test_quality_baseline.py" in baseline_joined
	assert "tests/test_open_source_docs.py" in baseline_joined
	whitespace_joined = " ".join(_selected_labels(module, ["scripts/check_diff_whitespace.py"]))
	assert "tests/test_check_diff_whitespace.py" in whitespace_joined
	assert "tests/test_quality_baseline.py" in whitespace_joined


def _matrix_rule_names(path: str, heading: str, name_header: str) -> list[str]:
	"""解析分层检查矩阵的规则名列，按表格行序返回规则名。"""
	lines = (ROOT / path).read_text(encoding="utf-8").splitlines()
	start = lines.index(heading)
	table: list[str] = []
	for line in lines[start + 1 :]:
		if line.startswith("## "):
			break
		if line.startswith("|"):
			table.append(line)
	assert len(table) >= 3, f"{path} 缺少分层检查矩阵表格"
	header = [cell.strip() for cell in table[0].strip("|").split("|")]
	assert name_header in header, f"{path} 矩阵表缺少「{name_header}」列：{header}"
	index = header.index(name_header)
	names: list[str] = []
	for row in table[2:]:
		cells = [cell.strip() for cell in row.strip("|").split("|")]
		assert len(cells) == len(header), f"{path} 矩阵行列数不一致：{row}"
		names.extend(re.findall(r"`([a-z][a-z0-9_-]*)`", cells[index]))
	return names


def test_contributing_matrix_rule_names_match_rules() -> None:
	"""CONTRIBUTING 分层检查矩阵的规则名列必须与 RULES 逐行同序一致（中英文同步）。"""
	module = _load_module()
	expected = [rule.name for rule in module.RULES]
	zh_names = _matrix_rule_names("CONTRIBUTING.md", "## 分层检查矩阵", "规则名")
	en_names = _matrix_rule_names("CONTRIBUTING.en.md", "## Layered Check Matrix", "Rule name")
	assert zh_names == expected, (zh_names, expected)
	assert en_names == expected, (en_names, expected)


def test_no_match_selects_nothing() -> None:
	"""无关文件（如 src 里非契约非命令文件）不命中任何面。"""
	module = _load_module()
	labels = _selected_labels(module, ["src/boss_agent_cli/utils/misc.py"])
	assert labels == []
	assert module.match_rules(["src/boss_agent_cli/utils/misc.py"]) == {}


def test_multiple_facets_take_union_and_dedupe_pytest() -> None:
	"""跨多面取并集，且多个面的 pytest 合并成一条批次。"""
	module = _load_module()
	labels = _selected_labels(
		module,
		["src/boss_agent_cli/output.py", "README.md", "uv.lock"],
	)
	joined = " ".join(labels)
	# 三个面都命中。
	assert "test_output.py" in joined
	assert "test_agent_docs.py" in joined
	assert "uv lock --check" in joined
	assert "git diff --check" in joined
	# 契约 + 文档的 pytest 应合并成一条批次，而不是两条 pytest。
	pytest_labels = [label for label in labels if label.startswith("pytest ")]
	assert len(pytest_labels) == 1, labels


def test_reasons_record_facet_and_files() -> None:
	"""每条检查都记录了命中面与具体文件，方便人工核对。"""
	module = _load_module()
	hits = module.match_rules(["src/boss_agent_cli/output.py"])
	selected = module.select_checks(hits)
	assert selected.checks
	for check in selected.checks:
		reasons = selected.reasons(check)
		assert reasons, check.label
		assert "契约" in reasons[0]
		assert "output.py" in reasons[0]


def test_changed_files_reads_worktree(tmp_path: Path) -> None:
	"""git status 能捕获未跟踪的纯新增文件与已改动文件。"""
	module = _load_module()
	_repo(tmp_path)
	(tmp_path / "src" / "boss_agent_cli").mkdir(parents=True)
	(tmp_path / "src" / "boss_agent_cli" / "output.py").write_text("x\n", encoding="utf-8")
	(tmp_path / "src" / "boss_agent_cli" / "output.py").write_text("y\n", encoding="utf-8")
	(tmp_path / "README.md").write_text("new\n", encoding="utf-8")
	changed = module.changed_files(tmp_path, base=None, include_untracked=True)
	assert "src/boss_agent_cli/output.py" in changed
	assert "README.md" in changed


def test_changed_files_with_base_uses_merge_base(tmp_path: Path) -> None:
	"""给定 base ref 时用 diff --name-only 取改动面。"""
	module = _load_module()
	repo = _repo(tmp_path)
	# 制造一个已提交的改动，base 指向初始提交。
	(tmp_path / "docs").mkdir(parents=True, exist_ok=True)
	(tmp_path / "docs" / "a.md").write_text("hello\n", encoding="utf-8")
	_git(repo, "add", "docs/a.md")
	_git(repo, "commit", "-m", "add docs")
	base = _git(repo, "rev-parse", "HEAD~1").stdout.strip()
	changed = module.changed_files(tmp_path, base=base, include_untracked=True)
	assert "docs/a.md" in changed


def test_changed_files_includes_both_committed_rename_paths(tmp_path: Path) -> None:
	"""已提交重命名同时命中新旧路径，避免旧路径对应的门禁被漏掉。"""
	module = _load_module()
	repo = _repo(tmp_path)
	package = tmp_path / "src" / "boss_agent_cli"
	package.mkdir(parents=True)
	old_path = package / "output.py"
	new_path = tmp_path / "archive" / "output-old.py"
	old_path.write_text("stable content\n", encoding="utf-8")
	_git(repo, "add", "src/boss_agent_cli/output.py")
	_git(repo, "commit", "-q", "-m", "add output")
	base = _git(repo, "rev-parse", "HEAD").stdout.strip()
	new_path.parent.mkdir()
	_git(repo, "mv", "src/boss_agent_cli/output.py", "archive/output-old.py")
	_git(repo, "commit", "-q", "-m", "rename output")

	changed = module.changed_files(repo, base=base, include_untracked=False)

	assert set(changed) == {"src/boss_agent_cli/output.py", "archive/output-old.py"}
	assert "contract" in module.match_rules(changed)


def test_main_no_changes_returns_zero(tmp_path: Path, capsys) -> None:
	"""无改动面时直接返回 0，什么都不跑。"""
	module = _load_module()
	repo = _repo(tmp_path)
	# 干净仓库：无 base（只看工作区）时无改动。
	assert module.changed_files(repo, base=None, include_untracked=True) == []
	assert module.main(["--repo", str(tmp_path), "--base", ""]) == 0
	out = capsys.readouterr().out
	assert "无改动面" in out


def test_main_invalid_base_returns_error(tmp_path: Path, capsys) -> None:
	"""无效 base ref 不能被误判为无改动而返回 0。"""
	module = _load_module()
	repo = _repo(tmp_path)
	assert module.main(["--repo", str(repo), "--base", "no-such-ref"]) == 2
	out = capsys.readouterr()
	assert "无效的 base ref" in out.err


def test_gitdiff_check_covers_staged_changes(tmp_path: Path) -> None:
	"""git diff --check 必须同时检查暂存区，避免已暂存尾随空格漏检。"""
	module = _load_module()
	repo = _repo(tmp_path)
	(tmp_path / "README.md").write_text("trailing space \n", encoding="utf-8")
	_git(repo, "add", "README.md")
	check = module.Check(label="git diff --check", kind="gitdiff")
	ok, _out, _err = module.run_check(check, repo, None)
	assert not ok


def test_gitdiff_check_covers_committed_changes_relative_to_base(tmp_path: Path) -> None:
	"""指定 base 时，git diff --check 必须覆盖相对基线已提交的空白问题。"""
	module = _load_module()
	repo = _repo(tmp_path)
	base = _git(repo, "rev-parse", "HEAD").stdout.strip()
	(tmp_path / "README.md").write_text("trailing space \n", encoding="utf-8")
	_git(repo, "add", "README.md")
	_git(repo, "commit", "-q", "-m", "add trailing whitespace")
	check = module.Check(label="git diff --check", kind="gitdiff")
	ok, _out, _err = module.run_check(check, repo, base)
	assert not ok


def test_main_list_only_runs_nothing(tmp_path: Path, capsys, monkeypatch) -> None:
	"""--list-only 只打印选中集合，不触发任何 subprocess 执行。"""
	module = _load_module()
	_repo(tmp_path)
	(tmp_path / "src" / "boss_agent_cli").mkdir(parents=True)
	(tmp_path / "src" / "boss_agent_cli" / "output.py").write_text("y\n", encoding="utf-8")

	def boom(*args, **kwargs):  # pragma: no cover - 不应被调用
		raise AssertionError("run_check must not execute in --list-only mode")

	monkeypatch.setattr(module, "run_check", boom)
	assert module.main(["--repo", str(tmp_path), "--base", "", "--list-only"]) == 0
	out = capsys.readouterr().out
	assert "将执行" in out
	assert "pytest" in out


def _repo(tmp_path: Path) -> Path:
	"""建立一个带初始提交的最小 git 仓库，返回其路径。"""
	_git(tmp_path, "init", "-q")
	_git(tmp_path, "config", "user.email", "test@example.com")
	_git(tmp_path, "config", "user.name", "test")
	(tmp_path / "seed.txt").write_text("seed\n", encoding="utf-8")
	_git(tmp_path, "add", "seed.txt")
	_git(tmp_path, "commit", "-q", "-m", "seed")
	return tmp_path


def test_changed_files_detects_uncommitted_tracked_changes_with_base(tmp_path: Path) -> None:
	"""Issue #3589：默认 base 模式下，已保存未提交的跟踪改动必须命中对应检查面。

	两个叠加根因任一存在都会漏检：merge-base 未 strip 使 diff 退化到忽略工作区的三点
	diff；status 脏路径使 match_rules 命中为空。此仓库让 origin/master 落后 HEAD 一个
	提交、并制造未提交改动，两个根因同时暴露，断言两面都被命中。
	"""
	module = _load_module()
	repo = _repo(tmp_path)
	(tmp_path / "src" / "boss_agent_cli").mkdir(parents=True)
	(tmp_path / "docs").mkdir()
	(tmp_path / "src" / "boss_agent_cli" / "output.py").write_text("old\n", encoding="utf-8")
	(tmp_path / "README.md").write_text("# base\n", encoding="utf-8")
	_git(repo, "add", "-A")
	_git(repo, "commit", "-q", "-m", "seed")
	# origin/master 落后 HEAD 一个提交，令 merge-base = HEAD，三点 diff 会忽略未提交改动。
	_git(repo, "update-ref", "refs/remotes/origin/master", "HEAD")
	_git(repo, "commit", "--allow-empty", "-q", "-m", "advance")
	# 制造已保存、未提交的改动（工作区相对 HEAD 有差异）。
	(tmp_path / "src" / "boss_agent_cli" / "output.py").write_text("new\n", encoding="utf-8")
	(tmp_path / "README.md").write_text("# changed\n", encoding="utf-8")

	changed = module.changed_files(repo, base="origin/master", include_untracked=True)
	assert "src/boss_agent_cli/output.py" in changed
	assert "README.md" in changed
	hits = module.match_rules(changed)
	assert "contract" in hits, hits
	assert "docs" in hits, hits


def test_changed_files_uncommitted_matches_worktree_only(tmp_path: Path) -> None:
	"""Issue #3589：`--base ""`（只看工作区）与带 base 模式对同一未提交改动结果一致。"""
	module = _load_module()
	repo = _repo(tmp_path)
	(tmp_path / "docs").mkdir()
	(tmp_path / "docs" / "a.md").write_text("hello\n", encoding="utf-8")
	_git(repo, "add", "-A")
	_git(repo, "commit", "-q", "-m", "seed")
	_git(repo, "update-ref", "refs/remotes/origin/master", "HEAD")
	# 未提交：改一个已跟踪文件 + 新增一个未跟踪文件。
	(tmp_path / "docs" / "a.md").write_text("changed\n", encoding="utf-8")
	(tmp_path / "docs" / "new.md").write_text("brand new\n", encoding="utf-8")

	with_base = module.changed_files(repo, base="origin/master", include_untracked=True)
	worktree_only = module.changed_files(repo, base="", include_untracked=True)
	assert "docs/a.md" in with_base
	assert "docs/new.md" in with_base
	assert set(with_base) == set(worktree_only)


def test_parse_status_z_handles_all_porcelain_shapes() -> None:
	"""Issue #3589 根因 A：`-z` 解析覆盖未暂存修改、重命名、含空格与未跟踪各形态。"""
	module = _load_module()
	status = (
		" M src/output.py\x00"  # 未暂存的已跟踪修改
		"R  new.py\x00old.py\x00"  # 重命名：新路径 + 旧路径两条记录
		"A  docs/new.md\x00"  # 已暂存新增
		"?? dir with space/x.md\x00"  # 含空格未跟踪（-z 下无引号）
		"\x00"  # git 末尾 NUL 产生的空尾元素
	)
	paths = module._parse_status_z(status)
	assert paths == {
		"src/output.py",
		"new.py",
		"old.py",
		"docs/new.md",
		"dir with space/x.md",
	}
	# 旧路径（重命名源）也必须出现在结果里，以便命中源文件对应门禁。
	assert "old.py" in paths


def _receipt_repo(tmp_path: Path, version: str, receipt_tag: str) -> Path:
	"""构造带回执校验脚本与一个已提交回执的最小仓库；origin/master 指向该 seed。"""
	repo = _repo(tmp_path)
	(tmp_path / "scripts").mkdir(exist_ok=True)
	(tmp_path / "scripts" / "check_receipt_tags.py").write_text(
		(ROOT / "scripts" / "check_receipt_tags.py").read_text(encoding="utf-8"),
		encoding="utf-8",
	)
	(tmp_path / "pyproject.toml").write_text(
		f'[project]\nname = "demo"\nversion = "{version}"\n', encoding="utf-8"
	)
	(tmp_path / "release-receipts").mkdir()
	(tmp_path / "release-receipts" / f"{receipt_tag}.toml").write_text(
		f'tag="{receipt_tag}"\n', encoding="utf-8"
	)
	_git(repo, "add", "-A")
	_git(repo, "commit", "-q", "-m", "seed with receipt")
	_git(repo, "update-ref", "refs/remotes/origin/master", "HEAD")
	return repo


def _bare_command(module: ModuleType, captured: list) -> None:
	"""把 ``_resolve_command`` 换成「裸命令 + 本解释器」，并记录最终 argv。

	临时测试仓库没有 uv.lock，走 ``uv run --locked`` 会失败；这里绕过 uv，用当前
	解释器直接跑 scripts/check_receipt_tags.py，同时把展开后的 argv 记进 ``captured``
	供断言 --changed-files 的形态。
	"""

	def resolve(argv):  # noqa: ANN001 - 测试替身，仅关心 argv 形态
		resolved = tuple(argv)
		if resolved[:2] == ("python", "scripts/check_receipt_tags.py"):
			resolved = (sys.executable, *resolved[1:])
		captured.append(resolved)
		return resolved

	module._resolve_command = resolve  # type: ignore[attr-defined]


def test_receipt_check_passes_file_with_one_path_per_line(
	tmp_path: Path, monkeypatch
) -> None:
	"""Issue #3590：receipt 检查把回执路径写进「每行一个路径」的文件再传路径。

	--changed-files 的契约是「一个文件、文件内每行一个路径」（见 check_receipt_tags.py），
	不是逗号拼接的路径列表。这里用包装器在真实子进程退出前抓取临时文件内容，断言其每行
	一个回执路径，且 --changed-files 的值不再是逗号串。
	"""
	module = _load_module()
	repo = _receipt_repo(tmp_path, "4.2.8", "v4.2.8")
	# 未提交的回执改动：让 changed_files 过滤出该回执。
	(tmp_path / "release-receipts" / "v4.2.8.toml").write_text(
		'tag="v4.2.8"\nx=1\n', encoding="utf-8"
	)
	captured: list = []
	_bare_command(module, captured)

	watched: dict = {}
	real_run = module._run_subprocess

	def spy_run(argv, *args, **kwargs):  # noqa: ANN001 - 测试替身
		argv = tuple(argv)
		if "scripts/check_receipt_tags.py" in argv:
			idx = argv.index("--changed-files")
			# run_check 用 delete=False 的临时文件，返回时进程已结束但文件已 unlink，
			# 因此在执行前抢先读取内容。
			watched["listing"] = argv[idx + 1]
			watched["content"] = Path(argv[idx + 1]).read_text(encoding="utf-8")
		return real_run(argv, *args, **kwargs)

	monkeypatch.setattr(module, "_run_subprocess", spy_run)
	check = module.Check(label="receipt", kind="receipt")
	ok, _out, _err = module.run_check(check, repo, None)
	assert ok
	argv = captured[-1]
	assert "scripts/check_receipt_tags.py" in argv
	idx = argv.index("--changed-files")
	value = argv[idx + 1]
	# --changed-files 的值是文件路径（.txt），不是逗号拼接的路径列表。
	assert "," not in value
	assert value == watched["listing"]
	lines = [line for line in watched["content"].splitlines() if line.strip()]
	assert lines == ["release-receipts/v4.2.8.toml"]


def test_run_check_times_out_and_reports_diagnostic(tmp_path: Path, monkeypatch) -> None:
	"""检查命令超时后应失败并返回可诊断错误，不能无限挂起。"""
	module = _load_module()
	monkeypatch.setenv("BOSS_CHECK_CHANGED_TIMEOUT", "0.1")
	result = module._run_subprocess(
		(sys.executable, "-c", "import time; time.sleep(30)"),
		cwd=tmp_path,
	)
	assert result.timed_out
	assert "超时" in result.stderr


def test_run_check_times_out_through_check_entry(tmp_path: Path, monkeypatch) -> None:
	"""run_check 入口捕获超时并返回失败，不把超时当成功。"""
	module = _load_module()
	monkeypatch.setenv("BOSS_CHECK_CHANGED_TIMEOUT", "0.1")
	monkeypatch.setattr(module, "_resolve_command", lambda argv: (sys.executable, "-c", "import time; time.sleep(30)"))
	ok, _out, err = module.run_check(
		module.Check(label="slow", kind="pytest", argv=("tests/fake.py",)),
		tmp_path,
		None,
	)
	assert not ok
	assert "命令超时" in err


def test_run_check_timeout_cleans_process_group(tmp_path: Path, monkeypatch) -> None:
	"""超时应终止子进程树，避免后代继续占用管道。"""
	module = _load_module()
	terminated: list[subprocess.Popen[bytes]] = []
	real_terminate = module._terminate_process_tree

	def terminate(target: subprocess.Popen[bytes]) -> None:
		terminated.append(target)
		real_terminate(target)

	monkeypatch.setattr(module, "_terminate_process_tree", terminate)
	monkeypatch.setenv("BOSS_CHECK_CHANGED_TIMEOUT", "0.05")
	result = module._run_subprocess(
		(sys.executable, "-c", "import time; time.sleep(30)"),
		cwd=tmp_path,
	)
	assert result.timed_out
	assert len(terminated) == 1
	assert terminated[0].poll() is not None


def test_run_subprocess_rejects_nonpositive_timeout() -> None:
	"""显式传入的非法 timeout 应拒绝，而不是退化成无界等待。"""
	module = _load_module()
	with pytest.raises(argparse.ArgumentTypeError):
		module._positive_timeout("0")
	with pytest.raises(argparse.ArgumentTypeError):
		module._positive_timeout("nan")


def test_run_subprocess_rejects_invalid_env_timeout(tmp_path: Path, monkeypatch) -> None:
	"""非法环境变量必须显式报错，不能静默回退到默认值或无界等待。"""
	module = _load_module()
	monkeypatch.setenv(module._CHECK_TIMEOUT_ENV, "0")
	result = module._run_subprocess((sys.executable, "-c", "pass"), cwd=tmp_path)
	assert result.returncode == 2
	assert result.timed_out is False
	assert module._CHECK_TIMEOUT_ENV in result.stderr
	assert "有限正数" in result.stderr


def test_run_subprocess_enforces_output_limit(tmp_path: Path) -> None:
	"""输出超过上限时应停止进程树、保留末尾诊断并标记截断，而不是耗尽内存。"""
	module = _load_module()
	result = module._run_subprocess(
		(sys.executable, "-c", "import sys; sys.stdout.write('x' * 20000); sys.stdout.flush()"),
		cwd=tmp_path,
		timeout=10,
		output_limit=256,
	)
	assert result.output_truncated is True
	assert len(result.stdout) <= 256
	assert result.stdout.endswith("x" * 32)
	assert "输出超过 256 字节上限" in result.stderr
	ok, _out, _err = module._result_tuple(result)
	assert ok is False


def test_run_check_fails_when_output_exceeds_limit(tmp_path: Path, monkeypatch) -> None:
	"""run_check 入口在输出超限时必须判失败并给出可诊断错误。"""
	module = _load_module()
	monkeypatch.setattr(module, "_OUTPUT_LIMIT_BYTES", 128)
	monkeypatch.setattr(
		module,
		"_resolve_command",
		lambda argv: (sys.executable, "-c", "print('y' * 4096)"),
	)
	ok, out, err = module.run_check(
		module.Check(label="noisy", kind="pytest", argv=("tests/fake.py",)),
		tmp_path,
		None,
	)
	assert ok is False
	assert len(out) <= 128
	assert "输出超过" in err


def test_run_subprocess_reaps_descendant_holding_pipe(tmp_path: Path, monkeypatch) -> None:
	"""父进程正常退出但读取线程仍被后代阻塞时，应回收进程树并关闭输出流。"""
	module = _load_module()
	process = subprocess.Popen((sys.executable, "-c", "pass"))
	process.wait(timeout=5)
	release_readers = threading.Event()

	class StuckReader:
		def __init__(self) -> None:
			self.closed = False

		def __enter__(self) -> "StuckReader":
			return self

		def __exit__(self, *_args: object) -> None:
			self.close()

		def read(self, _size: int = -1) -> bytes:
			release_readers.wait(timeout=5)
			return b""

		def close(self) -> None:
			self.closed = True

	stdout_reader = StuckReader()
	stderr_reader = StuckReader()
	process.stdout = stdout_reader
	process.stderr = stderr_reader
	terminated: list[subprocess.Popen[bytes]] = []

	def terminate(target: subprocess.Popen[bytes]) -> None:
		terminated.append(target)
		release_readers.set()

	monkeypatch.setattr(module.subprocess, "Popen", lambda *args, **kwargs: process)
	monkeypatch.setattr(module, "_terminate_process_tree", terminate)
	monkeypatch.setattr(module, "_NORMAL_DRAIN_SECONDS", 0.05)
	monkeypatch.setattr(module, "_DRAIN_GRACE_SECONDS", 0.2)
	started = time.monotonic()
	try:
		result = module._run_subprocess(
			(sys.executable, "-c", "pass"),
			cwd=tmp_path,
			timeout=10,
		)
	finally:
		release_readers.set()
	elapsed = time.monotonic() - started
	assert result.returncode == process.returncode
	assert result.timed_out is False
	assert elapsed < 2
	assert terminated == [process]
	assert stdout_reader.closed
	assert stderr_reader.closed


def test_run_subprocess_cleans_up_when_reader_thread_start_fails(
	tmp_path: Path, monkeypatch
) -> None:
	"""任一读取线程启动失败时，已启动的线程与子进程仍要被回收，不留下孤儿进程。"""
	module = _load_module()
	original_start = module.threading.Thread.start
	started: list[object] = []

	def fail_second_thread_start(thread):  # noqa: ANN001 - 测试替身
		if started:
			raise RuntimeError("synthetic thread start failure")
		started.append(thread)
		original_start(thread)

	monkeypatch.setattr(module.threading.Thread, "start", fail_second_thread_start)
	elapsed_started = time.monotonic()
	result = module._run_subprocess(
		(sys.executable, "-c", "import time; time.sleep(30)"),
		cwd=tmp_path,
		timeout=10,
	)
	elapsed = time.monotonic() - elapsed_started
	assert result.returncode != 0
	assert "无法启动输出读取线程" in result.stderr
	assert elapsed < 4


def test_main_passes_timeout_without_mutating_environment(
	tmp_path: Path, monkeypatch, capsys
) -> None:
	"""--timeout 应只作用于本次执行，不污染同进程后续调用的环境变量。"""
	module = _load_module()
	monkeypatch.delenv(module._CHECK_TIMEOUT_ENV, raising=False)
	monkeypatch.setattr(module, "changed_files", lambda repo, base, timeout=None: ["README.md"])
	seen: list[float | None] = []

	def fake_run_check(check, repo, base, timeout=None):  # noqa: ANN001 - 测试替身
		seen.append(timeout)
		return True, "", ""

	monkeypatch.setattr(module, "run_check", fake_run_check)
	assert module.main(["--repo", str(tmp_path), "--base", "", "--timeout", "5"]) == 0
	assert seen
	assert set(seen) == {5.0}
	assert module._CHECK_TIMEOUT_ENV not in os.environ
	assert "全部相关检查通过" in capsys.readouterr().out


def test_receipt_check_single_consistent_receipt_passes(tmp_path: Path, monkeypatch) -> None:
	"""Issue #3590 端到端：单个合法回执改动应通过，退出码 0，输出该 tag。"""
	module = _load_module()
	repo = _receipt_repo(tmp_path, "4.2.8", "v4.2.8")
	(tmp_path / "release-receipts" / "v4.2.8.toml").write_text(
		'tag="v4.2.8"\nx=1\n', encoding="utf-8"
	)
	_bare_command(module, [])
	check = module.Check(label="receipt", kind="receipt")
	ok, out, err = module.run_check(check, repo, None)
	assert ok, err
	assert "v4.2.8" in out


def test_receipt_check_mismatched_tag_fails(tmp_path: Path) -> None:
	"""Issue #3590 端到端：tag 与 pyproject 版本不符应失败，并给出修法。"""
	module = _load_module()
	repo = _receipt_repo(tmp_path, "4.2.9", "v4.2.8")
	(tmp_path / "release-receipts" / "v4.2.8.toml").write_text(
		'tag="v4.2.8"\nx=1\n', encoding="utf-8"
	)
	_bare_command(module, [])
	check = module.Check(label="receipt", kind="receipt")
	ok, _out, err = module.run_check(check, repo, None)
	assert not ok
	assert "不一致" in err


def test_receipt_check_multiple_receipts_fails(tmp_path: Path) -> None:
	"""Issue #3590 端到端：一次改动多个回执，契约禁止，应失败。"""
	module = _load_module()
	repo = _receipt_repo(tmp_path, "4.2.9", "v4.2.9")
	(tmp_path / "release-receipts" / "v4.2.9.toml").write_text(
		'tag="v4.2.9"\nx=1\n', encoding="utf-8"
	)
	(tmp_path / "release-receipts" / "v4.2.8.toml").write_text(
		'tag="v4.2.8"\ny=2\n', encoding="utf-8"
	)
	_bare_command(module, [])
	check = module.Check(label="receipt", kind="receipt")
	ok, _out, err = module.run_check(check, repo, None)
	assert not ok
	assert "一次 PR 只能校验一个发布回执" in err


def _git(cwd: Path, *args: str) -> subprocess.CompletedProcess:
	return subprocess.run(
		("git", *args),
		cwd=cwd,
		text=True,
		stdout=subprocess.PIPE,
		stderr=subprocess.PIPE,
		check=True,
	)
