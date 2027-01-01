"""Portable package builder tests."""

from __future__ import annotations

import importlib.util
import base64
import csv
import hashlib
import io
import os
import shutil
import subprocess
import sys
import time
import zipfile
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import MagicMock

import pytest


ROOT = Path(__file__).resolve().parents[1]


def _load_package_module() -> ModuleType:
	spec = importlib.util.spec_from_file_location(
		"package_portable",
		ROOT / "scripts" / "package_portable.py",
	)
	assert spec is not None
	assert spec.loader is not None
	module = importlib.util.module_from_spec(spec)
	sys.modules["package_portable"] = module
	spec.loader.exec_module(module)
	return module


def test_parse_project_version_reads_pyproject() -> None:
	module = _load_package_module()

	version = module.parse_project_version(ROOT / "pyproject.toml")

	assert version
	assert version.count(".") >= 1


def test_parse_project_version_wraps_deeply_nested_toml(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
	module = _load_package_module()
	pyproject = _portable_project(tmp_path) / "pyproject.toml"

	def raise_recursion(*args, **kwargs):
		raise RecursionError("maximum recursion depth exceeded")

	monkeypatch.setattr(module.tomllib, "load", raise_recursion)
	with pytest.raises(module.PortableBuildError, match="无法读取"):
		module.parse_project_version(pyproject)


def _portable_project(tmp_path: Path, version: str = "1.13.1") -> Path:
	project_root = tmp_path / "project"
	project_root.mkdir()
	(project_root / "pyproject.toml").write_text(f'[project]\nversion = "{version}"\n', encoding="utf-8")
	return project_root


def _wheel(tmp_path: Path, version: str = "1.13.1") -> Path:
	wheel = tmp_path / f"boss_agent_cli-{version}-py3-none-any.whl"
	dist_info = f"boss_agent_cli-{version}.dist-info"
	files = {
		"boss_agent_cli/__init__.py": b"",
		f"{dist_info}/METADATA": f"Metadata-Version: 2.3\nName: boss-agent-cli\nVersion: {version}\n\n".encode(),
		f"{dist_info}/WHEEL": b"Wheel-Version: 1.0\nGenerator: test fixture\nRoot-Is-Purelib: true\nTag: py3-none-any\n",
	}
	rows = [
		(
			name,
			"sha256=" + base64.urlsafe_b64encode(hashlib.sha256(payload).digest()).decode().rstrip("="),
			str(len(payload)),
		)
		for name, payload in files.items()
	]
	rows.append((f"{dist_info}/RECORD", "", ""))
	output = io.StringIO(newline="")
	csv.writer(output, lineterminator="\n").writerows(rows)
	files[f"{dist_info}/RECORD"] = output.getvalue().encode()
	with zipfile.ZipFile(wheel, "w") as archive:
		for name, payload in files.items():
			archive.writestr(name, payload)
	return wheel


def _popen_for_script(module: ModuleType, script: str):
	real_popen = subprocess.Popen

	def popen(command, **kwargs):
		assert command == ["uv", "build", "--wheel"]
		return real_popen([sys.executable, "-c", script], **kwargs)

	return popen


def test_create_portable_bundle_includes_installer_docs_and_wheel(tmp_path: Path) -> None:
	module = _load_package_module()
	project_root = tmp_path / "project"
	project_root.mkdir()
	(project_root / "pyproject.toml").write_text('[project]\nversion = "1.13.1"\n', encoding="utf-8")
	wheel = _wheel(tmp_path)

	result = module.create_portable_bundle(
		module.PortableConfig(
			project_root=project_root,
			output_root=tmp_path / "portable",
			platform="macos-arm64",
			wheel_path=wheel,
		)
	)

	assert result.bundle_dir.exists()
	assert result.archive_path.exists()
	assert (result.bundle_dir / "install.sh").exists()
	assert (result.bundle_dir / "bin" / "boss").exists()
	assert (result.bundle_dir / "bin" / "boss-doctor").exists()
	assert (result.bundle_dir / "README-PORTABLE.md").exists()
	assert (result.bundle_dir / "examples" / "opencode.json").exists()
	assert (result.bundle_dir / "examples" / "zhipin-recruiter.sh").exists()
	assert not (result.bundle_dir / "examples" / "zhilian-recruiter.sh").exists()
	assert "zhilian" not in (result.bundle_dir / "README-PORTABLE.md").read_text(encoding="utf-8")
	assert (result.bundle_dir / "wheels" / wheel.name).exists()
	# 内核安装必须走运行 boss 的解释器：`uv tool run patchright` 会独立解析版本，
	# 与 wheel 内修订版可能不一致，且在 PATH 上找不到时同样失败（Issue #1060）。
	install = (result.bundle_dir / "install.sh").read_text(encoding="utf-8")
	assert 'uv tool install --force "${WHEEL}[mcp]"' in install
	assert "BOSS_AGENT_INSTALL_BROWSER" in install
	assert "patchright install chromium" in install
	assert '"$BOSS_PYTHON" -m patchright install chromium' in install
	assert "uv tool run patchright install" not in install
	readme = (result.bundle_dir / "README-PORTABLE.md").read_text(encoding="utf-8")
	assert "`boss-mcp` entry point" in readme
	assert "`[mcp]` extra" in readme
	assert "MCP dependencies are available" in readme
	opencode = (result.bundle_dir / "examples" / "opencode.json").read_text(encoding="utf-8")
	assert '"boss-mcp"' in opencode
	assert '"--data-dir"' in opencode

	with zipfile.ZipFile(result.archive_path) as archive:
		names = set(archive.namelist())
	assert any(name.endswith("/install.sh") for name in names)
	assert any(name.endswith(f"/wheels/{wheel.name}") for name in names)
	assert any(name.endswith("/examples/local-model.sh") for name in names)
	assert any(name.endswith("/examples/opencode.json") for name in names)


@pytest.mark.parametrize(
	"kind",
	["not-zip", "missing-metadata", "wrong-metadata", "unsafe-path", "duplicate-member"],
)
def test_validated_wheel_rejects_malformed_archives(tmp_path: Path, kind: str) -> None:
	module = _load_package_module()
	wheel = tmp_path / "boss_agent_cli-1.13.1-py3-none-any.whl"
	if kind == "not-zip":
		wheel.write_bytes(b"fake-wheel")
	else:
		with zipfile.ZipFile(wheel, "w") as archive:
			archive.writestr("boss_agent_cli/__init__.py", b"")
			archive.writestr("boss_agent_cli-1.13.1.dist-info/WHEEL", b"Wheel-Version: 1.0\nGenerator: test fixture\nRoot-Is-Purelib: true\nTag: py3-none-any\n")
			if kind == "unsafe-path":
				archive.writestr("../outside.py", b"unsafe")
			if kind == "duplicate-member":
				with pytest.warns(UserWarning, match="Duplicate name"):
					archive.writestr("boss_agent_cli/__init__.py", b"second")
			if kind != "missing-metadata":
				version = "9.9.9" if kind == "wrong-metadata" else "1.13.1"
				archive.writestr(
					"boss_agent_cli-1.13.1.dist-info/METADATA",
					f"Metadata-Version: 2.3\nName: boss-agent-cli\nVersion: {version}\n\n",
				)
	with pytest.raises(module.PortableBuildError):
		module._validated_wheel(wheel, "1.13.1")


def test_validated_wheel_rejects_corrupt_member_crc(tmp_path: Path) -> None:
	module = _load_package_module()
	wheel = _wheel(tmp_path)
	with zipfile.ZipFile(wheel) as archive:
		member = archive.getinfo("boss_agent_cli/__init__.py")
		data_offset = member.header_offset + 30 + len(member.filename.encode()) + len(member.extra)
	with wheel.open("r+b") as stream:
		stream.seek(data_offset)
		stream.write(b"x")
	with pytest.raises(module.PortableBuildError, match="校验失败"):
		module._validated_wheel(wheel, "1.13.1")


def test_invalid_wheel_preserves_existing_bundle_and_archive(tmp_path: Path) -> None:
	module = _load_package_module()
	project_root = _portable_project(tmp_path)
	output_root = tmp_path / "portable"
	first = module.create_portable_bundle(
		module.PortableConfig(project_root, output_root, "macos-arm64", wheel_path=_wheel(tmp_path))
	)
	archive_before = first.archive_path.read_bytes()
	installer_before = (first.bundle_dir / "install.sh").read_bytes()
	malformed = tmp_path / "boss_agent_cli-1.13.1-py3-none-any.whl"
	malformed.write_bytes(b"not a wheel")
	with pytest.raises(module.PortableBuildError, match="ZIP"):
		module.create_portable_bundle(
			module.PortableConfig(project_root, output_root, "macos-arm64", wheel_path=malformed)
		)
	assert first.archive_path.read_bytes() == archive_before
	assert (first.bundle_dir / "install.sh").read_bytes() == installer_before


def test_build_wheel_timeout_raises_structured_error(monkeypatch, tmp_path: Path) -> None:
	module = _load_package_module()
	project_root = _portable_project(tmp_path)
	monkeypatch.setattr(module.subprocess, "Popen", _popen_for_script(module, "import time; time.sleep(30)"))

	with pytest.raises(module.PortableBuildError, match=r"uv build --wheel 超时（0\.1 秒）"):
		module._build_wheel(project_root, "1.13.1", timeout=0.1)


def test_build_wheel_timeout_terminates_descendant_holding_pipes(monkeypatch, tmp_path: Path) -> None:
	module = _load_package_module()
	project_root = _portable_project(tmp_path)
	real_popen = subprocess.Popen
	script = (
		"import subprocess, sys, time;"
		"subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)']);"
		"sys.stderr.write('building wheel\\n'); sys.stderr.flush();"
		"time.sleep(30)"
	)
	monkeypatch.setattr(
		module.subprocess,
		"Popen",
		lambda command, **kwargs: real_popen([sys.executable, "-c", script], **kwargs),
	)
	started = time.monotonic()

	with pytest.raises(module.PortableBuildError, match="超时"):
		module._build_wheel(project_root, "1.13.1", timeout=0.1)

	elapsed = time.monotonic() - started
	assert elapsed < 4.0


def test_build_wheel_failure_reports_bounded_redacted_diagnostic(monkeypatch, tmp_path: Path) -> None:
	module = _load_package_module()
	project_root = _portable_project(tmp_path)
	lines = [f"line-{index:02d}" for index in range(30)]
	lines.append("Using credentials from https://maintainer:" + "A" * 40 + "@pypi.example/simple")
	payload = ("\n".join(lines)).encode("utf-8")
	script = f"import sys; sys.stderr.buffer.write({payload!r}); sys.stderr.flush(); raise SystemExit(2)"
	monkeypatch.setattr(module.subprocess, "Popen", _popen_for_script(module, script))

	with pytest.raises(module.PortableBuildError) as raised:
		module._build_wheel(project_root, "1.13.1", timeout=5)

	message = str(raised.value)
	assert message.startswith("uv build --wheel 失败，退出码 2：")
	assert "line-29" in message
	assert "line-00" not in message
	assert "https://maintainer:[REDACTED]@pypi.example/simple" in message
	assert "A" * 10 not in message
	detail_lines = message.split("\n")
	assert len(detail_lines) <= module._DIAGNOSTIC_TAIL_LINES + 2
	assert "（仅显示末尾 12 / 31 行）" in message
	assert all(len(line) <= module._DIAGNOSTIC_LINE_LIMIT for line in detail_lines[2:])


def test_build_wheel_output_is_tail_bounded(monkeypatch, tmp_path: Path) -> None:
	module = _load_package_module()
	project_root = _portable_project(tmp_path)
	script = (
		"import sys;"
		"sys.stderr.write('BEGIN\\n');"
		"sys.stderr.write('x' * 120 + '\\n-TAIL\\n');"
		"sys.stderr.flush();"
		"raise SystemExit(3)"
	)
	monkeypatch.setattr(module, "_OUTPUT_LIMIT_BYTES", 32)
	monkeypatch.setattr(module.subprocess, "Popen", _popen_for_script(module, script))

	with pytest.raises(module.PortableBuildError) as raised:
		module._build_wheel(project_root, "1.13.1", timeout=5)

	message = str(raised.value)
	assert "输出已截断" in message
	assert "-TAIL" in message
	assert "BEGIN" not in message


def test_portable_config_timeout_is_forwarded(monkeypatch, tmp_path: Path) -> None:
	module = _load_package_module()
	project_root = _portable_project(tmp_path)
	seen: dict[str, object] = {}

	def fake_build(project_root_arg, version, *, timeout=None):
		seen.update(project_root=project_root_arg, version=version, timeout=timeout)
		return _wheel(tmp_path)

	monkeypatch.setattr(module, "_build_wheel", fake_build)
	result = module.create_portable_bundle(
		module.PortableConfig(
			project_root=project_root,
			output_root=tmp_path / "portable",
			platform="macos-arm64",
			timeout=12.5,
		)
	)

	assert seen["timeout"] == 12.5
	assert result.wheel_path == _wheel(tmp_path)


def test_cli_timeout_is_validated_and_forwarded(monkeypatch, capsys) -> None:
	module = _load_package_module()
	seen: dict[str, object] = {}

	def fake_create(config):
		seen["config"] = config
		return module.PortableBuildResult(
			config.output_root, config.output_root / "a.zip", config.wheel_path or Path("x.whl")
		)

	monkeypatch.setattr(module, "create_portable_bundle", fake_create)
	assert module.main(["--timeout", "12.5"]) == 0
	assert seen["config"].timeout == 12.5

	with pytest.raises(SystemExit) as raised:
		module.main(["--timeout", "0"])
	assert raised.value.code == 2
	assert "timeout" in capsys.readouterr().err


def test_build_wheel_rejects_invalid_timeouts(monkeypatch, tmp_path: Path) -> None:
	module = _load_package_module()
	project_root = _portable_project(tmp_path)
	for value in (0, -1, float("nan"), float("inf"), True, module._MAX_BUILD_TIMEOUT_SECONDS + 1):
		with pytest.raises(module.PortableBuildError, match="timeout"):
			module._build_wheel(project_root, "1.13.1", timeout=value)

	monkeypatch.setenv("BOSS_PORTABLE_BUILD_TIMEOUT", "not-a-number")
	with pytest.raises(module.PortableBuildError, match="BOSS_PORTABLE_BUILD_TIMEOUT"):
		module._build_wheel(project_root, "1.13.1")


def test_portable_timeout_preserves_existing_bundle_and_archive(monkeypatch, tmp_path: Path) -> None:
	module = _load_package_module()
	project_root = _portable_project(tmp_path)
	output_root = tmp_path / "portable"
	first = module.create_portable_bundle(
		module.PortableConfig(
			project_root=project_root,
			output_root=output_root,
			platform="macos-arm64",
			wheel_path=_wheel(tmp_path),
		)
	)
	installer = (first.bundle_dir / "install.sh").read_text(encoding="utf-8")
	archive_bytes = first.archive_path.read_bytes()
	monkeypatch.setattr(module.subprocess, "Popen", _popen_for_script(module, "import time; time.sleep(30)"))

	with pytest.raises(module.PortableBuildError, match="超时"):
		module.create_portable_bundle(
			module.PortableConfig(
				project_root=project_root,
				output_root=output_root,
				platform="macos-arm64",
				timeout=0.1,
			)
		)

	assert (first.bundle_dir / "install.sh").read_text(encoding="utf-8") == installer
	assert first.archive_path.read_bytes() == archive_bytes
	assert not (output_root / ".boss-agent-cli-1.13.1.building").exists()


def test_windows_cleanup_calls_taskkill_and_kill(monkeypatch) -> None:
	module = _load_package_module()
	monkeypatch.setattr(module, "os", SimpleNamespace(name="nt"))
	kill_tree = MagicMock()
	monkeypatch.setattr(module.subprocess, "run", kill_tree)
	process = MagicMock()
	process.pid = 4321

	module._terminate_process_tree(process)

	assert kill_tree.call_args.args[0] == ["taskkill", "/PID", "4321", "/T", "/F"]
	assert kill_tree.call_args.kwargs["check"] is False
	assert kill_tree.call_args.kwargs["timeout"] == module._TASK_KILL_TIMEOUT_SECONDS
	process.kill.assert_called_once_with()


@pytest.mark.parametrize(
	"error",
	[OSError("taskkill missing"), subprocess.TimeoutExpired("taskkill", 10)],
)
def test_windows_cleanup_ignores_taskkill_failure(monkeypatch, error) -> None:
	module = _load_package_module()
	monkeypatch.setattr(module, "os", SimpleNamespace(name="nt"))
	monkeypatch.setattr(module.subprocess, "run", MagicMock(side_effect=error))
	process = MagicMock()
	process.pid = 8765

	module._terminate_process_tree(process)

	process.kill.assert_called_once_with()


@pytest.mark.parametrize(
	"line",
	[
		"https://maintainer:" + "A" * 100 + "@pypi.example/simple",
		"https://alice:p@ss@proxy.example/v1",
		"https://alice:p/ss@proxy.example/v1/a@b",
		"socks5://u:p@[2001:db8::1]:1080",
		"https://u:p@例え.テスト/path",
		"https://token@example.com/path",
		"index user:hunter2@pypi.example/simple?token=abc123&page=2",
		"UV_PUBLISH_TOKEN=pypi-abc123",
		"Authorization: Basic dXNlcnB3ZA==",
		"Authorization: Bearer abcdefgh12345678",
		"Cookie: session=session-secret; uid=42",
		"Set-Cookie: token=cookie-secret; Path=/",
		"登录token=abc123",
		"GITHUB_TOKEN=ghp_abcdefghijklmnop",
	],
)
def test_redact_diagnostic_covers_credentials(line: str) -> None:
	module = _load_package_module()
	redacted = module._redact_diagnostic(line)

	for secret in (
		"A" * 10,
		"p@ss",
		"p/ss",
		"hunter2",
		"abc123",
		"pypi-abc123",
		"dXNlcnB3ZA==",
		"abcdefgh12345678",
		"session-secret",
		"cookie-secret",
		"ghp_abcdefghijklmnop",
	):
		assert secret not in redacted
	assert "[REDACTED]" in redacted


@pytest.mark.parametrize(
	"line",
	[
		"http://host:8080/a@b",
		"the token appears in a sentence",
		"note: expected Bearer token",
		"tokenizer=bert-base-chinese",
		"created_at=2026-12-18T00:00:00Z",
	],
)
def test_redact_diagnostic_preserves_ordinary_text(line: str) -> None:
	module = _load_package_module()
	assert module._redact_diagnostic(line) == line


def test_build_wheel_success_returns_latest_matching_wheel(monkeypatch, tmp_path: Path) -> None:
	module = _load_package_module()
	project_root = _portable_project(tmp_path)
	dist = project_root / "dist"
	dist.mkdir()
	old = dist / "boss_agent_cli-1.13.1-old.whl"
	new = dist / "boss_agent_cli-1.13.1-new.whl"
	old.write_bytes(b"old")
	new.write_bytes(b"new")
	os.utime(old, (1, 1))
	os.utime(new, (2, 2))
	script = "import sys; sys.stderr.write('built\\n'); print('ok')"
	monkeypatch.setattr(module.subprocess, "Popen", _popen_for_script(module, script))

	assert module._build_wheel(project_root, "1.13.1", timeout=5) == new


def test_build_wheel_reports_missing_start_command(monkeypatch, tmp_path: Path) -> None:
	module = _load_package_module()
	project_root = _portable_project(tmp_path)
	monkeypatch.setattr(module.subprocess, "Popen", MagicMock(side_effect=FileNotFoundError("uv")))

	with pytest.raises(module.PortableBuildError, match="无法启动 uv build --wheel"):
		module._build_wheel(project_root, "1.13.1", timeout=1)


def test_build_wheel_thread_start_failure_cleans_process(monkeypatch, tmp_path: Path) -> None:
	module = _load_package_module()
	project_root = _portable_project(tmp_path)
	process = MagicMock()
	process.stdout = MagicMock()
	process.stderr = MagicMock()
	process.returncode = 1
	monkeypatch.setattr(module.subprocess, "Popen", MagicMock(return_value=process))
	kill_tree = MagicMock()
	monkeypatch.setattr(module, "_terminate_process_tree", kill_tree)
	_wait = MagicMock()
	monkeypatch.setattr(module, "_wait_for_exit", _wait)

	class FailingThread:
		def __init__(self, *args, **kwargs):
			self.started = False

		def start(self):
			raise RuntimeError("can't start new thread")

		def join(self, timeout=None):
			pass

		def is_alive(self):
			return False

	monkeypatch.setattr(module.threading, "Thread", FailingThread)

	with pytest.raises(module.PortableBuildError, match="输出读取线程"):
		module._run_build_command(project_root, 1)

	kill_tree.assert_called_once_with(process)


@pytest.mark.skipif(
	os.environ.get("BOSS_AGENT_RUN_PORTABLE_INSTALL_TEST") != "1",
	reason="set BOSS_AGENT_RUN_PORTABLE_INSTALL_TEST=1 to run the isolated install check",
)
def test_install_script_makes_boss_mcp_available(tmp_path: Path) -> None:
	"""Build and install the real wheel in an isolated uv tool environment."""
	module = _load_package_module()
	uv = shutil.which("uv")
	assert uv is not None

	version = module.parse_project_version(ROOT / "pyproject.toml")
	wheel_dir = tmp_path / "built-wheels"
	subprocess.run(
		[uv, "build", "--wheel", "--out-dir", str(wheel_dir)],
		cwd=ROOT,
		check=True,
		text=True,
		stdout=subprocess.PIPE,
		stderr=subprocess.PIPE,
		timeout=180,
	)
	wheel = next(wheel_dir.glob(f"boss_agent_cli-{version}-*.whl"))

	project_root = tmp_path / "project"
	project_root.mkdir()
	(project_root / "pyproject.toml").write_text(f'[project]\nversion = "{version}"\n', encoding="utf-8")
	result = module.create_portable_bundle(
		module.PortableConfig(
			project_root=project_root,
			output_root=tmp_path / "portable",
			platform="macos-arm64",
			wheel_path=wheel,
		)
	)

	tool_dir = tmp_path / "uv-tools"
	bin_dir = tmp_path / "uv-bin"
	env = os.environ.copy()
	env["UV_TOOL_DIR"] = str(tool_dir)
	env["UV_TOOL_BIN_DIR"] = str(bin_dir)
	env["PATH"] = f"{bin_dir}{os.pathsep}{env.get('PATH', '')}"
	subprocess.run(
		[str(result.bundle_dir / "install.sh")],
		cwd=tmp_path,
		env=env,
		check=True,
		text=True,
		stdout=subprocess.PIPE,
		stderr=subprocess.PIPE,
		timeout=600,
	)

	boss_mcp = subprocess.run(
		[str(bin_dir / "boss-mcp"), "--help"],
		env=env,
		check=False,
		text=True,
		stdout=subprocess.PIPE,
		stderr=subprocess.PIPE,
		timeout=30,
	)
	assert boss_mcp.returncode == 0, boss_mcp.stderr
	assert "boss-agent-cli MCP server" in boss_mcp.stdout
