#!/usr/bin/env python3
"""按改动面选择并执行最小相关检查，配套 CONTRIBUTING「分层检查矩阵」。

本地只跑与改动面相关的检查，全量交给 CI（见 CONTRIBUTING.md 的分层检查矩阵与
docs/maintainer/branch-protection.md）。本脚本用 ``git diff --name-only`` 取改动面，
把命中矩阵里某一行的文件映射成对应检查集合并逐个执行；任一检查失败即整体非零退出。
每条检查都会打印「跑了什么」以及「为什么选中」，方便人工核对。

矩阵里依赖 ``uv build`` / ``--fresh-install`` 的全新安装验证属发布前完整门禁，
不放进本地增量脚本（它慢且需要构建产物），仅保留可快速执行的 ``uv lock --check``。
"""

from __future__ import annotations

import argparse
import fnmatch
import math
import os
import re
import signal
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, IO, Sequence


ROOT = Path(__file__).resolve().parents[1]

# 本地单项检查的默认时长上限。完整 quality_baseline（含全量离线测试）可能
# 在慢机器上持续数分钟，因此默认值偏宽；调用方可用环境变量按需调大。
DEFAULT_CHECK_TIMEOUT_SECONDS = 900.0
_CHECK_TIMEOUT_ENV = "BOSS_CHECK_CHANGED_TIMEOUT"
# 子进程输出上限：防止异常刷屏把内存吃光；失败时保留尾部诊断。
_OUTPUT_LIMIT_BYTES = 16 * 1024 * 1024
_TASK_KILL_TIMEOUT_SECONDS = 10.0
# 父进程正常退出后等待读取线程排空的短暂宽限；仍存活说明后代持有管道。
_NORMAL_DRAIN_SECONDS = 1.0
_DRAIN_GRACE_SECONDS = 5.0


class CheckChangedError(RuntimeError):
	"""check_changed 的可诊断执行错误。"""


@dataclass(frozen=True)
class Rule:
	"""一条「改动面 -> 检查」的映射，字段与 CONTRIBUTING 分层检查矩阵逐行对应。"""

	name: str
	matched: str
	facets: tuple[str, ...]
	tests: tuple[str, ...] = ()
	quality_baseline: bool = False
	smoke: bool = False
	lock_check: bool = False
	git_diff_check: bool = False
	# 回执改动额外跑 tag 校验；命令面暴露到 MCP 时追加 MCP 测试。
	receipt_tags: bool = False
	mcp_extra_tests: tuple[str, ...] = ()


@dataclass(frozen=True)
class Check:
	"""一次待执行的动作。``argv`` 为空表示纯 git 动作（如 ``git diff --check``）。"""

	label: str
	kind: str
	argv: tuple[str, ...] = ()
	env: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class RuleHit:
	rule: Rule
	files: tuple[str, ...]


@dataclass
class Selected:
	"""聚合所有命中规则后的去重检查集合，保留每个检查的命中原因。"""

	checks: list[Check] = field(default_factory=list)
	_reasons: dict[str, list[str]] = field(default_factory=dict)

	def add(self, check: Check, reason: str) -> None:
		key = _check_key(check)
		if key not in self._reasons:
			self.checks.append(check)
			self._reasons[key] = [reason]
		else:
			self._reasons[key].append(reason)

	def reasons(self, check: Check) -> list[str]:
		return list(self._reasons.get(_check_key(check), []))


