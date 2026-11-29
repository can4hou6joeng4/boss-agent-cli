from typing import Any

from boss_agent_cli.api.models import field_dict, field_text
from boss_agent_cli.services.chat_utils import stable_uid


def summarize_messages(messages: list[dict[str, Any]], *, friend_uid: str) -> dict[str, Any]:
	# 联系人 gid 在命令层已按 stable_uid 归一，消息侧必须同口径，否则
	# " 7 " 与 "7" 会被当成两个人，对方最新消息被误判成我方发言（Issue #3287）。
	friend_uid = stable_uid(friend_uid)
	stage = "new"
	pending_action = "review"
	key_facts: list[str] = []
	risk_flags: list[str] = []

	if not messages:
		return {
			"stage": stage,
			"pending_action": pending_action,
			"key_facts": key_facts,
			"risk_flags": risk_flags,
			"message_count": 0,
		}

	latest = messages[-1]
	# from / body 形状漂移按空对象处理，text 统一转文本：摘要聚合不能因为
	# 单个字段类型异常让整条命令报 INTERNAL_ERROR（Issue #1145）。
	latest_from = stable_uid(field_text(field_dict(latest, "from"), "uid"))
	texts = " ".join(
		field_text(item, "text") or field_text(field_dict(item, "body"), "text") for item in messages
	)

	if "面试" in texts or "约个面" in texts:
		stage = "interview"
		pending_action = "confirm_interview"
		key_facts.append("涉及面试安排")
	elif latest_from == friend_uid:
		stage = "reply_needed"
		pending_action = "reply"
		risk_flags.append("需要回复对方最新消息")
	else:
		stage = "waiting"
		pending_action = "wait"

	if "微信" in texts:
		key_facts.append("涉及微信交换")
	if "简历" in texts:
		key_facts.append("涉及简历投递")

	return {
		"stage": stage,
		"pending_action": pending_action,
		"key_facts": key_facts,
		"risk_flags": risk_flags,
		"message_count": len(messages),
	}
