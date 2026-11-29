"""Issue #3262：采集行的标签 / 福利列表遇到超大整数不能让 run 永久 stopped。"""

from pathlib import Path
from typing import Any

from boss_agent_cli.cache.store import CacheStore
from boss_agent_cli.crawler.service import CrawlService, CrawlSettings, _normalize_job


class _FakeBudget:
	def bind_check(self, check: Any) -> None:
		pass

	def wait(self, kind: Any, on_wait: Any = None) -> None:
		pass


class _FakeTransport:
	def __init__(self, payload: dict[str, Any]) -> None:
		self.payload = payload

	def bind_attempts(self, cb: Any, cooldown: Any = None) -> None:
		pass

	def open(self) -> list[Any]:
		return []

	def fetch_page(self, q: str, c: str, p: int) -> dict[str, Any]:
		return self.payload

	def fetch_detail(self, sid: str) -> dict[str, Any]:
		return {}

	def close(self, *, quit_browser: bool = True) -> None:
		pass


def test_big_int_label_is_dropped_and_valid_labels_are_kept() -> None:
	raw = {
		"encryptJobId": "j1",
		"securityId": "s1",
		"jobName": "A",
		"jobLabels": ["Python", 10**5000, 101],
		"welfareList": [10**5000, "双休"],
	}

	_, row = _normalize_job(raw, "q", 1, 1)

	assert row["labels"] == "Python、101"
	assert row["benefits"] == "双休"


def test_all_unusable_labels_become_empty_text() -> None:
	raw = {"encryptJobId": "j1", "jobName": "A", "jobLabels": [10**5000]}

	_, row = _normalize_job(raw, "q", 1, 1)

	assert row["labels"] == ""


def test_run_with_big_int_label_completes(tmp_path: Path) -> None:
	payload = {
		"code": 0,
		"zpData": {
			"hasMore": False,
			"jobList": [
				{
					"encryptJobId": "j1",
					"securityId": "s1",
					"jobName": "A",
					"jobLabels": [10**5000, "Python"],
				}
			],
		},
	}
	data_dir = tmp_path / "data"
	settings = CrawlSettings(
		query="q",
		city_code="100010600",
		pages=1,
		with_detail=False,
		profile_path=tmp_path / "profile",
		chrome_path=None,
		cdp_port=9222,
		hook_profile="none",
	)

	with CacheStore(data_dir / "cache" / "boss_agent.db") as cache:
		service = CrawlService(
			cache,
			data_dir=data_dir,
			transport_factory=lambda s: _FakeTransport(payload),
			budget_factory=lambda c: _FakeBudget(),
		)
		run_id = service.create(settings)
		outcome = service.resume(run_id)

	assert outcome.status == "completed"
	assert outcome.jobs_seen == 1