# 与 CONTRIBUTING 分层检查矩阵逐行对应；顺序即矩阵表里的行序。
RULES: tuple[Rule, ...] = (
	Rule(
		name="contract",
		matched="src/boss_agent_cli/output.py, src/boss_agent_cli/display.py, src/boss_agent_cli/schema/",
		facets=("契约 / 输出层",),
		tests=(
			"tests/test_cli_invariants.py",
			"tests/test_schema_contract.py",
			"tests/test_schema_formats.py",
			"tests/test_output.py",
			"tests/test_display.py",
		),
		quality_baseline=True,
	),
	Rule(
		name="command",
		matched="src/boss_agent_cli/commands/, src/boss_agent_cli/register.py, src/boss_agent_cli/mcp_tools.py, src/boss_agent_cli/mcp_args.py, src/boss_agent_cli/mcp_server.py, mcp-server/server.py",
		facets=("命令面",),
		smoke=True,
		tests=(
			"tests/test_commands.py",
			"tests/test_recruiter_commands.py",
			"tests/test_new_commands.py",
		),
		mcp_extra_tests=(
			"tests/test_mcp_server_protocol.py",
			"tests/test_mcp_handler_registration.py",
		),
	),
	Rule(
		name="docs",
		matched=(
			"README*, CONTRIBUTING*, CHANGELOG.md, ROADMAP*.md, SECURITY.md, SUPPORT*.md, "
			"CODE_OF_CONDUCT.md, docs/, llms.txt, .github/PULL_REQUEST_TEMPLATE.md"
		),
		facets=("文档",),
		tests=(
			"tests/test_agent_docs.py",
			"tests/test_open_source_docs.py",
		),
		git_diff_check=True,
	),
	Rule(
		name="notes",
		matched="docs/notes/",
		facets=("决策笔记",),
		tests=("tests/test_decision_notes_guard.py",),
	),
	Rule(
		name="changelog",
		matched="CHANGELOG.md, docs/changelog-archive.md",
		facets=("CHANGELOG 结构",),
		tests=("tests/test_changelog_structure.py",),
	),
	Rule(
		name="release",
		matched=(
			".github/workflows/, release-receipts/*.toml, CHANGELOG.md, docs/releases/, "
			"docs/release-notes*.md, scripts/verify_release.py, scripts/check_receipt_tags.py, "
			"scripts/build_accepted_dist.sh, scripts/release_receipt.py, scripts/_release_probe.py"
		),
		facets=("发布 / CI",),
		tests=(
			"tests/test_workflow_receipt_gate.py",
			"tests/test_release_verification.py",
			"tests/test_release_workflow_invariants.py",
			"tests/test_release_receipt.py",
		),
	),
	Rule(
		name="receipt",
		matched="release-receipts/*.toml, release-receipts/*.constraints",
		facets=("发布回执",),
		tests=(
			"tests/test_workflow_receipt_gate.py",
			"tests/test_release_verification.py",
			"tests/test_release_workflow_invariants.py",
			"tests/test_release_receipt.py",
		),
		receipt_tags=True,
	),
	Rule(
		name="dependency",
		matched="pyproject.toml, uv.lock, release-receipts/*.constraints",
		facets=("依赖",),
		lock_check=True,
	),
	Rule(
		name="tooling",
		matched="scripts/check_changed.py, scripts/quality_baseline.py, scripts/check_diff_whitespace.py",
		facets=("工具脚本",),
		tests=(
			"tests/test_check_changed.py",
			"tests/test_quality_baseline.py",
			"tests/test_open_source_docs.py",
			"tests/test_check_diff_whitespace.py",
		),
	),
)


def _glob_matches(path: str, pattern: str) -> bool:
	pattern = pattern.rstrip("/")
	if fnmatch.fnmatch(path, pattern):
		return True
	# 目录规则（以 / 结尾）应命中其下任意深度文件，而非仅同名条目。
	if path.startswith(pattern + "/"):
		return True
	if path == pattern:
		return True
	return False


def match_rules(changed_files: Sequence[str]) -> dict[str, RuleHit]:
	"""返回「规则名 -> 命中详情」；只包含至少命中一个文件的规则，保持矩阵行序。"""
	hits: dict[str, RuleHit] = {}
	for rule in RULES:
		patterns = tuple(part.strip() for part in rule.matched.split(","))
		matched_files = tuple(path for path in changed_files if any(_glob_matches(path, p) for p in patterns))
		if matched_files:
			hits[rule.name] = RuleHit(rule=rule, files=matched_files)
	return hits


def _pytest_check(tests: Sequence[str]) -> Check:
	return Check(label=f"pytest {' '.join(tests)}", kind="pytest", argv=tuple(tests))


