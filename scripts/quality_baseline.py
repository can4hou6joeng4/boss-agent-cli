#!/usr/bin/env python3
"""Run the local P0 quality baseline for boss-agent-cli.

The baseline is intentionally offline and deterministic: it checks linting,
the full offline test suite, and type checking in one place so agents, humans,
and CI can verify a change before opening a PR.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import signal
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import IO, Any, Sequence


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_STEPS: tuple[tuple[str, tuple[str, ...]], ...] = (
	("ruff", ("ruff", "check", "src/boss_agent_cli", "tests", "scripts", "mcp-server", "--output-format=concise")),
	("pytest", ("pytest", "-q")),
	("mypy", ("mypy", "src/boss_agent_cli")),
)
# 全量离线测试在慢机器上约需 8 分钟；单步默认 20 分钟覆盖 pytest 峰值，
# 总预算 45 分钟覆盖三步的最坏组合，同时避免无界挂起。
DEFAULT_TIMEOUT_SECONDS = 1200
DEFAULT_DEADLINE_SECONDS = 2700
MAX_TIMEOUT_SECONDS = 3600
MAX_DEADLINE_SECONDS = 24 * 60 * 60
# 每个输出流（stdout / stderr）的独立字节上限；保留尾部以留下最靠近失败的诊断，
# 超限后继续排空而不扩大内存。
MAX_OUTPUT_BYTES = 1024 * 1024
# 正常退出后等待读取线程自然退出的短暂时间；超时仍存活说明后代持有管道，
# 需要清理整棵进程树。
_NORMAL_DRAIN_SECONDS = 1.0
# 进程树终止后等待读取线程退出的宽限；管道已关闭时正常立即返回。
_DRAIN_GRACE_SECONDS = 5.0
_TIMEOUT_ENV = "BOSS_QUALITY_BASELINE_TIMEOUT"
_DEADLINE_ENV = "BOSS_QUALITY_BASELINE_DEADLINE"
_NATIVE_SUBPROCESS_RUN = subprocess.run


@dataclass(frozen=True)
class StepResult:
	name: str
	command: tuple[str, ...]
	status: str
	returncode: int | None
	stdout: str
	stderr: str

	def as_dict(self) -> dict[str, object]:
		return {
			"name": self.name,
			"command": list(self.command),
			"status": self.status,
			"returncode": self.returncode,
			"stdout": self.stdout,
			"stderr": self.stderr,
		}


def _resolve_command(command: Sequence[str]) -> tuple[str, ...]:
	uv = shutil.which("uv")
	if uv:
		return (uv, "run", "--locked", *command)
	return tuple(command)


def _parse_bounded_seconds(raw: str, *, name: str, maximum: int) -> int:
	value = raw.strip()
	if not value:
		raise ValueError(f"{name} 不能为空")
	if any(char in value for char in (".", "e", "E", "+", "-")):
		raise ValueError(f"{name} 必须是整数秒")
	try:
		seconds = int(value)
	except ValueError as exc:
		raise ValueError(f"{name} 必须是整数秒") from exc
	if seconds < 1 or seconds > maximum:
		raise ValueError(f"{name} 必须在 1-{maximum} 秒之间")
	return seconds


def _resolve_timeout(timeout_seconds: int | None) -> int:
	if timeout_seconds is not None:
		if (
			isinstance(timeout_seconds, bool)
			or not isinstance(timeout_seconds, int)
			or not 1 <= timeout_seconds <= MAX_TIMEOUT_SECONDS
		):
			raise ValueError(f"timeout 必须是 1-{MAX_TIMEOUT_SECONDS} 之间的整数秒")
		return timeout_seconds
	raw_timeout = os.environ.get(_TIMEOUT_ENV, "").strip()
	if not raw_timeout:
		return DEFAULT_TIMEOUT_SECONDS
	return _parse_bounded_seconds(raw_timeout, name=_TIMEOUT_ENV, maximum=MAX_TIMEOUT_SECONDS)


def _resolve_deadline(deadline_seconds: int | None) -> int:
	if deadline_seconds is not None:
		if (
			isinstance(deadline_seconds, bool)
			or not isinstance(deadline_seconds, int)
			or not 1 <= deadline_seconds <= MAX_DEADLINE_SECONDS
		):
			raise ValueError(f"deadline 必须是 1-{MAX_DEADLINE_SECONDS} 之间的整数秒")
		return deadline_seconds
	raw_deadline = os.environ.get(_DEADLINE_ENV, "").strip()
	if not raw_deadline:
		return DEFAULT_DEADLINE_SECONDS
	return _parse_bounded_seconds(raw_deadline, name=_DEADLINE_ENV, maximum=MAX_DEADLINE_SECONDS)


def _resolve_limits(timeout_seconds: int | None, deadline_seconds: int | None) -> tuple[int, int]:
	timeout = _resolve_timeout(timeout_seconds)
	deadline = _resolve_deadline(deadline_seconds)
	return timeout, deadline


def _terminate_process_tree(process: subprocess.Popen[bytes]) -> None:
	"""终止整棵进程树，尽力回收继承了输出管道的后代。

	POSIX 下子进程以 ``start_new_session`` 启动，进程组 id 即其 pid，向进程组
	发送 SIGKILL 可回收全部后代。Windows 无法可靠枚举已退出父进程的后代，
	退回 ``taskkill /T /F`` 尽力清理；已知限制是父进程先退出时 /T 可能漏掉
	已孤立的孙进程。
	"""
	if os.name == "nt":
		try:
			subprocess.run(
				["taskkill", "/PID", str(process.pid), "/T", "/F"],
				stdin=subprocess.DEVNULL,
				stdout=subprocess.DEVNULL,
				stderr=subprocess.DEVNULL,
				timeout=10,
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


def _read_bounded_stream(stream: IO[bytes], capture: bytearray, limit: int) -> None:
	"""持续排空流，只保留最多 limit 字节的尾部，避免异常输出耗尽内存。"""
	while True:
		chunk = stream.read(65536)
		if not chunk:
			break
		capture.extend(chunk)
		# 留出 2× 上限的缓冲，避免每块输出都搬移整个尾部；最终只返回末尾 limit 字节。
		if len(capture) > limit * 2:
			del capture[:-limit]


def _decode_output(raw: bytes) -> str:
	return raw.decode("utf-8", errors="replace")


def _run_bounded(
	command: Sequence[str],
	*,
	cwd: Path,
	env: dict[str, str],
	timeout: float,
	max_output_bytes: int = MAX_OUTPUT_BYTES,
) -> tuple[int | None, str, str, bool]:
	"""有界执行子进程，返回 ``(returncode, stdout, stderr, timed_out)``。"""
	if (
		isinstance(max_output_bytes, bool)
		or not isinstance(max_output_bytes, int)
		or max_output_bytes < 1
	):
		raise ValueError("max_output_bytes 必须是正整数")
	if os.name == "nt":
		creation_kwargs: dict[str, Any] = {
			"creationflags": getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
		}
	else:
		creation_kwargs = {"start_new_session": True}
	process = subprocess.Popen(
		command,
		cwd=cwd,
		env=env,
		stdin=subprocess.DEVNULL,
		stdout=subprocess.PIPE,
		stderr=subprocess.PIPE,
		**creation_kwargs,
	)
	assert process.stdout is not None
	assert process.stderr is not None
	stdout_capture = bytearray()
	stderr_capture = bytearray()
	reader_threads = [
		threading.Thread(
			target=_read_bounded_stream,
			args=(process.stdout, stdout_capture, max_output_bytes),
			daemon=True,
		),
		threading.Thread(
			target=_read_bounded_stream,
			args=(process.stderr, stderr_capture, max_output_bytes),
			daemon=True,
		),
	]
	started_threads: list[threading.Thread] = []
	timed_out = False
	completed = False
	try:
		try:
			for thread in reader_threads:
				thread.start()
				started_threads.append(thread)
		except RuntimeError as error:
			raise OSError("could not start quality baseline I/O threads") from error
		process.wait(timeout=timeout)
		completed = True
	except subprocess.TimeoutExpired:
		timed_out = True
	finally:
		if not timed_out:
			for thread in started_threads:
				thread.join(timeout=_NORMAL_DRAIN_SECONDS)
		# 超时，或父进程已退出但后代仍持有输出管道时，一并清理整棵进程树，
		# 保证读取线程不会永久阻塞。
		if not completed or timed_out or any(thread.is_alive() for thread in started_threads):
			_terminate_process_tree(process)
		try:
			process.wait(timeout=_DRAIN_GRACE_SECONDS)
		except (OSError, subprocess.TimeoutExpired):
			pass
		for thread in started_threads:
			thread.join(timeout=_DRAIN_GRACE_SECONDS)
		for pipe in (process.stdout, process.stderr):
			try:
				if pipe is not None:
					pipe.close()
			except OSError:
				pass
	stdout = _decode_output(bytes(stdout_capture[-max_output_bytes:]))
	stderr = _decode_output(bytes(stderr_capture[-max_output_bytes:]))
	return process.returncode, stdout, stderr, timed_out


def _compat_run_subprocess(
	command: Sequence[str], *, cwd: Path, env: dict[str, str], timeout: float
) -> tuple[int | None, str, str, bool]:
	"""兼容测试注入的 ``subprocess.run``；真实执行走有界 Popen 路径。"""
	try:
		proc = subprocess.run(
			command,
			cwd=cwd,
			env=env,
			text=True,
			stdout=subprocess.PIPE,
			stderr=subprocess.PIPE,
			check=False,
			timeout=timeout,
		)
	except subprocess.TimeoutExpired as exc:
		stdout = exc.stdout if isinstance(exc.stdout, str) else ""
		stderr = exc.stderr if isinstance(exc.stderr, str) else ""
		return None, stdout, stderr, True
	return proc.returncode, proc.stdout or "", proc.stderr or "", False


def _is_injected_subprocess_run() -> bool:
	return subprocess.run is not _NATIVE_SUBPROCESS_RUN


def run_step(
	name: str,
	command: Sequence[str],
	*,
	timeout_seconds: int | None = None,
) -> StepResult:
	"""执行单个基线步骤；超时时回收进程树并返回结构化 ``timeout`` 结果。"""
	timeout = _resolve_timeout(timeout_seconds)
	resolved = _resolve_command(command)
	if not shutil.which(resolved[0]):
		return StepResult(
			name, tuple(command), "missing", None, "", f"{command[0]} is not installed and uv is unavailable"
		)
	env = os.environ.copy()
	env.setdefault("PYTHONUTF8", "1")
	if _is_injected_subprocess_run():
		returncode, stdout, stderr, timed_out = _compat_run_subprocess(
			resolved, cwd=ROOT, env=env, timeout=timeout
		)
	else:
		returncode, stdout, stderr, timed_out = _run_bounded(
			resolved, cwd=ROOT, env=env, timeout=timeout
		)
	if timed_out:
		reason = f"command exceeded {timeout}s timeout; process tree terminated"
		combined_stderr = f"{stderr.rstrip()}\n{reason}".strip() if stderr.strip() else reason
		return StepResult(name, tuple(resolved), "timeout", None, stdout, combined_stderr)
	return StepResult(
		name, tuple(resolved), "ok" if returncode == 0 else "failed", returncode, stdout, stderr
	)


def run_baseline(
	steps: Sequence[tuple[str, tuple[str, ...]]] = DEFAULT_STEPS,
	*,
	timeout_seconds: int | None = None,
	deadline_seconds: int | None = None,
) -> list[StepResult]:
	"""顺序执行基线步骤；总预算优先，剩余预算会裁剪后续步骤的超时。"""
	step_timeout, total_deadline = _resolve_limits(timeout_seconds, deadline_seconds)
	started = time.monotonic()
	results: list[StepResult] = []
	for name, command in steps:
		remaining = total_deadline - (time.monotonic() - started)
		if remaining < 1:
			results.append(
				StepResult(
					name,
					tuple(command),
					"deadline_exceeded",
					None,
					"",
					f"quality baseline deadline of {total_deadline}s exhausted before step {name} (less than 1s remaining)",
				)
			)
			continue
		results.append(run_step(name, command, timeout_seconds=min(step_timeout, max(1, int(remaining)))))
	return results


def main(argv: Sequence[str] | None = None) -> int:
	parser = argparse.ArgumentParser(description="Run the boss-agent-cli P0 quality baseline")
	parser.add_argument("--json", action="store_true", help="emit machine-readable JSON")
	parser.add_argument("--skip-mypy", action="store_true", help="skip the mypy step for fast local iteration")
	parser.add_argument(
		"--timeout",
		type=int,
		default=None,
		help=f"per-step timeout in seconds (1-{MAX_TIMEOUT_SECONDS}; default {DEFAULT_TIMEOUT_SECONDS})",
	)
	parser.add_argument(
		"--deadline",
		type=int,
		default=None,
		help=f"total baseline timeout in seconds (1-{MAX_DEADLINE_SECONDS}; default {DEFAULT_DEADLINE_SECONDS})",
	)
	args = parser.parse_args(argv)
	try:
		timeout_seconds, deadline_seconds = _resolve_limits(args.timeout, args.deadline)
	except ValueError as exc:
		parser.error(str(exc))

	steps = tuple(step for step in DEFAULT_STEPS if not (args.skip_mypy and step[0] == "mypy"))
	results = run_baseline(steps, timeout_seconds=timeout_seconds, deadline_seconds=deadline_seconds)
	failed = [item for item in results if item.status != "ok"]

	if args.json:
		print(
			json.dumps(
				{"ok": not failed, "results": [item.as_dict() for item in results]}, ensure_ascii=False, indent=2
			)
		)
	else:
		for item in results:
			print(f"[{item.status}] {item.name}: {' '.join(item.command)}")
			if item.stdout.strip():
				print(item.stdout.rstrip())
			if item.stderr.strip():
				print(item.stderr.rstrip(), file=sys.stderr)
	return 0 if not failed else 1


if __name__ == "__main__":
	raise SystemExit(main())
