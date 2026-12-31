"""code 37 语境分类器契约测试 — 锁定「明确 token 过期才刷新，其余 fail closed」。"""
from unittest.mock import MagicMock

import pytest

from boss_agent_cli.api.zhipin_errors import (
	classify_code_37,
	classify_greet_response,
	is_platform_success_code,
	response_message,
)
from boss_agent_cli.platforms.zhipin import BossPlatform


@pytest.mark.parametrize(
	("response", "expected"),
	[
		({"code": 37, "message": "stoken 已过期"}, "token_expired"),
		({"code": 37, "message": "登录状态已失效"}, "token_expired"),
		({"code": 37, "message": "环境存在异常"}, "environment_risk"),
		({"code": 37, "message": "请求失败"}, "environment_risk"),
		({"code": 37, "msg": "认证过期"}, "token_expired"),
		({"code": 37, "zpData": "环境存在异常"}, "environment_risk"),
		({"code": 37, "error": "stoken 已过期"}, "token_expired"),
	],
)
def test_classify_code_37_by_message(response: dict, expected: str) -> None:
	assert classify_code_37(response) == expected


@pytest.mark.parametrize(
	"response",
	[
		{"code": 37},
		{"code": 37, "message": ""},
		{"code": 37, "message": None},
		{"code": 37, "message": 123},
		{},
	],
)
def test_ambiguous_code_37_fails_closed_as_environment_risk(response: dict) -> None:
	"""message 缺失 / 为空 / 非字符串时必须保守归为环境风险。"""
	assert classify_code_37(response) == "environment_risk"


# ── is_platform_success_code 真值表矩阵（Issue #3613）─────────────────
#
# 实现是 ``(type(value) is int and value == 0) or value == "0"``：只接受整数零与
# 整数字符串零。这组矩阵锁定正向路径（0 / "0"）与全部边界形态，拦截把判定退化成
# ``value == 0`` 的改动（那会让 float 零 ``0.0`` 与布尔 ``False`` 漏进成功集合）。

@pytest.mark.parametrize(
	("value", "expected"),
	[
		(0, True),
		("0", True),
		# 布尔不是状态码（Issue #1599）：False == 0 会把 code=false 误判为成功。
		(False, False),
		(True, False),
		# type(value) is int 排除 float 零：value == 0 会让它漏进来。
		(0.0, False),
		(1, False),
		(-1, False),
		("00", False),
		(" 0", False),
		("0.0", False),
		("", False),
		(None, False),
		([], False),
		({}, False),
	],
)
def test_is_platform_success_code_truth_table(value: object, expected: bool) -> None:
	assert is_platform_success_code(value) is expected


def test_platform_success_code_float_zero_is_not_success() -> None:
	"""float 零必须判失败：``type(value) is int`` 排除了它，锁住这个退化点。"""
	assert is_platform_success_code(0.0) is False


@pytest.mark.parametrize("code", [0, "0"])
def test_zhipin_platform_is_success_accepts_both_success_shapes(code: object) -> None:
	"""消费端回归：platforms 的 is_success 对整数 0 与字符串 "0" 均判成功。"""
	platform = BossPlatform(MagicMock())
	assert platform.is_success({"code": code}) is True


def test_zhipin_platform_is_success_rejects_bool_code() -> None:
	"""消费端回归：布尔不是状态码，is_success 不得把 code=false 判成功。"""
	platform = BossPlatform(MagicMock())
	assert platform.is_success({"code": False}) is False


# ── response_message 安全叶子提取（Issue #2283）─────────────────────


@pytest.mark.parametrize(
	("response", "expected"),
	[
		({"message": "顶层文案", "zpData": {"bizData": {"toast": "嵌套"}}}, "顶层文案"),
		({"msg": "msg 顶层", "zpData": {"toast": "zp toast"}}, "msg 顶层"),
		({"message": "   ", "zpData": {"bizData": {"toast": "  嵌套 toast  "}}}, "嵌套 toast"),
		({"zpData": {"toast": "zp toast"}}, "zp toast"),
		({"zpData": {"bizData": {"chatRemindDialog": {"title": "开聊提醒", "content": "正文"}}}}, "开聊提醒"),
		({"zpData": {"chatRemindDialog": {"content": "对话框正文", "text": "次级文本"}}}, "对话框正文"),
		({"chatRemindDialog": {"subTitle": "副标题", "desc": "描述", "text": "正文"}}, "副标题"),
		({"chatRemindDialog": {"desc": "描述"}}, "描述"),
		({"chatRemindDialog": {"text": "正文"}}, "正文"),
		({"code": 0, "message": "  正常提示  "}, "正常提示"),
	],
)
def test_response_message_reads_known_safe_leaf_text(response: dict, expected: str) -> None:
	assert response_message(response) == expected


@pytest.mark.parametrize(
	"response",
	[
		{"code": 0, "zpData": {"bizData": {"toast": {"token": "SECRET"}, "unknown": "SECRET"}}},
		{"code": 0, "zpData": {"bizData": {"chatRemindDialog": {"title": ["SECRET"], "extra": "SECRET"}}}},
		{"code": 0, "chatRemindDialog": {"title": {"token": "SECRET"}, "content": 123}},
		{"code": 0, "zpData": {"bizData": {"toast": None}, "chatRemindDialog": "SECRET"}},
	],
)
def test_response_message_never_serializes_unknown_or_container_values(response: dict) -> None:
	assert response_message(response) == ""
	assert "SECRET" not in response_message(response)


