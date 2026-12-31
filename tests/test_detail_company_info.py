"""detail.company_info 的共享归一、双通道一致性与 TTY 展示。"""

import io
import json
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from click.testing import CliRunner
from rich.console import Console

from boss_agent_cli.api.models import JobDetail, company_info_from_brand
from boss_agent_cli.display import render_job_detail
from boss_agent_cli.main import cli
from boss_agent_cli.services.job_card import build_job_from_card

_EMPTY_COMPANY_INFO = {"industry": "", "scale": "", "stage": ""}

# 按接口审计目录中的 job_card 字段构造的离线真实形状卡片：只有 brandName，
# 不含任何行业 / 规模 / 融资阶段字段。
_REAL_CARD = {
	"encryptJobId": "enc_card_001",
	"jobName": "Browser 职位",
	"brandName": "CardCo",
	"salaryDesc": "20K",
	"cityName": "北京",
	"experienceName": "3-5年",
	"degreeName": "本科",
	"postDescription": "卡片描述",
	"address": "北京",
	"jobLabels": ["Go"],
	"bossName": "王HR",
	"bossTitle": "HR",
	"activeTimeDesc": "刚刚活跃",
	"jobType": 0,
	"daysPerWeekDesc": "5天",
	"leastMonthDesc": "3个月",
	"payTypeDesc": "月薪",
}


def _ctx_mock(mock_cls: Any) -> Any:
	instance = mock_cls.return_value
	instance.__enter__ = lambda self: self
	instance.__exit__ = lambda self, *a: None
	instance.unwrap_data.side_effect = lambda response: (
		response.get("zpData") if "zpData" in response else response.get("data")
	)
	instance.is_success.side_effect = lambda response: response.get("code", 0) in (0, 200)
	return instance


def _detail_response(brand_info: Any = None, *, include_brand: bool = True) -> dict[str, Any]:
	zp_data: dict[str, Any] = {
		"jobInfo": {
			"jobName": "Go 开发",
			"salaryDesc": "30K",
			"experienceName": "3-5年",
			"degreeName": "本科",
			"cityName": "北京",
			"postDescription": "职位描述",
			"jobLabels": ["Golang", "K8s"],
			"encryptId": "enc_001",
		},
		"bossInfo": {"name": "张总", "title": "CTO", "activeTimeDesc": "刚刚活跃"},
	}
	if include_brand:
		zp_data["brandComInfo"] = brand_info
	return {"code": 0, "zpData": zp_data}


def _invoke_detail(
	tmp_path: Path,
	*,
	argv: list[str],
	detail_response: dict[str, Any] | None = None,
	card_response: dict[str, Any] | None = None,
) -> tuple[int, dict[str, Any]]:
	"""在离线 mock 边界下跑 detail CLI，返回退出码与 JSON 信封。"""
	with (
		patch("boss_agent_cli.commands.detail.AuthManager"),
		patch("boss_agent_cli.commands.detail.get_platform_instance") as mock_platform_cls,
		patch("boss_agent_cli.commands.detail.CacheStore") as mock_cache_cls,
	):
		mock_cache = _ctx_mock(mock_cache_cls)
		mock_cache.get_job_id.return_value = ""
		mock_cache.is_greeted.return_value = False
		mock_platform = _ctx_mock(mock_platform_cls)
		if detail_response is not None:
			mock_platform.job_detail.return_value = detail_response
		if card_response is not None:
			mock_platform.job_card.return_value = card_response
		result = CliRunner().invoke(cli, ["--data-dir", str(tmp_path), *argv])
		return result.exit_code, json.loads(result.output)


def test_company_info_from_brand_normalizes_to_fixed_shape() -> None:
	assert company_info_from_brand(
		{"industryName": "互联网", "scaleName": "100-499", "stageName": "A轮"}
	) == {"industry": "互联网", "scale": "100-499", "stage": "A轮"}
	assert company_info_from_brand({"industryName": "互联网"}) == {
		"industry": "互联网",
		"scale": "",
		"stage": "",
	}
	assert company_info_from_brand(None) == _EMPTY_COMPANY_INFO
	assert company_info_from_brand(["not-a-dict"]) == _EMPTY_COMPANY_INFO
	assert company_info_from_brand({
		"industryName": {"nested": "bad"},
		"scaleName": float("nan"),
		"stageName": "   ",
	}) == _EMPTY_COMPANY_INFO


@pytest.mark.parametrize(
	("brand_info", "expected"),
	[
		(
			{"industryName": "互联网", "scaleName": "100-499", "stageName": "A轮"},
			{"industry": "互联网", "scale": "100-499", "stage": "A轮"},
		),
		({}, _EMPTY_COMPANY_INFO),
		(
			{"industryName": ["bad"], "scaleName": {"bad": 1}, "stageName": float("inf")},
			_EMPTY_COMPANY_INFO,
		),
	],
)
def test_job_detail_from_api_parity_with_company_info_from_brand(
	brand_info: dict[str, Any], expected: dict[str, str]
) -> None:
	raw = _detail_response(brand_info)["zpData"]
	detail = JobDetail.from_api(raw)

	assert detail.company_info == company_info_from_brand(brand_info) == expected
	assert detail.to_dict()["company_info"] == expected


