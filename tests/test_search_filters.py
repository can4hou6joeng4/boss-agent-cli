"""Tests for search_filters module — list-page prefiltering and pipeline."""
import pytest

from boss_agent_cli.api import endpoints
from boss_agent_cli.search_filters import (
	SearchFilterCriteria,
	SearchUrlParseError,
	city_constraint,
	compute_match_score,
	parse_salary_range,
	parse_boss_search_url,
	meets_experience_threshold,
	meets_education_threshold,
	prefilter_job,
	resolve_search_code_params,
)


# ── Salary parsing ──────────────────────────────────────────────────

class TestParseSalaryRange:
	def test_standard(self):
		assert parse_salary_range("20-50K") == (20, 50)

	def test_with_bonus(self):
		assert parse_salary_range("25-50K·15薪") == (25, 50)

	def test_single_value(self):
		assert parse_salary_range("20K") == (20, 20)

	@pytest.mark.parametrize(
		"value",
		["10k-20k", "10K-20K", "8k-15k", "10k-20k·13薪"],
	)
	def test_dual_k_range_parses_both_ends(self, value):
		low, high = value.split("·")[0].upper().split("-")
		assert parse_salary_range(value) == (int(low.rstrip("K")), int(high.rstrip("K")))

	def test_mianyi(self):
		assert parse_salary_range("面议") is None

	def test_empty(self):
		assert parse_salary_range("") is None

	def test_garbage(self):
		assert parse_salary_range("薪资优厚") is None

	def test_below_range(self):
		assert parse_salary_range("3K以下") == (0, 3)

	@pytest.mark.parametrize(
		("value", "expected"),
		[
			("200-300元/天", (4.4, 6.6)),
			("￥150-200/天", (3.3, 4.4)),
			("¥150-200/天", (3.3, 4.4)),
			("150-200/天", (3.3, 4.4)),
			("150元/天", (3.3, 3.3)),
			("150/天", (3.3, 3.3)),
			("日薪150-200", (3.3, 4.4)),
			("日薪200", (4.4, 4.4)),
		],
	)
	def test_daily_salary_converted_by_22_workdays(self, value, expected):
		assert parse_salary_range(value) == expected

	@pytest.mark.parametrize("value", [None, 200, 20.5, ["200-300元/天"], {"salary": "20K"}])
	def test_non_string_returns_none(self, value):
		assert parse_salary_range(value) is None

	@pytest.mark.parametrize(
		"value",
		[
			"1" * 4301 + "K",
			"1" * 4301 + "-" + "2" * 4301 + "K",
			"1" * 4301 + "元/天",
			"日薪" + "1" * 4301,
			"1" * 400 + "-" + "2" * 400 + "元/天",
		],
	)
	def test_huge_digits_return_none_without_raising(self, value):
		assert parse_salary_range(value) is None


# ── URL and code parsing ────────────────────────────────────────────

