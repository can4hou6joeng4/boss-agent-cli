import json
from unittest.mock import patch

import pytest
from click.testing import CliRunner
from boss_agent_cli.main import cli
from boss_agent_cli.search_filters import _check_welfare_in_text, match_all_welfare, resolve_welfare_keywords


def _make_job_raw(job_id="j1", welfare=None, security_id="sec_1"):
	return {
		"encryptJobId": job_id,
		"jobName": "Go 开发",
		"brandName": "TestCo",
		"salaryDesc": "20K",
		"cityName": "广州",
		"areaDistrict": "天河区",
		"jobExperience": "3-5年",
		"jobDegree": "本科",
		"skills": ["Golang"],
		"welfareList": welfare or [],
		"brandIndustry": "互联网",
		"brandScaleName": "100-499人",
		"brandStageName": "A轮",
		"bossName": "李",
		"bossTitle": "HR",
		"bossOnline": True,
		"securityId": security_id,
	}


def _ctx_mock(mock_cls):
	instance = mock_cls.return_value
	instance.__enter__ = lambda self: self
	instance.__exit__ = lambda self, *a: None
	instance.is_success.side_effect = lambda response: response.get("code", 0) in (0, 200)
	instance.unwrap_data.side_effect = lambda response: response.get("zpData") if "zpData" in response else response.get("data")
	return instance


@patch("boss_agent_cli.commands.search.try_save_index")
@patch("boss_agent_cli.commands.search.CacheStore")
@patch("boss_agent_cli.commands.search.get_platform_instance")
@patch("boss_agent_cli.commands.search.AuthManager")
def test_welfare_filter_tag_match(mock_auth, mock_client_cls, mock_cache_cls, mock_save):
	"""福利筛选：标签直接匹配不需要查详情"""
	mock_cache = _ctx_mock(mock_cache_cls)
	mock_cache.is_greeted.return_value = False
	mock_cache.reserve_crawl_budget.return_value = 0.0
	mock_client = _ctx_mock(mock_client_cls)
	mock_client.search_jobs.return_value = {
		"zpData": {
			"hasMore": False,
			"jobList": [
				_make_job_raw("j1", welfare=["双休", "五险一金"], security_id="sec_1"),
			],
		},
	}

	runner = CliRunner()
	result = runner.invoke(cli, ["--json", "search", "golang", "--welfare", "双休"])
	assert result.exit_code == 0
	parsed = json.loads(result.output)
	assert parsed["ok"] is True
	assert len(parsed["data"]) == 1
	assert parsed["data"][0]["job_id"] == "j1"
	# 标签已匹配，不需要查详情
	mock_client.job_card.assert_not_called()


@patch("boss_agent_cli.commands.search.try_save_index")
@patch("boss_agent_cli.commands.search.CacheStore")
@patch("boss_agent_cli.commands.search.get_platform_instance")
@patch("boss_agent_cli.commands.search.AuthManager")
def test_welfare_filter_detail_fallback(mock_auth, mock_client_cls, mock_cache_cls, mock_save):
	"""福利筛选：标签不够时并行查详情"""
	mock_cache = _ctx_mock(mock_cache_cls)
	mock_cache.is_greeted.return_value = False
	mock_cache.reserve_crawl_budget.return_value = 0.0
	mock_client = _ctx_mock(mock_client_cls)
	mock_client.search_jobs.return_value = {
		"zpData": {
			"hasMore": False,
			"jobList": [
				_make_job_raw("j1", welfare=[], security_id="sec_1"),
			],
		},
	}
	mock_client.job_card.return_value = {
		"zpData": {
			"jobCard": {
				"postDescription": "本岗位提供双休、五险一金等福利",
			},
		},
	}

	runner = CliRunner()
	result = runner.invoke(cli, ["--json", "search", "golang", "--welfare", "双休"])
	assert result.exit_code == 0
	parsed = json.loads(result.output)
	assert parsed["ok"] is True
	assert len(parsed["data"]) == 1
	# 确认调用了 job_card 查详情
	mock_client.job_card.assert_called_once()


@patch("boss_agent_cli.commands.search.try_save_index")
@patch("boss_agent_cli.commands.search.CacheStore")
@patch("boss_agent_cli.commands.search.get_platform_instance")
@patch("boss_agent_cli.commands.search.AuthManager")
def test_welfare_filter_data_envelope_detail_fallback(mock_auth, mock_client_cls, mock_cache_cls, mock_save):
	"""code/data 包络（非 zpData）也应支持 search --welfare 的详情补抓。"""
	mock_cache = _ctx_mock(mock_cache_cls)
	mock_cache.is_greeted.return_value = False
	mock_cache.reserve_crawl_budget.return_value = 0.0
	mock_client = _ctx_mock(mock_client_cls)
	mock_client.search_jobs.return_value = {
		"code": 200,
		"data": {
			"hasMore": False,
			"jobList": [
				_make_job_raw("j1", welfare=[], security_id="sec_1"),
			],
		},
	}
	mock_client.job_card.return_value = {
		"code": 200,
		"data": {
			"jobCard": {
				"postDescription": "本岗位提供周末双休和五险一金",
			},
		},
	}

	runner = CliRunner()
	result = runner.invoke(cli, ["--json", "search", "golang", "--welfare", "双休"])
	assert result.exit_code == 0
	parsed = json.loads(result.output)
	assert parsed["ok"] is True
	assert parsed["data"][0]["job_id"] == "j1"
	assert "双休(描述)" in parsed["data"][0]["welfare_match"]
	mock_client.job_card.assert_called_once_with("sec_1", "")


