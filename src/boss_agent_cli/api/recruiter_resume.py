"""附件简历消息校验与安全落盘；不执行聊天写操作。"""
from io import BytesIO
import json
import os
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit
from zipfile import BadZipFile, ZipFile

import httpx

from boss_agent_cli.auth.manager import AuthRequired

MAX_RESUME_BYTES = 20 * 1024 * 1024
#: `hr download-resume --output` 允许的扩展名（Issue #1672）。具体附件内容仍由
#: `save_resume` 与扩展名精确匹配；这里只是允许范围，便于在平台请求前拒绝
#: 不可能的路径。
SUPPORTED_RESUME_SUFFIXES = frozenset({".pdf", ".doc", ".docx", ".png", ".jpg", ".jpeg"})


class ResumeValidationError(ValueError):
	"""平台数据无法确定目标或附件内容，不应继续操作。"""


def incoming_message(data: Any, friend_id: int, message_id: int) -> dict[str, Any]:
	items = data.get("messages") if isinstance(data, dict) else None
	items = items if isinstance(items, list) else []
	matches = [item for item in items if isinstance(item, dict) and str(item.get("mid")) == str(message_id)]
	if len(matches) != 1:
		raise ResumeValidationError("聊天记录未返回唯一匹配的消息，请先核对 hr chatmsg")
	message = matches[0]
	sender = message.get("from")
	if not isinstance(sender, dict) or str(sender.get("uid")) != str(friend_id) or sender.get("source", 0) != 0:
		raise ResumeValidationError("该消息不是指定候选人发来的消息")
	return message


def resume_friend(data: Any, friend_id: int) -> dict[str, Any]:
	items = data.get("friendList") if isinstance(data, dict) else None
	items = items if isinstance(items, list) else []
	matches = [item for item in items if isinstance(item, dict) and str(item.get("uid", item.get("friendId"))) == str(friend_id) and item.get("friendSource", 0) == 0]
	if len(matches) != 1:
		raise ResumeValidationError("无法确定指定候选人的当前会话")
	return matches[0]


def history_messages(data: Any) -> list[dict[str, Any]]:
	"""取出 chat_history 返回中的消息列表；结构不对时返回空列表。"""
	items = data.get("messages") if isinstance(data, dict) else None
	return [item for item in items if isinstance(item, dict)] if isinstance(items, list) else []


def _collect_strings(value: Any, out: list[str], depth: int = 0) -> None:
	if depth > 4:
		return
	if isinstance(value, str):
		out.append(value)
	elif isinstance(value, dict):
		for item in value.values():
			_collect_strings(item, out, depth + 1)
	elif isinstance(value, list):
		for item in value:
			_collect_strings(item, out, depth + 1)


def message_texts(message: dict[str, Any]) -> list[str]:
	"""收集一条消息里可能展示给用户的文案（body 各层文本与 pushText）。"""
	out: list[str] = []
	_collect_strings(message.get("body"), out)
	push_text = message.get("pushText")
	if isinstance(push_text, str):
		out.append(push_text)
	return out


def message_mid(message: dict[str, Any]) -> int | None:
	try:
		return int(str(message.get("mid")))
	except (TypeError, ValueError):
		return None


def message_time_ms(message: dict[str, Any]) -> int | None:
	value = message.get("time")
	if isinstance(value, bool):
		return None
	try:
		return int(str(value))
	except (TypeError, ValueError):
		return None


def _is_new_message(message: dict[str, Any], *, baseline_mids: set[int] | None, since_ms: int) -> bool:
	"""有动作前的 mid 快照时按 mid 判新旧（不受本机时钟偏差影响），否则按消息时间。"""
	if baseline_mids is not None:
		mid = message_mid(message)
		return mid is not None and mid not in baseline_mids
	sent_at = message_time_ms(message)
	return sent_at is not None and sent_at >= since_ms


def new_messages(
	data: Any,
	*,
	baseline_mids: set[int] | None,
	since_ms: int,
) -> list[dict[str, Any]]:
	"""找出动作之后新出现的消息（尚未做发送方 / 收件人 / 文案过滤）。"""
	return [
		message
		for message in history_messages(data)
		if _is_new_message(message, baseline_mids=baseline_mids, since_ms=since_ms)
	]


