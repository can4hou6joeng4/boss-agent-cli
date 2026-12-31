"""Quality baseline script tests."""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import threading
from pathlib import Path
from types import ModuleType
from unittest.mock import MagicMock

import pytest


ROOT = Path(__file__).resolve().parents[1]


def _load_quality_module() -> ModuleType:
	spec = importlib.util.spec_from_file_location(
		"quality_baseline",
		ROOT / "scripts" / "quality_baseline.py",
	)
	assert spec is not None
	assert spec.loader is not None
	module = importlib.util.module_from_spec(spec)
	sys.modules["quality_baseline"] = module
	spec.loader.exec_module(module)
	return module


def test_run_step_sets_pythonutf8_for_subprocess(monkeypatch) -> None:
	"""Windows 中文系统下子进程测试默认使用 UTF-8。"""
	module = _load_quality_module()
	seen_env: dict[str, str] = {}

	def fake_which(name: str) -> str | None:
		return "/usr/bin/pytest" if name == "pytest" else None

	def fake_run(*args, **kwargs):
		seen_env.update(kwargs["env"])
		return MagicMock(returncode=0, stdout="", stderr="")

	monkeypatch.setattr(module.shutil, "which", fake_which)
	monkeypatch.setattr(module.subprocess, "run", fake_run)
	monkeypatch.delenv("PYTHONUTF8", raising=False)

	result = module.run_step("pytest", ("pytest", "-q"))

	assert result.status == "ok"
	assert seen_env["PYTHONUTF8"] == "1"


def test_run_step_passes_configured_timeout_to_subprocess(monkeypatch) -> None:
	module = _load_quality_module()
	seen: dict[str, object] = {}

	def fake_which(name: str) -> str | None:
		return "/usr/bin/pytest" if name == "pytest" else None

	def fake_run(*args, **kwargs):
		seen.update(kwargs)
		return MagicMock(returncode=0, stdout="", stderr="")

	monkeypatch.setattr(module.shutil, "which", fake_which)
	monkeypatch.setattr(module.subprocess, "run", fake_run)

	result = module.run_step("pytest", ("pytest", "-q"), timeout_seconds=17)

	assert result.status == "ok"
	assert seen["timeout"] == 17


def test_run_step_timeout_maps_to_structured_status(monkeypatch) -> None:
	module = _load_quality_module()

	def fake_which(name: str) -> str | None:
		return "/usr/bin/pytest" if name == "pytest" else None

	def fake_run(*args, **kwargs):
		raise subprocess.TimeoutExpired("pytest", kwargs["timeout"], output="partial", stderr="slow")

	monkeypatch.setattr(module.shutil, "which", fake_which)
	monkeypatch.setattr(module.subprocess, "run", fake_run)

	result = module.run_step("pytest", ("pytest", "-q"), timeout_seconds=9)

	assert result.status == "timeout"
	assert result.returncode is None
	assert result.stdout == "partial"
	assert "exceeded 9s timeout" in result.stderr
	assert "slow" in result.stderr


def test_run_baseline_uses_remaining_deadline_and_marks_skipped_steps(monkeypatch) -> None:
	module = _load_quality_module()
	calls: list[tuple[str, int | None]] = []
	ticks = iter([0.0, 0.0, 2.5, 10.5, 10.5])

	def fake_run_step(name, command, *, timeout_seconds=None, deadline=None):
		calls.append((name, timeout_seconds))
		return module.StepResult(name, tuple(command), "ok", 0, "", "")

	monkeypatch.setattr(module, "run_step", fake_run_step)
	monkeypatch.setattr(module.time, "monotonic", lambda: next(ticks, 10.5))

	results = module.run_baseline(
		[("one", ("one",)), ("two", ("two",)), ("three", ("three",))],
		timeout_seconds=20,
		deadline_seconds=10,
	)

	assert calls == [("one", 10), ("two", 7)]
	assert [item.status for item in results] == ["ok", "ok", "deadline_exceeded"]
	assert "deadline of 10s exhausted" in results[-1].stderr


def test_main_rejects_invalid_timeout(capsys) -> None:
	module = _load_quality_module()

	with pytest.raises(SystemExit) as raised:
		module.main(["--timeout", "0", "--json"])

	assert raised.value.code == 2
	assert "timeout" in capsys.readouterr().err.lower()


def test_main_json_reports_timeout_with_exit_one(monkeypatch, capsys) -> None:
	module = _load_quality_module()

	def fake_run_baseline(steps, *, timeout_seconds=None, deadline_seconds=None):
		return [module.StepResult("pytest", ("pytest", "-q"), "timeout", None, "", "exceeded")]

	monkeypatch.setattr(module, "run_baseline", fake_run_baseline)

	assert module.main(["--json", "--skip-mypy", "--timeout", "5", "--deadline", "30"]) == 1
	payload = json.loads(capsys.readouterr().out)
	assert payload["ok"] is False
	assert payload["results"][0]["status"] == "timeout"
	assert payload["results"][0]["returncode"] is None


