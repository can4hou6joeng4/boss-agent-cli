"""MCP 请求取消时，宿主仍须停止并回收自己启动的 CLI。"""

import asyncio
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import anyio
import pytest

from boss_agent_cli import mcp_server


@pytest.mark.parametrize("phase", ["spawning", "running"])
def test_anyio_cancellation_keeps_child_cleanup_owned(monkeypatch, phase):
	async def exercise():
		stopped = asyncio.Event()
		signals = []
		interrupt_signal = mcp_server._cli_interrupt_signal()

		async def communicate():
			if phase == "running":
				scope.cancel()
			await stopped.wait()
			return b'{"data":{"run_id":"wrn_demo"}}', b""

		def send_signal(sig):
			signals.append(sig)
			process.returncode = -sig
			stopped.set()

		process = SimpleNamespace(returncode=None, communicate=communicate, send_signal=send_signal)

		async def fake_spawn(*args, **kwargs):
			if phase == "spawning":
				# 启动任务在宿主收到取消时尚未取得进程句柄。
				scope.cancel()
				ready = asyncio.Event()
				asyncio.get_running_loop().call_later(0.01, ready.set)
				await ready.wait()
			return process

		monkeypatch.setattr(mcp_server.asyncio, "create_subprocess_exec", fake_spawn)
		result = None
		with anyio.CancelScope() as scope:
			result = await mcp_server._run_boss_async("wizard", "--resume", "wrn_demo")

		assert signals == [interrupt_signal]
		assert process.returncode == -interrupt_signal
		assert result is not None
		assert result["error"]["code"] == "WORKFLOW_STOPPED"
		details = result["error"]["details"]
		assert details["replay_safe"] is False
		assert details["checkpoint_result"]["data"]["run_id"] == "wrn_demo"

	asyncio.run(exercise())


@pytest.mark.parametrize(
	("platform", "expected_signal", "expected_flags"),
	[
		("linux", signal.SIGINT, None),
		("darwin", signal.SIGINT, None),
		("win32", 0x1234, 0x200),
	],
)
def test_cli_interrupt_uses_platform_graceful_signal_and_group(monkeypatch, platform, expected_signal, expected_flags):
	monkeypatch.setattr(mcp_server.sys, "platform", platform)
	monkeypatch.setattr(mcp_server.signal, "CTRL_BREAK_EVENT", 0x1234, raising=False)
	monkeypatch.setattr(mcp_server.subprocess, "CREATE_NEW_PROCESS_GROUP", 0x200, raising=False)

	assert mcp_server._cli_interrupt_signal() == expected_signal
	assert mcp_server._cli_process_creation_flags() == expected_flags


def test_windows_cli_spawn_passes_process_group_flag(monkeypatch):
	monkeypatch.setattr(mcp_server.sys, "platform", "win32")
	monkeypatch.setattr(mcp_server.subprocess, "CREATE_NEW_PROCESS_GROUP", 0x200, raising=False)
	calls = []

	async def communicate():
		return b"{}", b""

	async def fake_spawn(*args, **kwargs):
		calls.append(kwargs)
		return SimpleNamespace(returncode=0, communicate=communicate)

	monkeypatch.setattr(mcp_server.asyncio, "create_subprocess_exec", fake_spawn)
	asyncio.run(mcp_server._run_boss_async("status"))

	assert len(calls) == 1
	assert calls[0]["creationflags"] == 0x200


def test_posix_cli_spawn_starts_new_session(monkeypatch):
	if os.name == "nt":
		pytest.skip("POSIX process sessions are platform-specific")
	calls = []

	async def communicate():
		return b"{}", b""

	async def fake_spawn(*args, **kwargs):
		calls.append(kwargs)
		return SimpleNamespace(returncode=0, communicate=communicate)

	monkeypatch.setattr(mcp_server.asyncio, "create_subprocess_exec", fake_spawn)
	asyncio.run(mcp_server._run_boss_async("status"))

	assert len(calls) == 1
	assert calls[0]["start_new_session"] is True


