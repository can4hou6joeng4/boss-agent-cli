"""发布工作流的离线不变量：顺序、幂等、prerelease 与 Release 正文来源。"""

from __future__ import annotations

import os
from pathlib import Path
import re
import shutil
import subprocess
import tomllib

import pytest
import yaml


ROOT = Path(__file__).resolve().parents[1]
WORKFLOW_PATH = ROOT / ".github/workflows/release.yml"
REPO_URL = "https://github.com/can4hou6joeng4/boss-agent-cli"

# 4.0.0 / 4.1.0 是宿主迁移节点记录，写于「安装或升级」区块约定之前，只描述迁移
# 路径与兼容宿主 3.9.98，不提供本版本安装命令；作为历史文档不改写，仅豁免安装
# 命令断言（首行标题与中英文段仍校验）。
_LEGACY_RELEASE_NOTES_WITHOUT_INSTALL = frozenset({"4.0.0", "4.1.0"})


def _workflow() -> dict:
	return yaml.safe_load(WORKFLOW_PATH.read_text(encoding="utf-8"))


def _needs(job: dict) -> list[str]:
	value = job.get("needs", [])
	return [value] if isinstance(value, str) else value


def _run_text(job: dict) -> str:
	return "\n".join(str(step.get("run", "")) for step in job["steps"])


def _action(job: dict, prefix: str) -> dict:
	return next(step for step in job["steps"] if str(step.get("uses", "")).startswith(prefix))


def _current_version() -> str:
	init = (ROOT / "src" / "boss_agent_cli" / "__init__.py").read_text(encoding="utf-8")
	matches = re.findall(r'^__version__ = "([^"]+)"$', init, re.MULTILINE)
	assert len(matches) == 1, "src/boss_agent_cli/__init__.py 应声明唯一的 __version__"
	return matches[0]


def test_preflight_classifies_tags_and_validates_release_notes():
	jobs = _workflow()["jobs"]
	preflight = jobs["preflight"]

	assert preflight["outputs"]["version"] == "${{ steps.release-kind.outputs.version }}"
	assert preflight["outputs"]["prerelease"] == "${{ steps.release-kind.outputs.prerelease }}"

	classify = next(step for step in preflight["steps"] if step.get("id") == "release-kind")
	assert classify["env"]["TAG"] == "${{ github.ref_name }}"
	assert "((a|b|rc)[0-9]+)?" in classify["run"]
	assert "docs/releases/$VERSION.md" in _run_text(preflight)


def test_every_release_job_has_a_bounded_timeout():
	jobs = _workflow()["jobs"]
	assert {name: job.get("timeout-minutes") for name, job in jobs.items()} == {
		"preflight": 30,
		"publish-pypi": 15,
		"container": 15,
		"release": 15,
		"promote-latest": 15,
		"registry": 15,
	}


def test_pypi_publish_is_idempotent_and_stable_only():
	job = _workflow()["jobs"]["publish-pypi"]
	step = next(step for step in job["steps"] if step.get("name") == "Publish to PyPI")

	assert job["if"] == "${{ needs.preflight.outputs.prerelease == 'false' }}"
	run = _run_text(job)
	assert "uv publish --trusted-publishing automatic --check-url https://pypi.org/simple" in run
	assert "dist/*.whl" in run
	assert "dist/*.tar.gz" in run
	assert "|| true" not in run
	assert job["permissions"] == {"contents": "read"}
	# 当前真实发布凭据是 token；只有移除该 env/secret 后才能启用 OIDC attestations。
	assert step["env"]["UV_PUBLISH_TOKEN"] == "${{ secrets.PYPI_API_TOKEN }}"
	workflow_text = WORKFLOW_PATH.read_text(encoding="utf-8")
	assert "不会上传 OIDC attestations" in workflow_text


def test_verified_dist_artifact_overwrites_on_rerun():
	preflight = _workflow()["jobs"]["preflight"]
	upload = _action(preflight, "actions/upload-artifact@")

	assert upload["with"]["overwrite"] is True