def test_bounded_run_real_timeout_kills_process_tree(tmp_path) -> None:
	module = _load_quality_module()
	started = module.time.monotonic()

	result = module._run_bounded(
		[sys.executable, "-c", "import time; time.sleep(30)"],
		cwd=tmp_path,
		env=os.environ.copy(),
		timeout=0.2,
	)
	elapsed = module.time.monotonic() - started

	assert result[3] is True
	assert elapsed < 5


def test_bounded_run_reclaims_descendant_holding_pipe(tmp_path) -> None:
	module = _load_quality_module()
	if os.name == "nt":
		# Windows 的 taskkill /T 依赖父进程仍存活；父进程退出后孤立孙进程是已知限制。
		script = (
			"import subprocess, sys, time\n"
			"subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)'])\n"
			"print('parent-alive', flush=True)\n"
			"time.sleep(30)\n"
		)
		timeout = 0.5
	else:
		script = (
			"import os, sys, time\n"
			"child = os.fork()\n"
			"if child == 0:\n"
			"    time.sleep(30)\n"
			"    os._exit(0)\n"
			"print('parent-exit', flush=True)\n"
			"sys.exit(0)\n"
		)
		timeout = 10
	started = module.time.monotonic()

	result = module._run_bounded(
		[sys.executable, "-c", script],
		cwd=tmp_path,
		env=os.environ.copy(),
		timeout=timeout,
	)
	elapsed = module.time.monotonic() - started

	if os.name == "nt":
		assert result[1] == "parent-alive\n"
		assert result[3] is True
	else:
		assert result[0] == 0
		assert result[1] == "parent-exit\n"
		assert result[3] is False
	assert elapsed < 5

	if os.name != "nt":
		escaped_script = (
			"import os, sys, time\n"
			"child = os.fork()\n"
			"if child == 0:\n"
			"    os.setsid()\n"
			"    time.sleep(30)\n"
			"    os._exit(0)\n"
			"print('parent-exit', flush=True)\n"
			"sys.exit(0)\n"
		)
		escaped_started = module.time.monotonic()
		escaped_result = module._run_bounded(
			[sys.executable, "-c", escaped_script],
			cwd=tmp_path,
			env=os.environ.copy(),
			timeout=10,
		)
		escaped_elapsed = module.time.monotonic() - escaped_started

		assert escaped_result[0] == 0
		assert escaped_result[1] == "parent-exit\n"
		assert escaped_result[3] is False
		assert escaped_elapsed < 4


def test_bounded_run_honors_hard_deadline_during_cleanup(tmp_path) -> None:
	module = _load_quality_module()
	started = module.time.monotonic()

	result = module._run_bounded(
		[sys.executable, "-c", "import time; time.sleep(30)"],
		cwd=tmp_path,
		env=os.environ.copy(),
		timeout=10,
		deadline=started + 0.5,
	)
	elapsed = module.time.monotonic() - started

	assert result[0] is None
	assert result[3] is True
	assert elapsed < 2


def test_bounded_run_cleans_process_when_reader_thread_start_fails(tmp_path, monkeypatch) -> None:
	module = _load_quality_module()
	real_thread = threading.Thread
	calls = {"n": 0}

	class FailSecondThread(real_thread):
		def start(self) -> None:
			calls["n"] += 1
			if calls["n"] == 2:
				raise RuntimeError("simulated thread start failure")
			super().start()

	monkeypatch.setattr(module.threading, "Thread", FailSecondThread)

	with pytest.raises(OSError, match="I/O threads"):
		module._run_bounded(
			[sys.executable, "-c", "import time; time.sleep(30)"],
			cwd=tmp_path,
			env=os.environ.copy(),
			timeout=10,
		)


def test_bounded_run_caps_each_output_stream(tmp_path) -> None:
	module = _load_quality_module()
	limit = 128
	script = (
		"import sys\n"
		"sys.stdout.write('a' * 10000 + 'TAIL-OUT')\n"
		"sys.stderr.write('b' * 10000 + 'TAIL-ERR')\n"
	)

	returncode, stdout, stderr, timed_out = module._run_bounded(
		[sys.executable, "-c", script],
		cwd=tmp_path,
		env=os.environ.copy(),
		timeout=10,
		max_output_bytes=limit,
	)

	assert returncode == 0
	assert timed_out is False
	assert stdout.endswith("TAIL-OUT")
	assert stderr.endswith("TAIL-ERR")
	# 保留的是接近失败处的尾部，且读取端有界，不会把 20KB 输出全文带进结果。
	assert len(stdout) < 1000
	assert len(stderr) < 1000


