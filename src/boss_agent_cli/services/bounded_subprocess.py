"""有界外部进程执行：时长、输出、进程树三维收口（DP-001）。"""

from __future__ import annotations

import os
import select
import signal
import subprocess
import threading
import time
from dataclasses import dataclass
from typing import Any, IO

# 终止进程树后等待排空线程 / 进程回收的宽限上限；管道已关闭时立即返回。
_DRAIN_GRACE_SECONDS = 5.0
# 管道可能仍被脱离进程组的后代持有：主线程不能因 ``BufferedReader.close()``
# 等待读线程持有的流锁而无限阻塞，关闭动作放在独立线程中并只等待有限宽限。
_PIPE_CLOSE_GRACE_SECONDS = 0.2
# POSIX 读线程用 select 轮询，超时后可在有限时间内被 stop_event 唤醒退出。
_READ_POLL_SECONDS = 0.05
# Windows taskkill /T /F 的独立时长上限，避免清理动作本身无限等待。
_TASKKILL_TIMEOUT_SECONDS = 10


class BoundedSubprocessError(Exception):
	"""有界子进程未能正常完成；不含任何子进程输出正文。"""


@dataclass(frozen=True)
class BoundedProcessResult:
	returncode: int
	stdout: bytes
	stderr: bytes
	timed_out: bool = False
	output_truncated: bool = False


