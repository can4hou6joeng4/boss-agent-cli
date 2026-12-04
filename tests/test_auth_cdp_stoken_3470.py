"""普通 CDP 登录的晚到 Cookie 回归；所有页面、请求和凭据均为合成数据。"""

import json
import shlex
from types import SimpleNamespace
from unittest.mock import MagicMock

from click.testing import CliRunner

import pytest

from boss_agent_cli.auth import browser as browser_auth


@pytest.fixture
def cdp_session(monkeypatch):
	cookies = {"wt2": "synthetic-account", "bst": "synthetic-bst"}
	context = MagicMock()
	context.cookies.side_effect = lambda: [
		{"name": key, "value": value, "domain": ".zhipin.com"} for key, value in cookies.items()
	]
	page = MagicMock()
	page.url = "https://www.zhipin.com/web/chat/recommend"
	context.pages = [page]
	probe = MagicMock()
	probe.url = browser_auth.HOME_URL
	context.new_page.return_value = probe
	browser = MagicMock()
	browser.contexts = [context]
	playwright = MagicMock()
	playwright.chromium.connect_over_cdp.return_value = browser
	launcher = MagicMock()
	launcher.start.return_value = playwright
	monkeypatch.setattr(browser_auth, "sync_playwright", lambda: launcher)
	monkeypatch.setattr(browser_auth, "probe_cdp", lambda _url: "ws://localhost/devtools/browser/synthetic")
	for current in (page, probe):
		def evaluate(script, *args):
			if script == "navigator.userAgent":
				return "synthetic-UA"
			if script == browser_auth._PROBE_SCRIPT:
				return {"code": 0, "zpData": {"name": "synthetic"}}
			# 模拟推荐页与首页 document.cookie / window 均不可见 stoken。
			return ""
		current.evaluate.side_effect = evaluate
	return SimpleNamespace(cookies=cookies, context=context, page=page, probe=probe, playwright=playwright)


def _emit_identity_on_wait(page, *, before_emit=lambda: None):
	handlers = {}
	page.on.side_effect = lambda event, handler: handlers.setdefault(event, []).append(handler)
	page.remove_listener.side_effect = lambda event, handler: handlers[event].remove(handler)

	def wait(_timeout):
		before_emit()
		request = SimpleNamespace(
			url="https://www.zhipin.com/wapi/synthetic.json", headers={"token": "synthetic-token", "zp_token": "synthetic-bst"},
		)
		for handler in list(handlers.get("request", [])):
			handler(request)

	page.wait_for_timeout.side_effect = wait


@pytest.mark.parametrize("generated_during", ["existing_page_wait", "identity_probe"])
def test_cdp_login_collects_stoken_generated_during_identity_capture(cdp_session, generated_during):
	session = cdp_session

	def generate_stoken():
		session.cookies["__zp_stoken__"] = "synthetic-late-stoken"

	if generated_during == "existing_page_wait":
		_emit_identity_on_wait(session.page, before_emit=generate_stoken)
	else:
		# 已有页无新请求，临时首页启动期间才把 stoken 写进同一 context。
		session.probe.goto.side_effect = lambda *args, **kwargs: generate_stoken()
		_emit_identity_on_wait(session.probe)

	result = browser_auth.login_via_cdp(timeout=1)

	assert session.cookies["__zp_stoken__"] == "synthetic-late-stoken"
	assert result["stoken"] == "synthetic-late-stoken"
	assert result["cookies"]["__zp_stoken__"] == "synthetic-late-stoken"
	assert result["zp_token"] == "synthetic-bst"
	session.page.goto.assert_not_called()
	session.page.close.assert_not_called()
	session.context.clear_cookies.assert_not_called()
	session.playwright.stop.assert_called_once()
	assert sum(call.args[0] == browser_auth._PROBE_SCRIPT for call in session.page.evaluate.call_args_list) == 1
	if generated_during == "existing_page_wait":
		session.context.new_page.assert_not_called()
	else:
		session.context.new_page.assert_called_once()
		session.probe.goto.assert_called_once_with(browser_auth.HOME_URL, wait_until="commit", timeout=browser_auth._NAV_TIMEOUT_MS)


