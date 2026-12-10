"""信封身份与调用作用域；不依赖 CLI、渲染器或 MCP SDK。"""

from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Iterator, Literal

SCHEMA_VERSION = "2.0"
ENVELOPE_KEYS = frozenset({"ok", "schema_version", "command", "data", "pagination", "error", "hints"})
IdentityKind = Literal["operation", "namespace", "diagnostic"]
_AUTHORITY = object()


@dataclass(frozen=True, slots=True, init=False)
class WireIdentity:
	"""只能由已校验目录适配层签发的不可变身份。"""

	name: str
	kind: IdentityKind

	def __init__(self, name: str, kind: IdentityKind, *, _authority: object = None) -> None:
		if _authority is not _AUTHORITY:
			raise ValueError("操作身份须由真实命令目录校验后生成")
		object.__setattr__(self, "name", name)
		object.__setattr__(self, "kind", kind)


def _issue_identity(name: str, kind: IdentityKind) -> WireIdentity:
	"""内部目录签发接口；公开调用者使用 cli_operation.identity_for_name。"""
	return WireIdentity(name, kind, _authority=_AUTHORITY)


BOSS_IDENTITY = _issue_identity("boss", "diagnostic")
MCP_IDENTITY = _issue_identity("mcp", "diagnostic")
_current: ContextVar[WireIdentity | None] = ContextVar("boss_wire_identity", default=None)


def current_identity() -> WireIdentity | None:
	return _current.get()


def output_identity(explicit: WireIdentity | None = None) -> WireIdentity:
	if explicit is not None:
		if not isinstance(explicit, WireIdentity):
			raise TypeError("identity 必须是已校验的 WireIdentity")
		return explicit
	return current_identity() or BOSS_IDENTITY


def set_identity(identity: WireIdentity) -> None:
	"""更新本次调用的解析失败或交互动作身份；最外层 scope 负责复位。"""
	if not isinstance(identity, WireIdentity):
		raise TypeError("identity 必须是已校验的 WireIdentity")
	_current.set(identity)


@contextmanager
def operation_scope(identity: WireIdentity) -> Iterator[None]:
	if not isinstance(identity, WireIdentity):
		raise TypeError("identity 必须是已校验的 WireIdentity")
	token = _current.set(identity)
	try:
		yield
	finally:
		_current.reset(token)


@dataclass(frozen=True, slots=True)
class Resolution:
	identity: WireIdentity
	parse_complete: bool
