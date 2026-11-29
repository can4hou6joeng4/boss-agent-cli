"""Issue #3323 同形态检查：show 的浏览器卡片也要用稳定 job_id 查招呼态。"""

import json
from pathlib import Path
from typing import Any
from unittest.mock import patch

from click.testing import CliRunner

from boss_agent_cli.cache.store import CacheStore
from boss_agent_cli.index_cache import save_index
from boss_agent_cli.main import cli


class _Platform:
	def __enter__(self) -> "_Platform":
		return self

	def __exit__(self, *args: Any) -> None:
		return None

	def job_card(self, security_id: str, lid: str) -> dict[str, Any]:
		return {"code": 0, "zpData": {"jobCard": {"encryptJobId": "enc-A", "jobName": "职位A"}}}

	def is_success(self, response: dict[str, Any]) -> bool:
		return response["code"] == 0

	def unwrap_data(self, response: dict[str, Any]) -> Any:
		return response["zpData"]


def test_show_browser_uses_card_job_id_for_greeted(tmp_path: Path) -> None:
	data_dir = tmp_path / "data"
	save_index(data_dir, [{"security_id": "SEC-NOW", "job_id": "", "lid": ""}], source="search")
	with CacheStore(data_dir / "cache" / "boss_agent.db") as cache:
		cache.record_greet("SEC-OLD", "enc-A", account="acct")

	with (
		patch("boss_agent_cli.commands.show.AuthManager") as auth,
		patch("boss_agent_cli.commands.show.get_platform_instance", return_value=_Platform()),
	):
		auth.return_value.account_fingerprint.return_value = "acct"
		result = CliRunner().invoke(cli, ["--data-dir", str(data_dir), "--json", "show", "1"])

	assert result.exit_code == 0, result.output
	payload = json.loads(result.output)
	assert payload["data"]["job_id"] == "enc-A"
	assert payload["data"]["greeted"] is True
