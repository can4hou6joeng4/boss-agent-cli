"""hr resume 解析的回退链（Issue #3221）。

- 载荷选择按「有可用 ``geekDetailInfo`` 内容」优先，而不是只看容器真假：
  ``zpData`` 有键但无内容、已解包正文带 ``data`` 兄弟键时都要继续回退。
- ``_first_str`` 跳过纯空白字符串，空白主键不能遮蔽合法回退值。
"""

from boss_agent_cli.services.resume_parser import _first_str, parse_resume

REAL = {"geekDetailInfo": {"geekBaseInfo": {"name": "real"}}}


def test_unwrapped_body_with_data_sibling_key_keeps_resume() -> None:
	assert parse_resume(REAL)["basic"]["name"] == "real"
	assert parse_resume({**REAL, "data": {"x": 1}})["basic"]["name"] == "real"


def test_zpdata_without_content_falls_back_to_data() -> None:
	assert parse_resume({"zpData": {"geekDetailInfo": None}, "data": REAL})["basic"]["name"] == "real"
	assert parse_resume({"zpData": {"geekDetailInfo": {}}, "data": REAL})["basic"]["name"] == "real"
	assert parse_resume({"zpData": {"geekDetailInfo": []}, "data": REAL})["basic"]["name"] == "real"


def test_zpdata_with_content_wins_over_data_sibling() -> None:
	primary = {"geekDetailInfo": {"geekBaseInfo": {"name": "primary"}}}
	secondary = {"geekDetailInfo": {"geekBaseInfo": {"name": "secondary"}}}
	assert parse_resume({"zpData": primary, "data": secondary})["basic"]["name"] == "primary"


def test_no_usable_payload_returns_empty_structure() -> None:
	resume = parse_resume({})
	assert resume["basic"]["name"] == ""
	assert resume["education"] == []


def test_first_str_skips_whitespace_primary() -> None:
	assert _first_str({"degreeDesc": "  ", "degreeName": "硕士"}, "degreeDesc", "degreeName") == "硕士"


def test_first_str_strips_returned_value() -> None:
	assert _first_str({"degreeDesc": " 本科 "}, "degreeDesc") == "本科"


def test_first_str_all_blank_returns_empty() -> None:
	assert _first_str({"degreeDesc": "  ", "degreeName": "\t"}, "degreeDesc", "degreeName") == ""


def test_education_degree_falls_back_from_blank_primary() -> None:
	parsed = parse_resume(
		{
			"zpData": {
				"geekDetailInfo": {
					"geekEduExpList": [
						{"degreeDesc": "  ", "degreeName": "硕士", "startYearMonStr": " ", "startDateDesc": "2020.09"},
					],
				},
			},
		},
	)
	assert parsed["education"][0]["degree"] == "硕士"
	assert parsed["education"][0]["start"] == "2020.09"
