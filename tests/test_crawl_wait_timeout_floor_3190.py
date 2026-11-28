"""crawl 请求预算必须容得下自身的刻意节流（Issue #3190）。

``CrawlBudget.wait()`` 对列表请求按 5–10 秒节流，但 ``CrawlService`` 构造
``RequestBudget`` 时没有传 ``pacing_limit``，用户配置的合法
``request_wait_timeout``（≤10）不会按 #2461 的口径抬到「节流上限 + 15s」，
第 2 页起的等待会撞上超时，每次 resume 只能推进约一页。
"""

from __future__ import annotations

import json
from pathlib import Path

from boss_agent_cli.cache.store import CacheStore
from boss_agent_cli.crawler.service import CrawlService


def _no_transport(settings: object) -> object:
	raise AssertionError("构造 CrawlService 不应创建 transport")


def _service(data_dir: Path) -> CrawlService:
	return CrawlService(
		CacheStore(data_dir / "cache" / "boss_agent.db"),
		data_dir=data_dir,
		transport_factory=_no_transport,
	)


def test_crawl_budget_wait_timeout_covers_list_pacing(tmp_path: Path) -> None:
	(tmp_path / "config.json").write_text(
		json.dumps({"request_wait_timeout": 8}), encoding="utf-8"
	)

	service = _service(tmp_path)

	# 列表节流上限 10 秒 + 15 秒余量；8 秒的显式配置在运行时自愈（Issue #2461）。
	# 默认 request_delay 上限（60 秒）也参与下限，因此只断言覆盖节流所需的最小值。
	assert service._request_budget.wait_timeout >= 25.0
	assert service._request_budget.wait_timeout != 8.0


def test_crawl_budget_keeps_larger_explicit_wait_timeout(tmp_path: Path) -> None:
	(tmp_path / "config.json").write_text(
		json.dumps({"request_wait_timeout": 120}), encoding="utf-8"
	)

	service = _service(tmp_path)

	assert service._request_budget.wait_timeout == 120.0
