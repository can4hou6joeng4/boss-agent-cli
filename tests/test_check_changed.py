"""scripts/check_changed.py 的映射规则测试。

离线、快速：不真跑全量 pytest，只验证「改动文件 -> 选中了哪些检查」的映射，
以及聚合去重、命中原因记录、无改动空跑等行为。
"""

from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path
from types import ModuleType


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
	for path in ("README.md", "docs/getting-started.md", "llms.txt", "CONTRIBUTING.md"):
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
	"""命令面改动含 mcp_tools.py -> 追加 MCP 协议测试。"""
	module = _load_module()
	labels = _selected_labels(module, ["src/boss_agent_cli/mcp_tools.py"])
	joined = " ".join(labels)
	assert "test_mcp_server_protocol.py" in joined
	assert "test_mcp_handler_registration.py" in joined
	assert "smoke_p0.py" in joined


def test_release_change_selects_release_tests_and_receipt_tags() -> None:
	"""改 workflow / 回执 / verify_release -> 发布测试 + 回执 tag 校验。"""
	module = _load_module()
	for path in (
		".github/workflows/ci.yml",
		"release-receipts/v1.0.0.toml",
		"scripts/verify_release.py",
		"scripts/check_receipt_tags.py",
	):
		hits = module.match_rules([path])
		assert "release" in hits, path
	labels = _selected_labels(module, ["release-receipts/v1.0.0.toml"])
	joined = " ".join(labels)
	assert "test_workflow_receipt_gate.py" in joined
	assert "check_receipt_tags.py" in joined


def test_dependency_change_selects_lock_check_only() -> None:
	"""改 pyproject.toml / uv.lock -> uv lock --check。"""
	module = _load_module()
	for path in ("pyproject.toml", "uv.lock", "release-receipts/v1.0.0.constraints"):
		hits = module.match_rules([path])
		assert "dependency" in hits, path
	labels = _selected_labels(module, ["uv.lock"])
	assert labels == ["uv lock --check"]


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


def test_main_no_changes_returns_zero(tmp_path: Path, capsys) -> None:
	"""无改动面时直接返回 0，什么都不跑。"""
	module = _load_module()
	repo = _repo(tmp_path)
	# 干净仓库：无 base（只看工作区）时无改动。
	assert module.changed_files(repo, base=None, include_untracked=True) == []
	assert module.main(["--repo", str(tmp_path), "--base", ""]) == 0
	out = capsys.readouterr().out
	assert "无改动面" in out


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


def _git(cwd: Path, *args: str) -> subprocess.CompletedProcess:
	return subprocess.run(
		("git", *args),
		cwd=cwd,
		text=True,
		stdout=subprocess.PIPE,
		stderr=subprocess.PIPE,
		check=True,
	)
