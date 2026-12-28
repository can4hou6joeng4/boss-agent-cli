"""Issue #3356：词法 `..` 不得让私有目录创建收紧既有祖先或跨越符号链接。"""

from __future__ import annotations

import errno
import stat
from pathlib import Path

import pytest

from boss_agent_cli.ai.config import AIConfigStore
from boss_agent_cli.auth.token_store import TokenStore
from boss_agent_cli.main import _resolve_data_dir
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


def test_data_dir_normalizes_lexical_dotdot_and_is_writable(tmp_path: Path) -> None:
	"""--data-dir 含可折叠的 `..` 时，返回路径必须能直接写入，不能留下悬空中间层。"""
	home = tmp_path / "home"
	home.mkdir()
	home.chmod(0o755)

	data_dir = _resolve_data_dir(str(home / "gone" / ".." / "data"))

	assert data_dir == home / "data"
	assert data_dir.is_dir()
	assert not (home / "gone").exists()
	(data_dir / "config.json").write_text("{}", encoding="utf-8")
	assert (home / "data" / "config.json").read_text(encoding="utf-8") == "{}"


def test_data_dir_rejects_dotdot_crossing_symlink(tmp_path: Path) -> None:
	"""data-dir 的 `..` 不得跨越符号链接改变落点。"""
	real = tmp_path / "real" / "sub"
	real.mkdir(parents=True)
	work = tmp_path / "work"
	work.mkdir()
	(work / "link").symlink_to(real, target_is_directory=True)

	with pytest.raises(OSError) as caught:
		_resolve_data_dir(str(work / "link" / ".." / "data"))

	assert caught.value.errno == errno.EINVAL
	assert not (real.parent / "data").exists()
	assert not (work / "data").exists()


def test_ai_store_normalizes_dotdot_for_real_roundtrip(tmp_path: Path, monkeypatch) -> None:
	"""AIConfigStore 的 `..` 不能只折叠目录而让成员路径继续引用不存在的中间层。"""
	monkeypatch.setenv("BOSS_AGENT_MACHINE_ID", "test-machine")
	home = tmp_path / "home"
	home.mkdir()
	store = AIConfigStore(home / "gone" / ".." / "data")

	store.save_config(ai_model="fixture-model")
	store.save_api_key("fixture-key")

	assert store.get_api_key() == "fixture-key"
	assert store.load_config()["ai_model"] == "fixture-model"
	assert not (home / "gone").exists()


def test_token_store_normalizes_dotdot_for_real_roundtrip(tmp_path: Path, monkeypatch) -> None:
	"""TokenStore 的 `..` 必须让 save 与 load 共享同一份规范化路径。"""
	monkeypatch.setenv("BOSS_AGENT_MACHINE_ID", "test-machine")
	home = tmp_path / "home"
	home.mkdir()
	store = TokenStore(home / "gone" / ".." / "auth")

	store.save({"token": "fixture"})

	assert store.load() == {"token": "fixture"}
	assert not (home / "gone").exists()
