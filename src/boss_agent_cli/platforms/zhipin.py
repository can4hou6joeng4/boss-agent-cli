"""BOSS 直聘平台 adapter。

把现有 ``BossClient`` 包装为 ``Platform`` 实现，零行为变化。
后续新平台实现同一 Platform 接口，
命令层可以通过 ``get_platform(name)`` 无差别调用。
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any

from boss_agent_cli.api.endpoints import BASE_URL, CODE_ACCOUNT_RESTRICTED, CODE_IP_RESTRICTED, CODE_STOKEN_EXPIRED
from boss_agent_cli.api.zhipin_errors import (
	classify_code_37,
	classify_greet_response,
	is_platform_success_code,
	response_message,
)
from boss_agent_cli.platforms.base import Platform

if TYPE_CHECKING:
	from boss_agent_cli.api.client import BossClient


# BOSS 直聘错误码 → 统一错误码映射（对齐 CLAUDE.md 错误码枚举）
_ERROR_CODE_MAP: dict[int, str] = {
	9: "RATE_LIMITED",
	36: "ACCOUNT_RISK",
}

# 数字字符串码（如 "9" / "500"）归一成整数前的守卫：与招聘者侧
# zhipin_recruiter._FLAG_NUMBER_RE 同口径，避免超长数字串触发 CPython 的
# 4300 位限制，``²`` 这类 isdigit() 为真但非十进制的字符也过不了 int()
# （Issue #2431、#1430）。
_FLAG_NUMBER_RE = re.compile(r"-?[0-9]+")


class BossPlatform(Platform):
	"""BOSS 直聘平台实现。"""

	name = "zhipin"
	display_name = "BOSS 直聘"
	base_url = BASE_URL

	def __init__(self, client: "BossClient") -> None:
		super().__init__(client)
		# 重新 bound 出类型化属性，下游 IDE 可以看到 BossClient 方法
		self._client: "BossClient" = client

	# ── 包络适配 ────────────────────────────────────────

	def is_success(self, response: dict[str, Any]) -> bool:
		return is_platform_success_code(response.get("code"))

	def unwrap_data(self, response: dict[str, Any]) -> Any:
		return response.get("zpData")

	def parse_error(self, response: dict[str, Any]) -> tuple[str, str]:
		raw_code = response.get("code")
		if isinstance(raw_code, bool):
			# 布尔不是状态码（与 is_platform_success_code 同口径，Issue #1599）：
			# 响应形状异常，同一响应重试必然复现（Issue #2548）。
			return "INTERNAL_ERROR", "平台响应的 code 不是状态码（布尔值），无法判定操作结果"
		if response.get("code") in (CODE_IP_RESTRICTED, str(CODE_IP_RESTRICTED)):
			return "ENVIRONMENT_RISK", response_message(response)
		if response.get("code") in (
			CODE_ACCOUNT_RESTRICTED, str(CODE_ACCOUNT_RESTRICTED), 35, "35", 36, "36", 38, "38"
		):
			return "ACCOUNT_RISK", response_message(response)
		if response.get("code") in (CODE_STOKEN_EXPIRED, str(CODE_STOKEN_EXPIRED)):
			code = "TOKEN_REFRESH_FAILED" if classify_code_37(response) == "token_expired" else "ENVIRONMENT_RISK"
			return code, response_message(response)
		cli_code = response.get("__cli_error_code__")
		# 客户端在传输层给「写请求已派发」的响应挂 __cli_error_code__（如写端点命中
		# 429 / code 9 后结果未知）。这些响应保留平台原始 code（不再是 -1），旧门禁
		# 只认 code==-1 会把它们退回可重试的 RATE_LIMITED，Agent 据错误码重放已发出的
		# 写操作。与招聘者侧 zhipin_recruiter.parse_error 同口径：只认客户端明确标注
		# 的结果状态码，读路径不打该标记，行为不变。
		if isinstance(cli_code, str) and cli_code in {"ACTION_UNCONFIRMED", "NETWORK_ERROR"}:
			return str(cli_code), response_message(response)
		# 数字字符串码（如 "9" / "500"）先归一成整数再分类：isinstance(code, int)
		# 门禁会让字符串码整体绕过码表与 401/429/5xx 兜底，退化成 UNKNOWN（与招聘者
		# 侧 zhipin_recruiter.parse_error 同口径，Issue #1430）。上面的风险码分支已
		# 显式列出 str 形式，不受影响；转换前加 ASCII / 长度守卫（Issue #2431）。
		raw = response.get("code")
		if isinstance(raw, str) and len(raw) <= 9 and _FLAG_NUMBER_RE.fullmatch(raw):
			normalized: Any = int(raw)
		else:
			normalized = raw
		return self._classify_platform_error({**response, "code": normalized}, _ERROR_CODE_MAP)

	def greet_outcome_override(self, response: Any) -> tuple[str, str] | None:
		"""只在 greet 流程消费：识别 code=0 中的额度上限与开聊提醒不确定信号。"""
		return classify_greet_response(response)

	# ── P0 只读委托 ─────────────────────────────────────

	def search_jobs(self, query: str, **filters: Any) -> dict[str, Any]:
		return self._client.search_jobs(query, **filters)

	def job_detail(self, job_id: str) -> dict[str, Any]:
		return self._client.job_detail(job_id)

	def recommend_jobs(self, page: int = 1) -> dict[str, Any]:
		return self._client.recommend_jobs(page)

	def user_info(self) -> dict[str, Any]:
		return self._client.user_info()

	# ── P1 写操作委托 ───────────────────────────────────

	def greet(self, security_id: str, job_id: str, message: str = "") -> dict[str, Any]:
		return self._client.greet(security_id, job_id, message)

	def apply(self, security_id: str, job_id: str, lid: str = "") -> dict[str, Any]:
		return self._client.apply(security_id, job_id, lid)

	# ── P2 沟通委托 ─────────────────────────────────────

	def friend_list(self, page: int = 1) -> dict[str, Any]:
		return self._client.friend_list(page)

	# ── P0+ 扩展方法（BossClient 全部支持）───────────────

	def resume_baseinfo(self) -> dict[str, Any]:
		return self._client.resume_baseinfo()

	def resume_expect(self) -> dict[str, Any]:
		return self._client.resume_expect()

	def deliver_list(self, page: int = 1) -> dict[str, Any]:
		return self._client.deliver_list(page=page)

	def job_favorites(self, page: int = 1, tag: int = 4, is_active: bool = True) -> dict[str, Any]:
		return self._client.job_favorites(page=page, tag=tag, is_active=is_active)

	def job_card(self, security_id: str, lid: str = "") -> dict[str, Any]:
		return self._client.job_card(security_id, lid)

	def job_card_browser(self, security_id: str, lid: str = "") -> dict[str, Any]:
		"""强制走浏览器通道取职位卡片（CDP 模式下不和 httpx 混用）。"""
		return self._client.job_card_browser(security_id, lid)

	def interview_data(self) -> dict[str, Any]:
		return self._client.interview_data()

	def chat_history(self, gid: str, security_id: str, page: int = 1, count: int = 20) -> dict[str, Any]:
		return self._client.chat_history(gid, security_id, page=page, count=count)

	def friend_label(
		self, friend_id: str, label_id: int, friend_source: int = 0, remove: bool = False
	) -> dict[str, Any]:
		return self._client.friend_label(friend_id, label_id, friend_source, remove=remove)

	def exchange_contact(self, security_id: str, uid: str, friend_name: str, exchange_type: int = 1) -> dict[str, Any]:
		return self._client.exchange_contact(security_id, uid, friend_name, exchange_type=exchange_type)

	def job_history(self, page: int = 1) -> dict[str, Any]:
		return self._client.job_history(page)
