"""发布验证工具的离线回归，不安装依赖或访问平台。"""

from __future__ import annotations

import argparse
import asyncio
import base64
import csv
import hashlib
import importlib
import io
import json
from pathlib import Path
import subprocess
import tarfile
from types import SimpleNamespace
from unittest.mock import MagicMock
import zipfile

import pytest


ROOT = Path(__file__).resolve().parents[1]
VERSION = "1.2.3"


@pytest.fixture
def verifier(monkeypatch):
	monkeypatch.syspath_prepend(str(ROOT / "scripts"))
	return importlib.import_module("verify_release")


@pytest.fixture
def probe_module(monkeypatch):
	monkeypatch.syspath_prepend(str(ROOT / "scripts"))
	return importlib.import_module("_release_probe")


@pytest.fixture
def capture_module(monkeypatch):
	monkeypatch.syspath_prepend(str(ROOT / "scripts"))
	return importlib.import_module("capture_request_identity")


def metadata(version=VERSION, extra=""):
	return f"Metadata-Version: 2.3\nName: boss-agent-cli\nVersion: {version}\n{extra}\n".encode()


def make_artifacts(
	directory,
	*,
	version=VERSION,
	package_version=None,
	member=None,
	sdist_members=(),
	sdist_files=None,
	wheel_filename=None,
	wheel_tags=("py3-none-any",),
	wheel_files=None,
	record_algorithm="sha256",
	record_text=None,
	record_excluded=(),
	record_omitted=(),
	record_hash_overrides=None,
	record_size_overrides=None,
	omit_wheel=False,
	omit_record=False,
):
	directory.mkdir(parents=True, exist_ok=True)
	wheel = directory / (wheel_filename or f"boss_agent_cli-{version}-py3-none-any.whl")
	dist_info = f"boss_agent_cli-{version}.dist-info"
	files = {f"{dist_info}/METADATA": metadata(package_version or version)}
	if not omit_wheel:
		files[f"{dist_info}/WHEEL"] = (
			"Wheel-Version: 1.0\n"
			"Generator: test fixture\n"
			"Root-Is-Purelib: true\n"
			+ "".join(f"Tag: {tag}\n" for tag in wheel_tags)
		).encode()
	if member:
		files[member] = b"placeholder"
	files.update(wheel_files or {})
	record_name = f"{dist_info}/RECORD"
	if not omit_record and record_text is None:
		rows = []
		for name, payload in files.items():
			if name in record_excluded or name in record_omitted:
				continue
			digest = hashlib.new(record_algorithm, payload).digest()
			encoded = base64.urlsafe_b64encode(digest).decode().rstrip("=")
			encoded = (record_hash_overrides or {}).get(name, encoded)
			size = (record_size_overrides or {}).get(name, len(payload))
			rows.append((name, f"{record_algorithm}={encoded}", str(size)))
		rows.append((record_name, "", ""))
		output = io.StringIO(newline="")
		csv.writer(output, lineterminator="\n").writerows(rows)
		record_text = output.getvalue().encode()
	if not omit_record:
		files[record_name] = record_text.encode() if isinstance(record_text, str) else record_text
	with zipfile.ZipFile(wheel, "w") as archive:
		for name, payload in files.items():
			archive.writestr(name, payload)
	with tarfile.open(directory / f"boss_agent_cli-{version}.tar.gz", "w:gz") as archive:
		raw = metadata(package_version or version)
		info = tarfile.TarInfo(f"boss_agent_cli-{version}/PKG-INFO")
		info.size = len(raw)
		archive.addfile(info, io.BytesIO(raw))
		for name in sdist_members:
			member_info = tarfile.TarInfo(name)
			if name.endswith("/"):
				member_info.type = tarfile.DIRTYPE
				archive.addfile(member_info)
			else:
				payload = (sdist_files or {}).get(name, b"placeholder")
				member_info.size = len(payload)
				archive.addfile(member_info, io.BytesIO(payload))
	return wheel


def sdist_members(*paths):
	return [
		f"boss_agent_cli-{VERSION}/",
		f"boss_agent_cli-{VERSION}/PKG-INFO",
		*(f"boss_agent_cli-{VERSION}/{path}" for path in paths),
	]


def source_tree(root):
	(root / "src/boss_agent_cli").mkdir(parents=True)
	(root / "pyproject.toml").write_text(f'[project]\nversion = "{VERSION}"\n')
	(root / "src/boss_agent_cli/__init__.py").write_text(f'__version__ = "{VERSION}"\n')


def probe_report(**overrides):
	return {
		"ok": True,
		"version": VERSION,
		"cli": "passed",
		"mcp": "passed",
		"tool_count": 2,
		"preview_sent": False,
		"unapproved_code": "CONFIRMATION_REQUIRED",
		**overrides,
	}


def options(artifacts=None, **kwargs):
	values = dict(
		artifacts=artifacts,
		pypi_version=None,
		fresh_install=False,
		python="3.11",
		timeout=10,
		require_clean=False,
		tag=None,
		require_master=False,
		json=True,
	)
	return argparse.Namespace(**(values | kwargs))


def test_source_version_must_match(verifier, tmp_path):
	source_tree(tmp_path)
	assert verifier.source_version(tmp_path) == VERSION
	(tmp_path / "src/boss_agent_cli/__init__.py").write_text('__version__ = "0.0.1"\n')
	with pytest.raises(verifier.VerificationError, match="不一致"):
		verifier.source_version(tmp_path)


def test_artifact_metadata_and_hashes(verifier, tmp_path):
	make_artifacts(tmp_path)
	result = verifier.check_artifacts(tmp_path, VERSION)
	assert len(result["files"]) == 2
	assert all(len(item["sha256"]) == 64 for item in result["files"])


def test_artifact_content_scan_rejects_private_key_without_echoing_content(verifier, tmp_path):
	secret_marker = bytes.fromhex(
		"2d2d2d2d2d424547494e2050524956415445204b45592d2d2d2d2d5c6e6e6f742d612d7265616c2d6b6579"
	)
	make_artifacts(
		tmp_path,
		member="boss_agent_cli/module.py",
		wheel_files={"boss_agent_cli/module.py": secret_marker},
	)
	with pytest.raises(verifier.VerificationError) as exc_info:
		verifier.check_artifacts(tmp_path, VERSION)
	message = str(exc_info.value)
	assert "boss_agent_cli/module.py" in message
	assert "private_key" in message
	assert secret_marker.decode() not in message


@pytest.mark.parametrize(
	"marker_parts",
	[
		("AS", "IA1234567890ABCDEF"),
		("github_", "pat_0123456789abcdefghij"),
	],
)
def test_artifact_content_scan_rejects_additional_token_formats(verifier, tmp_path, marker_parts):
	marker = "".join(marker_parts)
	make_artifacts(
		tmp_path,
		member="boss_agent_cli/module.py",
		wheel_files={"boss_agent_cli/module.py": marker.encode()},
	)
	with pytest.raises(verifier.VerificationError):
		verifier.check_artifacts(tmp_path, VERSION)


def test_sdist_content_scan_rejects_private_key_without_echoing_content(verifier, tmp_path):
	secret_marker = bytes.fromhex(
		"2d2d2d2d2d424547494e2050524956415445204b45592d2d2d2d2d5c6e6e6f742d612d7265616c2d6b6579"
	)
	make_artifacts(
		tmp_path,
		sdist_members=[f"boss_agent_cli-{VERSION}/module.py"],
		sdist_files={f"boss_agent_cli-{VERSION}/module.py": secret_marker},
	)
	with pytest.raises(verifier.VerificationError) as exc_info:
		verifier.check_artifacts(tmp_path, VERSION)
	message = str(exc_info.value)
	assert f"boss_agent_cli-{VERSION}/module.py" in message
	assert "private_key" in message
	assert secret_marker.decode() not in message


def test_artifact_content_scan_keeps_ordinary_binary_and_examples(verifier, tmp_path):
	make_artifacts(
		tmp_path,
		member="boss_agent_cli/module.py",
		wheel_files={"boss_agent_cli/module.py": b"password=example\x00ordinary binary bytes"},
	)
	assert verifier.check_artifacts(tmp_path, VERSION)["files"]


def test_artifact_content_scan_detects_raw_signatures_in_binary(verifier):
	marker = bytes.fromhex("4153494131323334353637383930414243444546")
	with pytest.raises(verifier.VerificationError, match="aws_access_key_id"):
		verifier._scan_content("module.bin", b"\x00" + marker + b"\xff")


def test_artifact_content_scan_detects_utf16_signatures(verifier):
	marker = bytes.fromhex("414b494131323334353637383930414243444546")
	with pytest.raises(verifier.VerificationError, match="aws_access_key_id"):
		verifier._scan_content("module.dat", b"\xff\xfe" + marker.decode().encode("utf-16-le"))


