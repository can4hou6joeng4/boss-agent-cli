"""httpx-only 不读取本地凭据（Issue #3226）。

该来源没有浏览器通道，页能力必须在读取凭据之前就 fail-closed：
未登录用户也应得到 ``BROWSER_DISABLED``，而不是先被引导去登录。
"""

import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from click.testing import CliRunner

from boss_agent_cli.api.browser_source import POLICIES, BrowserSourceUnavailable
from boss_agent_cli.api.client import BossClient
from boss_agent_cli.main import cli


def test_httpx_only_policy_never_uses_stored_credentials() -> None:
	policy = POLICIES["httpx-only"]
	assert policy.channels == ()
	assert policy.use_stored_credentials is False


def test_page_capability_does_not_read_credentials(tmp_path: Path) -> None:
	auth = SimpleNamespace(
		data_dir=tmp_path,
		_browser_source="httpx-only",
		_platform="zhipin",
		get_token=MagicMock(side_effect=AssertionError("httpx-only 不该读取本地凭据")),
		force_refresh=MagicMock(),
	)
	client = BossClient(auth, browser_source="httpx-only")

	with pytest.raises(BrowserSourceUnavailable) as caught:
		client.greet("security-id", "job-id")

	assert caught.value.code == "BROWSER_DISABLED"
	auth.get_token.assert_not_called()


def test_cli_greet_with_httpx_only_reports_browser_disabled(tmp_path: Path) -> None:
	"""隔离 data-dir 未登录：页面能力仍按策略承诺报 BROWSER_DISABLED。"""
	result = CliRunner().invoke(
		cli,
		["--json", "--data-dir", str(tmp_path), "--browser-source", "httpx-only", "greet", "sid-x", "job-x"],
	)

	assert result.exit_code == 1, result.output
	body = json.loads(result.stdout)
	assert body["error"]["code"] == "BROWSER_DISABLED"
	assert "auto" in body["error"]["recovery_action"]