def test_preflight_fresh_installs_the_accepted_wheel_before_final_receipt_check():
	preflight = _workflow()["jobs"]["preflight"]
	steps = preflight["steps"]
	build_index = next(i for i, step in enumerate(steps) if step.get("name") == "Build from tracked release inputs")
	fresh_index = next(i for i, step in enumerate(steps) if step.get("name") == "Fresh install accepted wheel")
	final_index = next(i for i, step in enumerate(steps) if step.get("name") == "Verify release artifacts")
	handoff_index = next(i for i, step in enumerate(steps) if step.get("id") == "handoff")
	fresh = steps[fresh_index]

	assert build_index < fresh_index < final_index < handoff_index
	assert fresh["timeout-minutes"] == 10
	assert "--artifacts dist --fresh-install" in fresh["run"]
	assert "--python \"$RELEASE_PYTHON\" --timeout 180" in fresh["run"]
	assert "${{" not in fresh["run"]
	assert not fresh.get("env")
	assert preflight.get("permissions", _workflow()["permissions"]) == {"contents": "read"}


def test_preflight_whitespace_gate_compares_against_previous_release_tag():
	"""空白门禁必须对比上一版本 tag（没有则父提交），干净 checkout 上不能假绿。"""
	preflight = _workflow()["jobs"]["preflight"]
	step = next(step for step in preflight["steps"] if step.get("name") == "Diff whitespace check")
	run = step["run"]

	assert "scripts/check_diff_whitespace.py --base \"$base\"" in run
	assert "git describe --tags --abbrev=0 --match 'v[0-9]*' \"${tag}^\"" in run
	assert 'base="${tag}^"' in run
	assert "git diff --check" not in run


def test_github_release_runs_only_after_pypi_and_ghcr():
	jobs = _workflow()["jobs"]
	release = jobs["release"]

	assert {"preflight", "publish-pypi", "container"} <= set(_needs(release))
	assert "release" not in _needs(jobs["publish-pypi"])
	assert "release" not in _needs(jobs["container"])
	assert "!cancelled()" in release["if"]
	assert "needs.preflight.result == 'success'" in release["if"]
	assert "needs.container.result == 'success'" in release["if"]
	assert (
		"(needs.preflight.outputs.prerelease == 'true' && "
		"needs.publish-pypi.result == 'skipped')"
	) in release["if"]


def test_only_the_final_job_creates_a_github_release():
	jobs = _workflow()["jobs"]
	creators = {
		name
		for name, job in jobs.items()
		if any(str(step.get("uses", "")).startswith("softprops/action-gh-release@") for step in job.get("steps", []))
	}
	assert creators == {"release"}


def test_prerelease_does_not_push_ghcr_latest():
	job = _workflow()["jobs"]["container"]
	run = _run_text(job)

	assert job["needs"] == "preflight"
	assert 'docker push "$image:$VERSION"' in run
	assert 'docker push "$image:latest"' not in run


def test_github_release_uses_versioned_body_and_generated_notes():
	release = _workflow()["jobs"]["release"]
	action = _action(release, "softprops/action-gh-release@")
	options = action["with"]

	assert options["body_path"] == "docs/releases/${{ needs.preflight.outputs.version }}.md"
	assert options["generate_release_notes"] is True
	assert options["draft"] is True
	assert options["prerelease"] == "${{ needs.preflight.outputs.prerelease == 'true' }}"
	assert options["make_latest"] is False


def test_latest_promotion_is_serialized_and_selects_highest_published_stable_release():
	jobs = _workflow()["jobs"]
	promote = jobs["promote-latest"]
	release = jobs["release"]
	container = jobs["container"]

	assert promote["needs"] == ["preflight", "container", "release"]
	assert promote["if"] == "${{ needs.preflight.outputs.prerelease == 'false' }}"
	assert promote["concurrency"]["group"] == "release-latest-${{ github.repository }}"
	assert promote["concurrency"]["cancel-in-progress"] is False
	assert promote["permissions"] == {"contents": "write", "packages": "write"}
	promote_run = _run_text(promote)
	assert promote_run.index('docker push "$image:latest"') < promote_run.index("make_latest=true")
	assert "--paginate" in _run_text(promote)
	assert "select(.draft == false and .prerelease == false)" in _run_text(promote)
	assert "sort -V" in _run_text(promote)
	assert 'docker push "$image:latest"' not in _run_text(container)
	action = _action(release, "softprops/action-gh-release@")
	assert action["with"]["make_latest"] is False


