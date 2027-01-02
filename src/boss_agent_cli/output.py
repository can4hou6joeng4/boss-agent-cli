import errno
import json
import math
import re
import sys
from typing import Any

import click

from boss_agent_cli.schema.error_codes import ERROR_CODES
from boss_agent_cli.services.operation_identity import SCHEMA_VERSION, WireIdentity, output_identity
from boss_agent_cli.services.text_files import strip_control

#: 日志级别取值域：`--log-level` 的 Choice 与 `config set log_level` 共用，
#: 未知级别不会被 Logger 拒绝，而是静默回退到 error 阈值。
LOG_LEVELS: tuple[str, ...] = ("error", "warning", "info", "debug")
_LEVEL_ORDER = {"debug": 0, "info": 1, "warning": 2, "error": 3}
_REDACTED = "[REDACTED]"
#: 脱敏递归的深度上限。平台响应或本地坏数据可以嵌套到 Python 递归上限之外，
#: 无上限遍历会在出口抛 RecursionError，CLI 的 stdout 变成空文本、整个七键信封
#: 丢失（Issue #1474）。超过上限的子树整体按敏感值处理，不展开、不泄漏。
_MAX_REDACTION_DEPTH = 64
_SENSITIVE_KEY_PARTS = (
	"api_key",
	"api-key",
	"apikey",
	"authorization",
	"cookie",
	"credential",
	"password",
	"passwd",
	"private",
	"secret",
	"session",
	"stoken",
	"token",
)
_PUBLIC_METADATA_KEYS = {
	"private_fields",
}
# 凭据必然是字符串或容器。数值 / 布尔 / None 命中关键词一律是子串误报——
# 例如 ai_max_tokens（AI 生成长度上限）、token_expires_in（过期秒数）都含
# 子串 "token"，脱敏后用户永远看不到自己配的值，None 更会被说成藏着秘密。
# 已扫描全仓：不存在数值型真凭据，因此放宽不会漏脱敏。
_NON_CREDENTIAL_TYPES = (bool, int, float, type(None))
SchemaPath = tuple[str | int, ...]
SchemaParameterPaths = dict[SchemaPath, str]
_SCHEMA_VALUE_FIELDS = {"default", "example", "examples", "const", "enum"}
# 凭据值在这些字符处结束：ASCII 空白 / 逗号 / 分号，以及全角标点。只排除
# ASCII 分隔符时，`stoken=abc）` 会把右括号算进值里，`Bearer x，然后`
# 连后续中文说明一起被替换成 [REDACTED]，诊断文案就此残缺。
_TEXT_VALUE_TERMINATORS = r"\s,;，。、；：（）「」『』【】《》！？…—"
# 边界用 ASCII 字母数字而非 `\b`：中文紧邻凭据键时没有英文单词边界，
# `登录token=abc` 曾整段漏脱敏（Issue #1662）。下划线与连字符是复合键的分隔符，
# `access_token` / `x-api-key` 从凭据段开始匹配，前缀原样保留，替换后仍是完整键名
# （Issue #1765）。键名后必须紧跟 `:` / `=`，所以 `token_expires_in` 等配置名不会命中。
# camelCase 键（`accessToken` / `refreshToken` / `clientSecret`）的关键字前是小写
# 字母，非字母数字边界不成立，整段漏脱敏（Issue #2231）；补一条「小写→大写」
# 转折边界。转折比较必须区分大小写，否则 IGNORECASE 会把任意字母都当成转折，
# 等于取消边界。
_ASCII_KEY_BOUNDARY = r"(?:(?<![A-Za-z0-9])|(?-i:(?<=[a-z])(?=[A-Z])))"
_SENSITIVE_TEXT_PATTERNS = tuple(
	re.compile(pattern, re.IGNORECASE)
	for pattern in (
		# Authorization 的方案名（Basic / Token / Digest / Bearer）属于凭据的一部分，
		# 只替换键后的值时会把真正的密钥留在文本里（Issue #1663）。
		# 标准 `Set-Cookie` / `Set-Cookie2` 只遮第一个 cookie-pair（段内含 `=`），
		# 后续 `Path=/` / `Domain=...` / `HttpOnly` / `Secure` / `Max-Age=...` /
		# `SameSite=...` / `Expires=...` 这类属性即使含 `=` 也保留可读。单列一条
		# 并排在下面的通用 cookie 规则之前，否则通用规则的多段续段会连属性一起吞掉。
		rf"{_ASCII_KEY_BOUNDARY}(?P<key>set-cookie2?)(?P<quote>[\"']?)(?P<sep>\s*[:=]\s*)(?P<value>[^\s,;{_TEXT_VALUE_TERMINATORS}]*=[^\s,;{_TEXT_VALUE_TERMINATORS}]*)",
		# Cookie 头是多段 `a=b; c=d`：停在第一个分号会把后续段落的明文留在
		# 文本里（Issue #1899）。续段只接受 `name=value`（要求含 `=`）：`cookie=…;
		# <key>: <value>` 里 ASCII 冒号的键名 `x-api-key:` 不再被当作 cookie 段吞掉、
		# 让后续真实值成为无键孤儿漏遮；`; Path=/` 这类 Set-Cookie 属性也不进入。
		# 空格后的 `key=value` 同样不当作续段——那通常是另一个独立字段，由通用规则
		# 分别脱敏。
		rf"{_ASCII_KEY_BOUNDARY}(?P<key>cookie)(?P<quote>[\"']?)(?P<sep>\s*[:=]\s*)(?P<value>[^\s,;={_TEXT_VALUE_TERMINATORS}]+=[^\s,;{_TEXT_VALUE_TERMINATORS}]*(?:\s*[;,]\s*[^\s,;={_TEXT_VALUE_TERMINATORS}]+=[^\s,;{_TEXT_VALUE_TERMINATORS}]*)*)",
		rf"{_ASCII_KEY_BOUNDARY}(?P<key>authorization)(?P<quote>[\"']?)(?P<sep>\s*[:=]\s*)(?P<scheme>(?:bearer|basic|digest|token)\s+)?(?P<value>[^{_TEXT_VALUE_TERMINATORS}]+)",
		# BOSS 的 stoken 查询参数名是 `__zp_stoken__`：通用 `stoken` 规则要求键后
		# 直接是分隔符，双下划线让它整个漏过（Issue #2157）。单列一条，键名原样回填。
		rf"{_ASCII_KEY_BOUNDARY}(?P<key>__zp_stoken__)(?P<quote>[\"']?)(?P<sep>\s*[:=]\s*)(?P<value>[^{_TEXT_VALUE_TERMINATORS}]+)",
		# BOSS 主会话 Cookie 名是 wt2 / at，不含 cookie / token 关键词，通用规则
		# 匹配不到；登录链路的底层异常会带 `wt2=...` / `at=...` 明文（Issue #2337）。
		# `at` 只认「非字母数字下划线前导」：`_ASCII_KEY_BOUNDARY` 的小写→大写转折
		# 分支会让 `created_at=` / `updated_at=` 的 `at` 段命中，时间戳被遮成
		# `created_[REDACTED]`；`that=` / `format=` 等常用词同理。复合键不再命中，
		# 独立的 `at=abc`（BOSS 主 Cookie）仍在行首 / 空白 / 分隔符后正常遮掉。
		rf"{_ASCII_KEY_BOUNDARY}(?P<key>wt2)(?P<quote>[\"']?)(?P<sep>\s*[:=]\s*)(?P<value>[^{_TEXT_VALUE_TERMINATORS}]+)",
		rf"(?<![A-Za-z0-9_])(?P<key>at)(?P<quote>[\"']?)(?P<sep>\s*[:=]\s*)(?P<value>[^{_TEXT_VALUE_TERMINATORS}]+)",
		# BOSS 招聘者会话 Cookie 名是 bst / wbg / zp_at，不含 cookie / token 关键词，
		# 通用规则匹配不到；招聘者登录链路的底层异常会带这三者明文（Issue #3594）。
		# `zp_at` 用 `_ASCII_KEY_BOUNDARY`（同 wt2）：其 `_` 前导使小写→大写转折分支
		# 不成立，`at` 规则不会把 `zp_at=` 遮成 `zp_[REDACTED]`，两规则互不冲突；
		# 键名 `zp_at` 原样回填。`bst` / `wbg` 是短键名，`_ASCII_KEY_BOUNDARY` 的
		# camelCase 分支会让 `xBst=` / `myBst=` / `myWbg=` 的尾段命中，故改用全 ASCII
		# 边界 `(?<![A-Za-z0-9_])`（同 `at`）：`boost=` / `debug=` / `weight=` /
		# `best=` / `robust=` / `my_wbg=` 等常用词不再误伤，独立的 `bst=abc` 仍遮。
		rf"{_ASCII_KEY_BOUNDARY}(?P<key>zp_at)(?P<quote>[\"']?)(?P<sep>\s*[:=]\s*)(?P<value>[^{_TEXT_VALUE_TERMINATORS}]+)",
		rf"(?<![A-Za-z0-9_])(?P<key>bst|wbg)(?P<quote>[\"']?)(?P<sep>\s*[:=]\s*)(?P<value>[^{_TEXT_VALUE_TERMINATORS}]+)",
		rf"{_ASCII_KEY_BOUNDARY}(?P<key>api[_-]?key|authorization|cookie|credential|password|passwd|secret|session(?:[_-]?id)?|stoken|token)(?P<quote>[\"']?)(?P<sep>\s*[:=]\s*)(?P<value>[^{_TEXT_VALUE_TERMINATORS}]+)",
		rf"{_ASCII_KEY_BOUNDARY}(?P<key>bearer)(?P<quote>)(?P<sep>\s+)(?P<value>[^{_TEXT_VALUE_TERMINATORS}]+)",
	)
)

