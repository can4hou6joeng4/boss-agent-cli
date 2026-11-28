"""面试时间提取必须识别候选人否定 / 取消语义（Issue #3194）。

「明天下午3点不行」不能生成 15:00 的面试线索；最新消息明确取消且未给新
时刻时，不能向更旧消息回退取出已作废的历史时间。
"""

import pytest

from boss_agent_cli.automation.config import AutomationConfig
from boss_agent_cli.automation.decision import (
	_extract_interview_time,
	_latest_interview_time,
	decide_action,
)
from boss_agent_cli.automation.models import Conversation, ConversationFingerprint, PlatformAction


def _conversation(*messages: str) -> Conversation:
	return Conversation(
		title="候选人A",
		incoming_messages=tuple(messages),
		fingerprint=ConversationFingerprint("候选人A"),
	)


@pytest.mark.parametrize(
	"text",
	[
		"明天下午3点不行",
		"明天下午3点没空",
		"明天下午3点不太方便",
		"明天下午3点去不了",
		"明天下午3点改到周五吧",
		"明天下午3点算了",
	],
)
def test_negated_time_is_not_extracted(text: str) -> None:
	assert _extract_interview_time(text) == ""


def test_affirmative_time_still_extracted() -> None:
	assert _extract_interview_time("明天下午3点可以") == "明天下午3:00"


def test_reschedule_with_new_time_keeps_latest() -> None:
	assert _extract_interview_time("明天下午3点不行，改到周五下午4点") == "周五下午4:00"


def test_latest_cancellation_stops_fallback_to_older_time() -> None:
	conversation = _conversation("明天下午3点可以", "临时有事，明天去不了")

	assert _latest_interview_time(conversation) == ""


def test_latest_cancellation_with_new_time_uses_new_time() -> None:
	conversation = _conversation("明天下午3点可以", "明天去不了，改到周五下午4点")

	assert _latest_interview_time(conversation) == "周五下午4:00"


def test_cancelled_time_does_not_create_interview_lead() -> None:
	conversation = _conversation("明天下午3点不行")

	decision = decide_action(
		conversation, AutomationConfig(), {"exchange_contact_at": "2026-11-20T00:00:00"}
	)

	assert decision.action == PlatformAction.SKIP
	assert decision.interview_time == ""
