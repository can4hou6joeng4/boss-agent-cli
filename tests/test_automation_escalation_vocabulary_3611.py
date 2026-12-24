"""候选人升级词表与「升级 × 面试线索」组合分支（Issue #3611）。

``decide_action`` 的升级检测位于所有分支之前：``_escalation_reason`` 命中即
返回 ``QUEUE_REVIEW + requires_human``，不会继续走面试时间提取。此前只测过
「投诉 / 举报 / 不要再联系」与「我方话术含隐私词不算升级」，词表里剩下的
「骚扰 / 收费 / 押金」三个 token 单独命中没有任何断言——词表是硬编码元组、
没有配置面，误删一个 token 会让招聘诈骗类候选人继续被自动跟进，属静默退化。
本文件把整张词表逐个钉住，并锁定升级分支与面试线索分支的先后关系。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from boss_agent_cli.automation.config import AutomationConfig
from boss_agent_cli.automation.decision import (
	_latest_interview_time,
	decide_action,
	snapshot_from_conversation,
)
from boss_agent_cli.automation.execution import status_for_decision
from boss_agent_cli.automation.models import (
	ActionResult,
	Conversation,
	ConversationFingerprint,
	ConversationRef,
	EventStatus,
	PlatformAction,
)
from boss_agent_cli.automation.runner import run_automation_cycle
from boss_agent_cli.automation.storage import AutomationStore

# _escalation_reason 词表的字面顺序；测试独立抄一份，误删 token 时先在这里报错。
_ESCALATION_TOKENS = ("不要再联系", "投诉", "举报", "骚扰", "隐私", "收费", "押金")

_EXCHANGED_PRIOR = {"exchange_contact_at": "2026-12-20T00:00:00+00:00"}
_INTERVIEW_TEXT = "已经交换微信了，周五下午3点可以"


def _conversation(title: str, ordered: list[tuple[str, str]]) -> Conversation:
	return Conversation(
		title=title,
		incoming_messages=tuple(text for direction, text in ordered if direction == "incoming"),
		outgoing_messages=tuple(text for direction, text in ordered if direction == "outgoing"),
		ordered_messages=tuple(ordered),
		all_messages=tuple(text for _, text in ordered),
		fingerprint=ConversationFingerprint(title),
	)


# ── 词表逐个命中：升级分支必须排在最前 ──────────────────────────────


def test_escalation_token_vocabulary_lock() -> None:
	"""词表共 7 个 token 且含「押金」「骚扰」；漏一个就在这里失败。"""
	from boss_agent_cli.automation.decision import _escalation_reason

	for token in ("押金", "骚扰"):
		assert token in _ESCALATION_TOKENS
	for token in _ESCALATION_TOKENS:
		conversation = _conversation(f"token-{token}", [("incoming", f"我想问下{token}的事")])

		assert _escalation_reason(conversation) == f"candidate escalation detected: {token}"


@pytest.mark.parametrize("token", _ESCALATION_TOKENS)
def test_each_escalation_token_queues_for_human_review(token: str) -> None:
	conversation = _conversation("401", [("incoming", f"你们还要收{token}相关的费用吗？")])

	decision = decide_action(conversation, AutomationConfig(), {})

	assert decision.action is PlatformAction.QUEUE_REVIEW
	assert decision.requires_human is True
	assert decision.risk_flags == ("candidate-escalation",)
	assert decision.reason == f"candidate escalation detected: {token}"


@pytest.mark.parametrize("token", _ESCALATION_TOKENS)
def test_escalation_token_overrides_interview_lead(token: str) -> None:
	"""已交换联系方式 + 给出面试时间 + 升级词：走升级，不产出面试线索。"""
	conversation = _conversation(
		"402", [("incoming", f"{_INTERVIEW_TEXT}，另外我想说下{token}的问题")]
	)

	decision = decide_action(conversation, AutomationConfig(), dict(_EXCHANGED_PRIOR))

	assert decision.action is PlatformAction.QUEUE_REVIEW
	assert decision.interview_time == ""
	assert decision.requires_human is True
	assert "candidate-escalation" in decision.risk_flags


def test_interview_lead_still_created_without_escalation_token() -> None:
	"""护栏：同一句话去掉升级词后照常生成面试线索，升级分支没有把正常路径吃掉。"""
	conversation = _conversation("403", [("incoming", _INTERVIEW_TEXT)])

	decision = decide_action(conversation, AutomationConfig(), dict(_EXCHANGED_PRIOR))

	assert decision.action is PlatformAction.CREATE_INTERVIEW_LEAD
	assert decision.interview_time == "周五下午3:00"


def test_interview_time_is_extracted_but_not_acted_on_when_escalated() -> None:
	"""升级优先是「不行动」而不是「读不到时间」：时间仍可提取，只是不写线索。"""
	conversation = _conversation("404", [("incoming", "周五下午3点可以，不过我要收押金")])

	assert _latest_interview_time(conversation) == "周五下午3:00"

	decision = decide_action(conversation, AutomationConfig(), dict(_EXCHANGED_PRIOR))

	assert decision.action is PlatformAction.QUEUE_REVIEW
	assert decision.interview_time == ""


@pytest.mark.parametrize(
	"token",
	["押金", "骚扰", "收费", "举报", "投诉"],
	ids=["deposit", "harassment", "fee", "report", "complaint"],
)
def test_escalation_decision_is_never_auto_executed(token: str, tmp_path: Path) -> None:
	"""升级决策在任何阈值配置下都只落 SKIPPED，且本轮不派发平台动作。"""
	config = AutomationConfig(auto_execute_threshold=0.1, allowed_actions=())
	conversation = _conversation("405", [("incoming", f"已经交换微信，周五下午3点，{token}这事怎么处理")])

	decision = decide_action(conversation, config, dict(_EXCHANGED_PRIOR))

	assert decision.confidence == 0.25
	assert status_for_decision(config, decision, dry_run=False) is EventStatus.SKIPPED
	assert status_for_decision(config, decision, dry_run=True) is EventStatus.SKIPPED


@pytest.mark.parametrize("token", ["押金", "骚扰"])
def test_escalated_conversation_writes_no_interview_lead_and_no_platform_call(
	token: str, tmp_path: Path
) -> None:
	"""端到端：升级候选人不写 interview-leads.csv，也不向平台派发任何动作。"""
	store = AutomationStore(tmp_path)
	adapter = _EscalatingScanAdapter(token)

	report = run_automation_cycle(adapter, store, AutomationConfig(), platform="zhipin", dry_run=False)

	assert [event.status for event in report.events] == ["SKIPPED"]
	assert [event.action for event in report.events] == ["queue_review"]
	assert "candidate escalation detected" in report.events[0].reason
	assert adapter.calls == []
	assert not (store.root / "interview-leads.csv").exists()


# ── 只看候选人一侧：押金词出现在我方话术不算升级 ────────────────────


def test_outgoing_deposit_wording_is_not_candidate_escalation() -> None:
	"""与 #1945 的「隐私」口径同型：我方保证不收押金不是候选人升级。"""
	config = AutomationConfig()
	conversation = _conversation("406", [
		("incoming", "您好，我在上海做过3年销售，本科，想看机会"),
		("outgoing", "我们这边不收取任何费用，也没有押金，会保护您的隐私。"),
	])

	decision = decide_action(conversation, config, {})

	assert "candidate-escalation" not in decision.risk_flags
	assert decision.action is PlatformAction.SEND_QUESTIONNAIRE


