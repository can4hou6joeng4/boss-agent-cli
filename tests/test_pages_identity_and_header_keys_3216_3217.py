"""沟通列表聚合的职位身份与端点配置的 header 键校验（Issue #3216 / #3217）。

- #3216：数字型 `encryptJobId` 与 `usable_job_id` 同口径，不同数字职位不能被
  合并丢行。
- #3217：`default_headers` 的键与 lookups 同口径，损坏 YAML 在导入期报
  ValueError，而不是首次请求时 AttributeError。
"""

from __future__ import annotations

from typing import Any

import pytest

from boss_agent_cli.api.endpoints_loader import _parse_api_spec
from boss_agent_cli.services.friend_list_pages import (
	_row_identity,
	collect_friend_list_items,
	collect_friend_list_page,
)


def _uid_row(job_id: object, uid: object = 10001) -> dict[str, Any]:
	return {"uid": uid, "securityId": f"sid-{job_id}", "encryptJobId": job_id}


def test_row_identity_uses_numeric_job_ids() -> None:
	assert _row_identity(_uid_row(111)) == ("10001", "111")
	assert _row_identity(_uid_row(222)) == ("10001", "222")
	assert _row_identity(_uid_row(111)) != _row_identity(_uid_row(222))


@pytest.mark.parametrize("job_id", [True, 0, 4.5, "", "  ", {}, []])
def test_row_identity_falls_back_to_uid_for_unusable_job_ids(job_id: object) -> None:
	assert _row_identity(_uid_row(job_id)) == ("10001", "")


class _Platform:
	def __init__(self, pages: dict[int, list[dict[str, Any]]]) -> None:
		self.pages = pages
		self.calls: list[int] = []

	def friend_list(self, *, page: int = 1) -> dict[str, Any]:
		self.calls.append(page)
		return {
			"zpData": {
				"result": self.pages.get(page, []),
				"hasMore": page < max(self.pages),
			}
		}

	def is_success(self, resp: dict[str, Any]) -> bool:
		return True

	def unwrap_data(self, resp: dict[str, Any]) -> dict[str, Any]:
		return resp["zpData"]


def test_distinct_numeric_job_ids_are_not_merged() -> None:
	platform = _Platform({1: [_uid_row(111), _uid_row(222)]})

	items, error, _, _ = collect_friend_list_page(platform)

	assert error is None
	assert [item["encryptJobId"] for item in items] == [111, 222]


def test_same_numeric_job_id_is_deduplicated() -> None:
	platform = _Platform({1: [_uid_row(111), _uid_row(111)]})

	items, error = collect_friend_list_items(platform)

	assert error is None
	assert len(items) == 1


def test_numeric_and_string_ids_share_one_identity() -> None:
	platform = _Platform({1: [_uid_row(111), _uid_row("111")]})

	items, error = collect_friend_list_items(platform)

	assert error is None
	assert len(items) == 1


def _raw_spec(**overrides: Any) -> dict[str, Any]:
	raw: dict[str, Any] = {"base_url": "https://www.zhipin.com"}
	raw.update(overrides)
	return raw


@pytest.mark.parametrize("key", [1234, True, None, ""], ids=["int", "bool", "none", "empty"])
def test_default_headers_rejects_unusable_keys(key: object) -> None:
	with pytest.raises(ValueError, match="default_headers 的键"):
		_parse_api_spec(_raw_spec(default_headers={key: "x"}), "boss.yaml")


def test_default_headers_accepts_text_keys() -> None:
	spec = _parse_api_spec(_raw_spec(default_headers={"User-Agent": "x"}), "boss.yaml")

	assert spec.default_headers["User-Agent"] == "x"
	assert spec.default_headers["Origin"] == "https://www.zhipin.com"
