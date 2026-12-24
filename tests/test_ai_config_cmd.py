"""`boss ai config` 命令级测试。

这条命令此前零测试覆盖。核心断言是**解析后的实际端点必须回显**：
只设 `--provider` 时 `ai_base_url` 为空，真正生效的地址来自 `PROVIDER_BASE_URLS`
查表；不回显的话，provider 名相近（`openrouter` / `orcarouter`）记混会把 API key
与简历全文发到另一家，而用户在任何界面上都看不出差别。写入路径另外在落盘前
解析端点：解析不出来（未登记且没有 `--base-url`）直接拒绝，不留坏配置。
"""

import pytest
import json

from click.testing import CliRunner

from boss_agent_cli.ai.config import PROVIDER_BASE_URLS, AIConfigStore
from boss_agent_cli.main import cli


def _run(tmp_path, *args):
	result = CliRunner().invoke(cli, ["--json", "--data-dir", str(tmp_path), "ai", "config", *args])
	assert result.exit_code == 0, result.output
	return json.loads(result.stdout)


def test_view_echoes_resolved_base_url_for_a_named_provider(tmp_path):
	"""只设 provider（不设 --base-url）时，查看模式必须回显查表得到的端点。"""
	store = AIConfigStore(tmp_path)
	store.save_config(ai_provider="openrouter", ai_model="anthropic/claude-sonnet-4.5")

	payload = _run(tmp_path)

	assert payload["ok"] is True
	data = payload["data"]
	# 用户从没设过 ai_base_url —— 正是这种情况下端点最不透明
	assert not data.get("ai_base_url")
	assert data["resolved_base_url"] == PROVIDER_BASE_URLS["openrouter"]


def test_view_resolved_base_url_prefers_explicit_override(tmp_path):
	"""显式 --base-url 优先于 provider 查表，回显的必须是真正生效的那个。"""
	store = AIConfigStore(tmp_path)
	store.save_config(
		ai_provider="openrouter",
		ai_model="m",
		ai_base_url="https://proxy.internal/v1",
	)

	data = _run(tmp_path)["data"]

	assert data["resolved_base_url"] == "https://proxy.internal/v1"


def test_view_resolved_base_url_is_null_when_unconfigured(tmp_path):
	"""全新 data-dir 下没有可解析的端点，字段仍存在且为 null（不缺键）。"""
	data = _run(tmp_path)["data"]

	assert "resolved_base_url" in data
	assert data["resolved_base_url"] is None


def test_view_never_leaks_the_api_key(tmp_path):
	"""回显端点不得顺带把密钥带出来——只暴露布尔。"""
	store = AIConfigStore(tmp_path)
	store.save_config(ai_provider="openai", ai_model="gpt-4o")
	store.save_api_key("sk-super-secret")

	result = CliRunner().invoke(cli, ["--json", "--data-dir", str(tmp_path), "ai", "config"])
	data = json.loads(result.stdout)["data"]

	assert data["api_key_set"] is True
	assert "ai_api_key" not in data
	assert "sk-super-secret" not in result.stdout


def test_update_echoes_resolved_base_url_immediately(tmp_path):
	"""写入后同一屏内就能确认「这个 provider 会把数据发去哪」。"""
	data = _run(tmp_path, "--provider", "deepseek", "--model", "deepseek-chat")["data"]

	assert data["action"] == "update"
	assert set(data["updated_fields"]) == {"ai_provider", "ai_model"}
	assert data["resolved_base_url"] == PROVIDER_BASE_URLS["deepseek"]


def test_brand_adjacent_providers_resolve_to_different_endpoints(tmp_path):
	"""名字相近的 provider 必须解析到不同端点，且该差别在输出里可见。

	`--provider` 是自由字符串（帮助文案是取值域的唯一文档），合法名字之间
	仍可能记混；写入时的校验挡不住这类混淆，能救用户的只有这条回显。
	"""
	adjacent = [name for name in PROVIDER_BASE_URLS if name.endswith("router")]
	if len(adjacent) < 2:
		return  # 仓库里目前只有一家 *router 时跳过

	seen = set()
	for name in adjacent:
		data = _run(tmp_path, "--provider", name, "--model", "m")["data"]
		seen.add(data["resolved_base_url"])
	assert len(seen) == len(adjacent), f"{adjacent} 解析到了相同端点，用户无法区分"