def test_artifact_content_scan_detects_python_folded_string_constants(verifier):
	source = "token = 'github_' + 'pat_0123456789abcdefghij'\n"
	with pytest.raises(verifier.VerificationError, match="github_fine_grained_token"):
		verifier._scan_content("module.py", source.encode())


def test_artifact_content_scan_detects_nested_python_constant_strings(verifier):
	source = "token = prefix + ('github_' + 'pat_0123456789abcdefghij')\n"
	with pytest.raises(verifier.VerificationError, match="github_fine_grained_token"):
		verifier._scan_content("module.py", source.encode())


def test_artifact_content_scan_bounds_python_constant_depth(verifier):
	source = "x = " + " + ".join(["'a'"] * 1200) + "\n"
	assert len(source.encode()) < 8000
	with pytest.raises(verifier.VerificationError, match="深度上限"):
		verifier._scan_content("module.py", source.encode())


def test_artifact_content_scan_rejects_oversized_member(verifier):
	with pytest.raises(verifier.VerificationError, match="扫描上限"):
		verifier._scan_content("module.py", b"x" * (verifier._CONTENT_SCAN_LIMIT + 1))


@pytest.mark.parametrize("kind", ["missing", "old", "mixed", "metadata", "corrupt"])
def test_bad_artifacts_are_rejected(verifier, tmp_path, kind):
	if kind != "missing":
		wheel = make_artifacts(
			tmp_path,
			version="0.0.1" if kind == "old" else VERSION,
			package_version="0.0.1" if kind == "metadata" else None,
		)
		if kind == "mixed":
			make_artifacts(tmp_path, version="0.0.1")
		if kind == "corrupt":
			wheel.write_text("not a zip")
	with pytest.raises((verifier.VerificationError, zipfile.BadZipFile)):
		verifier.check_artifacts(tmp_path, VERSION)


@pytest.mark.parametrize(
	"name",
	[
		"../escape",
		"/absolute",
		"C:\\outside",
		"C:/outside",
		"./C:/outside",
		"boss_agent_cli//private.py",
		"boss_agent_cli/./private.py",
		"boss_agent_cli/bridge/client.py",
		"extension/manifest.json",
		"CLAUDE.md",
		"nested/AGENTS.md",
		".venv/lib/code.py",
		".claude/settings.json",
		".env",
		"config.json",
	],
)
def test_forbidden_archive_members(verifier, tmp_path, name):
	make_artifacts(tmp_path, member=name)
	with pytest.raises(verifier.VerificationError):
		verifier.check_artifacts(tmp_path, VERSION)


def test_tracked_files_reads_the_real_repository(verifier):
	"""守卫必须真的读 git：`PYTHONUTF8` 之外不改环境，路径与当前仓库一致。"""
	tracked = verifier.tracked_files(ROOT, timeout=30)
	assert "pyproject.toml" in tracked
	assert "scripts/verify_release.py" in tracked
	assert not any(name.startswith("src/") for name in tracked if name.endswith(".pyc"))


def test_published_eval_samples_only_reference_their_repository_path(verifier):
	"""只检查随源码包分发的样例，忽略本地生成的评测报告。"""
	for name in verifier.tracked_files(ROOT, timeout=30):
		if not name.startswith("evals/results/") or not name.endswith(".json"):
			continue
		sample = json.loads((ROOT / name).read_text(encoding="utf-8"))
		if "result_path" in sample and sample["result_path"] != name:
			pytest.fail(f"{name} 的 result_path 应使用仓库相对路径")


def test_tracked_file_matching_ignores_wheel_dist_info_and_directories(verifier):
	names = [
		f"boss_agent_cli-{VERSION}/",
		f"boss_agent_cli-{VERSION}.dist-info/METADATA",
		f"boss_agent_cli-{VERSION}/PKG-INFO",
		"boss_agent_cli/__init__.py",
	]
	verifier.check_tracked_members(names, {"src/boss_agent_cli/__init__.py"}, version=VERSION)


def test_regular_bridge_word_is_not_a_removed_component(verifier):
	verifier.check_member("tests/test_removed_bridge.py", VERSION, sdist=False)
	verifier.check_member(f"boss_agent_cli-{VERSION}/docs/bridge-history.md", VERSION, sdist=True)


def test_artifacts_reject_members_that_git_does_not_track(verifier, tmp_path):
	"""构建后端只读 `.gitignore`，`.git/info/exclude` 里的本地文件会被静默打进源码包。

	v3.3.0 准备时本地源码包因此从 6.5 MB 涨到 78 MB（混入演示素材、研究草稿与
	本地测试），而 `--require-clean` 的 git status 看不到被忽略的文件。
	"""
	tracked = {"src/boss_agent_cli/__init__.py", "README.md"}
	verifier.check_tracked_members(
		[f"boss_agent_cli-{VERSION}/PKG-INFO", f"boss_agent_cli-{VERSION}/README.md"],
		tracked,
		version=VERSION,
	)
	verifier.check_tracked_members(["boss_agent_cli/__init__.py"], tracked, version=VERSION)
	with pytest.raises(verifier.VerificationError, match="未被 git 跟踪"):
		verifier.check_tracked_members(
			[f"boss_agent_cli-{VERSION}/docs/research/draft.md"], tracked, version=VERSION
		)
	with pytest.raises(verifier.VerificationError, match="未被 git 跟踪"):
		verifier.check_tracked_members(["boss_agent_cli/private_module.py"], tracked, version=VERSION)


def test_sdist_completeness_accepts_all_tracked_files(verifier):
	tracked = {
		"README.md",
		"docs/assets/social-preview.html",
		"tests/test_recruiter_client.py",
	}
	result = verifier.check_sdist_completeness(
		sdist_members(*tracked),
		tracked,
		version=VERSION,
	)
	assert result["ok"] is True
	assert result["tracked_count"] == 3
	assert result["required_count"] == 3
	assert result["included_count"] == 3
	assert result["missing"] == []


def test_sdist_completeness_rejects_missing_social_preview(verifier):
	tracked = {"README.md", "docs/assets/social-preview.html"}
	with pytest.raises(verifier.VerificationError, match="docs/assets/social-preview.html"):
		verifier.check_sdist_completeness(sdist_members("README.md"), tracked, version=VERSION)


def test_sdist_completeness_rejects_missing_tracked_test(verifier):
	tracked = {"README.md", "tests/test_recruiter_client.py"}
	with pytest.raises(verifier.VerificationError, match="tests/test_recruiter_client.py"):
		verifier.check_sdist_completeness(sdist_members("README.md"), tracked, version=VERSION)


def test_sdist_completeness_allows_only_explicit_exclusions(verifier):
	tracked = {
		"README.md",
		"release-receipts/v4.0.0.constraints",
		"demo/demo-en.gif",
		"demo/showcase/boss-agent-cli-showcase.mp4",
	}
	result = verifier.check_sdist_completeness(sdist_members("README.md"), tracked, version=VERSION)
	assert result["excluded"] == [
		"demo/demo-en.gif",
		"demo/showcase/boss-agent-cli-showcase.mp4",
		"release-receipts/v4.0.0.constraints",
	]
	with pytest.raises(verifier.VerificationError, match="boss-agent-cli-showcase-thumb.jpg"):
		verifier.check_sdist_completeness(
			sdist_members("README.md"),
			tracked | {"demo/showcase/boss-agent-cli-showcase-thumb.jpg"},
			version=VERSION,
		)


def test_sdist_completeness_truncates_missing_list(verifier):
	tracked = {f"docs/missing-{index:02}.md" for index in range(25)}
	with pytest.raises(verifier.VerificationError) as error:
		verifier.check_sdist_completeness([], tracked, version=VERSION)
	message = str(error.value)
	assert "docs/missing-19.md" in message
	assert "docs/missing-20.md" not in message
	assert "其余 5 个已截断" in message


def test_sdist_completeness_rejects_smuggled_release_receipt(verifier):
	"""sdist 误含发布回执时，正向补集为空也必须判失败（反向校验）。"""
	tracked = {"README.md", "release-receipts/v4.2.7.toml"}
	with pytest.raises(verifier.VerificationError, match="误含"):
		verifier.check_sdist_completeness(
			sdist_members("README.md", "release-receipts/v4.2.7.toml"),
			tracked,
			version=VERSION,
		)


