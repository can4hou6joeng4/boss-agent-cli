"""chat-history / chat-export 目录的本地权限：只有当前用户可访问（Issue #3619）。

`chat-history/` 存沟通列表快照（联系人姓名 / 公司 / 职称、lastMsg 聊天摘要、uid /
security_id），`chat-export/` 存同一批数据的 md/csv/json/html 导出。两者原先用裸
`os.makedirs` / `Path.mkdir` 创建，沿用进程 umask，022 下落成 0755，让同机其他用户
可枚举。快照 / 导出文件本身由原子写入器落成 0600；这里断言**目录**收紧到 0700、
文件 0600，且已存在的目录（含 0o300 不可读目录）不被重新 chmod——与 cache/、
resumes/、ai/、auth/、crawl/、automation/ 同口径。
"""

import os
import stat
from pathlib import Path

import pytest

from boss_agent_cli.output import Logger
from boss_agent_cli.services.chat_snapshot import save_snapshot_and_diff
from boss_agent_cli.services.output_path import prepare_output_path

pytestmark = pytest.mark.skipif(os.name == "nt", reason="Windows chmod 不表达 POSIX 权限位")


def _mode(path) -> int:
	return stat.S_IMODE(os.stat(path).st_mode)


@pytest.fixture
def set_umask():
	old = os.umask(0o022)

	def apply(mask: int) -> None:
		os.umask(mask)

	yield apply
	os.umask(old)


def _friends(count: int = 2) -> list[dict[str, object]]:
	return [{"uid": f"u{index:02d}", "name": f"候选人{index}", "unread": 0} for index in range(count)]


def _logger() -> Logger:
	"""save_snapshot_and_diff 需要一个 Logger；error 级即可，正常链路不产生输出。"""
	return Logger("error")


# ── chat-history 快照目录（save_snapshot_and_diff）──────────────────────


def test_new_chat_history_dir_is_private(tmp_path: Path, set_umask) -> None:
	"""全新 data-dir 下的 chat-history/：目录 0700、当日快照文件 0600。"""
	set_umask(0o022)
	snapshot_dir = tmp_path / "chat-history"

	save_snapshot_and_diff(str(snapshot_dir), _friends(), _logger(), complete=True)

	assert snapshot_dir.is_dir()
	assert _mode(snapshot_dir) == 0o700
	snapshots = list(snapshot_dir.glob("*.json"))
	assert len(snapshots) == 1
	assert _mode(snapshots[0]) == 0o600


def test_existing_chat_history_dir_is_left_alone(tmp_path: Path, set_umask) -> None:
	"""已存在的 chat-history/ 不被重新收紧：调用方可能有意锁定权限（运维收紧，
	或测试用 0o300 模拟不可读目录），ensure_private_directory 只管本次新建。"""
	set_umask(0o022)
	snapshot_dir = tmp_path / "chat-history"
	snapshot_dir.mkdir()
	os.chmod(snapshot_dir, 0o755)

	save_snapshot_and_diff(str(snapshot_dir), _friends(), _logger(), complete=True)

	assert _mode(snapshot_dir) == 0o755


# ── chat-export 导出目录（prepare_output_path 建缺省父目录）─────────────


def test_new_export_dir_is_private(tmp_path: Path, set_umask) -> None:
	"""缺省 chat-export/ 导出目录（prepare_output_path 的父目录）：目录 0700。"""
	set_umask(0o022)
	export_dir = tmp_path / "chat-export"
	target = prepare_output_path(export_dir / "沟通列表-2026-12-24.md")

	assert target == export_dir / "沟通列表-2026-12-24.md"
	assert _mode(export_dir) == 0o700


def test_existing_export_dir_is_left_alone(tmp_path: Path, set_umask) -> None:
	"""用户显式 `-o` 指向已存在目录时：已存在父目录保持原样，不被收紧。"""
	set_umask(0o022)
	export_dir = tmp_path / "chat-export"
	export_dir.mkdir()
	os.chmod(export_dir, 0o755)

	target = prepare_output_path(export_dir / "沟通列表-2026-12-24.md")

	assert target == export_dir / "沟通列表-2026-12-24.md"
	assert _mode(export_dir) == 0o755


def test_explicit_output_to_existing_shared_dir_not_tightened(tmp_path: Path, set_umask) -> None:
	"""显式 -o 到已存在的世界可写目录（如 /tmp）：只新建叶子目录收紧，父目录不动。"""
	set_umask(0o022)
	shared = tmp_path / "shared"
	shared.mkdir()
	os.chmod(shared, 0o777)

	target = prepare_output_path(shared / "nested" / "report.md")

	assert target == shared / "nested" / "report.md"
	assert _mode(shared) == 0o777
	assert _mode(shared / "nested") == 0o700
