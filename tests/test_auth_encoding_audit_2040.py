"""登录态编码与刷新写回边界（Issue #2040–#2044）。"""

from __future__ import annotations

import threading
from typing import Any
from unittest.mock import MagicMock

import pytest

from boss_agent_cli.auth.identity import account_fingerprint
from boss_agent_cli.auth.manager import AuthManager, AuthRequired
from boss_agent_cli.auth.token_store import TokenStore


# ── Issue #2040：孤立代理字符不得让登录保存抛 UnicodeEncodeError ─────


def test_token_store_round_trips_lone_surrogates(tmp_path) -> None:
	store = TokenStore(tmp_path / "auth")
	token = {"cookies": {"wt2": "a\udcffb"}, "stoken": "ok"}
	store.save(token)

	assert store.load() == token


# ── Issue #2041：账号指纹对孤立代理字符稳定可用 ─────────────────────


def test_account_fingerprint_accepts_lone_surrogates() -> None:
	first = account_fingerprint("\udcff")

	assert first
	assert len(first) == 16
	assert account_fingerprint("\udcff") == first
	assert account_fingerprint("plain") != first


# ── Issue #2044：机器 ID 含孤立代理字符时读路径不得抛 UnicodeEncodeError ──


def test_machine_id_with_lone_surrogate_keeps_store_usable(tmp_path, monkeypatch) -> None:
	monkeypatch.setenv("BOSS_AGENT_MACHINE_ID", "machine-ok")
	store = TokenStore(tmp_path / "auth")
	token = {"cookies": {"wt2": "abc"}, "stoken": "ok"}
	store.save(token)

	monkeypatch.setenv("BOSS_AGENT_MACHINE_ID", "\udcff")
	# 换了机器 ID 解不开旧密文：按未登录处理即可，不能抛编码异常。
	assert store.load() is None
	# 同一机器 ID 下保存与读回仍然可用。
	store.save(token)
	assert store.load() == token


# ── Issue #2042：force_refresh 不得覆盖刷新期间完成的登录 ────────────


def test_force_refresh_does_not_overwrite_concurrent_login(tmp_path, monkeypatch) -> None:
	from boss_agent_cli.auth import manager as manager_module

	store = TokenStore(tmp_path / "auth")
	store.save({"cookies": {"wt2": "old"}, "stoken": "old", "user_agent": "ua"})

	def _refresh(cookies: Any, user_agent: Any) -> str:
		# 刷新走浏览器需要数秒：期间另一个进程完成登录并写入全新会话。
		store.save({"cookies": {"wt2": "new"}, "stoken": "login", "user_agent": "ua2"})
		return "refreshed-stoken"

	monkeypatch.setattr(manager_module, "probe_cdp", lambda *args, **kwargs: None)
	monkeypatch.setattr(manager_module, "refresh_stoken", _refresh)
	monkeypatch.setattr(manager_module, "refresh_stoken_via_cdp", _refresh)

	manager = AuthManager(tmp_path)
	manager.force_refresh()

	expected = {"cookies": {"wt2": "new"}, "stoken": "login", "user_agent": "ua2"}
	assert manager._token == expected
	assert store.load() == expected


def test_force_refresh_still_writes_when_session_unchanged(tmp_path, monkeypatch) -> None:
	from boss_agent_cli.auth import manager as manager_module

	store = TokenStore(tmp_path / "auth")
	store.save({"cookies": {"wt2": "abc"}, "stoken": "old", "user_agent": "ua"})

	monkeypatch.setattr(manager_module, "probe_cdp", lambda *args, **kwargs: None)
	monkeypatch.setattr(
		manager_module, "refresh_stoken", lambda cookies, user_agent: "fresh-stoken"
	)
	monkeypatch.setattr(manager_module, "refresh_stoken_via_cdp", lambda *a, **k: "fresh-stoken")

	manager = AuthManager(tmp_path)
	manager.force_refresh()

	loaded = store.load()
	assert loaded is not None and loaded["stoken"] == "fresh-stoken"
	assert loaded["cookies"] == {"wt2": "abc"}


def test_token_store_save_if_current_is_atomic_compare_and_write(tmp_path) -> None:
	store = TokenStore(tmp_path / "auth")
	old = {"cookies": {"wt2": "old"}, "stoken": "old"}
	new = {"cookies": {"wt2": "old"}, "stoken": "new"}
	other = {"cookies": {"wt2": "other"}, "stoken": "login"}
	store.save(old)

	assert store.save_if_current(old, new) is True
	assert store.load() == new
	assert store.save_if_current(old, other) is False
	assert store.load() == new


