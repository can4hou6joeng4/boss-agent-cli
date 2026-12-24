"""自动回复外发 payload 不得夹带会话 / 职位标题（Issue #3605）。

``_reply_messages`` 构造的 user content 是唯一发给 AI 服务的内容。润色只依赖
``chosen_action`` / ``template_reply`` / ``transcript`` / ``output_schema``；
``conversation.title`` 与 ``conversation.item_title`` 常含对方姓名、公司与职位，
属 PII 载体且对生成回复零贡献，此前被无谓外发（违反数据最小化，见
``docs/capability-matrix.md`` 对 AI 服务输入边界的声明）。
"""

import json

from boss_agent_cli.automation.models import CandidateKey, Conversation, Decision, PlatformAction
from boss_agent_cli.automation.reply_ai import _reply_messages

# 姓名 / 公司 / 职位样式的哨兵值：一旦出现即说明标题被外发。
CONVERSATION_TITLE = "会话：张三 - 字节跳动 高级销售"
ITEM_TITLE = "职位：资深销售经理（北京·朝阳）"


def _decision() -> Decision:
	return Decision(
		action=PlatformAction.SEND_QUESTIONNAIRE,
		confidence=0.9,
		reason="规则命中",
		candidate_key=CandidateKey("synthetic"),
		message="模板话术",
	)


def _conversation() -> Conversation:
	return Conversation(
		title=CONVERSATION_TITLE,
		item_title=ITEM_TITLE,
		incoming_messages=("你好，想看看机会",),
	)


def _user_payload() -> dict:
	messages = _reply_messages(_decision(), _conversation())
	user_contents = [m["content"] for m in messages if m["role"] == "user"]
	assert len(user_contents) == 1
	return json.loads(user_contents[0])


def test_payload_has_only_necessary_keys() -> None:
	payload = _user_payload()
	assert set(payload) == {"chosen_action", "template_reply", "transcript", "output_schema"}


def test_payload_keeps_drafting_inputs() -> None:
	payload = _user_payload()
	assert payload["chosen_action"] == PlatformAction.SEND_QUESTIONNAIRE.value
	assert payload["template_reply"] == "模板话术"
	assert "你好，想看看机会" in payload["transcript"]
	assert set(payload["output_schema"]) == {"action", "confidence", "reply", "reason", "risk_flags"}


def test_payload_never_contains_title_values() -> None:
	messages = _reply_messages(_decision(), _conversation())
	serialized = json.dumps(messages, ensure_ascii=False)
	assert CONVERSATION_TITLE not in serialized
	assert ITEM_TITLE not in serialized
	# 标题里的姓名与公司片段同样不得出现。
	for fragment in ("张三", "字节跳动", "资深销售经理"):
		assert fragment not in serialized


def test_system_prompt_unchanged() -> None:
	messages = _reply_messages(_decision(), _conversation())
	system_contents = [m["content"] for m in messages if m["role"] == "system"]
	assert len(system_contents) == 1
	assert "你只能润色 reply，不能改变 action" in system_contents[0]
