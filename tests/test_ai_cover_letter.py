"""Tests for boss ai cover-letter."""

import json
from typing import Any
from unittest.mock import patch

import pytest
from click.testing import CliRunner

from boss_agent_cli.ai.service import AIServiceError
from boss_agent_cli.cache.store import CacheStore
from boss_agent_cli.main import cli
from boss_agent_cli.mcp_args import _build_args


class FakeAIService:
	def __init__(self, payload: dict[str, Any]) -> None:
		self.payload = payload
		self.messages: list[dict[str, str]] = []

	def chat(self, messages: list[dict[str, str]], *, temperature: float | None = None, max_tokens: int | None = None) -> str:
		self.messages = messages
		return json.dumps(self.payload, ensure_ascii=False)


def _invoke(runner: CliRunner, tmp_path, args: list[str]):
	return runner.invoke(cli, ["--data-dir", str(tmp_path), "--json", "ai"] + args)


def _setup_resume(tmp_path) -> None:
	runner = CliRunner()
	result = runner.invoke(
		cli,
		["--data-dir", str(tmp_path), "--json", "resume", "init", "--name", "test-resume", "--template", "default"],
	)
	assert result.exit_code == 0, result.output


def _payload() -> dict[str, Any]:
	return {
		"greeting_opener": "您好，我是有 5 年经验的 Python 后端工程师。",
		"cover_letter": "尊敬的招聘官：\n我对贵司的岗位很感兴趣……",
		"highlights": ["主导高并发微服务", "熟悉 Kubernetes"],
		"closing": "期待进一步沟通。",
		"warnings": [],
	}


def test_ai_cover_letter_with_jd_text_drafts_letter(tmp_path):
	_setup_resume(tmp_path)
	runner = CliRunner()
	service = FakeAIService(_payload())

	with (
		patch("boss_agent_cli.commands.ai_cmd._create_ai_service", return_value=service),
		patch("boss_agent_cli.commands._platform.get_platform_instance") as get_platform,
		patch("boss_agent_cli.api.client.BossClient") as boss_client,
	):
		result = _invoke(runner, tmp_path, [
			"cover-letter",
			"test-resume",
			"--jd",
			"招聘 Python 后端工程师，要求熟悉微服务架构和 Kubernetes。",
			"--tone",
			"热情积极",
		])

	assert result.exit_code == 0, result.output
	parsed = json.loads(result.output)
	assert parsed["ok"] is True
	assert parsed["command"] == "ai.cover-letter"
	assert parsed["data"]["greeting_opener"].startswith("您好")
	assert "Kubernetes" in parsed["data"]["highlights"][1]
	# draft-only 声明存在
	assert "不发送" in parsed["hints"]["note"]
	# 后继命令必须真的可执行：interview-prep 的 JD 是位置参数，没有 --jd 选项
	next_action = parsed["hints"]["next_actions"][0]
	assert next_action == f"boss --data-dir {tmp_path.resolve()} ai interview-prep --help"
	assert "--jd" not in next_action

	# prompt 含 JD、简历与语气
	prompt = service.messages[1]["content"]
	assert "Python 后端工程师" in prompt
	assert "热情积极" in prompt

	# 零平台请求
	get_platform.assert_not_called()
	boss_client.assert_not_called()


def test_ai_cover_letter_with_job_id_loads_from_cache(tmp_path):
	_setup_resume(tmp_path)
	runner = CliRunner()

	with CacheStore(tmp_path / "cache" / "boss_agent.db") as cache:
		cache.put_job_desc("job-123", "需要熟悉 Django 和 PostgreSQL 的 Python 开发。")

	service = FakeAIService(_payload())
	with (
		patch("boss_agent_cli.commands.ai_cmd._create_ai_service", return_value=service),
		patch("boss_agent_cli.commands._platform.get_platform_instance") as get_platform,
	):
		result = _invoke(runner, tmp_path, ["cover-letter", "test-resume", "--job-id", "job-123"])

	assert result.exit_code == 0, result.output
	parsed = json.loads(result.output)
	assert parsed["ok"] is True
	# prompt 含缓存 JD
	prompt = service.messages[1]["content"]
	assert "Django" in prompt
	get_platform.assert_not_called()