def test_github_release_publishes_draft_only_after_assets_are_present():
	release = _workflow()["jobs"]["release"]
	create_index = next(
		index
		for index, step in enumerate(release["steps"])
		if str(step.get("uses", "")).startswith("softprops/action-gh-release@")
	)
	publish_index = next(
		index
		for index, step in enumerate(release["steps"])
		if step.get("name") == "Publish verified GitHub Release draft"
	)
	publish = release["steps"][publish_index]

	assert create_index < publish_index
	assert publish["env"]["PRERELEASE"] == "${{ needs.preflight.outputs.prerelease }}"
	assert '(.assets | length) == 2' in publish["run"]
	assert '--draft=false' in publish["run"]
	assert 'jq -r .isDraft' in publish["run"]


def test_github_release_verifies_downloaded_asset_digests_before_publishing():
	"""公开草稿前必须逐个核对 GitHub 资产的 sha256，而不是只看数量与后缀。"""
	release = _workflow()["jobs"]["release"]
	publish = next(
		step for step in release["steps"] if step.get("name") == "Publish verified GitHub Release draft"
	)
	run = publish["run"]

	# 取回 GitHub 上实际存储的资产，并用独立回执逐项比对摘要。
	assert 'gh release download "$GITHUB_REF_NAME"' in run
	assert 'python3 scripts/release_receipt.py "$GITHUB_REF_NAME" --artifacts "$assets_dir"' in run
	# 摘要核对必须发生在把草稿改为公开（--draft=false）之前。
	assert run.index("--artifacts \"$assets_dir\"") < run.index("--draft=false")
	# run 内不展开 `${{ }}`（与仓库全局约束一致）。
	assert "${{" not in run


def test_registry_stays_non_blocking_and_stable_only():
	registry = _workflow()["jobs"]["registry"]

	assert {"preflight", "release", "container"} <= set(_needs(registry))
	assert registry["continue-on-error"] is True
	assert registry["if"] == "${{ needs.preflight.outputs.prerelease == 'false' }}"


def test_registry_installs_pinned_and_checksummed_publisher():
	registry = _workflow()["jobs"]["registry"]
	install = next(step for step in registry["steps"] if step.get("name") == "Install mcp-publisher")

	assert install["env"]["MCP_PUBLISHER_VERSION"] == "v1.8.21"
	assert install["env"]["MCP_PUBLISHER_SHA256"] == (
		"ca2e5b24e8fc2718be4bb58ab086b39b7d60c79840c24b2057bc3f36d6ab2a59"
	)
	assert "sha256sum -c -" in install["run"]


def test_registry_derives_image_from_github_repository_and_reports_failure():
	registry = _workflow()["jobs"]["registry"]
	run = _run_text(registry)
	report = next(step for step in registry["steps"] if step.get("name") == "Report MCP Registry recovery")

	assert 'image="ghcr.io/${GITHUB_REPOSITORY,,}:"' in run
	assert "ghcr.io/can4hou6joeng4/boss-agent-cli:" not in run
	assert report["if"] == "failure()"
	assert "$GITHUB_STEP_SUMMARY" in report["run"]
	assert "rerun the failed `registry` job" in report["run"]


def test_project_urls_point_to_changelog_and_releases():
	project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
	urls = project["urls"]

	assert urls["Changelog"] == f"{REPO_URL}/blob/master/CHANGELOG.md"
	assert urls["Releases"] == f"{REPO_URL}/releases"