def select_checks(hits: dict[str, RuleHit]) -> Selected:
	"""把命中的规则展开成去重后的检查集合，并记录每条检查的命中原因。"""
	selected = Selected()
	pytest_batch: list[str] = []
	pytest_reasons: list[str] = []

	def flush_pytest() -> None:
		nonlocal pytest_batch, pytest_reasons
		if pytest_batch:
			selected.add(_pytest_check(pytest_batch), pytest_reasons[0])
			# 追加更多原因
			for reason in pytest_reasons[1:]:
				key = _check_key(_pytest_check(pytest_batch))
				if reason not in selected._reasons[key]:
					selected._reasons[key].append(reason)
			pytest_batch = []
			pytest_reasons = []

	for name, hit in hits.items():
		rule = hit.rule
		facet = "、".join(rule.facets)
		# 命令面的 MCP 追加测试只在改动确含 MCP 相关文件时触发（与矩阵「暴露到 MCP 时」一致）。
		if rule.smoke:
			selected.add(
				Check(label="BOSS_SMOKE_DRY_RUN=1 python scripts/smoke_p0.py", kind="smoke"),
				f"命中{facet}：{' '.join(hit.files)}",
			)
		if rule.lock_check:
			selected.add(
				Check(label="uv lock --check", kind="lock"),
				f"命中{facet}：{' '.join(hit.files)}",
			)
		if rule.git_diff_check:
			selected.add(
				Check(label="git diff --check", kind="gitdiff"),
				f"命中{facet}：{' '.join(hit.files)}",
			)
		if rule.quality_baseline:
			selected.add(
				Check(label="python scripts/quality_baseline.py", kind="quality"),
				f"命中{facet}：{' '.join(hit.files)}",
			)
		if rule.receipt_tags:
			selected.add(
				Check(
					label="python scripts/check_receipt_tags.py --changed-files <stdin> --print-only",
					kind="receipt",
				),
				f"命中{facet}：{' '.join(hit.files)}",
			)
		# 命令面改动里若含 MCP 相关文件，追加 MCP 测试。
		if rule.name == "command" and any(
			path.endswith(
				("register.py", "mcp_tools.py", "mcp_args.py", "mcp_server.py", "mcp-server/server.py")
			)
			for path in hit.files
		):
			selected.add(
				_pytest_check(rule.mcp_extra_tests),
				f"命令面暴露到 MCP（{' '.join(p for p in hit.files if p.endswith(('register.py', 'mcp_tools.py', 'mcp_args.py', 'mcp_server.py', 'mcp-server/server.py')))}）",
			)
		if rule.tests:
			for test in rule.tests:
				if test not in pytest_batch:
					pytest_batch.append(test)
			pytest_reasons.append(f"命中{facet}：{' '.join(hit.files)}")

	flush_pytest()
	return selected


def _check_key(check: Check) -> str:
	return "|".join((check.kind, *check.argv))


def changed_files(
	repo: Path,
	base: str | None,
	include_untracked: bool = True,
	*,
	timeout: float | None = None,
) -> list[str]:
	"""用 git 取相对基线的改动面；``base`` 为空时用暂存区 / 工作区改动。

	先按 merge-base 求改动，退化时回退到三点 diff；未跟踪的纯新增文件也纳入。
	"""
	effective_timeout = _resolve_timeout(timeout)
	paths: set[str] = set()
	if base:
		base_commit = _git_output(
			repo,
			("rev-parse", "--verify", f"{base}^{{commit}}"),
			timeout=effective_timeout,
		)
		if base_commit is None:
			raise ValueError(f"无效的 base ref：{base}")
		# merge-base 结果带尾部换行，必须 strip：否则 ``git diff --name-only "<sha>\n"``
		# 会 rc=128（fatal: ambiguous argument），循环随即退化到三点 diff，而三点 diff
		# 只比较提交、忽略工作区未提交改动，导致「已保存未提交」的改动被漏检（Issue #3589 根因 B）。
		merge_base = _git_output(repo, ("merge-base", base, "HEAD"), timeout=effective_timeout)
		merge_base = merge_base.strip() if merge_base else None
		spec = merge_base or f"{base}...HEAD"
		for ref in (f"{spec}", f"{base}...HEAD"):
			out = _git_output(repo, ("diff", "--name-only", "--no-renames", ref), timeout=effective_timeout)
			if out is not None:
				paths.update(line for line in out.splitlines() if line.strip())
				break
	else:
		out = _git_output(repo, ("diff", "--name-only", "--no-renames", "HEAD"), timeout=effective_timeout)
		if out is not None:
			paths.update(line for line in out.splitlines() if line.strip())
	if include_untracked:
		# ``-z`` 让路径原样输出、以 NUL 分隔，天然免去空格 / 非 ASCII 的引号与 C 转义；
		# ``-uall`` 展开未跟踪目录，逐个文件列出而非只报顶层目录。
		status = _git_output(repo, ("status", "--porcelain", "-z", "-uall"), timeout=effective_timeout)
		if status is not None:
			paths.update(_parse_status_z(status))
	return sorted(paths)


