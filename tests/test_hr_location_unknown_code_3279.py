"""无明确失败码的工作地点写响应必须保留预约（Issue #3279）。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

from click.testing import CliRunner

from boss_agent_cli.cache.store import CacheStore
from boss_agent_cli.main import cli
from boss_agent_cli.platforms.zhipin_recruiter import BossRecruiterPlatform

FRIEND_ID = 10001


def _platform(response: dict[str, Any]) -> MagicMock:
	platform = MagicMock()
	real = BossRecruiterPlatform(MagicMock())
	platform.is_success.side_effect = real.is_success
	platform.parse_error.side_effect = real.parse_error
	platform.unwrap_data.side_effect = real.unwrap_data
	platform.friend_detail.return_value = {
		"code": 0,
		"zpData": {"friendList": [{
			"uid": FRIEND_ID,
			"securityId": "conversation-security",
			"jobId": 5566,
			"jobName": "后端工程师",
			"name": "测试候选人",
		}]},
	}
	platform.send_job_location.return_value = response
	return platform


def _invoke(data_dir: Path, platform: MagicMock) -> Any:
	with (
		patch("boss_agent_cli.commands.recruiter.location.AuthManager"),
		patch(
			"boss_agent_cli.commands.recruiter.location.get_recruiter_platform_instance"
		) as factory,
	):
		factory.return_value.__enter__.return_value = platform
		return CliRunner().invoke(
			cli, ["--data-dir", str(data_dir), "--json", "hr", "location", str(FRIEND_ID), "--yes"]
		)


def _pending(data_dir: Path) -> Any:
	with CacheStore(data_dir / "cache" / "boss_agent.db") as cache:
		return cache.location_send_status(FRIEND_ID)


def test_missing_failure_code_keeps_pending_and_blocks_second_send(tmp_path: Path) -> None:
	first_platform = _platform({"code": None})
	first = _invoke(tmp_path, first_platform)
	first_envelope = json.loads(first.stdout)
	assert first.exit_code == 1, first.stdout
	assert first_envelope["error"]["code"] == "LOCATION_RESULT_UNKNOWN"
	assert first_platform.send_job_location.call_count == 1
	assert _pending(tmp_path) == "pending"

	second_platform = _platform({"code": 0})
	second = _invoke(tmp_path, second_platform)
	assert second.exit_code == 1, second.stdout
	assert json.loads(second.stdout)["error"]["code"] == "LOCATION_RESULT_UNKNOWN"
	second_platform.send_job_location.assert_not_called()


def test_explicit_business_failure_still_releases_claim(tmp_path: Path) -> None:
	platform = _platform({"code": 1, "message": "发送失败"})
	result = _invoke(tmp_path, platform)
	assert result.exit_code == 1, result.stdout
	assert json.loads(result.stdout)["error"]["code"] == "UNKNOWN"
	with CacheStore(tmp_path / "cache" / "boss_agent.db") as cache:
		assert cache.claim_location_send(FRIEND_ID) is None
