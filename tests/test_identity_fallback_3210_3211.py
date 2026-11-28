"""职位 ID 归一与联系人查找翻页终止的漂移值口径（Issue #3210 / #3211）。

- #3210：重复页遇到非布尔 `hasMore`（1 / "true" / 缺失）时不能把遍历失败报成
  确定的「联系人不存在」。
- #3211：JobItem / JobDetail 的 `encryptJobId` 与去重器共用 `usable_job_id`
  口径；数值型 ID 参与去重，布尔 / 0 / 浮点 / 空白不产生伪身份。
"""

from __future__ import annotations

from typing import Any

import pytest

from boss_agent_cli.api.models import JobDetail, JobItem, usable_job_id
from boss_agent_cli.services.contact_lookup import FriendLookupLimitExceeded, find_friend
from boss_agent_cli.services.job_identity import deduplicate_job_result

_UNUSABLE_IDS = [True, False, 0, 4.5, float("nan"), float("inf"), float("-inf"), "", "  ", {}, []]


@pytest.mark.parametrize("value", _UNUSABLE_IDS)
def test_job_item_rejects_drifted_encrypt_job_id(value: object) -> None:
	item = JobItem.from_api({"encryptJobId": value, "jobName": "A"})

	assert item.job_id == ""
	assert item.job_url == ""


@pytest.mark.parametrize(("value", "expected"), [("abc", "abc"), (" abc ", "abc"), (123, "123")])
def test_job_item_keeps_usable_encrypt_job_id(value: object, expected: str) -> None:
	item = JobItem.from_api({"encryptJobId": value})

	assert item.job_id == expected
	assert item.job_url == f"https://www.zhipin.com/job_detail/{expected}.html"


@pytest.mark.parametrize("value", _UNUSABLE_IDS)
def test_job_detail_rejects_drifted_encrypt_job_id(value: object) -> None:
	detail = JobDetail.from_api({"jobInfo": {"encryptJobId": value}})

	assert detail.job_id == ""


@pytest.mark.parametrize(("value", "expected"), [("abc", "abc"), (123, "123")])
def test_job_detail_keeps_usable_encrypt_job_id(value: object, expected: str) -> None:
	detail = JobDetail.from_api({"jobInfo": {"encryptJobId": value}})

	assert detail.job_id == expected


def test_numeric_encrypt_job_id_is_deduplicated() -> None:
	items = [{"encryptJobId": 123}, {"encryptJobId": 123}]

	assert len(deduplicate_job_result(items)) == 1


def test_numeric_and_string_ids_share_one_identity() -> None:
	items = [{"encryptJobId": 123}, {"encryptJobId": "123"}, {"encryptJobId": " 123 "}]

	assert len(deduplicate_job_result(items)) == 1


@pytest.mark.parametrize("value", [True, 0, 4.5, "", "  ", {}, []])
def test_drifted_encrypt_job_id_does_not_become_a_dedupe_key(value: object) -> None:
	items = [{"encryptJobId": value}, {"encryptJobId": value}]

	assert len(deduplicate_job_result(items)) == 2
	assert usable_job_id(value) == ""


def test_unusable_job_id_still_falls_back_to_encrypt_job_id() -> None:
	items = [{"job_id": True, "encryptJobId": "a"}, {"job_id": "  ", "encryptJobId": "a"}]

	assert len(deduplicate_job_result(items)) == 1


class _Platform:
	def __init__(self, pages: list[dict[str, Any]]) -> None:
		self.pages = pages
		self.calls: list[int] = []

	def friend_list(self, *, page: int) -> dict[str, int]:
		self.calls.append(page)
		return {"page": page}

	def is_success(self, resp: dict[str, int]) -> bool:
		return True

	def unwrap_data(self, resp: dict[str, int]) -> dict[str, Any]:
		return self.pages[min(resp["page"], len(self.pages)) - 1]


def _page(uid: str, *, has_more: object) -> dict[str, Any]:
	return {"result": [{"uid": uid, "securityId": "sid", "encryptJobId": "j1"}], "hasMore": has_more}


@pytest.mark.parametrize("has_more", [True, 1, "true", None], ids=["true", "int1", "str", "missing"])
def test_repeated_page_with_unproven_end_does_not_claim_not_found(has_more: object) -> None:
	platform = _Platform([_page("u1", has_more=has_more), _page("u1", has_more=has_more)])

	with pytest.raises(FriendLookupLimitExceeded, match="重复页"):
		find_friend(platform, "nope", max_pages=5)


def test_repeated_page_with_explicit_false_still_reports_not_found() -> None:
	platform = _Platform([_page("u1", has_more=True), _page("u1", has_more=False)])

	assert find_friend(platform, "nope", max_pages=5) == (None, None)
