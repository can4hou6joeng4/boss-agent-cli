"""控制台入口与 Python 调用共享身份，但仅 Windows 的隐式 argv 做 Click 展开。"""
import asyncio
import json
import os
from pathlib import Path
import subprocess
import sys
import sysconfig

import pytest

from boss_agent_cli.main import cli


def test_installed_console_implicit_argv(tmp_path):
	windows = os.name == "nt"
	launcher = Path(sysconfig.get_path("scripts")) / ("boss.exe" if windows else "boss")
	env = {**os.environ, "PYTHONUTF8": "1", "TEST_GROUP": "config",
		"TEST_INDIRECT": "$TEST_KEY", "TEST_KEY": "log_level"}
	(tmp_path / "log_level").touch()

	def invoke(*args):
		# 直接启动安装入口，不经 shell；变量和 glob 的字面量原样交给进程。
		result = subprocess.run(
			[str(launcher), "--data-dir", str(tmp_path / "data"), "--json", *args],
			cwd=tmp_path, env=env, capture_output=True, encoding="utf-8", timeout=30,
		)
		payload = json.loads(result.stdout)
		assert payload["schema_version"] == "2.0"
		assert result.returncode == (0 if payload["ok"] else 1)
		return payload

	payload = invoke("$TEST_GROUP", "get", "log_lev*")
	if windows:
		assert payload["ok"] and payload["command"] == "config.get"
		assert payload["data"]["key"] == "log_level"
	else:
		assert not payload["ok"] and payload["command"] == "boss"
		assert payload["error"]["code"] == "INVALID_PARAM"

	# 一遍展开后仍是字面量 $TEST_KEY；二次展开才会错误地读取 log_level。
	payload = invoke("config", "get", "$TEST_INDIRECT")
	assert not payload["ok"] and payload["command"] == "config.get"
	assert payload["error"]["code"] == "INVALID_PARAM"


@pytest.mark.parametrize("explicit", [False, True])
def test_unexpanded_invocation(tmp_path, monkeypatch, capsys, explicit):
	monkeypatch.setenv("TEST_KEY", "log_level")
	args = ["--data-dir", str(tmp_path), "--json", "config", "get", "$TEST_KEY"]
	monkeypatch.setattr(sys, "argv", ["boss", *args])
	with pytest.raises(SystemExit) as stopped:
		if explicit:
			cli.main(args=args)
		else:
			cli.main(windows_expand_args=False)
	assert stopped.value.code == 1
	payload = json.loads(capsys.readouterr().out)
	assert payload["command"] == "config.get" and payload["error"]["code"] == "INVALID_PARAM"


@pytest.mark.parametrize("asynchronous", [False, True], ids=["sync", "async"])
def test_machine_dispatch_preserves_literal_argv(tmp_path, monkeypatch, asynchronous):
	from boss_agent_cli import mcp_server

	launcher = Path(sysconfig.get_path("scripts")) / ("boss.exe" if os.name == "nt" else "boss")
	data_dir = tmp_path / "data"
	monkeypatch.setattr(mcp_server, "_BOSS_BIN", str(launcher))
	monkeypatch.setattr(mcp_server, "_BOSS_GLOBAL_ARGS", ["--data-dir", str(data_dir)])
	monkeypatch.chdir(tmp_path)
	monkeypatch.setenv("TEST_LITERAL_VALUE", "fixture-only")
	for name in ("fixture-one.txt", "fixture-two.txt"):
		(tmp_path / name).touch()
	for literal in ("$TEST_LITERAL_VALUE", "fixture-*.txt"):
		args = ("config", "set", "export_dir", literal)
		if asynchronous:
			payload = asyncio.run(mcp_server._run_boss_async(*args))
		else:
			payload = mcp_server._run_boss(*args)
		assert payload["ok"] and payload["command"] == "config.set", payload
		assert payload["data"]["value"] == literal
		assert json.loads((data_dir / "config.json").read_text(encoding="utf-8"))["export_dir"] == literal