def _parse_status_z(status: str) -> set[str]:
	"""解析 ``git status --porcelain -z -uall`` 的输出，抽取每条目的路径。

	``-z`` 下每条记录形如 ``XY<空格>路径`` 后跟 NUL；重命名 / 复制是两条记录：
	``XY<空格>新路径`` 后跟 ``旧路径``（无 XY 前缀）。改动面必须同时包含新旧路径，
	否则旧路径命中的检查规则会被漏掉。
	"""
	paths: set[str] = set()
	records = status.split("\x00")
	pending_source = False
	for raw in records:
		if pending_source:
			# 上一条是重命名 / 复制，本条是其源路径（旧路径）。
			if raw:
				paths.add(raw)
			pending_source = False
			continue
		if not raw.strip():
			continue
		entry = raw[3:]  # 去掉固定的 "XY "（两列状态码 + 一个空格）。
		if entry:
			paths.add(entry)
		# 状态码含 R（rename）或 C（copy）时，其后紧跟一条被重命名 / 复制的旧路径。
		if raw[0] in ("R", "C") or (len(raw) > 1 and raw[1] in ("R", "C")):
			pending_source = True
	return paths


def _git_output(repo: Path, args: Sequence[str], *, timeout: float | None = None) -> str | None:
	effective_timeout = _resolve_timeout(timeout)
	result = _run_subprocess(
		("git", *args),
		cwd=repo,
		timeout=effective_timeout,
	)
	if result.timed_out or result.output_truncated:
		detail = result.stderr.strip().removeprefix("check_changed: ")
		raise CheckChangedError(detail or f"git {' '.join(args)} 执行失败")
	if result.returncode != 0:
		return None
	return result.stdout


@dataclass(frozen=True)
class _SubprocessResult:
	returncode: int
	stdout: str
	stderr: str
	timed_out: bool = False
	output_truncated: bool = False


def _parse_timeout(raw: str) -> float:
	try:
		value = float(raw)
	except (TypeError, ValueError) as exc:
		raise ValueError("timeout 必须为正数") from exc
	if not math.isfinite(value) or value <= 0:
		raise ValueError("timeout 必须为有限正数")
	return value


def _positive_timeout(raw: str) -> float:
	try:
		return _parse_timeout(raw)
	except ValueError as exc:
		raise argparse.ArgumentTypeError(str(exc)) from exc


def _resolve_timeout(timeout: float | None = None) -> float:
	if timeout is not None:
		if isinstance(timeout, bool):
			raise CheckChangedError("timeout 必须为有限正数")
		try:
			return _parse_timeout(str(timeout))
		except ValueError as exc:
			raise CheckChangedError(f"timeout 必须为有限正数：{timeout!r}") from exc
	raw = os.environ.get(_CHECK_TIMEOUT_ENV, "").strip()
	if not raw:
		return DEFAULT_CHECK_TIMEOUT_SECONDS
	try:
		return _parse_timeout(raw)
	except ValueError as exc:
		raise CheckChangedError(f"{_CHECK_TIMEOUT_ENV} 必须为有限正数，实际是 {raw[:40]!r}") from exc


def _terminate_process_tree(process: subprocess.Popen[bytes]) -> None:
	"""终止整个子进程组；POSIX 用 SIGKILL，Windows 尽力 taskkill。"""
	if os.name == "nt":
		try:
			subprocess.run(
				["taskkill", "/PID", str(process.pid), "/T", "/F"],
				stdin=subprocess.DEVNULL,
				stdout=subprocess.DEVNULL,
				stderr=subprocess.DEVNULL,
				timeout=_TASK_KILL_TIMEOUT_SECONDS,
				check=False,
			)
		except (OSError, subprocess.SubprocessError):
			pass
		try:
			process.kill()
		except OSError:
			pass
		return
	try:
		os.killpg(process.pid, signal.SIGKILL)
	except OSError:
		pass