def test_ai_cover_letter_lang_en_uses_english_label(tmp_path):
	_setup_resume(tmp_path)
	runner = CliRunner()
	service = FakeAIService(_payload())
	with patch("boss_agent_cli.commands.ai_cmd._create_ai_service", return_value=service):
		result = _invoke(runner, tmp_path, ["cover-letter", "test-resume", "--jd", "some jd", "--lang", "en"])

	assert result.exit_code == 0, result.output
	prompt = service.messages[1]["content"]
	assert "English" in prompt


def test_ai_cover_letter_requires_ai_configuration(tmp_path, monkeypatch):
	monkeypatch.setenv("BOSS_AGENT_MACHINE_ID", "test-machine")
	_setup_resume(tmp_path)
	runner = CliRunner()
	result = _invoke(runner, tmp_path, ["cover-letter", "test-resume", "--jd", "some jd"])

	assert result.exit_code == 1
	parsed = json.loads(result.output)
	assert parsed["ok"] is False
	assert parsed["error"]["code"] == "AI_NOT_CONFIGURED"


def test_ai_cover_letter_reports_missing_resume(tmp_path):
	runner = CliRunner()
	service = FakeAIService(_payload())
	with patch("boss_agent_cli.commands.ai_cmd._create_ai_service", return_value=service):
		result = _invoke(runner, tmp_path, ["cover-letter", "ghost", "--jd", "some jd"])

	assert result.exit_code == 1
	parsed = json.loads(result.output)
	assert parsed["ok"] is False
	assert parsed["error"]["code"] == "RESUME_NOT_FOUND"


def test_ai_cover_letter_requires_jd_or_job_id(tmp_path):
	_setup_resume(tmp_path)
	runner = CliRunner()
	service = FakeAIService({})
	with patch("boss_agent_cli.commands.ai_cmd._create_ai_service", return_value=service):
		result = _invoke(runner, tmp_path, ["cover-letter", "test-resume"])

	assert result.exit_code == 1
	parsed = json.loads(result.output)
	assert parsed["ok"] is False
	assert parsed["error"]["code"] == "INVALID_PARAM"
	assert "需要指定 --jd 或 --job-id" in parsed["error"]["message"]
	search_hint = f"boss --data-dir {tmp_path.resolve()} search --help"
	assert parsed["hints"]["next_actions"] == [search_hint]
	assert f"boss --data-dir {tmp_path.resolve()} search <关键词>" in parsed["error"]["recovery_action"]


def test_ai_cover_letter_reports_cache_miss_for_job_id(tmp_path):
	_setup_resume(tmp_path)
	runner = CliRunner()
	service = FakeAIService({})
	with patch("boss_agent_cli.commands.ai_cmd._create_ai_service", return_value=service):
		result = _invoke(runner, tmp_path, ["cover-letter", "test-resume", "--job-id", "job-999"])

	assert result.exit_code == 1
	parsed = json.loads(result.output)
	assert parsed["ok"] is False
	assert parsed["error"]["code"] == "CACHE_MISS"
	assert "job-999" in parsed["error"]["message"]


def test_ai_cover_letter_quotes_job_id_in_recovery_action(tmp_path):
	"""job_id 是自由文本，拼进 ``boss detail --job-id`` 提示前必须按 shell 参数转义。"""
	_setup_resume(tmp_path)
	runner = CliRunner()
	service = FakeAIService({})
	with patch("boss_agent_cli.commands.ai_cmd._create_ai_service", return_value=service):
		result = _invoke(runner, tmp_path, ["cover-letter", "test-resume", "--job-id", "job; echo pwn"])

	assert result.exit_code == 1
	parsed = json.loads(result.output)
	assert parsed["error"]["code"] == "CACHE_MISS"
	assert parsed["error"]["recovery_action"] == (
		f"boss --data-dir {tmp_path.resolve()} detail <security_id> --job-id 'job; echo pwn'"
	)


class SequenceAIService:
	"""按调用顺序返回预设响应，并记录每次请求的消息。"""

	def __init__(self, responses: list[Any]) -> None:
		self.responses = responses
		self.calls: list[list[dict[str, str]]] = []

	def chat(self, messages: list[dict[str, str]], *, temperature: float | None = None, max_tokens: int | None = None) -> str:
		self.calls.append(messages)
		index = len(self.calls) - 1
		assert index < len(self.responses), f"unexpected extra AI call #{index + 1}"
		response = self.responses[index]
		if isinstance(response, BaseException):
			raise response
		if isinstance(response, str):
			return response
		return json.dumps(response, ensure_ascii=False)


