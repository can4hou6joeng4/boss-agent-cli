"""code 37 语境分类器契约测试 — 锁定「明确 token 过期才刷新，其余 fail closed」。"""
from unittest.mock import MagicMock

import pytest

from boss_agent_cli.api.zhipin_errors import classify_code_37, is_platform_success_code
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
