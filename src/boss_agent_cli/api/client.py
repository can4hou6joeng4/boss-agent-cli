import atexit
from typing import Any

from boss_agent_cli.api import endpoints
from boss_agent_cli.api._base_client import RequestTextEncodingError, _BaseHttpClient, parameter_status_code
from boss_agent_cli.api.httpx_helpers import make_client_registry
from boss_agent_cli.api.zhipin_errors import classify_code_37, is_platform_success_code, normalize_risk_code
from boss_agent_cli.services.pagination import clamp_trusted

# atexit safeguard: close any BossClient instances not explicitly closed
_OPEN_CLIENTS, _close_open_clients = make_client_registry()


atexit.register(_close_open_clients)


def _job_card_empty_success(response: Any) -> bool:
	"""成功响应的 ``zpData.jobCard`` 是否缺失 / 为空。

	只对成功码判断：401、业务错误与风控码交给上层分类，不能拿错误响应去触发
	浏览器回退，否则会掩盖认证 / 风控结论。httpx 卡片接口会返回 200 但
	``zpData`` 为空，此时浏览器通道仍可能拿到完整卡片（Issue #2548）。
	"""
	if not isinstance(response, dict) or not is_platform_success_code(response.get("code")):
		return False
	data = response.get("zpData")
	return not (isinstance(data, dict) and bool(data.get("jobCard")))


def _trusted_page(value: Any, *, default: int) -> int:
	"""页码 / 单页数量进入表单前的可信值（``[1, MAX_TRUSTED_PAGE]``）。

	数字字符串先转回整数：``raw_params`` 来自 URL / 向导 JSON，形如 ``"3"``
	的合法页码不能被 ``clamp_trusted`` 当成类型漂移压成 1。非数字字符串、
	布尔与容器按 ``clamp_trusted`` 的口径回落到 1；超长数字串的 ``int()``
	会抛 ``ValueError``，同样回落。
	"""
	if isinstance(value, str):
		try:
			value = int(value)
		except ValueError:
			value = None
	return clamp_trusted(default if value is None else value)


class AuthError(Exception):
	pass


class PlatformRateLimitError(Exception):
	"""平台限流拒绝了本次请求，不能据此判断登录态失效（Issue #2237）。

	与 ``PlatformRiskError`` 不同：限流不是风控，不触发风险锁、不停止流程；调用方
	应等待限流窗口后重试，而不是清空登录态或重新扫码。``code`` 对应错误码登记表
	里的 ``RATE_LIMITED``。
	"""

	code = "RATE_LIMITED"


class PlatformRiskError(Exception):
	"""平台风控类异常的共同基类：命中即终止，不重试、不换通道、不继续下一项。

	执行器（福利筛选线程池、batch-greet、wizard runner）统一按本基类捕获，
	新增一个风控码只需在此登记子类，不必逐个执行器加分支（Issue #419）。
	``code`` 是信封里的稳定错误码，与 ``SCHEMA_DATA["error_codes"]`` 一一对应。
	"""

	code: str = "ACCOUNT_RISK"

	def __init__(self, message: str = "", is_cdp: bool = False, *, details: dict[str, Any] | None = None):
		self.is_cdp = is_cdp
		# 容器漂移防御：非对象 details 会让信封构造 dict(details) 失败，风控码被
		# 兜成 INTERNAL_ERROR。只接受 dict，其余按空证据处理（Issue #2312）。
		self.details = details if isinstance(details, dict) else {}
		super().__init__(message)

	@staticmethod
	def from_lock(lock: Any) -> "PlatformRiskError":
		"""本地阻断保留原始账号/环境风险；旧环境锁继续使用历史错误码。"""
		from boss_agent_cli.api.cdp_risk_lock import UNLOCK_OPERATOR_ACTIONS

		reason = getattr(lock, "reason", "ENVIRONMENT_RISK")
		platform_code = getattr(lock, "platform_code", 37)
		cause = (
			"身份资料流程"
			if platform_code == 38
			else "IP/访问环境限制"
			if platform_code == 31
			else "账号访问限制"
			if platform_code == 32
			else "账号风险"
			if reason == "ACCOUNT_RISK"
			else "访问环境风险"
		)
		if platform_code is not None:
			cause += f" (code {platform_code})"
		if getattr(lock, "corrupt", False):
			cause = "本地风控锁文件无法解析"
		steps = "；".join(UNLOCK_OPERATOR_ACTIONS)
		error_cls = AccountRiskError if reason == "ACCOUNT_RISK" else EnvironmentRiskLockedError
		return error_cls(
			f"BOSS 直聘此前命中{cause}，本地风控锁尚未显式解除，本次请求未发送。{steps}。",
			is_cdp=bool(getattr(lock, "cdp_url", None)),
			details={
				# 本地锁在任何通道发请求之前拦截：写动作的预约可以安全释放
				# （`was_provably_unsent` 的唯一真源是这条显式证据，Issue #2296）。
				"request_sent": False,
				"risk_lock": {
					"locked": True,
					"reason": reason,
					"platform_code": platform_code,
					"explicit_resume_required": True,
					"corrupt": bool(getattr(lock, "corrupt", False)),
				}
			},
		)


