"""`--keep-open-on-risk` 的保留窗口契约（Issue #863）。

命中平台风控 / 安全页后，CLI 自建扫码浏览器默认立即关闭，用户没机会看清
平台提示。这个参数只做一件事：关闭前保留窗口若干秒，不导航、不重试、
不解锁；非交互终端不等待，避免 Agent 或 CI 挂住。
"""

from unittest.mock import MagicMock, PropertyMock, patch

import json

import pytest
from click.testing import CliRunner

from boss_agent_cli.api.client import AccountRiskError
from boss_agent_cli.auth.browser import (
	LOGIN_PAGE_URL,
	MAX_KEEP_OPEN_SECONDS,
	_hold_browser_open_on_risk,
	login_via_browser,
)


def _mock_playwright_context(mock_browser: MagicMock) -> MagicMock:
	mock_chromium = MagicMock()
	mock_chromium.launch.return_value = mock_browser
	mock_playwright = MagicMock()
	mock_playwright.chromium = mock_chromium
	mock_context_manager = MagicMock()
	mock_context_manager.__enter__ = MagicMock(return_value=mock_playwright)
	mock_context_manager.__exit__ = MagicMock(return_value=False)
	return mock_context_manager


def _security_page_after_evaluate() -> MagicMock:
	"""登录页在采集 UA 后才变成安全页，确保风险在登录流程中段命中。"""
	security_url = "https://www.zhipin.com/web/passport/zp/security.html"
	mock_page = MagicMock()
	mock_page.goto.return_value = None
	mock_page.wait_for_load_state.side_effect = Exception("Timeout 3000ms exceeded")
	evaluated = {"done": False}
	mock_page.evaluate.side_effect = lambda _script: (evaluated.update(done=True), "UA")[1]
	type(mock_page).url = PropertyMock(side_effect=lambda: security_url if evaluated["done"] else LOGIN_PAGE_URL)

	mock_context = MagicMock()
	mock_context.new_page.return_value = mock_page
	mock_context.cookies.return_value = [{"name": "wt2", "value": "token", "domain": ".zhipin.com"}]

	mock_browser = MagicMock()
	mock_browser.new_context.return_value = mock_context
	return mock_browser


def test_hold_browser_open_on_risk_waits_only_on_tty(monkeypatch):
	stderr = MagicMock()
	stderr.isatty.return_value = True
	monkeypatch.setattr("sys.stderr", stderr)
	sleeps: list[float] = []
	monkeypatch.setattr("boss_agent_cli.auth.browser.time.sleep", sleeps.append)

	_hold_browser_open_on_risk(5)

	assert sleeps == [5]
	assert stderr.write.called

	stderr.isatty.return_value = False
	_hold_browser_open_on_risk(5)

	assert sleeps == [5], "非交互终端不能等待"


def test_hold_browser_open_on_risk_ignores_zero_and_negative(monkeypatch):
	sleeps: list[float] = []
	monkeypatch.setattr("boss_agent_cli.auth.browser.time.sleep", sleeps.append)

	_hold_browser_open_on_risk(0)
	_hold_browser_open_on_risk(-1)

	assert sleeps == []


def test_hold_browser_open_on_risk_survives_keyboard_interrupt(monkeypatch):
	stderr = MagicMock()
	stderr.isatty.return_value = True
	monkeypatch.setattr("sys.stderr", stderr)

	def _interrupt(_seconds: float) -> None:
		raise KeyboardInterrupt

	monkeypatch.setattr("boss_agent_cli.auth.browser.time.sleep", _interrupt)

	_hold_browser_open_on_risk(30)


@patch("boss_agent_cli.auth.browser.time.sleep", return_value=None)
def test_login_via_browser_holds_window_before_close_on_risk(mock_sleep, monkeypatch):
	mock_browser = _security_page_after_evaluate()
	held: list[tuple[int, bool]] = []
	monkeypatch.setattr(
		"boss_agent_cli.auth.browser._hold_browser_open_on_risk",
		lambda seconds: held.append((seconds, mock_browser.close.called)),
	)

	with patch("boss_agent_cli.auth.browser.sync_playwright", return_value=_mock_playwright_context(mock_browser)):
		with pytest.raises(AccountRiskError):
			login_via_browser(timeout=2, platform="zhipin", keep_open_on_risk=7)

	assert held == [(7, False)], "保留窗口必须发生在关闭浏览器之前"
	assert mock_browser.close.call_count == 1


@patch("boss_agent_cli.auth.browser.time.sleep", return_value=None)
def test_login_via_browser_does_not_hold_by_default(mock_sleep, monkeypatch):
	mock_browser = _security_page_after_evaluate()
	held: list[int] = []
	monkeypatch.setattr(
		"boss_agent_cli.auth.browser._hold_browser_open_on_risk",
		lambda seconds: held.append(seconds),
	)

	with patch("boss_agent_cli.auth.browser.sync_playwright", return_value=_mock_playwright_context(mock_browser)):
		with pytest.raises(AccountRiskError):
			login_via_browser(timeout=2, platform="zhipin")

	assert held == [0]


@pytest.mark.parametrize("value", [MAX_KEEP_OPEN_SECONDS + 1, -1, True, "5", None])
def test_login_via_browser_rejects_invalid_keep_open(value):
	with pytest.raises(ValueError, match="keep_open_on_risk"):
		login_via_browser(keep_open_on_risk=value)


@patch("boss_agent_cli.auth.manager.TokenStore")
@patch("boss_agent_cli.auth.manager.login_via_browser")
@patch("boss_agent_cli.auth.manager.login_via_cdp")
@patch("boss_agent_cli.auth.manager.probe_cdp")
@patch("boss_agent_cli.auth.manager.extract_cookies")
def test_auth_manager_login_forwards_keep_open_on_risk(
	mock_extract,
	mock_probe_cdp,
	mock_login_via_cdp,
	mock_login_via_browser,
	mock_store_cls,
	tmp_path,
):
	mock_store_cls.return_value = MagicMock()
	mock_extract.return_value = None
	mock_probe_cdp.return_value = None
	mock_login_via_browser.side_effect = AccountRiskError("命中安全页")

	from boss_agent_cli.auth.manager import AuthManager

	manager = AuthManager(tmp_path)

	with pytest.raises(AccountRiskError):
		manager.login(timeout=5, keep_open_on_risk=9)

	mock_login_via_browser.assert_called_once_with(timeout=5, platform="zhipin", keep_open_on_risk=9)
	mock_login_via_cdp.assert_not_called()


@patch("boss_agent_cli.auth.manager.login_via_browser")
def test_auth_manager_login_rejects_out_of_range_keep_open(mock_login_via_browser, tmp_path):
	from boss_agent_cli.auth.manager import AuthManager

	manager = AuthManager(tmp_path)

	with pytest.raises(ValueError, match="keep_open_on_risk"):
		manager.login(keep_open_on_risk=MAX_KEEP_OPEN_SECONDS + 1)

	mock_login_via_browser.assert_not_called()


def test_login_cli_rejects_out_of_range_keep_open(tmp_path):
	from boss_agent_cli.main import cli

	runner = CliRunner()
	result = runner.invoke(
		cli,
		["login", "--keep-open-on-risk", str(MAX_KEEP_OPEN_SECONDS + 1), "--data-dir", str(tmp_path)],
	)

	assert result.exit_code == 1
	payload = json.loads(result.stdout)
	assert payload["ok"] is False
	assert payload["error"]["code"] == "INVALID_PARAM"
