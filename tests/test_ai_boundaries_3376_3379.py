"""Issue #3376–#3379：AI 配置写入顺序、凭据预览、402 归因与模型名归一。"""

from __future__ import annotations

import json

import httpx
import pytest
from click.testing import CliRunner

from boss_agent_cli.ai.config import AIConfigStore, AIConfigValueError, normalize_base_url
from boss_agent_cli.ai.service import AIService, AIServiceError, _embedded_status, _request_params, recovery_action_for
from boss_agent_cli.main import cli


def _invoke(tmp_path, *args):
	return CliRunner().invoke(cli, ["--json", "--data-dir", str(tmp_path), "ai", "config", *args])


def test_drifted_provider_does_not_write_api_key_before_failing(tmp_path):
	store = AIConfigStore(tmp_path)
	store.save_api_key("sk-old-key-123456")
	store.save_config(ai_provider=123, ai_model="gpt-4o")

	result = _invoke(tmp_path, "--api-key", "sk-new-key-abcdef")

	assert result.exit_code == 1
	payload = json.loads(result.stdout)
	assert payload["ok"] is False
	assert payload["error"]["code"] == "CONFIG_INVALID"
	assert AIConfigStore(tmp_path).get_api_key() == "sk-old-key-123456"


def test_drifted_provider_does_not_write_model_before_failing(tmp_path):
	store = AIConfigStore(tmp_path)
	store.save_config(ai_provider=123, ai_model="gpt-4o")

	result = _invoke(tmp_path, "--model", "gpt-5")

	assert result.exit_code == 1
	assert AIConfigStore(tmp_path).load_config()["ai_model"] == "gpt-4o"


def test_drifted_provider_can_be_repaired_by_explicit_provider(tmp_path):
	store = AIConfigStore(tmp_path)
	store.save_config(ai_provider=123, ai_model="gpt-4o")

	result = _invoke(tmp_path, "--provider", "openai", "--api-key", "sk-test-key-123456")

	assert result.exit_code == 0, result.output
	reloaded = AIConfigStore(tmp_path)
	assert reloaded.load_config()["ai_provider"] == "openai"
	assert reloaded.get_api_key() == "sk-test-key-123456"


def test_drifted_base_url_can_be_repaired_by_explicit_base_url(tmp_path):
	store = AIConfigStore(tmp_path)
	store.save_config(ai_provider="openai", ai_model="gpt-4o", ai_base_url=123)

	result = _invoke(tmp_path, "--base-url", "https://gateway.example/v1")

	assert result.exit_code == 0, result.output
	assert AIConfigStore(tmp_path).load_config()["ai_base_url"] == "https://gateway.example/v1"


def test_schemeless_userinfo_is_not_echoed_in_error(tmp_path):
	result = _invoke(tmp_path, "--base-url", "alice:supersecrettoken@gateway.example/v1")

	assert result.exit_code == 1
	assert "supersecrettoken" not in result.stdout
	assert "gateway.example" in result.stdout


def test_normalize_base_url_schemeless_userinfo_preview_excludes_token():
	with pytest.raises(AIConfigValueError) as exc_info:
		normalize_base_url("alice:supersecrettoken@gateway.example/v1")
	assert "supersecrettoken" not in str(exc_info.value)


def test_http_402_is_not_recoverable_and_points_at_billing():
	service = AIService("https://api.example.com/v1", "sk-test-key", "gpt-4o")
	request = httpx.Request("POST", "https://api.example.com/v1/chat/completions")
	response = httpx.Response(
		402,
		json={"error": {"message": "Insufficient credits", "code": 402}},
		request=request,
	)
	with pytest.MonkeyPatch.context() as monkeypatch:
		monkeypatch.setattr("boss_agent_cli.ai.service.httpx.post", lambda *args, **kwargs: response)
		with pytest.raises(AIServiceError) as exc_info:
			service.chat([{"role": "user", "content": "hi"}])
	error = exc_info.value
	assert error.recoverable is False
	action = recovery_action_for(error, "检查网络连接和密钥配置，重试")
	assert "额度" in action
	assert "网络" not in action


def test_embedded_string_status_code_is_recognized():
	assert _embedded_status({"error": {"code": "402"}}) == 402
	assert _embedded_status({"error": {"status": " 429 "}}) == 429
	assert _embedded_status({"error": {"code": True}}) is None
	assert _embedded_status({"error": {"code": "not-a-code"}}) is None


def test_ai_config_strips_model_whitespace(tmp_path):
	result = _invoke(tmp_path, "--provider", "openai", "--model", "  gpt-4o  ", "--api-key", "sk-test-key")

	assert result.exit_code == 0, result.output
	assert AIConfigStore(tmp_path).load_config()["ai_model"] == "gpt-4o"


def test_request_params_ignores_model_whitespace():
	assert _request_params("  o3-mini  ") == ("max_completion_tokens", False)
	assert _request_params("  kimi-k2.5 ") == ("max_tokens", False)
