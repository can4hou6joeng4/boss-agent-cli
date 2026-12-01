"""向导写动作的写前只读预检语义（Issue #3449）。

CLI 侧 #3447 / #3446 已约定：客户端在写前读取阶段失败时标
``__cli_error_stage__: precheck``，消费端按只读契约输出（限流 / 5xx 可重试）。
向导的 ``_write_call`` 在发请求前已 ``begin_write(...)`` 预落写标记，但响应
路径此前不看这条标记：预检失败被 ``_classify_action_error`` 的「写 +
NETWORK_ERROR → ACTION_UNCONFIRMED」规则升级成结果未知，``replay_safe``
被置 False，步骤被钉成「写请求在途，结果尚未确认」，``--resume`` 拒绝重试
一次从未发生的写。本文件钉住三个入口的同一判定：

- precheck 响应 → 撤销写标记，按只读语义归一成可重试的 ``NETWORK_ERROR``；
- 无标记的写响应 → 保持写语义（``ACTION_UNCONFIRMED``，禁止重放）；
- 标记类型漂移（非精确字符串）→ fail-closed 按写语义处理。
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


_PREHECK_5XX = {
	"code": 500,
	"message": "服务暂时不可用",
	"__cli_error_stage__": "precheck",
	"__cli_error_details__": {"action": "reply", "stage": "precheck"},
}

_PREHECK_UNKNOWN = {
	"code": -1,
	"message": "未知失败",
	"__cli_error_stage__": "precheck",
	"__cli_error_details__": {"action": "exchange", "stage": "precheck"},
}


# ── precheck 响应：撤销写标记，可重试 ───────────────────────────


def test_recruiter_reply_precheck_5xx_is_retryable(tmp_path: Path) -> None:
	control = MagicMock()
	platform = _Recruiter(_PREHECK_5XX)
	context = _context(tmp_path, platform, control)

	with pytest.raises(WorkflowActionError) as caught:
		actions._recruiter_reply(context, {"friend_id": 42, "message": "你好"}, {})

	error = caught.value
	assert error.code == "NETWORK_ERROR", error.code
	assert error.recoverable is True
	assert error.replay_safe is True
	control.begin_write.assert_called_once()
	control.clear_write.assert_called_once()
	# 请求确实到达了客户端方法（响应来自平台），但标记说写没有派发；
	# 预检失败的重试方向是「稍后重试」而不是让 Agent 去核对不存在的写。
	assert error.platform_rejected is False


def test_recruiter_request_resume_precheck_unknown_is_retryable(tmp_path: Path) -> None:
	control = MagicMock()
	platform = _Recruiter(_PREHECK_UNKNOWN)
	context = _context(tmp_path, platform, control)

	with pytest.raises(WorkflowActionError) as caught:
		actions._recruiter_request_resume(context, {"friend_id": 42}, {})

	error = caught.value
	# 未识别响应的写语义是 UNKNOWN / 不可重试；precheck 标记把它归一回
	# 只读语义的可重试 NETWORK_ERROR（与 CLI `hr request-resume` 同口径）。
	assert error.code == "NETWORK_ERROR"
	assert error.recoverable is True
	assert error.replay_safe is True
	control.clear_write.assert_called_once()


def test_recruiter_exchange_contact_precheck_5xx_clears_marker(tmp_path: Path) -> None:
	control = MagicMock()
	platform = _Recruiter(_PREHECK_5XX)
	context = _context(tmp_path, platform, control)

	with pytest.raises(WorkflowActionError) as caught:
		actions._recruiter_exchange_contact(context, {"friend_id": 42}, {})

	assert caught.value.code == "NETWORK_ERROR"
	assert caught.value.replay_safe is True
	control.clear_write.assert_called_once()


# ── 无标记的写响应：保持写语义 ──────────────────────────


def test_recruiter_reply_embedded_5xx_without_precheck_stays_unconfirmed(tmp_path: Path) -> None:
	control = MagicMock()
	platform = _Recruiter({"code": 500, "message": "服务暂时不可用"})
	context = _context(tmp_path, platform, control)

	with pytest.raises(WorkflowActionError) as caught:
		actions._recruiter_reply(context, {"friend_id": 42, "message": "你好"}, {})

	error = caught.value
	assert error.code == "ACTION_UNCONFIRMED"
	assert error.recoverable is False
	assert error.replay_safe is False
	# 写标记不能撤销：响应无法证明写请求没有生效。
	control.clear_write.assert_not_called()


@pytest.mark.parametrize(
	"stage",
	[
		None,
		"postcheck",
		"PRECHECK",
		True,
		0,
	],
)
def test_non_exact_precheck_marker_fails_closed(tmp_path: Path, stage: Any) -> None:
	"""阶段名只认精确的 ``"precheck"``：其他值仍按写语义保护。"""
	control = MagicMock()
	response: dict[str, Any] = {"code": 500, "message": "服务暂时不可用"}
	if stage is not None:
		response["__cli_error_stage__"] = stage
	platform = _Recruiter(response)
	context = _context(tmp_path, platform, control)

	with pytest.raises(WorkflowActionError) as caught:
		actions._recruiter_reply(context, {"friend_id": 42, "message": "你好"}, {})

	assert caught.value.code == "ACTION_UNCONFIRMED"
	assert caught.value.replay_safe is False
	control.clear_write.assert_not_called()


def test_precheck_marker_outside_mapping_is_write_semantics(tmp_path: Path) -> None:
	"""响应不是映射时不能凭属性猜标记：按写语义处理（fail-closed）。"""
	assert actions._is_precheck_response([]) is False
	assert actions._is_precheck_response(None) is False
	assert actions._is_precheck_response("precheck") is False
	assert actions._is_precheck_response({"__cli_error_stage__": "precheck"}) is True


# ── 无 workflow_control 时（动作被直接调用）：不崩溃、语义不变 ──────────


def test_precheck_without_control_still_retryable(tmp_path: Path) -> None:
	platform = _Recruiter(_PREHECK_5XX)
	context = _context(tmp_path, platform, None)

	with pytest.raises(WorkflowActionError) as caught:
		actions._recruiter_reply(context, {"friend_id": 42, "message": "你好"}, {})

	assert caught.value.code == "NETWORK_ERROR"
	assert caught.value.recoverable is True
	assert caught.value.replay_safe is True
