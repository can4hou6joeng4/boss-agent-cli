"""``is_request_stop`` 成员矩阵与风控码停止判定的行为级回归（Issue #3620）。

crawler 五重约束（timeout / retry / 预算 / checkpoint / stop）的中央停止判定
``is_request_stop`` 此前没有任何测试直接命中：

- 成员矩阵：5 个 code 各返回 True；``RequestBudgetExceeded`` 返回 True；带
  ``request_control_stop=True`` 的任意异常返回 True；普通异常 / 非停止码返回 False。
- 行为级：让 transport 抛一个 ``code`` 为风控码的异常，断言 ``_with_retry`` 原样
  上抛（立即停止）、重试预算未被消耗；run 落成 ``stopped`` 而非 ``completed``。
- 集合漂移守卫：``RISK_ERROR_BY_CODE`` 的码与 ``is_request_stop`` 的字符串集合一致，
  防止新增风控异常类时漏登记（Issue #419 的扩展点）。
"""

import socket
from pathlib import Path

import pytest

from boss_agent_cli.api.client import RISK_ERROR_BY_CODE
from boss_agent_cli.api.request_budget import RequestBudgetExceeded, is_request_stop
from boss_agent_cli.cache.store import CacheStore
from boss_agent_cli.crawler.controls import CrawlLimitExceeded, CrawlStopRequested
from boss_agent_cli.crawler.service import CrawlBudget, CrawlService, CrawlSettings


def _free_port() -> int:
	with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as connection:
		connection.bind(("127.0.0.1", 0))
		return int(connection.getsockname()[1])


class _CodedError(RuntimeError):
	"""带 ``code`` 属性的通用异常，用来模拟 transport 透传的风控码信号。"""

	def __init__(self, code: str, message: str = "failed") -> None:
		self.code = code
		super().__init__(message)


# ── is_request_stop 成员矩阵 ────────────────────────────────────────────


@pytest.mark.parametrize(
	"code",
	["WORKFLOW_STOPPED", "WORKFLOW_TIMEOUT", "ACCOUNT_RISK", "ENVIRONMENT_RISK", "ENVIRONMENT_RISK_LOCKED"],
)
def test_is_request_stop_accepts_every_stop_code(code: str) -> None:
	"""5 个停止码各返回 True（成员集合逐字锁定）。"""
	assert is_request_stop(_CodedError(code)) is True


def test_is_request_stop_accepts_request_budget_exceeded() -> None:
	assert is_request_stop(RequestBudgetExceeded("预算已用完")) is True


def test_is_request_stop_accepts_request_control_stop_attribute() -> None:
	"""带 ``request_control_stop=True`` 的任意异常都算停止信号（来源 2）。"""

	class _ControlStop(RuntimeError):
		request_control_stop = True

	assert is_request_stop(_ControlStop("已按 stop 请求停止")) is True


@pytest.mark.parametrize("error", [CrawlStopRequested("stop"), CrawlLimitExceeded("超预算")])
def test_is_request_stop_accepts_crawl_control_errors(error: RuntimeError) -> None:
	"""``CrawlStopRequested`` / ``CrawlLimitExceeded`` 均置 ``request_control_stop``。"""
	assert is_request_stop(error) is True


@pytest.mark.parametrize(
	"error",
	[
		RuntimeError("listener timeout"),
		TypeError("bad payload"),
	],
)
def test_is_request_stop_rejects_plain_errors_without_stop_code(error: Exception) -> None:
	"""无 ``code`` / 无 ``request_control_stop`` 的普通异常不是停止信号。"""
	assert is_request_stop(error) is False


@pytest.mark.parametrize(
	"code",
	["NETWORK_ERROR", "RATE_LIMITED", "INTERNAL_ERROR", "UNKNOWN", "AUTH_EXPIRED"],
)
def test_is_request_stop_rejects_non_stop_codes(code: str) -> None:
	"""非停止码不得误判成停止（否则风控/网络失败会被当成用户停止）。"""
	error = RuntimeError("failed")
	error.code = code
	assert is_request_stop(error) is False