def test_sdist_completeness_rejects_smuggled_demo_media(verifier):
	"""sdist 误含 demo 媒体时同样必须判失败，并列出命中的路径。"""
	tracked = {"README.md", "demo/demo-en.gif"}
	with pytest.raises(verifier.VerificationError) as error:
		verifier.check_sdist_completeness(
			sdist_members("README.md", "demo/demo-en.gif"),
			tracked,
			version=VERSION,
		)
	assert "demo/demo-en.gif" in str(error.value)


def test_sdist_completeness_real_427_artifacts_still_ok(verifier):
	"""真实 4.2.7 产物（未含回执/demo 媒体）不受反向校验影响。"""
	tracked = {
		"README.md",
		"release-receipts/v4.2.7.toml",
		"release-receipts/v4.2.7.constraints",
		"demo/demo-en.gif",
		"demo/showcase/boss-agent-cli-showcase.mp4",
		"src/boss_agent_cli/__init__.py",
	}
	result = verifier.check_sdist_completeness(
		sdist_members("README.md", "src/boss_agent_cli/__init__.py"),
		tracked,
		version=VERSION,
	)
	assert result["ok"] is True
	assert result["forbidden_count"] == 0
	assert result["forbidden_present"] == []


def test_artifact_check_reads_the_tracked_file_list(verifier, tmp_path, monkeypatch):
	"""`root` 给出时必须真的去问 git，而不是只做形状检查。"""
	make_artifacts(
		tmp_path,
		member="boss_agent_cli/private_module.py",
		sdist_members=[f"boss_agent_cli-{VERSION}/src/boss_agent_cli/private_module.py"],
	)
	calls = []

	def fake_tracked_files(root, *, timeout):
		calls.append((root, timeout))
		return set()

	monkeypatch.setattr(verifier, "tracked_files", fake_tracked_files)
	with pytest.raises(verifier.VerificationError, match="未被 git 跟踪"):
		verifier.check_artifacts(tmp_path, VERSION, root=tmp_path, timeout=3)
	assert calls == [(tmp_path, 3)]
	monkeypatch.setattr(
		verifier, "tracked_files", lambda root, *, timeout: {"PKG-INFO", "src/boss_agent_cli/private_module.py"}
	)
	result = verifier.check_artifacts(tmp_path, VERSION, root=tmp_path, timeout=3)
	assert result["files"]
	assert result["sdist_completeness"]["ok"] is True
	assert result["wheel_completeness"]["ok"] is True


def test_archive_links_and_wrong_sdist_root_are_rejected(verifier):
	with pytest.raises(verifier.VerificationError):
		verifier.check_member("package/file", VERSION, sdist=True)
	with pytest.raises(verifier.VerificationError):
		verifier.check_member("package/file", VERSION, sdist=False, link=True)


def test_tracked_members_allows_wheel_data_files(verifier):
	verifier.check_tracked_members(
		[
			"boss_agent_cli/__init__.py",
			f"boss_agent_cli-{VERSION}.data/scripts/boss",
			f"boss_agent_cli-{VERSION}.dist-info/WHEEL",
		],
		{"src/boss_agent_cli/__init__.py"},
		version=VERSION,
	)


def test_wheel_completeness_rejects_missing_runtime_module(verifier):
	tracked = {
		"src/boss_agent_cli/__init__.py",
		"src/boss_agent_cli/commands/export.py",
		"README.md",
	}
	with pytest.raises(verifier.VerificationError, match="commands/export.py"):
		verifier.check_wheel_completeness(
			[sdist_members("src/boss_agent_cli/__init__.py")[0]],
			tracked,
			version=VERSION,
		)


def test_wheel_completeness_rejects_missing_package_resources(verifier):
	tracked = {
		"src/boss_agent_cli/__init__.py",
		"src/boss_agent_cli/api/boss.yaml",
		"src/boss_agent_cli/api/recruiter.yaml",
		"src/boss_agent_cli/py.typed",
	}
	with pytest.raises(verifier.VerificationError, match="api/boss.yaml"):
		verifier.check_wheel_completeness(["boss_agent_cli/__init__.py"], tracked, version=VERSION)


def test_wheel_member_paths_ignore_wrong_src_layout(verifier):
	assert verifier._wheel_member_paths(["src/boss_agent_cli/__init__.py"]) == set()
	with pytest.raises(verifier.VerificationError, match="wheel 顶层成员布局"):
		verifier.check_wheel_layout("src/boss_agent_cli/__init__.py", VERSION)


def test_artifact_check_rejects_wrong_src_wheel_layout(verifier, tmp_path):
	make_artifacts(tmp_path, member="src/boss_agent_cli/__init__.py")
	with pytest.raises(verifier.VerificationError, match="wheel 顶层成员布局"):
		verifier.check_artifacts(tmp_path, VERSION)


@pytest.mark.parametrize(
	("filename", "tags"),
	[
		("boss_agent_cli-1.2.3-1abc-py3-none-any.whl", ("py3-none-any",)),
		("boss_agent_cli-1.2.3-py2.py3-none-any.whl", ("py2-none-any", "py3-none-any")),
		("boss_agent_cli-1.2.3-py2.py3-none-any.whl", ("py2.py3-none-any",)),
	],
)
def test_wheel_accepts_build_and_compressed_tags(verifier, tmp_path, filename, tags):
	make_artifacts(tmp_path, wheel_filename=filename, wheel_tags=tags)
	verifier.check_artifacts(tmp_path, VERSION)


def test_wheel_accepts_sha512_record_and_unlisted_signature_sidecar(verifier, tmp_path):
	make_artifacts(
		tmp_path,
		record_algorithm="sha512",
		wheel_files={f"boss_agent_cli-{VERSION}.dist-info/RECORD.jws": b"signature"},
		record_excluded=(f"boss_agent_cli-{VERSION}.dist-info/RECORD.jws",),
	)
	verifier.check_artifacts(tmp_path, VERSION)


def test_wheel_validator_accepts_absolute_archive_path(verifier, tmp_path):
	wheel = make_artifacts(tmp_path)
	with zipfile.ZipFile(wheel) as archive:
		verifier.validate_wheel_archive(archive, str(wheel), VERSION, allow_data=False)


@pytest.mark.parametrize(
	("filename", "tags"),
	[
		("boss_agent_cli-1.2.3-any.whl", ("py3-none-any",)),
		("boss_agent_cli-1.2.3-py3-none-any.whl", ("py2-none-any",)),
		("boss_agent_cli-1.2.3-bad0-py3-none-any.whl", ("py3-none-any",)),
	],
)
def test_wheel_rejects_invalid_filename_or_tag_mismatch(verifier, tmp_path, filename, tags):
	make_artifacts(tmp_path, wheel_filename=filename, wheel_tags=tags)
	with pytest.raises(verifier.VerificationError):
		verifier.check_artifacts(tmp_path, VERSION)


@pytest.mark.parametrize(
	"control_name",
	["WHEEL", "RECORD"],
)
def test_wheel_requires_unique_control_files(verifier, tmp_path, control_name):
	wheel = make_artifacts(tmp_path)
	dist_info = f"boss_agent_cli-{VERSION}.dist-info"
	with zipfile.ZipFile(wheel, "a") as archive:
		archive.writestr(f"{dist_info}/{control_name}.extra", b"extra")
		archive.writestr(f"{dist_info}/{control_name}", b"duplicate")
	with pytest.raises(verifier.VerificationError):
		verifier.check_artifacts(tmp_path, VERSION)
	make_artifacts(tmp_path, omit_wheel=control_name == "WHEEL", omit_record=control_name == "RECORD")
	with pytest.raises(verifier.VerificationError):
		verifier.check_artifacts(tmp_path, VERSION)


@pytest.mark.parametrize("override", ["hash", "size"])
def test_wheel_rejects_record_digest_or_size_mismatch(verifier, tmp_path, override):
	arguments = {}
	if override == "hash":
		arguments["record_hash_overrides"] = {"boss_agent_cli/__init__.py": "YWJj"}
	else:
		arguments["record_size_overrides"] = {"boss_agent_cli/__init__.py": 999}
	make_artifacts(tmp_path, member="boss_agent_cli/__init__.py", **arguments)
	with pytest.raises(verifier.VerificationError, match="RECORD"):
		verifier.check_artifacts(tmp_path, VERSION)


def test_wheel_rejects_record_missing_packaged_member(verifier, tmp_path):
	make_artifacts(
		tmp_path,
		member="boss_agent_cli/__init__.py",
		record_omitted=("boss_agent_cli/__init__.py",),
	)
	with pytest.raises(verifier.VerificationError, match="RECORD 缺少成员"):
		verifier.check_artifacts(tmp_path, VERSION)


