"""scripts/check_diff_whitespace.py 的行为测试。

普通 `git diff --check` 只比较工作区与暂存区，干净 checkout 上永远是绿的；
这些用例在临时 git 仓库里验证新门禁能抓到未暂存、已暂存与相对 base 的已提交
空白/冲突标记，并在干净仓库、空 base、首推（全零 before）与根提交上不误报、不崩溃。
"""

from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path
from types import ModuleType


ROOT = Path(__file__).resolve().parents[1]
ZERO_SHA = "0" * 40


def _load_module() -> ModuleType:
	spec = importlib.util.spec_from_file_location(
		"check_diff_whitespace",
		ROOT / "scripts" / "check_diff_whitespace.py",
	)
	assert spec is not None
	assert spec.loader is not None
	module = importlib.util.module_from_spec(spec)
	sys.modules["check_diff_whitespace"] = module
	spec.loader.exec_module(module)
	return module


def _git(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
	return subprocess.run(
		("git", *args),
		cwd=repo,
		text=True,
		capture_output=True,
		check=False,
	)


def _repo(tmp_path: Path) -> Path:
	_git(tmp_path, "init", "-q")
	_git(tmp_path, "config", "user.email", "test@example.com")
	_git(tmp_path, "config", "user.name", "test")
	(tmp_path / "seed.txt").write_text("seed\n", encoding="utf-8")
	_git(tmp_path, "add", "seed.txt")
	_git(tmp_path, "commit", "-q", "-m", "seed")
	return tmp_path


def _run(module: ModuleType, repo: Path, *args: str) -> int:
	return module.main(["--repo", str(repo), *args])


def test_clean_repo_passes_without_base(tmp_path: Path, capsys) -> None:
	module = _load_module()
	repo = _repo(tmp_path)

	assert _run(module, repo) == 0
	captured = capsys.readouterr()
	assert captured.out == ""
	assert captured.err == ""


def test_unstaged_trailing_whitespace_fails(tmp_path: Path, capsys) -> None:
	module = _load_module()
	repo = _repo(tmp_path)
	(tmp_path / "seed.txt").write_text("seed  \n", encoding="utf-8")

	assert _run(module, repo) == 1
	assert "trailing whitespace" in capsys.readouterr().out


def test_staged_trailing_whitespace_fails(tmp_path: Path, capsys) -> None:
	module = _load_module()
	repo = _repo(tmp_path)
	(tmp_path / "staged.txt").write_text("staged \n", encoding="utf-8")
	_git(repo, "add", "staged.txt")

	assert _run(module, repo) == 1
	assert "trailing whitespace" in capsys.readouterr().out


def test_committed_trailing_whitespace_fails_against_base(tmp_path: Path, capsys) -> None:
	"""干净 checkout 上普通 git diff --check 假绿，但门禁必须抓到已提交的空白。"""
	module = _load_module()
	repo = _repo(tmp_path)
	base = _git(repo, "rev-parse", "HEAD").stdout.strip()
	(tmp_path / "seed.txt").write_text("seed  \n", encoding="utf-8")
	_git(repo, "add", "seed.txt")
	_git(repo, "commit", "-q", "-m", "trailing whitespace")

	# 回归证明：这就是原门禁漏检的场景。
	assert _git(repo, "diff", "--check").returncode == 0
	assert _run(module, repo, "--base", base) == 1
	assert "trailing whitespace" in capsys.readouterr().out


def test_committed_clean_change_passes_against_base(tmp_path: Path) -> None:
	module = _load_module()
	repo = _repo(tmp_path)
	base = _git(repo, "rev-parse", "HEAD").stdout.strip()
	(tmp_path / "seed.txt").write_text("seed\nclean\n", encoding="utf-8")
	_git(repo, "add", "seed.txt")
	_git(repo, "commit", "-q", "-m", "clean change")

	assert _run(module, repo, "--base", base) == 0


def test_committed_conflict_markers_fail_against_base(tmp_path: Path, capsys) -> None:
	module = _load_module()
	repo = _repo(tmp_path)
	base = _git(repo, "rev-parse", "HEAD").stdout.strip()
	(tmp_path / "conflict.txt").write_text(
		"<<<<<<< HEAD\nours\n=======\ntheirs\n>>>>>>> branch\n", encoding="utf-8"
	)
	_git(repo, "add", "conflict.txt")
	_git(repo, "commit", "-q", "-m", "conflict markers")

	assert _run(module, repo, "--base", base) == 1
	assert "conflict marker" in capsys.readouterr().out


def test_staged_conflict_markers_fail(tmp_path: Path, capsys) -> None:
	module = _load_module()
	repo = _repo(tmp_path)
	(tmp_path / "conflict.txt").write_text(
		"<<<<<<< HEAD\nours\n=======\ntheirs\n>>>>>>> branch\n", encoding="utf-8"
	)
	_git(repo, "add", "conflict.txt")

	assert _run(module, repo) == 1
	assert "conflict marker" in capsys.readouterr().out


def test_zero_before_sha_falls_back_to_head_parent(tmp_path: Path, capsys) -> None:
	"""首推时 before 是 40 个 0：不能崩溃，回退到 HEAD^ 仍要抓到最后一个提交。"""
	module = _load_module()
	repo = _repo(tmp_path)
	(tmp_path / "seed.txt").write_text("seed  \n", encoding="utf-8")
	_git(repo, "add", "seed.txt")
	_git(repo, "commit", "-q", "-m", "trailing whitespace")

	assert _run(module, repo, "--base", ZERO_SHA) == 1
	captured = capsys.readouterr()
	assert "all-zero" in captured.err
	assert "HEAD^" in captured.err
	assert "trailing whitespace" in captured.out


def test_unavailable_base_falls_back_to_head_parent(tmp_path: Path, capsys) -> None:
	module = _load_module()
	repo = _repo(tmp_path)
	(tmp_path / "seed.txt").write_text("seed  \n", encoding="utf-8")
	_git(repo, "add", "seed.txt")
	_git(repo, "commit", "-q", "-m", "trailing whitespace")

	assert _run(module, repo, "--base", "no-such-ref") == 1
	captured = capsys.readouterr()
	assert "not available" in captured.err
	assert "HEAD^" in captured.err
	assert "trailing whitespace" in captured.out


def test_stale_base_branch_does_not_fail_on_its_own_whitespace(tmp_path: Path) -> None:
	"""base 分支在分叉后又提交了带空白的文件，不应算到当前分支头上。"""
	module = _load_module()
	repo = _repo(tmp_path)
	base_branch = _git(repo, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip()
	_git(repo, "checkout", "-q", "-b", "feature")
	(tmp_path / "seed.txt").write_text("seed\nfeature\n", encoding="utf-8")
	_git(repo, "add", "seed.txt")
	_git(repo, "commit", "-q", "-m", "clean feature change")
	_git(repo, "checkout", "-q", base_branch)
	(tmp_path / "base-only.txt").write_text("base  \n", encoding="utf-8")
	_git(repo, "add", "base-only.txt")
	_git(repo, "commit", "-q", "-m", "base branch whitespace")
	_git(repo, "checkout", "-q", "feature")

	assert _run(module, repo, "--base", base_branch) == 0


def test_root_commit_is_checked_against_empty_tree(tmp_path: Path, capsys) -> None:
	module = _load_module()
	(tmp_path / "root.txt").write_text("root  \n", encoding="utf-8")
	_git(tmp_path, "init", "-q")
	_git(tmp_path, "config", "user.email", "test@example.com")
	_git(tmp_path, "config", "user.name", "test")
	_git(tmp_path, "add", "root.txt")
	_git(tmp_path, "commit", "-q", "-m", "root")

	assert _run(module, tmp_path, "--base", ZERO_SHA) == 1
	captured = capsys.readouterr()
	assert "empty tree" in captured.err
	assert "trailing whitespace" in captured.out


def test_unborn_repo_staged_whitespace_fails(tmp_path: Path, capsys) -> None:
	module = _load_module()
	(tmp_path / "staged.txt").write_text("staged \n", encoding="utf-8")
	_git(tmp_path, "init", "-q")
	_git(tmp_path, "add", "staged.txt")

	assert _run(module, tmp_path) == 1
	assert "trailing whitespace" in capsys.readouterr().out


def test_not_a_git_repository_returns_2(tmp_path: Path, capsys) -> None:
	module = _load_module()

	assert _run(module, tmp_path) == 2
	assert "not a git repository" in capsys.readouterr().err