def _review(
	*,
	rating: Any = 4,
	needs_improvement: Any = False,
	feedback: Any = "结构清晰，可补充量化成果。",
	focus_areas: Any = None,
) -> dict[str, Any]:
	return {
		"rating": rating,
		"needs_improvement": needs_improvement,
		"feedback": feedback,
		"focus_areas": ["补充项目成果"] if focus_areas is None else focus_areas,
	}


def _draft(tag: str) -> dict[str, Any]:
	return {
		"greeting_opener": f"您好，这是{tag}。",
		"cover_letter": f"尊敬的招聘官：\n{tag}正文。",
		"highlights": [f"{tag}亮点一", f"{tag}亮点二"],
		"closing": f"{tag}结尾。",
		"warnings": [],
	}


def _run_with_service(tmp_path, service, extra_args: list[str]):
	_setup_resume(tmp_path)
	runner = CliRunner()
	with (
		patch("boss_agent_cli.commands.ai_cmd._create_ai_service", return_value=service),
		patch("boss_agent_cli.commands._platform.get_platform_instance") as get_platform,
	):
		result = _invoke(runner, tmp_path, [
			"cover-letter", "test-resume", "--jd", "招聘 Python 后端工程师，要求熟悉微服务与 Kubernetes。", *extra_args,
		])
	return result, get_platform


def _user_prompt(service: SequenceAIService, call_index: int) -> str:
	return service.calls[call_index][1]["content"]


@pytest.mark.parametrize("extra_args", [[], ["--review-rounds", "0"]], ids=["default", "explicit-zero"])
def test_review_rounds_zero_keeps_single_call_and_legacy_output(tmp_path, extra_args):
	service = SequenceAIService([_payload()])
	result, get_platform = _run_with_service(tmp_path, service, extra_args)

	assert result.exit_code == 0, result.output
	parsed = json.loads(result.output)
	assert parsed["ok"] is True
	assert len(service.calls) == 1
	assert parsed["data"] == _payload()
	assert list(parsed["data"]) == list(_payload())
	for key in ("review_rounds_used", "review_rating", "review_history"):
		assert key not in parsed["data"]
	prompt = _user_prompt(service, 0)
	assert "目标职位描述" in prompt
	assert "评审" not in prompt
	get_platform.assert_not_called()


def test_review_rounds_one_no_improvement_stops_after_review(tmp_path):
	long_feedback = "优点很多。" + "细节" * 400
	focus_areas = ["补充量化成果", "精简开头"]
	review = _review(rating=5, needs_improvement=False, feedback=long_feedback, focus_areas=focus_areas)
	service = SequenceAIService([_payload(), review])

	result, _ = _run_with_service(tmp_path, service, ["--review-rounds", "1"])

	assert result.exit_code == 0, result.output
	parsed = json.loads(result.output)
	assert len(service.calls) == 2
	review_prompt = _user_prompt(service, 1)
	assert "评审" in review_prompt
	assert "Python 后端工程师" in review_prompt
	assert "尊敬的招聘官" in review_prompt
	data = parsed["data"]
	assert data["greeting_opener"] == _payload()["greeting_opener"]
	assert data["cover_letter"] == _payload()["cover_letter"]
	assert data["review_rounds_used"] == 1
	assert data["review_rating"] == 5
	assert data["review_history"] == [
		{
			"round": 1,
			"rating": 5,
			"needs_improvement": False,
			"feedback": long_feedback,
			"focus_areas": focus_areas,
		},
	]
	assert len(data["review_history"][0]["feedback"]) == len(long_feedback)
	assert "你是一位严格的求职信评审顾问" not in result.output