def test_search_click_keeps_welfare_option():
	"""--welfare 必须持续暴露在 search CLI help 中。"""
	runner = CliRunner()
	result = runner.invoke(cli, ["search", "--help"])
	assert result.exit_code == 0
	assert "--welfare" in result.output
	assert "福利筛选" in result.output


def test_match_all_welfare_skips_non_string_list_elements():
	"""welfareList 元素漂移不能把整次筛选变成 TypeError（Issue #1329）。"""
	assert match_all_welfare(
		[("双休", resolve_welfare_keywords("双休"))],
		[123, {"x": 1}, None, "双休"],
		"",
	) == ["双休(标签)"]


def test_match_all_welfare_ignores_non_string_description():
	assert match_all_welfare([("双休", ["双休"])], ["五险一金"], None) == []


@patch("boss_agent_cli.commands.search.try_save_index")
@patch("boss_agent_cli.commands.search.CacheStore")
@patch("boss_agent_cli.commands.search.get_platform_instance")
@patch("boss_agent_cli.commands.search.AuthManager")
def test_welfare_filter_tolerates_non_string_list_element(mock_auth, mock_client_cls, mock_cache_cls, mock_save):
	"""混合数组里的坏元素不影响其余标签命中（Issue #1329）。"""
	mock_cache = _ctx_mock(mock_cache_cls)
	mock_cache.is_greeted.return_value = False
	mock_cache.reserve_crawl_budget.return_value = 0.0
	mock_client = _ctx_mock(mock_client_cls)
	mock_client.search_jobs.return_value = {
		"zpData": {
			"hasMore": False,
			"jobList": [_make_job_raw("j1", welfare=["双休", 123], security_id="sec_1")],
		},
	}

	result = CliRunner().invoke(cli, ["--json", "search", "golang", "--welfare", "双休"])

	assert result.exit_code == 0
	parsed = json.loads(result.output)
	assert parsed["ok"] is True
	assert parsed["data"][0]["job_id"] == "j1"
	assert "双休(标签)" in parsed["data"][0]["welfare_match"]


@patch("boss_agent_cli.commands.search.try_save_index")
@patch("boss_agent_cli.commands.search.CacheStore")
@patch("boss_agent_cli.commands.search.get_platform_instance")
@patch("boss_agent_cli.commands.search.AuthManager")
def test_welfare_detail_fallback_tolerates_non_string_list_element(
	mock_auth, mock_client_cls, mock_cache_cls, mock_save
):
	"""列表全为坏元素时仍按详情描述判断，不落 INTERNAL_ERROR（Issue #1329）。"""
	mock_cache = _ctx_mock(mock_cache_cls)
	mock_cache.is_greeted.return_value = False
	mock_cache.reserve_crawl_budget.return_value = 0.0
	mock_client = _ctx_mock(mock_client_cls)
	mock_client.search_jobs.return_value = {
		"zpData": {
			"hasMore": False,
			"jobList": [_make_job_raw("j1", welfare=[123, None], security_id="sec_1")],
		},
	}
	mock_client.job_card.return_value = {"zpData": {"jobCard": {"postDescription": "本岗位周末双休"}}}

	result = CliRunner().invoke(cli, ["--json", "search", "golang", "--welfare", "双休"])

	assert result.exit_code == 0
	parsed = json.loads(result.output)
	assert parsed["ok"] is True
	assert "双休(描述)" in parsed["data"][0]["welfare_match"]