def test_release_notes_have_no_relative_links_and_pin_repo_links_to_tag():
	link = re.compile(r"\]\(([^)\s]+)")
	checked = 0
	for path in sorted((ROOT / "docs/releases").glob("*.md")):
		version = path.stem
		for target in link.findall(path.read_text(encoding="utf-8")):
			checked += 1
			if target.startswith(("#", "mailto:", "http://", "https://")):
				if target.startswith(f"{REPO_URL}/blob/"):
					assert target.startswith(f"{REPO_URL}/blob/v{version}/"), (
						f"{path.name} 的仓库内链接必须 pin 到 v{version}: {target}"
					)
				continue
			pytest.fail(f"{path.name} 含 Release 页无法解析的相对链接: {target}")
	assert checked >= 3


def test_docs_index_covers_every_release_note():
	"""所有 docs/releases/*.md 都必须从双语发布说明索引可达，且索引不能指向不存在的版本。

	逐版本链接集中在 docs/release-notes(.en).md；docs/README 只保留迁移节点与
	指向 CHANGELOG / Releases 的链接，避免索引随每个补丁版本膨胀（用户明确要求
	不在 README / 文档索引里堆版本说明）。
	"""
	releases = {path.stem for path in (ROOT / "docs/releases").glob("*.md")}
	assert releases, "docs/releases 应至少有一份发行说明"

	for index_path in ("docs/release-notes.md", "docs/release-notes.en.md"):
		index = (ROOT / index_path).read_text(encoding="utf-8")
		linked = set(re.findall(r"\]\(releases/([^)]+)\.md\)", index))
		assert linked == releases, (
			f"{index_path} 的发布说明索引与 docs/releases 不一致："
			f"缺少 {sorted(releases - linked)}，多余 {sorted(linked - releases)}"
		)


def test_release_notes_follow_bilingual_structure():
	"""每份 docs/releases/*.md 都必须是可独立发布的双语文档。

	4.0.0 / 4.1.0 是宿主迁移节点记录，写于「安装或升级」区块约定之前：只描述
	迁移路径与兼容宿主 3.9.98，不提供本版本安装命令。历史发行说明不改写，因此
	显式豁免这两份的安装命令断言，首行标题与中英文段仍照常校验。
	"""
	paths = sorted((ROOT / "docs" / "releases").glob("*.md"))
	assert paths, "docs/releases 应至少有一份发行说明"
	for path in paths:
		version = path.stem
		text = path.read_text(encoding="utf-8")
		lines = text.splitlines()
		assert lines, f"{path.name} 不能为空"
		assert lines[0] == f"# boss-agent-cli {version}", (
			f"{path.name} 首行必须是 `# boss-agent-cli {version}`，实际为 {lines[0]!r}"
		)
		headings = {line.strip() for line in lines}
		assert "## 中文" in headings, f"{path.name} 缺少 `## 中文` 段"
		assert "## English" in headings, f"{path.name} 缺少 `## English` 段"
		if version in _LEGACY_RELEASE_NOTES_WITHOUT_INSTALL:
			continue
		install = re.search(
			rf"uv tool install[^\n]*boss-agent-cli=={re.escape(version)}(?![0-9.])",
			text,
		)
		assert install, f"{path.name} 缺少 `boss-agent-cli=={version}` 安装命令"


def test_current_version_release_note_is_wired_into_changelog_and_indexes():
	"""当前 __version__ 必须有发行说明，并挂在 CHANGELOG 最新段与双语索引上。"""
	version = _current_version()
	note = ROOT / "docs" / "releases" / f"{version}.md"
	assert note.is_file(), f"缺少当前版本发行说明 docs/releases/{version}.md"

	changelog = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
	sections = list(re.finditer(r"^## \[([^\]]+)\]", changelog, re.MULTILINE))
	released = [match for match in sections if match.group(1) != "Unreleased"]
	assert released, "CHANGELOG.md 没有任何已发布版本段"
	latest = released[0]
	assert latest.group(1) == version, (
		f"CHANGELOG 最新已发布段是 {latest.group(1)}，与 __version__ {version} 不一致"
	)
	following = next((match for match in sections if match.start() > latest.start()), None)
	section = changelog[latest.start() : following.start() if following else len(changelog)]
	assert f"](docs/releases/{version}.md)" in section, (
		f"CHANGELOG 最新段缺少指向 docs/releases/{version}.md 的链接"
	)

	for index_path in ("docs/release-notes.md", "docs/release-notes.en.md"):
		index = (ROOT / index_path).read_text(encoding="utf-8")
		assert f"](releases/{version}.md)" in index, (
			f"{index_path} 未链接当前版本发行说明 releases/{version}.md"
		)


