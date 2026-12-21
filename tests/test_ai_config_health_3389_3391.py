"""Issue #3389–#3391：AI 配置回显脱敏与诊断健康一致性。"""

import json

from click.testing import CliRunner

from boss_agent_cli.ai.config import AIConfigStore
from boss_agent_cli.main import cli
from boss_agent_cli.output import redact_sensitive_text

TOKEN = "sk-live-abcdef123456"


def _invoke(tmp_path, *args):
	return CliRunner().invoke(cli, ["--json", "--data-dir", str(tmp_path), "ai", *args])


def test_token_userinfo_is_redacted_in_text():
	text = redact_sensitive_text(f"endpoint https://{TOKEN}@proxy.example.com/v1")

	assert text == "endpoint https://[REDACTED]@proxy.example.com/v1"
	assert TOKEN not in text


def test_path_at_sign_is_not_treated_as_userinfo():
	url = "https://proxy.example.com/@alice"
	assert redact_sensitive_text(url) == url


def test_config_update_echo_redacts_token_userinfo(tmp_path):
	result = _invoke(
		tmp_path,
		"config", "--provider", "custom",
		"--base-url", f"https://{TOKEN}@proxy.example.com/v1",
		"--model", "m",
	)

	assert result.exit_code == 0, result.output
	assert TOKEN not in result.stdout
	assert "[REDACTED]@" in result.stdout


def test_config_view_redacts_token_userinfo(tmp_path):
	store = AIConfigStore(tmp_path)
	store.save_config(
		ai_provider="custom", ai_model="m", ai_base_url=f"https://{TOKEN}@proxy.example.com/v1"
	)

	result = _invoke(tmp_path, "config")

	assert result.exit_code == 0, result.output
	assert TOKEN not in result.stdout


def test_unknown_provider_masks_secret_like_value(tmp_path):
	result = _invoke(tmp_path, "config", "--provider", TOKEN)

	assert result.exit_code == 1
	payload = json.loads(result.stdout)
	assert TOKEN not in result.stdout
	# 未知 provider 一律整体遮蔽为 ***：无法可靠区分拼错的 provider 名与误填的
	# 裸密钥（未必带 sk- / ak- / rk- 前缀），整体遮蔽最安全（Issue #3391 同族）。
	assert "'***'" in payload["error"]["message"]


def test_config_view_reports_text_type_drift(tmp_path):
	store = AIConfigStore(tmp_path)
	store.save_config(ai_provider="openai", ai_model=["gpt-4o"])

	result = _invoke(tmp_path, "config")

	assert result.exit_code == 1
	payload = json.loads(result.stdout)
	assert payload["error"]["code"] == "CONFIG_INVALID"
	assert "ai_model" in payload["error"]["message"]


def test_config_view_reports_numeric_drift_with_repair_hint(tmp_path):
	store = AIConfigStore(tmp_path)
	store.save_config(ai_provider="openai", ai_model="gpt-4o", ai_max_tokens="lots")

	result = _invoke(tmp_path, "config")

	assert result.exit_code == 1
	payload = json.loads(result.stdout)
	assert payload["error"]["code"] == "CONFIG_INVALID"
	assert any("--max-tokens" in action for action in payload["hints"]["next_actions"])


def test_local_status_reports_type_drift(tmp_path):
	store = AIConfigStore(tmp_path)
	store.save_api_key("sk-test-key")
	store.save_config(ai_provider="openai", ai_model=["gpt-4o"])

	result = _invoke(tmp_path, "local", "status")

	assert result.exit_code == 1
	payload = json.loads(result.stdout)
	assert payload["error"]["code"] == "CONFIG_INVALID"


def test_healthy_config_view_stays_ok(tmp_path):
	store = AIConfigStore(tmp_path)
	store.save_api_key("sk-test-key")
	store.save_config(ai_provider="openai", ai_model="gpt-4o")

	result = _invoke(tmp_path, "config")

	assert result.exit_code == 0, result.output
	assert json.loads(result.stdout)["ok"] is True


def test_unknown_provider_masks_bare_secret_without_prefix(tmp_path):
	"""无前缀裸密钥（OpenRouter 旧格式 / JWT / Azure key）误填进 --provider 也整体遮蔽。

	mask_secret_like 只遮 sk- / ak- / rk- 前缀；裸密钥不含前缀，整体遮蔽为 ***，
	避免原文进终端 / 日志 / 截图（Issue #3391 同族）。
	"""
	bare = "aaaabbbbccccdddd"
	result = _invoke(tmp_path, "config", "--provider", bare)

	assert result.exit_code == 1
	payload = json.loads(result.stdout)
	assert bare not in result.stdout
	assert "'***'" in payload["error"]["message"]


def test_base_url_without_scheme_masks_pasted_secret(tmp_path):
	"""无 scheme 的非法 base_url 可能是误粘的裸密钥：整体遮蔽，不回显原值。

	合法 base_url 必有 http(s):// 前缀；走到非法分支的值无法可靠区分拼错与裸密钥，
	整体遮蔽最安全（Issue #2360 同族）。
	"""
	secret = "sk-FAKEquerysecret9999"
	result = _invoke(tmp_path, "config", "--base-url", f"bad {secret}")

	assert result.exit_code == 1
	payload = json.loads(result.stdout)
	assert secret not in result.stdout
	assert payload["error"]["code"] == "INVALID_PARAM"


def test_base_url_with_scheme_still_shows_path_for_debugging(tmp_path):
	"""带 scheme 的合法形态照常解析；坏端口等非法值仍回显可读前缀（不带凭据）。"""
	result = _invoke(tmp_path, "config", "--base-url", "http://host:abc/v1")

	assert result.exit_code == 1
	payload = json.loads(result.stdout)
	# 带 scheme 的非法值回显主机部分帮助调试，但不含 query / userinfo 凭据。
	assert "host" in payload["error"]["message"]