@pytest.mark.skipif(sys.platform != "win32", reason="Windows console control events are platform-specific")
def test_windows_control_break_reaches_cli_child():
	async def exercise():
		child_code = (
			"import signal, sys\n"
			"def interrupted(signum, frame):\n"
			"    print('INTERRUPTED', flush=True)\n"
			"    raise SystemExit(0)\n"
			"signal.signal(signal.SIGBREAK, interrupted)\n"
			"print('READY', flush=True)\n"
			"while True: time.sleep(1)\n"
		)
		child_code = "import time\n" + child_code
		process = await asyncio.create_subprocess_exec(
			sys.executable,
			"-c",
			child_code,
			stdout=asyncio.subprocess.PIPE,
			stderr=asyncio.subprocess.PIPE,
			creationflags=subprocess.CREATE_NEW_PROCESS_GROUP,
		)
		assert process.stdout is not None
		assert await asyncio.wait_for(process.stdout.readline(), timeout=5) == b"READY\r\n"
		process.send_signal(signal.CTRL_BREAK_EVENT)
		stdout, _ = await asyncio.wait_for(process.communicate(), timeout=5)
		assert b"INTERRUPTED" in stdout
		assert process.returncode == 0

	asyncio.run(exercise())


def test_estimation_failure_never_starts_cli(monkeypatch):
	def fail_estimation(args):
		raise OverflowError("模拟本地估算越界")

	async def unexpected_spawn(*args, **kwargs):
		pytest.fail("本地估算失败后不应启动子进程")

	monkeypatch.setattr(mcp_server, "_cli_timeout", fail_estimation)
	monkeypatch.setattr(mcp_server.asyncio, "create_subprocess_exec", unexpected_spawn)
	result = asyncio.run(mcp_server._run_boss_async("wizard", "--resume", "wrn_demo"))
	assert result["error"]["code"] == "INVALID_PARAM"
	assert result["error"]["details"]["outcome_unknown"] is False
	assert "未启动" in result["error"]["recovery_action"]


def _sync_child_env(directory: Path, code: str) -> list[str]:
	"""Return a Python argv that runs ``code`` with an isolated test directory."""
	return [sys.executable, "-c", code, str(directory)]


def _wait_for_file(path: Path, *, timeout: float = 10.0) -> None:
	deadline = time.monotonic() + timeout
	while time.monotonic() < deadline:
		if path.exists():
			return
		time.sleep(0.01)
	raise AssertionError(f"fixture marker not created: {path}")


def _wait_for_pid(path: Path, *, timeout: float = 10.0) -> int:
	deadline = time.monotonic() + timeout
	while time.monotonic() < deadline:
		try:
			raw = path.read_text(encoding="utf-8").strip()
			if raw:
				return int(raw)
		except (FileNotFoundError, OSError, ValueError):
			pass
		time.sleep(0.01)
	raise AssertionError(f"fixture pid not readable: {path}")


def _checkpoint_envelope(command: str = "wizard.resume") -> str:
	return json.dumps(
		{
			"ok": False,
			"schema_version": "2.0",
			"command": command,
			"data": None,
			"pagination": None,
			"error": {
				"code": "WORKFLOW_STOPPED",
				"message": "synthetic interrupt",
				"recoverable": True,
				"recovery_action": "boss wizard --resume synthetic",
				"details": {"run_id": "sync-checkpoint"},
			},
			"hints": None,
		}
	)


