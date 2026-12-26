"""ego lite 评估不改变公开浏览器契约。"""

from pathlib import Path

from boss_agent_cli.api.browser_source import CHANNEL_CDP, CHANNEL_HEADLESS, POLICIES
from boss_agent_cli.schema.data import SCHEMA_DATA


ROOT = Path(__file__).resolve().parents[1]


def test_ego_lite_design_keeps_the_public_browser_contract_unchanged() -> None:
	"""未验证的 transport 不得进入默认链或公开来源取值域。"""
	assert POLICIES["auto"].channels == (CHANNEL_CDP, CHANNEL_HEADLESS)
	assert "ego-lite" not in POLICIES
	assert sorted(SCHEMA_DATA["global_options"]["--browser-source"]["choices"]) == [
		"auto",
		"existing-browser",
		"httpx-only",
		"stored-cookie",
	]


def test_ego_lite_design_preserves_existing_browser_boundaries() -> None:
	policy = POLICIES["existing-browser"]
	assert policy.channels == (CHANNEL_CDP,)
	assert policy.use_stored_credentials is False
	assert policy.may_create_context is False
	assert policy.allow_browser_launch is False
	assert policy.failure_code == "BROWSER_SESSION_NOT_FOUND"


def test_ego_lite_design_documents_the_unverified_runtime_gate() -> None:
	for name in (
		"docs/research/ego-lite-browser-provider-2026-12-18.md",
		"docs/research/ego-lite-browser-provider-2026-12-18.en.md",
	):
		content = (ROOT / name).read_text(encoding="utf-8")
		assert "TaskSpace" in content, name
		assert "CDP → headless" in content, name
		assert "--browser-source" in content, name
		assert "explicit opt-in" in content or "显式 opt-in" in content, name
		assert "ACTION_UNCONFIRMED" in content, name
		assert "ACCOUNT_RISK" in content, name
		assert "existing-browser" in content, name


def test_ego_lite_docs_keep_rate_limit_and_risk_stop_semantics_distinct() -> None:
	for name in (
		"docs/maintainer/ego-browser-usage.md",
		"docs/agent-hosts.md",
		"docs/agent-hosts.en.md",
		"docs/research/ego-lite-browser-provider-2026-12-18.md",
		"docs/research/ego-lite-browser-provider-2026-12-18.en.md",
	):
		content = (ROOT / name).read_text(encoding="utf-8")
		assert "RATE_LIMITED" in content, name
		assert "ACTION_UNCONFIRMED" in content, name
		assert "replay-safe" in content or "可重放" in content, name