#: 已知厂商密钥前缀的裸密钥兜底：上面的规则只认 ``key=value`` 形态，服务端
#: 回显、dict repr、URL query 里的明文密钥（JWT、GitHub / Slack / AWS / Google /
#: GitLab / OpenAI 项目键等）不带键名，一律漏过。这一层只匹配厂商唯一前缀
#: （`AKIA` / `AIza` 这类固定骨架 + 固定长度字符集），零启发式、零误伤；
#: 高熵裸密钥启发式不做——会误伤 git sha / UUID / MD5。
#: 遮蔽口径与 ``ai/service.py`` 的 ``mask_secret_like`` 一致：带 `-` / `_`
#: 前缀的只遮尾段（保留品牌前缀骨架），JWT 整段遮成 ``[REDACTED]``。
#: 尾部字符集不含 `=`，query 位 `key=eyJ...==` 的 padding 自动留在匹配之外。
_KNOWN_SECRET_PATTERNS = (
	# JWT 三段：`eyJ<header>.<payload>.<signature>`，各段都是 base64url。
	# 整段遮掉；两段短片段（`eyJhbGciOi`）长度不足，不算真密钥。
	re.compile(r"(?P<jwt>eyJ[\w-]{4,}\.[\w-]{4,}\.[\w-]{4,})"),
	# OpenAI 项目键 / OpenRouter：前缀本身即骨架，遮尾段。
	re.compile(r"(?<![A-Za-z0-9_-])(?P<prefix>sk-proj-|rk-proj-|ak-proj-|sk-or-v1-)(?P<tail>[\w.-]+)"),
	# legacy `sk-` / `ak-` / `rk-`：尾段至少 20 位，避免吃掉普通连字符词。
	re.compile(r"(?P<prefix>(?<![A-Za-z0-9_-])(?:sk|ak|rk)-)(?P<tail>[\w.-]{20,})"),
	# GitHub token（classic / oauth / user-to-server / server / refresh）。
	re.compile(r"(?<![A-Za-z0-9_-])(?P<prefix>ghp_|gho_|ghu_|ghs_|ghr_)(?P<tail>[\w]{20,})"),
	# Slack token（bot / app / user / legacy）：`-` 之后 10 位以上。
	re.compile(r"(?<![A-Za-z0-9_-])(?P<prefix>xox[baprs]-)(?P<tail>[\w-]{10,})"),
	# AWS Access Key ID：`AKIA` + 16 位大写字母数字。
	re.compile(r"(?P<secret>AKIA[A-Z0-9]{16})(?![A-Z0-9])"),
	# Google OAuth access token：`ya29.` + 尾段。
	re.compile(r"(?P<secret>ya29\.[\w.-]+)"),
	# GitLab PAT：`glpat-` + 20 位。
	re.compile(r"(?<![A-Za-z0-9_-])(?P<prefix>glpat-)(?P<tail>[\w-]{20,})"),
	# Google API key：`AIza` + 30 位以上 base64url 字符（常见形态共 39 位）。
	re.compile(r"(?P<secret>AIza[\w-]{30,})(?![\w-])"),
)


