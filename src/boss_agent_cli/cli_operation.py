"""真实 Click 注册树的薄身份适配层；参数合法性仍由 Click 的正常流程决定。"""

from __future__ import annotations

from types import MethodType
from typing import Any, Callable, Sequence

import click

from boss_agent_cli.services.operation_identity import (
	BOSS_IDENTITY,
	IdentityKind,
	MCP_IDENTITY,
	Resolution,
	WireIdentity,
	_issue_identity,
	current_identity,
	operation_scope,
	set_identity,
)

MCP_LITERAL_ARGV_ENV = "BOSS_MCP_LITERAL_ARGV"

_root: click.Group | None = None
_paths: dict[click.Command, tuple[str, ...]] = {}
_identities: dict[str, WireIdentity] = {"boss": BOSS_IDENTITY, "mcp": MCP_IDENTITY}
_defaults: dict[click.Command, click.Command] = {}
_selectors: dict[click.Command, dict[str, str]] = {}
_resume: click.Command | None = None
_preprocess: Callable[[click.Group, click.Context | None, Sequence[str]], list[str]] | None = None


def identity_for_name(name: str) -> WireIdentity:
	"""校验真实目录中的完整身份；不接受任意字符串。"""
	if _root is None:
		from boss_agent_cli.main import cli

		assert _root is cli
	try:
		return _identities[name]
	except KeyError:
		raise ValueError(f"未注册的操作身份：{name}") from None


def _path_identity(command: click.Command) -> WireIdentity:
	path = _paths[command]
	return BOSS_IDENTITY if not path else _identities[".".join(path)]


def _branch_identity(
	command: click.Command, values: dict[str, Any], complete: bool, error: click.ClickException | None = None,
) -> WireIdentity:
	base = _path_identity(command)
	if command in _selectors:
		selectors = _selectors[command]
		seen = {action for parameter, action in selectors.items() if parameter in values}
		if isinstance(error, click.BadOptionUsage):
			for parameter in command.params:
				if isinstance(parameter, click.Option) and error.option_name in parameter.opts:
					if parameter.name in selectors:
						seen.add(selectors[parameter.name])
		if len(seen) == 1:
			return _identities[f"{base.name}.{next(iter(seen))}"]
		return base
	if command is _resume:
		if values.get("exchange_contact") is True:
			return _identities[f"{base.name}.exchange"]
		if complete:
			return _identities[f"{base.name}.show"]
	return base


def resolve_argv(args: Sequence[str], *, preprocess: bool = True, defaults: bool = True) -> Resolution:
	"""只执行低层 parser；不执行类型转换、默认值工厂、参数或业务 callback。"""
	if _root is None:
		identity_for_name("boss")
	assert _root is not None
	remaining = list(args)
	if preprocess and _preprocess is not None:
		remaining = _preprocess(_root, None, remaining)
	command: click.Command = _root
	parent: click.Context | None = None
	while True:
		settings = dict(command.context_settings)
		settings.pop("resilient_parsing", None)
		ctx = click.Context(command, parent=parent, info_name=command.name, **settings)
		try:
			values, rest, _ = command.make_parser(ctx).parse_args(list(remaining))
		except click.ClickException as error:
			# Click 的 resilient 低层 parser 在拒绝点停止，返回已消费的局部 state。
			ctx.resilient_parsing = True
			values, _, _ = command.make_parser(ctx).parse_args(list(remaining))
			return Resolution(_branch_identity(command, values, False, error), False)
		if isinstance(command, click.Group):
			if rest:
				child = command.commands.get(rest[0])
				if child is None:
					return Resolution(_path_identity(command), False)
				parent, command, remaining = ctx, child, rest[1:]
				continue
			if defaults and command in _defaults:
				return Resolution(_path_identity(_defaults[command]), True)
			if command is _root:
				return Resolution(_identities["wizard"], True)
		return Resolution(_branch_identity(command, values, True), True)


