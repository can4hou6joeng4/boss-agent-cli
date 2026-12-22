"""同一职位的 greet 与 apply 落到同一平台写端点时的重复写收口。

平台层 greet 与 apply 都 POST ``friend/add.json``（建会话即打招呼；apply 的
请求体是 greet 去掉 greeting 的子集，不含简历/附件），二者对同一职位是同一次
平台写。历史上去重按动作各自记账，导致「greet 后 apply」各发一条重复写。这里
验证预约在**同一写事务内**按「同账号 + 同职位（即同物理写端点）」跨动作阻断，
且不影响不同职位的合法投递。全部离线：平台 mock，缓存使用真实 SQLite。
"""

import json
import threading
from contextlib import contextmanager
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from click.testing import CliRunner

from boss_agent_cli.api import endpoints
from boss_agent_cli.api.client import BossClient
from boss_agent_cli.cache.store import CacheStore
from boss_agent_cli.main import cli
from boss_agent_cli.output import Logger
from boss_agent_cli.wizard.actions import ActionContext, DEFAULT_ACTIONS
from boss_agent_cli.wizard.runner import WorkflowActionError


def _db(tmp_path) -> Any:
	return tmp_path / "cache" / "boss_agent.db"


class _CapturingPlatform:
	"""真实 BossClient + 拦截唯一网络边界，记录每次写请求的 URL 与请求体。"""

	def __init__(self) -> None:
		self.writes: list[dict[str, Any]] = []
		client = BossClient(MagicMock())
		client._browser_request = lambda method, url, **kw: (
			self.writes.append({"method": method, "url": url, **kw}) or {"code": 0, "zpData": {}}
		)
		self._client = client
		self.is_success = MagicMock(return_value=True)
		self.parse_error = MagicMock(return_value=("", ""))
		self.name = "zhipin"
		self.__enter__ = lambda s: s
		self.__exit__ = lambda s, *a: None

	def greet(self, security_id: str, job_id: str, message: str = "") -> dict[str, Any]:
		return self._client.greet(security_id, job_id, message)

	def apply(self, security_id: str, job_id: str, lid: str = "") -> dict[str, Any]:
		return self._client.apply(security_id, job_id, lid)


@contextmanager
def _patched(module: str, platform: Any):
	with (
		patch(f"boss_agent_cli.commands.{module}.AuthManager"),
		patch(f"boss_agent_cli.commands.{module}.get_platform_instance") as factory,
	):
		factory.return_value.__enter__ = lambda self: platform
		factory.return_value.__exit__ = lambda self, *args: None
		yield


def _invoke(module: str, platform: Any, tmp_path, args: list[str]):
	with _patched(module, platform):
		return CliRunner().invoke(cli, ["--data-dir", str(tmp_path), "--json", *args])


# ── CacheStore 跨动作预约语义 ──────────────────────────────────────


def test_claim_sent_in_one_action_blocks_the_other(tmp_path):
	with CacheStore(_db(tmp_path)) as cache:
		assert cache.claim_candidate_action("sec", "job", "greet") is None
		cache.record_greet("sec", "job")
		cache.mark_candidate_action_sent("sec", "job", "greet")
		# greet 已确认成功：同职位的 apply 是同一物理写，按已处理拦截。
		assert cache.claim_candidate_action("sec-other", "job", "apply") == "sent"
		# 不得留下从未发送的 phantom 预约。
		rows = cache._conn.execute(
			"SELECT action FROM candidate_action_claims WHERE job_id = 'job' ORDER BY action"
		).fetchall()
		assert [row[0] for row in rows] == ["greet"]


def test_claim_pending_in_one_action_blocks_the_other_without_phantom(tmp_path):
	with CacheStore(_db(tmp_path)) as cache:
		assert cache.claim_candidate_action("sec", "job", "greet") is None
		# 同职位 greet 仍在 pending：apply 本次结果未知，禁止发送。
		assert cache.claim_candidate_action("sec-other", "job", "apply") == "pending"
		rows = cache._conn.execute(
			"SELECT action FROM candidate_action_claims WHERE job_id = 'job' ORDER BY action"
		).fetchall()
		assert [row[0] for row in rows] == ["greet"]


def test_claim_apply_sent_blocks_later_greet(tmp_path):
	with CacheStore(_db(tmp_path)) as cache:
		assert cache.claim_candidate_action("sec", "job", "apply") is None
		cache.record_apply("sec", "job")
		cache.mark_candidate_action_sent("sec", "job", "apply")
		assert cache.claim_candidate_action("sec", "job", "greet") == "sent"


def test_claim_different_jobs_do_not_block_each_other(tmp_path):
	with CacheStore(_db(tmp_path)) as cache:
		assert cache.claim_candidate_action("sec", "job-1", "greet") is None
		cache.mark_candidate_action_sent("sec", "job-1", "greet")
		# 不同职位是不同的物理写：合法投递不能被误拦。
		assert cache.claim_candidate_action("sec", "job-2", "apply") is None