def test_typo_provider_is_rejected_before_writing(tmp_path):
	"""拼错的 provider 在写入前就拒绝：既不静默落到别家端点，也不留下用不了的配置。

	回显整体遮蔽为 ``***``：无法可靠区分拼错的 provider 名与误填的裸密钥，
	宁可少回显也不把疑似凭据写进终端 / 日志 / 截图（Issue #3391 同族）。
	"""
	result = CliRunner().invoke(
		cli, ["--json", "--data-dir", str(tmp_path), "ai", "config", "--provider", "openrouterr", "--model", "m"]
	)

	assert result.exit_code == 1
	payload = json.loads(result.stdout)
	assert payload["error"]["code"] == "INVALID_PARAM"
	assert "openrouterr" not in payload["error"]["message"]
	assert "'***'" in payload["error"]["message"]
	assert AIConfigStore(tmp_path).load_config()["ai_provider"] is None


def test_view_reports_null_endpoint_for_legacy_unknown_provider(tmp_path):
	"""旧版本写下的未登记 provider（如已移除的 atlas）查看时仍回显 null，不缺键。"""
	store = AIConfigStore(tmp_path)
	store.save_config(ai_provider="atlas", ai_model="m")

	data = _run(tmp_path)["data"]

	assert data["resolved_base_url"] is None


@pytest.mark.parametrize("base_url", ["http://[::1/v1", "http://127.0.0.1:abc/v1"])
def test_ai_config_rejects_unparseable_base_url_with_envelope(tmp_path, base_url):
	"""坏主机 / 坏端口在写入时报 INVALID_PARAM，不写配置（Issue #1778）。"""
	import json as _json

	from click.testing import CliRunner as _Runner

	from boss_agent_cli.main import cli as _cli

	result = _Runner().invoke(_cli, [
		"--data-dir", str(tmp_path), "--json", "ai", "config",
		"--provider", "custom", "--base-url", base_url, "--model", "m",
	])

	assert result.exit_code == 1, result.output
	payload = _json.loads(result.stdout)
	assert payload["error"]["code"] == "INVALID_PARAM"


def test_ai_config_masks_base_url_password_in_envelope(tmp_path):
	"""带 Basic Auth 的代理地址可以保存，但口令不回显进信封（Issue #1779）。"""
	import json as _json

	from click.testing import CliRunner as _Runner

	from boss_agent_cli.main import cli as _cli

	argv = ["--data-dir", str(tmp_path), "--json", "ai", "config"]
	saved = _Runner().invoke(_cli, [*argv, "--provider", "custom", "--base-url", "https://alice:fixturePass@proxy.example/v1", "--model", "m"])
	shown = _Runner().invoke(_cli, argv)

	assert saved.exit_code == 0, saved.output
	for result in (saved, shown):
		assert "fixturePass" not in result.stdout
	assert _json.loads(shown.stdout)["data"]["ai_base_url"] == "https://alice:[REDACTED]@proxy.example/v1"


# ── --timeout-seconds（Issue #3608）─────────────────────────


def test_view_reports_default_timeout_seconds(tmp_path):
	"""全新 data-dir 下 ai_timeout_seconds 也回显默认值 60，不再不可见。"""
	data = _run(tmp_path)["data"]

	assert data["ai_timeout_seconds"] == 60


def test_update_timeout_seconds_roundtrip(tmp_path):
	"""--timeout-seconds 写入后同一屏回显，且落盘可再次读到。"""
	data = _run(tmp_path, "--timeout-seconds", "180")["data"]

	assert data["updated_fields"] == ["ai_timeout_seconds"]
	store = AIConfigStore(tmp_path)
	assert store.load_config()["ai_timeout_seconds"] == 180
	assert _run(tmp_path)["data"]["ai_timeout_seconds"] == 180


def test_timeout_seconds_zero_is_rejected_before_writing(tmp_path):
	"""0 秒不是合法上限：click 参数校验直接拒绝，不落盘。"""
	result = CliRunner().invoke(
		cli, ["--json", "--data-dir", str(tmp_path), "ai", "config", "--timeout-seconds", "0"]
	)

	assert result.exit_code != 0
	assert "180" not in result.stdout


def test_timeout_seconds_type_drift_reports_config_invalid(tmp_path, monkeypatch):
	"""手工写坏的类型在查看与执行路径都报 CONFIG_INVALID 并给修复命令。"""
	monkeypatch.setenv("BOSS_AGENT_MACHINE_ID", "test-machine")
	(tmp_path / "ai").mkdir(parents=True, exist_ok=True)
	(tmp_path / "ai" / "config.json").write_text(
		json.dumps({"ai_provider": "openai", "ai_model": "gpt-4o", "ai_timeout_seconds": "hot"}),
		encoding="utf-8",
	)

	result = CliRunner().invoke(cli, ["--json", "--data-dir", str(tmp_path), "ai", "config"])

	assert result.exit_code == 1
	error = json.loads(result.stdout)["error"]
	assert error["code"] == "CONFIG_INVALID"
	assert "ai_timeout_seconds" in error["message"]
	assert "--timeout-seconds" in error["recovery_action"]