@pytest.mark.parametrize(
	"record_text",
	[
		"boss_agent_cli/__init__.py,sha256=bad,11\n",
		"boss_agent_cli/__init__.py,sha256=invalid=,11\n",
		"boss_agent_cli/__init__.py,md5=YWJj,11\n",
		"boss_agent_cli/__init__.py,sha256=YWJj,999\n",
		"boss_agent_cli/__init__.py,sha256=YWJj\n",
		"../escape,sha256=YWJj,1\n",
	],
)
def test_wheel_rejects_malformed_record_rows(verifier, tmp_path, record_text):
	make_artifacts(tmp_path, record_text=record_text)
	with pytest.raises(verifier.VerificationError):
		verifier.check_artifacts(tmp_path, VERSION)


def test_wheel_rejects_record_missing_member_or_duplicate_row(verifier, tmp_path):
	make_artifacts(tmp_path, record_text="")
	with pytest.raises(verifier.VerificationError, match="RECORD"):
		verifier.check_artifacts(tmp_path, VERSION)
	make_artifacts(
		tmp_path,
		record_text=(
			"boss_agent_cli/duplicate.py,sha256=YWJj,1\n"
			"boss_agent_cli/duplicate.py,sha256=YWJj,1\n"
		),
	)
	with pytest.raises(verifier.VerificationError):
		verifier.check_artifacts(tmp_path, VERSION)


def test_duplicate_wheel_member_is_rejected(verifier, tmp_path):
	wheel = make_artifacts(tmp_path, member="boss_agent_cli/__init__.py")
	with zipfile.ZipFile(wheel, "a") as archive:
		archive.writestr("boss_agent_cli/__init__.py", "shadowed")
	with pytest.raises(verifier.VerificationError, match="重复成员"):
		verifier.check_artifacts(tmp_path, VERSION)


@pytest.mark.parametrize(
	"alias",
	["./boss_agent_cli/__init__.py", "boss_agent_cli//__init__.py", "boss_agent_cli/./__init__.py"],
)
def test_noncanonical_wheel_member_alias_is_rejected(verifier, tmp_path, alias):
	make_artifacts(tmp_path, member=alias)
	with pytest.raises(verifier.VerificationError, match="非规范归档路径"):
		verifier.check_artifacts(tmp_path, VERSION)


def test_duplicate_sdist_member_is_rejected(verifier, tmp_path):
	make_artifacts(tmp_path, sdist_members=[f"boss_agent_cli-{VERSION}/README.md"])
	sdist = tmp_path / f"boss_agent_cli-{VERSION}.tar.gz"
	with tarfile.open(sdist) as source:
		members = [(member, source.extractfile(member).read() if member.isfile() else None) for member in source.getmembers()]
	with tarfile.open(sdist, "w:gz") as archive:
		for member, payload in members:
			if payload is None:
				archive.addfile(member)
			else:
				archive.addfile(member, io.BytesIO(payload))
		info = tarfile.TarInfo(f"boss_agent_cli-{VERSION}/README.md")
		info.size = len(b"shadowed")
		archive.addfile(info, io.BytesIO(b"shadowed"))
	with pytest.raises(verifier.VerificationError, match="重复成员"):
		verifier.check_artifacts(tmp_path, VERSION)


def test_noncanonical_sdist_member_alias_is_rejected(verifier, tmp_path):
	make_artifacts(tmp_path, sdist_members=[f"boss_agent_cli-{VERSION}/./README.md"])
	with pytest.raises(verifier.VerificationError, match="非规范归档路径"):
		verifier.check_artifacts(tmp_path, VERSION)


def test_sdist_directory_members_are_not_tracked_files(verifier, tmp_path, monkeypatch):
	make_artifacts(tmp_path, sdist_members=[f"boss_agent_cli-{VERSION}/src/"])
	monkeypatch.setattr(verifier, "tracked_files", lambda root, *, timeout: set())
	result = verifier.check_artifacts(tmp_path, VERSION, root=tmp_path)
	assert result["sdist_completeness"]["sdist_file_count"] == 1


def test_sdist_directory_cannot_satisfy_tracked_file(verifier, tmp_path, monkeypatch):
	make_artifacts(tmp_path, sdist_members=[f"boss_agent_cli-{VERSION}/README.md/"])
	monkeypatch.setattr(verifier, "tracked_files", lambda root, *, timeout: {"README.md"})
	with pytest.raises(verifier.VerificationError, match="README.md"):
		verifier.check_artifacts(tmp_path, VERSION, root=tmp_path)


def test_sdist_rejects_sparse_member(verifier, tmp_path):
	make_artifacts(tmp_path)
	sdist = tmp_path / f"boss_agent_cli-{VERSION}.tar.gz"
	with tarfile.open(sdist) as source:
		members = [(item, source.extractfile(item).read() if item.isfile() else None) for item in source.getmembers()]
	with tarfile.open(sdist, "w:gz") as archive:
		for item, data in members:
			archive.addfile(item, io.BytesIO(data) if data is not None else None)
		item = tarfile.TarInfo(f"boss_agent_cli-{VERSION}/sparse.bin")
		item.type = tarfile.GNUTYPE_SPARSE
		item.size = 0
		archive.addfile(item, io.BytesIO())
	with pytest.raises(verifier.VerificationError, match="类型或路径"):
		verifier.check_artifacts(tmp_path, VERSION)


def test_sdist_rejects_regular_file_with_trailing_slash(verifier, tmp_path):
	make_artifacts(tmp_path)
	sdist = tmp_path / f"boss_agent_cli-{VERSION}.tar.gz"
	with tarfile.open(sdist) as source:
		members = [(item, source.extractfile(item).read() if item.isfile() else None) for item in source.getmembers()]
	with tarfile.open(sdist, "w:gz") as archive:
		for item, data in members:
			archive.addfile(item, io.BytesIO(data) if data is not None else None)
		item = tarfile.TarInfo(f"boss_agent_cli-{VERSION}/smuggled/")
		item.type = tarfile.REGTYPE
		item.size = len(b"payload")
		archive.addfile(item, io.BytesIO(b"payload"))
	with pytest.raises(verifier.VerificationError, match="类型或路径"):
		verifier.check_artifacts(tmp_path, VERSION)


def test_wheel_crc_detects_non_metadata_corruption(verifier, tmp_path):
	wheel = make_artifacts(tmp_path, member="boss_agent_cli/__init__.py")
	with zipfile.ZipFile(wheel) as archive:
		info = archive.getinfo("boss_agent_cli/__init__.py")
	with wheel.open("r+b") as stream:
		stream.seek(info.header_offset + 30 + len(info.filename.encode()))
		stream.write(b"X")
	with pytest.raises(verifier.VerificationError, match="CRC|读取失败"):
		verifier.check_artifacts(tmp_path, VERSION)


def test_removed_extra_and_duplicate_version_are_rejected(verifier):
	for extra in ("Provides-Extra: bridge\n", f"Version: {VERSION}\n"):
		with pytest.raises(verifier.VerificationError):
			verifier.check_metadata(metadata(extra=extra), VERSION)


@pytest.mark.parametrize("windows,executable", [(False, "bin/python"), (True, "Scripts/python.exe")])
def test_environment_isolated_and_platform_aware(verifier, monkeypatch, tmp_path, windows, executable):
	for key in ("PYTHONPATH", "PYTHONHOME", "VIRTUAL_ENV", "BOSS_DATA_DIR", "UV_TARGET", "PIP_TARGET"):
		monkeypatch.setenv(key, "unwanted")
	python, env = verifier.environment(tmp_path, windows=windows)
	assert python == tmp_path / executable
	assert env["PATH"].startswith(str(python.parent))
	assert not {"PYTHONPATH", "PYTHONHOME", "VIRTUAL_ENV", "BOSS_DATA_DIR", "UV_TARGET", "PIP_TARGET"} & env.keys()
	assert env["PYTHONUTF8"] == "1"


def test_environment_strips_inherited_credentials_but_keeps_path(verifier, monkeypatch, tmp_path):
	"""安装/探针子进程不能继承 token/secret 等凭据，但 PATH/HOME 必须保留。"""
	secrets = {
		"GITHUB_TOKEN": "gh" + "p_" + "leak",
		"PYPI_API_TOKEN": "pypi_" + "leak",
		"AWS_SECRET_ACCESS_KEY": "aws_" + "leak",
		"STRIPE_API_KEY": "s" + "k_" + "leak",
		"SESSION_COOKIE": "cookie_" + "leak",
		"DB_PASSWORD": "db_" + "leak",
		"GOOGLE_APPLICATION_CREDENTIALS": "/tmp/sa.json",
	}
	for key, value in secrets.items():
		monkeypatch.setenv(key, value)
	monkeypatch.setenv("PATH", "/usr/local/bin:/usr/bin:/bin")
	monkeypatch.setenv("HOME", "/home/tester")
	monkeypatch.setenv("LANG", "en_US.UTF-8")

	_, env = verifier.environment(tmp_path, windows=False)

	assert not secrets.keys() & env.keys()
	assert env["PATH"].startswith(str(tmp_path / "bin"))
	assert "/usr/local/bin" in env["PATH"]
	assert env["HOME"] == "/home/tester"
	assert env["LANG"] == "en_US.UTF-8"