def test_claim_cross_action_concurrent_only_one_wins(tmp_path):
	"""两个进程同时用 greet / apply 抢同一职位：只有一个能发，另一个按未知拦截。"""
	db = _db(tmp_path)
	CacheStore(db).close()
	barrier = threading.Barrier(2)
	results: list[str | None] = []
	errors: list[BaseException] = []

	def worker(action: str) -> None:
		store = CacheStore(db)
		try:
			barrier.wait(timeout=10)
			results.append(store.claim_candidate_action("sec", "job", action))
		except BaseException as exc:
			errors.append(exc)
		finally:
			store.close()

	threads = [threading.Thread(target=worker, args=(action,)) for action in ("greet", "apply")]
	for thread in threads:
		thread.start()
	for thread in threads:
		thread.join(timeout=10)

	assert errors == []
	assert sorted(results, key=lambda value: value or "") == [None, "pending"]
	with CacheStore(db) as cache:
		count = cache._conn.execute("SELECT COUNT(*) FROM candidate_action_claims WHERE job_id = 'job'").fetchone()
		assert int(count[0]) == 1


# ── CLI：同职位 greet 后再 apply 只产生一条平台写 ───────────────────


def test_cli_greet_then_apply_single_platform_write(tmp_path):
	platform = _CapturingPlatform()

	first = _invoke("greet", platform, tmp_path, ["greet", "sec", "job"])
	assert first.exit_code == 0, first.output
	assert len(platform.writes) == 1
	assert platform.writes[0]["url"] == endpoints.GREET_URL

	second = _invoke("apply", platform, tmp_path, ["apply", "sec", "job"])
	assert second.exit_code == 1, second.output
	assert json.loads(second.stdout)["error"]["code"] == "ALREADY_APPLIED"
	# 平台没有被再打一次。
	assert len(platform.writes) == 1

	with CacheStore(_db(tmp_path)) as cache:
		assert cache.is_greeted("sec", job_id="job") is True
		assert cache.is_applied("sec", "job") is False


def test_cli_apply_then_greet_single_platform_write(tmp_path):
	platform = _CapturingPlatform()

	first = _invoke("apply", platform, tmp_path, ["apply", "sec", "job"])
	assert first.exit_code == 0, first.output
	assert len(platform.writes) == 1
	assert platform.writes[0]["url"] == endpoints.GREET_URL

	second = _invoke("greet", platform, tmp_path, ["greet", "sec", "job"])
	assert second.exit_code == 1, second.output
	assert json.loads(second.stdout)["error"]["code"] == "ALREADY_GREETED"
	assert len(platform.writes) == 1


def test_cli_different_job_apply_still_succeeds_after_greet(tmp_path):
	platform = _CapturingPlatform()

	first = _invoke("greet", platform, tmp_path, ["greet", "sec", "job-1"])
	assert first.exit_code == 0, first.output
	second = _invoke("apply", platform, tmp_path, ["apply", "sec", "job-2"])
	assert second.exit_code == 0, second.output
	assert len(platform.writes) == 2


# ── wizard：candidate_greet 后 candidate_apply 被跨动作阻断 ─────────


class _FakeCandidatePlatform:
	def __init__(self) -> None:
		self.calls: list[tuple[str, ...]] = []

	def __enter__(self):
		return self

	def __exit__(self, *args):
		return None

	def is_success(self, response: Any) -> bool:
		return True

	def unwrap_data(self, response: Any) -> dict[str, Any]:
		return response.get("zpData", {})

	def parse_error(self, response: Any) -> tuple[str, str]:
		return "UNKNOWN", "boom"

	def greet(self, security_id: str, job_id: str, message: str = "") -> dict[str, Any]:
		self.calls.append(("greet", security_id, job_id, message))
		return {"code": 0, "zpData": {}}

	def apply(self, security_id: str, job_id: str, lid: str = "") -> dict[str, Any]:
		self.calls.append(("apply", security_id, job_id, lid))
		return {"code": 0, "zpData": {}}


def _action_context(tmp_path, platform) -> ActionContext:
	return ActionContext(
		data_dir=tmp_path,
		platform="zhipin",
		role="candidate",
		logger=Logger(),
		candidate_factory=lambda *args: platform,
	)


def test_wizard_greet_then_apply_blocked(tmp_path):
	platform = _FakeCandidatePlatform()
	context = _action_context(tmp_path, platform)

	DEFAULT_ACTIONS["candidate_greet"](context, {"security_id": "sec", "job_id": "job", "message": "你好"}, {})
	with pytest.raises(WorkflowActionError) as excinfo:
		DEFAULT_ACTIONS["candidate_apply"](context, {"security_id": "sec", "job_id": "job"}, {})

	assert excinfo.value.code == "ALREADY_APPLIED"
	assert platform.calls == [("greet", "sec", "job", "你好")]
