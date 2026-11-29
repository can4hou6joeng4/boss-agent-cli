"""Issue #3373：本地 IO 错误不能被消息里的路径风控词升级成 LOGIN_RISK_CONTROL。"""

from __future__ import annotations

import click
import pytest

from boss_agent_cli.commands._login_errors import classify_login_error


def _classify(exc: Exception, tmp_path) -> dict:
	ctx = click.Context(click.Command("login"), obj={"platform": "zhipin", "data_dir": tmp_path})
	return classify_login_error(exc, ctx)


@pytest.mark.parametrize(
	"exc",
	[
		PermissionError(13, "Permission denied", "/tmp/risk-test/auth/token.enc"),
		FileNotFoundError(2, "No such file or directory", "/home/u/projects/risk-analysis/data"),
		PermissionError(13, "Permission denied", "/tmp/verify.html/auth"),
		OSError(28, "No space left on device: /srv/security.html/cache"),
	],
)
def test_local_io_error_with_risk_path_stays_local_io(tmp_path, exc):
	payload = _classify(exc, tmp_path)
	assert payload["code"] == "LOCAL_IO_ERROR"
	assert "Permission denied" in payload["message"] or "No such file or directory" in payload["message"] or "No space left" in payload["message"]


def test_risk_text_on_value_error_still_wins(tmp_path):
	payload = _classify(ValueError("navigation failed on security.html"), tmp_path)
	assert payload["code"] == "LOGIN_RISK_CONTROL"
	assert payload["recoverable"] is False