def test_token_store_save_and_clear_share_refresh_lock(tmp_path, monkeypatch) -> None:
	store = TokenStore(tmp_path / "auth")
	store.save({"cookies": {"wt2": "old"}, "stoken": "old"})
	lock_depths: list[int] = []
	original_save = store.save

	def observe_save(token: dict[str, Any]) -> None:
		lock_depths.append(getattr(store._lock_state, "depth", 0))
		original_save(token)

	monkeypatch.setattr(store, "save", observe_save)
	store.save({"cookies": {"wt2": "new"}, "stoken": "new"})
	assert lock_depths == [0, 1]
	with store.refresh_lock():
		store.save({"cookies": {"wt2": "nested"}, "stoken": "nested"})
	assert lock_depths[-1] == 1


def test_token_store_save_if_current_serializes_login_save(tmp_path, monkeypatch) -> None:
	store = TokenStore(tmp_path / "auth")
	old = {"cookies": {"wt2": "old"}, "stoken": "old"}
	refreshed = {"cookies": {"wt2": "old"}, "stoken": "refreshed"}
	login = {"cookies": {"wt2": "new"}, "stoken": "login"}
	store.save(old)
	compare_started = threading.Event()
	release_compare = threading.Event()
	original_load = store.load

	def blocked_load() -> dict[str, Any] | None:
		compare_started.set()
		assert release_compare.wait(5)
		return original_load()

	monkeypatch.setattr(store, "load", blocked_load)
	result: list[bool] = []
	cas_thread = threading.Thread(target=lambda: result.append(store.save_if_current(old, refreshed)))
	cas_thread.start()
	assert compare_started.wait(5)
	login_thread = threading.Thread(target=lambda: store.save(login))
	login_thread.start()
	release_compare.set()
	cas_thread.join(5)
	login_thread.join(5)

	assert not cas_thread.is_alive()
	assert not login_thread.is_alive()
	assert result == [True]
	assert store.load() == login


def test_auth_manager_refresh_fallback_keeps_compare_and_save_under_lock(tmp_path) -> None:
	class _Store:
		def __init__(self) -> None:
			self.token = {"cookies": {"wt2": "old"}, "stoken": "old"}
			self.entered = 0
			self.saved_under_lock = False

		class _Lock:
			def __init__(self, store: "_Store") -> None:
				self.store = store

			def __enter__(self) -> None:
				self.store.entered += 1

			def __exit__(self, *args: Any) -> None:
				self.store.entered -= 1

		def refresh_lock(self) -> _Lock:
			return self._Lock(self)

		def load(self) -> dict[str, Any]:
			assert self.entered == 1
			return self.token.copy()

		def save(self, token: dict[str, Any]) -> None:
			self.saved_under_lock = self.entered == 1
			self.token = token

	store = _Store()
	manager = AuthManager(tmp_path)
	manager._store = store

	old = {"cookies": {"wt2": "old"}, "stoken": "old"}
	new = {"cookies": {"wt2": "old"}, "stoken": "new"}

	assert manager._save_refresh_token(old, new) is True
	assert store.saved_under_lock is True
	assert store.token == new


def test_force_refresh_cas_serializes_logout_without_restoring_session(tmp_path, monkeypatch) -> None:
	from boss_agent_cli.auth import manager as manager_module

	store = TokenStore(tmp_path / "auth")
	current = {"cookies": {"wt2": "old"}, "stoken": "old", "user_agent": "ua"}
	store.save(current)
	compare_started = threading.Event()
	release_compare = threading.Event()
	original_load = store.load
	load_count = 0

	def blocked_load() -> dict[str, Any] | None:
		nonlocal load_count
		load_count += 1
		if load_count == 3:
			compare_started.set()
			assert release_compare.wait(5)
		return original_load()

	monkeypatch.setattr(store, "load", blocked_load)
	monkeypatch.setattr(manager_module, "probe_cdp", lambda *args, **kwargs: None)
	monkeypatch.setattr(manager_module, "refresh_stoken", lambda *args, **kwargs: "fresh")
	monkeypatch.setattr(manager_module, "refresh_stoken_via_cdp", lambda *args, **kwargs: "fresh")
	manager = AuthManager(tmp_path)
	manager._store = store
	errors: list[BaseException] = []

	def refresh() -> None:
		try:
			manager.force_refresh()
		except BaseException as error:
			errors.append(error)

	def logout() -> None:
		try:
			manager.logout()
		except BaseException as error:
			errors.append(error)

	refresh_thread = threading.Thread(target=refresh)
	refresh_thread.start()
	assert compare_started.wait(5)
	logout_thread = threading.Thread(target=logout)
	logout_thread.start()
	release_compare.set()
	refresh_thread.join(5)
	logout_thread.join(5)

	assert not refresh_thread.is_alive()
	assert not logout_thread.is_alive()
	assert errors == []
	assert original_load() is None