def test_response_message_ignores_secret_siblings_of_safe_leaf() -> None:
	response = {"code": 0, "zpData": {"bizData": {"toast": " 可公开提示 ", "secret": "SECRET"}}}
	assert response_message(response) == "可公开提示"


@pytest.mark.parametrize(
	"response",
	[
		None,
		[],
		"raw",
		{},
		{"zpData": None},
		{"zpData": []},
		{"zpData": {"bizData": "x"}},
		{"zpData": {"bizData": {"toast": 123}}},
		{"zpData": {"bizData": {"chatRemindDialog": "x"}}},
	],
)
def test_response_message_ignores_malformed_shapes(response: object) -> None:
	assert response_message(response) == ""  # type: ignore[arg-type]


def test_response_message_dict_subclass_failure_returns_empty() -> None:
	class BrokenDict(dict):
		def get(self, key, default=None):  # type: ignore[override]
			raise RuntimeError("broken mapping")

	assert response_message(BrokenDict(code=37)) == ""
	assert classify_greet_response(BrokenDict(code=0)) is None


# ── greet 响应保守分类 ─────────────────────────────────────────────


@pytest.mark.parametrize(
	("response", "expected_message"),
	[
		({"code": 0, "zpData": {"bizData": {"toast": "今日主动沟通人数已达上限"}}}, "今日主动沟通人数已达上限"),
		({"code": 0, "zpData": {"chatRemindDialog": {"title": "今日沟通上限"}}}, "今日沟通上限"),
		({"code": 0, "message": "今日沟通人数已达上限"}, "今日沟通人数已达上限"),
		({"code": "0", "zpData": {"bizData": {"toast": "打招呼次数已达上限"}}}, "打招呼次数已达上限"),
		({"code": 9, "zpData": {"bizData": {"toast": "今日主动沟通人数已达上限"}}}, "今日主动沟通人数已达上限"),
	],
)
def test_classify_greet_response_detects_limit_including_nested(response: dict, expected_message: str) -> None:
	assert classify_greet_response(response) == ("GREET_LIMIT", expected_message)


@pytest.mark.parametrize(
	"response",
	[
		{"code": 0, "zpData": {"bizData": {"chatRemindDialog": {"title": "开聊提醒", "content": "点击继续"}}}},
		{"code": 0, "zpData": {"chatRemindDialog": {"content": "开聊提醒"}}},
		{"code": 0, "chatRemindDialog": {"title": "开聊提醒"}},
		{"code": 0, "message": "开聊提醒"},
		{"code": "0", "zpData": {"bizData": {"toast": "开聊提醒"}}},
	],
)
def test_classify_greet_response_chat_remind_is_unknown(response: dict) -> None:
	result = classify_greet_response(response)
	assert result is not None
	assert result[0] == "ACTION_UNCONFIRMED"
	assert "开聊提醒" in result[1]


@pytest.mark.parametrize(
	"response",
	[
		{"code": 0, "zpData": {}},
		{"code": 0, "zpData": {"bizData": {"toast": "打招呼成功"}}},
		{"code": 0, "zpData": {"bizData": {"toast": "打招呼成功", "chatRemindDialog": {"title": "开聊提醒"}}}},
		{"code": 0, "message": "发送成功"},
		{"code": 9, "zpData": {"bizData": {"chatRemindDialog": {"title": "开聊提醒"}}}},
		# 风控码优先于额度文案，不能把 ACCOUNT_RISK / ENVIRONMENT_RISK 改成 GREET_LIMIT。
		{"code": 36, "zpData": {"bizData": {"toast": "今日主动沟通人数已达上限"}}},
		{"code": "37", "zpData": {"bizData": {"chatRemindDialog": {"title": "开聊提醒"}}}},
		{"code": False, "zpData": {"bizData": {"toast": "今日主动沟通人数已达上限"}}},
		None,
		[],
		"raw",
	],
)
def test_classify_greet_response_keeps_normal_success_and_ignores_non_greet_shapes(response: object) -> None:
	assert classify_greet_response(response) is None
	# 风控码仍由 parse_error 按原有硬边界归类。
	if isinstance(response, dict) and response.get("code") in (36, "37"):
		platform = BossPlatform(MagicMock())
		assert platform.parse_error(response)[0] in {"ACCOUNT_RISK", "ENVIRONMENT_RISK", "TOKEN_REFRESH_FAILED"}


def test_boss_platform_greet_outcome_override_only_changes_greet_flow() -> None:
	platform = BossPlatform(MagicMock())
	dialog_response = {"code": 0, "zpData": {"bizData": {"chatRemindDialog": {"title": "开聊提醒"}}}}
	limit_response = {"code": 0, "zpData": {"bizData": {"toast": "今日主动沟通人数已达上限"}}}

	assert platform.greet_outcome_override(limit_response) == ("GREET_LIMIT", "今日主动沟通人数已达上限")
	assert platform.greet_outcome_override(dialog_response) == ("ACTION_UNCONFIRMED", "开聊提醒")
	assert platform.greet_outcome_override({"code": 0, "zpData": {}}) is None
	# 平台包络的 is_success 口径不变，只有 greet 流程显式消费 override。
	assert platform.is_success(limit_response) is True
	assert platform.is_success(dialog_response) is True
