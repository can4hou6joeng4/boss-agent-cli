"""自动化决策只把候选人一侧文本当作证据（Issue #3193）。

生产适配器不设置 ``Conversation.candidate``，决策恒走
``snapshot_from_conversation``。此前该函数把我方 outgoing 话术拼进候选人
文案：默认 follow_up 里的「沟通」、自定义话术里的「近期到岗」会抬高分数越过
自动执行阈值，「我们会保护您的隐私」还会变成候选人的风险标记。
"""

from boss_agent_cli.automation.config import AutomationConfig
from boss_agent_cli.automation.decision import decide_action, snapshot_from_conversation
from boss_agent_cli.automation.models import Conversation, ConversationFingerprint, PlatformAction

_CANDIDATE_TEXT = "你好，我在上海做销售和客服，也做运营和客户维护，3年，本科"


def _conversation(ordered: list[tuple[str, str]], *, title: str = "候选人A") -> Conversation:
	return Conversation(
		title=title,
		incoming_messages=tuple(text for direction, text in ordered if direction == "incoming"),
		outgoing_messages=tuple(text for direction, text in ordered if direction == "outgoing"),
		ordered_messages=tuple(ordered),
		all_messages=tuple(text for _, text in ordered),
		fingerprint=ConversationFingerprint(title),
	)


def test_snapshot_ignores_outgoing_keywords_and_intent() -> None:
	config = AutomationConfig()
	outgoing = f"{config.follow_up_message}，近期到岗，我们会保护您的隐私"
	conversation = _conversation([("incoming", _CANDIDATE_TEXT), ("outgoing", outgoing)])

	snapshot = snapshot_from_conversation(conversation)

	assert snapshot.intent_signals == ()
	assert snapshot.risk_flags == ()
	assert snapshot.do_not_contact is False
	assert outgoing not in snapshot.resume_text


def test_decision_does_not_cross_threshold_from_outgoing_follow_up() -> None:
	config = AutomationConfig()
	conversation = _conversation([
		("incoming", _CANDIDATE_TEXT),
		("outgoing", config.follow_up_message),
		("incoming", "好的，我想了解一下岗位"),
	])

	decision = decide_action(
		conversation, config, {"follow_up_sent_at": "2026-06-01T00:00:00+00:00"}
	)

	assert decision.action == PlatformAction.EXCHANGE_CONTACT
	# 候选人自身文本（79 分）低于自动执行阈值；不能被我方「沟通」话术抬到 84 分。
	assert decision.confidence < 0.82
	assert decision.requires_human is True


def test_outgoing_privacy_phrase_is_not_a_candidate_risk_flag() -> None:
	config = AutomationConfig()
	conversation = _conversation([
		("incoming", _CANDIDATE_TEXT),
		("outgoing", "我们会保护您的隐私，资料只用于本次招聘"),
	])

	decision = decide_action(conversation, config, {})

	assert decision.action == PlatformAction.SEND_QUESTIONNAIRE
	assert "隐私" not in decision.risk_flags


def test_snapshot_falls_back_to_all_messages_without_direction() -> None:
	conversation = Conversation(
		title="无方向",
		all_messages=("我在上海做过销售",),
		fingerprint=ConversationFingerprint("无方向"),
	)

	snapshot = snapshot_from_conversation(conversation)

	assert "我在上海做过销售" in snapshot.resume_text
	assert snapshot.city == "上海"
