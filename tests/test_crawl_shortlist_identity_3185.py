"""采集导入的标识字段只接受稳定文本（Issue #3185）。

`security_id` / `job_id` 之前经 ``safe_text()`` 强制 ``str()``，``True``、dict、
``inf`` 等类型漂移值会变成 ``"True"`` / ``"{'a': 1}"`` 这类伪主键：不同职位
互相去重，重复行被静默计入 ``existing_count``，伪 ID 落进候选池后也无法用于
后续请求。标识字段与 ``_normalize_job`` / ``_detail_id`` 同口径：字符串（
``job_id`` 额外接受非零整数）之外按缺失处理。
"""

import json
from pathlib import Path

import pytest
from click.testing import CliRunner

from boss_agent_cli.cache.store import CacheStore
from boss_agent_cli.main import cli


def _seed(data_dir: Path, payloads: list[dict]) -> None:
	with CacheStore(data_dir / "cache" / "boss_agent.db") as cache:
		cache.create_crawl_run("run_demo", {"query": "示例"}, str(data_dir / "out"))
		for index, payload in enumerate(payloads):
			cache.put_crawl_job("run_demo", f"job_key_{index}", 1, payload, detail_done=False)


def _import(data_dir: Path) -> dict:
	result = CliRunner().invoke(
		cli, ["--json", "--data-dir", str(data_dir), "crawl", "shortlist", "run_demo", "--all"]
	)
	assert result.exit_code == 0, result.output
	return json.loads(result.stdout)["data"]


def _shortlist(data_dir: Path) -> list[tuple[str, str, str]]:
	with CacheStore(data_dir / "cache" / "boss_agent.db") as cache:
		return [(row["security_id"], row["job_id"], row["title"]) for row in cache.list_shortlist()]


@pytest.mark.parametrize("literal", [True, False, {"a": 1}, ["x"], 1.5])
def test_crawl_import_skips_type_drift_job_id(tmp_path: Path, literal: object) -> None:
	_seed(tmp_path, [
		{"security_id": "sec_bad", "job_id": literal, "title": "类型漂移"},
		{"security_id": "sec_demo", "job_id": "job_demo", "title": "有效示例"},
	])

	payload = _import(tmp_path)

	assert payload["selected_count"] == 2
	assert payload["imported_count"] == 1
	assert payload["skipped_count"] == 1
	assert payload["existing_count"] == 0
	assert _shortlist(tmp_path) == [("sec_demo", "job_demo", "有效示例")]


def test_crawl_import_does_not_dedupe_distinct_boolean_job_ids(tmp_path: Path) -> None:
	"""两个不同职位同为 ``job_id=True``：都必须按缺失跳过，不能互相去重。"""
	_seed(tmp_path, [
		{"security_id": "sec_a", "job_id": True, "title": "职位A"},
		{"security_id": "sec_b", "job_id": True, "title": "职位B"},
	])

	payload = _import(tmp_path)

	assert payload["imported_count"] == 0
	assert payload["existing_count"] == 0
	assert payload["skipped_count"] == 2
	assert _shortlist(tmp_path) == []


def test_crawl_import_skips_non_string_security_id(tmp_path: Path) -> None:
	_seed(tmp_path, [{"security_id": True, "job_id": "job_demo", "title": "布尔访问标识"}])

	payload = _import(tmp_path)

	assert payload["imported_count"] == 0
	assert payload["skipped_count"] == 1
	assert _shortlist(tmp_path) == []


def test_crawl_import_accepts_nonzero_int_job_id(tmp_path: Path) -> None:
	"""整数 ``job_id`` 与 ``_normalize_job`` 同口径：非零整数转文本，0 按缺失。"""
	_seed(tmp_path, [
		{"security_id": "sec_int", "job_id": 123, "title": "整数标识"},
		{"security_id": "sec_zero", "job_id": 0, "title": "零标识"},
	])

	payload = _import(tmp_path)

	assert payload["imported_count"] == 1
	assert payload["skipped_count"] == 1
	assert _shortlist(tmp_path) == [("sec_int", "123", "整数标识")]