@pytest.mark.parametrize("may_write", [True, False])
def test_sync_timeout_preserves_checkpoint_after_large_output(tmp_path, monkeypatch, may_write):
	"""同步超时必须在宽限期排空管道，收集 SIGINT 后写出的 checkpoint。"""
	if os.name == "nt":
		return
	code = (
		"import json, pathlib, signal, sys, time\n"
		"directory = pathlib.Path(sys.argv[1])\n"
		"payload = " + repr(_checkpoint_envelope()) + "\n"
		"def interrupted(_sig, _frame):\n"
		"    print(payload, flush=True)\n"
		"    raise SystemExit(1)\n"
		"signal.signal(signal.SIGINT, interrupted)\n"
		"path = directory / 'ready'\n"
		"tmp = directory / 'ready.tmp'\n"
		"tmp.write_text('1', encoding='utf-8')\n"
		"tmp.replace(path)\n"
		"sys.stdout.write('x' * 100000)\n"
		"sys.stdout.flush()\n"
		"while True:\n"
		"    time.sleep(1)\n"
	)
	monkeypatch.setattr(mcp_server, "_BOSS_BIN", _sync_child_env(tmp_path, code)[0])
	monkeypatch.setattr(mcp_server, "_BOSS_GLOBAL_ARGS", [])
	monkeypatch.setattr(mcp_server, "_CHECKPOINT_GRACE_SECONDS", 2.0)
	monkeypatch.setattr(mcp_server, "_TERMINATE_GRACE_SECONDS", 0.5)
	monkeypatch.setattr(mcp_server, "_cli_timeout", lambda _args: 0.5)
	real_popen = subprocess.Popen
	argv = _sync_child_env(tmp_path, code)
	ready = tmp_path / "ready"

	def fake_popen(*args, **kwargs):
		process = real_popen(argv, **kwargs)
		_wait_for_file(ready)
		return process

	monkeypatch.setattr(mcp_server.subprocess, "Popen", fake_popen)
	started = time.monotonic()
	result = mcp_server._run_boss("wizard", "--resume", "synthetic", may_write=may_write)
	assert time.monotonic() - started < 10.0
	assert result["ok"] is False
	assert result["error"]["code"] == "WORKFLOW_TIMEOUT"
	assert result["error"]["details"]["checkpoint_result"]["error"]["details"]["run_id"] == "sync-checkpoint"


def test_sync_timeout_kills_descendant_holding_pipes(tmp_path, monkeypatch):
	"""后代继承 stdout/stderr 时，超时清理必须回收整个进程组并有界返回。"""
	if os.name == "nt":
		return
	code = (
		"import os, pathlib, sys, time\n"
		"directory = pathlib.Path(sys.argv[1])\n"
		"def write_pid(path):\n"
		"    tmp = path.with_suffix(path.suffix + '.tmp')\n"
		"    tmp.write_text(str(os.getpid()), encoding='utf-8')\n"
		"    tmp.replace(path)\n"
		"child = os.fork()\n"
		"if child == 0:\n"
		"    write_pid(directory / 'descendant.pid')\n"
		"    time.sleep(30)\n"
		"    os._exit(0)\n"
		"write_pid(directory / 'parent.pid')\n"
		"time.sleep(30)\n"
	)
	monkeypatch.setattr(mcp_server, "_BOSS_GLOBAL_ARGS", [])
	monkeypatch.setattr(mcp_server, "_CHECKPOINT_GRACE_SECONDS", 0.25)
	monkeypatch.setattr(mcp_server, "_TERMINATE_GRACE_SECONDS", 0.25)
	monkeypatch.setattr(mcp_server, "_cli_timeout", lambda _args: 0.5)
	real_popen = subprocess.Popen
	argv = _sync_child_env(tmp_path, code)

	def fake_popen(*args, **kwargs):
		process = real_popen(argv, **kwargs)
		_wait_for_file(tmp_path / "parent.pid")
		_wait_for_file(tmp_path / "descendant.pid")
		return process

	monkeypatch.setattr(mcp_server.subprocess, "Popen", fake_popen)
	started = time.monotonic()
	result = mcp_server._run_boss("wizard", "--resume", "synthetic")
	elapsed = time.monotonic() - started
	assert result["error"]["code"] == "WORKFLOW_TIMEOUT"
	assert elapsed < 8.0
	for name in ("parent.pid", "descendant.pid"):
		pid = _wait_for_pid(tmp_path / name)
		for _ in range(500):
			try:
				os.kill(pid, 0)
			except ProcessLookupError:
				break
			time.sleep(0.01)
		else:
			pytest.fail(f"process still alive after timeout cleanup: {pid}")


