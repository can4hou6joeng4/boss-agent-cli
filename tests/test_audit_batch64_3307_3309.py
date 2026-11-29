"""AI 配置写后副作用、非字符串响应与 strict 登记表边界（Issue #3307–#3309）。"""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

import httpx
import pytest
from click.testing import CliRunner

from boss_agent_cli.ai.local_models import LocalModelManifestError, read_imported_models
from boss_agent_cli.ai.service import AIService, AIServiceError
from boss_agent_cli.ai.config import AIConfigStore
from boss_agent_cli.main import cli


def _invoke(tmp_path: Path, *args: str):
	return CliRunner().invoke(cli, ["--data-dir", str(tmp_path), "--json", *args])


def _drifted_config(tmp_path: Path) -> AIConfigStore:
	(tmp_path / "ai").mkdir(parents=True, exist_ok=True)
	(tmp_path / "ai" / "config.json").write_text(
		json.dumps({"ai_provider": "openai", "ai_model": "gpt-4o", "ai_base_url": 123}),
		encoding="utf-8",
	)
	return AIConfigStore(tmp_path)


def test_ai_config_api_key_write_does_not_apply_before_validation(tmp_path: Path, monkeypatch) -> None:
	monkeypatch.setenv("BOSS_AGENT_MACHINE_ID", "test-machine")
	_drifted_config(tmp_path)

	result = _invoke(tmp_path, "ai", "config", "--api-key", "fresh-key")

	assert result.exit_code == 1, result.output
	error = json.loads(result.output)["error"]
	assert error["code"] == "CONFIG_INVALID"
	assert "ai_base_url" in error["message"]
	assert not (tmp_path / "ai" / "api_key.enc").exists()


def test_ai_config_clear_api_key_does_not_delete_before_validation(tmp_path: Path, monkeypatch) -> None:
	monkeypatch.setenv("BOSS_AGENT_MACHINE_ID", "test-machine")
	store = _drifted_config(tmp_path)
	store.save_api_key("old-key")

	result = _invoke(tmp_path, "ai", "config", "--clear-api-key")

	assert result.exit_code == 1, result.output
	assert json.loads(result.output)["error"]["code"] == "CONFIG_INVALID"
	assert store.get_api_key() == "old-key"


def test_ai_config_max_tokens_does_not_apply_before_validation(tmp_path: Path, monkeypatch) -> None:
	monkeypatch.setenv("BOSS_AGENT_MACHINE_ID", "test-machine")
	_drifted_config(tmp_path)

	result = _invoke(tmp_path, "ai", "config", "--max-tokens", "256")

	assert result.exit_code == 1, result.output
	assert json.loads(result.output)["error"]["code"] == "CONFIG_INVALID"
	assert "ai_max_tokens" not in json.loads((tmp_path / "ai" / "config.json").read_text(encoding="utf-8"))


def test_ai_config_clear_base_url_still_repairs_drifted_value(tmp_path: Path, monkeypatch) -> None:
	monkeypatch.setenv("BOSS_AGENT_MACHINE_ID", "test-machine")
	_drifted_config(tmp_path)

	result = _invoke(tmp_path, "ai", "config", "--clear-base-url", "--api-key", "fresh-key")

	assert result.exit_code == 0, result.output
	payload = json.loads(result.output)
	assert payload["data"]["updated_fields"] == ["ai_base_url", "api_key"]
	assert AIConfigStore(tmp_path).load_config()["ai_base_url"] is None
	assert AIConfigStore(tmp_path).get_api_key() == "fresh-key"


def _mock_response(payload: dict) -> httpx.Response:
	return httpx.Response(200, json=payload, request=httpx.Request("POST", "https://x/v1"))


def _non_string_payload(finish_reason: str) -> dict:
	return {
		"choices": [
			{
				"index": 0,
				"finish_reason": finish_reason,
				"message": {"role": "assistant", "content": [{"type": "text", "text": "hi"}]},
			}
		]
	}


