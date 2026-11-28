"""Issue #3247 / #3248：聊天工具的整数转换上限与非有限浮点编码。"""

import math
import sys

import pytest

from boss_agent_cli.services.chat_utils import (
	message_text_value,
	message_type_label,
	stable_uid,
	_message_id,
)


_MAX_DIGITS = sys.get_int_max_str_digits()
_MAX_INT = 10**_MAX_DIGITS - 1  # 正好达到默认上限，str() 合法
_OVER_MAX_INT = 10 ** (_MAX_DIGITS + 1) - 1


@pytest.mark.skipif(_MAX_DIGITS == 0, reason="解释器关闭了整数转换上限")
def test_max_length_integer_is_still_usable() -> None:
	assert len(str(_MAX_INT)) == _MAX_DIGITS

	assert message_text_value(_MAX_INT) == str(_MAX_INT)
	assert stable_uid(_MAX_INT) == str(_MAX_INT)
	assert _message_id({"id": _MAX_INT, "msgId": "fallback"}) == _MAX_INT
	assert message_type_label(_MAX_INT) == f"其他({_MAX_INT})"


@pytest.mark.skipif(_MAX_DIGITS == 0, reason="解释器关闭了整数转换上限")
def test_integer_beyond_conversion_limit_is_missing() -> None:
	assert message_text_value(_OVER_MAX_INT) is None
	assert stable_uid(_OVER_MAX_INT) == ""
	assert _message_id({"id": _OVER_MAX_INT, "msgId": "fallback"}) == "fallback"
	assert message_type_label(_OVER_MAX_INT) == "其他"


@pytest.mark.parametrize("value", [float("nan"), float("inf"), -float("inf")])
def test_nonfinite_float_is_not_a_type_label(value: float) -> None:
	assert not math.isfinite(value)

	assert message_type_label(value) == "其他"
	assert message_text_value(value) is None


def test_known_codes_and_boolean_keep_existing_labels() -> None:
	assert message_type_label(1) == "文本"
	assert message_type_label(99) == "其他(99)"
	assert message_type_label(True) == "其他(True)"
	assert message_type_label(None) == "其他"
