"""职位 ID 归一：漂移的 encryptJobId 不能变成伪身份、布尔列表元素用 JSON 字面量（Issue #3202）。"""

import pytest

from boss_agent_cli.pipeline_state import build_pipeline_items
from boss_agent_cli.services.job_card import build_job_from_card, text_items

_UNUSABLE = [True, False, 0, 4.5, "", "  ", float("nan"), float("inf"), float("-inf"), {}, []]


@pytest.mark.parametrize("value", _UNUSABLE)
def test_job_card_rejects_unusable_encrypt_job_id(value: object) -> None:
	card = {"encryptJobId": value}

	assert build_job_from_card(card, security_id="s", greeted=False)["job_id"] == ""


@pytest.mark.parametrize(("value", "expected"), [("abc", "abc"), (" abc ", "abc"), (123, "123")])
def test_job_card_keeps_usable_encrypt_job_id(value: object, expected: str) -> None:
	card = {"encryptJobId": value}

	assert build_job_from_card(card, security_id="s", greeted=False)["job_id"] == expected


@pytest.mark.parametrize("value", [True, False, 0, 4.5, "   ", None, {}, []])
def test_pipeline_rejects_unusable_encrypt_job_id(value: object) -> None:
	chats = build_pipeline_items(
		chat_items=[{"encryptJobId": value, "securityId": "s"}],
		interview_items=[],
		now_ts_ms=0,
	)
	assert chats[0]["job_id"] == ""

	interviews = build_pipeline_items(
		chat_items=[],
		interview_items=[{"encryptJobId": value, "securityId": "s"}],
		now_ts_ms=0,
	)
	assert interviews[0]["job_id"] == ""


def test_pipeline_keeps_usable_encrypt_job_id() -> None:
	items = build_pipeline_items(
		chat_items=[{"encryptJobId": "jobA", "securityId": "s"}],
		interview_items=[],
		now_ts_ms=0,
	)

	assert items[0]["job_id"] == "jobA"


def test_bool_list_items_use_json_literals() -> None:
	assert text_items({"jobLabels": [True, False, 0]}, "jobLabels") == ["true", "false", "0"]


def test_job_card_bool_labels_use_json_literals() -> None:
	card = {"jobLabels": [True, False]}

	assert build_job_from_card(card, security_id="s", greeted=False)["skills"] == ["true", "false"]
