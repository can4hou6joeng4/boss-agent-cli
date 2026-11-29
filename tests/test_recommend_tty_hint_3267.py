"""Issue #3267：recommend 的翻页提示必须同时到达 TTY 与 JSON 信封。"""

import json
from pathlib import Path
from typing import Any
from unittest.mock import patch

from click.testing import CliRunner

from boss_agent_cli.main import cli


class _Platform:
	def __enter__(self) -> "_Platform":
		return self

	def __exit__(self, *args: Any) -> None:
		return None

	def recommend_jobs(self, page: int) -> dict[str, Any]:
		return {
			"code": 0,
			"zpData": {
				"page": 2,
				"hasMore": True,
				"jobList": [{"encryptJobId": "j1", "securityId": "s1", "jobName": "岗位"}],
			},
		}

	def is_success(self, response: dict[str, Any]) -> bool:
		return response["code"] == 0

	def unwrap_data(self, response: dict[str, Any]) -> Any:
		return response["zpData"]

	def parse_error(self, response: dict[str, Any]) -> tuple[str, str]:
		return ("UNKNOWN", "m")


def _invoke(tmp_path: Path, *, json_mode: bool) -> Any:
	with (
		patch("boss_agent_cli.commands.recommend.AuthManager"),
		patch("boss_agent_cli.commands.recommend.get_platform_instance", return_value=_Platform()),
		patch("boss_agent_cli.display.is_json_mode", return_value=json_mode),
	):
		return CliRunner().invoke(cli, ["--data-dir", str(tmp_path), "recommend", "--page", "2"])


def test_tty_renders_next_page_hint(tmp_path: Path) -> None:
	result = _invoke(tmp_path, json_mode=False)

	assert result.exit_code == 0, result.stderr
	assert "more:" in result.stderr
	assert "recommend --page 3" in result.stderr


def test_json_envelope_keeps_next_page_action(tmp_path: Path) -> None:
	result = _invoke(tmp_path, json_mode=True)
	payload = json.loads(result.stdout)

	assert payload["pagination"]["has_more"] is True
	assert any("--page 3" in action for action in payload["hints"]["next_actions"])