def new_messages_matching(
	data: Any,
	texts: tuple[str, ...],
	*,
	baseline_mids: set[int] | None,
	since_ms: int,
) -> list[dict[str, Any]]:
	"""找出动作之后新出现、且文案命中 texts 的消息。

	有动作前的消息快照时按 mid 判新旧（不受本机时钟偏差影响）；
	没有快照时退回按消息时间与动作开始时间比较。
	"""
	return [
		message
		for message in new_messages(data, baseline_mids=baseline_mids, since_ms=since_ms)
		if any(text in candidate for candidate in message_texts(message) for text in texts)
	]


# 动作卡片的时间兜底容差：有 mid 快照时仍要求消息时间不早于动作开始太多，
# 留出本机与服务端的时钟偏差。
_ACTION_CARD_CLOCK_SKEW_MS = 60_000


def action_card_aid(message: dict[str, Any]) -> int | None:
	"""读取动作卡片（body.type == 4）的 action.aid；不是动作卡片时返回 None。

	例：换微信请求在聊天记录里是 {"type": 4, "action": {"aid": 32, "extend": "{}"}, "templateId": 1}，
	没有任何可匹配的文案。
	"""
	body = message.get("body")
	if isinstance(body, str):
		try:
			body = json.loads(body)
		except (ValueError, RecursionError):
			# ValueError 覆盖语法错误与超长整数；RecursionError 覆盖极深嵌套
			# （3.11–3.13），都不能让写后回读的单条漂移消息中断确认链路。
			return None
	if not isinstance(body, dict) or str(body.get("type")) != "4":
		return None
	action = body.get("action")
	if not isinstance(action, dict):
		return None
	aid = action.get("aid")
	if isinstance(aid, bool):
		return None
	try:
		return int(str(aid))
	except (TypeError, ValueError):
		return None


def sent_by_self(message: dict[str, Any], friend_id: int) -> bool:
	"""招聘者自己发出的消息：from.uid 存在、不是 0（系统消息），也不是对方候选人。"""
	sender = message.get("from")
	if not isinstance(sender, dict) or sender.get("uid") in (None, "", 0, "0"):
		return False
	return str(sender.get("uid")) != str(friend_id)


def history_self_message_state(data: Any, friend_id: int, *, page_size: int) -> bool | None:
	"""聊天记录里是否有自己发过的消息：True / False / None（判断不了）。

	只有确定拿到了整段会话（返回条数少于 page_size，或平台明确 hasMore=false）
	且里面一条自己的消息都没有，才返回 False；其余拿不准的情况都返回 None。
	"""
	messages = history_messages(data)
	if any(sent_by_self(message, friend_id) for message in messages):
		return True
	if not messages:
		return None
	has_more = data.get("hasMore") if isinstance(data, dict) else None
	# 完整性必须按平台原始页长度判断：history_messages 会过滤掉非对象条目，
	# 用过滤后的长度会把含形状漂移条目的满页误判成「已经拿全」，从而把拿不准
	# 的「是否发过消息」当成确定没有（Issue #2272）。
	raw_items = data.get("messages") if isinstance(data, dict) else None
	page_length = len(raw_items) if isinstance(raw_items, list) else None
	complete = has_more is False or (
		has_more is None and page_length is not None and page_length < page_size
	)
	return False if complete else None


def new_action_cards_matching(
	data: Any,
	*,
	friend_id: int,
	aids: frozenset[int] | None,
	exclude_aids: frozenset[int] = frozenset(),
	baseline_mids: set[int] | None,
	since_ms: int,
) -> list[dict[str, Any]]:
	"""找出动作之后由自己发出、aid 命中的动作卡片消息。

	aids 为 None 表示该类型的 aid 未知：接受任意不在 exclude_aids 里的动作卡片。
	除了 mid/时间判新，还要求消息时间（如有）不早于动作开始减去时钟容差。
	"""
	matches: list[dict[str, Any]] = []
	for message in history_messages(data):
		aid = action_card_aid(message)
		if aid is None or aid in exclude_aids or (aids is not None and aid not in aids):
			continue
		if not sent_by_self(message, friend_id):
			continue
		if not _is_new_message(message, baseline_mids=baseline_mids, since_ms=since_ms):
			continue
		sent_at = message_time_ms(message)
		if sent_at is not None and sent_at < since_ms - _ACTION_CARD_CLOCK_SKEW_MS:
			continue
		matches.append(message)
	return matches


