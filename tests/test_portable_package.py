"""Portable package builder tests."""

from __future__ import annotations

import importlib.util
import os
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path
from types import ModuleType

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


def test_create_portable_bundle_includes_installer_docs_and_wheel(tmp_path: Path) -> None:
	module = _load_package_module()
	project_root = tmp_path / "project"
	project_root.mkdir()
	(project_root / "pyproject.toml").write_text('[project]\nversion = "1.13.1"\n', encoding="utf-8")
	wheel = tmp_path / "boss_agent_cli-1.13.1-py3-none-any.whl"
	wheel.write_bytes(b"fake-wheel")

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

	install = (result.bundle_dir / "install.sh").read_text(encoding="utf-8")
	assert 'uv tool install --force "${WHEEL}[mcp]"' in install
	assert "BOSS_AGENT_INSTALL_BROWSER" in install
	assert "patchright install chromium" in install
	# 内核安装必须走运行 boss 的解释器：`uv tool run patchright` 会独立解析版本，
	# 与 wheel 内修订版可能不一致，且在 PATH 上找不到时同样失败（Issue #1060）。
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