def test_force_refresh_flight_lock_deduplicates_browser_refresh(tmp_path, monkeypatch) -> None:
	from boss_agent_cli.auth import manager as manager_module

	store = TokenStore(tmp_path / "auth")
	store.save({"cookies": {"wt2": "old"}, "stoken": "old", "user_agent": "ua"})
	first_browser_started = threading.Event()
	release_first_browser = threading.Event()
	call_count = 0
	count_lock = threading.Lock()

	def refresh(cookies: Any, user_agent: Any) -> str:
		nonlocal call_count
		with count_lock:
			call_count += 1
		first_browser_started.set()
		assert release_first_browser.wait(5)
		return "fresh"

	monkeypatch.setattr(manager_module, "probe_cdp", lambda *args, **kwargs: False)
	monkeypatch.setattr(manager_module, "refresh_stoken", refresh)
	monkeypatch.setattr(manager_module, "refresh_stoken_via_cdp", refresh)
	managers = [AuthManager(tmp_path), AuthManager(tmp_path)]
	errors: list[BaseException] = []

	def run(manager: AuthManager) -> None:
		try:
			manager.force_refresh()
		except BaseException as error:
			errors.append(error)

	first = threading.Thread(target=run, args=(managers[0],))
	second = threading.Thread(target=run, args=(managers[1],))
	first.start()
	assert first_browser_started.wait(5)
	second.start()
	second.join(0.2)
	assert second.is_alive()
	release_first_browser.set()
	first.join(5)
	second.join(5)

	assert not first.is_alive()
	assert not second.is_alive()
	assert errors == []
	assert call_count == 1
	expected = {"cookies": {"wt2": "old"}, "stoken": "fresh", "user_agent": "ua"}
	assert store.load() == expected
	assert managers[0]._token == expected
	assert managers[1]._token == expected


def test_force_refresh_logout_does_not_restore_in_memory_token(tmp_path, monkeypatch) -> None:
	from boss_agent_cli.auth import manager as manager_module

	store = TokenStore(tmp_path / "auth")
	current = {"cookies": {"wt2": "old"}, "stoken": "old", "user_agent": "ua"}
	store.save(current)
	monkeypatch.setattr(manager_module, "probe_cdp", lambda *args, **kwargs: False)
	monkeypatch.setattr(manager_module, "refresh_stoken", lambda *args, **kwargs: "fresh")
	monkeypatch.setattr(manager_module, "refresh_stoken_via_cdp", lambda *args, **kwargs: "fresh")
	manager = AuthManager(tmp_path)
	cas_returned = threading.Event()
	release_cache_update = threading.Event()
	original_save_refresh = manager._save_refresh_token

	def delayed_save_refresh(expected: dict[str, Any], replacement: dict[str, Any]) -> bool:
		result = original_save_refresh(expected, replacement)
		cas_returned.set()
		assert release_cache_update.wait(5)
		return result

	monkeypatch.setattr(manager, "_save_refresh_token", delayed_save_refresh)
	errors: list[BaseException] = []

	def refresh() -> None:
		try:
			manager.force_refresh()
		except BaseException as error:
			errors.append(error)

	def logout() -> None:
		try:
			manager.logout()
		except BaseException as error:
			errors.append(error)

	refresh_thread = threading.Thread(target=refresh)
	refresh_thread.start()
	assert cas_returned.wait(5)
	logout_thread = threading.Thread(target=logout)
	logout_thread.start()
	release_cache_update.set()
	refresh_thread.join(5)
	logout_thread.join(5)

	assert not refresh_thread.is_alive()
	assert not logout_thread.is_alive()
	assert errors == []
	assert store.load() is None
	assert manager._token is None
	with pytest.raises(AuthRequired):
		manager.get_token()


# ── Issue #2043：connect 之后、主 try 之前的失败同样收尾 driver ───────


def test_login_via_cdp_stops_driver_when_page_prep_fails(monkeypatch) -> None:
	from boss_agent_cli.auth import browser as browser_module

	pw = MagicMock()
	driver = pw.start.return_value
	browser = MagicMock()
	browser.contexts = []
	context = MagicMock()
	context.new_page.side_effect = RuntimeError("Target closed")
	browser.new_context.return_value = context
	driver.chromium.connect_over_cdp.return_value = browser

	monkeypatch.setattr(browser_module, "sync_playwright", lambda: pw)
	monkeypatch.setattr(browser_module, "probe_cdp", lambda *args, **kwargs: "ws://cdp")

	with pytest.raises(RuntimeError, match="Target closed"):
		browser_module.login_via_cdp(reuse_existing=False, timeout=1)

	driver.stop.assert_called_once()
