"""私有文件模块新建目录必须无条件收紧为 0700（Issue #3213）。

``Path.mkdir(parents=True, mode=...)`` 的 mode 只作用于最末一级：``pathlib``
递归创建父目录时不传 mode，中间层按默认 0777 与进程 umask 落盘。逐层收紧若
复用「跳过世界可写目录」的既有守卫，本次新建的中间层在宽松 umask 下永远
不会被收紧。
"""

from __future__ import annotations

import os
import stat
from pathlib import Path

import pytest

from boss_agent_cli.services.private_files import load_or_create_private_salt, write_private_bytes


@pytest.fixture
def set_umask():
	old = os.umask(0)
	os.umask(old)

	def apply(mask: int) -> None:
		os.umask(mask)

	yield apply
	os.umask(old)


def _mode(path: Path) -> int:
	return stat.S_IMODE(path.lstat().st_mode)


@pytest.mark.parametrize("mask", [0o000, 0o020], ids=["umask000", "umask020"])
def test_write_private_bytes_tightens_every_created_parent(mask: int, tmp_path: Path, set_umask) -> None:
	set_umask(mask)
	target = tmp_path / "a" / "b" / "secret.enc"

	write_private_bytes(target, b"x")

	assert target.read_bytes() == b"x"
	assert _mode(tmp_path / "a") == 0o700
	assert _mode(tmp_path / "a" / "b") == 0o700
	assert _mode(target) == 0o600


@pytest.mark.parametrize("mask", [0o000, 0o022], ids=["umask000", "umask022"])
def test_load_or_create_private_salt_tightens_created_ancestors(mask: int, tmp_path: Path, set_umask) -> None:
	set_umask(mask)
	auth_dir = tmp_path / "x" / "auth"

	salt = load_or_create_private_salt(auth_dir)

	assert len(salt) == 16
	assert _mode(tmp_path / "x") == 0o700
	assert _mode(auth_dir) == 0o700
	assert _mode(auth_dir / "salt") == 0o600


def test_existing_shared_world_writable_directory_is_left_alone(tmp_path: Path, set_umask) -> None:
	set_umask(0o000)
	shared = tmp_path / "shared"
	shared.mkdir()

	write_private_bytes(shared / "sub" / "f.enc", b"x")

	assert _mode(shared) == 0o777
	assert _mode(shared / "sub") == 0o700


def test_existing_directory_is_not_tightened(tmp_path: Path, set_umask) -> None:
	set_umask(0o000)
	existing = tmp_path / "existing"
	existing.mkdir(mode=0o755)

	write_private_bytes(existing / "f.enc", b"x")

	assert _mode(existing) == 0o755
