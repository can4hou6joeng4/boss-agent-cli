"""BOSS 直聘响应错误的上下文分类。"""

from __future__ import annotations

import re
from typing import Any, Literal
from urllib.parse import parse_qs, urlsplit

from boss_agent_cli.api.browser_urls import is_zhipin_url
from boss_agent_cli.api.endpoints import CODE_ACCOUNT_RESTRICTED, CODE_IP_RESTRICTED, CODE_STOKEN_EXPIRED

def is_platform_success_code(value: Any) -> bool:
	"""按平台成功码判定 ``code``；布尔值不是状态码（Issue #1599）。

	Python 的 ``False == 0`` 会把形状异常的 ``code=false`` 误判为成功，进而把
	采集错误响应当成正常数据、把未确认的写动作标成 ``executed``。只接受整数
	零（整数字符串零按同一业务码兼容）。
	"""
	return (type(value) is int and value == 0) or value == "0"


Code37Kind = Literal["token_expired", "environment_risk"]

# 阻断码白名单：配置项从 boss.yaml 取（单一真源），35 / 36 / 38 是平台观察到的
# 固定码，YAML 不提供对应键。不能在这里硬编码 37：那会让
# ``response_codes.stoken_expired`` 的配置改动完全失效（Issue #2446）。
_RISK_CODES = (
	CODE_IP_RESTRICTED,
	str(CODE_IP_RESTRICTED),
	CODE_ACCOUNT_RESTRICTED,
	str(CODE_ACCOUNT_RESTRICTED),
	CODE_STOKEN_EXPIRED,
	str(CODE_STOKEN_EXPIRED),
	35,
	"35",
	36,
	"36",
	38,
	"38",
)


def normalize_risk_code(value: Any) -> int | None:
	"""只保留明确观察到的平台阻断码，不根据异常或文案猜造业务码。"""
	return int(value) if value in _RISK_CODES else None

_ENVIRONMENT_RISK_MARKERS = (
	"环境存在异常",
	"环境异常",
	"访问环境异常",
	"请求环境异常",
	"异常",
	"安全验证",
	"安全校验",
	"风险验证",
	"风控",
	"risk",
	"security",
	"captcha",
	"非法",
	"invalid",
	"token异常",
	"stoken异常",
)
_CREDENTIAL_MARKERS = (
	"__zp_stoken__",
	"stoken",
	"token",
	"登录",
	"凭证",
	"认证",
	"credential",
	"session",
)
_TOKEN_EXPIRED_MARKERS = ("过期", "失效", "expired")
_TOKEN_NOT_EXPIRED_MARKERS = (
	"未过期", "没有过期", "尚未过期", "未失效", "没有失效", "尚未失效",
	"not expired", "not yet expired", "hasn't expired", "haven't expired", "isn't expired",
)


_TOP_LEVEL_MESSAGE_KEYS = ("message", "msg", "error", "zpData")
_DIALOG_TEXT_KEYS = ("title", "content", "subTitle", "desc", "text")
_CHAT_REMIND_MARKER = "开聊提醒"
_GREET_LIMIT_MARKERS = (
	"今日主动沟通人数已达上限",
	"今日沟通人数已达上限",
	"今日沟通上限",
	"沟通人数已达上限",
	"主动沟通人数已达上限",
	"打招呼次数已达上限",
	"今日打招呼次数已达上限",
	"今日沟通次数已达上限",
	"沟通次数已达上限",
	"今日主动沟通额度已用完",
	"今日沟通额度已用完",
	"今日打招呼次数已用完",
	"打招呼次数已用完",
)
_GREET_SUCCESS_MARKERS = ("打招呼成功", "发送成功", "已成功发送", "招呼已送达")


def _safe_message_text(value: Any) -> str:
	"""只接受字符串叶子并去首尾空白；容器、repr 与类型漂移一律丢弃。"""
	if not isinstance(value, str):
		return ""
	try:
		text = value.strip()
	except Exception:
		return ""
	return text if isinstance(text, str) else ""


def _safe_get(mapping: Any, key: str) -> Any:
	if not isinstance(mapping, dict):
		return None
	try:
		return mapping.get(key)
	except Exception:
		return None


def _safe_has_key(mapping: Any, key: str) -> bool:
	if not isinstance(mapping, dict):
		return False
	try:
		return key in mapping
	except Exception:
		return False


def _append_message(messages: list[str], value: Any) -> None:
	text = _safe_message_text(value)
	if text and text not in messages:
		messages.append(text)


def _append_dialog_texts(messages: list[str], dialog: Any) -> None:
	if not isinstance(dialog, dict):
		return
	for key in _DIALOG_TEXT_KEYS:
		_append_message(messages, _safe_get(dialog, key))


