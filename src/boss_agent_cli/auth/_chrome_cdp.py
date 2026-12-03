"""Pin the approved Chrome WebSocket to one loopback socket for Patchright."""

from collections.abc import Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass
import re
from secrets import token_urlsafe
from select import select
import socket
from threading import Event, Thread
import time
from urllib.parse import SplitResult, urlsplit


_ENDPOINT = re.compile(r"ws://(?:127\.0\.0\.1|\[::1\]):([1-9][0-9]{0,4})/devtools/browser(?:/[A-Za-z0-9_-]{1,80})?")
_LOCALHOST_ENDPOINT = re.compile(
	r"ws://localhost:([1-9][0-9]{0,4})/devtools/browser(?:/[A-Za-z0-9_-]{1,80})?"
)
_WS_KEY = re.compile(rb"[A-Za-z0-9+/]{22}==")
_SEPARATOR = b"\r\n\r\n"
_MAX_UPGRADE_BYTES = 16384
_POLL_SECONDS = 0.2
_IO_TIMEOUT = 1.0


def normalize_chrome_loopback_endpoint(endpoint: str) -> str:
	"""把字面量 ``localhost`` 归一为 ``127.0.0.1``，不做任何 DNS 解析。

	Chrome 的 ``/json/version`` 会返回 ``ws://localhost:<port>/...``；这是用户
	可直接复制到的本机回环写法。只替换这一种字面量，主机名、userinfo 与其他
	地址仍由 ``is_chrome_loopback_endpoint`` 拒绝。
	"""
	if _LOCALHOST_ENDPOINT.fullmatch(endpoint):
		return endpoint.replace("//localhost:", "//127.0.0.1:", 1)
	return endpoint


def is_chrome_loopback_endpoint(endpoint: str) -> bool:
	match = _ENDPOINT.fullmatch(endpoint)
	return match is not None and int(match[1]) <= 65535


@dataclass
class _PinnedChrome:
	url: str
	redirect_blocked: bool = False


def _read_upgrade(peer: socket.socket, stop: Event, deadline: float) -> tuple[bytes, bytes]:
	data = bytearray()
	while not stop.is_set():
		remaining = deadline - time.monotonic()
		if remaining <= 0:
			raise TimeoutError
		if not select([peer], [], [], min(remaining, _POLL_SECONDS))[0]:
			continue
		chunk = peer.recv(4096)
		if not chunk:
			break
		data.extend(chunk)
		headers, separator, pending = data.partition(_SEPARATOR)
		if separator and len(headers) <= _MAX_UPGRADE_BYTES:
			return bytes(headers), bytes(pending)
		if len(data) >= _MAX_UPGRADE_BYTES:
			break
	raise OSError("Invalid WebSocket upgrade")


def _exchange(client: socket.socket, chrome: socket.socket, stop: Event, deadline: float) -> None:
	peers = {client: chrome, chrome: client}
	while not stop.is_set() and time.monotonic() < deadline:
		for source in select(list(peers), [], [], _POLL_SECONDS)[0]:
			data = source.recv(65536)
			if not data:
				return
			peers[source].sendall(data)


def _serve(
	listener: socket.socket, bridge: _PinnedChrome, target: SplitResult, stop: Event, deadline: float,
) -> None:
	while not stop.is_set() and time.monotonic() < deadline:
		if select([listener], [], [], _POLL_SECONDS)[0]:
			client, _ = listener.accept()
			break
	else:
		return

	# The temporary endpoint is single-use, including when its peer fails the upgrade.
	with client:
		listener.close()
		client.settimeout(_IO_TIMEOUT)
		headers, pending = _read_upgrade(client, stop, deadline)
		line, *fields = headers.split(b"\r\n")
		if line != f"GET {urlsplit(bridge.url).path} HTTP/1.1".encode("ascii") or pending:
			return
		keys = []
		for field in fields:
			name, _, value = field.partition(b":")
			if name.lower() == b"sec-websocket-key":
				keys.append(value.strip())
		if len(keys) != 1 or not _WS_KEY.fullmatch(keys[0]) or stop.is_set():
			return

		host, port = target.hostname, target.port
		assert host is not None and port is not None
		address_family = socket.AF_INET6 if host == "::1" else socket.AF_INET
		with socket.socket(address_family, socket.SOCK_STREAM) as chrome:
			chrome.settimeout(min(_IO_TIMEOUT, max(0, deadline - time.monotonic())))
			chrome.connect((host, port))
			chrome.settimeout(_IO_TIMEOUT)
			# Rebuild just the standard upgrade for the approved address. Neither address
			# discovery nor an HTTP client that can follow Location participates.
			chrome.sendall(
				f"GET {target.path} HTTP/1.1\r\nHost: {target.netloc}\r\n".encode("ascii")
				+ b"Upgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Version: 13\r\n"
				+ b"Sec-WebSocket-Key: " + keys[0] + _SEPARATOR
			)
			reply, pending = _read_upgrade(chrome, stop, deadline)
			fields = reply.split(b"\r\n", 1)[0].split(b" ", 2)
			if fields[:2] != [b"HTTP/1.1", b"101"]:
				bridge.redirect_blocked = len(fields) >= 2 and fields[1] in (b"301", b"302", b"303", b"307", b"308")
				# Never relay non-upgrade responses or their headers to Patchright.
				return
			client.sendall(reply + _SEPARATOR + pending)
			_exchange(client, chrome, stop, deadline)


@contextmanager
def pin_chrome_cdp(endpoint: str, *, timeout: float) -> Iterator[_PinnedChrome]:
	"""Expose just one private, one-use relay for the single approved Chrome socket."""
	if not is_chrome_loopback_endpoint(endpoint):
		raise OSError("Invalid local Chrome address")
	target = urlsplit(endpoint)
	with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
		listener.bind(("127.0.0.1", 0))
		listener.listen(1)
		bridge = _PinnedChrome(f"ws://127.0.0.1:{listener.getsockname()[1]}/{token_urlsafe(24)}")
		stop = Event()
		deadline = time.monotonic() + timeout

		def serve() -> None:
			with suppress(OSError):
				_serve(listener, bridge, target, stop, deadline)

		worker = Thread(target=serve, name="boss-chrome-cdp", daemon=True)
		worker.start()
		try:
			yield bridge
		finally:
			stop.set()
			worker.join()