class TestSearchUrlParsing:
	def test_parse_boss_search_url_with_filters(self):
		parsed = parse_boss_search_url(
			"https://www.zhipin.com/web/geek/jobs?query=Python&city=101280100&experience=102,104"
			"&degree=203&position=100101&page=2&unknown=1"
		)
		assert parsed.query == "Python"
		assert parsed.params == {
			"city": "101280100",
			"experience": "102,104",
			"degree": "203",
			"position": "100101",
		}
		assert parsed.page == 2

	def test_parse_boss_search_url_allows_position_only(self):
		parsed = parse_boss_search_url("https://www.zhipin.com/web/geek/jobs?position=100101")
		assert parsed.query == ""
		assert parsed.params == {"position": "100101"}

	def test_parse_boss_search_url_allows_filter_only_url(self):
		parsed = parse_boss_search_url("https://www.zhipin.com/web/geek/job?city=101280100&salary=406")
		assert parsed.query == ""
		assert parsed.params == {"city": "101280100", "salary": "406"}

	def test_parse_boss_search_url_rejects_external_host(self):
		with pytest.raises(SearchUrlParseError):
			parse_boss_search_url("https://example.com/web/geek/jobs?query=Python")

	@pytest.mark.parametrize(
		"url",
		[
			"https://WWW.ZHIPIN.COM/web/geek/jobs?query=Python",
			"HTTPS://WWW.ZHIPIN.COM/web/geek/jobs?query=Python",
			"https://www.zhipin.com:443/web/geek/jobs?query=Python",
			"http://www.zhipin.com:80/web/geek/jobs?query=Python",
			"https://www.zhipin.com./web/geek/jobs?query=Python",
		],
	)
	def test_parse_boss_search_url_normalizes_host_and_default_port(self, url):
		parsed = parse_boss_search_url(url)
		assert parsed.query == "Python"

	@pytest.mark.parametrize(
		"url",
		[
			"https://www.zhipin.com:444/web/geek/jobs?query=Python",
			"http://www.zhipin.com:443/web/geek/jobs?query=Python",
			"https://www.zhipin.com../web/geek/jobs?query=Python",
			"https://user@www.zhipin.com/web/geek/jobs?query=Python",
			"https://www.zhipin.com@evil.example/web/geek/jobs?query=Python",
		],
	)
	def test_parse_boss_search_url_rejects_non_default_port_or_userinfo(self, url):
		with pytest.raises(SearchUrlParseError):
			parse_boss_search_url(url)

	def test_parse_boss_search_url_wraps_invalid_port_as_parse_error(self):
		with pytest.raises(SearchUrlParseError):
			parse_boss_search_url("https://www.zhipin.com:bad/web/geek/jobs?query=Python")

	def test_resolve_search_code_params_supports_multiselect(self):
		params = resolve_search_code_params(experience="应届,3-5年", education="本科,硕士", job_type="全职,实习")
		assert params["experience"] == "102,105"
		assert params["degree"] == "203,204"
		assert params["jobType"] == "1901,1902"

	def test_resolve_search_code_params_salary_and_low_degrees(self):
		params = resolve_search_code_params(salary="3K以下,5-10K", education="初中及以下,中专/中技,高中")
		assert params["salary"] == "402,404"
		assert params["degree"] == "209,208,206"

	def test_resolve_search_code_params_dedupes_labels_sharing_a_code(self):
		"""兼容标签 10-15K 与 10-20K 同码，多选时只发一次，顺序保持首次出现。"""
		params = resolve_search_code_params(salary="10-15K,10-20K,20-50K,405")
		assert params["salary"] == "405,406"

	@pytest.mark.parametrize(
		("label", "code"),
		[
			("应届", "102"),
			("应届生", "102"),
			("应届毕业生", "102"),
			("在校/应届", "102"),
			# 在校生 保留 boss.yaml 的平台码 108；本地阈值排序仍按应届（0）处理。
			("在校生", "108"),
			("1年以下", "103"),
			("1年以内", "103"),
			("不限", "101"),
			("经验不限", "101"),
		],
	)
	def test_resolve_search_code_params_normalizes_experience_aliases(self, label, code):
		assert resolve_search_code_params(experience=label)["experience"] == code

	def test_resolve_search_code_params_experience_multiselect_keeps_codes(self):
		params = resolve_search_code_params(experience="应届生,3-5年,104,1年以下")
		assert params["experience"] == "102,105,104,103"

	def test_resolve_search_code_params_experience_unknown_still_rejects(self):
		with pytest.raises(ValueError, match=r"^未知经验要求: 2年"):
			resolve_search_code_params(experience="应届生,2年")

	def test_unknown_industry_label_suggests_close_matches(self):
		with pytest.raises(ValueError) as exc:
			resolve_search_code_params(industry="汽车")
		message = str(exc.value)
		assert message.startswith("未知行业类型: 汽车，相近的可选值: ")
		assert "新能源汽车" in message

	def test_unknown_label_without_close_match_lists_choices(self):
		"""没有相近值时不能只回「未知」，大表给出总数和样例，小表可直接全列。"""
		with pytest.raises(ValueError, match=r"^未知行业类型: 区块链，共 97 个可选值，例如: "):
			resolve_search_code_params(industry="区块链")
		with pytest.raises(ValueError, match=r"^未知公司规模: 巨型企业，可选值: "):
			resolve_search_code_params(scale="巨型企业")

	def test_salary_typo_suggests_canonical_label(self):
		with pytest.raises(ValueError, match="相近的可选值: 5-10K"):
			resolve_search_code_params(salary="5-10k")


# ── Experience threshold ────────────────────────────────────────────