class AccountRiskError(PlatformRiskError):
	"""BOSS 直聘账号侧需人工处理的拦截（code 32/35/36、安全页或身份资料流程）。"""

	code = "ACCOUNT_RISK"


class EnvironmentRiskError(PlatformRiskError):
	"""BOSS 直聘访问环境/IP 风控（code 31/37），不等同于登录过期。"""

	code = "ENVIRONMENT_RISK"


class EnvironmentRiskLockedError(EnvironmentRiskError):
	"""环境风险锁尚未由用户显式解除：任何传输通道均在本地拒绝发送。

	继承 ``EnvironmentRiskError``，所有按风控终止的执行器无需改动即可停下。
	"""

	code = "ENVIRONMENT_RISK_LOCKED"


#: 风控错误码 → 异常类。平台 adapter 的 ``parse_error`` 走响应字典路径时返回的是码，
#: 执行器用这张表把码升格为异常，与浏览器通道抛出的异常形态走同一条终止分支。
RISK_ERROR_BY_CODE: dict[str, type[PlatformRiskError]] = {
	AccountRiskError.code: AccountRiskError,
	EnvironmentRiskError.code: EnvironmentRiskError,
	EnvironmentRiskLockedError.code: EnvironmentRiskLockedError,
}


class BossClient(_BaseHttpClient):
	"""Hybrid API client: browser channel for high-risk ops, httpx for low-risk ops."""

	_BASE_URL = endpoints.BASE_URL
	_DEFAULT_HEADERS = endpoints.DEFAULT_HEADERS
	_REFERER_MAP = endpoints.REFERER_MAP
	_AUTH_ERROR_CLS = AuthError
	_CODE_STOKEN_EXPIRED = endpoints.CODE_STOKEN_EXPIRED
	_CODE_RATE_LIMITED = endpoints.CODE_RATE_LIMITED

	def _register(self) -> None:
		_OPEN_CLIENTS.add(self)

	def _unregister(self) -> None:
		_OPEN_CLIENTS.discard(self)

	def _should_refresh_token_response(self, data: dict[str, Any]) -> bool:
		# 业务码在响应里可能是字符串 "37"（其余消费点 is_platform_success_code /
		# normalize_risk_code 都按同一口径兼容）。只比较整数会漏刷新，让 token
		# 过期按普通响应返回（Issue #2218）。
		return (
			normalize_risk_code(data.get("code")) == endpoints.CODE_STOKEN_EXPIRED
			and classify_code_37(data) == "token_expired"
		)

	# ── Browser request (high-risk ops) ──────────────────────────────

	def _browser_request(
		self,
		method: str,
		url: str,
		*,
		params: dict[str, Any] | None = None,
		data: dict[str, Any] | None = None,
		browser_source: str | None = None,
	) -> dict[str, Any]:
		# 单次请求，不重试：浏览器通道的 stoken 由页面 JS 生成，force_refresh 拿不到新凭证，
		# 重试只是对已被风控拦截的高风险端点再打一次（见 docs/research/platforms/zhipin.md 红线）。
		self._check_cdp_risk_lock()
		browser = self._get_browser(browser_source=browser_source)
		try:
			result = browser.request(method, url, params=params, data=data)
		except PlatformRiskError as exc:
			self._record_cdp_risk_lock(browser, error=exc)
			raise
		self._raise_platform_risk_response(result, browser=browser)
		return result

	def _read_request(self, method: str, url: str, **kwargs: Any) -> dict[str, Any]:
		"""只读请求：来源要求走浏览器时走浏览器，否则保留 httpx 的认证与重试语义。

		缺少本地凭据仍返回 AUTH_REQUIRED，浏览器请求不继承 httpx 的
		stoken 刷新或限流重试循环。``httpx-only`` 的 ``is_browser_only()`` 恒为
		False，因此它永远走 httpx。
		"""
		if self.is_browser_only():
			return self._browser_request(method, url, browser_source=self._browser_source, **kwargs)
		return self._request(method, url, **kwargs)

	def _form_request(self, method: str, url: str, data: dict[str, Any]) -> dict[str, Any]:
		"""表单体请求：默认走浏览器通道，``httpx-only`` 时改走 httpx。"""
		if self.browser_enabled():
			return self._browser_request(method, url, data=data)
		return self._request(method, url, data=data)

	# ── Public API ───────────────────────────────────────────────────
	# High-risk: search, recommend, greet, job_card → browser channel
	# Low-risk: status, me, cities, schema, detail → httpx channel.
	# CDP / 显式浏览器来源下（is_browser_only），httpx 通道的请求统一改走浏览器，
	# 见 _BaseHttpClient._request。

	def search_jobs(self, query: str, **filters: Any) -> dict[str, Any]:
		# 真机是 POST + application/x-www-form-urlencoded，字段集合与顺序按 2026-10-29
		# 抓包对齐（docs/research/zhipin-request-identity-2026-10-29.md）。缺省项留空串，
		# 不用省略——页面自己也是把这些字段全部发出去的。页码与单页数量在 client
		# 层再钳制一次：嵌入调用与向导输入不经过按命令的 ``IntRange``，超长整数
		# 会在序列化 / ``page + 1`` 提示时撞上 Python 的整数转字符串上限。
		page = _trusted_page(filters.get("page"), default=1)
		page_size = _trusted_page(filters.get("page_size"), default=15)
		data: dict[str, Any] = {
			"page": page,
			"pageSize": page_size,
			"city": "",
			"query": query,
			"expectInfo": "",
			"multiSubway": "",
			"multiBusinessDistrict": "",
			"position": "",
			"jobType": "",
			"salary": "",
			"experience": "",
			"degree": "",
			"industry": "",
			"scale": "",
			"stage": "",
			"scene": 1,
			"encryptExpectId": "",
		}
		if raw_params := filters.get("raw_params"):
			data.update(raw_params)
			# ``raw_params`` 是最后并入的一层，可能带 page / pageSize；与命令层
			# 同口径钳制，不能让它绕开上面的可信区间。
			data["page"] = _trusted_page(data.get("page"), default=1)
			data["pageSize"] = _trusted_page(data.get("pageSize"), default=15)
		if city := filters.get("city"):
			code = endpoints.CITY_CODES.get(city)
			if code is None:
				raise ValueError(f"未知城市: {city}")
			data["city"] = code
		if salary := filters.get("salary"):
			code = filters.get("salary_code") or endpoints.SALARY_CODES.get(salary)
			if code:
				data["salary"] = code
		if exp := filters.get("experience"):
			code = filters.get("experience_code") or endpoints.EXPERIENCE_CODES.get(exp)
			if code:
				data["experience"] = code
		if edu := filters.get("education"):
			code = filters.get("education_code") or endpoints.EDUCATION_CODES.get(edu)
			if code:
				data["degree"] = code
		if scale := filters.get("scale"):
			code = filters.get("scale_code") or endpoints.SCALE_CODES.get(scale)
			if code:
				data["scale"] = code
		if industry := filters.get("industry"):
			code = filters.get("industry_code") or endpoints.INDUSTRY_CODES.get(industry)
			if code:
				data["industry"] = code
		if stage := filters.get("stage"):
			code = filters.get("stage_code") or endpoints.STAGE_CODES.get(stage)
			if code:
				data["stage"] = code
		if job_type := filters.get("job_type"):
			code = filters.get("job_type_code") or endpoints.JOB_TYPE_CODES.get(job_type)
			if code:
				data["jobType"] = code
		return self._form_request("POST", endpoints.SEARCH_URL, data)

	def recommend_jobs(self, page: int = 1) -> dict[str, Any]:
		params = {"page": page}
		if self.browser_enabled():
			return self._browser_request("GET", endpoints.RECOMMEND_URL, params=params)
		return self._request("GET", endpoints.RECOMMEND_URL, params=params)

	def greet(self, security_id: str, job_id: str, message: str = "") -> dict[str, Any]:
		data = {
			"securityId": security_id,
			"jobId": job_id,
			"greeting": message or "您好，我对该岗位很感兴趣，希望能和您聊一聊。",
		}
		return self._browser_request("POST", endpoints.GREET_URL, data=data)

	def apply(self, security_id: str, job_id: str, lid: str = "") -> dict[str, Any]:
		"""Current minimal apply path - reuses the immediate-chat browser endpoint."""
		data = {
			"securityId": security_id,
			"jobId": job_id,
		}
		if lid:
			data["lid"] = lid
		return self._browser_request("POST", endpoints.GREET_URL, data=data)

	def job_card(self, security_id: str, lid: str = "") -> dict[str, Any]:
		"""httpx 优先 + 浏览器降级获取职位卡片信息；CDP 模式下只走浏览器。

		降级只覆盖「httpx 通道不可用」：参数类 4xx 与限流换通道必然复现；
		成功响应但载荷为空时，浏览器通道才可能拿到完整卡片（Issue #2548）。
		"""
		if self.is_browser_only():
			return self.job_card_browser(security_id, lid)
		try:
			raw_card = self.job_card_httpx(security_id, lid)
		except Exception as error:
			from boss_agent_cli.api.request_budget import is_request_stop

			# 参数不可编码是确定性失败：换浏览器通道仍会带同一组坏参数，
			# 不该白起一次浏览器（Issue #2533）。限流同理：浏览器通道会立刻
			# 再撞同一个限流窗口（Issue #2548）。
			if is_request_stop(error) or isinstance(error, (RequestTextEncodingError, PlatformRateLimitError)):
				raise
			if parameter_status_code(error) is not None:
				raise
			# httpx-only 策略没有浏览器通道：回退必然以 BROWSER_DISABLED 结束，
			# 还会把真实的 HTTP / 超时 / 解析错误整体覆盖掉。原样上抛保留故障
			# 分类（Issue #2217）。
			if not self.browser_enabled():
				raise
		else:
			if not (self.browser_enabled() and _job_card_empty_success(raw_card)):
				return raw_card
		params = {"securityId": security_id, "lid": lid}
		return self._browser_request("GET", endpoints.JOB_CARD_URL, params=params)

	def job_card_httpx(self, security_id: str, lid: str = "") -> dict[str, Any]:
		"""通过 httpx 通道获取职位卡片信息（低延迟）。"""
		params = {"securityId": security_id, "lid": lid}
		return self._request("GET", endpoints.JOB_CARD_URL, params=params)

	def job_card_browser(self, security_id: str, lid: str = "") -> dict[str, Any]:
		"""经浏览器通道获取职位卡片信息（强制浏览器，不走 httpx）。

		与 job_card() 的区别：job_card() httpx 优先，仅 httpx 抛异常才降级浏览器；
		而部分失败以响应字典返回时不抛异常，导致 httpx 通道拿不到完整 JD。
		job_card_browser() 跳过 httpx，直接走浏览器通道。
		"""
		params = {"securityId": security_id, "lid": lid}
		return self._browser_request("GET", endpoints.JOB_CARD_URL, params=params)

	# ── Low-risk: httpx channel ──────────────────────────────────────

	def job_detail(self, job_id: str) -> dict[str, Any]:
		params = {"encryptJobId": job_id}
		return self._request("GET", endpoints.DETAIL_URL, params=params)

	def user_info(self) -> dict[str, Any]:
		return self._request("GET", endpoints.USER_INFO_URL)

	def resume_baseinfo(self) -> dict[str, Any]:
		return self._request("GET", endpoints.RESUME_BASEINFO_URL)

	def resume_expect(self) -> dict[str, Any]:
		return self._request("GET", endpoints.RESUME_EXPECT_URL)

	def deliver_list(self, page: int = 1) -> dict[str, Any]:
		params = {"page": page}
		return self._request("GET", endpoints.DELIVER_LIST_URL, params=params)

	def job_favorites(self, page: int = 1, tag: int = 4, is_active: bool = True) -> dict[str, Any]:
		"""获取职位收藏列表（geekGetJob?tag=4，与 deliver_list 同级 wapi 只读 GET）。"""
		params = {"page": page, "tag": tag, "isActive": "true" if is_active else "false"}
		return self._request("GET", endpoints.GEEK_GET_JOB_URL, params=params)

	def friend_list(self, page: int = 1) -> dict[str, Any]:
		params = {"page": page}
		return self._read_request("GET", endpoints.FRIEND_LIST_URL, params=params)

	def interview_data(self) -> dict[str, Any]:
		return self._request("GET", endpoints.INTERVIEW_DATA_URL)

	def job_history(self, page: int = 1) -> dict[str, Any]:
		params = {"page": page}
		return self._request("GET", endpoints.JOB_HISTORY_URL, params=params)

	def chat_history(self, gid: str, security_id: str, *, page: int = 1, count: int = 20) -> dict[str, Any]:
		"""获取与指定好友的聊天消息历史。"""
		params = {"gid": gid, "securityId": security_id, "page": page, "c": count, "src": 0}
		return self._read_request("GET", endpoints.CHAT_HISTORY_URL, params=params)

	def friend_label(
		self, friend_id: str, label_id: int, friend_source: int = 0, *, remove: bool = False
	) -> dict[str, Any]:
		"""添加或移除好友标签。"""
		url = endpoints.FRIEND_LABEL_DELETE_URL if remove else endpoints.FRIEND_LABEL_ADD_URL
		params = {"friendId": friend_id, "friendSource": friend_source, "labelId": label_id}
		return self._request("GET", url, params=params)

	def exchange_contact(self, security_id: str, uid: str, name: str, exchange_type: int = 1) -> dict[str, Any]:
		"""请求交换联系方式（1=手机, 2=微信）。"""
		data = {"type": exchange_type, "securityId": security_id, "uniqueId": uid, "name": name}
		return self._browser_request("POST", endpoints.EXCHANGE_REQUEST_URL, data=data)

	def resume_status(self) -> dict[str, Any]:
		"""查询简历完整度和在线状态。"""
		return self._request("GET", endpoints.RESUME_STATUS_URL)

	def geek_get_job(self, security_id: str) -> dict[str, Any]:
		"""查询与某招聘者的互动关系（是否已打招呼等）。"""
		params = {"securityId": security_id}
		return self._request("GET", endpoints.GEEK_GET_JOB_URL, params=params)
