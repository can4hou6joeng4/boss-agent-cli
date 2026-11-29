"""Issue #3355：职位卡片标签字符串与空白 lid 回退。"""

from __future__ import annotations

from boss_agent_cli.services.job_card import build_job_from_card, text_items


def test_text_items_accepts_single_string() -> None:
	assert text_items({"jobLabels": "Golang"}, "jobLabels") == ["Golang"]
	assert text_items({"jobLabels": ""}, "jobLabels") == []
	assert text_items({"jobLabels": {"bad": "container"}}, "jobLabels") == []


def test_build_job_from_card_keeps_string_label() -> None:
	card = {"encryptJobId": "j", "jobLabels": "Golang"}

	assert build_job_from_card(card, security_id="s", greeted=False)["skills"] == ["Golang"]


def test_blank_lid_falls_back_to_card_value() -> None:
	card = {"encryptJobId": "j", "lid": "card-lid"}

	result = build_job_from_card(card, security_id="s", greeted=False, lid="  ")

	assert result["lid"] == "card-lid"


def test_usable_explicit_lid_still_wins() -> None:
	card = {"encryptJobId": "j", "lid": "card-lid"}

	result = build_job_from_card(card, security_id="s", greeted=False, lid=" caller-lid ")

	assert result["lid"] == " caller-lid "
