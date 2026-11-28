"""平台失败文案含孤立代理字符时，自动化状态写入不能崩溃（Issue #3177）。

平台响应里的 ``"\\ud800"`` 转义经 ``json.loads`` 还原成孤立代理字符，无法按
UTF-8 编码。它作为写动作的失败原因进入 ``safety.last_error`` 后，``state.json``
的严格编码会让整个 checkpoint 抛 ``AutomationStateError``：

- 预派发时已落盘的 ``inflight_action=executing`` 标记没有机会被清理；
- action-log 事件也写不进去；
- 下一轮把「平台已明确拒绝」误判成「结果未知」，转
  ``PLATFORM_VERIFICATION_REQUIRED`` 并打开熔断，要求人工核对。

与 ``json_files.write_json_atomic``（Issue #1294）同口径：JSON 写入按
``backslashreplace`` 落成 ``\\ud800`` 转义，读回值不变；队列整文件回写的
fail-closed 契约（Issue #2073）保持不变。
"""

from __future__ import annotations

from pathlib import Path

from boss_agent_cli.automation.boss_adapter import BossRecruiterAutomationPlatform
from boss_agent_cli.automation.config import AutomationConfig
from boss_agent_cli.automation.events import make_event
from boss_agent_cli.automation.models import EventStatus, PlatformAction
from boss_agent_cli.automation.runner import run_automation_cycle
from boss_agent_cli.automation.storage import AutomationStore

SURROGATE_REASON = "拒绝\ud800原因"
MESSAGE = "我在上海做过3年销售，客服运营也都做过，本科，想看机会，可面试，沟通面谈都行"


def test_write_state_persists_lone_surrogate_reason(tmp_path: Path) -> None:
	store = AutomationStore(tmp_path)

	store.write_state({"safety": {"last_error": SURROGATE_REASON}})

	assert store.read_state()["safety"]["last_error"] == SURROGATE_REASON
	raw = store.state_path.read_text(encoding="utf-8")
	assert "\\ud800" in raw


def test_request_stop_persists_lone_surrogate_reason(tmp_path: Path) -> None:
	store = AutomationStore(tmp_path)

	store.request_stop(SURROGATE_REASON)

	assert store.read_stop()["reason"] == SURROGATE_REASON
	assert AutomationStore.stop_reason_for(tmp_path) == SURROGATE_REASON


def test_append_event_persists_lone_surrogate_reason(tmp_path: Path) -> None:
	store = AutomationStore(tmp_path)
	event = make_event(
		"zhipin",
		"9",
		PlatformAction.SEND_QUESTIONNAIRE,
		EventStatus.STOPPED_BY_SAFETY,
		0.9,
		SURROGATE_REASON,
	)

	store.append_event(event)

	rows = store.read_jsonl("action-log.jsonl")
	assert rows[0]["reason"] == SURROGATE_REASON


class _Recruiter:
	"""写消息第一次被平台拒绝（文案含代理字符），之后接受。"""

	def __init__(self) -> None:
		self.send_calls: list[tuple[int, str]] = []
		self.reject = True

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
		if self.reject:
			self.reject = False
			return {"code": 1, "message": SURROGATE_REASON}
		return {"code": 0, "zpData": {}}

	def exchange_request_by_friend(self, friend_id: int, exchange_type: int) -> dict:
		return {"code": 1, "message": "拒绝"}


def test_rejected_send_does_not_latch_verification_required(tmp_path: Path) -> None:
	recruiter = _Recruiter()
	adapter = BossRecruiterAutomationPlatform(recruiter)
	store = AutomationStore(tmp_path)

	first = run_automation_cycle(adapter, store, AutomationConfig(), platform="zhipin", dry_run=False)

	assert [(event.action, event.status) for event in first.events] == [
		("send_questionnaire", EventStatus.STOPPED_BY_SAFETY.value)
	]
	assert first.events[0].reason == SURROGATE_REASON
	# 平台已明确拒绝：在途标记必须释放，且失败事件要进审计日志。
	assert "inflight_action" not in store.read_state()["conversations"]["9"]
	assert store.read_jsonl("action-log.jsonl")[0]["reason"] == SURROGATE_REASON
	assert not store.read_stop().get("open")

	second = run_automation_cycle(adapter, store, AutomationConfig(), platform="zhipin", dry_run=False)

	assert [(event.action, event.status) for event in second.events] == [
		("send_questionnaire", EventStatus.AUTO_EXECUTED.value)
	]
	assert len(recruiter.send_calls) == 2
	assert store.read_state()["conversations"]["9"]["questionnaire_sent_at"]
	assert not store.read_stop().get("open")