def test_sync_timeout_kills_orphan_descendant_holding_pipes(tmp_path, monkeypatch):
	"""父进程先退出、后代继续持有管道时，超时清理仍应回收整个进程组。"""
	if os.name == "nt":
		return
	code = (
		"import os, pathlib, sys, time\n"
		"directory = pathlib.Path(sys.argv[1])\n"
		"def write_pid(path):\n"
		"    tmp = path.with_suffix(path.suffix + '.tmp')\n"
		"    tmp.write_text(str(os.getpid()), encoding='utf-8')\n"
		"    tmp.replace(path)\n"
		"child = os.fork()\n"
		"if child == 0:\n"
		"    write_pid(directory / 'orphan-descendant.pid')\n"
		"    time.sleep(30)\n"
		"    os._exit(0)\n"
		"write_pid(directory / 'orphan-parent.pid')\n"
		"time.sleep(0.05)\n"
		"os._exit(0)\n"
	)
	monkeypatch.setattr(mcp_server, "_BOSS_GLOBAL_ARGS", [])
	monkeypatch.setattr(mcp_server, "_CHECKPOINT_GRACE_SECONDS", 0.2)
	monkeypatch.setattr(mcp_server, "_TERMINATE_GRACE_SECONDS", 0.2)
	monkeypatch.setattr(mcp_server, "_cli_timeout", lambda _args: 0.5)
	real_popen = subprocess.Popen
	argv = _sync_child_env(tmp_path, code)

	def fake_popen(*args, **kwargs):
		process = real_popen(argv, **kwargs)
		_wait_for_file(tmp_path / "orphan-descendant.pid")
		return process

	monkeypatch.setattr(mcp_server.subprocess, "Popen", fake_popen)
	started = time.monotonic()
	result = mcp_server._run_boss("wizard", "--resume", "synthetic")
	elapsed = time.monotonic() - started
	assert result["error"]["code"] == "WORKFLOW_TIMEOUT"
	assert elapsed < 8.0
	pid = _wait_for_pid(tmp_path / "orphan-descendant.pid")
	for _ in range(500):
		try:
			os.kill(pid, 0)
		except ProcessLookupError:
			break
		time.sleep(0.01)
	else:
		pytest.fail(f"orphan descendant still alive after timeout cleanup: {pid}")


def test_sync_graceful_interrupt_does_not_signal_reaped_pid(monkeypatch):
	"""SIGINT 宽限期正常收尾后，不再对已回收 PID 调用 tree kill。"""
	process = MagicMock()
	process.pid = 4321
	process.returncode = None
	timeout_exc = subprocess.TimeoutExpired(["boss"], 1.0, output=b"partial", stderr=b"")
	process.communicate.side_effect = [
		timeout_exc,
		(b"partial+checkpoint", b""),
	]
	monkeypatch.setattr(mcp_server, "_terminate_sync_process_tree", MagicMock())
	output = mcp_server._stop_sync_cli_process(process, timeout_exc)
	assert output == (b"partial+checkpoint", b"")
	process.send_signal.assert_called_once()
	mcp_server._terminate_sync_process_tree.assert_not_called()


