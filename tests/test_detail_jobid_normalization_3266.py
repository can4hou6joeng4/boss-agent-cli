"""Issue #3266：detail 的显式 job_id 必须与其他入口同口径归一。"""

import json
from pathlib import Path
from typing import Any
from unittest.mock import patch

from click.testing import CliRunner

from boss_agent_cli.cache.store import CacheStore
from boss_agent_cli.main import cli


class _Platform:
	def __init__(self) -> None:
		self.detail_job_ids: list[str] = []

	def __enter__(self) -> "_Platform":
		return self

	def __exit__(self, *args: Any) -> None:
		return None

	def job_detail(self, job_id: str) -> dict[str, Any]:
		self.detail_job_ids.append(job_id)
		return {
			"code": 0,
			"zpData": {"jobInfo": {"jobName": "岗位"}, "bossInfo": {}, "brandComInfo": {}},
		}

	def job_card(self, *args: Any) -> dict[str, Any]:
		return {"code": 0, "zpData": {"jobCard": {}}}

	def is_success(self, response: dict[str, Any]) -> bool:
		return response["code"] == 0

	def unwrap_data(self, response: dict[str, Any]) -> Any:
		return response["zpData"]

	def parse_error(self, response: dict[str, Any]) -> tuple[str, str]:
		return ("UNKNOWN", "m")


def _invoke(tmp_path: Path, job_id: str) -> tuple[dict[str, Any], _Platform]:
	data_dir = tmp_path / "data"
	with CacheStore(data_dir / "cache" / "boss_agent.db") as store:
		store.record_greet("s0", "cached-id", account="acct")
	platform = _Platform()
	with (
		patch("boss_agent_cli.commands.detail.AuthManager") as auth,
		patch("boss_agent_cli.commands.detail.get_platform_instance", return_value=platform),
	):
		auth.return_value.account_fingerprint.return_value = "acct"
		result = CliRunner().invoke(
			cli, ["--json", "--data-dir", str(data_dir), "detail", "s0", "--job-id", job_id]
		)
	assert result.exit_code == 0, result.output
	return json.loads(result.stdout), platform


def test_explicit_whitespace_job_id_is_normalized(tmp_path: Path) -> None:
	payload, platform = _invoke(tmp_path, " cached-id ")

	assert payload["data"]["job_id"] == "cached-id"
	assert payload["data"]["greeted"] is True
	assert platform.detail_job_ids == ["cached-id"]


def test_canonical_job_id_keeps_existing_behavior(tmp_path: Path) -> None:
	payload, platform = _invoke(tmp_path, "cached-id")

	assert payload["data"]["job_id"] == "cached-id"
	assert payload["data"]["greeted"] is True
	assert platform.detail_job_ids == ["cached-id"]
