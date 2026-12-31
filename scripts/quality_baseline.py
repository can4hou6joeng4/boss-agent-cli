#!/usr/bin/env python3
"""Run the local P0 quality baseline for boss-agent-cli.

The baseline is intentionally offline and deterministic: it checks linting,
the full offline test suite, type checking, the offline smoke dry-run, the
fixture MCP eval, and whitespace errors in the change under test (unstaged,
staged, and committed against ``origin/master`` when available) in one place so
agents, humans, and CI can verify a change before opening a PR.
"""

from __future__ import annotations

import argparse
import json
import os
import select
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import IO, Any, Sequence


ROOT = Path(__file__).resolve().parents[1]
# fixture eval 默认写入 evals/results/；基线改用系统临时目录，避免污染工作树。
EVAL_RESULTS_DIR = Path(tempfile.gettempdir()) / "boss-eval-results"
DEFAULT_STEPS: tuple[tuple[str, tuple[str, ...]], ...] = (
	("ruff", ("ruff", "check", "src/boss_agent_cli", "tests", "scripts", "mcp-server", "--output-format=concise")),
	("pytest", ("pytest", "-q")),
	("mypy", ("mypy", "src/boss_agent_cli")),
	("smoke-dry-run", ("python", "scripts/smoke_p0.py")),
	(
		"fixture-eval",
		(
			"python",
			"evals/run_eval.py",
			"--mode",
			"fixture",
			"--results-dir",
			str(EVAL_RESULTS_DIR),
		),
	),
	("diff-check", ("python", "scripts/check_diff_whitespace.py", "--base", "origin/master")),
)
# 步骤级环境变量：冒烟步骤强制干跑，保证离线且不访问真实平台。
_STEP_ENV: dict[str, dict[str, str]] = {
	"smoke-dry-run": {"BOSS_SMOKE_DRY_RUN": "1"},
}
# 全量离线测试在慢机器上约需 8 分钟；单步默认 20 分钟覆盖 pytest 峰值，
# 总预算 45 分钟覆盖全部步骤的最坏组合，同时避免无界挂起。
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
# 管道可能仍被脱离进程组的后代持有：主线程不能因 ``BufferedReader.close()``
# 等待读线程持有的流锁而无限阻塞，关闭动作放在独立线程中并只等待有限宽限。
_PIPE_CLOSE_GRACE_SECONDS = 0.2
# POSIX 读线程用 select 轮询，超时后可在有限时间内被 stop_event 唤醒退出。
_READ_POLL_SECONDS = 0.05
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
	# git 不在 uv 管理的工具链里，直接执行；其余命令统一经 `uv run --locked` 锁定环境。
	if command and command[0] == "git":
		return tuple(command)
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
	发送 SIGKILL 可回收同一进程组的后代；脱离进程组（例如调用 ``setsid``)的后代
	无法通过 ``killpg`` 回收，只能依赖可中断的读取线程和有限宽限关闭管道，避免
	调用方永久阻塞。Windows 无法可靠枚举已退出父进程的后代，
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


def _close_pipe_quietly(pipe: IO[bytes]) -> None:
	try:
		pipe.close()
	except (OSError, ValueError):
		pass


def _close_pipe_bounded(pipe: IO[bytes] | None, grace: float = _PIPE_CLOSE_GRACE_SECONDS) -> None:
	"""有限等待管道关闭，避免后台读线程持有流锁导致主线程永久挂起。"""
	if pipe is None:
		return
	closer = threading.Thread(target=_close_pipe_quietly, args=(pipe,), daemon=True)
	try:
		closer.start()
	except RuntimeError:
		_close_pipe_quietly(pipe)
		return
	closer.join(timeout=max(0.0, grace))


def _read_chunk(stream: IO[bytes], stop_event: threading.Event) -> bytes:
	"""读取一个输出块；POSIX 上使用可中断轮询，避免后代持管道时线程永久阻塞。"""
	if os.name == "posix":
		try:
			fd = stream.fileno()
		except (AttributeError, OSError, ValueError):
			fd = None
		if isinstance(fd, int) and fd >= 0:
			while not stop_event.is_set():
				try:
					ready, _, _ = select.select([fd], [], [], _READ_POLL_SECONDS)
				except (OSError, ValueError):
					return b""
				if not ready:
					continue
				try:
					return os.read(fd, 65536)
				except BlockingIOError:
					continue
				except OSError:
					return b""
			return b""
	try:
		return stream.read(65536)
	except (OSError, ValueError):
		return b""