def test_review_rounds_three_revises_and_stops_at_limit(tmp_path):
	review1 = _review(rating=3, needs_improvement=True, feedback="第一轮意见：缺少量化成果", focus_areas=["补充指标", "强化匹配"])
	review2 = _review(rating=4, needs_improvement=True, feedback="第二轮意见：结尾不够有力", focus_areas=["重写结尾"])
	review3 = _review(rating=5, needs_improvement=False, feedback="第三轮意见：已完善", focus_areas=[])
	draft2 = _draft("二稿")
	draft3 = _draft("三稿")
	service = SequenceAIService([_payload(), review1, draft2, review2, draft3, review3])

	result, _ = _run_with_service(tmp_path, service, ["--review-rounds", "3"])

	assert result.exit_code == 0, result.output
	parsed = json.loads(result.output)
	assert len(service.calls) == 6

	revise1_prompt = _user_prompt(service, 2)
	assert "第一轮意见：缺少量化成果" in revise1_prompt
	assert "评分（rating）：3" in revise1_prompt
	assert "补充指标" in revise1_prompt and "强化匹配" in revise1_prompt
	assert "尊敬的招聘官" in revise1_prompt
	review2_prompt = _user_prompt(service, 3)
	assert "二稿" in review2_prompt
	revise2_prompt = _user_prompt(service, 4)
	assert "第二轮意见：结尾不够有力" in revise2_prompt
	assert "评分（rating）：4" in revise2_prompt
	assert "重写结尾" in revise2_prompt
	review3_prompt = _user_prompt(service, 5)
	assert "三稿" in review3_prompt

	data = parsed["data"]
	assert data["greeting_opener"] == draft3["greeting_opener"]
	assert data["cover_letter"] == draft3["cover_letter"]
	assert data["highlights"] == draft3["highlights"]
	assert data["review_rounds_used"] == 3
	assert data["review_rating"] == 5
	history = data["review_history"]
	assert [entry["round"] for entry in history] == [1, 2, 3]
	assert [entry["rating"] for entry in history] == [3, 4, 5]
	assert [entry["needs_improvement"] for entry in history] == [True, True, False]
	assert [entry["feedback"] for entry in history] == [review1["feedback"], review2["feedback"], review3["feedback"]]
	assert [entry["focus_areas"] for entry in history] == [
		review1["focus_areas"], review2["focus_areas"], review3["focus_areas"],
	]
	assert "你是一位严格的求职信评审顾问" not in result.output


def test_review_rounds_two_stops_at_limit_without_extra_revise(tmp_path):
	review1 = _review(rating=2, needs_improvement=True, feedback="继续改", focus_areas=["结构"])
	review2 = _review(rating=3, needs_improvement=True, feedback="仍可改", focus_areas=["措辞"])
	draft2 = _draft("二稿")
	service = SequenceAIService([_payload(), review1, draft2, review2])

	result, _ = _run_with_service(tmp_path, service, ["--review-rounds", "2"])

	assert result.exit_code == 0, result.output
	parsed = json.loads(result.output)
	assert len(service.calls) == 4
	data = parsed["data"]
	assert data["cover_letter"] == draft2["cover_letter"]
	assert data["review_rounds_used"] == 2
	assert data["review_rating"] == 3
	assert [entry["round"] for entry in data["review_history"]] == [1, 2]
	assert data["review_history"][1]["needs_improvement"] is True


def test_review_rounds_stops_early_on_first_clean_review(tmp_path):
	service = SequenceAIService([_payload(), _review(rating=4, needs_improvement=False, feedback="无需修改", focus_areas=[])])

	result, _ = _run_with_service(tmp_path, service, ["--review-rounds", "3"])

	assert result.exit_code == 0, result.output
	parsed = json.loads(result.output)
	assert len(service.calls) == 2
	data = parsed["data"]
	assert data["greeting_opener"] == _payload()["greeting_opener"]
	assert data["review_rounds_used"] == 1
	assert data["review_rating"] == 4
	assert len(data["review_history"]) == 1