def _mask_known_secret(match: re.Match[str]) -> str:
	prefix = match.groupdict().get("prefix")
	if prefix:
		return f"{prefix}***"
	return _REDACTED


def _redact_known_secrets(text: str) -> str:
	for pattern in _KNOWN_SECRET_PATTERNS:
		text = pattern.sub(_mask_known_secret, text)
	return text

#: ``--token SECRET`` 这类空格分隔的命令行参数不满足 ``key=value`` 形态，
#: 上面的通用规则匹配不到；恢复命令和向导 next_action 可以原样照抄，真实密钥
#: 同样不能出现在终端、截图、日志或 JSON 信封里。
_CLI_SECRET_ARGUMENT = re.compile(
	r"(?P<flag>--(?:api[-_]?key|token|stoken|password|passwd|secret|session(?:[-_]?id)?|cookie))"
	r"(?P<sep>\s+)"
	r"(?P<value>[^\s,;，。、；：（）「」『』【】《》！？…—]+)",
	re.IGNORECASE,
)


def _redact_cli_secret_arguments(text: str) -> str:
	def mask(match: re.Match[str]) -> str:
		value = match.group("value")
		if value.startswith("<") and value.endswith(">"):
			# 恢复文案里的 --api-key <key> 是占位符，不是需要掩码的真实凭据。
			return match.group(0)
		return f"{match.group('flag')}{match.group('sep')}[REDACTED]"

	return _CLI_SECRET_ARGUMENT.sub(mask, text)


#: 通用出口的 PII 兜底：邮箱与大陆手机号不在 ``_SENSITIVE_KEY_PARTS`` 里，
#: 错误 details、自由文本和 Logger 都会原样带出（Issue #3563）。这里只按值
#: 形态匹配，不依赖键名，避免把 ``name`` / ``email`` 这类正常业务键加进
#: 凭据列表后误伤职位、联系人等字段。
#:
#: 邮箱：``local@domain.tld``，域名至少含一个点，且每个标签以字母开头、TLD
#: 为 2–24 位字母。三条约束分别挡掉 ``user@host``（SSH/git 无点主机）、
#: ``package@1.2.3`` / ``node@v18.0.0``（版本号点段以数字或非字母 TLD 结尾）
#: 和 ``bundle@2x.png``（``@2x`` 视网膜资源，标签以数字开头）。``git@github.com``
#: 这类 VCS 远端账号不是个人邮箱，保留原样；同形态的个人邮箱仍会遮蔽。
#: 边界排除 ``@`` / 邮箱字符，允许多段路径（``/`` 或 ``\``）后的邮箱命中；
#: 路径分隔符本身不进入匹配，遮蔽后仍保留原路径结构。普通 URL 路径由更早
#: 的 URL 脱敏与下面测试矩阵的误报样例守住，避免把 ``/@me`` 等路径段当邮箱。
_EMAIL_ADDRESS = re.compile(
	r"(?<![A-Za-z0-9._%+\-@])"
	r"[A-Za-z0-9._%+\-]+"
	r"@"
	r"(?:[A-Za-z][A-Za-z0-9\-]{0,62}\.)+"
	r"[A-Za-z]{2,24}"
	r"(?![A-Za-z0-9\-@])"
)
#: VCS 服务账号的 scp/ssh 远端（``git@github.com:org/repo``）不是个人邮箱。
_VCS_REMOTE_LOCAL_PARTS = frozenset({"git", "hg", "svn"})
#: 大陆手机号：11 位 ``1[3-9]`` 开头，可带 ``+86`` 与空格/连字符分组。
#: 前后都要求非数字或字母边界：``1[3-9]\d{9}`` 只是更长数字串的一段时
#: （13 位毫秒时间戳、订单号、hash）不命中；10 位秒级时间戳也不满足位数。
#: 分隔符含半角/全角空格与常见连字符，避免中文排版下漏遮。
_CN_MOBILE = re.compile(
	r"(?<![0-9A-Za-z])"
	r"(?:\+?86[ \t\u00a0\u3000\-\u2010-\u2015]?)?"
	r"1[3-9][0-9]"
	r"(?:[ \t\u00a0\u3000\-\u2010-\u2015]?[0-9]{4}){2}"
	r"(?![0-9])"
)


def _redact_personal_data(text: str) -> str:
	"""Mask email addresses and mainland mobile numbers in free-form text."""

	def mask_email(match: re.Match[str]) -> str:
		local_part = match.group(0).split("@", 1)[0].lower()
		if local_part in _VCS_REMOTE_LOCAL_PARTS:
			return match.group(0)
		return _REDACTED

	return _CN_MOBILE.sub(_REDACTED, _EMAIL_ADDRESS.sub(mask_email, text))


def _is_error_code_metadata(value: Any, path: SchemaPath = ()) -> bool:
	"""Schema error-code metadata is public even when the code contains TOKEN.

	只对 ``SCHEMA_DATA["error_codes"][<code>]`` 这一层生效：形状启发式（恰好只含
	message / recoverable / recovery_action 三个键）在任意嵌套位置都会让键名含
	token / cookie 的子树整体跳过键名遮盖，只要值恰好长得像错误码元数据
	（Issue #2049）。
	"""
	if len(path) < 2 or path[-2] != "error_codes":
		return False
	if not isinstance(value, dict):
		return False
	keys = set(value)
	return {"message", "recoverable", "recovery_action"}.issubset(keys) and keys.issubset({
		"message",
		"recoverable",
		"recovery_action",
	})


