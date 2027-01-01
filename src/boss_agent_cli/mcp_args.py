"""MCP 工具名 → `boss` CLI 参数列表的映射。

从 `mcp_server` 拆出。这是一张纯粹的分发表：不触网、不读配置、无模块级状态，
唯一职责是把 MCP 调用的 arguments 翻译成命令行参数。

`mcp_server` 会原样再导出 `_build_args`，导入路径保持不变。
"""

import json
from dataclasses import dataclass
from typing import Any, Callable

#: 枚举参数（按 MCP 侧 JSON 键登记，Issue #982）。
#: 这些参数在某条命令上有取值校验，显式空串会得到 ``INVALID_PARAM`` + 可选值列表；
#: 映射层若用真值判断，空串被化装成「没传」，调用方误以为参数生效（``format=""``
#: 静默落回默认格式、``sort=""`` 静默按默认排序）。键存在且值不为 ``None`` 时
#: 原样下发；``None`` 与缺键仍等价于未传（与 Issue #958 的 ``query`` / ``url`` 一致）。
#: 自由文本命令（如 ``search --industry``）收到空串时本来就按未传处理，原样下发
#: 不改变行为；``active`` 不在此列：``resolve_active_level("")`` 返回 ``None``。
_ENUM_KEYS: frozenset[str] = frozenset(
	{
		"sort",
		"detail_status",
		"from_who",
		"format",
		"section",
		"lang",
		"tone",
		"type",
		"status",
		# resume init 的 --template 目前仅接受 default；显式空串原样下发由 CLI 拒绝。
		"template",
		# preset / watch / batch-greet 的筛选键是 Click Choice（Issue #1180）。
		"industry",
		"scale",
		"stage",
		"job_type",
	}
)

#: 显式空串必须原样下发的输出路径参数（按 (子命令, MCP 键) 登记，Issue #1377）。
#: ``click.Path`` 把空串转成当前目录，真正写盘时得到 ``LOCAL_IO_ERROR``；映射层
#: 若按真值判断丢弃，调用方以为已指定输出文件，CLI 却返回 ``ok:true`` 且不写文件。
#: chat / export 的空 ``-o ""`` 会由 CLI 判成 ``INVALID_PARAM``（Issue #1501），
#: 同样必须原样下发，否则 MCP 调用方仍会静默拿到默认导出文件。
_EXPLICIT_EMPTY_KEYS: frozenset[tuple[str, str]] = frozenset(
	{
		("digest", "output"),
		("stats", "output_file"),
		("chat", "output_file"),
		("export", "output_file"),
		# CLI 对空 --url / --preset、空 --jd / --job-id 有专门诊断与互斥校验；
		# 映射层吞掉后调用方会静默按其余参数成功（Issue #1941）。
		("search", "url"),
		("search", "preset"),
		# 与 preset 同用时，空串表示「关闭该项筛选」并覆盖 preset 保存的值；
		# 映射层吞掉后 CLI 会回填 preset 的城市 / 薪资等（Issue #2023）。
		("search", "city"),
		("search", "salary"),
		("search", "experience"),
		("search", "education"),
		("search", "industry"),
		("search", "scale"),
		("search", "stage"),
		("search", "welfare"),
		("search", "active"),
		("search", "job_type"),
		# CLI 在请求平台前拒绝显式空的 --exclude-company（Issue #2615 同类）：
		# 映射层吞掉空串会让调用方以为排除已生效。
		("search", "exclude_company"),
		# 三个 AI 命令对显式空简历名有 INVALID_PARAM 诊断（Issue #1951）：
		# 映射层丢弃空串会让调用方以为指定的简历生效，实际按「未指定」生成
		# （Issue #2176）。
		("ai_reply", "resume"),
		("ai_analyze_jd", "jd_text"),
		("ai_analyze_jd", "job_id"),
		("ai_resume_optimize", "jd_text"),
		("ai_resume_optimize", "job_id"),
		("ai_cover_letter", "jd_text"),
		("ai_cover_letter", "job_id"),
		# CLI 在平台调用前拒绝显式空正文 / 空筛选（Issue #2602 / #2603）：
		# 映射层吞掉空串会静默改用默认招呼语或无筛选批量派发（Issue #2615）。
		("greet", "message"),
		("batch_greet", "city"),
		("batch_greet", "salary"),
		("batch_greet", "experience"),
		("batch_greet", "education"),
		("batch_greet", "message"),
		("batch_greet", "exclude_keyword"),
		("hr_candidates", "city"),
		("hr_candidates", "job_id"),
	}
)

#: action → 该 action 实际会下发的键（Issue #1493）。
#: 矩阵之外的键若带非空值，`_build_args` 直接拒绝而不是静默丢弃：越界参数被
#: 忽略后调用仍会成功，调用方会以为过滤、恢复或写入已经生效。
#: 键集合以 CLI 为准：wizard 的 --timeout 只对 run / resume 生效（status / stop
#: 在 CLI 入口拒绝，Issue #3013），--max-retries 对四种 action 都可用，
#: config 的 key 对应 get/set/reset 三个子命令（没有 unset），hr jobs 的 page
#: 只属于 list、job_id 只属于 online/offline。
_WIZARD_ACTION_KEYS: dict[str, frozenset[str]] = {
	"run": frozenset({"action", "role", "platform", "goal", "inputs", "requested_steps", "timeout", "max_retries"}),
	"resume": frozenset({"action", "run_id", "timeout", "max_retries"}),
	"status": frozenset({"action", "run_id", "max_retries"}),
	"stop": frozenset({"action", "run_id", "max_retries"}),
}
_WIZARD_KEY_USAGE = {
	"role": "仅用于 action=run",
	"platform": "仅用于 action=run",
	"goal": "仅用于 action=run",
	"inputs": "仅用于 action=run",
	"requested_steps": "仅用于 action=run",
	"run_id": "仅用于 action=resume/status/stop",
	"timeout": "仅用于 action=run/resume",
}
_CONFIG_ACTION_KEYS: dict[str, frozenset[str]] = {
	"list": frozenset({"action"}),
	"get": frozenset({"action", "key"}),
	"set": frozenset({"action", "key", "value"}),
	"reset": frozenset({"action", "key"}),
}
_CONFIG_KEY_USAGE = {
	"key": "仅用于 action=get/set/reset",
	"value": "仅用于 action=set",
}
_HR_JOBS_ACTION_KEYS: dict[str, frozenset[str]] = {
	"list": frozenset({"action", "page"}),
	"online": frozenset({"action", "job_id"}),
	"offline": frozenset({"action", "job_id"}),
}
_HR_JOBS_KEY_USAGE = {
	"job_id": "仅用于 action=online/offline（这两个 action 必填）",
	"page": "仅用于 action=list",
}


def _is_blank_action_value(value: Any) -> bool:
	"""action 用不到的键只在值非空时才算越界（Issue #1493）。

	显式 ``null`` 已在 `call_tool` 之前剥离；空串 / 空数组 / 空对象与「没传」
	等价，不能因为 schema 里有这个字段就拒绝缺省形态。
	"""
	if value is None:
		return True
	if isinstance(value, (str, list, tuple, dict, set)):
		return not value
	return False


