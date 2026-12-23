"""auto_execute_threshold 与决策层置信度门统一（Issue #3600）。

`_scored_decision` 此前把「候选人触达三动作（问卷 / 跟进 / 交换联系方式）」的
置信度硬门写死成默认阈值 `0.82`，`execution._common_gate` 又把决策层的
`requires_human` 当作优先于配置阈值的纵深防御硬门。两者叠加后，操作者显式把
`auto_execute_threshold` 调到 `0.82` 以下时，这三类动作在 `confidence ∈
[配置阈值, 0.82)` 区间内**永远被 SKIPPED**，而同 confidence 下由 `decide_action`
直接构造、不设 `requires_human` 的 `CREATE_INTERVIEW_LEAD` 却照常 AUTO_EXECUTED——
同一 confidence、不同动作、不同结果的配置契约不一致。

修复：`_scored_decision` 的置信度门跟随 `config.auto_execute_threshold`，让操作者
调参真正生效；同时保留 #3557 的纵深防御语义——`requires_human` 仍是决策层「必须
人工」的硬信号，`_common_gate` 依旧优先于 risk_flags / 置信度拦截它，只是阈值来源
从硬编码常量改成配置。本文件覆盖复现、修复后行为、默认阈值回归与硬门不回归。
"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest

from boss_agent_cli.automation.config import AutomationConfig
from boss_agent_cli.automation.decision import _scored_decision, decide_action
from boss_agent_cli.automation.execution import process_ref, status_for_decision
from boss_agent_cli.automation.mock_adapter import MockRecruiterAutomationPlatform
from boss_agent_cli.automation.models import (
	CandidateKey,
	CandidateSnapshot,
	Conversation,
	ConversationFingerprint,
	ConversationRef,
	Decision,
	MatchScore,
	PlatformAction,
)
from boss_agent_cli.automation.safety import SafetyGuard
from boss_agent_cli.automation.storage import AutomationStore

#: 覆盖 Issue #3600 的三类候选人触达动作：它们此前共用被硬编码 0.82 锁死的
#: `_scored_decision`，与直接构造的 CREATE_INTERVIEW_LEAD 阈值行为不一致。
_TOUCH_ACTIONS = (
	PlatformAction.SEND_QUESTIONNAIRE,
	PlatformAction.SEND_FOLLOW_UP,
	PlatformAction.EXCHANGE_CONTACT,
)


def _matching(score: int) -> MatchScore:
	"""构造一个匹配分数为 `score` 的候选结果（score/100 → confidence，上限 0.9）。"""
	return MatchScore(True, score, "invite-to-interview", "reason")


@pytest.mark.parametrize("action", _TOUCH_ACTIONS, ids=[a.value for a in _TOUCH_ACTIONS])
def test_lowered_threshold_no_longer_silently_skips(action: PlatformAction) -> None:
	"""复现 #3600：调低 auto_execute_threshold 后三动作不再静默 SKIPPED。

	confidence=0.70 落在 [配置阈值 0.5, 0.82) 区间：修复前 requires_human 被硬编码
	0.82 置位 → SKIPPED；修复后跟随配置 0.5 → 0.70 >= 0.5 → AUTO_EXECUTED。
	"""
	config = AutomationConfig(auto_execute_threshold=0.5, human_review_threshold=0.2)
	matching = _matching(70)
	decision = _scored_decision(config, action, "msg", "reason", CandidateKey("c"), matching)

	assert decision.confidence == 0.70
	# 决策层不再把「低于默认 0.82」当成无条件人工：requires_human 跟随配置。
	assert decision.requires_human is False
	assert status_for_decision(config, decision, dry_run=False).value == "AUTO_EXECUTED"


@pytest.mark.parametrize("action", _TOUCH_ACTIONS, ids=[a.value for a in _TOUCH_ACTIONS])
def test_lowered_threshold_aligns_with_interview_lead(action: PlatformAction) -> None:
	"""消除契约不一致：同 confidence=0.70 下三动作与 CREATE_INTERVIEW_LEAD 同结果。

	修复前三动作 SKIPPED、LEAD AUTO_EXECUTED；修复后两者都 AUTO_EXECUTED。
	"""
	config = AutomationConfig(auto_execute_threshold=0.5, human_review_threshold=0.2)
	matching = _matching(70)
	touch = _scored_decision(config, action, "msg", "reason", CandidateKey("c"), matching)
	lead = Decision(
		action=PlatformAction.CREATE_INTERVIEW_LEAD,
		confidence=0.70,
		reason="x",
		candidate_key=CandidateKey("c"),
		interview_time="明天下午3:00",
		matching=matching,
	)
	assert status_for_decision(config, touch, dry_run=False) == status_for_decision(
		config, lead, dry_run=False
	)
	assert status_for_decision(config, touch, dry_run=False).value == "AUTO_EXECUTED"


@pytest.mark.parametrize("action", _TOUCH_ACTIONS, ids=[a.value for a in _TOUCH_ACTIONS])
def test_default_threshold_still_skips_below_082(action: PlatformAction) -> None:
	"""回归：默认阈值 0.82 下，confidence=0.70 的三动作仍被 SKIPPED（行为不变）。"""
	config = AutomationConfig()
	matching = _matching(70)
	decision = _scored_decision(config, action, "msg", "reason", CandidateKey("c"), matching)

	assert decision.confidence < config.auto_execute_threshold
	# 默认配置下阈值就是 0.82，0.70 < 0.82 → requires_human=True → SKIPPED。
	assert decision.requires_human is True
	assert status_for_decision(config, decision, dry_run=False).value == "SKIPPED"


def test_default_threshold_auto_executes_at_or_above_082() -> None:
	"""回归：默认阈值 0.82 下，confidence>=0.82 的三动作照常 AUTO_EXECUTED。"""
	config = AutomationConfig()
	matching = _matching(85)
	decision = _scored_decision(config, PlatformAction.SEND_QUESTIONNAIRE, "msg", "reason", CandidateKey("c"), matching)

	assert decision.confidence >= config.auto_execute_threshold
	assert decision.requires_human is False
	assert status_for_decision(config, decision, dry_run=False).value == "AUTO_EXECUTED"


@pytest.mark.parametrize("action", _TOUCH_ACTIONS, ids=[a.value for a in _TOUCH_ACTIONS])
def test_requires_human_hard_gate_not_regressed_when_confident(action: PlatformAction) -> None:
	"""#3557 不回归：即使 confidence 高于阈值，置位 requires_human 仍被硬门拦截。

	requires_human 是决策层「必须人工」的硬信号，_common_gate 优先于置信度 / risk_flags
	拦截它。即便操作者把阈值调低到 0.3、confidence=0.7 远高于它，只要决策显式置
	requires_human=True（例如 reply_ai 本地 AI 复核失败、动作不匹配），仍 SKIPPED。
	"""
	config = AutomationConfig(auto_execute_threshold=0.3, human_review_threshold=0.2)
	decision = Decision(
		action=action,
		confidence=0.70,
		reason="high confidence but flagged for human",
		candidate_key=CandidateKey("张三"),
		message="您好，想确认下近期是否看机会？",
		requires_human=True,
	)
	assert decision.confidence >= config.auto_execute_threshold
	assert decision.risk_flags == ()
	assert status_for_decision(config, decision, dry_run=False).value == "SKIPPED"


def test_decide_action_lowered_threshold_auto_executes_questionnaire() -> None:
	"""端到端：走 decide_action 真实决策路径，调低阈值后新候选人问卷不再静默跳过。

	候选人文本给出 score=70（confidence=0.70），落在 [0.5, 0.82)：修复前 decide_action
	→ SEND_QUESTIONNAIRE 被硬编码 0.82 的 requires_human 拦成 SKIPPED；修复后跟随
	配置 0.5 → AUTO_EXECUTED。用 dry_run 观察真实决策路径，不触达平台。
	"""
	config = AutomationConfig(auto_execute_threshold=0.5, human_review_threshold=0.2)
	conversation = _conversation(
		"你好，我在上海做过3年销售，擅长客户沟通，大专，想看机会"
	)

	decision = decide_action(conversation, config, {})

	assert decision.action is PlatformAction.SEND_QUESTIONNAIRE
	# 阈值跟随配置：0.70 >= 0.5 不再置 requires_human。
	assert decision.requires_human is False
	assert status_for_decision(config, decision, dry_run=False).value == "AUTO_EXECUTED"


def test_process_ref_auto_executes_after_lowering_threshold(tmp_path: Path) -> None:
	"""端到端：process_ref 走完整门控，调低阈值后问卷真实派发（适配器被调用）。

	修复前该会话在 confidence=0.70 下被硬编码 0.82 门成 SKIPPED、execute_action 0 次；
	修复后阈值 0.5 生效 → AUTO_EXECUTED、execute_action 被调用一次。
	"""
	store = AutomationStore(tmp_path)
	adapter = _RecordingAdapter("zhipin", _conversation())
	config = AutomationConfig(auto_execute_threshold=0.5, human_review_threshold=0.2)
	guard = SafetyGuard(config, {}, dry_run=False, store=store)
	ref = ConversationRef(id="张三", tab="新招呼", conversation=_conversation())

	with patch(
		"boss_agent_cli.automation.execution.apply_reply_strategy",
		side_effect=lambda decision, *_args: decision,
	):
		event = process_ref(adapter, store, config, guard, {}, "zhipin", False, ref)

	assert event.status == "AUTO_EXECUTED"
	assert len(adapter.calls) == 1
	assert adapter.calls[0][0] is PlatformAction.SEND_QUESTIONNAIRE


def _conversation(text: str = "你好，我在上海做过3年销售，擅长客户沟通，大专，想看机会") -> Conversation:
	return Conversation(
		title="张三",
		incoming_messages=(text,),
		ordered_messages=(("incoming", text),),
		all_messages=(text,),
		fingerprint=ConversationFingerprint("张三"),
		candidate=CandidateSnapshot(
			key=CandidateKey("张三"),
			name="张三",
			title="销售",
			city="上海",
			resume_text=text,
			experience_years=3,
			education="大专",
			last_active_at="2026-12-20T00:00:00+00:00",
			intent_signals=("想看机会",),
		),
	)


class _RecordingAdapter(MockRecruiterAutomationPlatform):
	def __init__(self, name: str, conversation: Conversation) -> None:
		super().__init__(name, [conversation])
		self.calls: list[tuple[PlatformAction, str, str]] = []

	def execute_action(self, action, message, ref):
		self.calls.append((action, message, ref.id))
		return super().execute_action(action, message, ref)