_FILESYSTEM_ERROR_TYPES: tuple[type[OSError], ...] = (
	FileNotFoundError,
	PermissionError,
	FileExistsError,
	IsADirectoryError,
	NotADirectoryError,
)
# fd 级写入（write / flush / fsync）失败时异常不带 filename：磁盘满、配额耗尽、
# 设备 I/O 错误只可能来自本地文件系统，兜成可重试的 NETWORK_ERROR 会让 Agent
# 无限重试同一条命令（Issue #1400）。Windows 的 errno 模块不一定定义 EDQUOT。
# EINVAL 同理由本地序列化失败构造（json_files 的深嵌套 / 超长整数，异常不带
# filename）：项目内其余 EINVAL 都带目标路径，已由上面的 filename 分支覆盖；
# 不在这条兜住会让确定性的本地失败被报成可重试网络错误（Issue #2078）。
_LOCAL_IO_ERRNOS: frozenset[int] = frozenset(
	code for code in (errno.ENOSPC, errno.EIO, errno.EINVAL, getattr(errno, "EDQUOT", None)) if code is not None
)


def is_local_io_error(exc: BaseException) -> bool:
	"""判断异常来自本地文件系统，还是套接字层。

	`OSError` 同时覆盖文件和网络：`ConnectionError` / `TimeoutError` / `socket.gaierror`
	/ `ssl.SSLError` 是网络问题，重试有意义；`open()` / `os.makedirs()` 抛出的
	`PermissionError` / `IsADirectoryError` 等带 `filename`，重试同一条命令只会再失败一次。
	"""
	if not isinstance(exc, OSError) or isinstance(exc, (ConnectionError, TimeoutError)):
		return False
	if isinstance(exc, _FILESYSTEM_ERROR_TYPES) or getattr(exc, "filename", None) is not None:
		return True
	return exc.errno in _LOCAL_IO_ERRNOS


def local_io_error_reason(exc: BaseException) -> str:
	"""Return a stable local-I/O reason without exposing an exception filename."""
	if not isinstance(exc, OSError):
		return "本地文件系统错误"
	raw = str(getattr(exc, "strerror", "") or "")
	lowered = raw.casefold()
	if "salt" in lowered:
		return "salt 路径状态异常"
	if "符号链接" in raw or "symbolic link" in lowered:
		return "符号链接路径不可用"
	if "no space" in lowered or "quota" in lowered:
		return "No space left on device"
	if exc.errno in {errno.EACCES, errno.EPERM}:
		return "Permission denied"
	if exc.errno == errno.ENOENT:
		return "No such file or directory"
	if exc.errno == errno.EISDIR:
		return "Is a directory"
	if exc.errno == getattr(errno, "ELOOP", -1):
		return "Too many levels of symbolic links"
	return "本地文件系统错误"


def redact_sensitive(value: Any) -> Any:
	"""Return a JSON-safe copy with credential-like fields redacted."""
	return _redact_sensitive(value, {}, (), 0)


def _redact_sensitive(
	value: Any,
	schema_parameters: SchemaParameterPaths,
	path: SchemaPath,
	depth: int,
) -> Any:
	if depth >= _MAX_REDACTION_DEPTH:
		# 超限子树不再展开：既避免递归爆栈，也避免把深处的凭据逐层带到信封里。
		return _REDACTED
	if isinstance(value, dict):
		redacted: dict[Any, Any] = {}
		parameter_name = schema_parameters.get(path, "").lower().replace("-", "_")
		sensitive_parameter = any(part in parameter_name for part in _SENSITIVE_KEY_PARTS)
		for key, item in value.items():
			try:
				key_text = str(key).lower()
			except ValueError:
				# 十进制位数超上限的整数键在 str() 就抛 ValueError；这里按空键名
				# 处理，交给序列化兜底产出七键信封（Issue #1897）。
				key_text = ""
			item_path = (*path, key)
			if sensitive_parameter and key_text in _SCHEMA_VALUE_FIELDS and not isinstance(item, _NON_CREDENTIAL_TYPES):
				redacted[key] = _REDACTED
			elif item_path in schema_parameters or _is_error_code_metadata(item, item_path) or key_text in _PUBLIC_METADATA_KEYS:
				redacted[key] = _redact_sensitive(item, schema_parameters, item_path, depth + 1)
			elif any(part in key_text for part in _SENSITIVE_KEY_PARTS) and not isinstance(item, _NON_CREDENTIAL_TYPES):
				redacted[key] = _REDACTED
			else:
				redacted[key] = _redact_sensitive(item, schema_parameters, item_path, depth + 1)
		return redacted
	if isinstance(value, list):
		return [_redact_sensitive(item, schema_parameters, (*path, index), depth + 1) for index, item in enumerate(value)]
	if isinstance(value, tuple):
		return [_redact_sensitive(item, schema_parameters, (*path, index), depth + 1) for index, item in enumerate(value)]
	if isinstance(value, str):
		return redact_sensitive_text(value)
	return value


#: URL 的 userinfo 口令（`scheme://user:password@host`）：没有 `key=value` 形态，
#: 键名规则与上面的文本规则都不命中，带 Basic Auth 的代理地址会把口令原样回显
#: 进信封（Issue #1779）。口令里可能出现未编码的 `@` / `/`，因此先取候选项再用
#: 最后一个 `@` 切出主机，并要求主机像域名 / `host:port` / localhost / IPv6，
#: 这样 `http://host:8080/a@b` 的路径 `@` 不会被当成 userinfo（Issue #3265）。
_URL_USERINFO = re.compile(r"(?P<prefix>[A-Za-z][A-Za-z0-9+.\-]*://[^\s:/@]*:)(?P<userinfo>[^\s]*)")
_HOST_AFTER_USERINFO = re.compile(
	r"(?:(?:[A-Za-z0-9][A-Za-z0-9\-]*\.)+[A-Za-z0-9\-]+(?::[0-9]+)?"
	r"|[A-Za-z0-9][A-Za-z0-9\-]*:[0-9]+"
	r"|localhost(?::[0-9]+)?"
	r"|\[[0-9A-Fa-f:.]+(?:%25[A-Za-z0-9._~-]+)?\](?::[0-9]+)?)(?![\w.\-:])"
)
# 简单口令沿用原有宽松主机口径（如 https://user:pass@host/p）；只有口令本身
# 含 @ / / 时才要求上面的严格主机，避免把 URL 路径里的 @ 当成 userinfo。
_LOOSE_HOST_AFTER_USERINFO = re.compile(
	r"(?:[A-Za-z0-9][A-Za-z0-9.\-]*(?::[0-9]+)?|\[[0-9A-Fa-f:.]+(?:%25[A-Za-z0-9._~-]+)?\](?::[0-9]+)?)(?![\w.\-:])"
)
_IDNA_LABEL = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?$")