def test_git_clean_and_tag_checks(verifier, monkeypatch, tmp_path):
	responses = {
		("rev-parse", "HEAD"): "abc",
		("status", "--porcelain", "--untracked-files=all"): "",
		("rev-parse", "--verify", f"refs/tags/v{VERSION}^{{commit}}"): "abc",
	}
	monkeypatch.setattr(verifier, "run_command", lambda argv, **kw: responses[tuple(argv[1:])])
	assert verifier.check_git(tmp_path, VERSION, timeout=1, require_clean=True, tag=f"v{VERSION}")["clean"]
	responses[("status", "--porcelain", "--untracked-files=all")] = " M changed.py"
	with pytest.raises(verifier.VerificationError, match="不干净"):
		verifier.check_git(tmp_path, VERSION, timeout=1, require_clean=True, tag=None)
	with pytest.raises(verifier.VerificationError, match="标签"):
		verifier.check_git(tmp_path, VERSION, timeout=1, require_clean=False, tag="v0.0.1")


def _git(repo, *args):
	return subprocess.run(
		["git", *args],
		cwd=repo,
		check=True,
		capture_output=True,
		text=True,
	).stdout.strip()


def _git_repository(tmp_path):
	repo = tmp_path / "repo"
	repo.mkdir()
	_git(repo, "init", "-b", "master")
	_git(repo, "config", "user.name", "Release Test")
	_git(repo, "config", "user.email", "release-test@example.invalid")
	_git(repo, "config", "commit.gpgsign", "false")
	(repo / "tracked.txt").write_text("first\n", encoding="utf-8")
	_git(repo, "add", "tracked.txt")
	_git(repo, "commit", "-m", "first")
	return repo


def test_require_master_accepts_ancestor_and_rejects_unrelated_history(verifier, tmp_path):
	repo = _git_repository(tmp_path)
	first = _git(repo, "rev-parse", "HEAD")
	(repo / "tracked.txt").write_text("second\n", encoding="utf-8")
	_git(repo, "commit", "-am", "second")
	second = _git(repo, "rev-parse", "HEAD")
	_git(repo, "update-ref", "refs/remotes/origin/master", second)

	_git(repo, "checkout", "--detach", first)
	result = verifier.check_git(
		repo,
		VERSION,
		timeout=10,
		require_clean=True,
		tag=None,
		require_master=True,
	)
	assert result["commit"] == first
	assert result["master"] == second
	assert result["master_ancestor"] is True

	_git(repo, "checkout", "--orphan", "unrelated")
	_git(repo, "rm", "-rf", ".")
	_git(repo, "commit", "--allow-empty", "-m", "unrelated")
	with pytest.raises(verifier.VerificationError, match="origin/master"):
		verifier.check_git(
			repo,
			VERSION,
			timeout=10,
			require_clean=True,
			tag=None,
			require_master=True,
		)


def test_require_master_needs_fetched_origin_master(verifier, tmp_path):
	repo = _git_repository(tmp_path)
	without_requirement = verifier.check_git(
		repo,
		VERSION,
		timeout=10,
		require_clean=True,
		tag=None,
	)
	assert "master" not in without_requirement
	with pytest.raises(verifier.VerificationError, match="git fetch origin master"):
		verifier.check_git(
			repo,
			VERSION,
			timeout=10,
			require_clean=True,
			tag=None,
			require_master=True,
		)


def test_require_master_rejects_shared_history_that_is_not_ancestor(verifier, tmp_path):
	repo = _git_repository(tmp_path)
	first = _git(repo, "rev-parse", "HEAD")
	(repo / "tracked.txt").write_text("master\n", encoding="utf-8")
	_git(repo, "commit", "-am", "master")
	master = _git(repo, "rev-parse", "HEAD")
	_git(repo, "update-ref", "refs/remotes/origin/master", master)

	_git(repo, "checkout", "--detach", first)
	(repo / "tracked.txt").write_text("feature\n", encoding="utf-8")
	_git(repo, "commit", "-am", "feature")

	with pytest.raises(verifier.VerificationError, match="不是 origin/master 的祖先"):
		verifier.check_git(
			repo,
			VERSION,
			timeout=10,
			require_clean=True,
			tag=None,
			require_master=True,
		)


def test_verify_forwards_require_master(verifier, monkeypatch, tmp_path):
	source_tree(tmp_path)
	seen = {}

	def fake_check_git(*args, **kwargs):
		seen.update(kwargs)
		return {"clean": True}

	monkeypatch.setattr(verifier, "check_git", fake_check_git)
	report = verifier.verify(options(require_master=True), tmp_path)
	assert report["ok"]
	assert seen["require_master"] is True


def test_command_timeout_kills_process_group(verifier, monkeypatch, tmp_path):
	process = MagicMock()
	process.__enter__.return_value = process
	process.pid = 999999
	process.communicate.side_effect = [subprocess.TimeoutExpired("uv", 1), ("", "")]
	monkeypatch.setattr(verifier.subprocess, "Popen", lambda *a, **kw: process)
	kill = MagicMock()
	monkeypatch.setattr(verifier, "os", SimpleNamespace(name="posix", killpg=kill))
	with pytest.raises(verifier.VerificationError, match="超时"):
		verifier.run_command(["uv"], cwd=tmp_path, timeout=1)
	kill.assert_called_once_with(process.pid, verifier.signal.SIGKILL)
	assert process.communicate.call_args.kwargs["timeout"] == verifier._TIMEOUT_CLEANUP_GRACE_SECONDS


def test_command_timeout_survives_killpg_permission_error(verifier, monkeypatch, tmp_path):
	process = MagicMock()
	process.__enter__.return_value = process
	process.pid = 999999
	process.communicate.side_effect = [subprocess.TimeoutExpired("uv", 1), ("", "")]
	monkeypatch.setattr(verifier.subprocess, "Popen", lambda *a, **kw: process)
	kill = MagicMock(side_effect=PermissionError("not permitted"))
	monkeypatch.setattr(verifier, "os", SimpleNamespace(name="posix", killpg=kill))
	with pytest.raises(verifier.VerificationError, match="超时"):
		verifier.run_command(["uv"], cwd=tmp_path, timeout=1)
	kill.assert_called_once_with(process.pid, verifier.signal.SIGKILL)


def test_command_timeout_bounds_second_communicate(verifier, monkeypatch, tmp_path):
	process = MagicMock()
	process.__enter__.return_value = process
	process.pid = 999999
	process.returncode = None
	process.communicate.side_effect = [
		subprocess.TimeoutExpired("uv", 1),
		subprocess.TimeoutExpired("uv", verifier._TIMEOUT_CLEANUP_GRACE_SECONDS),
	]
	monkeypatch.setattr(verifier.subprocess, "Popen", lambda *a, **kw: process)
	kill = MagicMock()
	monkeypatch.setattr(verifier, "os", SimpleNamespace(name="posix", killpg=kill))
	with pytest.raises(verifier.VerificationError, match="超时"):
		verifier.run_command(["uv"], cwd=tmp_path, timeout=1)
	assert process.communicate.call_args.kwargs["timeout"] == verifier._TIMEOUT_CLEANUP_GRACE_SECONDS
	assert process.wait.call_args.kwargs["timeout"] == verifier._TIMEOUT_CLEANUP_GRACE_SECONDS


def test_offline_report_never_installs(verifier, monkeypatch, tmp_path):
	source_tree(tmp_path)
	make_artifacts(tmp_path / "dist")
	monkeypatch.setattr(verifier, "check_git", lambda *a, **kw: {"clean": False, "commit": "abc"})
	monkeypatch.setattr(verifier, "tracked_files", lambda root, *, timeout: {"PKG-INFO"})
	monkeypatch.setattr(verifier, "run_command", lambda *a, **kw: pytest.fail("默认检查不运行安装器"))
	report = verifier.verify(options(tmp_path / "dist"), tmp_path)
	assert report["ok"]
	assert [s["status"] for s in report["steps"]][-3:] == ["not_run"] * 3