def _drain_output(
	stream: IO[bytes],
	capture: bytearray,
	limit: int,
	lock: threading.Lock,
	on_limit: Callable[[], None],
) -> None:
	"""持续排空一条输出流，只保留末尾 limit 字节；首次超限时触发回调。"""
	seen = 0
	reported = False
	while True:
		try:
			chunk = stream.read(65536)
		except (OSError, ValueError):
			break
		if not chunk:
			break
		seen += len(chunk)
		with lock:
			capture.extend(chunk)
			if len(capture) > limit:
				del capture[:-limit]
		if seen > limit and not reported:
			reported = True
			on_limit()


def _join_threads(threads: Sequence[threading.Thread], timeout: float) -> None:
	deadline = time.monotonic() + max(0.0, timeout)
	for thread in threads:
		remaining = deadline - time.monotonic()
		if remaining <= 0:
			break
		thread.join(timeout=remaining)


def _run_subprocess(
	argv: Sequence[str],
	*,
	cwd: Path,
	env: dict[str, str] | None = None,
	timeout: float | None = None,
	output_limit: int | None = None,
) -> _SubprocessResult:
	"""有界执行外部命令：超时回收进程树，输出限制在内存上限内。

	POSIX 使用独立会话 / 进程组，超时或输出超限时 ``killpg(SIGKILL)`` 回收
	仍持有管道的后代；Windows 使用 ``taskkill /T /F`` 尽力清理。已知限制：
	Windows 父进程先退出时可能残留孤立后代，由清理超时兜底，不会阻塞调用方。
	"""
	try:
		effective_timeout = _resolve_timeout(timeout)
	except CheckChangedError as exc:
		return _SubprocessResult(2, "", f"check_changed: {exc}")
	limit = _OUTPUT_LIMIT_BYTES if output_limit is None else output_limit
	if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
		return _SubprocessResult(2, "", "check_changed: 输出上限必须是正整数")
	popen_kwargs: dict[str, Any] = {
		"stdin": subprocess.DEVNULL,
		"cwd": cwd,
		"env": env,
		"stdout": subprocess.PIPE,
		"stderr": subprocess.PIPE,
	}
	if os.name == "nt":
		popen_kwargs["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
	else:
		popen_kwargs["start_new_session"] = True
	try:
		process = subprocess.Popen(tuple(argv), **popen_kwargs)
	except OSError as exc:
		return _SubprocessResult(1, "", f"无法启动外部命令 {argv[0]}: {exc}")

	stdout_capture = bytearray()
	stderr_capture = bytearray()
	stdout_lock = threading.Lock()
	stderr_lock = threading.Lock()
	limit_exceeded = threading.Event()
	limit_lock = threading.Lock()

	def trigger_limit() -> None:
		with limit_lock:
			if limit_exceeded.is_set():
				return
			limit_exceeded.set()
		_terminate_process_tree(process)

	reader_pairs: list[tuple[threading.Thread, IO[bytes] | None]] = []
	if process.stdout is not None:
		reader_pairs.append(
			(
				threading.Thread(
					target=_drain_output,
					args=(process.stdout, stdout_capture, limit, stdout_lock, trigger_limit),
					daemon=True,
				),
				process.stdout,
			)
		)
	if process.stderr is not None:
		reader_pairs.append(
			(
				threading.Thread(
					target=_drain_output,
					args=(process.stderr, stderr_capture, limit, stderr_lock, trigger_limit),
					daemon=True,
				),
				process.stderr,
			)
		)
	started: list[threading.Thread] = []
	startup_error: str | None = None
	timed_out = False
	try:
		try:
			for thread, _stream in reader_pairs:
				thread.start()
				started.append(thread)
		except RuntimeError as exc:
			startup_error = f"check_changed: 无法启动输出读取线程: {exc}"
		else:
			try:
				process.wait(timeout=effective_timeout)
			except subprocess.TimeoutExpired:
				timed_out = True
			except OSError as exc:
				startup_error = f"check_changed: 等待外部命令失败: {exc}"
	finally:
		abnormal = (
			startup_error is not None
			or timed_out
			or limit_exceeded.is_set()
			or process.poll() is None
		)
		if abnormal:
			_terminate_process_tree(process)
		else:
			# 父进程正常退出后先给读取线程一个短暂排空机会；仍存活说明后代
			# 继承了输出管道，终止整棵进程树让管道关闭，避免无限阻塞。
			_join_threads(started, _NORMAL_DRAIN_SECONDS)
			if any(thread.is_alive() for thread in started):
				_terminate_process_tree(process)
		try:
			process.wait(timeout=_DRAIN_GRACE_SECONDS)
		except (OSError, subprocess.SubprocessError):
			pass
		_join_threads(started, _DRAIN_GRACE_SECONDS)
		for thread, stream in reader_pairs:
			if stream is not None and (thread not in started or not thread.is_alive()):
				try:
					stream.close()
				except OSError:
					pass

	with stdout_lock:
		stdout = bytes(stdout_capture).decode("utf-8", errors="replace")
	with stderr_lock:
		stderr = bytes(stderr_capture).decode("utf-8", errors="replace")
	truncated = limit_exceeded.is_set()
	if startup_error is not None:
		stderr = f"{startup_error}\n{stderr}".rstrip() if stderr.strip() else startup_error
		returncode = 1
	else:
		returncode = process.returncode if isinstance(process.returncode, int) else 1
		if truncated:
			stderr = f"check_changed: 命令输出超过 {limit} 字节上限，已停止并清理进程树\n{stderr}".rstrip()
		elif timed_out:
			stderr = f"check_changed: 命令超时（{effective_timeout:g} 秒），已终止进程树\n{stderr}".rstrip()
	return _SubprocessResult(
		returncode,
		stdout,
		stderr,
		timed_out=timed_out,
		output_truncated=truncated,
	)


def _resolve_command(argv: Sequence[str]) -> tuple[str, ...]:
	"""优先用 ``uv run --locked``，缺失 uv 时退回裸命令（与 quality_baseline 一致）。"""
	uv = shutil.which("uv")
	if uv:
		return (uv, "run", "--locked", *argv)
	return tuple(argv)


def run_check(
	check: Check,
	repo: Path,
	base: str | None,
	timeout: float | None = None,
) -> tuple[bool, str, str]:
	"""执行单条检查，返回 ``(ok, stdout, stderr)``。"""
	try:
		effective_timeout = _resolve_timeout(timeout)
	except CheckChangedError as exc:
		return False, "", f"check_changed: {exc}"
	env = os.environ.copy()
	env.setdefault("PYTHONUTF8", "1")
	env.update(check.env)
	if check.kind == "smoke":
		env["BOSS_SMOKE_DRY_RUN"] = "1"
	if check.kind == "pytest":
		argv = _resolve_command(("pytest", "-q", *check.argv))
	elif check.kind == "smoke":
		argv = _resolve_command(("python", "scripts/smoke_p0.py"))
	elif check.kind == "quality":
		argv = _resolve_command(("python", "scripts/quality_baseline.py"))
	elif check.kind == "lock":
		argv = _resolve_command(("lock", "--check")) if not shutil.which("uv") else ("uv", "lock", "--check")
	elif check.kind == "gitdiff":
		commands = [("git", "diff", "--check"), ("git", "diff", "--cached", "--check")]
		if base:
			try:
				merge_base = _git_output(
					repo,
					("merge-base", base, "HEAD"),
					timeout=effective_timeout,
				)
			except CheckChangedError as exc:
				return False, "", f"check_changed: {exc}"
			spec = merge_base.strip() if merge_base and merge_base.strip() else base
			commands.append(("git", "diff", "--check", spec))
		outputs: list[str] = []
		errors: list[str] = []
		ok = True
		for command in commands:
			result = _run_subprocess(
				command,
				cwd=repo,
				env=env,
				timeout=effective_timeout,
			)
			outputs.append(result.stdout)
			errors.append(result.stderr)
			if result.returncode != 0 or result.timed_out or result.output_truncated:
				ok = False
		return ok, "".join(outputs), "".join(errors)
	elif check.kind == "receipt":
		# 回执 tag 校验：check_receipt_tags.py 的 --changed-files 契约是「一个文件、每行一个路径」，
		# 因此把过滤出的回执路径写进临时文件再传路径，而非把路径列表当值传入（Issue #3590）。
		try:
			changed = changed_files(repo, base, include_untracked=True, timeout=effective_timeout)
		except CheckChangedError as exc:
			return False, "", f"check_changed: {exc}"
		filtered = [
			p
			for p in changed
			if re.match(r"release-receipts/[^/]+\.(?:toml|constraints)$", p)
		]
		with tempfile.NamedTemporaryFile(
			"w", suffix=".txt", delete=False, encoding="utf-8"
		) as listing:
			listing.write("\n".join(filtered))
			listing_path = listing.name
		try:
			argv = _resolve_command(
				(
					"python",
					"scripts/check_receipt_tags.py",
					"--changed-files",
					listing_path,
					"--print-only",
				)
			)
			result = _run_subprocess(argv, cwd=repo, env=env, timeout=effective_timeout)
		finally:
			try:
				os.unlink(listing_path)
			except OSError:
				pass
		return _result_tuple(result)
	else:  # pragma: no cover - 防御性分支
		return False, "", f"unknown check kind: {check.kind}"
	result = _run_subprocess(argv, cwd=repo, env=env, timeout=effective_timeout)
	return _result_tuple(result)


def _result_tuple(result: _SubprocessResult) -> tuple[bool, str, str]:
	return (
		result.returncode == 0 and not result.timed_out and not result.output_truncated,
		result.stdout,
		result.stderr,
	)


def build_parser() -> argparse.ArgumentParser:
	parser = argparse.ArgumentParser(
		description="按改动面选择并执行最小相关检查（配套 CONTRIBUTING 分层检查矩阵）",
	)
	parser.add_argument(
		"--base",
		default="origin/master",
		help="对比的基线 ref（默认 origin/master）；传空字符串表示只看工作区 / 暂存区改动",
	)
	parser.add_argument(
		"--list-only",
		action="store_true",
		help="只列出将执行的检查与选中原因，不实际运行",
	)
	parser.add_argument(
		"--repo",
		default=None,
		help="git 仓库路径（默认脚本所在仓库根）",
	)
	parser.add_argument(
		"--timeout",
		type=_positive_timeout,
		default=None,
		help=f"单项检查超时秒数（默认 {DEFAULT_CHECK_TIMEOUT_SECONDS:g}；也可用 {_CHECK_TIMEOUT_ENV}）",
	)
	return parser


def main(argv: Sequence[str] | None = None) -> int:
	args = build_parser().parse_args(argv)
	repo = Path(args.repo) if args.repo else ROOT
	base = args.base or None
	try:
		effective_timeout = _resolve_timeout(args.timeout)
		changed = changed_files(repo, base, timeout=effective_timeout)
	except ValueError as error:
		print(str(error), file=sys.stderr)
		return 2
	except CheckChangedError as exc:
		print(f"check_changed: {exc}", file=sys.stderr)
		return 2
	if not changed:
		print(f"无改动面（base={base or 'worktree'}），不执行任何检查。")
		return 0
	hits = match_rules(changed)
	if not hits:
		print("改动文件未命中任何检查面：")
		for path in changed:
			print(f"  - {path}")
		print("无需本地相关检查（全量由 CI 兜底）。")
		return 0

	print(f"改动面（base={base or 'worktree'}，共 {len(changed)} 个文件）：")
	for name, hit in hits.items():
		print(f"  [{name}] {'、'.join(hit.rule.facets)}：{len(hit.files)} 个文件")
		for path in hit.files:
			print(f"      - {path}")

	selected = select_checks(hits)
	if not selected.checks:
		print("命中检查面但没有可执行动作。")
		return 0

	print(f"\n将执行 {len(selected.checks)} 条检查：")
	for check in selected.checks:
		print(f"  - {check.label}")
		for reason in selected.reasons(check):
			print(f"      原因：{reason}")

	if args.list_only:
		return 0

	print()
	failures = 0
	for check in selected.checks:
		ok, stdout, stderr = run_check(check, repo, base, timeout=effective_timeout)
		status = "ok" if ok else "failed"
		print(f"[{status}] {check.label}")
		if stdout.strip():
			print(_indent(stdout.rstrip()))
		if stderr.strip():
			print(_indent(stderr.rstrip()), file=sys.stderr)
		if not ok:
			failures += 1

	if failures:
		print(f"\n{failures} 条检查失败。")
		return 1
	print("\n全部相关检查通过。")
	return 0


def _indent(text: str) -> str:
	return "\n".join(f"    {line}" for line in text.splitlines())


if __name__ == "__main__":
	raise SystemExit(main())