def _loose_host_after_userinfo_matches(host: str) -> bool:
	authority, separator, _ = host.partition("/")
	if not separator:
		authority, separator, _ = host.partition("?")
	if not separator:
		authority, separator, _ = host.partition("#")
	if not authority or "@" in authority:
		return False
	if _LOOSE_HOST_AFTER_USERINFO.match(authority) is not None:
		return True
	if any(char in authority for char in "[]\\") or authority.count(":") > 1:
		return False
	name, separator, port = authority.partition(":")
	if separator and (not port.isascii() or not port.isdigit() or len(port) > 5 or int(port) > 65535):
		return False
	if not name:
		return False
	try:
		ascii_name = name.encode("idna").decode("ascii")
	except UnicodeError:
		return False
	return all(_IDNA_LABEL.fullmatch(label) for label in ascii_name.split("."))


def _redact_url_userinfo(match: re.Match[str]) -> str:
	userinfo = match.group("userinfo")
	for at in (position for position, char in enumerate(userinfo) if char == "@"):
		if at <= 0:
			continue
		password, host = userinfo[:at], userinfo[at + 1:]
		if "/" in password or "@" in password:
			# 多 @ 的单标签主机仍按 userinfo 处理；含 / 时必须能确认是域名 / 端口。
			if _HOST_AFTER_USERINFO.match(host) is None and not (
				"@" in password and _loose_host_after_userinfo_matches(host)
			):
				continue
		elif not _loose_host_after_userinfo_matches(host):
			continue
		return f"{match.group('prefix')}{_REDACTED}@{host}"
	return match.group(0)


#: 没有冒号的 userinfo（`scheme://token@host`）：凭据当用户名、没有口令段，
#: 上面的正则要求 `user:` 形态因此漏掉（Issue #3389）。主机仍走宽松校验，
#: 避免把路径里的 `@` 误当 userinfo。
_URL_TOKEN_USERINFO = re.compile(
	r"(?P<prefix>[A-Za-z][A-Za-z0-9+.\-]*://)(?P<userinfo>[^\s:/@]+@[^\s]+)"
)


def _redact_token_userinfo(match: re.Match[str]) -> str:
	userinfo = match.group("userinfo")
	authority_end = len(userinfo)
	for marker in "/?#":
		position = userinfo.find(marker)
		if position >= 0:
			authority_end = min(authority_end, position)
	at = userinfo[:authority_end].rfind("@")
	host = userinfo[at + 1:]
	if at <= 0 or not _loose_host_after_userinfo_matches(host):
		return match.group(0)
	return f"{match.group('prefix')}{_REDACTED}@{host}"


def redact_sensitive_text(message: str) -> str:
	"""Redact credential-like values embedded in free-form text."""
	redacted = _URL_USERINFO.sub(_redact_url_userinfo, message)
	redacted = _URL_TOKEN_USERINFO.sub(_redact_token_userinfo, redacted)
	for pattern in _SENSITIVE_TEXT_PATTERNS:
		redacted = pattern.sub(r"\g<key>\g<quote>\g<sep>[REDACTED]", redacted)
	# PII 兜底放在凭据规则之后：``xxx@host`` 若已作为 URL userinfo 口令被遮蔽，
	# 这里看到的是 ``[REDACTED]``，不会把遮蔽结果再当邮箱重遮。之后再做命令行
	# 凭据参数脱敏，覆盖 ``--token`` 这类裸空格形态。
	redacted = _redact_personal_data(redacted)
	redacted = _redact_cli_secret_arguments(redacted)
	# 已知密钥形态（JWT / OpenAI / GitHub 等）放最后兜底，覆盖前两步遗留的裸密钥。
	return _redact_known_secrets(redacted)


#: ``json.dumps`` 对整数做十进制转换时受 ``sys.get_int_max_str_digits()`` 限制
#: （Python 3.11+ 默认 4300 位）。bit_length <= 14284 的整数一定小于
#: ``2**14284 < 10**4300``，最多 4300 位；bit_length 14285 起可能已是 4301 位，
#: 但也可能是合法的 4300 位整数（``10**4300 - 1``）。快路径先放行，超过阈值
#: 时实际调用 ``str()`` 判定，不能静默丢弃可序列化的值（Issue #3252）。
_MAX_SAFE_INT_BITS = 14284


def _json_safe_int(value: int) -> int | None:
	"""保留可转成十进制文本的整数；只有实际转换失败时才归 null。"""
	if value.bit_length() <= _MAX_SAFE_INT_BITS:
		return value
	try:
		str(value)
	except ValueError:
		return None
	return value


def json_safe_value(value: Any) -> Any:
	"""递归归一 JSON 出口无法严格表示的值（Issue #1391）。

	``json.dumps`` 默认 ``allow_nan=True``，会把 NaN / ±Infinity 写成同名裸字面量；
	RFC 8259 不接受这些字面量，Node ``JSON.parse`` 与 ``parse_constant`` 校验的严格
	解析器都会拒绝整份输出。归一策略：

	- 非有限浮点 → ``None``（与信封里「无值」的既有语义一致）；
	- 十进制位数超过 4300 位的整数 → ``None``：这类值在 Python 里无法转成字符串，
	  ``json.dumps`` 会抛 ValueError，保留数字形态就不可能输出合法 JSON；
	- dict 的键原样保留（调用方本应传字符串键；非有限浮点键由出口的最后防线兜底）；
	- tuple / list 统一输出 list，与 ``json.dumps`` 原本的数组语义一致；
	- 其余值（str / bool / None / 正常范围 int / 其他类型）原样返回，是否可序列化
	  仍交给 ``json.dumps`` 判定。

	正常值不受影响：``2**63`` 之类的大整数、有限浮点都按原值输出。
	"""
	if isinstance(value, float):
		return value if math.isfinite(value) else None
	# bool 是 int 子类，先于 int 分支返回，避免把 True/False 当数值处理。
	if isinstance(value, bool) or value is None or isinstance(value, str):
		return value
	if isinstance(value, int):
		return _json_safe_int(value)
	if isinstance(value, dict):
		return {key: json_safe_value(item) for key, item in value.items()}
	if isinstance(value, list):
		return [json_safe_value(item) for item in value]
	if isinstance(value, tuple):
		return [json_safe_value(item) for item in value]
	return value


