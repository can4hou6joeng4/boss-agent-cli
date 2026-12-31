"""职位纯文本分享卡：helper、CLI 开关、TTY 渲染与 MCP 参数映射。"""

from __future__ import annotations

import io
import json
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from click.testing import CliRunner
from rich.console import Console

from boss_agent_cli.display import render_job_detail
from boss_agent_cli.main import cli
from boss_agent_cli.mcp_args import _build_args
from boss_agent_cli.services.job_share import build_job_share_text


def _full_detail(**overrides: Any) -> dict[str, Any]:
	detail: dict[str, Any] = {
		"job_id": "enc_123",
		"title": "高级后端工程师",
		"company": "某某科技",
		"salary": "30-50K·14薪",
		"city": "北京",
		"district": "朝阳区",
		"experience": "3-5年",
		"education": "本科",
		"skills": ["Go", "Kubernetes"],
		"boss_name": "张总",
		"boss_title": "CTO",
		"boss_active": "刚刚活跃",
		"address": "北京市朝阳区望京",
		"description": "负责后端服务设计与开发。\n参与架构演进。",
		"security_id": "SECRET-SID-001",
		"lid": "SECRET-LID-001",
		"company_info": {"industry": "互联网", "scale": "100-499人", "stage": "B轮"},
	}
	detail.update(overrides)
	return detail


def test_full_card_field_order_and_content() -> None:
	detail = _full_detail()
	text = build_job_share_text(detail)
	expected = (
		"职位：高级后端工程师\n"
		"公司：某某科技\n"
		"薪资：30-50K·14薪\n"
		"地点：北京 · 朝阳区\n"
		"条件：3-5年 · 本科\n"
		"技能：Go、Kubernetes\n"
		"招聘人：张总（CTO，刚刚活跃）\n"
		"工作地址：北京市朝阳区望京\n"
		"职位详情：\n"
		"负责后端服务设计与开发。\n"
		"参与架构演进。\n"
		"职位链接：https://www.zhipin.com/job_detail/enc_123.html"
	)
	assert text == expected
	assert "SECRET-SID-001" not in text
	assert "SECRET-LID-001" not in text
	assert "company_info" not in text
	assert "互联网" not in text


def test_long_description_is_kept_in_full() -> None:
	desc = "长描述" * 250 + "\n第二段" + "内容" * 150
	text = build_job_share_text(_full_detail(description=desc))
	assert len(desc) > 500
	assert f"职位详情：\n{desc}" in text
	assert "已省略" not in text
	assert desc in text


def test_control_chars_and_escape_sequences_are_cleaned() -> None:
	desc = (
		"\x1b[31m红字\x1b[0m\n"
		"链接\x1b]8;;https://evil.example\x07点我\x1b]8;;\x07\n"
		"响铃\x07与C1\x9b2J结束\x9d0;标题\x9c"
	)
	text = build_job_share_text(
		_full_detail(
			title="\x1b[1m资深\x1b[0m开发",
			description=desc,
			skills=["Go\x1b[0m", 1, "", None, "K8s"],
		)
	)
	for raw in ("\x1b", "\x07", "\x9b", "\x9d", "\x9c"):
		assert raw not in text
	for leaked in ("[31m", "[0m", "[1m", "]8;;", "https://evil.example", "0;标题"):
		assert leaked not in text
	assert "职位：资深开发" in text
	assert "技能：Go、K8s" in text
	assert "红字" in text
	assert "链接点我" in text
	assert "响铃与C1结束" in text
	desc_block = text.split("职位详情：\n", 1)[1].split("\n职位链接：", 1)[0]
	assert desc_block.splitlines() == ["红字", "链接点我", "响铃与C1结束"]


def test_non_string_title_and_fields_do_not_leak_repr() -> None:
	text = build_job_share_text({
		"title": 123,
		"company": ["公司"],
		"salary": {"amount": 1},
		"city": True,
		"experience": None,
		"education": 10**5000,
		"skills": "Go, K8s",
		"boss_name": 1,
		"address": ["地址"],
		"description": {"text": "描述"},
		"job_id": ["enc"],
	})
	assert text == ""


@pytest.mark.parametrize("salary", ["", "   ", "\t\n", "面议", " 面议 ", None, 123])
def test_unusable_salary_line_is_omitted(salary: Any) -> None:
	text = build_job_share_text(_full_detail(salary=salary))
	assert "薪资：" not in text


@pytest.mark.parametrize("job_id", [None, "", "   ", True, False, 0, 4.5, [], {"id": "x"}])
def test_missing_or_unusable_job_id_omits_link(job_id: Any) -> None:
	text = build_job_share_text(_full_detail(job_id=job_id))
	assert "职位链接：" not in text
	assert "https://www.zhipin.com" not in text


def test_job_id_is_normalized_before_link() -> None:
	assert "职位链接：https://www.zhipin.com/job_detail/enc_123.html" in build_job_share_text(
		_full_detail(job_id="  enc_123  ")
	)
	assert "职位链接：https://www.zhipin.com/job_detail/42.html" in build_job_share_text(
		_full_detail(job_id=42)
	)


def test_partial_fields_omit_dangling_separators() -> None:
	text = build_job_share_text({
		"title": "岗位",
		"city": "上海",
		"experience": "1-3年",
		"skills": [1, "", "  ", "Python", None],
		"boss_name": "李经理",
		"boss_title": "技术总监",
	})
	assert "地点：上海" in text
	assert "条件：1-3年" in text
	assert "条件：1-3年 ·" not in text
	assert "技能：Python" in text
	assert "招聘人：李经理（技术总监）" in text

	only_active = build_job_share_text({"education": "硕士", "boss_active": "今日活跃"})
	assert "条件：硕士" in only_active
	assert "招聘人：今日活跃" in only_active

	boss_only_name = build_job_share_text({"boss_name": "王HR"})
	assert "招聘人：王HR" in boss_only_name