@pytest.mark.parametrize(
	"failure",
	[
		None,
		"uv_missing",
		"install",
		"probe_json",
		"probe_deep_json",
		"probe_false",
		"probe_version",
		"probe_incomplete",
	],
)
def test_fresh_install_reports_failures_and_cleans(verifier, monkeypatch, tmp_path, failure):
	source_tree(tmp_path)
	make_artifacts(tmp_path / "dist")
	monkeypatch.setattr(verifier, "check_git", lambda *a, **kw: {"clean": True})
	monkeypatch.setattr(verifier, "tracked_files", lambda root, *, timeout: {"PKG-INFO"})
	monkeypatch.setattr(verifier.shutil, "which", lambda name: None if failure == "uv_missing" else "/fake/uv")
	calls = []

	def run(argv, **kw):
		calls.append((argv, kw))
		if "pip" in argv and failure == "install":
			raise verifier.VerificationError("安装失败")
		if argv[0].endswith(("python", "python.exe")):
			if failure == "probe_json":
				return "not json"
			if failure == "probe_deep_json":
				return "[" * 100_000 + "]" * 100_000
			if failure == "probe_incomplete":
				return json.dumps({"ok": True, "version": VERSION})
			return json.dumps(
				probe_report(ok=failure != "probe_false", version="0.0.1" if failure == "probe_version" else VERSION)
			)
		return ""

	monkeypatch.setattr(verifier, "run_command", run)
	report = verifier.verify(options(tmp_path / "dist", fresh_install=True), tmp_path)
	assert report["ok"] is (failure is None)
	if failure:
		assert any(s["status"] == "failed" for s in report["steps"])
	for argv, kwargs in calls:
		assert not kwargs["cwd"].exists()
		assert "PYTHONPATH" not in kwargs["env"]
	if failure is None:
		assert calls[1][0][-1].endswith(".whl[mcp]")
		assert "--refresh-package" not in calls[1][0]


@pytest.mark.parametrize("install_fails", [False, True])
def test_pypi_uses_exact_version_and_refreshes_only_target(verifier, monkeypatch, tmp_path, install_fails):
	monkeypatch.setattr(verifier, "check_git", lambda *a, **kw: {"clean": True})
	monkeypatch.setattr(verifier.shutil, "which", lambda _: "/fake/uv")
	calls = []

	def run(argv, **kw):
		calls.append(argv)
		if "pip" in argv and install_fails:
			raise verifier.VerificationError("安装失败")
		return json.dumps(probe_report()) if argv[0].endswith(("python", "python.exe")) else ""

	monkeypatch.setattr(verifier, "run_command", run)
	report = verifier.verify(options(pypi_version=VERSION), tmp_path)
	assert report["ok"] is (not install_fails)
	install = calls[1]
	assert install[-1] == f"boss-agent-cli[mcp]=={VERSION}"
	assert "--refresh-package" in install
	assert install[install.index("--refresh-package") + 1] == "boss-agent-cli"
	assert install.count("--refresh-package") == 1
	assert "--refresh" not in install
	assert "--no-cache" not in install
	assert report["steps"][-1]["status"] == ("not_run" if install_fails else "passed")


def test_cli_failure_is_single_json(verifier, monkeypatch, tmp_path, capsys):
	monkeypatch.setattr(verifier, "source_version", lambda root: VERSION)
	monkeypatch.setattr(verifier, "check_git", lambda *a, **kw: {"clean": True})
	assert verifier.main(["--artifacts", str(tmp_path), "--json"]) == 1
	result = json.loads(capsys.readouterr().out)
	assert result["ok"] is False
	assert result["steps"][2]["status"] == "failed"


def test_probe_rejects_missing_tools_and_wrong_envelope(probe_module):
	probe_module.check_tools(["a", "b"], ["b", "a"])
	for actual in (["a"], ["a", "a", "b"]):
		with pytest.raises(probe_module.ProbeError):
			probe_module.check_tools(actual, ["a", "b"])
	with pytest.raises(probe_module.ProbeError):
		probe_module.envelope('{"ok":true}')


@pytest.mark.parametrize("windows", [False, True])
@pytest.mark.parametrize("installed", [False, True])
def test_probe_requires_and_starts_the_installed_mcp_launcher(probe_module, monkeypatch, tmp_path, windows, installed):
	stdio = pytest.importorskip("mcp.client.stdio")
	import boss_agent_cli
	from boss_agent_cli.platforms import list_platforms

	prefix = tmp_path / "venv"
	bin_dir = prefix / ("Scripts" if windows else "bin")
	bin_dir.mkdir(parents=True)
	suffix = ".exe" if windows else ""
	launcher = bin_dir / f"boss-mcp{suffix}"
	data_dir = tmp_path / "data"
	data_dir.mkdir()
	if installed:
		launcher.touch()
	monkeypatch.setattr(boss_agent_cli, "__file__", str(prefix / "boss_agent_cli" / "__init__.py"))
	monkeypatch.setattr(
		probe_module,
		"sys",
		SimpleNamespace(prefix=str(prefix), base_prefix=str(tmp_path / "base"), executable=str(bin_dir / f"python{suffix}")),
	)
	monkeypatch.setattr(
		probe_module,
		"os",
		SimpleNamespace(name="nt" if windows else "posix", environ={}, pathsep=";" if windows else ":"),
	)
	distribution = SimpleNamespace(locate_file=lambda _: prefix, version=boss_agent_cli.__version__, metadata=MagicMock())
	monkeypatch.setattr(probe_module.importlib.metadata, "distribution", lambda _: distribution)
	monkeypatch.setattr(
		probe_module,
		"envelope",
		lambda command, _: {
			"ok": True,
			"command": command,
			"data": {"platforms": [{"name": name} for name in list_platforms()], "commands": ["schema"]},
		},
	)
	run = MagicMock(side_effect=lambda argv, **_: SimpleNamespace(stdout=argv[4], stderr="", returncode=0))
	monkeypatch.setattr(probe_module, "subprocess", SimpleNamespace(run=run))
	launch = MagicMock(side_effect=probe_module.ProbeError("offline transport stub"))
	monkeypatch.setattr(stdio, "stdio_client", launch)

	with pytest.raises(probe_module.ProbeError, match="offline transport stub" if installed else "缺少 boss-mcp"):
		asyncio.run(probe_module.probe(boss_agent_cli.__version__, data_dir, 10))
	if not installed:
		run.assert_not_called()
		launch.assert_not_called()
		return
	launch.assert_called_once()
	server = launch.call_args.args[0]
	assert server.command == str(launcher)
	assert server.args == ["--data-dir", str(data_dir)]
	assert server.cwd == data_dir


@pytest.mark.parametrize("sent,code", [(True, "CONFIRMATION_REQUIRED"), (False, "AUTH_REQUIRED")])
def test_probe_rejects_unsafe_or_wrong_confirmation_result(probe_module, sent, code):
	with pytest.raises(probe_module.ProbeError):
		probe_module.check_preview(
			{"ok": True, "data": {"dry_run": True, "sent": sent}}, {"ok": False, "error": {"code": code}}
		)


def test_windows_timeout_terminates_process_tree(verifier, monkeypatch, tmp_path):
	process = MagicMock()
	process.__enter__.return_value = process
	process.pid = 123
	process.communicate.side_effect = [subprocess.TimeoutExpired("uv", 1), ("", "")]
	monkeypatch.setattr(verifier.subprocess, "Popen", lambda *a, **kw: process)
	monkeypatch.setattr(verifier, "os", SimpleNamespace(name="nt"))
	kill_tree = MagicMock()
	monkeypatch.setattr(verifier.subprocess, "run", kill_tree)
	with pytest.raises(verifier.VerificationError, match="超时"):
		verifier.run_command(["uv"], cwd=tmp_path, timeout=1)
	assert kill_tree.call_args.args[0] == ["taskkill", "/PID", "123", "/T", "/F"]
	process.kill.assert_called_once()


def test_windows_timeout_ignores_taskkill_and_kill_errors(verifier, monkeypatch, tmp_path):
	process = MagicMock()
	process.__enter__.return_value = process
	process.pid = 123
	process.communicate.side_effect = [subprocess.TimeoutExpired("uv", 1), ("", "")]
	process.kill.side_effect = OSError("already exited")
	monkeypatch.setattr(verifier.subprocess, "Popen", lambda *a, **kw: process)
	monkeypatch.setattr(verifier, "os", SimpleNamespace(name="nt"))
	kill_tree = MagicMock(side_effect=OSError("taskkill missing"))
	monkeypatch.setattr(verifier.subprocess, "run", kill_tree)
	with pytest.raises(verifier.VerificationError, match="超时"):
		verifier.run_command(["uv"], cwd=tmp_path, timeout=1)