_SafetyMarkers = tuple[tuple[str, bool], ...]


def serialization_safety_markers(details: Any, *, code: Any = None) -> _SafetyMarkers:
	"""保护复制边界，冻结登记表默认与严格布尔覆盖；不推断请求结果。"""
	markers: dict[str, bool] = {}
	spec = ERROR_CODES.get(code, {}) if type(code) is str else {}
	if spec.get("replay_safe") is False:
		markers["replay_safe"] = False
		if spec.get("outcome_unknown") is True:
			markers["outcome_unknown"] = True
	if isinstance(details, dict):
		# 只取白名单键，不遍历业务数据，也不调用子类的 get。
		for key in ("outcome_unknown", "replay_safe", "request_sent"):
			value = dict.get(details, key)
			if type(value) is bool:
				markers[key] = value
	return tuple(markers.items())


def serialization_failure_envelope(
	command: Any = None, *, safety_markers: _SafetyMarkers = (), identity: WireIdentity | None = None,
) -> dict[str, Any]:
	"""构造不含调用方数据、必然可严格序列化的错误信封。

	作为两个出口（CLI stdout / MCP 工具结果）的最后防线：归一之后仍可能有无法写成
	严格 JSON 的值（例如 NaN 作为 dict 键、bytes、循环引用）。此时报
	``INTERNAL_ERROR``，而不是让 ValueError / TypeError 穿出出口——CLI 会在
	stdout 留下非法 JSON，MCP server 则可能整个退出。
	"""
	spec = ERROR_CODES.get("INTERNAL_ERROR", {})
	error: dict[str, Any] = {
		"code": "INTERNAL_ERROR",
		"message": "输出序列化失败：结果中含有无法写成严格 JSON 的值",
		"recoverable": bool(spec.get("recoverable", False)),
		"recovery_action": "不要直接重试原操作；先核对原操作结果和本地记录，再排查输出序列化失败",
	}
	if safety_markers:
		error["details"] = dict(safety_markers)
	return {
		"ok": False,
		"schema_version": SCHEMA_VERSION,
		"command": output_identity(identity).name,
		"data": None,
		"pagination": None,
		"error": error,
		"hints": None,
	}


def _stdout_encoding() -> str:
	"""stdout 的实际编码；取不到时按 UTF-8（Issue #2213）。"""
	encoding = getattr(sys.stdout, "encoding", None)
	return encoding if isinstance(encoding, str) and encoding else "utf-8"


def _dumps_strict_envelope(
	payload: dict[str, Any], *, safety_markers: _SafetyMarkers = (), identity: WireIdentity | None = None,
) -> tuple[str, bool]:
	"""按严格 JSON 序列化信封；必要时归一，最后防线返回固定错误信封。

	第二个返回值表示是否走到了最后防线（``ok=false`` 的兜底信封）。成功出口
	据此设置失败退出码，``exit 0 ⇔ ok=true`` 的契约在最后防线也成立
	（Issue #2053）。
	"""

	def dump(ensure_ascii: bool) -> str:
		return json.dumps(payload, ensure_ascii=ensure_ascii, allow_nan=False)

	try:
		# 快路径：正常信封输出与修复前逐字节一致，且不为深层合法结构多走一遍递归。
		text = dump(False)
		# stdout 不一定是 UTF-8：中文 Windows 的 cp936 重定向下，emoji 等字符
		# 写不出去会让整条命令丢掉信封（Issue #2213）。改用以 \uXXXX 转义的
		# ASCII 输出，仍是合法 JSON，任何 ASCII 兼容编码都能写出；孤立代理
		# 字符（Issue #1294）同样被这条路径覆盖。
		try:
			text.encode(_stdout_encoding())
		except (UnicodeEncodeError, LookupError):
			text = dump(True)
		return text, False
	except (TypeError, ValueError, RecursionError):
		pass
	try:
		text = json.dumps(json_safe_value(payload), ensure_ascii=False, allow_nan=False)
		try:
			text.encode(_stdout_encoding())
		except (UnicodeEncodeError, LookupError):
			text = json.dumps(json_safe_value(payload), ensure_ascii=True, allow_nan=False)
		return text, False
	except (TypeError, ValueError, RecursionError):
		# 归一后仍无法严格序列化（NaN 键、bytes、循环引用等）：返回固定错误信封。
		command = payload.get("command") if isinstance(payload, dict) else None
		return json.dumps(
			serialization_failure_envelope(command, safety_markers=safety_markers, identity=identity),
			ensure_ascii=True, allow_nan=False,
		), True


def _encode_stdout_text(text: str) -> str:
	"""把序列化结果转成一定能按 UTF-8 写出的文本。"""
	return text.encode("utf-8", "backslashreplace").decode("utf-8")


def _dumps_envelope(
	payload: dict[str, Any], *, safety_markers: _SafetyMarkers = (), identity: WireIdentity | None = None,
) -> tuple[str, bool]:
	"""序列化信封并保证结果一定能按 UTF-8 写出（Issue #1294）。

孤立代理字符（平台字段或本地坏文件里的 ``\\udcff`` / ``\\ud800``）会让
``json.dumps(..., ensure_ascii=False)`` 产出无法编码的 str，``click.echo``
写 stdout 时抛 UnicodeEncodeError，命令丢掉整个信封。``backslashreplace``
把它转成 JSON 合法的 ``\\udcff`` 转义，解析出的值不变，stdout 始终可读。

``allow_nan=False`` 是严格 JSON 的最后防线（Issue #1391）：NaN / ±Infinity /
超长整数先经 :func:`json_safe_value` 归一为 ``null``，归一后仍无法序列化时
输出固定的 ``INTERNAL_ERROR`` 信封，异常不会穿出 stdout 边界。第二个返回值
透传「是否走了兜底」（Issue #2053）。
	"""
	text, fallback = _dumps_strict_envelope(payload, safety_markers=safety_markers, identity=identity)
	return _encode_stdout_text(text), fallback


