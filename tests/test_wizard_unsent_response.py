"""向导写动作的响应级「确定未发出」证据必须走可重试契约。

招聘者客户端在浏览器通道派发写请求前中断时，会把严格的
``__cli_error_details__.request_sent=False`` 挂在响应上，证明写请求一个字节
都没发出。向导的 ``_write_call`` 此前只认 ``__cli_error_stage__: precheck``
（Issue #3449），不认这条响应级证据：从未发生的写被 ``_unwrap`` 的「写 +
UNKNOWN → ACTION_UNCONFIRMED」规则升级成结果未知，``replay_safe`` 被置 False，
``--resume`` 拒绝重放一次从未发出的写。本文件钉住与 precheck 同口径的三个边界：

- 响应带 ``request_sent=False`` → 撤销写标记，按可重试语义解包（replay_safe）；
- 无证据的写响应 → 保持写语义（ACTION_UNCONFIRMED，禁止重放）；
- 证据类型漂移（``0`` / ``"false"`` / 缺失）→ fail-closed 按写语义处理。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest

from boss_agent_cli.output import Logger
from boss_agent_cli.wizard import actions
from boss_agent_cli.wizard.actions import ActionContext
from boss_agent_cli.wizard.runner import WorkflowActionError


class _Recruiter:
	"""假的招聘者平台上下文：写方法直接返回给定响应。"""

	def __init__(self, response: dict[str, Any]) -> None:
		self._response = response
		self.sends: list[tuple[int, str]] = []

	def __enter__(self) -> "_Recruiter":
		return self

	def __exit__(self, *args: object) -> bool:
		return False

	def send_message_by_friend(self, friend_id: int, message: str) -> dict[str, Any]:
		self.sends.append((friend_id, message))
		return dict(self._response)

	def exchange_request_by_friend(self, friend_id: int, exchange_type: int = 2) -> dict[str, Any]:
		self.sends.append((friend_id, str(exchange_type)))
		return dict(self._response)

	def is_success(self, response: dict[str, Any]) -> bool:
		return response.get("code") == 0

	def unwrap_data(self, response: dict[str, Any]) -> dict[str, Any]:
		return response.get("data") or {}

	def parse_error(self, response: dict[str, Any]) -> tuple[str, str]:
		code = response.get("code")
		if code == 500 or code == 502:
			return "NETWORK_ERROR", str(response.get("message") or "服务暂时不可用")
		if code == 0:
			return "", ""
		return "UNKNOWN", str(response.get("message") or "未知失败")


def _context(tmp_path: Path, platform: _Recruiter, control: MagicMock | None) -> ActionContext:
	return ActionContext(
		data_dir=tmp_path,
		platform="zhipin",
		role="recruiter",
		logger=Logger("error"),
		workflow_control=control,
		recruiter_factory=lambda *args, **kwargs: platform,
	)


# 派发前中断：请求一个字节都没发出，证据是严格的 request_sent=False。
_UNSENT_UNKNOWN = {
	"code": -1,
	"message": "浏览器通道在请求发出前中断",
	"__cli_error_details__": {"outcome": "not_sent", "request_sent": False, "replay_safe": True},
}


# ── 响应带 request_sent=False：撤销写标记，可重试 ──────────────────


def test_recruiter_reply_unsent_response_is_retryable(tmp_path: Path) -> None:
	control = MagicMock()
	platform = _Recruiter(_UNSENT_UNKNOWN)
	context = _context(tmp_path, platform, control)

	with pytest.raises(WorkflowActionError) as caught:
		actions._recruiter_reply(context, {"friend_id": 42, "message": "你好"}, {})

	error = caught.value
	# 请求一个字节都没发出：与 precheck 同口径归一回可重试语义，
	# 而不是让 Agent 去核对一次从未发生的写。
	assert error.recoverable is True
	assert error.replay_safe is True
	control.begin_write.assert_called_once()
	control.clear_write.assert_called_once()
	assert platform.sends == [(42, "你好")]


def test_recruiter_request_resume_unsent_response_is_retryable(tmp_path: Path) -> None:
	control = MagicMock()
	platform = _Recruiter(_UNSENT_UNKNOWN)
	context = _context(tmp_path, platform, control)

	with pytest.raises(WorkflowActionError) as caught:
		actions._recruiter_request_resume(context, {"friend_id": 42}, {})

	error = caught.value
	assert error.recoverable is True
	assert error.replay_safe is True
	control.clear_write.assert_called_once()


def test_recruiter_exchange_contact_unsent_response_clears_marker(tmp_path: Path) -> None:
	control = MagicMock()
	platform = _Recruiter(_UNSENT_UNKNOWN)
	context = _context(tmp_path, platform, control)

	with pytest.raises(WorkflowActionError) as caught:
		actions._recruiter_exchange_contact(context, {"friend_id": 42}, {})

	assert caught.value.replay_safe is True
	control.clear_write.assert_called_once()


# ── 无证据的写响应：保持写语义（真正未知） ──────────────────


def test_recruiter_reply_unknown_without_evidence_stays_unconfirmed(tmp_path: Path) -> None:
	control = MagicMock()
	platform = _Recruiter({"code": 500, "message": "服务暂时不可用"})
	context = _context(tmp_path, platform, control)

	with pytest.raises(WorkflowActionError) as caught:
		actions._recruiter_reply(context, {"friend_id": 42, "message": "你好"}, {})

	error = caught.value
	assert error.code == "ACTION_UNCONFIRMED"
	assert error.recoverable is False
	assert error.replay_safe is False
	# 没有任何「未发出」证据：写标记不能撤销。
	control.clear_write.assert_not_called()


# ── 证据类型漂移：fail-closed 按写语义 ──────────────────


@pytest.mark.parametrize("evidence", [0, "false", "true", None])
def test_non_exact_request_sent_evidence_fails_closed(tmp_path: Path, evidence: Any) -> None:
	"""``request_sent`` 只认精确的 ``False``：``0`` / ``"false"`` / ``"true"`` / 缺失
	都不能把结果未知的写降级成可重试（与 CLI 侧 #3105 同口径）。"""
	control = MagicMock()
	response: dict[str, Any] = {"code": -1, "message": "浏览器通道在请求发出前中断"}
	response["__cli_error_details__"] = {"request_sent": evidence}
	platform = _Recruiter(response)
	context = _context(tmp_path, platform, control)

	with pytest.raises(WorkflowActionError) as caught:
		actions._recruiter_reply(context, {"friend_id": 42, "message": "你好"}, {})

	# 类型漂移不触发降级：结果未知仍禁止重放，写标记不撤销。
	assert caught.value.replay_safe is False
	control.clear_write.assert_not_called()


def test_missing_error_details_fails_closed(tmp_path: Path) -> None:
	"""没有 ``__cli_error_details__`` 时不能凭 code 猜「未发出」：按写语义处理。"""
	control = MagicMock()
	platform = _Recruiter({"code": 500, "message": "服务暂时不可用"})
	context = _context(tmp_path, platform, control)

	with pytest.raises(WorkflowActionError) as caught:
		actions._recruiter_reply(context, {"friend_id": 42, "message": "你好"}, {})

	assert caught.value.code == "ACTION_UNCONFIRMED"
	assert caught.value.replay_safe is False
	control.clear_write.assert_not_called()


# ── 无 workflow_control 时（动作被直接调用）：不崩溃、语义不变 ──────────


def test_unsent_response_without_control_still_retryable(tmp_path: Path) -> None:
	platform = _Recruiter(_UNSENT_UNKNOWN)
	context = _context(tmp_path, platform, None)

	with pytest.raises(WorkflowActionError) as caught:
		actions._recruiter_reply(context, {"friend_id": 42, "message": "你好"}, {})

	assert caught.value.recoverable is True
	assert caught.value.replay_safe is True
