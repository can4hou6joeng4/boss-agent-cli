"""Issue #3232 / #3233：推荐顶层列表不丢页，重复页未知 hasMore 算截断。"""

from __future__ import annotations

import json
from typing import Any
from unittest.mock import patch

import pytest
from click.testing import CliRunner

from boss_agent_cli.main import cli
from boss_agent_cli.services.friend_list_pages import collect_friend_list_page

_JOB = {
	"encryptJobId": "job-x",
	"securityId": "sid-x",
	"lid": "lid-x",
	"jobName": "测试工程师",
	"salaryDesc": "20-30K",
	"cityName": "上海",
}


class _RecommendPlatform:
	def __init__(self, payload: Any) -> None:
		self.payload = payload

	def __enter__(self) -> "_RecommendPlatform":
		return self

	def __exit__(self, *args: object) -> None:
		return None

	def recommend_jobs(self, *, page: int) -> dict[str, Any]:
		return {"code": 0, "zpData": self.payload}

	@staticmethod
	def is_success(response: dict[str, Any]) -> bool:
		return response.get("code") == 0

	@staticmethod
	def unwrap_data(response: dict[str, Any]) -> Any:
		return response.get("zpData")


def _recommend(tmp_path: Any, payload: Any) -> dict[str, Any]:
	with patch("boss_agent_cli.commands.recommend.AuthManager"), patch(
		"boss_agent_cli.commands.recommend.get_platform_instance", return_value=_RecommendPlatform(payload)
	), patch("boss_agent_cli.commands.recommend.CacheStore") as cache, patch(
		"boss_agent_cli.commands.recommend.try_save_index", return_value=False
	):
		cache.return_value.__enter__.return_value.is_greeted.return_value = False
		result = CliRunner().invoke(cli, ["--json", "--data-dir", str(tmp_path), "recommend"])

	assert result.exit_code == 0, result.output
	return json.loads(result.stdout)


def test_recommend_renders_top_level_list_payload(tmp_path: Any) -> None:
	envelope = _recommend(tmp_path, [_JOB])

	assert envelope["ok"] is True
	assert len(envelope["data"]) == 1
	assert envelope["data"][0]["title"] == "测试工程师"
	# total 与实际渲染行数同源（#3037）。
	assert envelope["pagination"]["total"] == 1


@pytest.mark.parametrize("payload", [None, "oops", ["oops"], 7, True])
def test_recommend_still_treats_non_object_rows_as_empty(tmp_path: Any, payload: Any) -> None:
	envelope = _recommend(tmp_path, payload)

	assert envelope["ok"] is True
	assert envelope["data"] == []
	assert envelope["pagination"]["total"] == 0


_MISSING = object()


class _RepeatPlatform:
	"""前两页返回同一联系人（securityId 每页轮换），第二页 hasMore 可指定。"""

	def __init__(self, second_has_more: Any) -> None:
		self.second_has_more = second_has_more
		self.calls: list[int] = []

	def friend_list(self, *, page: int = 1) -> dict[str, Any]:
		self.calls.append(page)
		item = {"uid": "contact-a", "securityId": f"sid_req{len(self.calls)}", "encryptJobId": "job-a"}
		payload: dict[str, Any] = {"result": [item]}
		if page == 1:
			payload["hasMore"] = True
		elif self.second_has_more is not _MISSING:
			payload["hasMore"] = self.second_has_more
		return {"code": 0, "zpData": payload}

	@staticmethod
	def is_success(response: dict[str, Any]) -> bool:
		return response.get("code") == 0

	@staticmethod
	def unwrap_data(response: dict[str, Any]) -> Any:
		return response.get("zpData")


@pytest.mark.parametrize(
	("second_has_more", "expected_truncated"),
	[
		(_MISSING, True),
		(None, True),
		("true", True),
		(1, True),
		(True, True),
		(False, False),
	],
)
def test_duplicate_page_without_explicit_false_is_truncated(
	second_has_more: Any, expected_truncated: bool
) -> None:
	platform = _RepeatPlatform(second_has_more)

	items, error, pages_scanned, truncated = collect_friend_list_page(platform)

	assert error is None
	assert platform.calls == [1, 2]
	assert pages_scanned == 2
	assert len(items) == 1
	assert truncated is expected_truncated
