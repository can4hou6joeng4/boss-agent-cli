"""Issue #3368：共享 budget key 的合法排队预留不能被当成漂移清空。"""

from __future__ import annotations

from boss_agent_cli.cache.store import CacheStore


def _open_cache(tmp_path):
	return CacheStore(tmp_path / "cache" / "boss_agent.db")


def test_reserve_crawl_budget_honors_deep_reservation_queue(tmp_path):
	"""连续 12 个预留（interval=10）必须依次排队，而不是第 10 个被清零。"""
	with _open_cache(tmp_path) as cache:
		now = 1_000_000.0
		waits = [cache.reserve_crawl_budget("zhipin:all", now=now, interval=10.0) for _ in range(12)]
		assert waits == [float(index * 10) for index in range(12)]
		assert cache.get_crawl_budget("zhipin:all") == now + 110.0


def test_reserve_crawl_budget_still_resets_absurd_future_value(tmp_path):
	"""远超最大排队窗口的有限远未来值仍按漂移自愈（Issue #1422）。"""
	with _open_cache(tmp_path) as cache:
		cache._conn.execute(
			"INSERT OR REPLACE INTO crawl_budget (budget_key, last_request_at) VALUES (?, ?)",
			("zhipin:all", 1_000_000.0 + 86400.0),
		)
		cache._conn.commit()
		assert cache.reserve_crawl_budget("zhipin:all", now=1_000_000.0, interval=10.0) == 0.0
		assert cache.get_crawl_budget("zhipin:all") == 1_000_000.0