@patch("boss_agent_cli.ai.service.httpx.post")
def test_non_string_content_after_length_cutoff_is_truncation(mock_post) -> None:
	mock_post.return_value = _mock_response(_non_string_payload("length"))
	service = AIService(base_url="https://x/v1", api_key="k", model="m")

	with pytest.raises(AIServiceError) as exc_info:
		service.chat([{"role": "user", "content": "hello"}])

	assert exc_info.value.truncated is True
	assert "finish_reason=length" in str(exc_info.value)


@patch("boss_agent_cli.ai.service.httpx.post")
def test_non_string_content_is_deterministic_response_error(mock_post) -> None:
	mock_post.return_value = _mock_response(_non_string_payload("stop"))
	service = AIService(base_url="https://x/v1", api_key="k", model="m")

	with pytest.raises(AIServiceError) as exc_info:
		service.chat([{"role": "user", "content": "hello"}])

	assert exc_info.value.code == "AI_API_ERROR"
	assert exc_info.value.recoverable is False
	assert exc_info.value.truncated is False
	assert "没有返回文本内容" in str(exc_info.value)


@patch("boss_agent_cli.ai.service.httpx.post")
def test_non_string_content_cli_recovery_does_not_blame_network(mock_post, tmp_path: Path, monkeypatch) -> None:
	monkeypatch.setenv("BOSS_AGENT_MACHINE_ID", "test-machine")
	store = AIConfigStore(tmp_path)
	store.save_api_key("test-key")
	store.save_config(ai_provider="openai", ai_model="gpt-4o", ai_base_url=None)
	mock_post.return_value = _mock_response(_non_string_payload("stop"))

	result = _invoke(tmp_path, "ai", "reply", "hello")

	assert result.exit_code == 1, result.output
	error = json.loads(result.output)["error"]
	assert error["recoverable"] is False
	assert "网络" not in error["recovery_action"]
	assert "密钥" not in error["recovery_action"]


def _corrupt_registry(tmp_path: Path) -> Path:
	registry = tmp_path / "models" / "registry.json"
	registry.parent.mkdir(parents=True, exist_ok=True)
	rows = [
		{"model": "keep", "path": "/tmp/keep", "runtime": "custom"},
		42,
		"oops",
		{"model": "bad", "path": None, "runtime": []},
	]
	registry.write_text(json.dumps(rows), encoding="utf-8")
	return registry


def test_strict_registry_read_rejects_non_object_rows_and_bad_fields(tmp_path: Path) -> None:
	registry = _corrupt_registry(tmp_path)
	original = registry.read_text(encoding="utf-8")

	with pytest.raises(LocalModelManifestError) as exc_info:
		read_imported_models(tmp_path, strict=True)

	assert exc_info.value.code == "MODEL_REGISTRY_INVALID"
	assert registry.read_text(encoding="utf-8") == original


def test_strict_registry_read_rejects_stringified_null_path(tmp_path: Path) -> None:
	registry = tmp_path / "models" / "registry.json"
	registry.parent.mkdir(parents=True, exist_ok=True)
	registry.write_text(json.dumps([{"model": "bad", "path": None, "runtime": "custom"}]), encoding="utf-8")

	with pytest.raises(LocalModelManifestError) as exc_info:
		read_imported_models(tmp_path, strict=True)

	assert exc_info.value.code == "MODEL_REGISTRY_INVALID"


def test_local_import_does_not_overwrite_corrupt_registry(tmp_path: Path, monkeypatch) -> None:
	monkeypatch.setenv("BOSS_AGENT_MACHINE_ID", "test-machine")
	registry = _corrupt_registry(tmp_path)
	original = registry.read_text(encoding="utf-8")
	source = tmp_path / "source.gguf"
	source.write_bytes(b"model")

	result = _invoke(tmp_path, "ai", "local", "import", "--path", str(source), "--model", "new-model")

	assert result.exit_code == 1, result.output
	assert json.loads(result.output)["error"]["code"] == "MODEL_REGISTRY_INVALID"
	assert registry.read_text(encoding="utf-8") == original
	assert not (tmp_path / "models" / "new-model").exists()