def test_sync_terminate_fallback_still_cleans_descendant_group(monkeypatch):
	"""若 SIGINT 与 terminate 都未清空后代管道，才执行进程组回收。"""
	process = MagicMock()
	process.pid = 4321
	process.returncode = None
	process.poll.return_value = None
	process.communicate.side_effect = subprocess.TimeoutExpired(["boss"], 1.0)
	tree_kill = MagicMock()
	monkeypatch.setattr(mcp_server, "_terminate_sync_process_tree", tree_kill)
	mcp_server._stop_sync_cli_process(process, subprocess.TimeoutExpired(["boss"], 1.0))
	assert tree_kill.call_count == 1
	process.terminate.assert_called_once()


def test_async_timeout_kills_descendant_holding_pipes(tmp_path, monkeypatch):
	"""异步超时清理必须回收新会话中的后代进程。"""
	if os.name == "nt":
		pytest.skip("POSIX process-group semantics are platform-specific")
	script = tmp_path / "boss"
	script.write_text(
		"#!/usr/bin/env python3\n"
			"import os, pathlib, sys, time\n"
			"marker = pathlib.Path(sys.argv[2]) if len(sys.argv) > 2 else pathlib.Path('descendant.pid')\n"
			"pid = os.fork()\n"
			"if pid == 0:\n"
			"    marker.write_text(str(os.getpid()), encoding='utf-8')\n"
			"    time.sleep(30)\n"
			"    os._exit(0)\n"
			"while True:\n"
			"    time.sleep(1)\n",
		encoding="utf-8",
	)
	script.chmod(0o755)
	marker = tmp_path / "descendant.pid"
	monkeypatch.setattr(mcp_server, "_BOSS_BIN", str(script))
	monkeypatch.setattr(mcp_server, "_BOSS_GLOBAL_ARGS", [str(marker)])
	monkeypatch.setattr(mcp_server, "_cli_timeout", lambda _args: 5.0)
	monkeypatch.setattr(mcp_server, "_CHECKPOINT_GRACE_SECONDS", 0.1)
	monkeypatch.setattr(mcp_server, "_TERMINATE_GRACE_SECONDS", 0.1)

	async def exercise():
		task = asyncio.create_task(mcp_server._run_boss_async("status", may_write=False))
		for _ in range(500):
			if marker.exists():
				break
			await asyncio.sleep(0.01)
		assert marker.exists()
		task.cancel()
		return await task

	asyncio.run(exercise())
	pid = _wait_for_pid(marker)
	for _ in range(500):
		try:
			os.kill(pid, 0)
		except ProcessLookupError:
			break
		time.sleep(0.01)
	else:
		pytest.fail(f"async descendant still alive after timeout cleanup: {pid}")


@pytest.mark.skipif(os.name == "nt", reason="POSIX process-group semantics are platform-specific")
@pytest.mark.parametrize("returncode", [0, -getattr(signal, "SIGKILL", signal.SIGTERM)])
def test_async_tree_cleanup_skips_reused_pid_after_root_exit(monkeypatch, returncode):
	"""已退出的 root 不得把复用 PID 当作仍归属的进程组。"""
	process = MagicMock()
	process.pid = 4321
	process.returncode = returncode
	killpg = MagicMock(side_effect=ProcessLookupError)
	monkeypatch.setattr(mcp_server.os, "killpg", killpg)
	monkeypatch.setattr(mcp_server, "_is_windows_cli", lambda: False)

	mcp_server._terminate_async_process_tree(process)

	killpg.assert_called_once_with(4321, 0)
	process.kill.assert_not_called()


@pytest.mark.skipif(os.name == "nt", reason="POSIX process-group semantics are platform-specific")
def test_async_tree_cleanup_kills_live_group_after_root_exit(monkeypatch):
	"""根进程退出但专属进程组仍存在时，仍需回收持管道的后代。"""
	process = MagicMock()
	process.pid = 4321
	process.returncode = 0
	killpg = MagicMock()
	monkeypatch.setattr(mcp_server.os, "killpg", killpg)
	monkeypatch.setattr(mcp_server, "_is_windows_cli", lambda: False)

	mcp_server._terminate_async_process_tree(process)

	assert killpg.call_args_list == [
		((4321, 0),),
		((4321, signal.SIGKILL),),
	]
	process.kill.assert_not_called()


