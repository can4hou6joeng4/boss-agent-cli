"""隐私清理预览与悬空登录态链接边界（Issue #3283、#3284）。"""

from __future__ import annotations

import json
import os
import stat
from pathlib import Path
from typing import Any

from click.testing import CliRunner

from boss_agent_cli.main import cli


def _invoke(data_dir: Path, *args: str) -> tuple[int, dict[str, Any]]:
	result = CliRunner().invoke(
		cli, ["--json", "--data-dir", str(data_dir), "clean", *args]
	)
	return result.exit_code, json.loads(result.stdout)


def test_dry_run_reports_unwritable_privacy_target(tmp_path: Path) -> None:
	auth = tmp_path / "auth"
	auth.mkdir()
	(auth / "session.enc").write_text("dummy")
	os.chmod(auth, 0o500)
	try:
		code, envelope = _invoke(tmp_path, "--privacy", "--dry-run")
	finally:
		os.chmod(auth, stat.S_IRWXU)

	assert code == 1, envelope
	error = envelope["error"]
	assert error["code"] == "LOCAL_IO_ERROR"
	assert "登录会话" in error["message"]
	assert "父目录不可写" in error["message"]
	assert (auth / "session.enc").exists()


def test_dangling_session_symlink_is_removed_and_status_recovers(tmp_path: Path) -> None:
	auth = tmp_path / "auth"
	auth.mkdir()
	link = auth / "session.enc"
	link.symlink_to(tmp_path / "missing-target")

	preview_code, preview = _invoke(tmp_path, "--privacy", "--dry-run")
	assert preview_code == 0, preview
	assert link.is_symlink()

	code, envelope = _invoke(tmp_path, "--privacy")
	assert code == 0, envelope
	assert not link.is_symlink()
	session = next(
		item for item in envelope["data"]["results"] if item["target"] == "登录会话"
	)
	assert session["cleaned"] == 1

	status_result = CliRunner().invoke(
		cli, ["--json", "--data-dir", str(tmp_path), "status"]
	)
	status_env = json.loads(status_result.stdout)
	# 链接删除后只剩正常的「未登录」，不再是路径类型错误。
	assert status_env["error"]["code"] != "LOCAL_IO_ERROR"