def response_message_candidates(response: Any) -> tuple[str, ...]:
	"""按优先级收集响应中已知安全叶子字段的文案（Issue #2283）。

	顶层 message / msg / error / zpData 字符串优先；其次只读取明确登记过的
	嵌套 toast 与 chatRemindDialog 文本字段。不遍历任意未知键，也不序列化容器
	或 repr，避免把结构化载荷里的临时凭据 / PII 带进信封。缺失、类型漂移或
	映射实现异常时安全返回已收集的文案，绝不抛异常。
	"""
	messages: list[str] = []
	try:
		if not isinstance(response, dict):
			return ()
		for key in _TOP_LEVEL_MESSAGE_KEYS:
			_append_message(messages, _safe_get(response, key))
		zp_data = _safe_get(response, "zpData")
		if isinstance(zp_data, dict):
			biz_data = _safe_get(zp_data, "bizData")
			if isinstance(biz_data, dict):
				_append_message(messages, _safe_get(biz_data, "toast"))
			_append_message(messages, _safe_get(zp_data, "toast"))
			if isinstance(biz_data, dict):
				_append_dialog_texts(messages, _safe_get(biz_data, "chatRemindDialog"))
			_append_dialog_texts(messages, _safe_get(zp_data, "chatRemindDialog"))
		_append_dialog_texts(messages, _safe_get(response, "chatRemindDialog"))
	except Exception:
		pass
	return tuple(messages)


def response_message(response: dict[str, Any]) -> str:
	# 兜底链与 platforms/base.py 的通用信封解析对齐（message/msg/error/zpData），
	# 保证 code 37 短路分支与 _classify_platform_error 取到同一份文案，
	# 避免 {"code": 37, "zpData": "..."} 这类响应的信封 message 退化为空串。
	# 只接受字符串：平台把结构化载荷塞进 message / zpData 时，容器 repr 会连同
	# 其中可能存在的临时凭据一起进入 error.message，而信封只对 data / hints 按键名
	# 脱敏（Issue #2283）。zpData 为对象时只从白名单叶子 toast / chatRemindDialog
	# 提取文案，不读取任意未知键。
	messages = response_message_candidates(response)
	return messages[0] if messages else ""


def _has_chat_remind_dialog(response: Any) -> bool:
	try:
		if not isinstance(response, dict):
			return False
		containers: list[Any] = [response]
		zp_data = _safe_get(response, "zpData")
		if isinstance(zp_data, dict):
			containers.append(zp_data)
			biz_data = _safe_get(zp_data, "bizData")
			if isinstance(biz_data, dict):
				containers.append(biz_data)
		return any(
			_safe_has_key(container, "chatRemindDialog")
			and _safe_get(container, "chatRemindDialog") is not None
			for container in containers
		)
	except Exception:
		return False


def classify_greet_response(response: Any) -> tuple[str, str] | None:
	"""保守识别求职者侧打招呼响应中的额度上限与「开聊提醒」不确定信号。

	- 已知安全文案明确命中额度上限（含嵌套 toast / chatRemindDialog）→ GREET_LIMIT；
	- code=0 且存在 chatRemindDialog 或文案含「开聊提醒」、但没有明确发送成功证据
	  → ACTION_UNCONFIRMED（结果未知，保留本地预约，禁止自动重发）；
	- 普通成功（例如 toast「打招呼成功」）与无这些信号的 code=0 返回 None。
	"""
	try:
		code = _safe_get(response, "code")
		if isinstance(code, bool):
			return None
		messages = response_message_candidates(response)
		# 风控码是硬边界：即使文案命中额度上限，也必须交给 parse_error 报风险码。
		if normalize_risk_code(code) is None:
			for text in messages:
				if any(marker in text for marker in _GREET_LIMIT_MARKERS):
					return "GREET_LIMIT", text
		if not is_platform_success_code(code):
			return None
		remind_text = next((text for text in messages if _CHAT_REMIND_MARKER in text), "")
		if not _has_chat_remind_dialog(response) and not remind_text:
			return None
		if any(marker in text for text in messages for marker in _GREET_SUCCESS_MARKERS):
			return None
		return "ACTION_UNCONFIRMED", remind_text or "平台返回开聊提醒，未确认招呼已发送"
	except Exception:
		return None


def classify_code_37(response: dict[str, Any]) -> Code37Kind:
	"""只在文案明确指向 token 时刷新；其余 code 37 保守视为环境风险。"""
	message = response_message(response).lower()
	if any(marker in message for marker in _ENVIRONMENT_RISK_MARKERS):
		return "environment_risk"
	if any(marker in message for marker in _TOKEN_NOT_EXPIRED_MARKERS):
		return "environment_risk"
	if any(marker in message for marker in _CREDENTIAL_MARKERS) and any(marker in message for marker in _TOKEN_EXPIRED_MARKERS):
		return "token_expired"
	return "environment_risk"


def _text(value: Any) -> str:
	"""风控判定只接受字符串字段；缺失或类型漂移按空串处理，不抛异常（Issue #2284）。"""
	return value if isinstance(value, str) else ""