@pytest.mark.parametrize(
	"output",
	['{"ok": true}', "invalid", "[" * 100_000 + "]" * 100_000],
	ids=["ok-true", "invalid", "deeply-nested"],
)
def test_nonzero_process_cannot_claim_success(verifier, monkeypatch, tmp_path, output):
	process = MagicMock()
	process.__enter__.return_value = process
	process.returncode = 1
	process.communicate.return_value = (output, "")
	monkeypatch.setattr(verifier.subprocess, "Popen", lambda *a, **kw: process)
	with pytest.raises(verifier.VerificationError, match="退出码 1"):
		verifier.run_command(["python"], cwd=tmp_path, timeout=1, allow_failure=True)


def test_failed_command_reports_the_stderr_reason(verifier, monkeypatch, tmp_path):
	"""失败报告要带上 stderr 尾部：只报退出码无法区分索引延迟与真实冲突（Issue #1107）。"""
	process = MagicMock()
	process.__enter__.return_value = process
	process.returncode = 1
	process.communicate.return_value = (
		"",
		"  × No solution found when resolving dependencies:\n"
		"  ╰─▶ Because there is no version of boss-agent-cli[mcp]==999.0.0\n"
		"Using credentials from https://maintainer:hunter2@nested@pypi.example/simple\n",
	)
	monkeypatch.setattr(verifier.subprocess, "Popen", lambda *a, **kw: process)

	with pytest.raises(verifier.VerificationError) as error:
		verifier.run_command(["uv", "pip", "install"], cwd=tmp_path, timeout=1)

	message = str(error.value)
	assert message.startswith("uv 失败，退出码 1：")
	assert "no version of boss-agent-cli[mcp]==999.0.0" in message
	assert "https://[REDACTED]@pypi.example/simple" in message
	assert "hunter2" not in message
	assert "nested@" not in message


def test_failed_command_tail_is_bounded_and_keeps_the_last_lines(verifier, monkeypatch, tmp_path):
	process = MagicMock()
	process.__enter__.return_value = process
	process.returncode = 2
	lines = [f"line-{index:02d}" for index in range(40)] + ["x" * 5000]
	process.communicate.return_value = ("", "\n".join(lines))
	monkeypatch.setattr(verifier.subprocess, "Popen", lambda *a, **kw: process)

	with pytest.raises(verifier.VerificationError) as error:
		verifier.run_command(["git", "ls-files"], cwd=tmp_path, timeout=1)

	message = str(error.value)
	assert message.startswith("git 失败，退出码 2：")
	assert "line-39" in message
	assert "line-00" not in message
	tail_lines = message.split("：", 1)[1].splitlines()
	assert len(tail_lines) == verifier._STDERR_TAIL_LINES
	assert all(len(line) <= verifier._STDERR_LINE_LIMIT for line in tail_lines)
	assert "x" * verifier._STDERR_LINE_LIMIT in message
	assert "x" * (verifier._STDERR_LINE_LIMIT + 1) not in message


def test_credentials_are_redacted_before_truncation(verifier, monkeypatch, tmp_path):
	"""凭据的 `@` 落在 300 字符之外时也必须整体抹掉（Issue #1107 复核）。

	先截断再脱敏会切掉 `user:pass@host` 的 `@`，正则认不出 userinfo，凭据
	前缀原样进入报告；因此顺序必须是先脱敏、后截断。
	"""
	process = MagicMock()
	process.__enter__.return_value = process
	process.returncode = 1
	process.communicate.return_value = ("", "x" * 270 + " https://maintainer:" + "A" * 100 + "@pypi.example/simple")
	monkeypatch.setattr(verifier.subprocess, "Popen", lambda *a, **kw: process)

	with pytest.raises(verifier.VerificationError) as error:
		verifier.run_command(["uv"], cwd=tmp_path, timeout=1)

	message = str(error.value)
	assert "https://[REDACTED]@" in message
	assert "A" * 10 not in message
	tail_lines = message.split("：", 1)[1].splitlines()
	assert all(len(line) <= verifier._STDERR_LINE_LIMIT for line in tail_lines)


def test_bare_userinfo_query_credentials_and_bearer_are_redacted(verifier, monkeypatch, tmp_path):
	"""无 scheme 的 userinfo、查询串凭据与 Bearer 令牌同样先抹掉。"""
	process = MagicMock()
	process.__enter__.return_value = process
	process.returncode = 1
	process.communicate.return_value = (
		"",
		"index user:hunter2@pypi.example/simple?token=abc123&page=2\n"
		"Authorization: Bearer " + "gh" + "p_" + "abcdefghijklmnop" + "\n"
		"note: expected Bearer token\n",
	)
	monkeypatch.setattr(verifier.subprocess, "Popen", lambda *a, **kw: process)

	with pytest.raises(verifier.VerificationError) as error:
		verifier.run_command(["uv"], cwd=tmp_path, timeout=1)

	message = str(error.value)
	assert "[REDACTED]@pypi.example/simple" in message
	assert "token=[REDACTED]" in message
	assert "hunter2" not in message
	assert "abc123" not in message
	assert "gh" + "p_" + "abcdefghijklmnop" not in message
	assert "page=2" in message
	assert "expected Bearer token" in message


@pytest.mark.parametrize(
	("line", "secret"),
	[
		("UV_PUBLISH_TOKEN=" + "pypi" + "-abc123", "pypi" + "-abc123"),
		("PYPI_API_TOKEN=" + "pypi" + "-def456", "pypi" + "-def456"),
		("GITHUB_TOKEN=" + "gh" + "p_" + "abcdefghijklmnop", "gh" + "p_" + "abcdefghijklmnop"),
		("AWS_SECRET_ACCESS_KEY=" + "aws" + "-secret-value", "aws" + "-secret-value"),
		("Authorization: Basic " + "dXNl" + "cjpw" + "YXNz" + "d29y" + "ZA==", "dXNl" + "cjpw" + "YXNz" + "d29y" + "ZA=="),
		("Cookie: session=" + "session" + "-secret; uid=42", "session" + "-secret"),
		("Set-Cookie: token=" + "cookie" + "-secret; Path=/", "cookie" + "-secret"),
	],
)
def test_redact_credentials_covers_env_tokens_auth_basic_and_cookies(verifier, line, secret):
	redacted = verifier._redact_credentials(line)
	assert secret not in redacted
	assert "[REDACTED]" in redacted


@pytest.mark.parametrize(
	"line",
	[
		"the token appears in a sentence",
		"tokenizer=bert-base-chinese",
		"created_at=2026-12-18T00:00:00Z",
	],
)
def test_redact_credentials_does_not_touch_ordinary_text(verifier, line):
	assert verifier._redact_credentials(line) == line


def test_failed_command_without_output_keeps_the_plain_message(verifier, monkeypatch, tmp_path):
	process = MagicMock()
	process.__enter__.return_value = process
	process.returncode = 3
	process.communicate.return_value = ("", " \n\t\n")
	monkeypatch.setattr(verifier.subprocess, "Popen", lambda *a, **kw: process)

	with pytest.raises(verifier.VerificationError) as error:
		verifier.run_command(["uv"], cwd=tmp_path, timeout=1)

	assert str(error.value) == "uv 失败，退出码 3"


def test_probe_timeout_is_a_failed_json_report(probe_module, monkeypatch, capsys):
	async def blocked(*args):
		await asyncio.Future()

	monkeypatch.setattr(probe_module, "probe", blocked)
	assert probe_module.main(["--version", VERSION, "--timeout", "0.01"]) == 1
	result = json.loads(capsys.readouterr().out)
	assert result["ok"] is False
	assert result["error"] == "TimeoutError"


def _fake_system_temp(monkeypatch, capture_module, tmp_path):
	sys_temp = tmp_path / "sys-temp"
	sys_temp.mkdir()
	monkeypatch.setattr(capture_module.tempfile, "gettempdir", lambda: str(sys_temp))
	return sys_temp


def test_capture_output_allows_dot_capture_and_temp(capture_module, monkeypatch, tmp_path):
	sys_temp = _fake_system_temp(monkeypatch, capture_module, tmp_path)
	monkeypatch.chdir(tmp_path)
	assert capture_module._validate_output_path(".capture/request-identity.json") == (
		tmp_path / ".capture/request-identity.json"
	).resolve()
	temp_output = sys_temp / "capture-test.json"
	assert capture_module._validate_output_path(str(temp_output)) == temp_output.resolve()


def test_capture_output_allows_real_system_temp_root(capture_module):
	"""macOS 的 /var 是指向 /private/var 的系统链接，真实 temp 根不能被误拒。"""
	temp_output = Path(capture_module.tempfile.gettempdir()) / "capture-test.json"
	assert capture_module._validate_output_path(str(temp_output)) == temp_output.resolve()