def test_release_notes_index_versions_are_strictly_descending():
	"""双语索引的「全部版本」行必须严格 semver 降序且无重复。"""
	markers = {
		"docs/release-notes.md": "全部版本（新→旧）：",
		"docs/release-notes.en.md": "All versions (newest first):",
	}
	for index_path, marker in markers.items():
		index = (ROOT / index_path).read_text(encoding="utf-8")
		line = next((line for line in index.splitlines() if marker in line), None)
		assert line is not None, f"{index_path} 缺少 `{marker}` 行"
		versions = re.findall(r"\]\(releases/([0-9]+\.[0-9]+\.[0-9]+)\.md\)", line)
		assert versions, f"{index_path} 的版本行没有任何 semver 链接"
		assert len(versions) == len(set(versions)), f"{index_path} 的版本行存在重复版本"
		keys = [tuple(int(part) for part in version.split(".")) for version in versions]
		assert all(previous > current for previous, current in zip(keys, keys[1:])), (
			f"{index_path} 的版本行必须严格 semver 降序: {versions}"
		)


def test_release_notes_index_links_exactly_the_release_candidates():
	"""未公开候选记录链接集合必须与 docs/release-candidates/*.md 完全一致。"""
	candidates = {path.stem for path in (ROOT / "docs" / "release-candidates").glob("*.md")}
	assert candidates, "docs/release-candidates 应至少有候选记录"
	for index_path in ("docs/release-notes.md", "docs/release-notes.en.md"):
		index = (ROOT / index_path).read_text(encoding="utf-8")
		linked = set(re.findall(r"\]\(release-candidates/([^)]+)\.md\)", index))
		assert linked == candidates, (
			f"{index_path} 的候选记录链接与 docs/release-candidates 不一致："
			f"缺少 {sorted(candidates - linked)}，多余 {sorted(linked - candidates)}"
		)


def test_docs_readme_does_not_stack_per_version_release_links():
	"""docs/README 不再逐版本堆链接：只允许迁移节点（4.0.0 / 4.1.0 / 4.2.0）。"""
	milestone_versions = {"4.0.0", "4.1.0", "4.2.0"}
	for index_path in ("docs/README.md", "docs/README.en.md"):
		index = (ROOT / index_path).read_text(encoding="utf-8")
		linked = set(re.findall(r"\]\(releases/([^)]+)\.md\)", index))
		assert linked <= milestone_versions, (
			f"{index_path} 仍堆叠逐版本发布链接: {sorted(linked - milestone_versions)}"
		)


def test_unpublished_release_candidates_are_not_install_instructions():
	for version in ("4.2.15", "4.2.16", "4.2.17"):
		path = ROOT / "docs" / "release-candidates" / f"{version}.md"
		content = path.read_text(encoding="utf-8").lower()
		assert "未发布" in content
		assert "not a published release" in content
		assert "uv tool install" not in content


def _publish_blocks() -> tuple[str, str]:
	checklist = (ROOT / "docs/maintainer/release-checklist.md").read_text(encoding="utf-8")
	section = checklist.split("## 5. Publish\n", 1)[1].split("\n## ", 1)[0]
	sync, publish = re.findall(r"```bash\n(.*?)\n```", section, re.DOTALL)
	return sync, publish