def test_deposit_token_is_not_part_of_candidate_snapshot_evidence() -> None:
	"""snapshot 的 risk_flags / do_not_contact 词表独立于升级词表，「押金」不在其中。"""
	conversation = _conversation("407", [("incoming", "我在上海做过3年销售，公司还要交押金")])

	snapshot = snapshot_from_conversation(conversation)

	assert snapshot.risk_flags == ()
	assert snapshot.do_not_contact is False


def test_escalation_falls_back_to_all_messages_without_direction_deposit() -> None:
	"""无方向转录的兜底同样覆盖「押金」，不能只对「举报」有效。"""
	conversation = Conversation(
		title="408", all_messages=("面试还要先交押金？",), fingerprint=ConversationFingerprint("408")
	)

	decision = decide_action(conversation, AutomationConfig(), {})

	assert decision.action is PlatformAction.QUEUE_REVIEW
	assert decision.reason == "candidate escalation detected: 押金"


class _EscalatingScanAdapter:
	"""只返回一个含升级词会话的扫描适配器；升级时不应触发任何平台动作。"""

	name = "zhipin"

	def __init__(self, token: str) -> None:
		self.token = token
		self.calls: list[tuple[str, str]] = []

	def ensure_session(self) -> None:
		pass

	def detect_safety_warning(self) -> None:
		return None

	def scan_conversations(self, tabs: list[str], max_per_tab: int) -> list[ConversationRef]:
		return [ConversationRef(id="E", tab="新招呼")]

	def read_conversation(self, ref: ConversationRef) -> Conversation:
		return Conversation(
			title="E",
			incoming_messages=(_INTERVIEW_TEXT, f"还有，你们要收{self.token}吗"),
			fingerprint=ConversationFingerprint("E"),
		)

	def execute_action(self, action, message, ref) -> ActionResult:  # type: ignore[no-untyped-def]
		self.calls.append((action.value, ref.id))
		return ActionResult(status="executed")
