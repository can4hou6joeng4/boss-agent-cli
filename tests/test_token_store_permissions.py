"""登录态文件的本地权限：只有当前用户可读。"""

import os
import stat

import pytest

from boss_agent_cli.auth.token_store import TokenStore

pytestmark = pytest.mark.skipif(os.name == "nt", reason="Windows chmod 不表达 POSIX 权限位")


def _mode(path) -> int:
	return stat.S_IMODE(os.lstat(path).st_mode)


def test_new_token_files_are_private(tmp_path, monkeypatch):
	monkeypatch.setenv("BOSS_AGENT_MACHINE_ID", "test-machine")
	auth_dir = tmp_path / "auth"

	store = TokenStore(auth_dir)
	store.save({"cookies": {"wt2": "secret"}})

	assert _mode(auth_dir) == 0o700
	assert _mode(auth_dir / "salt") == 0o600
	assert _mode(auth_dir / "session.enc") == 0o600
	assert store.load() == {"cookies": {"wt2": "secret"}}


def test_existing_loose_permissions_are_tightened(tmp_path, monkeypatch):
	"""历史安装可能已按默认 umask 写成 0755 / 0644；重新打开时必须收紧。"""
	monkeypatch.setenv("BOSS_AGENT_MACHINE_ID", "test-machine")
	auth_dir = tmp_path / "auth"
	TokenStore(auth_dir).save({"token": "saved"})

	os.chmod(auth_dir, 0o755)
	os.chmod(auth_dir / "salt", 0o644)
	os.chmod(auth_dir / "session.enc", 0o644)

	reopened = TokenStore(auth_dir)

	assert _mode(auth_dir) == 0o700
	assert _mode(auth_dir / "salt") == 0o600
	assert _mode(auth_dir / "session.enc") == 0o600
	assert reopened.load() == {"token": "saved"}


def test_symlinked_auth_dir_does_not_chmod_external_target(tmp_path, monkeypatch):
	"""显式把 auth 目录做成符号链接时，不得改动外部目录权限（Issue #2892 同口径）。"""
	monkeypatch.setenv("BOSS_AGENT_MACHINE_ID", "test-machine")
	target = tmp_path / "external-auth"
	target.mkdir()
	os.chmod(target, 0o755)
	auth_dir = tmp_path / "auth"
	auth_dir.symlink_to(target, target_is_directory=True)

	TokenStore(auth_dir)

	assert _mode(target) == 0o755


@pytest.mark.parametrize("mask", [0o000, 0o022], ids=["umask000", "umask022"])
def test_token_store_tightens_created_parent_chain(tmp_path, monkeypatch, mask):
	"""TokenStore 首次落在嵌套路径时，中间父目录不能保持 0755。"""
	monkeypatch.setenv("BOSS_AGENT_MACHINE_ID", "test-machine")
	old_umask = os.umask(mask)
	try:
		auth_dir = tmp_path / "nested" / "data" / "auth"
		TokenStore(auth_dir)
	finally:
		os.umask(old_umask)

	assert _mode(tmp_path / "nested") == 0o700
	assert _mode(tmp_path / "nested" / "data") == 0o700
	assert _mode(auth_dir) == 0o700


def test_token_store_through_symlinked_ancestor_keeps_source_permissions(tmp_path, monkeypatch):
	"""经符号链接祖先创建 auth/ 时，不改外部既有祖先。"""
	monkeypatch.setenv("BOSS_AGENT_MACHINE_ID", "test-machine")
	external = tmp_path / "external"
	external.mkdir()
	os.chmod(external, 0o755)
	alias = tmp_path / "alias"
	alias.symlink_to(external, target_is_directory=True)

	TokenStore(alias / "auth")

	assert alias.is_symlink()
	assert _mode(external) == 0o755
	assert _mode(external / "auth") == 0o700


def test_clear_keeps_private_salt(tmp_path, monkeypatch):
	monkeypatch.setenv("BOSS_AGENT_MACHINE_ID", "test-machine")
	auth_dir = tmp_path / "auth"
	store = TokenStore(auth_dir)
	store.save({"token": "saved"})

	store.clear()

	assert not (auth_dir / "session.enc").exists()
	assert _mode(auth_dir / "salt") == 0o600
	assert TokenStore(auth_dir).load() is None
