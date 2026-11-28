"""向导结果菜单 / 详情面板的取值回退与 watch 结果展示（Issue #3205）。"""

import io
from typing import Any

import pytest
from rich.console import Console

from boss_agent_cli import display
from boss_agent_cli.wizard import prompts, renderer


class _ScriptedMenu:
	def __init__(self, selections: list[str], texts: list[str] | None = None) -> None:
		self._selections = iter(selections)
		self._texts = iter(texts or [])
		self.titles: list[str] = []
		self.options: list[list[Any]] = []

	def select(
		self,
		title: str,
		options: Any,
		*,
		default: str | None = None,
		allow_back: bool = True,
		allow_exit: bool = True,
		clear_before: bool = True,
	) -> str:
		self.titles.append(title)
		self.options.append(list(options))
		return next(self._selections)

	def text(self, label: str, *, default: str = "", required: bool = True) -> str:
		return next(self._texts)


@pytest.fixture
def rendered(monkeypatch: pytest.MonkeyPatch) -> io.StringIO:
	stream = io.StringIO()
	monkeypatch.setattr(display, "console", Console(file=stream, force_terminal=False, width=200, emoji=False))
	return stream


def test_first_value_skips_unusable_values() -> None:
	assert prompts._first_value(
		{"title": {"bad": 1}, "jobName": "后端工程师"}, ("title", "jobName")
	) == "后端工程师"
	assert prompts._first_value({"a": True, "b": "ok"}, ("a", "b")) == "ok"
	assert prompts._first_value({"a": "   ", "b": "ok"}, ("a", "b")) == "ok"


def test_result_menu_job_container_title_falls_back_to_job_name() -> None:
	options = prompts._result_menu_options(
		[
			{
				"title": {"bad": 1},
				"jobName": "后端工程师",
				"company": {"bad": 1},
				"brandName": "公司乙",
				"salary": "20-30K",
			}
		],
		kind="job",
	)

	assert "后端工程师" in options[0].label
	assert options[0].description.startswith("公司乙")


def test_job_follow_up_skips_unusable_identifiers() -> None:
	menu = _ScriptedMenu(["apply"])

	result = prompts._candidate_job_follow_up(
		menu,
		{
			"security_id": {"bad": 1},
			"securityId": "sid-ok",
			"job_id": 0,
			"encryptJobId": "enc-ok",
		},
		"zhipin",
	)

	assert result is not None
	assert result.inputs["security_id"] == "sid-ok"
	assert result.inputs["job_id"] == "enc-ok"
	assert "apply" in [option.value for option in menu.options[0]]


def test_extract_job_payload_keeps_scalar_fallbacks() -> None:
	payload = renderer._extract_job_payload(
		{
			"data": {
				"job": {
					"title": True,
					"jobName": "后端工程师",
					"company": "示例公司",
					"skills": True,
					"jobLabels": ["Python", "SQL"],
					"description": "JD",
					"job_id": True,
					"encryptJobId": "enc-ok",
				}
			}
		}
	)

	assert payload is not None
	assert payload["title"] == "后端工程师"
	assert payload["skills"] == ["Python", "SQL"]
	assert payload["job_id"] == "enc-ok"


def _watch_run() -> dict[str, Any]:
	return {
		"status": "completed",
		"role": "candidate",
		"goal": "watch",
		"last_result": {
			"data": {
				"name": "后端监控",
				"new_count": 2,
				"seen_count": 3,
				"total_count": 5,
				"new_items": [
					{"title": "Python 工程师", "company": "甲公司", "salary": "20-30K"},
					{"title": "Go 工程师", "company": "乙公司", "salary": "25-35K"},
				],
			}
		},
	}


def test_watch_run_panel_shows_total_seen_and_new_items(rendered: io.StringIO) -> None:
	renderer.render_run(_watch_run())

	text = rendered.getvalue()
	assert "命中" in text
	assert "已见" in text
	assert "Python 工程师" in text


def test_watch_run_new_items_expose_job_follow_up() -> None:
	run = _watch_run()

	assert prompts.has_result_follow_up(run) is True
	resolved = prompts._resolve_list_follow_up(run)
	assert resolved is not None
	items, kind, _builder = resolved
	assert kind == "job"
	assert [item["title"] for item in items] == ["Python 工程师", "Go 工程师"]
