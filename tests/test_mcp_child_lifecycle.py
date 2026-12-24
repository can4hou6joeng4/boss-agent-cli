"""MCP 请求取消时，宿主仍须停止并回收自己启动的 CLI。"""

import asyncio
import signal
import subprocess
import sys
from types import SimpleNamespace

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