def _reject_incompatible_action_args(
	tool_name: str,
	action: str,
	arguments: dict[str, Any],
	allowed: frozenset[str],
	usage: dict[str, str],
	*,
	defaults: dict[str, Any] | None = None,
) -> None:
	"""拒绝「值非空但该 action 用不到」的键，异常由 `call_tool` 转成 INVALID_PARAM。

	错误消息点名参数、action 与正确用法，让 Agent 能自己改成合法组合。

	``defaults`` 里的键在值恰好等于 schema 默认值（且类型一致）时按缺省处理：
	schema 把带默认值的属性声明为所有 action 通用（如 hr jobs 的 ``page=1``），
	自动补齐默认值的客户端会原样回传，按越界拒绝会让 schema 合法输入不可用
	（Issue #2339）。
	"""
	defaults = defaults or {}
	unused = [
		key
		for key, value in arguments.items()
		if key not in allowed
		and not _is_blank_action_value(value)
		and not (key in defaults and type(value) is type(defaults[key]) and value == defaults[key])
	]
	if not unused:
		return
	details = "；".join(f"{key} {usage.get(key, '不适用于该 action')}" for key in unused)
	raise ValueError(
		f"{tool_name} 的 action={action} 与参数不兼容：{details}；"
		"请去掉不适用于该 action 的参数，或改用支持它的 action"
	)


def _option_pair(flag: str, value: str) -> list[str]:
	"""把选项与其取值拼成 argv 片段（Issue #2553）。

	取值以 ``--`` 开头时合并为一个 token，避免宿主扫描把值认成终止符或其他开关。
	Click 长选项用 ``--flag=value``；短选项要直接连接（如 ``-o--report.csv``），
	否则 Click 会把 ``=`` 读进路径。其他取值保留两 token 形式。
	"""
	if not value.startswith("--"):
		return [flag, value]
	separator = "=" if flag.startswith("--") else ""
	return [f"{flag}{separator}{value}"]


def _optional(
	args: list[str],
	flag: str,
	key: str,
	arguments: dict[str, Any],
	*,
	command: str | None = None,
) -> None:
	"""下发可选字符串参数：枚举参数与登记的输出路径空串也要原样下发（Issue #982）。"""
	if key not in arguments:
		return
	value = arguments[key]
	if value is None:
		return
	if not value and key not in _ENUM_KEYS and (command, key) not in _EXPLICIT_EMPTY_KEYS:
		return
	args.extend(_option_pair(flag, str(value)))


def _require_output_format(
	tool_name: str,
	arguments: dict[str, Any],
	output_key: str,
	allowed_formats: frozenset[str],
	usage: str,
) -> None:
	"""输出路径必须和 schema 声明的 format 一起下发（Issue #3326）。

	只有 ``output`` / ``output_file`` 时，CLI 必然返回 ``INVALID_PARAM``；
	映射层先拒绝可以避免启动注定失败的子进程，也让错误来源保持在 MCP 参数校验。
	"""
	if output_key not in arguments or arguments[output_key] is None:
		return
	output_format = arguments.get("format")
	if output_format not in allowed_formats:
		raise ValueError(f"{tool_name} 的 {output_key} 需要配合 {usage} 使用；请补充或修正 format 参数")


def _literal_positionals(args: list[str], *, start: int = 1, count: int = 1) -> list[str]:
	"""以连字符开头的位置参数放到 ``--`` 后，选项保持生效（Issue #1102）。"""
	end = start + count
	values = args[start:end]
	if any(value.startswith("-") for value in values):
		return [*args[:start], *args[end:], "--", *values]
	return args


@dataclass(frozen=True)
class InvocationPlan:
	"""同一个 dispatcher 产生路由与惰性 tail；早期错误无需假造 required 值。"""

	route_tokens: tuple[str, ...]
	render_tail: Callable[[], list[str]]

	def render(self) -> list[str]:
		tail = self.render_tail()
		if len(self.route_tokens) == 2 and self.route_tokens[0] == "wizard":
			return [self.route_tokens[0], *_option_pair(self.route_tokens[1], tail[0]), *tail[1:]]
		return [*self.route_tokens, *tail]


def _build_args(tool_name: str, arguments: dict[str, Any]) -> list[str]:
	"""兼容参数入口，保留 KeyError/ValueError 与原 argv。"""
	return invocation_plan(tool_name, arguments).render()


