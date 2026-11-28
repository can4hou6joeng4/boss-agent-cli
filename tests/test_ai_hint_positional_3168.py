"""ai 命令的位置参数提示必须可直接重放（Issue #3168）。

简历名是用户可控的自由文本：以 ``-`` 开头时，直接拼进 ``ai optimize <名>`` /
``resume show <名>`` 等提示会被 click 当成选项；``--jd`` / ``--format`` 追加在
简历名之后时，``--`` 之后又会被当成普通参数。位置参数统一走
``positional_hint``，选项放在它之前。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from click.testing import CliRunner

from boss_agent_cli.commands import ai_cmd
from boss_agent_cli.display import boss_command
from boss_agent_cli.main import cli

_RUN = "-dash"


class FakeAIService:
	def __init__(self, payload: dict[str, Any]) -> None:
		self.payload = payload

	def chat(
		self,
		messages: list[dict[str, str]],
		*,
		temperature: float | None = None,
		max_tokens: int | None = None,
	) -> str:
		return json.dumps(self.payload, ensure_ascii=False)


@pytest.fixture
def fake_ai(monkeypatch: pytest.MonkeyPatch) -> None:
	monkeypatch.setattr(ai_cmd, "_require_ai_service", lambda ctx: object())


@pytest.fixture
def fake_service(monkeypatch: pytest.MonkeyPatch) -> Any:
	def install(payload: dict[str, Any]) -> FakeAIService:
		service = FakeAIService(payload)
		monkeypatch.setattr(ai_cmd, "_require_ai_service", lambda ctx: service)
		return service

	return install


def _invoke(data_dir: Path, *args: str) -> Any:
	return CliRunner().invoke(cli, ["--json", "--data-dir", str(data_dir), *args])


def _envelope(result: Any) -> dict[str, Any]:
	return json.loads(result.stdout)


def _init_resume(data_dir: Path, name: str) -> None:
	result = _invoke(data_dir, "resume", "init", "--name", name, "--template", "default")
	assert result.exit_code == 0, result.output
	assert _envelope(result)["ok"] is True


def _hint(command: str, data_dir: Path) -> str:
	return boss_command(command, platform_name="zhipin", data_dir=data_dir.resolve())


def test_corrupt_dash_resume_delete_hint_replays(tmp_path: Path, fake_ai: None) -> None:
	_init_resume(tmp_path, _RUN)
	(tmp_path / "resumes" / f"{_RUN}.json").write_text("{", encoding="utf-8")

	result = _invoke(tmp_path, "ai", "optimize", "--jd", "hi", "--", _RUN)
	assert result.exit_code == 1, result.output
	payload = _envelope(result)
	assert payload["error"]["code"] == "RESUME_FILE_INVALID"
	expected = _hint(f"resume delete -- {_RUN}", tmp_path)
	assert expected in payload["error"]["recovery_action"]
	assert expected in payload["hints"]["next_actions"]

	replay = _invoke(tmp_path, "resume", "delete", "--", _RUN)
	assert replay.exit_code == 0, replay.output
	assert _envelope(replay)["ok"] is True
	assert not (tmp_path / "resumes" / f"{_RUN}.json").exists()


def test_optimize_success_hints_put_options_first(tmp_path: Path, fake_service: Any) -> None:
	_init_resume(tmp_path, _RUN)
	fake_service({
		"match_score_before": 60,
		"match_score_after": 80,
		"optimized_sections": [],
		"key_adjustments": [],
		"warnings": [],
	})

	result = _invoke(tmp_path, "ai", "optimize", "--jd", "招聘 Python 后端", "--", _RUN)
	assert result.exit_code == 0, result.output
	payload = _envelope(result)
	assert payload["ok"] is True
	assert payload["hints"]["next_actions"] == [
		_hint(f"resume show -- {_RUN}", tmp_path),
		_hint(f"resume export --format pdf -- {_RUN}", tmp_path),
	]


def test_analyze_jd_hints_put_options_before_resume(tmp_path: Path, fake_service: Any) -> None:
	_init_resume(tmp_path, _RUN)
	fake_service({
		"match_score": 70,
		"match_analysis": "部分匹配",
		"matching_points": [],
		"gap_points": [],
		"suggestions": [],
		"risk_factors": [],
		"overall_recommendation": "可以尝试",
	})

	result = _invoke(tmp_path, "ai", "analyze-jd", "招聘 Python 后端", "--resume", _RUN)
	assert result.exit_code == 0, result.output
	payload = _envelope(result)
	assert payload["ok"] is True
	assert payload["hints"]["next_actions"] == [
		_hint(f"ai optimize --jd <jd_text> -- {_RUN}", tmp_path),
		_hint(f"ai suggest --jd <jd_text> -- {_RUN}", tmp_path),
	]


def test_resume_optimize_success_hints_replay_dash_name(tmp_path: Path, fake_service: Any) -> None:
	_init_resume(tmp_path, _RUN)
	fake_service({
		"match_score": 75,
		"key_suggestions": [],
		"keywords_to_add": [],
		"sections_to_emphasize": [],
		"sections_to_reduce": [],
		"warnings": [],
	})

	result = _invoke(tmp_path, "ai", "resume-optimize", "--jd", "招聘 Python 后端", "--", _RUN)
	assert result.exit_code == 0, result.output
	payload = _envelope(result)
	assert payload["ok"] is True
	assert payload["hints"]["next_actions"] == [
		_hint(f"resume edit -- {_RUN}", tmp_path),
		_hint(f"ai optimize --jd <jd_text> -- {_RUN}", tmp_path),
	]
