"""Issue #3323：浏览器兜底详情必须按卡片稳定 job_id 查询招呼态。"""

from pathlib import Path
from typing import Any

from boss_agent_cli.cache.store import CacheStore
from boss_agent_cli.commands.detail import _detail_via_browser, _detail_via_httpx


class _Platform:
	def job_card(self, security_id: str, lid: str) -> dict[str, Any]:
		return {"code": 0, "zpData": {"jobCard": {"encryptJobId": "enc-A", "jobName": "职位A"}}}

	def job_detail(self, job_id: str) -> dict[str, Any]:
		return {
			"code": 0,
			"zpData": {
				"jobInfo": {"encryptJobId": "enc-A", "jobName": "职位A"},
				"bossInfo": {},
				"brandComInfo": {},
			},
		}

	def parse_error(self, response: dict[str, Any]) -> tuple[str, str]:
		return "UNKNOWN", "error"

	def is_success(self, response: dict[str, Any]) -> bool:
		return response["code"] == 0

	def unwrap_data(self, response: dict[str, Any]) -> Any:
		return response["zpData"]


def test_http_detail_uses_response_job_id_for_greeted(tmp_path: Path) -> None:
	data_dir = tmp_path / "data"
	with CacheStore(data_dir / "cache" / "boss_agent.db") as cache:
		cache.record_greet("SEC-NOW", "enc-A", account="acct")

	result, error = _detail_via_httpx(
		_Platform(), "SEC-NOW", "job-input", data_dir, account="acct"
	)

	assert error is None
	assert result is not None
	assert result["job_id"] == "enc-A"
	assert result["greeted"] is True


def test_browser_detail_uses_card_job_id_for_greeted(tmp_path: Path) -> None:
	data_dir = tmp_path / "data"
	with CacheStore(data_dir / "cache" / "boss_agent.db") as cache:
		cache.record_greet("SEC-OLD", "enc-A", account="acct")

	result, error = _detail_via_browser(
		_Platform(), "SEC-NOW", "", data_dir, job_id="", account="acct"
	)

	assert error is None
	assert result is not None
	assert result["job_id"] == "enc-A"
	assert result["greeted"] is True