def test_cdp_login_new_home_falls_back_to_jar_when_page_stoken_empty(cdp_session):
	session = cdp_session
	session.context.pages = []
	session.cookies["__zp_stoken__"] = "synthetic-jar-stoken"
	_emit_identity_on_wait(session.probe)

	result = browser_auth.login_via_cdp(timeout=1)

	assert result["stoken"] == "synthetic-jar-stoken"
	assert result["cookies"]["__zp_stoken__"] == "synthetic-jar-stoken"
	session.probe.close.assert_called_once()


@pytest.mark.parametrize("force_cdp", [True, False], ids=["explicit-cdp", "auto-cdp"])
@pytest.mark.parametrize("complete", [True, False], ids=["complete", "missing-stoken"])
def test_manager_cdp_only_persists_complete_session(cdp_session, monkeypatch, tmp_path, force_cdp, complete):
	from boss_agent_cli.auth.manager import AuthManager

	monkeypatch.setenv("BOSS_AGENT_MACHINE_ID", "synthetic-machine")
	monkeypatch.setattr("boss_agent_cli.auth.manager.extract_cookies", lambda *a, **k: None)
	monkeypatch.setattr("boss_agent_cli.auth.manager.probe_cdp", lambda *a: "ws://localhost/synthetic")
	scan = MagicMock(side_effect=AssertionError("unexpected QR fallback"))
	monkeypatch.setattr("boss_agent_cli.auth.manager.login_via_browser", scan)
	session = cdp_session
	_emit_identity_on_wait(session.page)
	if complete:
		session.cookies["__zp_stoken__"] = "synthetic-complete-stoken"
	manager = AuthManager(tmp_path)
	manager._store.save({"cookies": {"wt2": "synthetic-old-account"}, "stoken": "synthetic-old-stoken"})
	old_token = manager.get_token()
	credential_path = tmp_path / "auth" / "session.enc"
	old_bytes = credential_path.read_bytes()
	if complete:
		result = manager.login(timeout=1, force_cdp=force_cdp)
		assert result["cookies"]["wt2"] == "synthetic-account"
		assert result["stoken"] == "synthetic-complete-stoken"
		assert AuthManager(tmp_path).get_token()["stoken"] == "synthetic-complete-stoken"
		assert credential_path.read_bytes() != old_bytes
	else:
		with pytest.raises(browser_auth.ChromeSessionImportError) as caught:
			manager.login(timeout=1, force_cdp=force_cdp)
		assert caught.value.code == "LOGIN_CREDENTIAL_EXTRACTION_FAILED"
		assert manager.get_token() is old_token
		assert AuthManager(tmp_path).get_token() == old_token
		assert credential_path.read_bytes() == old_bytes
	scan.assert_not_called()
	session.context.clear_cookies.assert_not_called()


@pytest.mark.parametrize("force_cdp", [True, False], ids=["explicit-cdp", "auto-cdp"])
def test_cli_missing_stoken_keeps_recovery_context(cdp_session, monkeypatch, tmp_path, force_cdp):
	from boss_agent_cli.auth.manager import AuthManager
	from boss_agent_cli.main import cli

	monkeypatch.setenv("BOSS_AGENT_MACHINE_ID", "synthetic-machine")
	monkeypatch.setattr("boss_agent_cli.auth.manager.extract_cookies", lambda *a, **k: None)
	monkeypatch.setattr("boss_agent_cli.auth.manager.probe_cdp", lambda *a: "ws://localhost/synthetic")
	scan = MagicMock(side_effect=AssertionError("unexpected QR fallback"))
	monkeypatch.setattr("boss_agent_cli.auth.manager.login_via_browser", scan)
	_emit_identity_on_wait(cdp_session.page)
	data_dir = tmp_path / "recruiter state"
	args = [
		"--json", "--data-dir", str(data_dir), "--role", "recruiter",
		"--cdp-url", "http://127.0.0.1:9223", "login", "--timeout", "1",
	]
	result = CliRunner().invoke(cli, [*args, *(["--cdp"] if force_cdp else [])])
	body = json.loads(result.stdout)
	assert result.exit_code == 1, result.output
	assert set(body) == {"ok", "schema_version", "command", "data", "pagination", "error", "hints"}
	assert body["error"]["code"] == "LOGIN_CREDENTIAL_EXTRACTION_FAILED"
	assert body["error"]["details"]["reason"] == "missing_stoken"
	recovery = body["error"]["recovery_action"]
	argv = shlex.split(recovery.rsplit("再执行 ", 1)[1])
	assert argv[0] == "boss"
	assert argv[-2:] == ["login", "--cdp"]
	for option, value in (
		("--data-dir", str(data_dir.resolve())), ("--role", "recruiter"),
		("--cdp-url", "http://127.0.0.1:9223"),
	):
		position = argv.index(option)
		assert argv[position + 1] == value
		assert position < argv.index("login")
	assert "--cookie-source" not in recovery
	assert "去掉 --cdp" not in recovery
	assert body["hints"]["next_actions"] == []
	assert AuthManager(data_dir)._store.load() is None
	scan.assert_not_called()