@pytest.mark.skipif(os.name != "nt", reason="Windows process-tree semantics are platform-specific")
def test_async_tree_cleanup_skips_taskkill_after_windows_root_exit(monkeypatch):
	process = MagicMock()
	process.pid = 4321
	process.returncode = 0
	taskkill = MagicMock()
	monkeypatch.setattr(mcp_server, "_is_windows_cli", lambda: True)
	monkeypatch.setattr(mcp_server.subprocess, "run", taskkill)

	mcp_server._terminate_async_process_tree(process)

	taskkill.assert_not_called()
	process.kill.assert_not_called()


@pytest.mark.parametrize("may_write", [True, False])
def test_sync_communicate_oserror_cleans_started_process(monkeypatch, may_write):
	"""Popen 成功后读取管道失败，不能误报为启动失败或遗留子进程。"""
	process = MagicMock()
	process.pid = 4321
	process.returncode = None
	process.poll.return_value = None
	process.communicate.side_effect = OSError("synthetic read failure")
	monkeypatch.setattr(mcp_server.subprocess, "Popen", lambda *args, **kwargs: process)
	cleanups = []
	monkeypatch.setattr(mcp_server, "_cleanup_sync_cli_process", lambda proc: cleanups.append(proc))
	result = mcp_server._run_boss("apply", "s", "j", may_write=may_write)
	assert cleanups == [process]
	assert result["ok"] is False
	assert result["error"]["code"] == "CLI_ERROR"
	assert result["error"]["details"]["outcome_unknown"] is may_write
	assert "无法启动" not in result["error"]["message"]


def test_sync_spawn_failure_points_at_install(monkeypatch):
	"""Popen 本身失败才是未启动；不得调用清理或把写操作标为结果未知。"""
	def fail(*args, **kwargs):
		raise FileNotFoundError(2, "No such file or directory", "boss")

	monkeypatch.setattr(mcp_server.subprocess, "Popen", fail)
	cleaned = []
	monkeypatch.setattr(mcp_server, "_cleanup_sync_cli_process", lambda proc: cleaned.append(proc))
	result = mcp_server._run_boss("apply", "s", "j")
	assert cleaned == []
	assert result["error"]["code"] == "CLI_ERROR"
	assert result["error"]["details"]["outcome_unknown"] is False
	assert "--boss-bin" in result["error"]["recovery_action"]


def test_windows_sync_timeout_uses_taskkill_and_skips_live_pipe_close(monkeypatch):
	"""Windows 超时清理使用 taskkill/kill，并跳过仍存活 reader thread 的管道 close。"""
	monkeypatch.setattr(mcp_server.subprocess, "CREATE_NEW_PROCESS_GROUP", 0x200, raising=False)
	monkeypatch.setattr(mcp_server, "_is_windows_cli", lambda: True)
	monkeypatch.setattr(mcp_server.signal, "CTRL_BREAK_EVENT", 0x1234, raising=False)

	class LiveThread:
		def is_alive(self):
			return True

	stdout = MagicMock()
	stdout.closed = False
	stdout_thread = LiveThread()
	stderr = MagicMock()
	stderr.closed = True
	process = MagicMock()
	process.pid = 4321
	process.returncode = None
	process.poll.return_value = None
	process.stdout = stdout
	process.stderr = stderr
	process.stdin = None
	process.stdout_thread = stdout_thread

	def timeout_communicate(*args, **kwargs):
		raise subprocess.TimeoutExpired(["boss"], 1.0)

	process.communicate.side_effect = timeout_communicate
	calls = []
	def fake_popen(cmd, **kwargs):
		calls.append((cmd, kwargs))
		return process

	def fake_run(cmd, **kwargs):
		calls.append((cmd, kwargs))
		return MagicMock(returncode=0)

	monkeypatch.setattr(mcp_server.subprocess, "Popen", fake_popen)
	monkeypatch.setattr(mcp_server, "_TERMINATE_GRACE_SECONDS", 0.01)
	monkeypatch.setattr(mcp_server, "_CHECKPOINT_GRACE_SECONDS", 0.01)
	real_run = mcp_server.subprocess.run
	real_terminate = mcp_server._terminate_sync_process_tree

	def fake_terminate(proc):
		mcp_server.subprocess.run = fake_run
		try:
			real_terminate(proc)
		finally:
			mcp_server.subprocess.run = real_run

	monkeypatch.setattr(mcp_server, "_terminate_sync_process_tree", fake_terminate)
	result = mcp_server._run_boss("wizard", "--resume", "synthetic")
	assert result["error"]["code"] == "WORKFLOW_TIMEOUT"
	popen_kwargs = calls[0][1]
	assert popen_kwargs["creationflags"] == 0x200
	taskkill = [call for call in calls if call[0] and call[0][0] == "taskkill"]
	assert taskkill and taskkill[0][0] == ["taskkill", "/PID", "4321", "/T", "/F"]
	assert taskkill[0][1]["timeout"] == 10
	process.kill.assert_called()
	stdout.close.assert_not_called()


