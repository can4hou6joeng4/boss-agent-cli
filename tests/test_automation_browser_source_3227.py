"""自动化适配器接受 --browser-source（Issue #3227）。

``boss agent run`` 与其它命令共用全局 ``--browser-source``。显式来源必须在
适配器内生效：``httpx-only`` 不允许启动浏览器，``stored-cookie`` 只连显式 CDP。
"""

import json
from pathlib import Path

from click.testing import CliRunner

from boss_agent_cli.automation.adapters import build_automation_adapter
from boss_agent_cli.automation.boss_adapter import BossRecruiterAutomationPlatform
from boss_agent_cli.automation.mock_adapter import MockRecruiterAutomationPlatform
from boss_agent_cli.main import cli


def test_live_adapter_passes_browser_source_to_client(tmp_path: Path) -> None:
	adapter = build_automation_adapter(
		"zhipin", data_dir=tmp_path, live=True, browser_source="httpx-only"
	)
	assert isinstance(adapter, BossRecruiterAutomationPlatform)
	client = adapter._recruiter._client
	assert client._browser_source == "httpx-only"
	policy = client._resolve_policy()
	assert policy.name == "httpx-only"
	assert policy.allow_browser_launch is False
	assert policy.use_stored_credentials is False


def test_live_adapter_without_source_keeps_auto(tmp_path: Path) -> None:
	adapter = build_automation_adapter("zhipin", data_dir=tmp_path, live=True)
	assert isinstance(adapter, BossRecruiterAutomationPlatform)
	assert adapter._recruiter._client._resolve_policy().name == "auto"


def test_agent_run_forwards_browser_source(tmp_path: Path, monkeypatch) -> None:
	from boss_agent_cli.automation.models import Conversation, ConversationFingerprint

	seen: dict[str, object] = {}
	conversations = [
		Conversation(
			title="fixture",
			incoming_messages=("您好",),
			outgoing_messages=(),
			ordered_messages=(("incoming", "您好"),),
			all_messages=("您好",),
			fingerprint=ConversationFingerprint("fixture"),
		)
	]
	adapter = MockRecruiterAutomationPlatform("zhipin", conversations)

	def _build(*args, **kwargs):
		seen.update(kwargs)
		return adapter

	monkeypatch.setattr("boss_agent_cli.commands.agent.build_automation_adapter", _build)
	result = CliRunner().invoke(
		cli,
		[
			"--data-dir", str(tmp_path), "--json", "--browser-source", "httpx-only",
			"agent", "run",
		],
	)
	assert result.exit_code == 0, result.output
	assert json.loads(result.stdout)["ok"] is True
	assert seen.get("browser_source") == "httpx-only"