def test_capture_output_rejects_tracked_path(capture_module, monkeypatch, tmp_path):
	_fake_system_temp(monkeypatch, capture_module, tmp_path)
	repo = _git_repository(tmp_path)
	monkeypatch.chdir(repo)
	with pytest.raises(capture_module.OutputPathRejected):
		capture_module._validate_output_path("identity.json")


def test_capture_output_allows_gitignored_path(capture_module, monkeypatch, tmp_path):
	_fake_system_temp(monkeypatch, capture_module, tmp_path)
	repo = _git_repository(tmp_path)
	(repo / ".gitignore").write_text("identity.json\n", encoding="utf-8")
	monkeypatch.chdir(repo)
	assert capture_module._validate_output_path("identity.json") == (repo / "identity.json").resolve()


@pytest.mark.parametrize("dir_fd_supported", [True, False])
def test_capture_writes_private_file_mode(capture_module, monkeypatch, tmp_path, dir_fd_supported):
	"""抓包产物含完整 Cookie/响应体，必须只允许属主读写。"""
	import sys

	_fake_system_temp(monkeypatch, capture_module, tmp_path)
	monkeypatch.chdir(tmp_path)
	if not dir_fd_supported:
		monkeypatch.setattr(capture_module.os, "supports_dir_fd", set())
	target = tmp_path / ".capture" / "request-identity.json"
	monkeypatch.setattr(
		capture_module,
		"_capture",
		lambda **kwargs: {"record_count": 0, "records": [], "final_url": "https://example.com/"},
	)
	monkeypatch.setattr(sys, "argv", ["capture_request_identity.py", "--output", str(target)])
	assert capture_module.main([]) == 0
	assert (target.stat().st_mode & 0o777) == 0o600


def test_capture_rejects_symlink_replaced_after_validation(capture_module, monkeypatch, tmp_path):
	"""预检通过后、写入前被替换为符号链接，也不能覆盖或 chmod 外部文件。"""
	import sys

	_fake_system_temp(monkeypatch, capture_module, tmp_path)
	monkeypatch.chdir(tmp_path)
	output_dir = tmp_path / ".capture"
	output_dir.mkdir()
	target = output_dir / "request-identity.json"
	outside = tmp_path / "outside.txt"
	outside.write_text("keep-me", encoding="utf-8")
	outside.chmod(0o644)

	def replace_after_capture(**kwargs):
		target.symlink_to(outside)
		return {"record_count": 0, "records": [], "final_url": "https://example.com/"}

	monkeypatch.setattr(capture_module, "_capture", replace_after_capture)
	monkeypatch.setattr(sys, "argv", ["capture_request_identity.py", "--output", str(target)])
	assert capture_module.main([]) == 2
	assert outside.read_text(encoding="utf-8") == "keep-me"
	assert (outside.stat().st_mode & 0o777) == 0o644


@pytest.mark.parametrize("dir_fd_supported", [True, False])
def test_capture_rejects_symlink_replaced_during_write_and_cleans_temp(
	capture_module, monkeypatch, tmp_path, dir_fd_supported
):
	"""写入临时文件期间目标被替换为符号链接：拒绝提交并清理临时文件。"""
	import sys

	_fake_system_temp(monkeypatch, capture_module, tmp_path)
	monkeypatch.chdir(tmp_path)
	if not dir_fd_supported:
		monkeypatch.setattr(capture_module.os, "supports_dir_fd", set())
	output_dir = tmp_path / ".capture"
	output_dir.mkdir()
	target = output_dir / "request-identity.json"
	outside = tmp_path / "outside.txt"
	outside.write_text("keep-me", encoding="utf-8")
	outside.chmod(0o644)

	real_validate = capture_module._validate_write_target
	validations = 0

	def swap_after_first_validation(path):
		nonlocal validations
		validations += 1
		validated = real_validate(path)
		if validations == 3:
			target.symlink_to(outside)
		return validated

	monkeypatch.setattr(capture_module, "_validate_write_target", swap_after_first_validation)
	monkeypatch.setattr(
		capture_module,
		"_capture",
		lambda **kwargs: {"record_count": 1, "records": [], "final_url": "https://example.com/"},
	)
	monkeypatch.setattr(sys, "argv", ["capture_request_identity.py", "--output", str(target)])
	assert capture_module.main([]) == 2
	assert outside.read_text(encoding="utf-8") == "keep-me"
	assert (outside.stat().st_mode & 0o777) == 0o644
	assert list(output_dir.iterdir()) == [target]
	assert target.is_symlink()


def test_capture_atomic_replace_does_not_follow_symlink_created_before_replace(
	capture_module, monkeypatch, tmp_path
):
	"""校验后、替换前才出现的符号链接只会被替换自身，绝不写到外部目标。"""
	import sys

	_fake_system_temp(monkeypatch, capture_module, tmp_path)
	monkeypatch.chdir(tmp_path)
	output_dir = tmp_path / ".capture"
	output_dir.mkdir()
	target = output_dir / "request-identity.json"
	outside = tmp_path / "outside.txt"
	outside.write_text("keep-me", encoding="utf-8")
	outside.chmod(0o644)

	real_replace = capture_module.os.replace

	def swap_before_replace(src, dst, **kwargs):
		if not target.exists() and not target.is_symlink():
			target.symlink_to(outside)
		return real_replace(src, dst, **kwargs)

	monkeypatch.setattr(capture_module.os, "replace", swap_before_replace)
	monkeypatch.setattr(
		capture_module,
		"_capture",
		lambda **kwargs: {"record_count": 0, "records": [], "final_url": "https://example.com/"},
	)
	monkeypatch.setattr(sys, "argv", ["capture_request_identity.py", "--output", str(target)])
	assert capture_module.main([]) == 0
	assert not target.is_symlink()
	assert (target.stat().st_mode & 0o777) == 0o600
	assert json.loads(target.read_text(encoding="utf-8"))["final_url"] == "https://example.com/"
	assert outside.read_text(encoding="utf-8") == "keep-me"
	assert (outside.stat().st_mode & 0o777) == 0o644
	assert list(output_dir.iterdir()) == [target]


def test_capture_rejects_existing_symlink_target(capture_module, monkeypatch, tmp_path):
	"""目标本身是符号链接时必须在抓包和写入前拒绝。"""
	_fake_system_temp(monkeypatch, capture_module, tmp_path)
	monkeypatch.chdir(tmp_path)
	output_dir = tmp_path / ".capture"
	output_dir.mkdir()
	outside = tmp_path / "outside.txt"
	outside.write_text("keep-me", encoding="utf-8")
	target = output_dir / "request-identity.json"
	target.symlink_to(outside)

	with pytest.raises(capture_module.OutputPathRejected):
		capture_module._validate_output_path(str(target))
	assert outside.read_text(encoding="utf-8") == "keep-me"


def test_capture_rejects_symlinked_parent_directory(capture_module, monkeypatch, tmp_path):
	"""父目录为符号链接时不得把报告写到链接目标。"""
	_fake_system_temp(monkeypatch, capture_module, tmp_path)
	monkeypatch.chdir(tmp_path)
	real = tmp_path / "real-capture"
	real.mkdir()
	link = tmp_path / ".capture"
	link.symlink_to(real, target_is_directory=True)
	with pytest.raises(capture_module.OutputPathRejected):
		capture_module._validate_output_path(str(link / "request-identity.json"))
	assert list(real.iterdir()) == []


def test_capture_rejects_symlinked_parent_inside_allowed_root(
	capture_module, monkeypatch, tmp_path
):
	"""即使链接目标仍在 .capture 内，父目录是符号链接也必须拒绝。"""
	_fake_system_temp(monkeypatch, capture_module, tmp_path)
	monkeypatch.chdir(tmp_path)
	output_dir = tmp_path / ".capture"
	real = output_dir / "real"
	real.mkdir(parents=True)
	link = output_dir / "nested"
	link.symlink_to(real, target_is_directory=True)
	with pytest.raises(capture_module.OutputPathRejected):
		capture_module._validate_output_path(str(link / "request-identity.json"))
	assert list(real.iterdir()) == []


def test_capture_rejects_symlinked_temp_parent_inside_allowed_root(
	capture_module, monkeypatch, tmp_path
):
	"""系统临时目录内部的父目录符号链接同样必须拒绝。"""
	sys_temp = _fake_system_temp(monkeypatch, capture_module, tmp_path)
	monkeypatch.chdir(tmp_path)
	real = sys_temp / "real"
	real.mkdir()
	link = sys_temp / "nested"
	link.symlink_to(real, target_is_directory=True)
	with pytest.raises(capture_module.OutputPathRejected):
		capture_module._validate_output_path(str(link / "request-identity.json"))
	assert list(real.iterdir()) == []
