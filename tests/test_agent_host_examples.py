from pathlib import Path
import re


REPO_ROOT = Path(__file__).resolve().parents[1]
DOCS_ROOT = REPO_ROOT / "docs"
INDEX_DOC = DOCS_ROOT / "agent-hosts.md"
HOST_DOCS = {
	"Codex": DOCS_ROOT / "integrations" / "codex.md",
	"Claude Code": DOCS_ROOT / "integrations" / "claude-code.md",
	"Cursor": DOCS_ROOT / "integrations" / "cursor.md",
	"Windsurf": DOCS_ROOT / "integrations" / "windsurf.md",
	"Shell Agent": DOCS_ROOT / "integrations" / "shell-agent.md",
}
REQUIRED_COMMANDS = [
	"boss schema",
	"boss status",
	"boss search",
	"boss detail",
	"boss shortlist",
]


def _read(path: Path) -> str:
	return path.read_text(encoding="utf-8")


def test_agent_host_index_links_all_examples():
	assert INDEX_DOC.exists()
	index_text = _read(INDEX_DOC)

	for host_name, path in HOST_DOCS.items():
		assert path.exists()
		assert f"[{host_name}](" in index_text
		assert path.name in index_text


def test_agent_host_examples_cover_core_agent_loop():
	for host_name, path in HOST_DOCS.items():
		text = _read(path)
		assert ("## 适用场景" in text or "## Good fit when" in text), host_name
		assert ("## 最小接入流程" in text or "## Minimal integration" in text), host_name
		assert ("## 失败恢复" in text or "## Recovery flow" in text), host_name
		for command in REQUIRED_COMMANDS:
			assert command in text, f"{host_name} missing {command}"


def test_readme_and_quickstart_link_to_host_examples():
	readme_text = _read(REPO_ROOT / "README.md")
	quickstart_text = _read(DOCS_ROOT / "agent-quickstart.md")

	assert "docs/agent-hosts.md" in readme_text
	assert "agent-hosts.md" in quickstart_text


def test_agent_host_examples_share_authorization_boundary():
	"""每个宿主示例写明同一条授权边界，不再按目标直接调用平台写操作。"""
	for host_name, path in HOST_DOCS.items():
		text = _read(path)
		assert "## Authorization boundary" in text, host_name
		assert "specific job" in text, host_name
		assert "`boss apply`, or `boss greet` according to" not in text, host_name


def test_ego_lite_host_guides_preserve_cli_browser_policy():
	from boss_agent_cli.api.browser_source import CHANNEL_CDP, CHANNEL_HEADLESS, resolve_policy
	from boss_agent_cli.schema.data import SCHEMA_DATA

	assert resolve_policy(None).channels == (CHANNEL_CDP, CHANNEL_HEADLESS)
	assert "ego-lite" not in SCHEMA_DATA["global_options"]["--browser-source"]["choices"]
	for path in (INDEX_DOC, DOCS_ROOT / "agent-hosts.en.md", HOST_DOCS["Codex"]):
		text = _read(path)
		for term in (
			"ego lite",
			"ego-browser skill",
			"--browser-source auto",
			"CDP → headless",
			"TaskSpace",
			"task.handOff()",
			"task.finish({ keep: [] })",
			"RATE_LIMITED",
			"ACTION_UNCONFIRMED",
		):
			assert term in text, f"{path.name} missing {term}"
		assert "--browser-source ego" not in text
		if path == INDEX_DOC:
			assert "不会自动同步 CLI 凭据" in text
			assert "用户显式恢复" in text
		else:
			assert "does not automatically sync CLI credentials" in text
			assert "user can explicitly resume" in text


def test_codex_browser_example_reads_public_repo_and_finishes_in_separate_round():
	for path in (INDEX_DOC, DOCS_ROOT / "agent-hosts.en.md"):
		assert "(integrations/codex.md#independent-browser-checks)" in _read(path)
	text = _read(HOST_DOCS["Codex"])
	section = text.split("## Independent browser checks\n", 1)[1].split("\n## ", 1)[0]
	inspect, finish = re.findall(r"^```bash\nego-browser nodejs <<'EOF'\n(.*?)\nEOF\n```$", section, re.M | re.S)
	name = re.search(r'createTaskSpace\("([^"]+)"\)', inspect)
	assert name is not None
	assert 'task.page("p1")' in inspect
	assert re.findall(r'page\.goto\("([^"]+)"\)', inspect) == ["https://github.com/can4hou6joeng4/boss-agent-cli"]
	assert "task.finish" not in inspect
	assert finish.splitlines() == [
		f'const task = await useTaskSpace("{name.group(1)}");',
		"await task.finish({ keep: [] });",
	]