class TestExperienceThreshold:
	def test_no_requirement(self):
		assert meets_experience_threshold("应届", None) is True

	def test_meets(self):
		assert meets_experience_threshold("3-5年", "1-3年") is True

	def test_below(self):
		assert meets_experience_threshold("应届", "3-5年") is False

	def test_equal(self):
		assert meets_experience_threshold("3-5年", "3-5年") is True

	def test_above(self):
		assert meets_experience_threshold("5-10年", "3-5年") is True

	def test_unknown_candidate(self):
		# Unknown experience strings should pass (no filtering)
		assert meets_experience_threshold("经验不限", "3-5年") is True

	@pytest.mark.parametrize("candidate", ["应届生", "应届毕业生", "在校/应届", "在校生", "1年以下"])
	def test_platform_aliases_below_requirement(self, candidate):
		assert meets_experience_threshold(candidate, "3-5年") is False

	def test_platform_aliases_meet_lower_requirement(self):
		assert meets_experience_threshold("1年以下", "1年以内") is True
		assert meets_experience_threshold("在校生", "应届") is True
		assert meets_experience_threshold("不限", "3-5年") is True

	def test_multi_value_requirement_uses_lowest_known_rank(self):
		assert meets_experience_threshold("应届生", "应届生,3-5年") is True
		assert meets_experience_threshold("1-3年", "3-5年,5-10年") is False


# ── Education threshold ─────────────────────────────────────────────

class TestEducationThreshold:
	def test_no_requirement(self):
		assert meets_education_threshold("大专", None) is True

	def test_meets(self):
		assert meets_education_threshold("本科", "本科") is True

	def test_above(self):
		assert meets_education_threshold("硕士", "本科") is True

	def test_below(self):
		assert meets_education_threshold("大专", "本科") is False

	def test_unknown(self):
		# Unknown should pass
		assert meets_education_threshold("学历不限", "本科") is True


# ── List-page prefilter ─────────────────────────────────────────────

def _make_raw(
	salary="20-50K",
	city="广州",
	experience="3-5年",
	education="本科",
):
	return {
		"salaryDesc": salary,
		"cityName": city,
		"jobExperience": experience,
		"jobDegree": education,
	}


class TestPrefilterJob:
	def test_all_pass(self):
		raw = _make_raw()
		criteria = SearchFilterCriteria(
			query="go",
			city="广州",
			salary="10-20K",
			experience="1-3年",
			education="本科",
		)
		ok, reasons = prefilter_job(raw, criteria)
		assert ok is True
		assert reasons == []

	def test_city_mismatch(self):
		raw = _make_raw(city="上海")
		criteria = SearchFilterCriteria(query="go", city="广州")
		ok, reasons = prefilter_job(raw, criteria)
		assert ok is False
		assert any("城市" in r for r in reasons)

	def test_salary_below(self):
		raw = _make_raw(salary="3-5K")
		criteria = SearchFilterCriteria(query="go", salary="20-50K")
		ok, reasons = prefilter_job(raw, criteria)
		assert ok is False
		assert any("薪资" in r for r in reasons)
		# 日志原因里不记录薪资原值与用户期望值（CodeQL private data，Issue #1394）。
		joined = " ".join(reasons)
		assert "3-5K" not in joined
		assert "20-50K" not in joined

	def test_salary_mianyi_pass(self):
		"""面议的薪资应该通过（无法判断）"""
		raw = _make_raw(salary="面议")
		criteria = SearchFilterCriteria(query="go", salary="20-50K")
		ok, reasons = prefilter_job(raw, criteria)
		assert ok is True

	def test_daily_salary_below_monthly_requirement(self):
		raw = _make_raw(salary="150元/天")
		criteria = SearchFilterCriteria(query="go", salary="10-20K")
		ok, reasons = prefilter_job(raw, criteria)
		assert ok is False
		assert any("薪资" in r for r in reasons)

	def test_dual_k_salary_desc_uses_upper_bound(self):
		raw = _make_raw(salary="10k-25k")
		criteria = SearchFilterCriteria(query="go", salary="20-50K")
		ok, reasons = prefilter_job(raw, criteria)
		assert ok is True
		assert reasons == []

	def test_education_below(self):
		raw = _make_raw(education="大专")
		criteria = SearchFilterCriteria(query="go", education="本科")
		ok, reasons = prefilter_job(raw, criteria)
		assert ok is False
		assert any("学历" in r for r in reasons)

	def test_experience_below(self):
		raw = _make_raw(experience="应届")
		criteria = SearchFilterCriteria(query="go", experience="3-5年")
		ok, reasons = prefilter_job(raw, criteria)
		assert ok is False
		assert any("经验" in r for r in reasons)

	@pytest.mark.parametrize("experience", ["应届生", "在校/应届", "1年以下", "在校生"])
	def test_experience_alias_below_requirement_rejected(self, experience):
		raw = _make_raw(experience=experience)
		criteria = SearchFilterCriteria(query="go", experience="3-5年")
		ok, reasons = prefilter_job(raw, criteria)
		assert ok is False
		assert any("经验" in r for r in reasons)

	@pytest.mark.parametrize("required", ["应届生", "在校/应届", "1年以下"])
	def test_experience_alias_low_requirement_passes(self, required):
		raw = _make_raw(experience="5-10年")
		criteria = SearchFilterCriteria(query="go", experience=required)
		ok, reasons = prefilter_job(raw, criteria)
		assert ok is True
		assert reasons == []

	def test_no_criteria_all_pass(self):
		"""No filter criteria means everything passes"""
		raw = _make_raw()
		criteria = SearchFilterCriteria(query="go")
		ok, reasons = prefilter_job(raw, criteria)
		assert ok is True

	def test_boss_internship_accepts_verified_response_type(self):
		raw = {**_make_raw(), "jobType": 4, "jobName": "产品实习生"}
		criteria = SearchFilterCriteria(query="产品", job_type="实习")

		ok, reasons = prefilter_job(raw, criteria, platform_name="zhipin")

		assert ok is True
		assert reasons == []

	def test_boss_internship_rejects_non_intern_even_when_title_says_intern(self):
		raw = {**_make_raw(), "jobType": 5, "jobName": "接受实习生"}
		criteria = SearchFilterCriteria(query="产品", job_type="实习")

		ok, reasons = prefilter_job(raw, criteria, platform_name="zhipin")

		assert ok is False
		assert any("jobType=5" in reason for reason in reasons)

	def test_boss_internship_rejects_missing_response_type(self):
		raw = {**_make_raw(), "jobName": "实习生"}
		criteria = SearchFilterCriteria(query="产品", raw_params={"jobType": "1902"})

		ok, reasons = prefilter_job(raw, criteria, platform_name="zhipin")

		assert ok is False
		assert any("jobType=None" in reason for reason in reasons)

	def test_other_platform_does_not_use_boss_response_enum(self):
		raw = {**_make_raw(), "jobName": "实习生"}
		criteria = SearchFilterCriteria(query="产品", job_type="实习")

		ok, reasons = prefilter_job(raw, criteria, platform_name="otherplat")

		assert ok is True
		assert reasons == []