def invocation_plan(tool_name: str, arguments: dict[str, Any]) -> InvocationPlan:
	"""根据 tool name 和参数构建 CLI 参数列表。"""
	# 显式 null 与缺键等价（Issue #1108）：``call_tool`` 在映射前统一剥离，
	# 兼容导出的直接调用方没有这层保证，``str(None)`` 会拼出字面量 "None"
	# （Issue #3383）。在这里归一，所有分支共享同一口径。
	arguments = {key: value for key, value in arguments.items() if value is not None}
	name = tool_name.replace("boss_", "")
	route: tuple[str, ...]

	if name == "schema":
		route = ('schema',)

		def render_tail() -> list[str]:
			# 能力真源对 MCP-only Agent 同样可读；只读本地数据，不发平台请求。
			args = [*route]
			output_format = arguments.get("format")
			if output_format is not None:
				args.extend(_option_pair("--format", str(output_format)))
			return (args)[len(route):]

		return InvocationPlan(route, render_tail)

	if name == "wizard":
		# 路由仅观察 action/run_id，不渲染或校验业务参数。
		raw_action = arguments.get("action")
		action = "run" if raw_action is None and _is_blank_action_value(arguments.get("run_id")) else raw_action
		selector = {"run": "--input-json", "resume": "--resume", "status": "--status", "stop": "--stop"}.get(action) if isinstance(action, str) else None
		route = ("wizard", selector) if selector is not None else ("wizard",)

		def render_tail() -> list[str]:
			# 未识别的 action 不能落进 run 分支（Issue #1002）：把 `resume` 拼错成
			# `resum` 会静默新建一次 workflow run，调用方以为控制请求已生效。
			# 显式空串同样是非法取值（与 Issue #982 的枚举契约一致），只有缺省 /
			# ``null`` 才落回 schema 默认的 run。
			raw_action = arguments.get("action")
			# schema 只说 run_id 是 resume/status/stop 的参数，没有承诺缺省 action 会
			# 按 run_id 恢复；默认仍是 run，不能猜测调用方意图（Issue #1493）。
			if raw_action is None and not _is_blank_action_value(arguments.get("run_id")):
				raise ValueError(
					"boss_wizard 收到 run_id 但缺少 action：run_id 仅用于 action=resume/status/stop，"
					"缺省 action 是 run；请显式传入 action"
				)
			action = "run" if raw_action is None else str(raw_action)
			if action not in _WIZARD_ACTION_KEYS:
				raise ValueError(f"action 应为 run / resume / status / stop，收到 {action!r}")
			_reject_incompatible_action_args("boss_wizard", action, arguments, _WIZARD_ACTION_KEYS[action], _WIZARD_KEY_USAGE)
			if action in {"resume", "status", "stop"}:
				run_id = str(arguments["run_id"])
				args = [*route, run_id]
			else:
				payload = {
					key: arguments[key]
					for key in ("role", "platform", "goal", "inputs", "requested_steps")
					if key in arguments
				}
				try:
					encoded = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
				# 极深嵌套会在序列化时先于 CLI 的 WizardInput 深度校验抛 RecursionError，
				# 不能让裸异常穿出 tools/call；按映射层既有 ValueError 口径转成 INVALID_PARAM。
				except (ValueError, RecursionError):
					raise ValueError(
						"boss_wizard 的输入参数无法序列化为 JSON：嵌套层级过深或包含不可转换的值，请减少嵌套后重试"
					) from None
				args = [*route, encoded]
			if arguments.get("timeout") is not None:
				args.extend(_option_pair("--timeout", str(arguments["timeout"])))
			if arguments.get("max_retries") is not None:
				args.extend(_option_pair("--max-retries", str(arguments["max_retries"])))
			return args[len(route):]

		return InvocationPlan(route, render_tail)

	if name == "search":
		route = (name,)

		def render_tail() -> list[str]:
			# query / url / preset 至少一个；没有 query 时先放占位，最后按 CLI 的
			# 位置参数语义清理，避免把 --url 误当成关键词（Issue #1648）。
			args = [*route]
			if arguments.get("query") is not None:
				args.append(str(arguments["query"]))
			_optional(args, "--url", "url", arguments, command=name)
			_optional(args, "--preset", "preset", arguments, command=name)
			for opt in ("city", "salary", "experience", "education", "industry", "scale", "stage", "welfare", "active"):
				_optional(args, f"--{opt}", opt, arguments, command=name)
			_optional(args, "--job-type", "job_type", arguments, command=name)
			_optional(args, "--exclude-company", "exclude_company", arguments, command=name)
			if "page" in arguments:
				args.extend(_option_pair("--page", str(arguments["page"])))
			if arguments.get("no_cache"):
				args.append("--no-cache")
			if arguments.get("with_score"):
				args.append("--with-score")
			_optional(args, "--sort", "sort", arguments)
			return (_literal_positionals(args, count=1 if arguments.get("query") is not None else 0))[len(route):]

		return InvocationPlan(route, render_tail)

	if name == "crawl_status":
		route = ('crawl', 'status',)

		def render_tail() -> list[str]:
			return (_literal_positionals([*route, str(arguments["run_id"])], start=2))[len(route):]

		return InvocationPlan(route, render_tail)

	if name == "crawl_results":
		route = ('crawl', 'results',)

		def render_tail() -> list[str]:
			args = [*route, str(arguments["run_id"])]
			if arguments.get("page") is not None:
				args.extend(_option_pair("--page", str(arguments["page"])))
			_optional(args, "--detail-status", "detail_status", arguments)
			return (_literal_positionals(args, start=2))[len(route):]

		return InvocationPlan(route, render_tail)

	if name == "crawl_shortlist":
		route = ('crawl', 'shortlist',)

		def render_tail() -> list[str]:
			# schema 的 not 禁止「selectors 与 all=true 同时出现」。互斥按值判断：
			# all 的 schema 默认值是 false，自动补齐默认值的客户端会带
			# ``all=false``，语义上就是「不选 all」，不能按键存在性拒绝
			# （Issue #2175、#2340）。
			if arguments.get("selectors") and arguments.get("all") is True:
				raise ValueError("boss_crawl_shortlist 的 selectors 与 all 必须且只能选一个；请去掉其中一个")
			args = [*route, str(arguments["run_id"])]
			for selector in arguments.get("selectors") or []:
				args.extend(_option_pair("--selector", str(selector)))
			if arguments.get("all"):
				args.append("--all")
			if arguments.get("tags"):
				args.extend(_option_pair("--tags", str(arguments["tags"])))
			if arguments.get("note"):
				args.extend(_option_pair("--note", str(arguments["note"])))
			return (_literal_positionals(args, start=2))[len(route):]

		return InvocationPlan(route, render_tail)

	if name == "recommend":
		route = (name,)

		def render_tail() -> list[str]:
			args = [*route]
			if "page" in arguments:
				args.extend(_option_pair("--page", str(arguments["page"])))
			if arguments.get("with_score"):
				args.append("--with-score")
			return (args)[len(route):]

		return InvocationPlan(route, render_tail)

	if name == "detail":
		route = (name,)

		def render_tail() -> list[str]:
			args = [*route, arguments["security_id"]]
			if "job_id" in arguments and arguments["job_id"]:
				args.extend(_option_pair("--job-id", arguments["job_id"]))
			if arguments.get("lid"):
				args.extend(_option_pair("--lid", str(arguments["lid"])))
			if arguments.get("share_text") is True:
				args.append("--share-text")
			return (_literal_positionals(args))[len(route):]

		return InvocationPlan(route, render_tail)

	if name == "greet":
		route = (name,)

		def render_tail() -> list[str]:
			args = [*route, arguments["security_id"], arguments["job_id"]]
			# 缺省使用平台默认招呼语；显式空串必须交给 CLI 的 INVALID_PARAM 守卫，
			# 不能被真值判断化装成「没传」而静默发送默认招呼语（Issue #2615）。
			_optional(args, "--message", "message", arguments, command=name)
			return (_literal_positionals(args, count=2))[len(route):]

		return InvocationPlan(route, render_tail)

	if name == "chat":
		route = (name,)

		def render_tail() -> list[str]:
			args = [*route]
			_optional(args, "--from", "from_who", arguments)
			if "days" in arguments:
				args.extend(_option_pair("--days", str(arguments["days"])))
			if "page" in arguments:
				args.extend(_option_pair("--page", str(arguments["page"])))
			_optional(args, "--export", "format", arguments)
			_require_output_format(name, arguments, "output_file", frozenset({"html", "md", "csv", "json"}), "--export")
			_optional(args, "--output", "output_file", arguments, command=name)
			if arguments.get("raw"):
				args.append("--raw")
			return (args)[len(route):]

		return InvocationPlan(route, render_tail)

	if name == "me":
		route = (name,)

		def render_tail() -> list[str]:
			args = [*route]
			_optional(args, "--section", "section", arguments)
			if arguments.get("deliver_page") is not None:
				args.extend(_option_pair("--deliver-page", str(arguments["deliver_page"])))
			return (args)[len(route):]

		return InvocationPlan(route, render_tail)

	if name == "chatmsg":
		route = (name,)

		def render_tail() -> list[str]:
			args = [*route, arguments["security_id"]]
			# 存在即下发：显式空串必须交给 CLI 按 INVALID_PARAM 拒绝，不能被真值
			# 判断化装成「没传」而静默退回全列表扫描（Issue #2277）。
			if "friend_uid" in arguments:
				args.extend(_option_pair("--friend-uid", str(arguments["friend_uid"])))
			if "page" in arguments:
				args.extend(_option_pair("--page", str(arguments["page"])))
			if "count" in arguments:
				args.extend(_option_pair("--count", str(arguments["count"])))
			if arguments.get("raw"):
				args.append("--raw")
			return (_literal_positionals(args))[len(route):]

		return InvocationPlan(route, render_tail)

	if name == "chat_summary":
		route = ('chat-summary',)

		def render_tail() -> list[str]:
			args = [*route, arguments["security_id"]]
			if arguments.get("page") is not None:
				args.extend(_option_pair("--page", str(arguments["page"])))
			if arguments.get("count") is not None:
				args.extend(_option_pair("--count", str(arguments["count"])))
			return (_literal_positionals(args))[len(route):]

		return InvocationPlan(route, render_tail)

	if name == "mark":
		route = (name,)

		def render_tail() -> list[str]:
			# MCP 侧参数名是 tag，CLI 的选项名是 --label；两者不是同一个词，写错会让
			# Click 以 NoSuchOption 拒绝整个工具调用。
			args = [*route, arguments["security_id"], "--label", arguments["tag"]]
			if arguments.get("remove"):
				args.append("--remove")
			return (_literal_positionals(args))[len(route):]

		return InvocationPlan(route, render_tail)

	if name == "exchange":
		route = (name,)

		def render_tail() -> list[str]:
			args = [*route, arguments["security_id"]]
			# 描述承诺「手机号或微信」，但 CLI 默认 phone：省略/显式 phone 不下发，
			# 空串等非法值交给 CLI 的枚举诊断（Issue #982、#1200）。
			if "type" in arguments and arguments["type"] is not None and arguments["type"] != "phone":
				args.extend(_option_pair("--type", str(arguments["type"])))
			return (_literal_positionals(args))[len(route):]

		return InvocationPlan(route, render_tail)

	if name == "apply":
		route = (name,)

		def render_tail() -> list[str]:
			args = [*route, arguments["security_id"], arguments["job_id"]]
			# 与 detail 的 lid 同口径：列表项访问上下文可选，空串按未传处理（Issue #1202）。
			_optional(args, "--lid", "lid", arguments)
			return (_literal_positionals(args, count=2))[len(route):]

		return InvocationPlan(route, render_tail)

	if name == "batch_greet":
		route = ('batch-greet',)

		def render_tail() -> list[str]:
			args = [*route, arguments["query"]]
			for opt in ("city", "salary", "experience", "education", "industry", "scale", "stage"):
				_optional(args, f"--{opt}", opt, arguments, command=name)
			_optional(args, "--job-type", "job_type", arguments)
			_optional(args, "--message", "message", arguments, command=name)
			_optional(args, "--exclude-keyword", "exclude_keyword", arguments, command=name)
			if arguments.get("skip_direct_post"):
				args.append("--skip-direct-post")
			# MCP 侧参数名是 limit，CLI 选项名是 --count。默认值要显式下发：不传就落到
			# CLI 的默认 10，比工具声明的 5 多打一倍招呼。
			args.extend(_option_pair("--count", str(arguments.get("limit", 5))))
			if arguments.get("dry_run"):
				args.append("--dry-run")
			return (_literal_positionals(args))[len(route):]

		return InvocationPlan(route, render_tail)

	if name == "show":
		route = (name,)

		def render_tail() -> list[str]:
			return (_literal_positionals([*route, str(arguments["number"])]))[len(route):]

		return InvocationPlan(route, render_tail)

	if name == "agent_run":
		route = ('agent', 'run',)

		def render_tail() -> list[str]:
			# 预览模式不能解除操作者停止闩锁：MCP 默认 dry_run=true，若这里直接
			# 生成 `--dry-run --resume`，CLI 虽会拒绝，但 Agent 只看到一次无谓调用；
			# 更危险的是将来 CLI 放宽该组合时预览就会静默解锁（Issue #1591）。
			if arguments.get("resume", False) and arguments.get("dry_run", True):
				raise ValueError(
					"boss_agent_run 的 --dry-run 与 --resume 不能同时为真："
					"恢复必须显式设置 dry_run=false 并真实执行一轮；仅预览时去掉 resume"
				)
			args = [*route]
			if arguments.get("dry_run", True):
				args.append("--dry-run")
			if "limit" in arguments and arguments["limit"] is not None:
				args.extend(_option_pair("--limit", str(arguments["limit"])))
			if arguments.get("resume"):
				args.append("--resume")
			return (args)[len(route):]

		return InvocationPlan(route, render_tail)

	if name == "agent_train":
		route = ('agent', 'train',)

		def render_tail() -> list[str]:
			args = [*route]
			if "limit" in arguments and arguments["limit"] is not None:
				args.extend(_option_pair("--limit", str(arguments["limit"])))
			return (args)[len(route):]

		return InvocationPlan(route, render_tail)

	if name == "agent_review":
		route = ('agent', 'review', 'list',)

		def render_tail() -> list[str]:
			return ([*route])[len(route):]

		return InvocationPlan(route, render_tail)

	if name == "agent_review_approve":
		route = ('agent', 'review', 'approve',)

		def render_tail() -> list[str]:
			return (_literal_positionals([*route, str(arguments["id"])], start=3))[len(route):]

		return InvocationPlan(route, render_tail)

	if name == "agent_review_reject":
		route = ('agent', 'review', 'reject',)

		def render_tail() -> list[str]:
			args = [*route, str(arguments["id"])]
			# 显式空串要原样下发（Issue #1324）：CLI 的 default 只在选项缺席时生效。
			if arguments.get("reason") is not None:
				args.extend(_option_pair("--reason", str(arguments["reason"])))
			return (_literal_positionals(args, start=3))[len(route):]

		return InvocationPlan(route, render_tail)

	if name == "agent_pending":
		route = ('agent', 'pending', 'list',)

		def render_tail() -> list[str]:
			return ([*route])[len(route):]

		return InvocationPlan(route, render_tail)

	if name == "agent_stats":
		route = ('agent', 'stats',)

		def render_tail() -> list[str]:
			return ([*route])[len(route):]

		return InvocationPlan(route, render_tail)

	if name == "agent_history":
		route = ("agent", "history")

		def render_tail() -> list[str]:
			args: list[str] = []
			for key in ("limit", "status"):
				if arguments.get(key) is not None:
					args.extend(_option_pair(f"--{key}", str(arguments[key])))
			return args

		return InvocationPlan(route, render_tail)

	if name == "agent_stop":
		route = ('agent', 'stop',)

		def render_tail() -> list[str]:
			args = [*route]
			# 显式空串要原样下发（Issue #1324）：CLI 的 default 只在选项缺席时生效。
			if arguments.get("reason") is not None:
				args.extend(_option_pair("--reason", str(arguments["reason"])))
			return (args)[len(route):]

		return InvocationPlan(route, render_tail)

	if name == "export":
		route = (name,)

		def render_tail() -> list[str]:
			args = [*route]
			# 显式空串要原样下发（Issue #958）：CLI 对 `export --url ""` 有专门诊断
			# （「--url 的值不能为空」），真值判断会把空值化装成没传，Agent 收到的
			# 就是误导性的「未提供 query」。query 同理，空关键词应显式到达 CLI。
			if "query" in arguments and arguments["query"] is not None:
				args.append(str(arguments["query"]))
			if "url" in arguments and arguments["url"] is not None:
				args.extend(_option_pair("--url", str(arguments["url"])))
			for opt in ("city", "salary", "experience", "education", "industry", "scale", "stage", "job_type", "welfare", "active"):
				_optional(args, f"--{opt.replace('_', '-')}", opt, arguments)
			if "count" in arguments:
				args.extend(_option_pair("--count", str(arguments["count"])))
			_optional(args, "--format", "format", arguments)
			_optional(args, "-o", "output_file", arguments, command=name)
			if arguments.get("include_private"):
				args.append("--include-private")
			return (_literal_positionals(args, count=int("query" in arguments and arguments["query"] is not None)))[len(route):]

		return InvocationPlan(route, render_tail)

	if name == "follow_up":
		route = ('follow-up',)

		def render_tail() -> list[str]:
			args = [*route]
			if "days_stale" in arguments:
				args.extend(_option_pair("--days-stale", str(arguments["days_stale"])))
			return (args)[len(route):]

		return InvocationPlan(route, render_tail)

	if name == "config":
		action = arguments.get("action")
		route = ("config", action) if isinstance(action, str) and action in _CONFIG_ACTION_KEYS else ("config",)

		def render_tail() -> list[str]:
			# action 在 schema 里是 required（Issue #960）：漏传要落到 call_tool 的
			# KeyError 分支返回 INVALID_PARAM，不能在这里私自默认成 list——那会让
			# 绕过客户端校验的调用拿到 ok:true 的全量配置，schema 契约形同虚设。
			# 需要默认行为的工具（boss_hr_jobs / boss_wizard）在 schema 里声明
			# 非 required + default，映射层才允许补默认值。
			action = arguments["action"]
			# schema enum 之外的值（`--` / `--help` / 拼错的 action）不能原样拼进
			# argv：CLI 会把 `--` 当成默认 list、把 `--help` 当帮助选项，请求以
			# ok:true 或 CLI_ERROR 收场（Issue #2175）。与 boss_wizard 同口径在
			# 映射层拒绝。
			if not isinstance(action, str) or action not in _CONFIG_ACTION_KEYS:
				allowed = " / ".join(_CONFIG_ACTION_KEYS)
				raise ValueError(f"boss_config 的 action 应为 {allowed}，收到 {action!r}")
			allowed_config = _CONFIG_ACTION_KEYS[action]
			_reject_incompatible_action_args("boss_config", action, arguments, allowed_config, _CONFIG_KEY_USAGE)
			args = [*route]
			if action in ("get", "set", "reset") and "key" in arguments:
				args.append(arguments["key"])
			if action == "set":
				if "key" not in arguments:
					# 缺 key 时 value 会被补进 KEY 位置，CLI 报的是「缺少 VALUE」，
					# 恢复指引指向错误参数（Issue #2175）：按条件必填拒绝。
					raise KeyError("key")
				if "value" not in arguments:
					# value 是 action=set 的条件必填；缺省时不能启动注定失败的 CLI
					# 子进程，错误应在 MCP 参数校验阶段返回（Issue #3326）。
					raise KeyError("value")
				args.append(arguments["value"])
			return (_literal_positionals(args, start=2, count=len(args) - 2))[len(route):]

		return InvocationPlan(route, render_tail)

	if name == "clean":
		route = (name,)

		def render_tail() -> list[str]:
			args = [*route]
			if arguments.get("dry_run"):
				args.append("--dry-run")
			if arguments.get("all"):
				args.append("--all")
			if arguments.get("days") is not None:
				args.extend(_option_pair("--days", str(arguments["days"])))
			if "pending_claims" in arguments:
				args.extend(_option_pair("--pending-claims", str(arguments["pending_claims"])))
			return (args)[len(route):]

		return InvocationPlan(route, render_tail)

	if name == "digest":
		route = (name,)

		def render_tail() -> list[str]:
			args = [*route]
			if "days_stale" in arguments:
				args.extend(_option_pair("--days-stale", str(arguments["days_stale"])))
			_optional(args, "--format", "format", arguments)
			_require_output_format(name, arguments, "output", frozenset({"md"}), "--format md")
			_optional(args, "-o", "output", arguments, command=name)
			return (args)[len(route):]

		return InvocationPlan(route, render_tail)

	if name == "stats":
		route = (name,)

		def render_tail() -> list[str]:
			args = [*route]
			if "days" in arguments:
				args.extend(_option_pair("--days", str(arguments["days"])))
			_optional(args, "--format", "format", arguments)
			_require_output_format(name, arguments, "output_file", frozenset({"html"}), "--format html")
			_optional(args, "--output", "output_file", arguments, command=name)
			return (args)[len(route):]

		return InvocationPlan(route, render_tail)

	if name == "ai_reply":
		route = ('ai', 'reply',)

		def render_tail() -> list[str]:
			args = [*route, arguments["recruiter_message"]]
			_optional(args, "--context", "context", arguments)
			_optional(args, "--resume", "resume", arguments, command=name)
			_optional(args, "--tone", "tone", arguments)
			return (_literal_positionals(args, start=2))[len(route):]

		return InvocationPlan(route, render_tail)

	if name == "ai_interview_prep":
		route = ('ai', 'interview-prep',)

		def render_tail() -> list[str]:
			args = [*route, arguments["jd_text"]]
			# 显式空串要原样下发：CLI 对空简历名有 INVALID_PARAM 诊断（Issue #1951），
			# truthiness 会把调用方的错误参数静默改成「未指定」（Issue #2176）。
			if arguments.get("resume") is not None:
				args.extend(_option_pair("--resume", arguments["resume"]))
			if "count" in arguments:
				args.extend(_option_pair("--count", str(arguments["count"])))
			return (_literal_positionals(args, start=2))[len(route):]

		return InvocationPlan(route, render_tail)

	if name == "ai_chat_coach":
		route = ('ai', 'chat-coach',)

		def render_tail() -> list[str]:
			args = [*route, arguments["chat_text"]]
			if arguments.get("resume") is not None:
				args.extend(_option_pair("--resume", arguments["resume"]))
			# 显式空串与缺省不是同一语义：CLI 会把 style 原样替换进 prompt，
			# 空串要原样下发（Issue #1862，与 agent_stop.reason 同口径）。
			if "style" in arguments:
				args.extend(_option_pair("--style", arguments["style"]))
			return (_literal_positionals(args, start=2))[len(route):]

		return InvocationPlan(route, render_tail)

	if name == "resume_list":
		route = ('resume', 'list',)

		def render_tail() -> list[str]:
			return ([*route])[len(route):]

		return InvocationPlan(route, render_tail)

	if name == "resume_show":
		route = ('resume', 'show',)

		def render_tail() -> list[str]:
			return (_literal_positionals([*route, arguments["name"]], start=2))[len(route):]

		return InvocationPlan(route, render_tail)

	if name == "resume_init":
		route = ('resume', 'init',)

		def render_tail() -> list[str]:
			args = [*route]
			# 键存在且不为 None 就原样下发：显式空串在 CLI 会被按 INVALID_PARAM
			# 拒绝，真值判断会把它换成默认简历名，调用方以为指定名称已生效。
			if arguments.get("name") is not None:
				args.extend(_option_pair("--name", str(arguments["name"])))
			if arguments.get("template") is not None:
				args.extend(_option_pair("--template", str(arguments["template"])))
			return (args)[len(route):]

		return InvocationPlan(route, render_tail)

	if name == "resume_delete":
		route = ('resume', 'delete',)

		def render_tail() -> list[str]:
			return (_literal_positionals([*route, arguments["name"]], start=2))[len(route):]

		return InvocationPlan(route, render_tail)

	if name == "resume_clone":
		route = ('resume', 'clone',)

		def render_tail() -> list[str]:
			return (_literal_positionals(
				[*route, arguments["name"], arguments["new_name"]], start=2, count=2
			))[len(route):]

		return InvocationPlan(route, render_tail)

	if name == "resume_diff":
		route = ('resume', 'diff',)

		def render_tail() -> list[str]:
			return (_literal_positionals(
				[*route, arguments["name1"], arguments["name2"]], start=2, count=2
			))[len(route):]

		return InvocationPlan(route, render_tail)

	if name == "resume_link":
		route = ('resume', 'link',)

		def render_tail() -> list[str]:
			args = [*route, arguments["name"], arguments["security_id"], arguments["job_id"]]
			if arguments.get("title") is not None:
				args.extend(_option_pair("--title", str(arguments["title"])))
			if arguments.get("company") is not None:
				args.extend(_option_pair("--company", str(arguments["company"])))
			return (_literal_positionals(args, start=2, count=3))[len(route):]

		return InvocationPlan(route, render_tail)

	if name == "resume_applications":
		route = ('resume', 'applications',)

		def render_tail() -> list[str]:
			return (_literal_positionals([*route, arguments["name"]], start=2))[len(route):]

		return InvocationPlan(route, render_tail)

	if name == "resume_export":
		route = ('resume', 'export',)

		def render_tail() -> list[str]:
			args = [*route, arguments["name"]]
			if arguments.get("format") is not None:
				args.extend(_option_pair("--format", str(arguments["format"])))
			if arguments.get("output_file") is not None:
				args.extend(_option_pair("--output", str(arguments["output_file"])))
			return (_literal_positionals(args, start=2))[len(route):]

		return InvocationPlan(route, render_tail)

	if name == "resume_import":
		route = ('resume', 'import',)

		def render_tail() -> list[str]:
			args = [*route, arguments["file_path"]]
			if arguments.get("force") is True:
				args.append("--force")
			return (_literal_positionals(args, start=2))[len(route):]

		return InvocationPlan(route, render_tail)

	if name == "resume_edit":
		route = ('resume', 'edit',)

		def render_tail() -> list[str]:
			args = [*route, arguments["name"]]
			args.extend(_option_pair("--field", str(arguments["field"])))
			args.extend(_option_pair("--value", str(arguments["value"])))
			return (_literal_positionals(args, start=2))[len(route):]

		return InvocationPlan(route, render_tail)

	if name == "ai_analyze_jd":
		route = ('ai', 'analyze-jd',)

		def render_tail() -> list[str]:
			args = [*route]
			# 位置参数 jd_text 可选；显式空串按登记表原样下发，交由 CLI 诊断。
			if "jd_text" in arguments:
				args.append(arguments["jd_text"])
			_optional(args, "--job-id", "job_id", arguments, command=name)
			args.extend(_option_pair("--resume", arguments["resume"]))
			return (_literal_positionals(args, start=2, count=1 if "jd_text" in arguments else 0))[len(route):]

		return InvocationPlan(route, render_tail)

	if name == "ai_optimize":
		route = ('ai', 'optimize',)

		def render_tail() -> list[str]:
			return (_literal_positionals(
				[*route, arguments["resume"], *_option_pair("--jd", arguments["jd_text"])],
				start=2,
			))[len(route):]

		return InvocationPlan(route, render_tail)

	if name == "ai_suggest":
		route = ('ai', 'suggest',)

		def render_tail() -> list[str]:
			return (_literal_positionals(
				[*route, arguments["resume"], *_option_pair("--jd", arguments["jd_text"])],
				start=2,
			))[len(route):]

		return InvocationPlan(route, render_tail)

	if name == "ai_fit":
		route = ('ai', 'fit',)

		def render_tail() -> list[str]:
			args = [*route, *_option_pair("--resume", arguments["resume"])]
			if "limit" in arguments:
				args.extend(_option_pair("--limit", str(arguments["limit"])))
			return (args)[len(route):]

		return InvocationPlan(route, render_tail)

	if name == "ai_suggest_keywords":
		route = ('ai', 'suggest-keywords',)

		def render_tail() -> list[str]:
			args = [*route]
			if "limit" in arguments:
				args.extend(_option_pair("--limit", str(arguments["limit"])))
			return (args)[len(route):]

		return InvocationPlan(route, render_tail)

	if name == "ai_resume_optimize":
		route = ('ai', 'resume-optimize',)

		def render_tail() -> list[str]:
			args = [*route, arguments["resume"]]
			_optional(args, "--jd", "jd_text", arguments, command=name)
			_optional(args, "--job-id", "job_id", arguments, command=name)
			return (_literal_positionals(args, start=2))[len(route):]

		return InvocationPlan(route, render_tail)

	if name == "ai_cover_letter":
		route = ('ai', 'cover-letter',)

		def render_tail() -> list[str]:
			args = [*route, arguments["resume"]]
			_optional(args, "--jd", "jd_text", arguments, command=name)
			_optional(args, "--job-id", "job_id", arguments, command=name)
			_optional(args, "--tone", "tone", arguments)
			_optional(args, "--lang", "lang", arguments)
			if "review_rounds" in arguments:
				args.extend(_option_pair("--review-rounds", str(arguments["review_rounds"])))
			return (_literal_positionals(args, start=2))[len(route):]

		return InvocationPlan(route, render_tail)

	if name == "watch_list":
		route = ('watch', 'list',)

		def render_tail() -> list[str]:
			return ([*route])[len(route):]

		return InvocationPlan(route, render_tail)

	if name == "watch_run":
		route = ('watch', 'run',)

		def render_tail() -> list[str]:
			# `--all` 与 name 同时给出时原样下发，由 CLI 按 #1561 拒绝：MCP 层
			# 吞掉任一个参数都会让 Agent 以为点名的 watch 已执行（或误跑全部）。
			args = [*route]
			# 只认布尔 true：schema 的类型是 boolean，字符串 "false" 等漂移值不能
			# 靠真值判断变成「跑全部」（Issue #2695）。
			if arguments.get("all") is True:
				args.append("--all")
			if (watch_name := arguments.get("name")) is not None:
				args.append(str(watch_name))
				return (_literal_positionals(args, start=len(args) - 1))[len(route):]
			return (args)[len(route):]

		return InvocationPlan(route, render_tail)

	if name == "preset_list":
		route = ('preset', 'list',)

		def render_tail() -> list[str]:
			return ([*route])[len(route):]

		return InvocationPlan(route, render_tail)

	if name == "shortlist_list":
		route = ('shortlist', 'list',)

		def render_tail() -> list[str]:
			return ([*route])[len(route):]

		return InvocationPlan(route, render_tail)

	if name == "favorites_list":
		route = ('favorites', 'list',)

		def render_tail() -> list[str]:
			args = [*route]
			# page=0 是显式传入的非法值，要原样下发交给 CLI 的 IntRange(1) 拒绝；
			# 用真值判断会把它静默换成默认第 1 页，与其他工具的页码行为不一致。
			if arguments.get("page") is not None:
				args.extend(_option_pair("--page", str(arguments["page"])))
			return (args)[len(route):]

		return InvocationPlan(route, render_tail)

	if name == "favorites_sync":
		route = ('favorites', 'sync',)

		def render_tail() -> list[str]:
			return ([*route])[len(route):]

		return InvocationPlan(route, render_tail)

	if name == "history":
		route = ('history',)

		def render_tail() -> list[str]:
			args = [*route]
			# 与 favorites_list 同一取舍：显式传入的 0 交给 CLI 拒绝，不静默改写。
			if arguments.get("page") is not None:
				args.extend(_option_pair("--page", str(arguments["page"])))
			return (args)[len(route):]

		return InvocationPlan(route, render_tail)

	if name == "shortlist_add":
		route = ('shortlist', 'add',)

		def render_tail() -> list[str]:
			args = [*route, arguments["security_id"], arguments["job_id"]]
			# 显式空串要原样下发（Issue #1324）：CLI 的 default 只在选项缺席时生效，
			# 真值判断会把 "" 化装成没传，落库的 source 与调用方参数不一致。
			for opt in ("title", "company", "city", "salary", "source"):
				if arguments.get(opt) is not None:
					args.extend(_option_pair(f"--{opt}", str(arguments[opt])))
			if arguments.get("lid"):
				args.extend(_option_pair("--lid", str(arguments["lid"])))
			if arguments.get("tags"):
				args.extend(_option_pair("--tags", str(arguments["tags"])))
			if arguments.get("note"):
				args.extend(_option_pair("--note", str(arguments["note"])))
			return (_literal_positionals(args, start=2, count=2))[len(route):]

		return InvocationPlan(route, render_tail)

	if name == "shortlist_annotate":
		route = ('shortlist', 'annotate',)

		def render_tail() -> list[str]:
			args = [*route, arguments["security_id"], arguments["job_id"]]
			for tag in arguments.get("add_tags") or []:
				args.extend(_option_pair("--add-tag", str(tag)))
			for tag in arguments.get("remove_tags") or []:
				args.extend(_option_pair("--remove-tag", str(tag)))
			# `--note ""` 在 CLI 是「替换为空」，即清空备注；用 truthiness 会把空串
			# 丢掉，旧备注保留而信封仍回 updated=true（Issue #872）。
			if "note" in arguments and arguments["note"] is not None:
				args.extend(_option_pair("--note", str(arguments["note"])))
			return (_literal_positionals(args, start=2, count=2))[len(route):]

		return InvocationPlan(route, render_tail)

	if name == "shortlist_compare":
		route = ('shortlist', 'compare',)

		def render_tail() -> list[str]:
			args = [*route]
			# 显式空串必须原样下发：CLI 统一按 INVALID_PARAM 拒绝，真值判断会把它
			# 化装成「没传」并比较全部条目（Issue #1565）。
			if arguments.get("tag") is not None:
				args.extend(_option_pair("--tag", str(arguments["tag"])))
			return (args)[len(route):]

		return InvocationPlan(route, render_tail)

	if name == "shortlist_remove":
		route = ('shortlist', 'remove',)

		def render_tail() -> list[str]:
			return (_literal_positionals([*route, arguments["security_id"], arguments["job_id"]], start=2, count=2))[len(route):]

		return InvocationPlan(route, render_tail)

	if name == "preset_add":
		route = ('preset', 'add',)

		def render_tail() -> list[str]:
			args = [*route, arguments["name"], arguments["query"]]
			for opt in ("city", "salary", "experience", "education", "industry", "scale", "stage", "job_type", "welfare", "active"):
				_optional(args, f"--{opt.replace('_', '-')}", opt, arguments)
			return (_literal_positionals(args, start=2, count=2))[len(route):]

		return InvocationPlan(route, render_tail)

	if name == "preset_remove":
		route = ('preset', 'remove',)

		def render_tail() -> list[str]:
			return (_literal_positionals([*route, arguments["name"]], start=2))[len(route):]

		return InvocationPlan(route, render_tail)

	if name == "watch_add":
		route = ('watch', 'add',)

		def render_tail() -> list[str]:
			args = [*route, arguments["name"], arguments["query"]]
			for opt in ("city", "salary", "experience", "education", "industry", "scale", "stage", "job_type", "welfare", "active"):
				_optional(args, f"--{opt.replace('_', '-')}", opt, arguments)
			return (_literal_positionals(args, start=2, count=2))[len(route):]

		return InvocationPlan(route, render_tail)

	if name == "watch_remove":
		route = ('watch', 'remove',)

		def render_tail() -> list[str]:
			return (_literal_positionals([*route, arguments["name"]], start=2))[len(route):]

		return InvocationPlan(route, render_tail)

	if name == "hr_whoami":
		route = ('hr', 'whoami',)

		def render_tail() -> list[str]:
			return ([*route])[len(route):]

		return InvocationPlan(route, render_tail)

	if name == "hr_applications":
		route = ('hr', 'applications',)

		def render_tail() -> list[str]:
			args = [*route]
			# 空串不是「未传」：与 label_id 同口径按存在性下发，交给 CLI 归一
			# （Issue #1865）。
			if "job_id" in arguments:
				args.extend(_option_pair("--job-id", str(arguments["job_id"])))
			if "label_id" in arguments:
				args.extend(_option_pair("--label-id", str(arguments["label_id"])))
			if "page" in arguments:
				args.extend(_option_pair("--page", str(arguments["page"])))
			return (args)[len(route):]

		return InvocationPlan(route, render_tail)

	if name == "hr_candidates":
		route = ('hr', 'candidates',)

		def render_tail() -> list[str]:
			args = [*route]
			if arguments.get("query"):
				args.append(arguments["query"])
			for opt in ("city", "job_id", "experience", "degree", "age", "school_level", "activeness", "source", "salary"):
				_optional(args, f"--{opt.replace('_', '-')}", opt, arguments, command=name)
			if arguments.get("select"):
				args.append("--select")
			if "page" in arguments:
				args.extend(_option_pair("--page", str(arguments["page"])))
			return (_literal_positionals(args, start=2, count=int(bool(arguments.get("query")))))[len(route):]

		return InvocationPlan(route, render_tail)

	if name == "hr_chat":
		route = ('hr', 'chat',)

		def render_tail() -> list[str]:
			args = [*route]
			if "page" in arguments:
				args.extend(_option_pair("--page", str(arguments["page"])))
			if "job_id" in arguments:
				args.extend(_option_pair("--job-id", str(arguments["job_id"])))
			if "label_id" in arguments:
				args.extend(_option_pair("--label-id", str(arguments["label_id"])))
			if "summary_limit" in arguments:
				args.extend(_option_pair("--summary-limit", str(arguments["summary_limit"])))
			return (args)[len(route):]

		return InvocationPlan(route, render_tail)

	if name == "hr_chatmsg":
		route = ('hr', 'chatmsg',)

		def render_tail() -> list[str]:
			args = [*route, str(arguments["friend_id"])]
			if "count" in arguments:
				args.extend(_option_pair("--count", str(arguments["count"])))
			# 存在即下发（显式 null 已在入口剥离）：游标 0 是非法取值，但不能被
			# 真值判断化装成「没传」，否则调用方拿到默认最新一页还以为翻页生效（Issue #1199）。
			if "max_msg_id" in arguments:
				args.extend(_option_pair("--max-msg-id", str(arguments["max_msg_id"])))
			return (_literal_positionals(args, start=2))[len(route):]

		return InvocationPlan(route, render_tail)

	if name == "hr_last_messages":
		route = ('hr', 'last-messages',)

		def render_tail() -> list[str]:
			args = [*route]
			for friend_id in arguments.get("friend_ids") or []:
				args.extend(_option_pair("--friend-id", str(friend_id)))
			if "page" in arguments:
				args.extend(_option_pair("--page", str(arguments["page"])))
			if "job_id" in arguments:
				args.extend(_option_pair("--job-id", str(arguments["job_id"])))
			if "label_id" in arguments:
				args.extend(_option_pair("--label-id", str(arguments["label_id"])))
			if "limit" in arguments:
				args.extend(_option_pair("--limit", str(arguments["limit"])))
			return (args)[len(route):]

		return InvocationPlan(route, render_tail)

	if name == "hr_resume":
		route = ('hr', 'resume',)

		def render_tail() -> list[str]:
			args = [*route, arguments["geek_id"], "--job-id", str(arguments["job_id"]), "--security-id", str(arguments["security_id"])]
			if arguments.get("raw"):
				args.append("--raw")
			return (_literal_positionals(args, start=2))[len(route):]

		return InvocationPlan(route, render_tail)

	if name == "hr_exchange":
		route = ('hr', 'resume', '--exchange',)

		def render_tail() -> list[str]:
			args = [*route, "--friend-id", str(arguments["friend_id"])]
			# 省略 type 等于 phone；空串是调用方写错了取值，交给 CLI 的枚举诊断（Issue #982）。
			if "type" in arguments and arguments["type"] is not None and arguments["type"] != "phone":
				args.extend(_option_pair("--type", str(arguments["type"])))
			return (args)[len(route):]

		return InvocationPlan(route, render_tail)

	if name == "hr_reply":
		route = ('hr', 'reply',)

		def render_tail() -> list[str]:
			return (_literal_positionals([*route, str(arguments["friend_id"]), arguments["message"]], start=2, count=2))[len(route):]

		return InvocationPlan(route, render_tail)

	if name == "hr_request_resume":
		route = ('hr', 'request-resume',)

		def render_tail() -> list[str]:
			return (_literal_positionals([*route, str(arguments["friend_id"])], start=2))[len(route):]

		return InvocationPlan(route, render_tail)

	if name == "hr_accept_resume":
		route = ('hr', 'accept-resume',)

		def render_tail() -> list[str]:
			args = [*route, str(arguments["friend_id"]), "--message-id", str(arguments["message_id"])]
			if arguments.get("yes") is True:
				args.append("--yes")
			if arguments.get("dry_run") is True:
				args.append("--dry-run")
			return (_literal_positionals(args, start=2))[len(route):]

		return InvocationPlan(route, render_tail)

	if name == "hr_download_resume":
		route = ('hr', 'download-resume',)

		def render_tail() -> list[str]:
			return (_literal_positionals(
				[*route, str(arguments["friend_id"]), "--message-id", str(arguments["message_id"]), "--output", str(arguments["output"])],
				start=2,
			))[len(route):]

		return InvocationPlan(route, render_tail)

	if name == "hr_recommendations":
		route = ('hr', 'recommendations',)

		def render_tail() -> list[str]:
			args = [*route, "--job-id", str(arguments["job_id"])]
			if "page" in arguments:
				args.extend(_option_pair("--page", str(arguments["page"])))
			return (args)[len(route):]

		return InvocationPlan(route, render_tail)

	if name == "hr_greet":
		route = ('hr', 'greet',)

		def render_tail() -> list[str]:
			args = [*route, "--geek-id", str(arguments["geek_id"]), "--job-id", str(arguments["job_id"]), "--expect-id", str(arguments["expect_id"]), "--lid", str(arguments["lid"]), "--security-id", str(arguments["security_id"]), "--message", str(arguments["message"])]
			if arguments.get("suid"):
				args.extend(_option_pair("--suid", str(arguments["suid"])))
			if arguments.get("yes") is True:
				args.append("--yes")
			if arguments.get("dry_run") is True:
				args.append("--dry-run")
			return (args)[len(route):]

		return InvocationPlan(route, render_tail)

	if name == "hr_collect":
		route = ("hr", "collect")

		def render_tail() -> list[str]:
			args = [
				*route,
				"--geek-id", str(arguments["geek_id"]),
				"--security-id", str(arguments["security_id"]),
			]
			if arguments.get("yes") is True:
				args.append("--yes")
			if arguments.get("dry_run") is True:
				args.append("--dry-run")
			return args[len(route):]

		return InvocationPlan(route, render_tail)

	if name == "hr_location":
		route = ('hr', 'location',)

		def render_tail() -> list[str]:
			args = [*route, str(arguments["friend_id"])]
			if arguments.get("yes") is True:
				args.append("--yes")
			if arguments.get("dry_run") is True:
				args.append("--dry-run")
			return (_literal_positionals(args, start=2))[len(route):]

		return InvocationPlan(route, render_tail)

	if name == "hr_jobs":
		action = arguments.get("action", "list")
		route = ("hr", "jobs", action) if isinstance(action, str) and action in _HR_JOBS_ACTION_KEYS else ("hr", "jobs")

		def render_tail() -> list[str]:
			action = arguments.get("action", "list")
			# 缺省 action 与 schema 默认的 list 一致；enum 之外的值（`--help` 等）
			# 原样下发会进入 Click 帮助 / 未知子命令分支（Issue #2175）。
			if not isinstance(action, str) or action not in _HR_JOBS_ACTION_KEYS:
				allowed = " / ".join(_HR_JOBS_ACTION_KEYS)
				raise ValueError(f"boss_hr_jobs 的 action 应为 {allowed}，收到 {action!r}")
			allowed_jobs = _HR_JOBS_ACTION_KEYS[action]
			_reject_incompatible_action_args(
				"boss_hr_jobs", action, arguments, allowed_jobs, _HR_JOBS_KEY_USAGE, defaults={"page": 1},
			)
			args = [*route]
			if action in {"online", "offline"}:
				args.append(str(arguments["job_id"]))
			elif arguments.get("page") is not None:
				args.extend(_option_pair("--page", str(arguments["page"])))
			return (_literal_positionals(args, start=3, count=int(action in {"online", "offline"})))[len(route):]

		return InvocationPlan(route, render_tail)

	if name == "hr_jobs_detail":
		route = ('hr', 'jobs', 'detail',)

		def render_tail() -> list[str]:
			return (_literal_positionals([*route, str(arguments["enc_job_id"])], start=3))[len(route):]

		return InvocationPlan(route, render_tail)

	if name == "status":
		route = (name,)

		def render_tail() -> list[str]:
			args = [*route]
			if arguments.get("live"):
				args.append("--live")
			return (args)[len(route):]

		return InvocationPlan(route, render_tail)

	if name == "pipeline":
		route = (name,)

		def render_tail() -> list[str]:
			args = [*route]
			if arguments.get("days_stale") is not None:
				args.extend(_option_pair("--days-stale", str(arguments["days_stale"])))
			return (args)[len(route):]

		return InvocationPlan(route, render_tail)

	# 无参数命令：doctor, cities, interviews
	return InvocationPlan((name,), lambda: [])
