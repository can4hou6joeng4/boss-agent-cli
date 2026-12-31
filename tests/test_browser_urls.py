"""平台 URL 主机判定：尾点与大小写归一化，拒绝子串和端口陷阱。"""

import pytest

from boss_agent_cli.api.browser_urls import is_secure_zhipin_url, is_zhipin_url


@pytest.mark.parametrize(
	"url",
	[
		"https://zhipin.com./web/passport/zp/verify.html",
		"https://www.zhipin.com./web/passport/zp/403.html?code=31",
		"https://WWW.ZHIPIN.COM./web/geek/jobs",
		"https://sub.zhipin.com./web/geek/jobs",
	],
)
def test_is_zhipin_url_normalizes_trailing_dot_and_case(url: str) -> None:
	assert is_zhipin_url(url) is True


@pytest.mark.parametrize(
	"url",
	[
		"https://evilzhipin.com/web/geek/jobs",
		"https://not-zhipin.com/web/geek/jobs",
		"https://zhipin.com.evil.test/web/geek/jobs",
		"https://zhipin.com.evil.test./web/geek/jobs",
		"https://www.zhipin.com@evil.test/web/geek/jobs",
		"https://evil.test/?next=https://www.zhipin.com/",
		"/web/passport/zp/verify.html",
	],
)
def test_is_zhipin_url_rejects_lookalike_hosts(url: str) -> None:
	assert is_zhipin_url(url) is False


@pytest.mark.parametrize(
	("url", "expected"),
	[
		("https://zhipin.com./web/passport/zp/verify.html", True),
		("https://www.zhipin.com.:443/web/passport/zp/verify.html", True),
		("https://www.zhipin.com.:8443/web/passport/zp/verify.html", False),
		("https://evilzhipin.com./web/passport/zp/verify.html", False),
		("https://zhipin.com.evil.test./web/passport/zp/verify.html", False),
		("https://www.zhipin.com../web/passport/zp/verify.html", False),
		("https://zhipin.com@evil.test./web/geek/jobs", False),
	],
)
def test_is_secure_zhipin_url_keeps_host_and_port_guards(url: str, expected: bool) -> None:
	assert is_secure_zhipin_url(url) is expected