def identity_for_invocation(command: click.Command, parameters: dict[str, Any]) -> WireIdentity:
	"""由已注册 Command 及实际调用参数取得分支身份。"""
	return _branch_identity(command, {key: value for key, value in parameters.items() if value is not None}, True)


class MissingSubcommandError(click.UsageError):
	"""真实注册组在 parse 拒绝点缺少子命令；保留调用方的 ctx。"""


class BossOperationContext(click.Context):
	"""ctx.invoke(Command) 也经过身份 scope，普通 callable 保持外层操作。"""

	def invoke(self, callback: Any, /, *args: Any, **kwargs: Any) -> Any:
		if isinstance(callback, click.Command) and callback in _paths:
			identity = identity_for_invocation(callback, kwargs)
			with operation_scope(identity):
				return super().invoke(callback, *args, **kwargs)
		try:
			return super().invoke(callback, *args, **kwargs)
		except click.BadParameter:
			# 既有根 callback 还校验全局选项与启动配置；拒绝仍属于根参数阶段。
			# 其它 callable（含业务初始化）不覆写外层已经选定的操作。
			if _root is not None and callback is _root.callback and current_identity() is not None:
				set_identity(BOSS_IDENTITY)
			raise


def install_operation_tree(
	root: click.Group,
	*,
	default_targets: dict[click.Command, click.Command],
	wizard: click.Command,
	resume: click.Command,
	preprocess: Callable[[click.Group, click.Context | None, Sequence[str]], list[str]],
) -> None:
	"""注册完成后绑定对象 metadata；业务 callback 与内部安全键保持原样。"""
	global _root, _resume, _preprocess
	_root, _resume, _preprocess = root, resume, preprocess
	_defaults.update(default_targets)
	_selectors[wizard] = {"input_json": "run", "resume_run_id": "resume", "status_run_id": "status", "stop_run_id": "stop"}

	def visit(command: click.Command, path: tuple[str, ...]) -> None:
		_paths[command] = path
		if path:
			kind: IdentityKind = "namespace" if isinstance(command, click.Group) or command in (wizard, resume) else "operation"
			_identities[".".join(path)] = _issue_identity(".".join(path), kind)
		command.context_class = BossOperationContext
		original = command.parse_args

		def parse_args(self: click.Command, ctx: click.Context, args: list[str]) -> list[str]:
			probe_args = list(args)
			try:
				# Click 8.0 在此事件上先打印帮助再成功退出；两版统一为结构化拒绝。
				if (
					isinstance(self, click.Group) and self.commands and not args
					and self.no_args_is_help and not ctx.resilient_parsing
					and not self.invoke_without_command
				):
					raise MissingSubcommandError("Missing command.", ctx=ctx)
				return original(ctx, args)
			except BaseException:
				# make_context 也可被外部独立调用；没有 invocation scope 时不能留下身份。
				if current_identity() is None:
					raise
				# 此处包含 type 与 parameter callback；业务初始化尚未运行。
				# 只重解析当前层，不能越过当前层的参数拒绝去选择后方叶子。
				settings = dict(command.context_settings)
				settings["resilient_parsing"] = True
				probe = click.Context(command, info_name=ctx.info_name, **settings)
				values: dict[str, Any] = {}
				try:
					values, _, _ = command.make_parser(probe).parse_args(list(probe_args))
					command.make_parser(click.Context(command, **command.context_settings)).parse_args(list(probe_args))
				except click.ClickException as error:
					set_identity(_branch_identity(command, values, False, error))
				else:
					set_identity(_branch_identity(command, values, True))
				raise

		command.parse_args = MethodType(parse_args, command)  # type: ignore[method-assign]
		if isinstance(command, click.Group):
			for name, child in command.commands.items():
				visit(child, (*path, name))

	visit(root, ())
	for command, actions in ((wizard, ("run", "resume", "status", "stop")), (resume, ("show", "exchange"))):
		for action in actions:
			name = ".".join((*_paths[command], action))
			_identities[name] = _issue_identity(name, "operation")