class TestWelfareAsciiWordBoundary:
	@pytest.mark.parametrize(
		("keyword", "text", "expected"),
		[
			("Go", "Google", False),
			("Go", "Golang", False),
			("Go", "Django", False),
			("Go", "Go 后端", True),
			("Go", "-Go-", True),
			("Go", "Go", True),
			("Django", "Django REST framework", True),
			("Django", "DjangoREST", False),
			("Java", "JavaScript", False),
			("Java", "Java 开发", True),
			("AI", "Maintained", False),
			("AI", "EMAIL", False),
			("AI", "TRAINING", False),
			("AI", "AI工具", True),
			("AI", "AI Engineer", True),
			("AI", "使用AI工具开发", True),
			("SQL", "MySQL", False),
			("SQL", "PostgreSQL", False),
			("SQL", "SQL,Python", True),
			("SQL", "熟悉 SQL 优化", True),
			("C++", "C++Builder", False),
			("C++", "使用 C++ 开发", True),
			("C++", "C++开发", True),
			("R&D", "R&D 团队", True),
			("R&D", "R&DTeam", False),
			("Work Life", "Work Life Balance", True),
			("Work Life", "Work Lifestyle", False),
			("Work Life", "Network Life", False),
		],
	)
	def test_ascii_keyword_requires_ascii_word_boundary(self, keyword, text, expected):
		assert _check_welfare_in_text([keyword], text) is expected

	@pytest.mark.parametrize(
		("keyword", "text", "expected"),
		[
			("Go", "go 后端", False),
			("AI", "ai 工具", False),
			("ai", "AI 工具", False),
			("SQL", "sql 优化", False),
			("AI", "AI 工具", True),
		],
	)
	def test_welfare_matching_keeps_case_sensitivity(self, keyword, text, expected):
		assert _check_welfare_in_text([keyword], text) is expected

	@pytest.mark.parametrize(
		("keywords", "text", "expected"),
		[
			(["双休"], "周末双休", True),
			(["双休"], "双休日", True),
			(["五险一金"], "缴纳五险一金", True),
			(resolve_welfare_keywords("双休"), "入职即享周末双休", True),
			(["AI工具"], "使用AI工具开发", True),
			(["C++开发"], "熟悉C++开发", True),
			(["双休"], "弹性工作", False),
		],
	)
	def test_non_ascii_keywords_keep_substring_matching(self, keywords, text, expected):
		assert _check_welfare_in_text(keywords, text) is expected

	@pytest.mark.parametrize("keyword", ["", "   ", "\t\n"])
	def test_blank_keyword_never_matches(self, keyword):
		assert _check_welfare_in_text([keyword], "任意文本") is False
		assert _check_welfare_in_text([keyword], "") is False

	def test_non_string_keywords_are_skipped_without_crashing(self):
		assert _check_welfare_in_text(["", "  ", None, 123, {"x": 1}, "Go"], "Go 后端") is True
		assert _check_welfare_in_text(["", "  ", None, 123, {"x": 1}], "Go 后端") is False
		assert _check_welfare_in_text([], "任意文本") is False


def test_match_all_welfare_applies_ascii_boundary_to_tags_and_description():
	assert match_all_welfare([("Go", ["Go"])], ["Google"], "Go 后端") == ["Go(描述)"]
	assert match_all_welfare([("Go", ["Go"])], ["Google"], "Experience with Google Cloud") == []
	assert match_all_welfare([("Go", ["Go"])], ["Go"], "Google") == ["Go(标签)"]
	assert match_all_welfare([("AI", ["AI"])], ["EMAIL", "TRAINING"], "Maintained by AI team") == ["AI(描述)"]
	assert match_all_welfare(
		[("Go", ["Go"]), ("AI", ["AI"])],
		["Google", "Go"],
		"AI 工具",
	) == ["Go(标签)", "AI(描述)"]


def test_match_all_welfare_skips_blank_and_non_string_keywords():
	assert match_all_welfare([("Go", ["", "  "])], ["Go 后端"], "") == []
	assert match_all_welfare([("Go", ["Go", None, 123])], ["Go 后端"], "") == ["Go(标签)"]
	assert match_all_welfare([("Go", [None, 123])], ["Go 后端"], "") == []


@patch("boss_agent_cli.commands.search.try_save_index")
@patch("boss_agent_cli.commands.search.CacheStore")
@patch("boss_agent_cli.commands.search.get_platform_instance")
@patch("boss_agent_cli.commands.search.AuthManager")
def test_search_welfare_ascii_keyword_boundary_end_to_end(mock_auth, mock_client_cls, mock_cache_cls, mock_save):
	"""搜索入口：--welfare Go 不把标签 Google 或描述里的 Google 当命中。"""
	mock_cache = _ctx_mock(mock_cache_cls)
	mock_cache.is_greeted.return_value = False
	mock_cache.reserve_crawl_budget.return_value = 0.0
	mock_client = _ctx_mock(mock_client_cls)
	mock_client.search_jobs.return_value = {
		"zpData": {
			"hasMore": False,
			"jobList": [
				_make_job_raw("j-google-tag", welfare=["Google"], security_id="sec_google_tag"),
				_make_job_raw("j-google-desc", welfare=[], security_id="sec_google_desc"),
				_make_job_raw("j-go", welfare=["Go 后端"], security_id="sec_go"),
			],
		},
	}

	def _job_card(security_id, lid=""):
		if security_id == "sec_google_desc":
			return {"zpData": {"jobCard": {"postDescription": "Experience with Google Cloud"}}}
		return {"zpData": {"jobCard": {"postDescription": ""}}}

	mock_client.job_card.side_effect = _job_card

	result = CliRunner().invoke(cli, ["--json", "search", "golang", "--welfare", "Go"])

	assert result.exit_code == 0
	parsed = json.loads(result.output)
	assert parsed["ok"] is True
	assert [row["job_id"] for row in parsed["data"]] == ["j-go"]
	assert parsed["data"][0]["welfare_match"] == "✅ Go(标签)"
	assert {call.args[0] for call in mock_client.job_card.call_args_list} == {
		"sec_google_tag",
		"sec_google_desc",
	}
