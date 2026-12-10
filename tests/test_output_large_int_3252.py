"""Issue #3252：输出归一不能误杀可序列化的 4300 位整数。"""

import json
import sys

import pytest

from boss_agent_cli.cli_operation import identity_for_name
from boss_agent_cli.output import envelope_success, json_safe_value


_MAX_DIGITS = sys.get_int_max_str_digits()
_MAX_INT = 10**_MAX_DIGITS - 1  # 恰好达到默认上限，json.dumps 合法
_OVER_MAX_INT = 10**(_MAX_DIGITS + 1) - 1


@pytest.mark.skipif(_MAX_DIGITS == 0, reason="解释器关闭了整数转换上限")
def test_json_safe_value_keeps_largest_serializable_integer() -> None:
	assert len(str(_MAX_INT)) == _MAX_DIGITS

	assert json_safe_value(_MAX_INT) == _MAX_INT
	assert json_safe_value({"big": _MAX_INT}) == {"big": _MAX_INT}
	assert json_safe_value([_MAX_INT]) == [_MAX_INT]


@pytest.mark.skipif(_MAX_DIGITS == 0, reason="解释器关闭了整数转换上限")
def test_envelope_normalization_keeps_big_int_when_sibling_has_nan() -> None:
	# NaN 让快路径 json.dumps 失败，信封改走 json_safe_value 归一；合法的
	# 大整数不能被同一趟归一误删。
	payload = json.loads(envelope_success("status", {"big": _MAX_INT, "bad": float("nan")}, identity=identity_for_name('status')))

	assert payload["data"]["big"] == _MAX_INT
	assert payload["data"]["bad"] is None


@pytest.mark.skipif(_MAX_DIGITS == 0, reason="解释器关闭了整数转换上限")
def test_json_safe_value_drops_integer_beyond_conversion_limit() -> None:
	assert json_safe_value(_OVER_MAX_INT) is None
	assert json_safe_value({"big": _OVER_MAX_INT}) == {"big": None}


def test_json_safe_value_keeps_bool_and_normal_integers() -> None:
	assert json_safe_value(True) is True
	assert json_safe_value(False) is False
	assert json_safe_value(2**63) == 2**63