def is_security_verification_response(*, url: str = "", content_type: str = "", body: str = "") -> bool:
	"""识别官方安全页，不把 JSON 文案或业务页面里的验证说明当作安全页。"""
	url = _text(url)
	content_type = _text(content_type)
	body = _text(body)
	try:
		parts = urlsplit(url)
		is_platform_host = not parts.netloc or is_zhipin_url(url)
		if is_platform_host and parts.path.rstrip("/") in (
			"/web/passport/zp/verify.html", "/web/passport/zp/security.html"
		):
			return True
	except ValueError:
		pass
	if "html" not in content_type.lower() and not body.lstrip().lower().startswith(("<!doctype html", "<html")):
		return False
	title = re.search(r"<title\b[^>]*>(.*?)</title\s*>", body, re.IGNORECASE | re.DOTALL)
	return title is not None and any(marker in title.group(1) for marker in ("安全验证", "安全校验", "风险验证"))


def platform_risk_page_response(*, url: str = "", content_type: str = "", body: str = "") -> dict[str, Any] | None:
	"""将官方限制页转换为可复用的停止信号；未知原码显式保持 None。

	403.html 的 code 31 是 IP/访问环境限制，32 是账号限制。仅从该页 URL
	的唯一 code 参数读取原因；页面同时包含的隐藏文案不能证明当前命中哪一类。
	内部 code 36 仅用于复用历史风险信封，__cli_platform_code__ 始终保留原码/未知。
	"""
	url = _text(url)
	content_type = _text(content_type)
	body = _text(body)
	code = None
	restricted = False
	try:
		parts = urlsplit(url)
		if (not parts.netloc or is_zhipin_url(url)) and parts.path.rstrip("/") == "/web/passport/zp/403.html":
			restricted = True
			values = parse_qs(parts.query, keep_blank_values=True).get("code", [])
			candidate = normalize_risk_code(values[0]) if len(values) == 1 else None
			code = candidate if candidate in (CODE_IP_RESTRICTED, CODE_ACCOUNT_RESTRICTED) else None
	except ValueError:
		pass
	if not restricted and ("html" in content_type.lower() or body.lstrip().lower().startswith(("<!doctype html", "<html"))):
		title = re.search(r"<title\b[^>]*>\s*访问受限\s*</title\s*>", body, re.IGNORECASE)
		heading = re.search(r"<h[1-3]\b[^>]*>\s*访问受限\s*</h[1-3]\s*>", body, re.IGNORECASE)
		restricted = title is not None or (heading is not None and any(marker in body for marker in ("异常行为", "违规访问", "暂时被禁止访问")))
	if restricted:
		return {
			"code": code if code is not None else 36,
			"message": f"平台限制当前访问环境 (code {CODE_IP_RESTRICTED})，请在官方页面核实后显式恢复" if code == CODE_IP_RESTRICTED else "平台返回访问受限页，请在官方页面核实后显式恢复",
			"__cli_platform_code__": code,
			"__cli_risk_source__": "access_restricted_page",
		}
	if is_security_verification_response(url=url, content_type=content_type, body=body):
		return {
			"code": 36, "message": "平台返回官方安全验证页，请在官方页面处理后显式恢复",
			"__cli_platform_code__": None, "__cli_risk_source__": "security_page",
			# 带上命中的路径：否则用户和报告者都无法区分 verify.html（安全校验）
			# 与 security.html（风险页），Issue #488 就是卡在这一步。
			"path": _url_path(url),
		}
	return None


def _url_path(url: str) -> str:
	"""返回 URL 的 path；解析失败返回空串，绝不因为展示信息再抛一次。"""
	try:
		return urlsplit(_text(url)).path
	except ValueError:
		return ""


def raise_platform_risk_response(response: dict[str, Any], *, is_cdp: bool = False) -> None:
	"""在解包、刷新或降级前抛出平台风险；普通失败仍交给原调用者处理。"""
	# 惰性导入避免 client → zhipin_errors 的模块初始化环。
	from boss_agent_cli.api.client import AccountRiskError, EnvironmentRiskError

	code = normalize_risk_code(response.get("code"))
	details: dict[str, Any] = {"platform_code": normalize_risk_code(response.get("__cli_platform_code__", code))}
	if response.get("__cli_risk_source__") in ("access_restricted_page", "security_page"):
		details["risk_source"] = response["__cli_risk_source__"]
	if path := response.get("path"):
		details["path"] = str(path)
	# 38（身份资料流程）与 32/35/36 同属账号侧需人工处理的拦截：crawler 通道与
	# AccountRiskError 的既有口径都把它当 ACCOUNT_RISK，这里此前漏接会让其余
	# 命令把它降级成 UNKNOWN、只读命令再归一为可重试的 NETWORK_ERROR（Issue #2045）。
	if code in (CODE_ACCOUNT_RESTRICTED, 35, 36, 38):
		raise AccountRiskError(
			response_message(response) or "平台要求完成安全验证", is_cdp=is_cdp,
			details=details,
		)
	if code == CODE_IP_RESTRICTED or (code == 37 and classify_code_37(response) == "environment_risk"):
		raise EnvironmentRiskError(
			response_message(response) or "平台访问环境风险", is_cdp=is_cdp,
			details=details,
		)