def test_bounded_run_keeps_output_before_exit(tmp_path) -> None:
	module = _load_quality_module()
	script = (
		"import sys, time\n"
		"sys.stdout.write('started\\n')\n"
		"sys.stdout.flush()\n"
		"time.sleep(30)\n"
	)

	returncode, stdout, stderr, timed_out = module._run_bounded(
		[sys.executable, "-c", script],
		cwd=tmp_path,
		env=os.environ.copy(),
		timeout=1,
	)

	assert returncode is not None
	assert stdout == "started\n"
	assert stderr == ""
	assert timed_out is True


def test_bounded_run_default_limit_is_one_mib() -> None:
	module = _load_quality_module()

	assert module.MAX_OUTPUT_BYTES == 1024 * 1024


def test_windows_timeout_uses_taskkill_and_kill(monkeypatch) -> None:
	module = _load_quality_module()
	process = MagicMock()
	process.pid = 4242
	calls: list[tuple[list[str], dict[str, object]]] = []

	def fake_run(command, **kwargs):
		calls.append((command, kwargs))
		return MagicMock(returncode=0)

	monkeypatch.setattr(module.os, "name", "nt")
	monkeypatch.setattr(module.subprocess, "run", fake_run)

	module._terminate_process_tree(process)

	assert calls[0][0] == ["taskkill", "/PID", "4242", "/T", "/F"]
	assert calls[0][1]["timeout"] == 10
	process.kill.assert_called_once_with()


def test_env_timeout_is_validated_and_used(monkeypatch) -> None:
	module = _load_quality_module()
	monkeypatch.setenv(module._TIMEOUT_ENV, "33")
	monkeypatch.setenv(module._DEADLINE_ENV, "99")

	assert module._resolve_limits(None, None) == (33, 99)
	monkeypatch.setenv(module._TIMEOUT_ENV, "0")
	with pytest.raises(ValueError, match=module._TIMEOUT_ENV):
		module._resolve_limits(None, None)


def test_default_steps_cover_release_preflight_gates() -> None:
	"""默认基线必须覆盖 release preflight 的纯离线快速门禁且不污染工作树。"""
	module = _load_quality_module()
	steps = dict(module.DEFAULT_STEPS)

	assert steps["smoke-dry-run"] == ("python", "scripts/smoke_p0.py")
	assert steps["diff-check"] == ("python", "scripts/check_diff_whitespace.py", "--base", "origin/master")
	eval_command = steps["fixture-eval"]
	assert eval_command[:4] == ("python", "evals/run_eval.py", "--mode", "fixture")
	results_dir = Path(eval_command[eval_command.index("--results-dir") + 1])
	assert results_dir.is_absolute()
	assert module.ROOT not in results_dir.parents
	assert module._STEP_ENV["smoke-dry-run"] == {"BOSS_SMOKE_DRY_RUN": "1"}


def test_smoke_dry_run_step_forces_offline_dry_run(monkeypatch) -> None:
	"""冒烟步骤必须覆盖外部环境强制干跑，避免基线触达真实平台。"""
	module = _load_quality_module()
	seen_env: dict[str, str] = {}

	def fake_which(name: str) -> str | None:
		return "/usr/bin/python" if name == "python" else None

	def fake_run(*args, **kwargs):
		seen_env.update(kwargs["env"])
		return MagicMock(returncode=0, stdout="", stderr="")

	monkeypatch.setattr(module.shutil, "which", fake_which)
	monkeypatch.setattr(module.subprocess, "run", fake_run)
	monkeypatch.setenv("BOSS_SMOKE_DRY_RUN", "0")

	result = module.run_step("smoke-dry-run", ("python", "scripts/smoke_p0.py"))

	assert result.status == "ok"
	assert seen_env["BOSS_SMOKE_DRY_RUN"] == "1"


def test_resolve_command_keeps_git_out_of_uv(monkeypatch) -> None:
	"""git 不在 uv 管理的工具链里，不能包成 `uv run --locked git ...`。"""
	module = _load_quality_module()
	monkeypatch.setattr(
		module.shutil,
		"which",
		lambda name: "/usr/local/bin/uv" if name == "uv" else None,
	)

	assert module._resolve_command(("git", "diff", "--check")) == ("git", "diff", "--check")
	assert module._resolve_command(("pytest", "-q")) == (
		"/usr/local/bin/uv",
		"run",
		"--locked",
		"pytest",
		"-q",
	)
