"""本地 JSON 状态原子写入：中断时保留原文件，不留下临时文件。"""

import errno
import json
import os
import stat
from pathlib import Path

import pytest

from boss_agent_cli.services.json_files import write_json_atomic


def _mode(path: Path) -> int:
	return stat.S_IMODE(path.lstat().st_mode)


@pytest.fixture
def set_umask():
	old = os.umask(0)
	os.umask(old)

	def apply(mask: int) -> None:
		os.umask(mask)

	yield apply
	os.umask(old)


def test_writes_json_content(tmp_path):
	path = tmp_path / "state.json"
	write_json_atomic(path, {"名字": "张三", "count": 2})

	assert json.loads(path.read_text(encoding="utf-8")) == {"名字": "张三", "count": 2}
	# ensure_ascii=False：本地状态里的中文保持可读
	assert "张三" in path.read_text(encoding="utf-8")


def test_creates_parent_directories(tmp_path):
	path = tmp_path / "a" / "b" / "state.json"
	write_json_atomic(path, [])
	assert path.exists()


@pytest.mark.parametrize("mask", [0o000, 0o022, 0o002], ids=["umask000", "umask022", "umask002"])
def test_creates_private_parent_chain(mask, tmp_path, set_umask):
	set_umask(mask)
	path = tmp_path / "a" / "b" / "state.json"

	write_json_atomic(path, {"ok": True})

	assert json.loads(path.read_text(encoding="utf-8")) == {"ok": True}
	if os.name == "nt":
		return
	assert _mode(tmp_path / "a") == 0o700
	assert _mode(tmp_path / "a" / "b") == 0o700
	assert _mode(path) == 0o600


def test_existing_parent_permissions_are_left_alone(tmp_path, set_umask):
	set_umask(0o000)
	shared = tmp_path / "shared"
	shared.mkdir()
	shared.chmod(0o777)
	existing = tmp_path / "existing"
	existing.mkdir(mode=0o755)

	write_json_atomic(shared / "nested" / "state.json", {})
	write_json_atomic(existing / "state.json", {})

	if os.name == "nt":
		return
	assert _mode(shared) == 0o777
	assert _mode(shared / "nested") == 0o700
	assert _mode(existing) == 0o755
	assert _mode(existing / "state.json") == 0o600


def test_dotdot_does_not_create_extra_dir_or_tighten_ancestor(tmp_path):
	home = tmp_path / "home"
	home.mkdir()
	home.chmod(0o755)

	write_json_atomic(home / "gone" / ".." / "state.json", {"ok": True})

	assert not (home / "gone").exists()
	assert json.loads((home / "state.json").read_text(encoding="utf-8")) == {"ok": True}
	if os.name == "nt":
		return
	assert _mode(home) == 0o755


def test_dotdot_crossing_symlink_is_rejected(tmp_path):
	real = tmp_path / "real" / "sub"
	real.mkdir(parents=True)
	work = tmp_path / "work"
	work.mkdir()
	try:
		(work / "link").symlink_to(real, target_is_directory=True)
	except (OSError, NotImplementedError):
		return

	with pytest.raises(OSError) as caught:
		write_json_atomic(work / "link" / ".." / "state.json", {})

	assert caught.value.errno == errno.EINVAL
	assert not (real.parent / "state.json").exists()
	assert not (work / "state.json").exists()


def test_dotdot_folding_checks_symlink_target(tmp_path):
	home = tmp_path / "home"
	home.mkdir()
	real = home / "real.json"
	real.write_text('{"old": true}', encoding="utf-8")
	link = home / "link.json"
	try:
		link.symlink_to(real)
	except (OSError, NotImplementedError):
		return

	with pytest.raises(OSError) as caught:
		write_json_atomic(home / "gone" / ".." / "link.json", {"new": True})

	assert caught.value.errno == errno.EINVAL
	assert real.read_text(encoding="utf-8") == '{"old": true}'
	assert link.is_symlink()


def test_trailing_newline_option(tmp_path):
	path = tmp_path / "state.json"
	write_json_atomic(path, {"a": 1}, trailing_newline=True)
	assert path.read_text(encoding="utf-8").endswith("\n")


def test_failed_replace_keeps_previous_file(tmp_path, monkeypatch):
	"""写到一半失败（磁盘满、替换失败）时原文件必须完好，否则配置/简历直接变成半截 JSON。"""
	path = tmp_path / "state.json"
	write_json_atomic(path, {"version": 1})
	original = path.read_bytes()

	def fail_replace(source, destination):
		raise OSError("disk full")

	monkeypatch.setattr(os, "replace", fail_replace)
	with pytest.raises(OSError):
		write_json_atomic(path, {"version": 2})

	assert path.read_bytes() == original
	assert [item.name for item in tmp_path.iterdir()] == ["state.json"]


def test_unserializable_value_keeps_previous_file(tmp_path):
	path = tmp_path / "state.json"
	write_json_atomic(path, {"version": 1})

	# 不可序列化的值统一归成本地 IO 错误（Issue #2220）：TypeError 裸穿出
	# 命令层会让 stdout 无信封、stderr 裸 traceback。
	with pytest.raises(OSError):
		write_json_atomic(path, {"bad": object()})

	assert json.loads(path.read_text(encoding="utf-8")) == {"version": 1}
	assert [item.name for item in tmp_path.iterdir()] == ["state.json"]
