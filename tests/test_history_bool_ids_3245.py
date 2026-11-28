"""Issue #3245：浏览历史的标识符不接受 bool / 浮点 / 空白串。"""

import json
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

from click.testing import CliRunner

from boss_agent_cli.api.models import JobItem
from boss_agent_cli.commands.history import _normalize_history_job
from boss_agent_cli.main import cli


def _fake_platform(payload: dict[str, Any]) -> MagicMock:
	platform = MagicMock()
	platform.__enter__.return_value = platform
	platform.is_success.return_value = True
	platform.unwrap_data.side_effect = lambda raw: raw["zpData"]
	platform.job_history.return_value = {"zpData": payload}
	return platform


def _item(raw: dict[str, Any]) -> dict[str, Any]:
	return JobItem.from_api(_normalize_history_job(raw)).to_dict()


def test_bool_and_float_ids_are_missing() -> None:
	item = _item({"encryptJobId": "j1", "securityId": True, "lid": 4.5, "jobName": "Python"})

	assert item["job_id"] == "j1"
	assert item["security_id"] == ""
	assert item["lid"] == ""


def test_blank_and_nonzero_integer_ids_follow_usable_job_id() -> None:
	item = _item({"encryptJobId": 42, "securityId": "  ", "lid": 37})

	assert item["job_id"] == "42"
	assert item["security_id"] == ""
	assert item["lid"] == "37"


def test_legal_string_ids_survive_normalization() -> None:
	item = _item({"encryptJobId": "enc", "securityId": "sec", "lid": "123"})

	assert item["job_id"] == "enc"
	assert item["security_id"] == "sec"
	assert item["lid"] == "123"


def test_history_envelope_never_exposes_bool_ids(tmp_path: Path) -> None:
	platform = _fake_platform(
		{
			"hasMore": False,
			"jobList": [{"encryptJobId": "j1", "securityId": True, "lid": False, "jobName": "Python"}],
		}
	)
	with patch("boss_agent_cli.commands.history.AuthManager"), patch(
		"boss_agent_cli.commands.history.get_platform_instance", return_value=platform
	):
		result = CliRunner().invoke(cli, ["--json", "--data-dir", str(tmp_path), "history"])

	assert result.exit_code == 0, result.output
	payload = json.loads(result.stdout)
	assert payload["data"][0]["security_id"] == ""
	assert payload["data"][0]["lid"] == ""
	assert "True" not in result.stdout
	assert "False" not in result.stdout
