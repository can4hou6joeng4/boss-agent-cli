"""聊天身份与 raw 标识归一（Issue #3220）。

三个接缝与仓库既有口径对齐：
- ``stable_uid(0)`` 按缺失处理（0 是系统消息 / 无效身份，而非联系人）；
- ``chatmsg --raw`` 的 ``message_id`` 跳过容器 / 布尔 / 空白后继续回退；
- ``message_type_label`` 对超长整数编码按「其他」归一而不是抛 ``ValueError``。
"""

import pytest

from boss_agent_cli.services.chat_utils import (
	contact_identity,
	message_type_label,
	normalize_chat_message,
	stable_uid,
)


def test_stable_uid_rejects_zero_integer() -> None:
	"""整数 0 不是联系人身份：与 ``usable_job_id`` / ``_friend_uid_value`` 同口径。"""
	assert stable_uid(0) == ""


@pytest.mark.parametrize(
	("value", "expected"),
	[
		(10001, "10001"),
		("10001", "10001"),
		(" 10001 ", "10001"),
		("0", "0"),
		(True, ""),
		(False, ""),
		(1.5, ""),
		(None, ""),
		({"uid": 1}, ""),
	],
)
def test_stable_uid_existing_contract(value: object, expected: str) -> None:
	assert stable_uid(value) == expected


def test_contact_identity_uid_zero_falls_back_to_security_id() -> None:
	"""uid=0 的两个联系人不能共用身份 "0"（快照合并会静默丢记录）。"""
	assert contact_identity({"uid": 0, "security_id": "sec-a"}) == "sec-a"
	assert contact_identity({"uid": 0, "security_id": "sec-b"}) == "sec-b"


def test_system_message_uid_zero_not_attributed_to_self() -> None:
	"""from.uid=0 是系统消息，不能显示成我方发言「我」。"""
	message = normalize_chat_message(
		{"from": {"uid": 0}, "type": 5, "text": "候选人已同意交换"},
		gid="10001",
		friend_name="HR",
	)
	assert message["from"] != "我"
	assert message["from"] == "未知"
	assert message["type"] == "系统"


@pytest.mark.parametrize(
	("message", "expected"),
	[
		({"id": {"a": 1}, "msgId": "good-msg"}, "good-msg"),
		({"id": True, "msgId": "good-msg"}, "good-msg"),
		({"id": 1.5, "msgId": "good-msg"}, "good-msg"),
		({"id": "  ", "msgId": "good-msg"}, "good-msg"),
		({"id": "  ", "msgId": None, "messageId": "m2"}, "m2"),
		({"msgId": "m1"}, "m1"),
		({"id": 456}, 456),
		({"id": 0, "msgId": "m3"}, "m3"),
		({"id": [1], "msgId": {"x": 1}}, None),
	],
)
def test_message_id_skips_unusable_values(message: dict, expected: object) -> None:
	normalized = normalize_chat_message(
		{**message, "from": {"uid": "u1"}},
		gid="u1",
		friend_name="n",
		include_raw=True,
	)
	assert normalized["message_id"] == expected


def test_message_id_falls_back_from_oversized_integer() -> None:
	normalized = normalize_chat_message(
		{"id": 10**5000, "msgId": "good-msg", "from": {"uid": "u1"}},
		gid="u1",
		friend_name="n",
		include_raw=True,
	)
	assert normalized["message_id"] == "good-msg"


def test_message_type_label_oversized_code_is_other() -> None:
	"""超长整数编码不能抛 ValueError 让整批摘要失败。"""
	assert message_type_label(10**5000) == "其他"


@pytest.mark.parametrize(
	("value", "expected"),
	[
		(1, "文本"),
		(99, "其他(99)"),
		(True, "其他(True)"),
		(None, "其他"),
		({"a": 1}, "其他"),
		([1], "其他"),
	],
)
def test_message_type_label_existing_contract(value: object, expected: str) -> None:
	assert message_type_label(value) == expected
