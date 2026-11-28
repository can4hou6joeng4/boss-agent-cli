"""本地 AI 回复必须是可发送的可见文本（Issue #3178）。

``parse_reply_draft`` 只校验回复是字符串且可 UTF-8 编码。本地模型返回纯零宽
字符、C0/C1 控制字符或双向控制符时，回复在 confidence 达标后会被原样采纳并
自动发给候选人：零宽消息在聊天窗里是空白，NUL 可能截断请求体，双向控制符可
伪造消息的显示方向。校验失败走既有的「本地 AI 解析失败」模板降级分支。
"""

from __future__ import annotations

import json
from unittest.mock import MagicMock, patch

import pytest

from boss_agent_cli.ai.config import AIConfigStore
from boss_agent_cli.automation.boss_adapter import BossRecruiterAutomationPlatform
from boss_agent_cli.automation.config import AutomationConfig, ReplyStrategy
from boss_agent_cli.automation.models import EventStatus
from boss_agent_cli.automation.reply_ai import parse_reply_draft
from boss_agent_cli.automation.runner import run_automation_cycle
from boss_agent_cli.automation.storage import AutomationStore

MESSAGE = "我在上海做过3年销售，客服运营也都做过，本科，想看机会，可面试，沟通面谈都行"


def _draft(reply: str) -> str:
	return json.dumps(
		{
			"action": "send_questionnaire",
			"confidence": 0.9,
			"reply": reply,
			"reason": "ok",
			"risk_flags": [],
		},
		ensure_ascii=False,
	)


@pytest.mark.parametrize(
	"reply",
	[
		"​",
		"​‌‍﻿",
		"‏",
		"‮",
		"发票‮正常文本",
		"⁦",
		"؜",
		"a\x00b",
		"\x07",
		"\x7f",
		"\x9b",
	],
	ids=[
		"zero-width-space",
		"zero-width-mixed",
		"rtl-mark",
		"rtl-override",
		"rtl-override-inline",
		"bidi-isolate",
		"arabic-letter-mark",
		"nul",
		"bell",
		"del",
		"csi",
	],
)
def test_parse_reply_draft_rejects_unsendable_text(reply: str) -> None:
	with pytest.raises(ValueError):
		parse_reply_draft(_draft(reply))


def test_parse_reply_draft_keeps_visible_text_and_newlines() -> None:
	draft = parse_reply_draft(_draft("您好，方便沟通吗？\r\n第二行 👨‍👩‍👧"))

	assert draft.reply == "您好，方便沟通吗？\n第二行 👨‍👩‍👧"


class _Recruiter:
	def __init__(self) -> None:
		self.send_calls: list[tuple[int, str]] = []

	def greet_list(self, page: int = 1, job_id: str | None = None) -> dict:
		return {"code": 0, "zpData": {"geekList": [{"friendId": 9, "name": "候选人L"}]}}

	def friend_list(self, page: int = 1, label_id: int = 0, job_id: str | None = None) -> dict:
		return {"code": 0, "zpData": {"friendList": []}}

	def chat_history(self, gid: int, *, count: int = 20, max_msg_id: int | None = None) -> dict:
		return {
			"code": 0,
			"zpData": {
				"messages": [
					{
						"mid": 1,
						"from": {"uid": gid, "source": 0},
						"to": {"uid": 777},
						"body": {"type": 1, "text": MESSAGE},
					}
				]
			},
		}

	def send_message_by_friend(self, friend_id: int, content: str) -> dict:
		self.send_calls.append((friend_id, content))
		return {"code": 0, "zpData": {}}

	def exchange_request_by_friend(self, friend_id: int, exchange_type: int) -> dict:
		return {"code": 0, "zpData": {}}


def _run_cycle(tmp_path, monkeypatch: pytest.MonkeyPatch, reply: str):
	monkeypatch.setenv("BOSS_AGENT_MACHINE_ID", "test-machine")
	store = AutomationStore(tmp_path)
	ai_store = AIConfigStore(tmp_path)
	ai_store.save_config(ai_provider="ollama", ai_model="qwen3:14b")
	ai_store.save_api_key("local")
	recruiter = _Recruiter()
	adapter = BossRecruiterAutomationPlatform(recruiter)
	response = MagicMock()
	response.raise_for_status = MagicMock()
	response.json.return_value = {
		"choices": [{"message": {"content": _draft(reply)}}]
	}
	with patch("boss_agent_cli.ai.service.httpx.post", return_value=response):
		report = run_automation_cycle(
			adapter,
			store,
			AutomationConfig(reply_strategy=ReplyStrategy.LOCAL_AI),
			platform="zhipin",
			dry_run=False,
			limit=1,
		)
	return report, recruiter


def test_zero_width_reply_is_not_sent(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
	report, recruiter = _run_cycle(tmp_path, monkeypatch, "​")

	assert recruiter.send_calls == []
	assert report.events[0].status == EventStatus.SKIPPED.value
	assert "local ai parse failed" in report.events[0].reason


def test_visible_reply_is_sent_unchanged(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
	reply = "您好，方便的话想确认下近期是否看新的销售机会？"
	report, recruiter = _run_cycle(tmp_path, monkeypatch, reply)

	assert report.events[0].status == EventStatus.AUTO_EXECUTED.value
	assert recruiter.send_calls == [(9, reply)]
