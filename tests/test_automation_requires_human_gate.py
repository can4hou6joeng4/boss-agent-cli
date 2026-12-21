"""requires_human 是决策层「必须人工」硬信号：任何置位该标记的决策都不能自动派发。

纵深防御缺口（上游只读审计确认）：`_common_gate` 此前只看 risk_flags 与置信度，
从不读 `Decision.requires_human`。当前靠 reply_ai 把 requires_human 与降置信度 /
加 risk_flags 捆绑巧合兜住，但未来新路径置 requires_human 却不降置信度时，高置信
决策会直发候选人。队列路径与扫描路径共享 `_common_gate`，在这里补检查一次覆盖两路。
"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest

from boss_agent_cli.automation.config import AutomationConfig
from boss_agent_cli.automation.execution import (
	_common_gate,
	process_ref,
	status_for_decision,
)
from boss_agent_cli.automation.mock_adapter import MockRecruiterAutomationPlatform
from boss_agent_cli.automation.models import (
	CandidateKey,
	Conversation,
	ConversationFingerprint,
	ConversationRef,
	CandidateSnapshot,
	Decision,
	EventStatus,
	PlatformAction,
)
from boss_agent_cli.automation.safety import SafetyGuard
from boss_agent_cli.automation.storage import AutomationStore


class _RecordingAdapter(MockRecruiterAutomationPlatform):
	def __init__(self, name: str, conversation: Conversation) -> None:
		super().__init__(name, [conversation])
		self.calls: list[tuple[PlatformAction, str, str]] = []

	def execute_action(self, action, message, ref):
		self.calls.append((action, message, ref.id))
		return super().execute_action(action, message, ref)


def _decision(
	action: PlatformAction,
	*,
	requires_human: bool,
	confidence: float = 0.95,
) -> Decision:
	return Decision(
		action=action,
		confidence=confidence,
		reason="high confidence, but flagged for human",
		candidate_key=CandidateKey("张三"),
		message="您好，想确认下近期是否看机会？",
		requires_human=requires_human,
	)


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


def test_common_gate_skips_requires_human_even_when_confident_and_no_risk_flags() -> None:
	"""requires_human=True + 高置信 + 无 risk_flags：必须 SKIPPED（纵深防御）。"""
	decision = _decision(PlatformAction.SEND_QUESTIONNAIRE, requires_human=True)
	assert decision.risk_flags == ()
	assert decision.confidence >= AutomationConfig().auto_execute_threshold

	assert _common_gate(AutomationConfig(), decision) is EventStatus.SKIPPED


def test_common_gate_allows_clean_high_confidence_decision() -> None:
	"""护栏：requires_human=False 的干净高置信决策不受新门控影响。"""
	decision = _decision(PlatformAction.SEND_QUESTIONNAIRE, requires_human=False)

	assert _common_gate(AutomationConfig(), decision) is None


@pytest.mark.parametrize(
	"action",
	[
		PlatformAction.SEND_QUESTIONNAIRE,
		PlatformAction.SEND_FOLLOW_UP,
		PlatformAction.EXCHANGE_CONTACT,
		PlatformAction.CREATE_INTERVIEW_LEAD,
	],
	ids=["questionnaire", "follow_up", "exchange", "interview_lead"],
)
def test_status_for_decision_skips_requires_human_across_actions(
	action: PlatformAction,
) -> None:
	"""所有可执行动作在 requires_human=True 时统一 SKIPPED，即使高置信。"""
	config = AutomationConfig()
	decision = _decision(action, requires_human=True, confidence=0.95)
	assert decision.confidence >= config.auto_execute_threshold
	assert action in config.allowed_actions

	assert status_for_decision(config, decision, dry_run=False) is EventStatus.SKIPPED


def test_process_ref_skips_requires_human_without_dispatch(tmp_path: Path) -> None:
	"""端到端：注入 requires_human=True 决策 → SKIPPED，适配器 execute_action 调用 0 次。"""
	store = AutomationStore(tmp_path)
	adapter = _RecordingAdapter("zhipin", _conversation())
	config = AutomationConfig()
	guard = SafetyGuard(config, {}, dry_run=False, store=store)
	decision = _decision(PlatformAction.SEND_QUESTIONNAIRE, requires_human=True)
	ref = ConversationRef(id="张三", tab="新招呼", conversation=_conversation())

	with patch(
		"boss_agent_cli.automation.execution.decide_action",
		return_value=decision,
	), patch(
		"boss_agent_cli.automation.execution.apply_reply_strategy",
		return_value=decision,
	):
		event = process_ref(
			adapter, store, config, guard, {}, "zhipin", False, ref
		)

	assert event.status == EventStatus.SKIPPED.value
	assert adapter.calls == []


def test_process_ref_requires_human_is_not_dry_run(tmp_path: Path) -> None:
	"""dry-run 下 requires_human 也报 SKIPPED，而不是 DRY_RUN（演练不掩盖需人工）。"""
	store = AutomationStore(tmp_path)
	adapter = _RecordingAdapter("zhipin", _conversation())
	config = AutomationConfig()
	guard = SafetyGuard(config, {}, dry_run=True, store=store)
	decision = _decision(PlatformAction.SEND_QUESTIONNAIRE, requires_human=True)
	ref = ConversationRef(id="张三", tab="新招呼", conversation=_conversation())

	with patch(
		"boss_agent_cli.automation.execution.decide_action",
		return_value=decision,
	), patch(
		"boss_agent_cli.automation.execution.apply_reply_strategy",
		return_value=decision,
	):
		event = process_ref(
			adapter, store, config, guard, {}, "zhipin", True, ref
		)

	assert event.status == EventStatus.SKIPPED.value
	assert event.status != EventStatus.DRY_RUN.value
	assert adapter.calls == []