@pytest.mark.parametrize(
	("override", "delete_key"),
	[
		({"rating": 0}, None),
		({"rating": 6}, None),
		({"rating": True}, None),
		({"rating": "5"}, None),
		({"rating": 4.0}, None),
		({"needs_improvement": "false"}, None),
		({"needs_improvement": 0}, None),
		({"needs_improvement": 1}, None),
		({"feedback": 123}, None),
		({"focus_areas": "oops"}, None),
		({"focus_areas": ["ok", 1]}, None),
		({}, "rating"),
		({}, "needs_improvement"),
		({}, "feedback"),
		({}, "focus_areas"),
	],
	ids=[
		"rating-low", "rating-high", "rating-bool", "rating-string", "rating-float",
		"needs-string", "needs-zero", "needs-one", "feedback-int", "focus-not-list", "focus-non-str",
		"missing-rating", "missing-needs", "missing-feedback", "missing-focus",
	],
)
def test_malformed_review_returns_parse_error_without_revising(tmp_path, override, delete_key):
	review = _review(rating=3, needs_improvement=True)
	review.update(override)
	if delete_key is not None:
		review.pop(delete_key)
	service = SequenceAIService([_payload(), review, _draft("不应使用")])

	result, _ = _run_with_service(tmp_path, service, ["--review-rounds", "1"])

	assert result.exit_code == 1, result.output
	parsed = json.loads(result.output)
	assert parsed["ok"] is False
	assert parsed["data"] is None
	assert parsed["error"]["code"] == "AI_PARSE_ERROR"
	assert parsed["error"]["recoverable"] is True
	assert len(service.calls) == 2


def test_revised_draft_validation_failure_returns_parse_error(tmp_path):
	service = SequenceAIService([_payload(), _review(rating=3, needs_improvement=True), {"greeting_opener": 42}])

	result, _ = _run_with_service(tmp_path, service, ["--review-rounds", "2"])

	assert result.exit_code == 1, result.output
	parsed = json.loads(result.output)
	assert parsed["ok"] is False
	assert parsed["data"] is None
	assert parsed["error"]["code"] == "AI_PARSE_ERROR"
	assert "greeting_opener" in parsed["error"]["message"]
	assert len(service.calls) == 3


def test_review_ai_service_error_uses_existing_error_path(tmp_path):
	service = SequenceAIService([
		_payload(),
		AIServiceError("review exploded", status_code=500),
		_draft("不应使用"),
	])

	result, _ = _run_with_service(tmp_path, service, ["--review-rounds", "1"])

	assert result.exit_code == 1, result.output
	parsed = json.loads(result.output)
	assert parsed["ok"] is False
	assert parsed["data"] is None
	assert parsed["error"]["code"] == "AI_API_ERROR"
	assert "AI 服务调用失败" in parsed["error"]["message"]
	assert "review exploded" in parsed["error"]["message"]
	assert len(service.calls) == 2


def test_revise_ai_service_error_uses_existing_error_path(tmp_path):
	service = SequenceAIService([
		_payload(),
		_review(rating=2, needs_improvement=True),
		AIServiceError("revise timed out", code="AI_TIMEOUT"),
	])

	result, _ = _run_with_service(tmp_path, service, ["--review-rounds", "2"])

	assert result.exit_code == 1, result.output
	parsed = json.loads(result.output)
	assert parsed["ok"] is False
	assert parsed["data"] is None
	assert parsed["error"]["code"] == "AI_TIMEOUT"
	assert "revise timed out" in parsed["error"]["message"]
	assert len(service.calls) == 3


@pytest.mark.parametrize("bad_value", ["-1", "4"])
def test_cover_letter_rejects_invalid_review_rounds(tmp_path, bad_value):
	_setup_resume(tmp_path)
	runner = CliRunner()
	service = SequenceAIService([_payload()])
	with patch("boss_agent_cli.commands.ai_cmd._create_ai_service", return_value=service):
		result = _invoke(runner, tmp_path, [
			"cover-letter", "test-resume", "--jd", "some jd", "--review-rounds", bad_value,
		])

	assert result.exit_code == 1
	parsed = json.loads(result.output)
	assert parsed["ok"] is False
	assert parsed["error"]["code"] == "INVALID_PARAM"
	assert len(service.calls) == 0


def test_mcp_cover_letter_maps_review_rounds_to_cli_flag():
	argv = _build_args("boss_ai_cover_letter", {"resume": "r", "jd_text": "j", "review_rounds": 2})
	assert argv == ["ai", "cover-letter", "r", "--jd", "j", "--review-rounds", "2"]


@pytest.mark.parametrize(
	"arguments",
	[
		{"resume": "r", "jd_text": "j"},
		{"resume": "r", "jd_text": "j", "review_rounds": None},
	],
	ids=["absent", "explicit-null"],
)
def test_mcp_cover_letter_omits_absent_or_null_review_rounds(arguments):
	argv = _build_args("boss_ai_cover_letter", arguments)
	assert argv == ["ai", "cover-letter", "r", "--jd", "j"]