def _success_envelope(
	command: str,
	data: Any,
	*,
	pagination: dict[str, Any] | None = None,
	hints: dict[str, Any] | None = None,
	schema_parameter_paths: SchemaParameterPaths | None = None,
	identity: WireIdentity | None = None,
) -> tuple[str, bool]:
	"""构造成功信封；第二个返回值表示是否退化成固定错误信封（Issue #2053）。"""
	identity = output_identity(identity)
	if identity.kind != "operation":
		return envelope_error(
			command, code="INTERNAL_ERROR", message="缺少操作身份：成功输出需要已校验的完整操作身份",
			recoverable=False, recovery_action="从真实 CLI 调用建立作用域，或显式传入已校验的 identity", identity=identity,
		), True
	# 只有 schema 命令从内置目录显式声明的参数路径可保留元数据。
	# 任意业务字典自称 type=object 不能获得豁免，参数默认值/示例仍按敏感名称脱敏。
	public_parameters = (schema_parameter_paths or {}) if command == "schema" else {}
	try:
		return _dumps_envelope(
			{
				"ok": True,
				"schema_version": SCHEMA_VERSION,
				"command": identity.name,
				"data": _redact_sensitive(data, public_parameters, (), 0),
				"pagination": redact_sensitive(pagination),
				"error": None,
				"hints": redact_sensitive(hints),
			},
			identity=identity,
		)
	except (RecursionError, ValueError, TypeError):
		# 脱敏阶段仍可能因容器自身深度、调用方构造的异常结构或无法 str() 的
		# 键爆栈 / 抛错；stdout 必须保留七键信封，不能只留空文本
		# （Issue #1474 #1897）。
		return _dumps_envelope(serialization_failure_envelope(command, identity=identity), identity=identity)[0], True


def envelope_success(
	command: str,
	data: Any,
	*,
	pagination: dict[str, Any] | None = None,
	hints: dict[str, Any] | None = None,
	schema_parameter_paths: SchemaParameterPaths | None = None,
	identity: WireIdentity | None = None,
) -> str:
	return _success_envelope(
		command,
		data,
		pagination=pagination,
		hints=hints,
		schema_parameter_paths=schema_parameter_paths,
		identity=identity,
	)[0]


def envelope_error(
	command: str,
	*,
	code: str,
	message: str,
	recoverable: bool | None = None,
	recovery_action: str | None = None,
	details: dict[str, Any] | None = None,
	hints: dict[str, Any] | None = None,
	data: Any = None,
	identity: WireIdentity | None = None,
) -> str:
	identity = output_identity(identity)
	# ``data`` 默认 None（绝大多数错误没有可带回的结果）；批量删除这类
	# 「部分完成」失败必须让调用方看到已完成 / 失败项（Issue #1497），
	# 但仍保持七键信封不变。
	# 调用方未显式给出时按错误码登记表补齐，保证信封元数据与 schema 真源一致。
	# None 表示「未声明」，显式 False 仍表示不可恢复，不会被登记表覆盖。
	spec = ERROR_CODES.get(code, {})
	if recoverable is None:
		recoverable = bool(spec.get("recoverable", False))
	if recovery_action is None:
		recovery_action = spec.get("recovery_action")
	# 登记表声明 ``replay_safe: false`` 的码表示「禁止自动重发」，Agent 必须能从
	# ``error.details`` 读到与文案一致的判定，而不是只看到 ``sent: null``（Issue #988）。
	# ``outcome_unknown`` 只在登记表明确声明结果未知时补齐；``LOCAL_STATE_WRITE_FAILED``
	# 覆盖已确认成功、已证明未发出与结果未知三类路径，精确值由具体调用方给出并优先。
	implied: dict[str, Any] = {}
	if spec.get("replay_safe") is False:
		implied = {"replay_safe": False}
		if spec.get("outcome_unknown") is True:
			implied["outcome_unknown"] = True
		# 非映射 details（list / str 漂移）不能在这里抛 TypeError 穿出 stdout 边界：
		# 普通错误码的同类输入会落到下方 try 的 INTERNAL_ERROR 兜底，这里保持
		# 一致（Issue #2052）。但 details 缺省（None）时不能连 implied 一起丢掉：
		# 登记表要求的 ``replay_safe: false`` 是 Agent 判定「禁止自动重发」的唯一
		# 依据（Issue #990），必须始终出现在信封里。
		if isinstance(details, dict):
			details = {**implied, **details}
		elif details is None:
			details = implied
	# details 归一化失败时也保住登记表；输入读取留在下方受保护的复制边界。
	safety_markers = serialization_safety_markers(None, code=code)
	try:
		normalized_details = None
		if details is not None:
			# 保留既有 outcome 归一化行为，在任何脱敏/递归开始前冻结安全证据。
			normalized_details = dict(details)
			if normalized_details.get("outcome") == "unknown" and normalized_details.get("replay_safe") is False:
				normalized_details.setdefault("outcome_unknown", True)
			if "outcome_unknown" in normalized_details:
				marker = normalized_details["outcome_unknown"]
				normalized_details.setdefault("replay_safe", not marker if isinstance(marker, bool) else False)
			safety_markers = serialization_safety_markers(normalized_details, code=code)
		error = {
			"code": code,
			"message": redact_sensitive_text(message),
			"recoverable": recoverable,
			# 恢复指引可能内嵌 URL / 运行时字符串：与 message 同一脱敏契约，
			# TTY 分支早已遮盖（Issue #880），JSON 出口此前漏了（Issue #2050）。
			"recovery_action": (
				redact_sensitive_text(recovery_action) if isinstance(recovery_action, str) else recovery_action
			),
		}
		if normalized_details is not None:
			error["details"] = redact_sensitive(normalized_details)
		return _dumps_envelope(
			{
				"ok": False,
				"schema_version": SCHEMA_VERSION,
				"command": identity.name,
				# 部分完成的清理需要带回已完成项；其余错误保持 data=null。
				"data": None if data is None else redact_sensitive(data),
				"pagination": None,
				"error": error,
				"hints": redact_sensitive(hints),
			},
			safety_markers=safety_markers,
			identity=identity,
		)[0]
	except (RecursionError, ValueError, TypeError):
		# 与成功信封同理：details / hints 或错误码登记表结构过深、含无法 str()
		# 的键时也要保住七键信封，不能让异常穿出 stdout 边界（Issue #1474 #1897）。
		return _dumps_envelope(serialization_failure_envelope(command, safety_markers=safety_markers, identity=identity))[0]