def terminate_process_tree(process: subprocess.Popen[bytes]) -> None:
	"""终止整棵进程树，尽力回收继承了输出管道的后代。

	POSIX：子进程以 ``start_new_session`` 运行，进程组 ID 即其 PID，对进程组发
	``SIGKILL`` 可回收仍持有管道的后代。Windows：无法可靠枚举已退出父进程的后代，
	退回到 ``taskkill /PID <pid> /T /F`` 尽力清理并记录已知残留限制：父进程先退出
	时 ``/T`` 可能漏掉已孤立的后代。
	"""
	if os.name == "nt":
		try:
			subprocess.run(
				["taskkill", "/PID", str(process.pid), "/T", "/F"],
				stdin=subprocess.DEVNULL,
				stdout=subprocess.DEVNULL,
				stderr=subprocess.DEVNULL,
				timeout=_TASKKILL_TIMEOUT_SECONDS,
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


def _close_pipe_bounded(pipe: IO[bytes] | None, grace: float = _PIPE_CLOSE_GRACE_SECONDS) -> None:
	"""有限等待管道关闭，避免后台读线程持有流锁导致主线程永久挂起。"""
	if pipe is None:
		return
	closer = threading.Thread(target=_close_pipe_quietly, args=(pipe,), daemon=True)
	try:
		closer.start()
	except RuntimeError:
		# 无法创建收尾线程时直接尝试一次；失败保持清理尽力而为。
		_close_pipe_quietly(pipe)
		return
	closer.join(timeout=grace)


def _close_pipe_quietly(pipe: IO[bytes]) -> None:
	try:
		pipe.close()
	except (OSError, ValueError):
		pass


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
					return os.read(fd, 4096)
				except BlockingIOError:
					continue
				except OSError:
					return b""
			return b""
	try:
		return stream.read(4096)
	except (OSError, ValueError):
		return b""


def run_bounded(
	command: list[str],
	*,
	timeout: float,
	stdout_limit_bytes: int,
	stderr_limit_bytes: int = 0,
	cwd: str | os.PathLike[str] | None = None,
) -> BoundedProcessResult:
	"""有界运行外部命令，返回原始字节 stdout/stderr（长度不超过各自上限）。

	- 时长：``timeout`` 到期后终止进程树，返回 ``timed_out=True``；
	- 输出：独立读线程排空管道，缓冲超过上限时只保留有界前缀并终止进程树；
	- 进程树：POSIX 用会话 / 进程组 SIGKILL，Windows 用 taskkill /T /F 尽力清理。
	"""
	if timeout <= 0:
		raise ValueError("timeout 必须大于 0")
	if stdout_limit_bytes < 0 or stderr_limit_bytes < 0:
		raise ValueError("输出上限不能为负数")

	popen_kwargs: dict[str, Any] = {
		"stdin": subprocess.DEVNULL,
		"stdout": subprocess.PIPE,
		"stderr": subprocess.PIPE if stderr_limit_bytes > 0 else subprocess.DEVNULL,
		"cwd": cwd,
	}
	if os.name == "nt":
		popen_kwargs["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
	else:
		popen_kwargs["start_new_session"] = True

	deadline = time.monotonic() + timeout
	try:
		process = subprocess.Popen(command, **popen_kwargs)
	except OSError as exc:
		raise BoundedSubprocessError(f"无法启动外部命令：{command[0]}") from exc

	stdout_chunks: list[bytes] = []
	stderr_chunks: list[bytes] = []
	exceeded = threading.Event()
	stop_event = threading.Event()
	lock = threading.Lock()

	def drain(stream: IO[bytes], chunks: list[bytes], limit: int) -> None:
		total = 0
		remaining = limit
		while True:
			chunk = _read_chunk(stream, stop_event)
			if not chunk:
				break
			if len(chunk) > remaining:
				with lock:
					if remaining > 0:
						chunks.append(chunk[:remaining])
					exceeded.set()
				stop_event.set()
				terminate_process_tree(process)
				break
			with lock:
				chunks.append(chunk)
			total += len(chunk)
			remaining = limit - total

	reader_threads: list[threading.Thread] = []
	if process.stdout is not None:
		reader_threads.append(
			threading.Thread(target=drain, args=(process.stdout, stdout_chunks, stdout_limit_bytes), daemon=True)
		)
	if process.stderr is not None:
		reader_threads.append(
			threading.Thread(target=drain, args=(process.stderr, stderr_chunks, stderr_limit_bytes), daemon=True)
		)

	started_threads: list[threading.Thread] = []
	timed_out = False
	thread_start_failed = False
	try:
		try:
			for thread in reader_threads:
				thread.start()
				started_threads.append(thread)
		except RuntimeError as exc:
			thread_start_failed = True
			raise BoundedSubprocessError("无法启动子进程输出读取线程") from exc

		remaining_wait = max(0.0, deadline - time.monotonic())
		try:
			process.wait(timeout=remaining_wait)
		except subprocess.TimeoutExpired:
			timed_out = True

		# 正常退出的父进程也可能留下继承输出管道的后代；在剩余预算内等待排空线程，
		# 到期仍未结束则清理整棵进程树，避免等待后代无限期存活。
		for thread in started_threads:
			thread.join(timeout=max(0.0, deadline - time.monotonic()))
		if any(thread.is_alive() for thread in started_threads):
			# 父进程已退出但后代占用管道直到期限，仍按超时收口，避免把可能不完整的
			# 输出当成正常结果。
			timed_out = True
	finally:
		readers_alive = any(thread.is_alive() for thread in started_threads)
		if timed_out or exceeded.is_set() or readers_alive or thread_start_failed:
			terminate_process_tree(process)
		stop_event.set()
		try:
			process.wait(timeout=_DRAIN_GRACE_SECONDS)
		except (OSError, subprocess.SubprocessError):
			pass
		for thread in started_threads:
			thread.join(timeout=_DRAIN_GRACE_SECONDS)
		for pipe in (process.stdout, process.stderr):
			_close_pipe_bounded(pipe)

	with lock:
		stdout = b"".join(stdout_chunks)
		stderr = b"".join(stderr_chunks)
		truncated = exceeded.is_set()
	returncode = process.returncode if isinstance(process.returncode, int) else -1
	return BoundedProcessResult(
		returncode=returncode,
		stdout=stdout,
		stderr=stderr,
		timed_out=timed_out,
		output_truncated=truncated,
	)