def _read_bounded_stream(
	stream: IO[bytes], capture: bytearray, limit: int, stop_event: threading.Event
) -> None:
	"""持续排空流，只保留最多 limit 字节的尾部，避免异常输出耗尽内存。"""
	while True:
		chunk = _read_chunk(stream, stop_event)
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
	deadline: float | None = None,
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
	if deadline is None:
		hard_deadline = None
	else:
		hard_deadline = deadline

	def _wait_timeout() -> float:
		if hard_deadline is None:
			return timeout
		return max(0.0, min(timeout, hard_deadline - time.monotonic()))

	def _remaining_grace(*, default: float) -> float:
		if hard_deadline is None:
			return default
		remaining = hard_deadline - time.monotonic()
		if remaining <= 0:
			return 0.0
		return min(default, remaining)

	def _join_with_deadline(thread: threading.Thread) -> None:
		remaining = _remaining_grace(default=_DRAIN_GRACE_SECONDS)
		if remaining > 0:
			thread.join(timeout=remaining)

	try:
		process = subprocess.Popen(
			command,
			cwd=cwd,
			env=env,
			stdin=subprocess.DEVNULL,
			stdout=subprocess.PIPE,
			stderr=subprocess.PIPE,
			**creation_kwargs,
		)
	except OSError:
		raise
	assert process.stdout is not None
	assert process.stderr is not None
	stdout_capture = bytearray()
	stderr_capture = bytearray()
	stop_event = threading.Event()
	reader_threads = [
		threading.Thread(
			target=_read_bounded_stream,
			args=(process.stdout, stdout_capture, max_output_bytes, stop_event),
			daemon=True,
		),
		threading.Thread(
			target=_read_bounded_stream,
			args=(process.stderr, stderr_capture, max_output_bytes, stop_event),
			daemon=True,
		),
	]
	started_threads: list[threading.Thread] = []
	timed_out = False
	thread_start_failed = False
	try:
		try:
			for thread in reader_threads:
				thread.start()
				started_threads.append(thread)
		except RuntimeError as error:
			thread_start_failed = True
			thread_error: OSError | None = OSError("could not start quality baseline I/O threads")
			thread_error.__cause__ = error
		else:
			thread_error = None
		if not thread_start_failed:
			wait_timeout = _wait_timeout()
			if wait_timeout <= 0:
				raise subprocess.TimeoutExpired(command, timeout)
			else:
				try:
					process.wait(timeout=wait_timeout)
				except subprocess.TimeoutExpired:
					raise subprocess.TimeoutExpired(command, timeout) from None
	except subprocess.TimeoutExpired:
		timed_out = True
	finally:
		if not timed_out:
			for thread in started_threads:
				remaining = _remaining_grace(default=_NORMAL_DRAIN_SECONDS)
				if remaining > 0:
					thread.join(timeout=remaining)
		# 超时，或父进程已退出但后代仍持有输出管道时，一并清理整棵进程树，
		# 保证读取线程不会永久阻塞。
		if timed_out or thread_start_failed or any(thread.is_alive() for thread in started_threads):
			_terminate_process_tree(process)
		stop_event.set()
		try:
			process.wait(timeout=_remaining_grace(default=_DRAIN_GRACE_SECONDS))
		except (OSError, subprocess.TimeoutExpired):
			pass
		for thread in started_threads:
			_join_with_deadline(thread)
		for pipe in (process.stdout, process.stderr):
			_close_pipe_bounded(pipe, grace=_remaining_grace(default=_PIPE_CLOSE_GRACE_SECONDS))
		if thread_start_failed and thread_error is not None:
			raise thread_error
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
	deadline: float | None = None,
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
	env.update(_STEP_ENV.get(name, {}))
	if _is_injected_subprocess_run():
		returncode, stdout, stderr, timed_out = _compat_run_subprocess(
			resolved, cwd=ROOT, env=env, timeout=timeout
		)
	else:
		returncode, stdout, stderr, timed_out = _run_bounded(
			resolved, cwd=ROOT, env=env, timeout=timeout, deadline=deadline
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
	hard_deadline = started + total_deadline
	results: list[StepResult] = []
	for name, command in steps:
		now = time.monotonic()
		remaining = total_deadline - (now - started)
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
		step_deadline = min(hard_deadline, now + step_timeout)
		results.append(
			run_step(
				name,
				command,
				timeout_seconds=min(step_timeout, max(1, int(remaining))),
				deadline=step_deadline,
			)
		)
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
