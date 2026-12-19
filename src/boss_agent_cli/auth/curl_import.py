"""从浏览器 Copy as cURL (bash) 文本提取登录态，不执行原请求。"""

import re
import shlex
from typing import Any
from urllib.parse import urlsplit


_VALUE_OPTIONS = {
	"-b": "cookie", "--cookie": "cookie", "-H": "header", "--header": "header",
	"-A": "user-agent", "--user-agent": "user-agent", "--url": "url",
	"-X": "ignore", "--request": "ignore", "-d": "ignore", "--data": "ignore",
	"--data-raw": "ignore", "--data-binary": "ignore", "--data-urlencode": "ignore",
}
_FLAG_OPTIONS = {"--compressed", "--globoff", "-g", "--insecure", "-k"}

# BOSS 登录态与接口实际使用的 Cookie：wt2 / __zp_stoken__ 是核心登录态，
# bst 用于派生招聘者 zp_token，wbg / zp_at 是 wapi 辅助 Cookie。
# 其他名称在导入时丢弃，避免随后以 .zhipin.com 域统一种下无关 Cookie。
_BOSS_COOKIE_NAMES = frozenset({"wt2", "__zp_stoken__", "bst", "wbg", "zp_at"})


def parse_curl_auth(command: str) -> dict[str, Any]:
	"""只返回原生 TokenStore 字段；不保存请求头、URL 或业务请求体。"""
	# Windows 记事本保存的文本可能带 UTF-8 BOM：shlex 会把它粘在 "curl" 上，
	# 让用户看到「需要原始文本」而不知道原因（Issue #2310）。
	parts = shlex.split(command.lstrip("﻿").replace("\\\r\n", "").replace("\\\n", ""))
	if not parts or parts[0] != "curl":
		raise ValueError("需要浏览器 Copy as cURL (bash) 原始文本")
	values: dict[str, list[str]] = {"cookie": [], "header": [], "user-agent": [], "url": []}
	index = 1
	while index < len(parts):
		part = parts[index]
		index += 1
		if part in _FLAG_OPTIONS:
			continue
		option, separator, value = part.partition("=") if part.startswith("--") else (part, "", "")
		if part[:2] in _VALUE_OPTIONS and len(part) > 2 and not part.startswith("--"):
			option, separator, value = part[:2], "attached", part[2:]
		if option in _VALUE_OPTIONS:
			if not separator:
				if index >= len(parts):
					raise ValueError("cURL 选项缺少参数")
				value = parts[index]
				index += 1
			kind = _VALUE_OPTIONS[option]
			if kind != "ignore":
				values[kind].append(value)
		elif part[:8].lower() == "https://":
			# scheme 大小写不敏感（后续 urlsplit 也会小写归一）；与 URL 校验同口径。
			values["url"].append(part)
		elif part.startswith("$"):
			# shlex 不解析 bash 的 ANSI-C 引号（$'...'），它会退化成 "$https://..."。
			raise ValueError("不支持 ANSI-C 引号（$'…'），请粘贴 Copy as cURL (bash) 原始文本")
		else:
			raise ValueError("不支持此 cURL 语法，请使用 Copy as cURL (bash)")

	if len(values["url"]) != 1:
		raise ValueError("cURL 必须包含一个 BOSS 直聘请求 URL")
	url = urlsplit(values["url"][0])
	if url.scheme != "https" or url.hostname != "www.zhipin.com" or url.port not in (None, 443) or url.username or url.password:
		raise ValueError("仅支持 https://www.zhipin.com 的请求")
	for header in values["header"]:
		if any(char in header for char in "\r\n\0"):
			raise ValueError("cURL 请求头包含非法字符")
		name, separator, value = header.partition(":")
		if not separator:
			raise ValueError("仅支持内联请求头，不读取请求头文件")
		name = name.strip().lower()
		if name in ("cookie", "user-agent"):
			values[name].append(value.strip())
	cookies: dict[str, str] = {}
	for cookie_header in values["cookie"]:
		for item in cookie_header.split(";"):
			if not item.strip():
				continue
			name, separator, value = item.strip().partition("=")
			if not separator or not re.fullmatch(r"[!#$%&'*+.^_`|~0-9A-Za-z-]+", name) or any(char in value for char in "\r\n\0"):
				raise ValueError("仅支持内联 Cookie，不读取 Cookie 文件")
			if name not in _BOSS_COOKIE_NAMES:
				continue
			if name in cookies and cookies[name] != value:
				raise ValueError("cURL 包含冲突的同名 Cookie")
			cookies[name] = value
	if not cookies.get("wt2"):
		raise ValueError("cURL Cookie 缺少 wt2")
	user_agent = values["user-agent"][-1] if values["user-agent"] else ""
	if any(char in user_agent for char in "\r\n\0"):
		raise ValueError("User-Agent 包含非法字符")
	return {"cookies": cookies, "stoken": cookies.get("__zp_stoken__", ""), "user_agent": user_agent}
