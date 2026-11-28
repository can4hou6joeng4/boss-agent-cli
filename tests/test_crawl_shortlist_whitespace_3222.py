"""crawl shortlist 导入的稳定职位 ID 归一（Issue #3222）。

``_stable_job_id`` 的字符串分支只判空白、不回写 strip 后的值，而 ``shortlist
add`` 接受带首尾空白的 argv。候选池里已有 ``" j1 "`` 时，爬取结果里的
``"j1"`` 不会被认成同一职位：``existing_count`` 失真、候选池出现重复行。
"""

import json
from pathlib import Path

import pytest
from click.testing import CliRunner

from boss_agent_cli.cache.store import CacheStore
from boss_agent_cli.crawler.service import _stable_job_id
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


def _shortlist(data_dir: Path) -> list[tuple[str, str]]:
	with CacheStore(data_dir / "cache" / "boss_agent.db") as cache:
		return [(row["security_id"], row["job_id"]) for row in cache.list_shortlist()]


@pytest.mark.parametrize(
	("value", "expected"),
	[
		(" j1 ", "j1"),
		("j1", "j1"),
		("  ", ""),
		("", ""),
		(123, "123"),
		(0, ""),
		(True, ""),
		({"a": 1}, ""),
	],
)
def test_stable_job_id_string_branch_is_stripped(value: object, expected: str) -> None:
	assert _stable_job_id(value) == expected


def test_import_dedupes_against_padded_existing_job_id(tmp_path: Path) -> None:
	"""候选池已有带空白的 " j1 "，爬取结果里的 "j1" 必须按已存在处理。"""
	_seed(tmp_path, [{"security_id": "s1", "job_id": "j1", "title": "职位A"}])
	add = CliRunner().invoke(
		cli, ["--json", "--data-dir", str(tmp_path), "shortlist", "add", " s1 ", " j1 "]
	)
	assert add.exit_code == 0, add.output

	payload = _import(tmp_path)

	assert payload["selected_count"] == 1
	assert payload["imported_count"] == 0
	assert payload["existing_count"] == 1
	assert payload["skipped_count"] == 0
	assert _shortlist(tmp_path) == [(" s1 ", " j1 ")]


def test_import_of_padded_crawl_job_dedupes_against_plain_existing(tmp_path: Path) -> None:
	"""反向：爬取数据带空白、候选池是普通形态时同样按同一职位处理。"""
	_seed(tmp_path, [{"security_id": "s1", "job_id": " j1 ", "title": "职位A"}])
	add = CliRunner().invoke(
		cli, ["--json", "--data-dir", str(tmp_path), "shortlist", "add", "s1", "j1"]
	)
	assert add.exit_code == 0, add.output

	payload = _import(tmp_path)

	assert payload["imported_count"] == 0
	assert payload["existing_count"] == 1
	assert _shortlist(tmp_path) == [("s1", "j1")]
