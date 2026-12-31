"""security_page 的错误里必须带上命中的页面路径（Issue #488）。

否则用户只能报告 `risk_source=security_page`，无法区分 verify.html（安全校验）
与 security.html（风险页），维护者也就没法判断成因。
"""

import pytest

from boss_agent_cli.api.client import AccountRiskError
from boss_agent_cli.api.zhipin_errors import (
	is_security_verification_response,
	platform_risk_page_response,
	raise_platform_risk_response,
)


@pytest.mark.parametrize(
	"path",
	["/web/passport/zp/verify.html", "/web/passport/zp/security.html"],
)
def test_security_page_response_carries_the_path(path: str) -> None:
	response = platform_risk_page_response(url=f"https://www.zhipin.com{path}")

	assert response is not None
	assert response["__cli_risk_source__"] == "security_page"
	assert response["path"] == path


def test_security_page_error_details_include_the_path() -> None:
	response = platform_risk_page_response(url="https://www.zhipin.com/web/passport/zp/verify.html")

	with pytest.raises(AccountRiskError) as caught:
		raise_platform_risk_response(response)

	assert caught.value.details["risk_source"] == "security_page"
	assert caught.value.details["path"] == "/web/passport/zp/verify.html"


def test_ordinary_page_has_no_path_in_details_contract() -> None:
	"""没有命中时函数返回 None，不受新增字段影响。"""
	assert platform_risk_page_response(url="https://www.zhipin.com/web/geek/jobs") is None


@pytest.mark.parametrize(
	"url",
	[
		"https://zhipin.com./web/passport/zp/verify.html",
		"https://www.zhipin.com./web/passport/zp/verify.html",
		"https://WWW.ZHIPIN.COM./web/passport/zp/verify.html",
		"https://sub.zhipin.com./web/passport/zp/security.html",
		"/web/passport/zp/verify.html",
	],
)
def test_security_verification_normalizes_platform_host(url: str) -> None:
	"""主机尾点、大小写与子域尾点都必须命中官方安全验证页；相对路径保持原口径。"""
	assert is_security_verification_response(url=url) is True

	response = platform_risk_page_response(url=url)
	assert response is not None
	assert response["code"] == 36
	assert response["__cli_platform_code__"] is None
	assert response["__cli_risk_source__"] == "security_page"


@pytest.mark.parametrize(
	("url", "expected_code", "expected_message"),
	[
		(
			"https://www.zhipin.com./web/passport/zp/403.html?code=31",
			31,
			"平台限制当前访问环境 (code 31)，请在官方页面核实后显式恢复",
		),
		(
			"https://WWW.ZHIPIN.COM./web/passport/zp/403.html?code=32",
			32,
			"平台返回访问受限页，请在官方页面核实后显式恢复",
		),
		(
			"https://sub.zhipin.com./web/passport/zp/403.html?code=31",
			31,
			"平台限制当前访问环境 (code 31)，请在官方页面核实后显式恢复",
		),
		(
			"/web/passport/zp/403.html?code=32",
			32,
			"平台返回访问受限页，请在官方页面核实后显式恢复",
		),
	],
)
def test_restricted_page_normalizes_platform_host_and_keeps_exact_code(
	url: str, expected_code: int, expected_message: str
) -> None:
	"""尾点/大小写/子域尾点不能漏判 403 页，并保留 code=31/32 的精确原因。"""
	assert is_security_verification_response(url=url) is False

	response = platform_risk_page_response(url=url)
	assert response is not None
	assert response["code"] == expected_code
	assert response["message"] == expected_message
	assert response["__cli_platform_code__"] == expected_code
	assert response["__cli_risk_source__"] == "access_restricted_page"


@pytest.mark.parametrize(
	"url",
	[
		"https://example.com/web/passport/zp/verify.html",
		"https://evilzhipin.com/web/passport/zp/verify.html",
		"https://zhipin.com.evil.test/web/passport/zp/verify.html",
		"https://www.zhipin.com.evil.test/web/passport/zp/403.html?code=31",
		"https://zhipin.com@evil.test/web/passport/zp/verify.html",
	],
)
def test_non_platform_hosts_are_rejected(url: str) -> None:
	assert is_security_verification_response(url=url) is False
	assert platform_risk_page_response(url=url) is None
