"""doctor 代理终止条件与 config 旧键 / 目录链接边界（Issue #3310–#3312）。"""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import MagicMock, patch

from click.testing import CliRunner

from boss_agent_cli.api.proxy import ProxyConfigurationError
from boss_agent_cli.main import cli


def _invoke(tmp_path: Path, *args: str):
	return CliRunner().invoke(cli, ["--data-dir", str(tmp_path), "--json", *args])


def _run_doctor_with_bad_proxy(tmp_path: Path):
	paths = {
		"auth": "boss_agent_cli.commands.doctor.AuthManager",
		"cdp": "boss_agent_cli.commands.doctor.probe_cdp",
		"httpx": "boss_agent_cli.commands.doctor.httpx.get",
		"cookie": "boss_agent_cli.commands.doctor.extract_cookies",
	}
	with (
		patch(paths["auth"]) as mock_auth,
		patch(paths["cdp"]) as mock_cdp,
		patch(paths["httpx"]) as mock_httpx,
		patch(paths["cookie"]) as mock_cookie,
		patch("boss_agent_cli.commands._doctor_checks.get_platform_instance") as mock_platform_cls,
		patch("boss_agent_cli.commands._doctor_checks.get_recruiter_platform_instance") as mock_recruiter_cls,
	):
		mock_auth.return_value.check_status.return_value = {"cookies": {"wt2": "tok", "wbg": "1", "zp_at": "1"}, "stoken": "st"}
		mock_cdp.return_value = None
		mock_cookie.return_value = None
		mock_httpx.return_value = MagicMock(status_code=200)
		mock_platform_cls.side_effect = ProxyConfigurationError("HTTPS_PROXY")

		result = _invoke(tmp_path, "doctor", "--live-probe")
		return result, mock_recruiter_cls


def test_doctor_bad_proxy_stops_live_probe_suggestions_and_second_identity(tmp_path: Path) -> None:
	result, recruiter_cls = _run_doctor_with_bad_proxy(tmp_path)

	assert result.exit_code == 0, result.output
	payload = json.loads(result.output)
	assert payload["data"]["live_probe_risk"] is None
	assert all("--live" not in action for action in payload["hints"]["next_actions"])
	assert all("status --live" not in action for action in payload["hints"]["operator_actions"])
	assert any("代理" in action for action in payload["hints"]["operator_actions"])
	recruiter_cls.assert_not_called()

	checks = {item["name"]: item for item in payload["data"]["checks"]}
	assert checks["candidate_live_user_info"]["status"] == "warn"
	assert "代理配置无效" in checks["candidate_live_user_info"]["detail"]
	assert "未继续" in checks["recruiter_live_read"]["detail"]


def test_config_set_low_risk_mode_points_at_replacement(tmp_path: Path) -> None:
	result = _invoke(tmp_path, "config", "set", "low_risk_mode", "false")

	assert result.exit_code == 1, result.output
	payload = json.loads(result.output)
	assert payload["error"]["code"] == "INVALID_PARAM"
	assert "operating_mode" in payload["error"]["recovery_action"]
	assert any("config set operating_mode" in action for action in payload["hints"]["next_actions"])


def test_config_set_request_budget_dir_accepts_symlink_to_directory(tmp_path: Path) -> None:
	target = tmp_path / "budget-target"
	target.mkdir()
	link = tmp_path / "budget-link"
	link.symlink_to(target, target_is_directory=True)

	result = _invoke(tmp_path, "config", "set", "request_budget_dir", str(link))

	assert result.exit_code == 0, result.output
	assert json.loads((tmp_path / "config.json").read_text(encoding="utf-8"))["request_budget_dir"] == str(link)


def test_config_set_request_budget_dir_still_rejects_symlink_to_file(tmp_path: Path) -> None:
	target = tmp_path / "not-a-dir"
	target.write_text("data", encoding="utf-8")
	link = tmp_path / "budget-link"
	link.symlink_to(target)

	result = _invoke(tmp_path, "config", "set", "request_budget_dir", str(link))

	assert result.exit_code == 1, result.output
	assert json.loads(result.output)["error"]["code"] == "INVALID_PARAM"
	config_file = tmp_path / "config.json"
	assert not config_file.exists() or "request_budget_dir" not in json.loads(config_file.read_text(encoding="utf-8"))
