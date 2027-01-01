"""`rehearse-receipt` 门禁不得空转（P1-1）。

触发条件看回执 TOML/constraints，重建却用 pyproject 版本推导的 tag。二者
不一致时演练会重建旧版本、对新增回执视而不见，却给出绿灯。这里离线覆盖 tag 推导、
变更回执集合提取，以及 workflow 的接线方式。
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest
import yaml


ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github/workflows/rehearse-receipt.yml"


def _load_checker():
	spec = importlib.util.spec_from_file_location(
		"check_receipt_tags",
		ROOT / "scripts" / "check_receipt_tags.py",
	)
	assert spec is not None and spec.loader is not None
	module = importlib.util.module_from_spec(spec)
	sys.modules["check_receipt_tags"] = module
	spec.loader.exec_module(module)
	return module


def test_tag_from_version_only_accepts_release_versions():
	checker = _load_checker()
	assert checker.tag_from_version("4.3.0") == "v4.3.0"
	assert checker.tag_from_version("4.3.0rc1") == "v4.3.0rc1"
	for bad in ("4.3", "4.3.0.post1", " 4.3.0", ""):
		with pytest.raises(ValueError):
			checker.tag_from_version(bad)


def test_changed_receipt_tags_includes_constraints_and_deduplicates_same_tag():
	checker = _load_checker()
	tags = checker.changed_receipt_tags(
		[
			"release-receipts/v4.3.0.toml",
			"release-receipts/v4.3.0.constraints",
			"docs/release-receipts/v9.9.9.toml",
			"release-receipts/notes.txt",
			"",
		]
	)
	assert tags == ["v4.3.0"]
	assert checker.changed_receipt_tags(["release-receipts/v4.3.0.constraints"]) == ["v4.3.0"]


def _write_pyproject(tmp_path: Path, version: str) -> Path:
	path = tmp_path / "pyproject.toml"
	path.write_text(f'[project]\nname = "demo"\nversion = "{version}"\n', encoding="utf-8")
	return path


def test_deeply_nested_pyproject_toml_raises_value_error(tmp_path, monkeypatch):
	checker = _load_checker()
	path = _write_pyproject(tmp_path, "4.3.0")

	def raise_recursion(*args, **kwargs):
		raise RecursionError("maximum recursion depth exceeded")

	monkeypatch.setattr(checker.tomllib, "loads", raise_recursion)
	with pytest.raises(ValueError, match="invalid pyproject TOML"):
		checker.expected_tag_from_pyproject(path)


def test_consistent_receipt_and_version_passes(tmp_path):
	checker = _load_checker()
	expected = checker.expected_tag_from_pyproject(_write_pyproject(tmp_path, "4.3.0"))
	# 场景 A：新增回执 v4.3.0 且 pyproject 已 bump 到 4.3.0 —— 通过。
	assert checker.assert_tag_matches_receipts(["release-receipts/v4.3.0.toml"], expected) == "v4.3.0"
	assert checker.assert_tag_matches_receipts(["release-receipts/v4.3.0.constraints"], expected) == "v4.3.0"


def test_receipt_without_version_bump_fails(tmp_path):
	checker = _load_checker()
	# 场景 B：新增回执 v4.3.0，但 pyproject 仍是 4.2.7 —— 必须失败（这正是旧门禁漏掉的）。
	expected = checker.expected_tag_from_pyproject(_write_pyproject(tmp_path, "4.2.7"))
	with pytest.raises(SystemExit) as exc:
		checker.assert_tag_matches_receipts(["release-receipts/v4.3.0.toml"], expected)
	message = str(exc.value)
	assert "v4.3.0" in message and "v4.2.7" in message
	assert "bump" in message


def test_multiple_receipts_in_one_changeset_fail(tmp_path):
	checker = _load_checker()
	expected = checker.expected_tag_from_pyproject(_write_pyproject(tmp_path, "4.3.0"))
	with pytest.raises(SystemExit):
		checker.assert_tag_matches_receipts(
			["release-receipts/v4.3.0.constraints", "release-receipts/v4.2.7.toml"], expected
		)


def test_no_receipt_in_changeset_fails(tmp_path):
	checker = _load_checker()
	expected = checker.expected_tag_from_pyproject(_write_pyproject(tmp_path, "4.3.0"))
	with pytest.raises(SystemExit):
		checker.assert_tag_matches_receipts(["pyproject.toml"], expected)


def test_workflow_derives_tag_from_changed_receipts_not_pyproject_version():
	"""workflow 必须从变更回执推导 tag，并断言与 pyproject 版本一致。"""
	workflow = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
	assert workflow.get("permissions") == {"contents": "read"}
	trigger = workflow.get("on", workflow.get(True))
	assert trigger["pull_request"]["paths"] == [
		"release-receipts/*.toml",
		"release-receipts/*.constraints",
	]

	steps = [step for job in workflow["jobs"].values() for step in job.get("steps", [])]
	# 守卫脚本负责提取回执 tag 并比对 pyproject，输出到步骤 output。
	guard = next(step for step in steps if "scripts/check_receipt_tags.py" in str(step.get("run", "")))
	assert guard.get("id") == "receipt-tag"
	assert 'echo "tag=$tag" >> "$GITHUB_OUTPUT"' in guard["run"]
	assert "release-receipts/*.toml" not in guard["run"]  # 不再直接读 pyproject 选 tag
	# 重建用的 tag 来自守卫输出，经 env 注入，而不是再用 pyproject 直接推导。
	build = next(step for step in steps if "build_accepted_dist.sh" in str(step.get("run", "")))
	assert build["env"]["TAG"] == "${{ steps.receipt-tag.outputs.tag }}"
	assert 'bash scripts/build_accepted_dist.sh "$TAG"' in build["run"]
	# `run:` 里不展开 `${{ }}`：取值一律经 env 传入（与仓库全局约束一致）。
	for step in steps:
		assert "${{" not in str(step.get("run", ""))