def test_risk_error_by_code_matches_is_request_stop_stop_codes() -> None:
	"""``RISK_ERROR_BY_CODE`` 的码必须是 ``is_request_stop`` 停止集合的子集。

	新增风控异常类（Issue #419 扩展点）只登记进 ``RISK_ERROR_BY_CODE`` 而漏掉
	``is_request_stop`` 的字符串集合时，crawler 会把它当可重试错误无界重试——本守卫
	拦截这类静默漂移。
	"""
	from boss_agent_cli.crawler import service as service_module

	is_stop = service_module.is_request_stop
	for code in RISK_ERROR_BY_CODE:
		assert is_stop(_CodedError(code)) is True, f"{code} 漏登记 is_request_stop"


# ── 行为级：风控码异常穿过 _with_retry 立即停止、不消耗重试预算 ──────────


class _NoDelayBudget(CrawlBudget):
	def wait(self, kind: str) -> None:
		self._cache.put_crawl_budget(f"test:{kind}", 1.0)


class _RiskSignalTransport:
	"""第一次取页就抛给定异常，记录取页次数以验证重试预算是否被消耗。"""

	def __init__(self, error: Exception) -> None:
		self.error = error
		self.page_calls: list[int] = []
		self.closed = False

	def open(self) -> list:
		return []

	def fetch_page(self, query: str, city_code: str, page_no: int) -> dict:
		self.page_calls.append(page_no)
		raise self.error

	def fetch_detail(self, security_id: str) -> dict:
		raise self.error

	def close(self, quit_browser: bool = True) -> None:
		self.closed = True


def _settings(tmp_path: Path, *, max_retries: int) -> CrawlSettings:
	return CrawlSettings(
		query="AI",
		city_code="101210100",
		pages=1,
		with_detail=False,
		profile_path=tmp_path / "profile",
		chrome_path=None,
		cdp_port=_free_port(),
		hook_profile="none",
		max_requests=20,
		max_details=50,
		max_seconds=600,
		max_retries=max_retries,
		operating_mode="research",
	)


def _service(tmp_path: Path, transport):
	cache = CacheStore(tmp_path / "cache.db")
	return cache, CrawlService(
		cache,
		data_dir=tmp_path,
		transport_factory=lambda settings: transport,
		budget_factory=lambda store: _NoDelayBudget(store),
	)


@pytest.mark.parametrize("code", ["ACCOUNT_RISK", "ENVIRONMENT_RISK", "ENVIRONMENT_RISK_LOCKED"])
def test_risk_code_exception_propagates_without_retry(tmp_path, code: str) -> None:
	"""风控码异常穿过 ``_with_retry`` 通用分支时原样上抛，不消耗重试预算。"""
	error = _CodedError(code, "风控信号")
	calls = 0

	def _fail() -> dict:
		nonlocal calls
		calls += 1
		raise error

	# 直接命中 _with_retry：max_retries=3，若未识别为停止会被重试 4 次。
	with pytest.raises(RuntimeError) as exc_info:
		CrawlService._with_retry(_fail, max_retries=3)

	assert exc_info.value is error
	assert calls == 1


@pytest.mark.parametrize(
	"code",
	["ACCOUNT_RISK", "ENVIRONMENT_RISK", "ENVIRONMENT_RISK_LOCKED"],
)
def test_risk_code_exception_becomes_stopped_run_not_completed(tmp_path, code: str) -> None:
	"""风控码异常让 run 落成 ``stopped`` 终态，而非 ``completed`` 或可重试 stopped。"""
	error = RuntimeError("平台风控命中")
	error.code = code
	transport = _RiskSignalTransport(error)
	cache, service = _service(tmp_path, transport)

	outcome = service.create_and_run(_settings(tmp_path, max_retries=3))

	assert outcome.status == "stopped"
	assert outcome.status != "completed"
	assert cache.get_crawl_run(outcome.run_id)["status"] == "stopped"
	# max_retries=3 若被计入，取页会执行 4 次；识别为停止信号后只应取一次。
	assert transport.page_calls == [1]
	assert transport.closed is True