def emit_success(command: str, data: Any, **kwargs: Any) -> None:
	text, degraded = _success_envelope(command, data, **kwargs)
	click.echo(text)
	if degraded:
		# 序列化兜底返回的是 ok=false 的 INTERNAL_ERROR 信封：成功出口也必须
		# 遵守「exit 0 ⇔ ok=true」，否则调用方会把输出失败当成命令成功
		# （Issue #2053）。
		sys.exit(exit_code_for_error("INTERNAL_ERROR"))


# ── 可选语义化退出码（--exit-codes sysexits）────────────────────────────
# 默认 envelope 模式保持「exit 0 ⇔ ok=true，exit 1 ⇔ ok=false」契约不变。
# 键必须存在于 schema/error_codes.ERROR_CODES（tests/test_exit_codes.py 守卫）；
# 未列出的错误码与未知码一律回退 1。刻意不用 66（空结果）：本项目空结果 = ok=true。
SYSEXITS_EXIT_CODES: dict[str, int] = {
	"INVALID_PARAM": 78,  # EX_CONFIG
	"EGRESS_CONTRADICTION": 78,  # EX_CONFIG
	"AUTH_REQUIRED": 77,  # EX_NOPERM
	"AUTH_EXPIRED": 77,
	"LOGIN_EXPIRED": 77,
	"TOKEN_REFRESH_FAILED": 77,
	"LOGIN_CREDENTIAL_EXTRACTION_FAILED": 77,
	"RATE_LIMITED": 75,  # EX_TEMPFAIL
	"REQUEST_BUDGET_EXHAUSTED": 75,
	"LOGIN_TIMEOUT": 75,
	"BROWSER_NAV_TIMEOUT": 75,
	"AI_TIMEOUT": 75,
	"WORKFLOW_TIMEOUT": 75,
	"WORKFLOW_BUSY": 75,
	"CRAWL_BUSY": 75,
	"ACCOUNT_RISK": 69,  # EX_UNAVAILABLE
	"ENVIRONMENT_RISK": 69,
	"ENVIRONMENT_RISK_LOCKED": 69,
	"LOGIN_RISK_CONTROL": 69,
	"NOT_SUPPORTED": 69,
	"PLATFORM_NOT_SUPPORTED": 69,
	"INTERNAL_ERROR": 70,  # EX_SOFTWARE
}
_EXIT_CODES_MODES = ("envelope", "sysexits")
_exit_codes_mode = "envelope"


def set_exit_codes_mode(mode: str) -> None:
	"""Set the process-wide exit-code style; unknown values fall back to envelope."""
	global _exit_codes_mode
	normalized = mode.strip().lower()
	_exit_codes_mode = normalized if normalized in _EXIT_CODES_MODES else "envelope"


def exit_code_for_error(code: str) -> int:
	"""Return the exit code for a failed command under the active mode."""
	if _exit_codes_mode == "sysexits":
		return SYSEXITS_EXIT_CODES.get(code, 1)
	return 1


def emit_error(command: str, **kwargs: Any) -> None:
	click.echo(envelope_error(command, **kwargs))
	sys.exit(exit_code_for_error(str(kwargs.get("code") or "")))


def write_document_stdout(text: str) -> None:
	"""把报表 / Markdown 等文档直出到 stdout（Issue #2213）。

	重定向与管道：按 UTF-8 字节写出，文件内容与 ``-o`` 写出的 UTF-8 文件一致，
	HTML 的 ``<meta charset="UTF-8">`` 不会与实际编码矛盾。终端：按 stdout 的
	实际编码归一后写出，避免中文 Windows（cp936）控制台因个别字符整条失败。

	平台文本里的 ESC / OSC / CSI 在出口统一剥离（Issue #3618）：tty 分支与
	重定向分支同口径，重定向后再 ``cat`` 不会触发终端注入；渲染服务（digest /
	chat / job 导出）已各自剥过，这里是纵深防御，重复剥离幂等。
	"""
	text = strip_control(text)
	stream = sys.stdout
	isatty = getattr(stream, "isatty", None)
	if callable(isatty) and isatty():
		stream.write(text.encode(_stdout_encoding(), "backslashreplace").decode(_stdout_encoding(), "replace"))
		stream.flush()
		return
	buffer = getattr(stream, "buffer", None)
	if buffer is not None:
		buffer.write(text.encode("utf-8", "backslashreplace"))
		buffer.flush()
		return
	stream.write(text.encode(_stdout_encoding(), "backslashreplace").decode(_stdout_encoding(), "replace"))
	stream.flush()


class Logger:
	def __init__(self, level: str = "error") -> None:
		self._threshold = _LEVEL_ORDER.get(level, 3)

	def _log(self, level: str, message: str) -> None:
		if _LEVEL_ORDER.get(level, 0) >= self._threshold:
			import datetime
			ts = datetime.datetime.now().strftime("%H:%M:%S")
			# message 经过脱敏与控制字符清洗的统一边界：token/cookie/secret 等
			# 键值对替换为 [REDACTED]，平台字段里的 ESC/OSC/CSI 也从 stderr 剥离，
			# 防止日志改写终端标题、清屏或伪造链接。薪资等私有数据不要拼进日志
			# （Issue #1394）；GitHub 默认设置不消费 `# codeql[...]` 内联抑制。
			print(f"[{level.upper()} {ts}] {strip_control(redact_sensitive_text(message))}", file=sys.stderr)

	def debug(self, message: str) -> None:
		self._log("debug", message)

	def info(self, message: str) -> None:
		self._log("info", message)

	def warning(self, message: str) -> None:
		self._log("warning", message)

	def error(self, message: str) -> None:
		self._log("error", message)
