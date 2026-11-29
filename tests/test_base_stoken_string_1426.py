"""Issue #1426：基类默认刷新判定与两个子类同口径。

`_BaseHttpClient._should_refresh_token_response` 只比较整数 37，字符串 `"37"`
会漏刷新。当前 `BossClient` / `BossRecruiterClient` 都覆写了该方法，基类
路径只在未来新平台直接继承时可达；这里直接对基类默认实现做参数化断言。
全部离线。
"""

from __future__ import annotations

from typing import Any

from boss_agent_cli.api._base_client import _BaseHttpClient


class _StubClient(_BaseHttpClient):
	"""只设置类属性，绕过 __init__：默认刷新判定不碰实例状态。"""

	_CODE_STOKEN_EXPIRED = 37


def _should_refresh(data: dict[str, Any]) -> bool:
	client = object.__new__(_StubClient)
	return client._should_refresh_token_response(data)


def test_accepts_integer_and_string_stoken_code() -> None:
	assert _should_refresh({"code": 37, "message": "stoken 已过期"}) is True
	assert _should_refresh({"code": "37", "message": "stoken 已过期"}) is True


def test_environment_risk_code_37_is_not_token_expired() -> None:
	assert _should_refresh({"code": "37", "message": "环境异常"}) is False
	assert _should_refresh({"code": 37, "message": "环境异常"}) is False


def test_other_codes_do_not_refresh() -> None:
	assert _should_refresh({"code": 0}) is False
	assert _should_refresh({}) is False
