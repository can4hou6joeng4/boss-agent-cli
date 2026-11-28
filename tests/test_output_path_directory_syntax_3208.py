"""`-o` 的目录语法与超长路径必须在副作用之前归为参数错误（Issue #3208）。

`Path("out/")` / `Path("out/.")` 会把「用户要求目录」归一化成普通文件名，
预检随后放行，写入阶段真的创建同名文件；`-o missing/..` 则会先建出空目录再
失败。超长文件名的 `lstat` 抛 ``ENAMETOOLONG``，原实现把它归成
``LOCAL_IO_ERROR``，恢复指引让用户去查磁盘与权限。
"""

from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import patch

import pytest

from boss_agent_cli.commands._output_path import validate_output_path_or_emit
from boss_agent_cli.services.output_path import OutputPathProblem, inspect_output_path

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="POSIX 目录 / 符号链接语义")


def test_directory_syntax_without_existing_directory_is_rejected(tmp_path, monkeypatch):
	monkeypatch.chdir(tmp_path)

	for raw in ("out/", "nested/out/", "out//", "out/.", "out2/.."):
		_, problem = inspect_output_path(raw)
		assert problem is OutputPathProblem.TRAILING_SEPARATOR, raw

	assert list(tmp_path.iterdir()) == []


def test_directory_syntax_on_existing_directory_keeps_is_directory(tmp_path, monkeypatch):
	monkeypatch.chdir(tmp_path)
	(tmp_path / "realdir").mkdir()

	for raw in ("realdir/", "realdir//", "realdir/.", str(tmp_path / "realdir") + "/"):
		_, problem = inspect_output_path(raw)
		assert problem is OutputPathProblem.IS_DIRECTORY, raw


def test_directory_syntax_on_existing_file_is_rejected(tmp_path, monkeypatch):
	monkeypatch.chdir(tmp_path)
	Path("existing.txt").write_text("keep", encoding="utf-8")

	_, problem = inspect_output_path("existing.txt/.")

	assert problem is OutputPathProblem.TRAILING_SEPARATOR
	assert Path("existing.txt").read_text(encoding="utf-8") == "keep"


def test_directory_syntax_follows_symlinks(tmp_path, monkeypatch):
	monkeypatch.chdir(tmp_path)
	(tmp_path / "linkdir-target").mkdir()
	(tmp_path / "linkfile-target").write_text("x", encoding="utf-8")
	try:
		Path("linkdir").symlink_to(tmp_path / "linkdir-target", target_is_directory=True)
		Path("linkfile").symlink_to(tmp_path / "linkfile-target")
		Path("dangling").symlink_to(tmp_path / "missing-target")
	except (OSError, NotImplementedError):
		pytest.skip("当前环境不支持创建符号链接")

	assert inspect_output_path("linkdir/")[1] is OutputPathProblem.IS_DIRECTORY
	assert inspect_output_path("linkfile/")[1] is OutputPathProblem.TRAILING_SEPARATOR
	assert inspect_output_path("dangling/")[1] is OutputPathProblem.TRAILING_SEPARATOR


def test_plain_file_paths_are_unaffected(tmp_path, monkeypatch):
	monkeypatch.chdir(tmp_path)
	Path("existing.txt").write_text("x", encoding="utf-8")

	assert inspect_output_path("report.md")[1] is None
	assert inspect_output_path("nested/report.md")[1] is None
	assert inspect_output_path("existing.txt")[1] is None
	assert inspect_output_path("absent.txt")[1] is None


def test_overlong_name_is_a_param_problem(tmp_path, monkeypatch):
	monkeypatch.chdir(tmp_path)

	_, problem = inspect_output_path("a" * 300)

	assert problem is OutputPathProblem.NAME_TOO_LONG


def _ctx():
	class _Ctx:
		def exit(self, code=0):
			raise SystemExit(code)

	return _Ctx()


@pytest.mark.parametrize(
	("raw", "marker"),
	[("out/", "目录分隔符"), ("a" * 300, "超出文件系统上限")],
)
def test_validate_emits_invalid_param_without_side_effects(raw, marker, tmp_path, monkeypatch):
	monkeypatch.chdir(tmp_path)
	payloads = []

	with patch("boss_agent_cli.display.handle_error_output", side_effect=lambda ctx, *a, **k: payloads.append(k)):
		result = validate_output_path_or_emit(_ctx(), "export", raw)

	assert result is None
	assert payloads[0]["code"] == "INVALID_PARAM"
	assert marker in payloads[0]["message"]
	assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize(
	("raw", "marker"),
	[("out/", "目录分隔符"), ("a" * 300, "超出文件系统上限")],
)
def test_wizard_export_maps_new_problems_to_invalid_param(raw, marker, tmp_path):
	from boss_agent_cli.wizard.actions import WorkflowActionError, _export_output_path

	class _Context:
		data_dir = tmp_path / "data"
		data_dir_config = None

	with pytest.raises(WorkflowActionError) as exc_info:
		_export_output_path(_Context(), {"output": raw}, "json")

	assert exc_info.value.code == "INVALID_PARAM"
	assert marker in str(exc_info.value)