class TestComputeMatchScore:
	def test_welfare_tag_scores_higher_than_description(self):
		item = {
			"title": "Golang 后端",
			"salary": "20-30K",
			"city": "广州",
			"experience": "3-5年",
			"education": "本科",
			"skills": ["Golang"],
			"welfare": ["双休"],
		}
		criteria = SearchFilterCriteria(
			query="golang",
			city="广州",
			salary="20-50K",
			experience="3-5年",
			education="本科",
		)

		tag_score = compute_match_score(item, ["双休(标签)"], criteria)
		desc_score = compute_match_score(item, ["双休(描述)"], criteria)

		assert 0 <= desc_score < tag_score <= 100

	def test_welfare_more_matches_score_higher(self):
		item = {
			"title": "Python 后端",
			"salary": "20-30K",
			"city": "广州",
			"experience": "3-5年",
			"education": "本科",
			"skills": ["Python"],
			"welfare": ["双休", "五险一金"],
		}
		criteria = SearchFilterCriteria(
			query="python",
			city="广州",
			salary="20-50K",
			experience="3-5年",
			education="本科",
		)

		one = compute_match_score(item, ["双休(标签)"], criteria)
		two = compute_match_score(item, ["双休(标签)", "五险一金(标签)"], criteria)

		assert two > one
		assert compute_match_score(item, ["双休(标签)", "五险一金(标签)"], criteria) == two


# ── 全国：不限城市 ──────────────────────────────────────────


def test_nationwide_city_resolves_to_platform_code():
	assert endpoints.CITY_CODES["全国"] == "100010000"
	for city, code in (("嘉兴", "101210300"), ("徐州", "101190800"), ("香港", "101320100")):
		assert endpoints.CITY_CODES[city] == code


def test_nationwide_city_is_no_local_city_constraint():
	assert city_constraint("全国") is None
	assert city_constraint("杭州") == "杭州"
	assert city_constraint(None) is None


def test_nationwide_search_does_not_prefilter_every_job_by_city():
	"""全国不是具体城市名：本地预筛不能因为 cityName 不含「全国」就把职位全排除。"""
	criteria = SearchFilterCriteria(query="后端", city="全国")
	ok, reasons = prefilter_job({"jobName": "后端", "cityName": "杭州"}, criteria)
	assert ok, reasons


def test_specific_city_prefilter_still_rejects_other_cities():
	criteria = SearchFilterCriteria(query="后端", city="杭州")
	ok, reasons = prefilter_job({"jobName": "后端", "cityName": "上海"}, criteria)
	assert not ok
	assert reasons == ["城市不匹配: 上海 != 杭州"]