def test_checklist_verifies_the_accepted_batch_before_and_after_tagging():
	sync, publish = _publish_blocks()
	assert sync.startswith("set -euo pipefail\n")
	assert publish.startswith("set -euo pipefail\n")
	verify = 'uv run python scripts/verify_release.py --artifacts "$accepted_dir"'
	gates = "--require-clean --require-master --json"
	commands = publish.splitlines()
	steps = [
		'test "$(git branch --show-current)" = master',
		'head=$(git rev-parse --verify HEAD)',
		'test "$head" = "$(git rev-parse --verify refs/remotes/origin/master)"',
		'remote_tag=$(git ls-remote --tags --refs origin "refs/tags/$tag")',
		'test -z "$remote_tag"',
		'bash scripts/build_accepted_dist.sh "$tag" "$accepted_dir"',
		f"{verify} {gates}",
		'uv run python scripts/release_receipt.py "$tag" --artifacts "$accepted_dir"',
		'git tag -a "$tag" -m "$tag" "$head"',
		'test "$(git rev-parse --verify "refs/tags/$tag^{commit}")" = "$head"',
		f'{verify} --tag "$tag" {gates}',
		'git push origin "refs/tags/$tag"',
	]
	order = [commands.index(step) for step in steps]
	assert order == sorted(order)


@pytest.mark.parametrize(
	"fault,expected",
	[
		("branch", ""),
		("stale", ""),
		("lookup", "lookup"),
		("exists", "lookup"),
		("build", "lookup build"),
		("preflight", "lookup build preflight"),
		("receipt", "lookup build preflight receipt"),
		("target", "lookup build preflight receipt tag"),
		("tag-check", "lookup build preflight receipt tag tag-check"),
		("none", "lookup build preflight receipt tag tag-check push"),
	],
)
def test_checklist_stops_before_push_on_failure(tmp_path, fault, expected):
	"""在空 PATH 的受限 Bash 中运行清单，所有外部命令都由函数桩代替。"""
	bash = shutil.which("bash") if os.name == "posix" else None
	if not bash:
		return
	_, publish = _publish_blocks()
	stubs = """
step() { echo "$1" >&2; test "$fault" != "$1"; }
mkdir() { :; }
bash() { step build; }
uv() {
	if [[ "$*" == *"release_receipt.py"* ]]; then step receipt
	elif [[ "$*" == *" --tag "* ]]; then step tag-check
	else step preflight; fi
}
git() {
	case "$1" in
		branch) if [[ "$fault" == branch ]]; then echo topic; else echo master; fi ;;
		rev-parse)
			case "$fault:$3" in
				stale:HEAD|target:refs/tags/*) echo other ;;
				*) echo merged ;;
			esac ;;
		ls-remote)
			step lookup || return 128
			if [[ "$fault" == exists ]]; then echo occupied; fi ;;
		tag|push) step "$1" ;;
		*) return 127 ;;
	esac
}
"""
	result = subprocess.run(
		[bash, "--noprofile", "--norc", "--restricted", "-c", stubs + publish],
		cwd=tmp_path,
		env={"PATH": str(tmp_path), "fault": fault},
		capture_output=True,
		text=True,
		timeout=5,
	)
	assert result.stderr.splitlines() == expected.split()
	assert (result.returncode == 0) == (fault == "none")


def test_maintainer_docs_describe_the_release_contract():
	checklist = (ROOT / "docs/maintainer/release-checklist.md").read_text(encoding="utf-8")
	badge_policy = (ROOT / "docs/maintainer/readme-badge-policy.md").read_text(encoding="utf-8")

	assert "--check-url https://pypi.org/simple" in checklist
	assert "body_path" in checklist
	assert "first created as a draft" in checklist
	assert "overwrite: true" in checklist
	assert "SHA-256" in checklist
	assert "make_latest: false" in checklist
	assert "2026-12" in badge_policy
	assert "prerelease" in badge_policy
	assert all(tag in checklist for tag in ("vX.Y.ZaN", "vX.Y.ZbN", "vX.Y.ZrcN"))
	assert r"^v[0-9]+\.[0-9]+\.[0-9]+((a|b|rc)[0-9]+)?$" in (ROOT / ".github/workflows/release.yml").read_text(encoding="utf-8")
