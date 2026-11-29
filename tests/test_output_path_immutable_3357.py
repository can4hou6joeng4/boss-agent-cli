"""Issue #3357：macOS 不可变输出文件必须在平台请求前被预检拒绝。"""

from __future__ import annotations

import os
import stat
import sys
from pathlib import Path

import pytest

from boss_agent_cli.commands._output_path import _PROBLEM_CONTRACTS, validate_output_path_or_emit
from boss_agent_cli.services import output_path
from boss_agent_cli.services.output_path import OutputPathProblem, inspect_output_path

_IMMUTABLE = getattr(stat, "UF_IMMUTABLE", 0x2)


@pytest.mark.skipif(sys.platform != "darwin", reason="UF_IMMUTABLE 是 macOS 文件旗标")
def test_locked_existing_file_is_rejected_before_platform_calls(tmp_path: Path) -> None:
	target = tmp_path / "locked.md"
	target.write_text("old", encoding="utf-8")
	os.chflags(target, _IMMUTABLE)  # type: ignore[attr-defined]
	try:
		assert inspect_output_path(target)[1] is OutputPathProblem.TARGET_IMMUTABLE
	finally:
		os.chflags(target, 0)  # type: ignore[attr-defined]


def test_immutable_flags_are_rejected_on_all_platforms(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
	target = tmp_path / "report.md"
	target.write_text("old", encoding="utf-8")
	monkeypatch.setattr(output_path, "_IMMUTABLE_TARGET_FLAGS", _IMMUTABLE)
	monkeypatch.setattr(output_path, "_lstat_flags", lambda path: _IMMUTABLE)

	assert inspect_output_path(target)[1] is OutputPathProblem.TARGET_IMMUTABLE


def test_immutable_problem_has_recovery_contract() -> None:
	assert OutputPathProblem.TARGET_IMMUTABLE in _PROBLEM_CONTRACTS
	assert callable(validate_output_path_or_emit)
