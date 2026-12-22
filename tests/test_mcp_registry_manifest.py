"""官方 MCP Registry 清单与发布工作流的契约。"""

import json
from pathlib import Path
import re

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


def test_dockerfile_pins_base_and_tool_images_by_digest():
	"""基础镜像与 uv 工具镜像必须按 digest 钉死，不吃可变 tag。

	发布工作流用该 Dockerfile 构建并推 GHCR（MCP Registry OCI 条目）；`python:3.12-slim`
	或 `uv:0.11` 这类 tag 可被上游改指到任意层，镜像内容会悄悄漂移。每个镜像引用
	都要带 `@sha256:<64位>`，并在上方相邻行用 `# <tag>` 注明来源。
	"""
	content = _read("Dockerfile")
	stages = set(re.findall(r"^FROM\s+\S+\s+AS\s+(\S+)", content, re.MULTILINE | re.IGNORECASE))
	refs: list[str] = []
	for line in content.splitlines():
		match = re.match(r"^(?:FROM\s+(\S+)|COPY\s+--from=(\S+))", line.strip(), re.IGNORECASE)
		if match is None:
			continue
		ref = match.group(1) or match.group(2)
		# 内部阶段、ARG 占位与命名 build context（signed_dist）不是外部镜像。
		if ref.startswith("$") or ref in stages or ref == "signed_dist":
			continue
		refs.append(ref)
	assert len(refs) >= 3, "Dockerfile 应引用 python 基础镜像（两阶段）与 uv 工具镜像"
	for ref in refs:
		assert re.search(r"@sha256:[0-9a-f]{64}$", ref), f"镜像未按 digest 钉死: {ref}"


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