def test_detail_httpx_envelope_includes_company_info(tmp_path: Path) -> None:
	response = _detail_response({
		"brandName": "TestCo",
		"industryName": "互联网",
		"scaleName": "100-499",
		"stageName": "A轮",
	})
	exit_code, parsed = _invoke_detail(
		tmp_path,
		argv=["detail", "sec_001", "--job-id", "enc_001"],
		detail_response=response,
	)

	assert exit_code == 0
	assert parsed["ok"] is True
	assert parsed["command"] == "detail"
	assert parsed["data"]["company"] == "TestCo"
	assert parsed["data"]["company_info"] == {
		"industry": "互联网",
		"scale": "100-499",
		"stage": "A轮",
	}


@pytest.mark.parametrize(
	("include_brand", "brand_info", "expected"),
	[
		(False, None, _EMPTY_COMPANY_INFO),
		(True, {}, _EMPTY_COMPANY_INFO),
		(
			True,
			{
				"brandName": "TestCo",
				"industryName": {"bad": "shape"},
				"scaleName": ["100-499"],
				"stageName": float("nan"),
			},
			_EMPTY_COMPANY_INFO,
		),
		(
			True,
			{"brandName": "TestCo", "industryName": "互联网", "scaleName": "   ", "stageName": None},
			{"industry": "互联网", "scale": "", "stage": ""},
		),
	],
)
def test_detail_httpx_normalizes_missing_or_drifted_company_info(
	tmp_path: Path,
	include_brand: bool,
	brand_info: Any,
	expected: dict[str, str],
) -> None:
	exit_code, parsed = _invoke_detail(
		tmp_path,
		argv=["detail", "sec_001", "--job-id", "enc_001"],
		detail_response=_detail_response(brand_info, include_brand=include_brand),
	)

	assert exit_code == 0
	assert parsed["ok"] is True
	assert parsed["data"]["company_info"] == expected


def test_detail_browser_envelope_company_info_matches_card_mapping(tmp_path: Path) -> None:
	card_response = {"code": 0, "zpData": {"jobCard": dict(_REAL_CARD)}}
	exit_code, parsed = _invoke_detail(
		tmp_path,
		argv=["detail", "sec_card"],
		card_response=card_response,
	)

	assert exit_code == 0
	assert parsed["ok"] is True
	assert parsed["data"]["title"] == "Browser 职位"
	assert parsed["data"]["company"] == "CardCo"
	assert parsed["data"]["company_info"] == _EMPTY_COMPANY_INFO
	assert parsed["data"]["company_info"] == build_job_from_card(
		dict(_REAL_CARD), security_id="sec_card", greeted=False
	)["company_info"]


@pytest.mark.parametrize(
	("card_extra", "expected"),
	[
		(
			{"brandComInfo": {"industryName": "互联网", "scaleName": "100-499", "stageName": "A轮"}},
			{"industry": "互联网", "scale": "100-499", "stage": "A轮"},
		),
		(
			{"brandIndustry": "互联网", "brandScaleName": "100-499", "brandStageName": "A轮"},
			{"industry": "互联网", "scale": "100-499", "stage": "A轮"},
		),
		(
			{"industryName": "互联网", "scaleName": "100-499", "stageName": "A轮"},
			{"industry": "互联网", "scale": "100-499", "stage": "A轮"},
		),
		(
			{"brandComInfo": {"industryName": "互联网"}, "brandScaleName": "100-499"},
			{"industry": "互联网", "scale": "100-499", "stage": ""},
		),
		(
			{"brandComInfo": "not-a-dict", "brandIndustry": {"bad": 1}, "scale": float("nan")},
			_EMPTY_COMPANY_INFO,
		),
	],
)
def test_build_job_from_card_company_info_sources(
	card_extra: dict[str, Any], expected: dict[str, str]
) -> None:
	card = {**_REAL_CARD, **card_extra}
	result = build_job_from_card(card, security_id="sec_card", greeted=False)

	assert result["company"] == "CardCo"
	assert result["company_info"] == expected


def _render_detail(monkeypatch: pytest.MonkeyPatch, data: dict[str, Any]) -> str:
	stream = io.StringIO()
	console = Console(file=stream, force_terminal=False, width=120)
	monkeypatch.setattr("boss_agent_cli.display.console", console)
	render_job_detail(data)
	return stream.getvalue()


def test_render_job_detail_shows_non_empty_company_info(monkeypatch: pytest.MonkeyPatch) -> None:
	output = _render_detail(
		monkeypatch,
		{
			"title": "Go",
			"salary": "20K",
			"company": "TestCo",
			"company_info": {"industry": "互联网", "scale": "100-499", "stage": "A轮"},
		},
	)

	assert "company: TestCo" in output
	assert "industry: 互联网 | scale: 100-499 | stage: A轮" in output


def test_render_job_detail_omits_empty_or_drifted_company_info(
	monkeypatch: pytest.MonkeyPatch,
) -> None:
	base = {"title": "Go", "salary": "20K", "company": "TestCo"}
	for company_info in (
		None,
		"not-a-dict",
		{},
		{"industry": "", "scale": "   ", "stage": None},
		{"industry": {"bad": 1}, "scale": float("nan"), "stage": True},
	):
		output = _render_detail(monkeypatch, {**base, "company_info": company_info})
		assert "company: TestCo" in output
		assert "industry:" not in output
		assert "scale:" not in output
		assert "stage:" not in output
		assert "None" not in output
		assert "nan" not in output
		assert "True" not in output


def test_render_job_detail_escapes_company_info_markup(monkeypatch: pytest.MonkeyPatch) -> None:
	output = _render_detail(
		monkeypatch,
		{
			"title": "Go",
			"salary": "20K",
			"company": "TestCo",
			"company_info": {
				"industry": "互联网[red]X[/red]",
				"scale": "100-499",
				"stage": "A轮",
			},
		},
	)

	assert "[red]X[/red]" in output
