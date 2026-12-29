"""浏览器通道共用的 URL 常量、回环校验与平台域名校验（api / auth / automation / doctor 共用的单一实现）。"""

import ipaddress
from urllib.parse import SplitResult, urlparse, urlsplit

DEFAULT_CDP_URL = "http://localhost:9222"

_ZHIPIN_HOST = "zhipin.com"
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "::1", "localhost"})
_DEFAULT_PORTS = {"http": 80, "https": 443, "ws": 80, "wss": 443}


def _normalize_host(host: str) -> str:
	if not isinstance(host, str):
		return ""
	normalized = host.lower()
	if normalized.endswith("."):
		normalized = normalized[:-1]
	if normalized.startswith("[") and normalized.endswith("]"):
		normalized = normalized[1:-1]
	return normalized


def is_loopback_host(host: str) -> bool:
	"""只接受字面量本机回环主机，拒绝 ``localhost.evil`` 这类子串陷阱。

	IPv4 / IPv6 统一交给 ``ipaddress`` 判定，于是 ``[0:0:0:0:0:0:0:1]`` 这类
	等价写法与 ``::1`` 同样被接受；域名仍只认字面量 ``localhost``，不做任何
	后缀或子串匹配。
	"""
	normalized = _normalize_host(host)
	if normalized in _LOOPBACK_HOSTS:
		return True
	if not normalized:
		return False
	try:
		return ipaddress.ip_address(normalized).is_loopback
	except ValueError:
		return False


def _parse_cdp_url(url: str, schemes: frozenset[str]) -> SplitResult | None:
	"""解析并校验 CDP 地址中与主机、凭据、端口有关的安全边界。"""
	if not isinstance(url, str) or not url:
		return None
	try:
		parsed = urlsplit(url)
		port = parsed.port
	except (TypeError, ValueError):
		return None
	if parsed.scheme not in schemes:
		return None
	# 空用户名（``http://@localhost``）同样属于 userinfo，不能因为值为空就放行。
	if parsed.username is not None or parsed.password is not None:
		return None
	if port == 0 or not is_loopback_host(parsed.hostname or ""):
		return None
	return parsed


def is_valid_cdp_http_url(url: str) -> bool:
	"""CDP HTTP base 必须是本机回环的 http(s) 地址且不含 userinfo。"""
	return _parse_cdp_url(url, frozenset({"http", "https"})) is not None


def is_valid_cdp_ws_url(url: str, expected_http_url: str | None = None) -> bool:
	"""CDP WebSocket 必须是回环 ws(s)；给出 base 时还须同 host、同 port，且 http↔ws / https↔wss。"""
	parsed_ws = _parse_cdp_url(url, frozenset({"ws", "wss"}))
	if parsed_ws is None:
		return False
	if expected_http_url is None:
		return True
	parsed_http = _parse_cdp_url(expected_http_url, frozenset({"http", "https"}))
	if parsed_http is None:
		return False
	ws_host = _normalize_host(parsed_ws.hostname or "")
	http_host = _normalize_host(parsed_http.hostname or "")
	expected_ws_scheme = "wss" if parsed_http.scheme == "https" else "ws"
	return (
		ws_host == http_host
		and parsed_ws.scheme == expected_ws_scheme
		and _effective_port(parsed_ws) == _effective_port(parsed_http)
	)


def safe_cdp_endpoint(url: str) -> str:
	"""日志与错误文案只保留调试端点的 scheme / host / port。"""
	try:
		parsed = urlparse(url)
		host = parsed.hostname
		if not host:
			return "<cdp-endpoint>"
		if ":" in host:
			host = f"[{host}]"
		port = f":{parsed.port}" if parsed.port is not None else ""
		return f"{parsed.scheme}://{host}{port}"
	except ValueError:
		return "<cdp-endpoint>"


def _effective_port(parsed: SplitResult) -> int | None:
	"""按 scheme 归一隐式默认端口，避免 443 与 80 都被当成 ``None`` 比较。"""
	if parsed.port is not None:
		return parsed.port
	return _DEFAULT_PORTS.get(parsed.scheme)


def _is_platform_url(url: str, expected_host: str) -> bool:
	"""精确 hostname 校验：只接受该 host 及其子域，拒绝子串陷阱。"""
	try:
		host = urlparse(url).hostname
	except ValueError:
		# 畸形 IPv6 / 括号等本地 URL 不是平台页面，继续检查其它标签（Issue #1630）。
		return False
	if host is None:
		return False
	host = host.rstrip(".").lower()
	return host == expected_host or host.endswith(f".{expected_host}")


def is_zhipin_url(url: str) -> bool:
	return _is_platform_url(url, _ZHIPIN_HOST)


def is_secure_zhipin_url(url: str) -> bool:
	"""只有 HTTPS 的 BOSS 域（含子域）才是可信平台地址。

	``is_zhipin_url`` 刻意保持「只看主机」的历史语义（页面对象、诊断文本等
	调用方只关心主机）；凡是携带登录态、会把响应正文当作平台结果的出站请求
	与最终响应校验，都必须再要求 HTTPS 且不带 URL userinfo，防止 302 把请求
	降级到明文或把内嵌凭据带到平台地址。
	"""
	try:
		parsed = urlparse(url)
	except (TypeError, ValueError):
		return False
	if parsed.scheme.lower() != "https":
		return False
	if parsed.username is not None or parsed.password is not None:
		return False
	try:
		port = parsed.port
		host = (parsed.hostname or "").lower()
	except ValueError:
		return False
	if port not in (None, 443):
		return False
	if host.endswith("."):
		host = host[:-1]
	if host.endswith("."):
		return False
	return host == _ZHIPIN_HOST or host.endswith(f".{_ZHIPIN_HOST}")