def test_partial_and_communicate_output_mergers():
	incremental = mcp_server._merge_partial_output((b"partial", b"err"), (b"+checkpoint", b"err2"))
	assert incremental == (b"partial+checkpoint", b"errerr2")

	cumulative = mcp_server._merge_communicate_output((b"partial", b"err"), (b"partial+checkpoint", b"err2"))
	assert cumulative == (b"partial+checkpoint", b"err2")
	assert mcp_server._merge_communicate_output((b"partial+checkpoint", b""), (b"partial", b""))[0] == b"partial+checkpoint"
	assert mcp_server._merge_communicate_output((b"partial", b""), (b"+checkpoint", b""))[0] == b"partial+checkpoint"
	assert mcp_server._merge_communicate_output((b"", b""), (b"", b"")) == (b"", b"")
	first = mcp_server._merge_communicate_output((b"a", b""), (b"ab", b""))
	assert mcp_server._merge_communicate_output(first, (b"abc", b""))[0] == b"abc"


def test_pipe_has_live_thread_requires_strict_boolean_and_tolerates_bad_threads():
	process = MagicMock()
	process.stdout = object()
	process.stderr = object()
	process.stdin = object()
	process.stdout_thread = MagicMock()
	process.stdout_thread.is_alive.return_value = 1
	pipe = MagicMock()
	pipe._reader_thread = MagicMock()
	pipe._reader_thread.is_alive.return_value = 1

	assert mcp_server._pipe_has_live_thread(process, pipe) is False

	pipe._reader_thread.is_alive.return_value = True
	assert mcp_server._pipe_has_live_thread(process, pipe) is True

	class BrokenThread:
		def is_alive(self):
			raise RuntimeError("thread state unavailable")

	process.stdout_thread = BrokenThread()
	pipe._reader_thread.is_alive.return_value = 1
	assert mcp_server._pipe_has_live_thread(process, pipe) is False


def test_trailing_json_object_handles_log_prefix_pretty_json_and_brace_noise():
	envelope = json.loads(_checkpoint_envelope())
	pretty = json.dumps(envelope, ensure_ascii=False, indent=2)
	raw = ("diagnostic output\n{broken noise}\n" + pretty + "\n").encode()

	assert mcp_server._trailing_json_object(raw) == envelope

	noise = b"{" * 50000 + b"\n" + json.dumps(envelope).encode()
	assert mcp_server._trailing_json_object(noise) == envelope
	assert mcp_server._trailing_json_object(b'log "unterminated\n' + pretty.encode()) == envelope
	assert mcp_server._trailing_json_object(b"not json") is None