@pytest.mark.parametrize("value", [None, True, 1, {}, [], " \t\n"])
@pytest.mark.parametrize("source", ["jar", "page"])
def test_cdp_login_rejects_non_string_or_blank_stoken(cdp_session, value, source):
	session = cdp_session
	_emit_identity_on_wait(session.page)
	if source == "jar":
		session.cookies["__zp_stoken__"] = value
	else:
		original = session.page.evaluate.side_effect
		session.page.evaluate.side_effect = lambda script, *args: value if "__zp_stoken__" in script else original(script, *args)
	with pytest.raises(browser_auth.ChromeSessionImportError) as caught:
		browser_auth.login_via_cdp(timeout=1)
	assert caught.value.code == "LOGIN_CREDENTIAL_EXTRACTION_FAILED"


def test_final_jar_stoken_wins_over_earlier_page_value(cdp_session):
	session = cdp_session
	original = session.page.evaluate.side_effect
	session.page.evaluate.side_effect = lambda script, *args: "synthetic-old-page" if "__zp_stoken__" in script else original(script, *args)
	_emit_identity_on_wait(session.page, before_emit=lambda: session.cookies.update(__zp_stoken__="synthetic-final-jar"))
	result = browser_auth.login_via_cdp(timeout=1)
	assert result["stoken"] == result["cookies"]["__zp_stoken__"] == "synthetic-final-jar"


def test_removed_final_primary_cookie_rejects_earlier_page_stoken(cdp_session):
	session = cdp_session
	original = session.page.evaluate.side_effect
	session.page.evaluate.side_effect = lambda script, *args: "synthetic-old-page" if "__zp_stoken__" in script else original(script, *args)
	_emit_identity_on_wait(session.page, before_emit=lambda: session.cookies.pop("wt2", None))
	with pytest.raises(RuntimeError, match="主 cookie"):
		browser_auth.login_via_cdp(timeout=1)


def test_account_change_cannot_reuse_old_page_stoken(cdp_session):
	session = cdp_session
	original = session.page.evaluate.side_effect
	session.page.evaluate.side_effect = lambda script, *args: "synthetic-old-page" if "__zp_stoken__" in script else original(script, *args)
	_emit_identity_on_wait(session.page, before_emit=lambda: session.cookies.update(wt2="synthetic-other-account"))
	with pytest.raises(browser_auth.ChromeSessionImportError):
		browser_auth.login_via_cdp(timeout=1)


@pytest.mark.parametrize("value", [None, True, 1, {}, [], " \t\n"])
def test_invalid_final_jar_does_not_hide_valid_page_stoken(cdp_session, value):
	session = cdp_session
	session.cookies["__zp_stoken__"] = value
	original = session.page.evaluate.side_effect
	session.page.evaluate.side_effect = lambda script, *args: "synthetic-page-stoken" if "__zp_stoken__" in script else original(script, *args)
	_emit_identity_on_wait(session.page)
	result = browser_auth.login_via_cdp(timeout=1)
	assert result["stoken"] == "synthetic-page-stoken"
	assert "__zp_stoken__" not in result["cookies"]


def test_removed_final_stoken_cannot_fall_back_to_early_jar(cdp_session):
	session = cdp_session
	session.cookies["__zp_stoken__"] = "synthetic-early-jar"
	_emit_identity_on_wait(session.page, before_emit=lambda: session.cookies.pop("__zp_stoken__", None))
	with pytest.raises(browser_auth.ChromeSessionImportError):
		browser_auth.login_via_cdp(timeout=1)


