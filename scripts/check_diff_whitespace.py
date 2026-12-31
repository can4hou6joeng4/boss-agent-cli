#!/usr/bin/env python3
"""Check the change under test for whitespace errors and conflict markers.

A bare ``git diff --check`` only compares the worktree against the index, so on a
clean checkout it is always green — even when the commits under review add
trailing whitespace or leftover conflict markers. This gate covers what is
actually being changed:

- unstaged edits: ``git diff --check``
- staged edits: ``git diff --cached --check``
- committed edits: ``git diff --check <merge-base> HEAD`` when ``--base`` is
  given (PR base sha / push ``before`` / previous release tag). Using
  ``merge-base`` keeps stale branches from crashing with "no merge base"; an
  empty, all-zero (first push) or unavailable base falls back to ``HEAD^`` with
  a visible notice on stderr.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path
from typing import Sequence


ROOT = Path(__file__).resolve().parents[1]
# 空树的固定 SHA；根提交与空树比较即可检查其所有新增行。
EMPTY_TREE_SHA = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"


def _git(repo: Path, args: Sequence[str]) -> subprocess.CompletedProcess[str]:
	return subprocess.run(
		("git", *args),
		cwd=repo,
		text=True,
		encoding="utf-8",
		errors="replace",
		capture_output=True,
		check=False,
	)


def _resolve_commit(repo: Path, ref: str) -> str | None:
	proc = _git(repo, ("rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}"))
	if proc.returncode != 0:
		return None
	commit = proc.stdout.strip()
	return commit or None


def _is_zero_sha(ref: str) -> bool:
	return bool(ref) and set(ref) == {"0"}


def _committed_target(repo: Path, base: str) -> tuple[str | None, list[str]]:
	"""解析要对比的已提交改动目标，返回 ``(target, notices)``。"""
	notices: list[str] = []
	head = _resolve_commit(repo, "HEAD")
	if head is None:
		return None, ["repository has no commits yet; skipping committed diff"]
	if not base or _is_zero_sha(base):
		notices.append(f"base {base!r} is empty or all-zero (first push); falling back to HEAD^")
	else:
		base_commit = _resolve_commit(repo, base)
		if base_commit is None:
			notices.append(f"base {base!r} is not available locally; falling back to HEAD^")
		else:
			proc = _git(repo, ("merge-base", base_commit, head))
			merge_base = proc.stdout.strip() if proc.returncode == 0 else ""
			if merge_base:
				return merge_base, notices
			notices.append(f"no merge base between {base!r} and HEAD; falling back to HEAD^")
	parent = _resolve_commit(repo, "HEAD^")
	if parent is not None:
		return parent, notices
	notices.append("HEAD has no parent; checking the root commit against the empty tree")
	return EMPTY_TREE_SHA, notices


def build_commands(repo: Path, base: str | None) -> tuple[list[tuple[str, ...]], list[str]]:
	"""返回要执行的 git 命令与降级提示；``base`` 为 None 时只检查工作区与暂存区。"""
	commands: list[tuple[str, ...]] = [
		("diff", "--check"),
		("diff", "--cached", "--check"),
	]
	notices: list[str] = []
	if base is not None:
		target, notices = _committed_target(repo, base)
		if target is not None:
			commands.append(("diff", "--check", target, "HEAD"))
	return commands, notices


def run_checks(repo: Path, base: str | None) -> tuple[bool, str, str]:
	"""执行所有空白检查，返回 ``(ok, stdout, stderr)``。"""
	commands, notices = build_commands(repo, base)
	stdout_parts: list[str] = []
	stderr_parts: list[str] = [f"check_diff_whitespace: {notice}\n" for notice in notices]
	ok = True
	for args in commands:
		proc = _git(repo, args)
		if proc.stdout:
			stdout_parts.append(proc.stdout)
		if proc.stderr:
			stderr_parts.append(proc.stderr)
		if proc.returncode != 0:
			ok = False
	return ok, "".join(stdout_parts), "".join(stderr_parts)


def main(argv: Sequence[str] | None = None) -> int:
	parser = argparse.ArgumentParser(
		description="检查本次改动的尾随空白与冲突标记（覆盖未暂存、已暂存与相对 base 的已提交改动）"
	)
	parser.add_argument(
		"--base",
		default=None,
		help="对比的基线 ref（如 PR base sha、push before、上一 tag）；省略时只检查未暂存与已暂存改动",
	)
	parser.add_argument("--repo", default=None, help="git 仓库路径（默认脚本所在仓库根）")
	args = parser.parse_args(argv)
	repo = Path(args.repo) if args.repo else ROOT
	if _git(repo, ("rev-parse", "--git-dir")).returncode != 0:
		print(f"check_diff_whitespace: not a git repository: {repo}", file=sys.stderr)
		return 2
	ok, stdout, stderr = run_checks(repo, args.base)
	if stdout:
		print(stdout, end="")
	if stderr:
		print(stderr, end="", file=sys.stderr)
	return 0 if ok else 1


if __name__ == "__main__":
	raise SystemExit(main())
