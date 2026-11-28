"""原子写入的清理失败不能覆盖主错误（Issue #3163）。"""

import errno
from pathlib import Path
from unittest.mock import patch

import pytest

from boss_agent_cli.services.json_files import write_json_atomic
from boss_agent_cli.services.private_files import SALT_BYTES, _create_salt, _create_salt_exclusive, write_private_bytes
from boss_agent_cli.services.text_files import write_text_atomic

_ATOMIC_WRITERS = [
	pytest.param(lambda path: write_text_atomic(path, "new content"), id="text"),
	pytest.param(lambda path: write_json_atomic(path, {"new": True}), id="json"),
	pytest.param(lambda path: write_private_bytes(path, b"new content"), id="private"),
]


def _cleanup_temp_files(tmp_path: Path, target: Path) -> None:
	for path in tmp_path.iterdir():
		if path != target:
			path.unlink(missing_ok=True)


@pytest.mark.parametrize("write", _ATOMIC_WRITERS)
def test_cleanup_failure_does_not_mask_primary_error(write, tmp_path: Path) -> None:
	target = tmp_path / "output"
	primary = OSError(errno.ENOSPC, "No space left on device", str(target))
	cleanup = PermissionError(errno.EACCES, "Permission denied", str(tmp_path))

	with (
		patch("os.replace", side_effect=primary),
		patch.object(Path, "unlink", side_effect=cleanup),
		pytest.raises(OSError) as raised,
	):
		write(target)

	assert raised.value.errno == errno.ENOSPC
	assert raised.value.filename == str(target)
	_cleanup_temp_files(tmp_path, target)


def test_salt_success_ignores_cleanup_failure(tmp_path: Path) -> None:
	salt_path = tmp_path / "salt"
	cleanup = PermissionError(errno.EACCES, "Permission denied", str(tmp_path))

	with patch.object(Path, "unlink", side_effect=cleanup):
		payload = _create_salt(salt_path)

	assert len(payload) == SALT_BYTES
	assert salt_path.read_bytes() == payload
	_cleanup_temp_files(tmp_path, salt_path)


def test_exclusive_salt_failure_does_not_mask_primary_error(tmp_path: Path) -> None:
	salt_path = tmp_path / "salt"
	primary = OSError(errno.ENOSPC, "No space left on device", str(salt_path))
	cleanup = PermissionError(errno.EACCES, "Permission denied", str(tmp_path))

	with (
		patch("os.write", side_effect=primary),
		patch.object(Path, "unlink", side_effect=cleanup),
		pytest.raises(OSError) as raised,
	):
		_create_salt_exclusive(salt_path, b"x" * SALT_BYTES)

	assert raised.value.errno == errno.ENOSPC
	salt_path.unlink(missing_ok=True)
