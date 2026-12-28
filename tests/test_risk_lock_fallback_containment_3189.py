"""风控锁的写入与清理不得越过本数据目录（Issue #3189）。

``data_dir/cache`` 是符号链接时，后备锁路径可能解析到另一个数据目录的
``cache/cdp_risk_lock.json``。``write_lock`` 只按 inode 判断「是否是刚写入的
文件」（#3080），不判断路径是否仍在本目录内：清理 stale 时会删掉对方唯一的
有效锁，对方新进程读到「未锁定」，风控硬边界 fail-open。
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from boss_agent_cli.api import cdp_risk_lock

pytestmark = pytest.mark.skipif(
	os.name == "nt", reason="Windows 不能创建目录符号链接（需特权）"
)


def _write_external_lock(shared: Path, *, reason: str = "ACCOUNT_RISK") -> Path:
	path = shared / cdp_risk_lock.LOCK_FILENAME
	path.write_text(
		json.dumps(
			{
				"version": 1,
				"reason": reason,
				"platform_code": 36 if reason == "ACCOUNT_RISK" else 37,
				"stoken_sha256": None,
				"locked_at": 1.0,
				"cdp_url": None,
			}
		),
		encoding="utf-8",
	)
	return path


def test_write_lock_does_not_unlink_fallback_lock_outside_data_dir(tmp_path: Path) -> None:
	data_dir = tmp_path / "data"
	shared = tmp_path / "shared"
	data_dir.mkdir()
	shared.mkdir()
	external = _write_external_lock(shared)
	os.symlink(str(shared), data_dir / "cache")

	cdp_risk_lock.write_lock(data_dir, None, reason="ENVIRONMENT_RISK", platform_code=37)

	assert external.is_file(), "另一个数据目录的有效风控锁不能被清理"
	assert json.loads(external.read_text(encoding="utf-8"))["reason"] == "ACCOUNT_RISK"
	assert cdp_risk_lock.read_lock(data_dir) is not None
	assert cdp_risk_lock.read_lock(data_dir).reason == "ENVIRONMENT_RISK"


def test_write_lock_skips_external_fallback_when_main_fails(
	tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
	data_dir = tmp_path / "data"
	shared = tmp_path / "shared"
	data_dir.mkdir()
	shared.mkdir()
	os.symlink(str(shared), data_dir / "cache")
	main_path = cdp_risk_lock.lock_path(data_dir)
	real_write = cdp_risk_lock.write_json_atomic

	def failing_main(path: Path, payload: dict, **kwargs: object) -> None:
		if Path(path) == main_path:
			raise OSError(13, "Permission denied")
		return real_write(path, payload, **kwargs)

	monkeypatch.setattr(cdp_risk_lock, "write_json_atomic", failing_main)
	with pytest.raises(OSError):
		cdp_risk_lock.write_lock(data_dir, None)

	assert not (shared / cdp_risk_lock.LOCK_FILENAME).exists(), (
		"后备位置指向数据目录之外时不得写入，否则会覆盖另一个数据目录的锁"
	)


def test_clear_lock_does_not_unlink_fallback_lock_outside_data_dir(tmp_path: Path) -> None:
	data_dir = tmp_path / "data"
	shared = tmp_path / "shared"
	data_dir.mkdir()
	shared.mkdir()
	external = _write_external_lock(shared)
	os.symlink(str(shared), data_dir / "cache")
	main_path = cdp_risk_lock.lock_path(data_dir)
	main_path.write_text("{}", encoding="utf-8")

	assert cdp_risk_lock.clear_lock(data_dir) is True

	assert not main_path.exists()
	assert external.is_file(), "清理本目录风控锁时不得删除外部目录的锁"
	assert json.loads(external.read_text(encoding="utf-8"))["reason"] == "ACCOUNT_RISK"


def test_clear_lock_returns_false_when_only_external_fallback_exists(tmp_path: Path) -> None:
	data_dir = tmp_path / "data"
	shared = tmp_path / "shared"
	data_dir.mkdir()
	shared.mkdir()
	external = _write_external_lock(shared)
	os.symlink(str(shared), data_dir / "cache")

	assert cdp_risk_lock.clear_lock(data_dir) is False
	assert external.is_file(), "仅存在外部后备锁时也不得误删"


def test_clear_lock_skips_unresolvable_fallback_path(tmp_path: Path) -> None:
	data_dir = tmp_path / "data"
	data_dir.mkdir()
	cache = data_dir / "cache"
	os.symlink(str(cache), cache)
	main_path = cdp_risk_lock.lock_path(data_dir)
	main_path.write_text("{}", encoding="utf-8")

	assert cdp_risk_lock.clear_lock(data_dir) is True
	assert not main_path.exists()