@pytest.mark.parametrize("security_page", [False, True])
def test_final_cookie_read_failure_never_returns_earlier_credentials(cdp_session, security_page):
	from boss_agent_cli.api.client import AccountRiskError

	session = cdp_session
	session.cookies["__zp_stoken__"] = "synthetic-early-jar"
	_emit_identity_on_wait(session.page)
	original = session.context.cookies.side_effect
	reads = 0

	def cookies():
		nonlocal reads
		reads += 1
		if reads == 3:
			if security_page:
				session.page.url = "https://www.zhipin.com/web/passport/zp/security.html"
			raise RuntimeError("synthetic final CDP read failure")
		return original()

	session.context.cookies.side_effect = cookies
	with pytest.raises(AccountRiskError if security_page else RuntimeError):
		browser_auth.login_via_cdp(timeout=1)


@pytest.mark.parametrize("has_stoken", [False, True])
def test_security_page_during_final_cookie_read_stops_login(cdp_session, has_stoken):
	from boss_agent_cli.api.client import AccountRiskError

	session = cdp_session
	if has_stoken:
		session.cookies["__zp_stoken__"] = "synthetic-jar-stoken"
	_emit_identity_on_wait(session.page)
	original = session.context.cookies.side_effect
	reads = 0

	def cookies():
		nonlocal reads
		reads += 1
		if reads == 3:
			session.page.url = "https://www.zhipin.com/web/passport/zp/security.html"
		return original()

	session.context.cookies.side_effect = cookies
	with pytest.raises(AccountRiskError):
		browser_auth.login_via_cdp(timeout=1)


@pytest.mark.parametrize("force_cdp", [True, False], ids=["explicit-cdp", "auto-cdp"])
def test_final_cookie_read_risk_is_latched_without_persisting_or_fallback(cdp_session, monkeypatch, tmp_path, force_cdp):
	from boss_agent_cli.api import cdp_risk_lock
	from boss_agent_cli.api.client import AccountRiskError
	from boss_agent_cli.auth.manager import AuthManager

	monkeypatch.setenv("BOSS_AGENT_MACHINE_ID", "synthetic-machine")
	monkeypatch.setattr("boss_agent_cli.auth.manager.extract_cookies", lambda *a, **k: None)
	monkeypatch.setattr("boss_agent_cli.auth.manager.probe_cdp", lambda *a: "ws://localhost/synthetic")
	scan = MagicMock(side_effect=AssertionError("unexpected QR fallback"))
	monkeypatch.setattr("boss_agent_cli.auth.manager.login_via_browser", scan)
	session = cdp_session
	_emit_identity_on_wait(session.page)
	original = session.context.cookies.side_effect
	reads = 0

	def cookies():
		nonlocal reads
		reads += 1
		if reads == 3:
			session.page.url = "https://www.zhipin.com/web/passport/zp/security.html"
		return original()

	session.context.cookies.side_effect = cookies
	manager = AuthManager(tmp_path)
	manager._store.save({"cookies": {"wt2": "synthetic-old-account"}, "stoken": "synthetic-old-stoken"})
	old_token = manager.get_token()
	credential_path = tmp_path / "auth" / "session.enc"
	old_bytes = credential_path.read_bytes()
	with pytest.raises(AccountRiskError) as caught:
		manager.login(timeout=1, force_cdp=force_cdp, cdp_url="http://127.0.0.1:9223")
	assert caught.value.details["risk_lock"]["persisted"] is True
	assert cdp_risk_lock.read_lock(tmp_path).reason == "ACCOUNT_RISK"
	assert manager.get_token() is old_token
	assert credential_path.read_bytes() == old_bytes
	scan.assert_not_called()
	session.context.clear_cookies.assert_not_called()


def test_late_security_page_takes_priority_over_missing_stoken(cdp_session):
	from boss_agent_cli.api.client import AccountRiskError

	session = cdp_session
	_emit_identity_on_wait(session.page, before_emit=lambda: setattr(session.page, "url", "https://www.zhipin.com/web/passport/zp/security.html"))
	with pytest.raises(AccountRiskError):
		browser_auth.login_via_cdp(timeout=1)