def attachment_params(message: dict[str, Any]) -> dict[str, str]:
	"""仅读取附件卡片的参数；绝不请求卡片提供的任意 URL。"""
	body = message.get("body")
	link = body.get("hyperLink") if isinstance(body, dict) else None
	if not isinstance(link, dict) or link.get("hyperLinkType") not in (1, 9):
		raise ResumeValidationError("该消息不是已收到的附件简历；请先同意请求并等待附件消息")
	url = link.get("url")
	if not isinstance(url, str):
		raise ResumeValidationError("附件消息缺少链接参数")
	try:
		query = parse_qs(urlsplit(url).query, keep_blank_values=True)
	except ValueError:
		# 畸形链接（如未闭合的 IPv6 字面量）会让 urlsplit 抛裸 ValueError，
		# 逃出 ResumeValidationError 口径；按附件消息无效收口。
		raise ResumeValidationError("附件消息链接格式无效") from None
	if any(len(values) != 1 for values in query.values()):
		raise ResumeValidationError("附件消息包含重复参数")
	values = {key: value[0] for key, value in query.items()}
	link_type = values.get("type")
	if link_type == "selectResumePreviewUrl":
		resume_id = values.get("encryptId")
	elif link_type == "openFile":
		resume_id = values.get("id")
	else:
		resume_id = values.get("id") or values.get("encryptId")
	if not resume_id:
		raise ResumeValidationError("附件消息缺少简历 ID")
	params = {"id": resume_id}
	if values.get("authType"):
		params["authType"] = values["authType"]
	return params


def save_resume(response: httpx.Response, output: Path) -> dict[str, Any]:
	"""限制大小、识别文件格式，再以私有权限排他创建文件，不覆盖旧文件。"""
	if response.status_code in (401, 403):
		raise AuthRequired("附件下载认证失败，请重新登录后核对附件权限")
	if response.status_code != 200:
		raise ResumeValidationError("附件下载未返回文件（可能已失效、需登录或发生重定向）")
	content = bytearray()
	for chunk in response.iter_bytes(chunk_size=64 * 1024):
		content.extend(chunk)
		if len(content) > MAX_RESUME_BYTES:
			raise ResumeValidationError("附件超过 20 MiB 下载上限")
	suffixes: tuple[str, ...] = ()
	if content.startswith(b"%PDF-"):
		suffixes = (".pdf",)
	elif content.startswith(bytes.fromhex("d0cf11e0a1b11ae1")):
		suffixes = (".doc",)
	elif content.startswith(b"\x89PNG\r\n\x1a\n"):
		suffixes = (".png",)
	elif content.startswith(b"\xff\xd8\xff"):
		suffixes = (".jpg", ".jpeg")
	elif content.startswith(b"PK\x03\x04"):
		try:
			with ZipFile(BytesIO(content)) as archive:
				if {"[Content_Types].xml", "word/document.xml"}.issubset(archive.namelist()):
					suffixes = (".docx",)
		except BadZipFile:
			pass
	if not suffixes:
		raise ResumeValidationError("响应不是支持的 PDF、Word 或图片附件，不保存登录页或错误内容")
	if output.suffix.lower() not in suffixes:
		raise ResumeValidationError(f"文件内容与输出扩展名不符，请使用 {suffixes[0]}")
	# 不使用服务端文件名；排他创建避免覆盖，也兼容不支持硬链接的文件系统。
	fd = os.open(output, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
	try:
		try:
			with open(fd, "wb", closefd=False) as stream:
				stream.write(content)
		finally:
			os.close(fd)
	except BaseException:
		# 关闭句柄后删除本次创建的未完成文件，兼容 Windows。
		output.unlink(missing_ok=True)
		raise
	return {"path": str(output.absolute()), "bytes": len(content), "format": suffixes[0][1:]}
