"""有界外部进程执行器的回归测试（DP-001）。"""

from __future__ import annotations

import subprocess
import sys
import time
from unittest.mock import Mock

import pytest

from boss_agent_cli.services import bounded_subprocess


def test_run_bounded_returns_output_within_limits(tmp_path) -> None:
	result = bounded_subprocess.run_bounded(
		[sys.executable, "-c", "import sys; sys.stdout.buffer.write(b'ok')"],
		timeout=5,
		stdout_limit_bytes=64,
		cwd=tmp_path,
	)

	assert result.returncode == 0
	assert result.stdout == b"ok"
	assert result.stderr == b""
	assert result.timed_out is False
	assert result.output_truncated is False


def test_run_bounded_limits_stdout_and_reports_truncation() -> None:
	result = bounded_subprocess.run_bounded(
		[sys.executable, "-c", "print('x' * 10000)"],
		timeout=5,
		stdout_limit_bytes=64,
	)

	assert result.output_truncated is True
	assert len(result.stdout) == 64


def test_run_bounded_times_out_and_terminates_process_tree() -> None:
	started = time.monotonic()
	result = bounded_subprocess.run_bounded(
		[sys.executable, "-c", "import time; time.sleep(30)"],
		timeout=0.2,
		stdout_limit_bytes=64,
	)
	elapsed = time.monotonic() - started

	assert result.timed_out is True
	assert elapsed < 5


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX 进程组与管道继承语义")
def test_run_bounded_does_not_hang_when_detached_descendant_holds_pipe() -> None:
	script = r"""
import subprocess, sys, time
subprocess.Popen(
    [sys.executable, "-c", "import time; time.sleep(30)"],
    start_new_session=True,
    stdout=sys.stdout,
    stderr=sys.stderr,
)
print("ready", flush=True)
time.sleep(30)
"""
	started = time.monotonic()
	result = bounded_subprocess.run_bounded(
		[sys.executable, "-c", script],
		timeout=0.5,
		stdout_limit_bytes=64,
	)
	elapsed = time.monotonic() - started

	assert result.timed_out is True
	assert elapsed < 3


def test_run_bounded_raises_structured_error_when_spawn_fails() -> None:
	with pytest.raises(bounded_subprocess.BoundedSubprocessError):
		bounded_subprocess.run_bounded(
			["/definitely/not/a/real/binary"],
			timeout=1,
			stdout_limit_bytes=64,
		)


def test_run_bounded_rejects_invalid_limits() -> None:
	with pytest.raises(ValueError):
		bounded_subprocess.run_bounded(["true"], timeout=0, stdout_limit_bytes=64)
	with pytest.raises(ValueError):
		bounded_subprocess.run_bounded(["true"], timeout=1, stdout_limit_bytes=-1)


def test_run_bounded_terminates_process_when_reader_thread_start_fails(monkeypatch) -> None:
	process = Mock()
	process.pid = 4321
	process.returncode = -9
	process.stdout.read.return_value = b""
	process.stderr = None
	monkeypatch.setattr(bounded_subprocess.subprocess, "Popen", Mock(return_value=process))
	terminate = Mock()
	monkeypatch.setattr(bounded_subprocess, "terminate_process_tree", terminate)
	monkeypatch.setattr(
		bounded_subprocess.threading.Thread,
		"start",
		Mock(side_effect=RuntimeError("synthetic thread start failure")),
	)

	with pytest.raises(bounded_subprocess.BoundedSubprocessError):
		bounded_subprocess.run_bounded(
			["runner"],
			timeout=1,
			stdout_limit_bytes=64,
		)

	terminate.assert_called_once_with(process)
	process.wait.assert_called()


def test_terminate_process_tree_uses_posix_process_group(monkeypatch) -> None:
	process = Mock()
	process.pid = 4321
	killpg = Mock()
	monkeypatch.setattr(bounded_subprocess.os, "name", "posix")
	monkeypatch.setattr(bounded_subprocess.os, "killpg", killpg)

	bounded_subprocess.terminate_process_tree(process)

	killpg.assert_called_once_with(4321, bounded_subprocess.signal.SIGKILL)


@pytest.mark.parametrize("error", [OSError("boom"), subprocess.TimeoutExpired("taskkill", 10)])
def test_terminate_process_tree_windows_falls_back_to_kill(monkeypatch, error) -> None:
	process = Mock()
	process.pid = 4321

	def fail_taskkill(*_args, **_kwargs):
		raise error

	monkeypatch.setattr(bounded_subprocess.os, "name", "nt")
	monkeypatch.setattr(bounded_subprocess.subprocess, "run", fail_taskkill)

	bounded_subprocess.terminate_process_tree(process)

	process.kill.assert_called_once_with()
