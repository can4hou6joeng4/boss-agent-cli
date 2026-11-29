"""Issue #3356：词法 `..` 不得让私有目录创建收紧既有祖先或跨越符号链接。"""

from __future__ import annotations

import errno
import stat
from pathlib import Path

import pytest

from boss_agent_cli.services.private_files import write_private_bytes


def test_dotdot_does_not_tighten_existing_ancestor_or_create_extra_dir(tmp_path: Path) -> None:
	home = tmp_path / "home"
	home.mkdir()
	home.chmod(0o755)

	write_private_bytes(home / "gone" / ".." / "secret.enc", b"x")

	assert stat.S_IMODE(home.lstat().st_mode) == 0o755
	assert not (home / "gone").exists()
	assert (home / "secret.enc").read_bytes() == b"x"


def test_dotdot_crossing_symlink_is_rejected(tmp_path: Path) -> None:
	real = tmp_path / "real" / "sub"
	real.mkdir(parents=True)
	work = tmp_path / "work"
	work.mkdir()
	link = work / "link"
	link.symlink_to(real, target_is_directory=True)

	with pytest.raises(OSError) as caught:
		write_private_bytes(link / ".." / "secret.enc", b"x")

	assert caught.value.errno == errno.EINVAL
	assert not (real.parent / "secret.enc").exists()
	assert not (work / "secret.enc").exists()
