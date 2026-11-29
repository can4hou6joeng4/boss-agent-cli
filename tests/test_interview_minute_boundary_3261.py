"""Issue #3261：「点分」时间的分钟越界不能截断成合法时刻。"""

import pytest

from boss_agent_cli.automation.config import AutomationConfig
from boss_agent_cli.automation.decision import _extract_interview_time, decide_action
from boss_agent_cli.automation.execution import status_for_decision
from boss_agent_cli.automation.models import (
	CandidateKey,
	CandidateSnapshot,
	Conversation,
	PlatformAction,
)


@pytest.mark.parametrize(
	"text",
	[
		"明天下午3点100",
		"明天下午3点1234",
		"明天下午3点99",
		"明天下午3:100",
	],
)
def test_overflow_minutes_are_not_truncated(text: str) -> None:
	assert _extract_interview_time(text) == ""


@pytest.mark.parametrize(
	("text", "expected"),
	[
		("明天下午3点30", "明天下午3:30"),
		("明天下午3点30分", "明天下午3:30"),
		("明天下午3点3分", "明天下午3:03"),
		("明天下午3点半", "明天下午3:30"),
		("明天下午3:30", "明天下午3:30"),
	],
)
def test_valid_minutes_still_extracted(text: str, expected: str) -> None:
	assert _extract_interview_time(text) == expected


def test_overflow_after_valid_time_does_not_replace_it() -> None:
	assert _extract_interview_time("明天下午3点30，明天下午4点100") == "明天下午3:30"


def test_overflow_does_not_create_interview_lead() -> None:
	candidate = CandidateSnapshot(
		key=CandidateKey("c1"),
		name="候选人A",
		title="销售",
		city="上海",
		resume_text="销售 客服 运营 客户 沟通 面谈",
		experience_years=3,
		education="本科",
		intent_signals=("想看机会",),
	)
	conversation = Conversation(
		title="候选人A",
		incoming_messages=("微信已加，明天下午3点100",),
		candidate=candidate,
	)
	config = AutomationConfig()

	decision = decide_action(conversation, config, {"exchange_contact_at": "2026-11-29T00:00:00"})

	assert decision.action != PlatformAction.CREATE_INTERVIEW_LEAD
	assert decision.interview_time == ""
	assert status_for_decision(config, decision, False).name != "AUTO_EXECUTED"