def test_empty_or_drifted_detail_does_not_raise() -> None:
	assert build_job_share_text({}) == ""
	assert build_job_share_text(None) == ""  # type: ignore[arg-type]
	assert build_job_share_text([]) == ""  # type: ignore[arg-type]
	mixed = build_job_share_text(_full_detail(skills=[{"x": 1}, True, 3], boss_title=None, boss_active=""))
	assert "技能：" not in mixed
	assert "招聘人：张总" in mixed


class _Platform:
	def __init__(self, response: dict[str, Any]) -> None:
		self.response = response

	def __enter__(self) -> _Platform:
		return self

	def __exit__(self, *args: Any) -> None:
		return None

	def job_detail(self, job_id: str) -> dict[str, Any]:
		return self.response

	def job_card(self, *args: Any) -> dict[str, Any]:
		return {"code": 0, "zpData": {"jobCard": {}}}

	def is_success(self, response: dict[str, Any]) -> bool:
		return response.get("code") == 0

	def unwrap_data(self, response: dict[str, Any]) -> Any:
		return response.get("zpData")

	def parse_error(self, response: dict[str, Any]) -> tuple[str, str]:
		return ("UNKNOWN", "error")


def _cli_detail_payload(tmp_path: Path, extra_argv: list[str]) -> tuple[dict[str, Any], str]:
	description = "完整职位描述" * 120 + "\x1b[31m\n第二行\x1b[0m"
	response = {
		"code": 0,
		"zpData": {
			"jobInfo": {
				"jobName": "后端工程师",
				"salaryDesc": "30K",
				"cityName": "上海",
				"experienceName": "3-5年",
				"degreeName": "本科",
				"postDescription": description,
				"address": "上海市浦东新区",
				"jobLabels": ["Go", "MySQL"],
			},
			"bossInfo": {"name": "李经理", "title": "技术总监", "activeTimeDesc": "今日活跃"},
			"brandComInfo": {"brandName": "测试公司", "industryName": "互联网"},
		},
	}
	data_dir = tmp_path / "data"
	platform = _Platform(response)
	with (
		patch("boss_agent_cli.commands.detail.AuthManager"),
		patch("boss_agent_cli.commands.detail.get_platform_instance", return_value=platform),
	):
		result = CliRunner().invoke(
			cli,
			["--json", "--data-dir", str(data_dir), "detail", "secret-sid-abc", "--job-id", "enc_cli_001", *extra_argv],
		)
	assert result.exit_code == 0, result.output
	payload = json.loads(result.stdout)
	assert payload["ok"] is True
	return payload, description


def test_cli_share_text_default_off(tmp_path: Path) -> None:
	payload, _ = _cli_detail_payload(tmp_path, [])
	assert "share_text" not in payload["data"]
	assert payload["data"]["title"] == "后端工程师"


def test_cli_share_text_enabled(tmp_path: Path) -> None:
	payload, description = _cli_detail_payload(tmp_path, ["--share-text"])
	data = payload["data"]
	assert isinstance(data["share_text"], str)
	share_text = data["share_text"]
	assert share_text == build_job_share_text(data)
	assert f"职位详情：\n{description.replace(chr(27) + '[31m', '').replace(chr(27) + '[0m', '')}" in share_text
	assert "body" not in share_text
	assert "职位：后端工程师" in share_text
	assert "公司：测试公司" in share_text
	assert "地点：上海" in share_text
	assert "招聘人：李经理（技术总监，今日活跃）" in share_text
	assert "职位链接：https://www.zhipin.com/job_detail/enc_cli_001.html" in share_text
	assert "\x1b" not in share_text
	assert "secret-sid-abc" not in share_text
	assert "share_text" in data and data["title"] == "后端工程师"


def _render_detail(monkeypatch: pytest.MonkeyPatch, data: dict[str, Any]) -> str:
	stream = io.StringIO()
	console = Console(file=stream, force_terminal=False, width=120)
	monkeypatch.setattr("boss_agent_cli.display.console", console)
	render_job_detail(data)
	return stream.getvalue()


def test_tty_render_share_text_block(monkeypatch: pytest.MonkeyPatch) -> None:
	base = {
		"title": "后端工程师",
		"company": "测试公司",
		"security_id": "s1",
		"job_id": "j1",
	}
	without = _render_detail(monkeypatch, base)
	assert "share text" not in without

	share_text = "职位：后端工程师\n职位详情：\n[red]强调[/red][unclosed 字面量"
	with_share = _render_detail(monkeypatch, {**base, "share_text": share_text})
	assert "share text" in with_share
	assert "[red]强调[/red][unclosed" in with_share
	assert "职位：后端工程师" in with_share
	assert "职位详情：" in with_share


def test_mcp_build_args_maps_share_text_boolean() -> None:
	assert _build_args(
		"boss_detail", {"security_id": "s1", "job_id": "j1", "lid": "l1", "share_text": True}
	) == ["detail", "s1", "--job-id", "j1", "--lid", "l1", "--share-text"]
	base = ["detail", "s1", "--job-id", "j1"]
	assert _build_args("boss_detail", {"security_id": "s1", "job_id": "j1"}) == base
	assert _build_args("boss_detail", {"security_id": "s1", "job_id": "j1", "share_text": False}) == base
	assert _build_args("boss_detail", {"security_id": "s1", "job_id": "j1", "share_text": "false"}) == base
	assert _build_args("boss_detail", {"security_id": "s1", "job_id": "j1", "share_text": 1}) == base
