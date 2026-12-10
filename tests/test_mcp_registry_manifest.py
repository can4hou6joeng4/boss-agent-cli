"""官方 MCP Registry 清单与发布工作流的契约。"""

import json
from pathlib import Path

import yaml

from boss_agent_cli import __version__


ROOT = Path(__file__).resolve().parents[1]
SERVER_NAME = "io.github.can4hou6joeng4/boss-agent-cli"
IMAGE = f"ghcr.io/can4hou6joeng4/boss-agent-cli:{__version__}"


def _read(name: str) -> str:
	return (ROOT / name).read_text(encoding="utf-8")


def test_server_manifest_matches_project_version_and_image():
	manifest = json.loads(_read("server.json"))

	assert manifest["name"] == SERVER_NAME
	assert manifest["version"] == __version__
	assert len(manifest["description"]) <= 100
	assert manifest["packages"] == [
		{
			"registryType": "oci",
			"identifier": IMAGE,
			"transport": {"type": "stdio"},
		}
	]


def test_dockerfile_carries_registry_ownership_label():
	manifest = json.loads(_read("server.json"))
	assert f'io.modelcontextprotocol.server.name="{manifest["name"]}"' in _read("Dockerfile")


def test_readmes_carry_pypi_mcp_name_marker():
	for name in ("README.md", "README.en.md"):
		assert f"<!-- mcp-name: {SERVER_NAME} -->" in _read(name), name


def test_release_workflow_publishes_image_and_registry_with_trusted_publishing():
	text = _read(".github/workflows/release.yml")
	workflow = yaml.safe_load(text)

	assert "uv publish --trusted-publishing automatic" in text
	assert "id-token: write" in text
	assert "mcp-publisher validate server.json" in text
	assert "mcp-publisher publish" in text

	jobs = workflow["jobs"]
	assert jobs["registry"]["needs"] == ["preflight", "release", "container"]
	assert jobs["registry"]["continue-on-error"] is True
	assert "${GITHUB_REPOSITORY,,}" in text
