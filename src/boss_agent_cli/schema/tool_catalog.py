"""共享工具契约：原生 schema 的可用性与已实现的 Agent 工具定义。

该模块不依赖可选 MCP SDK；schema 导出与 MCP 服务都从这里构造工具目录。
原生 schema 仍描述 CLI 命令及分组，工具目录描述实际可调用的工具。
"""

import copy
from dataclasses import dataclass, replace
from typing import Any

from boss_agent_cli.api.endpoints import INDUSTRY_CODES, JOB_TYPE_CODES, SCALE_CODES, STAGE_CODES
from boss_agent_cli.automation.models import EventStatus
from boss_agent_cli.platforms import list_platforms, list_recruiter_platforms
from boss_agent_cli.schema.availability import availability_note, inject_availability
from boss_agent_cli.schema.data import SCHEMA_DATA
from boss_agent_cli.schema.tool_policy import MCP_TOOL_OUTPUT_SCHEMA, static_read_only
from boss_agent_cli.schema.usage_metadata import render_usage_section, usage_for


@dataclass(frozen=True)
class ToolDefinition:
	"""与宿主协议无关的工具名称、描述和输入契约。"""

	name: str
	description: str
	input_schema: dict[str, Any]
	#: 可选的工具选择指引（target / use_when / avoid_when / alternatives，全可选）。
	#: 只给「易混对」的高价值工具填写；未填写的工具不带 usage 键，导出结构不变。
	#: 序列化契约见 schema.usage_metadata；语义说明见 docs/tool-usage-metadata.md。
	usage: dict[str, Any] | None = None


def build_schema_with_availability(data: dict[str, Any] | None = None) -> dict[str, Any]:
	schema = copy.deepcopy(SCHEMA_DATA if data is None else data)
	schema["supported_platforms"] = list_platforms()
	schema["supported_recruiter_platforms"] = list_recruiter_platforms()
	return inject_availability(schema)


def availability_of(command: Any) -> dict[str, Any] | None:
	"""从单个 schema 命令条目里取 availability，非 dict 一律按「无」处理。

	`SCHEMA_DATA` 是 `dict[str, Any]`，直接 `.get("availability")` 会把 `Any`
	一路带到返回值上；这里收敛成一处运行时校验，调用点就都是有类型的了。
	"""
	if not isinstance(command, dict):
		return None
	availability = command.get("availability")
	return availability if isinstance(availability, dict) else None


def tool_availability(tool_name: str, data: dict[str, Any]) -> dict[str, Any] | None:
	name = tool_name.removeprefix("boss_")
	commands: dict[str, Any] = data["commands"]

	direct_map = {
		"chat_summary": "chat-summary",
		"batch_greet": "batch-greet",
		"follow_up": "follow-up",
	}
	if name in direct_map:
		return availability_of(commands[direct_map[name]])
	if name in commands:
		return availability_of(commands[name])

	for prefix, command_name in (
		("ai_", "ai"),
		("agent_", "agent"),
		("resume_", "resume"),
		("watch_", "watch"),
		("preset_", "preset"),
		("shortlist_", "shortlist"),
		("favorites_", "favorites"),
		("crawl_", "crawl"),
	):
		if name.startswith(prefix):
			return availability_of(commands[command_name])

	if name.startswith("hr_"):
		sub_name = name.removeprefix("hr_").replace("_", "-")
		hr_availability = availability_of(commands["hr"]) or {}
		subcommands = hr_availability.get("subcommands")
		if isinstance(subcommands, dict):
			sub_availability = subcommands.get(sub_name)
			if isinstance(sub_availability, dict):
				return sub_availability
		return hr_availability
	return None


def crawl_tool_definitions(data: dict[str, Any]) -> list[ToolDefinition]:
	"""保留 crawl 已纳入原生 schema 的三个工具契约。"""
	tools = data["commands"]["crawl"].get("mcp_tools", [])
	return [
		ToolDefinition(name=tool["name"], description=tool["description"], input_schema=tool["inputSchema"])
		for tool in tools
	]


def native_crawl_mcp_tools(data: dict[str, Any]) -> list[dict[str, Any]]:
	"""native schema 内嵌的 crawl 工具，与导出的工具目录逐字段一致（Issue #1536）。

	`boss schema` 的 `commands.crawl.mcp_tools` 与 `--format mcp-tools` 导出的是
	同一批工具：内嵌版本先前缺少 `additionalProperties: false` 与可用性说明，
	只读 native 的调用方会拿到一份更宽松的契约。这里复用同一份规范化逻辑，
	只读注解也取自同一份 ``tool_policy`` 判定（Issue #2997）。
	"""
	return [
		{
			"name": tool.name,
			"description": tool.description,
			"inputSchema": tool.input_schema,
			"outputSchema": MCP_TOOL_OUTPUT_SCHEMA,
			"annotations": {"readOnlyHint": static_read_only(tool.name, tool.input_schema)},
		}
		for tool in build_tool_catalog(data)
		if tool.name in _CRAWL_TOOL_NAMES
	]


_CRAWL_TOOL_NAMES = frozenset({"boss_crawl_status", "boss_crawl_results", "boss_crawl_shortlist"})


def _tool_definitions(data: dict[str, Any]) -> list[ToolDefinition]:
	return [
		ToolDefinition(
			name="boss_wizard",
			description="执行、恢复、查询或停止与真人向导共享的持久化 workflow；先调用 boss schema 发现 wizard_catalog",
			input_schema={
				"type": "object",
				"properties": {
					"action": {
						"type": "string",
						"enum": ["run", "resume", "status", "stop"],
						"default": "run",
						"description": "workflow 操作",
					},
					"role": {"type": "string", "enum": ["candidate", "recruiter"], "description": "run 时的角色"},
					"platform": {"type": "string", "description": "run 时的平台，如 zhipin"},
					"goal": {"type": "string", "description": "run 时的 catalog goal"},
					"inputs": {"type": "object", "description": "goal 所需的 JSON 参数"},
					"requested_steps": {
						"type": "array",
						"items": {"type": "string", "minLength": 1},
						# 空数组会在 plan 层被折叠成全量步骤（含真实写操作），
						# 与「不传」语义不同，必须在入口拒绝（Issue #1236）。
						"minItems": 1,
						# 空串与重复步骤会被 plan 层按 INVALID_PARAM 拒绝（Issue #2976）：
						# schema 必须提前声明同一约束，宿主才能在发送前拦下。
						"uniqueItems": True,
						"description": "可选的 goal 内步骤子集；省略表示执行全部步骤，空数组非法，元素不能为空串或重复",
					},
					"run_id": {"type": "string", "description": "resume/status/stop 的显式 workflow run_id"},
					"timeout": {
						"type": "number",
						"minimum": 0.001,
						"maximum": 900,
						"default": 120,
						"description": (
							"workflow 超时秒数（仅 action=run / resume；status / stop 不接受该参数）；"
							"run / resume 省略时 MCP 宿主按 120 秒设置子进程截止，CLI 直接调用不设截止；"
							"MCP 宿主等待上限为 900 秒"
						),
					},
					"max_retries": {"type": "integer", "minimum": 0, "maximum": 10, "default": 0, "description": "可恢复步骤的最大重试次数"},
				},
				"required": [],
				# resume/status/stop 需要 run_id：缺参时映射层抛 KeyError 并返回
				# INVALID_PARAM（Issue #1532）；不带 action 时映射层也拒绝（#1493）。
				"if": {"properties": {"action": {"enum": ["resume", "status", "stop"]}}, "required": ["action"]},
				"then": {
					"required": ["run_id"],
					# role/platform/goal/inputs/requested_steps 只属于 run（Issue #2795）；
					# max_retries 对四种 action 都可用，不加限制。
					"not": {
						"anyOf": [
							{"required": ["role"]},
							{"required": ["platform"]},
							{"required": ["goal"]},
							{"required": ["inputs"]},
							{"required": ["requested_steps"]},
						]
					},
					# timeout 只属于 run / resume：resume 允许，status / stop 在 CLI
					# 入口会拒绝该参数（Issue #3013），schema 提前声明同一约束。
					"if": {"properties": {"action": {"const": "resume"}}, "required": ["action"]},
					"then": {},
					"else": {"not": {"required": ["timeout"]}},
				},
				# run（含省略 action）必须给出 role / platform / goal：否则调用方要连吃
				# 三次各报一个缺失字段的 INVALID_PARAM 才能拼出合法调用（Issue #1775）。
				# run_id 只属于 resume/status/stop：在 run 分支显式禁止，schema 与
				# 映射层的「run 不接受 run_id」同源（Issue #2339）。
				"else": {
					"required": ["role", "platform", "goal"],
					"not": {"required": ["run_id"]},
				},
			},
		),
		ToolDefinition(
			name="boss_status",
			description="检查 BOSS 直聘登录态；默认只查本地登录态，live 会发一次只读在线验证请求",
			input_schema={
				"type": "object",
				"properties": {
					"live": {"type": "boolean", "description": "执行一次只读在线验证（默认仅检查本地登录态）", "default": False},
				},
				"required": [],
			},
		),
		ToolDefinition(
			name="boss_doctor",
			description="诊断本地运行环境、依赖、登录态和网络连通性",
			input_schema={"type": "object", "properties": {}, "required": []},
		),
		ToolDefinition(
			name="boss_schema",
			description="返回 CLI 能力真源（命令、选项、枚举 choices、错误码与 wizard catalog）；只读本地数据，不发平台请求",
			input_schema={
				"type": "object",
				"properties": {
					"format": {
						"type": "string",
						"enum": ["native", "openai-tools", "anthropic-tools", "mcp-tools"],
						"default": "native",
						"description": "输出格式；native 为命令与错误码的完整数据",
					},
				},
				"required": [],
			},
		),
		ToolDefinition(
			name="boss_search",
			description="按关键词和筛选条件搜索 BOSS 直聘职位列表。支持城市、薪资、经验、学历、行业、公司规模、融资阶段、职位类型、福利等多维度筛选；成功时 pagination.index_snapshot 给出本次写入的索引快照（source/page/count/saved_at），与 boss_show 的编号配套使用。",
			input_schema={
				"type": "object",
				"properties": {
					"query": {"type": "string", "description": "搜索关键词（如 Golang、Python 后端）；与 url / preset 至少提供一个"},
					"url": {"type": "string", "description": "BOSS 直聘搜索页 URL；提供后 query 可省略"},
					"preset": {"type": "string", "description": "本地预设名称；提供后 query 可省略"},
					"city": {"type": "string", "description": "城市名称（如 北京、广州）"},
					"salary": {"type": "string", "description": "薪资范围（平台档位，如 20-50K）；本地薪资比较解析双侧 K（如 10k-20k）与日薪（如 200-300元/天，按每月 22 个工作日折算为 K）"},
					"experience": {"type": "string", "description": "经验要求（如 3-5年），支持逗号多选；应届生、应届毕业生、在校/应届 按应届处理，1年以下同 1年以内，不限同 经验不限（在校生保留平台码 108，本地阈值按应届排序）"},
					"education": {"type": "string", "description": "学历要求（如 本科）"},
					"industry": {"type": "string", "description": "行业类型，支持逗号分隔多选"},
					"scale": {"type": "string", "description": "公司规模（如 100-499人），支持逗号分隔多选"},
					"stage": {"type": "string", "description": "融资阶段（如 已上市、A轮），支持逗号分隔多选"},
					"job_type": {"type": "string", "description": "职位类型（全职/兼职/实习），支持逗号分隔多选"},
					"exclude_company": {
						"type": "string",
						"description": "本地排除公司名包含关键词的职位，支持英文逗号、中文逗号或顿号分隔多个（不区分大小写）；只匹配结果中的 company 字段，不发送给平台",
					},
					"welfare": {"type": "string", "description": "福利筛选，逗号分隔 AND 逻辑（如 双休,五险一金）"},
					"active": {
						"type": "string",
						"description": "只保留 HR 活跃度不低于该档的职位；标准值为 online / today / 3d / week / 2w / month / half-year，也支持 3day、3日 等 CLI 别名。online 只看列表、请求量与普通搜索相同，其余档位列表看不出时会逐个查详情（更慢、风控风险更高），活跃度未知的职位会被排除并写进 hints.active_filter；空串表示清除 preset 保存的活跃度筛选",
					},
					"page": {"type": "integer", "minimum": 1, "maximum": 1000000, "description": "页码", "default": 1},
					"no_cache": {"type": "boolean", "description": "跳过缓存，强制重新请求", "default": False},
					"with_score": {"type": "boolean", "description": "附加匹配分和原因（使用本地简历）", "default": False},
					"sort": {"type": "string", "enum": ["relevance", "score"], "description": "排序方式", "default": "relevance"},
				},
				"required": [],
				"anyOf": [{"required": ["query"]}, {"required": ["url"]}, {"required": ["preset"]}],
			},
		),
		*crawl_tool_definitions(data),
		ToolDefinition(
			name="boss_recommend",
			description="获取基于简历的个性化职位推荐；成功时 pagination.index_snapshot 给出本次写入的索引快照（source/page/count/saved_at），与 boss_show 的编号配套使用。",
			input_schema={
				"type": "object",
				"properties": {
					"page": {"type": "integer", "minimum": 1, "maximum": 1000000, "description": "页码", "default": 1},
					"with_score": {"type": "boolean", "description": "附加匹配分和原因（使用本地简历）", "default": False},
				},
				"required": [],
			},
		),
		ToolDefinition(
			name="boss_detail",
			description="查看职位详情。参数为 security_id（从 search/recommend 结果获取）；结果含公司行业、规模与融资阶段 company_info。",
			input_schema={
				"type": "object",
				"properties": {
					"security_id": {"type": "string", "description": "职位的 security_id"},
					"job_id": {"type": "string", "description": "encrypt_job_id，传入可走快速通道"},
					"lid": {"type": "string", "description": "与 security_id 同一列表项的访问上下文（取自 search 结果，可选）"},
					"share_text": {
						"type": "boolean",
						"description": "在 data 中附加完整职位纯文本分享卡 share_text（默认关闭）",
						"default": False,
					},
				},
				"required": ["security_id"],
			},
		),
		ToolDefinition(
			name="boss_greet",
			description="向招聘者打招呼。需要 security_id 和 job_id；受本地 daily_greet_limit 每日上限约束（0 表示不限制），达到上限返回 LOCAL_GREET_LIMIT 且不发出请求。",
			input_schema={
				"type": "object",
				"properties": {
					"security_id": {"type": "string", "minLength": 1, "description": "职位的 security_id"},
					"job_id": {"type": "string", "minLength": 1, "description": "职位的 encrypt_job_id"},
					"message": {"type": "string", "description": "自定义打招呼消息；缺省使用平台默认招呼语"},
				},
				"required": ["security_id", "job_id"],
			},
		),
		ToolDefinition(
			name="boss_chat",
			description="查看沟通列表，支持按发起方和时间筛选。返回项含稳定标识 uid，可用于 boss_chatmsg / boss_mark / boss_exchange。分页证据见 pagination.page / has_more（仅平台给出布尔 hasMore 时非 null）。",
			input_schema={
				"type": "object",
				"properties": {
					"from_who": {"type": "string", "enum": ["boss", "me"], "description": "筛选发起方"},
					"days": {"type": "integer", "minimum": 0, "maximum": 36500, "description": "只显示最近 N 天的记录"},
					"page": {"type": "integer", "minimum": 1, "maximum": 1000000, "description": "页码", "default": 1},
					"format": {
						"type": "string",
						"enum": ["html", "md", "csv", "json"],
						"description": "导出格式；指定后把沟通列表写入文件而不是返回列表",
					},
					"output_file": {"type": "string", "description": "导出文件路径（不指定则保存到配置的 export_dir）"},
					"raw": {"type": "boolean", "description": "为每条记录附加 raw 原始联系人对象，保留原始键名与编码；与 format 合用时不影响导出文件、快照与 diff"},
				},
				"required": [],
				# -o/--output 只在导出分支生效；CLI 对只有 output_file 的调用必返回 INVALID_PARAM。
				"if": {"required": ["output_file"]},
				"then": {"required": ["format"]},
			},
		),
		ToolDefinition(
			name="boss_me",
			description="获取当前登录用户信息（基本信息、简历、求职期望、投递记录）；仅 section=deliver 的信封 pagination 给出投递列表分页证据，has_more 仅平台返回布尔 hasMore 时有效，缺失或类型不明确时为 null",
			input_schema={
				"type": "object",
				"properties": {
					"section": {
						"type": "string",
						"enum": ["user", "resume", "expect", "deliver"],
						"description": "指定查看的部分",
					},
					"deliver_page": {"type": "integer", "minimum": 1, "maximum": 1000000, "description": "投递记录页码", "default": 1},
				},
				"required": [],
			},
		),
		ToolDefinition(
			name="boss_cities",
			description="列出支持的城市列表（约 44 个，含不限城市的「全国」）",
			input_schema={"type": "object", "properties": {}, "required": []},
		),
		ToolDefinition(
			name="boss_interviews",
			description="查看面试邀请列表",
			input_schema={"type": "object", "properties": {}, "required": []},
		),
		ToolDefinition(
			name="boss_history",
			description="查看浏览历史，支持 --page 翻页",
			input_schema={
				"type": "object",
				"properties": {
					"page": {"type": "integer", "minimum": 1, "maximum": 1000000, "description": "页码", "default": 1},
				},
				"required": [],
			},
		),
		ToolDefinition(
			name="boss_chatmsg",
			description="查看与指定好友的聊天消息历史；信封 pagination 给出所读消息页证据（page / has_more / has_more_source / total）",
			input_schema={
				"type": "object",
				"properties": {
					"security_id": {"type": "string", "description": "好友的 uid（推荐，取自 boss_chat，跨请求稳定）或 security_id"},
					"friend_uid": {"type": "string", "description": "已知稳定 uid 时直接读取消息：security_id 按本次请求的令牌使用，跳过沟通列表扫描"},
					"page": {"type": "integer", "minimum": 1, "maximum": 1000000, "description": "页码", "default": 1},
					"count": {"type": "integer", "minimum": 1, "maximum": 1000000, "description": "每页消息数量", "default": 20},
					"raw": {"type": "boolean", "description": "输出保真结构化消息字段（仍受合规门控）", "default": False},
				},
				"required": ["security_id"],
			},
		),
		ToolDefinition(
			name="boss_chat_summary",
			description="基于聊天历史生成结构化摘要与下一步建议；信封 pagination 给出所读消息页证据（page / has_more / has_more_source / total）",
			input_schema={
				"type": "object",
				"properties": {
					"security_id": {"type": "string", "description": "好友的 uid（推荐，取自 boss_chat，跨请求稳定）或 security_id"},
					"page": {"type": "integer", "minimum": 1, "maximum": 1000000, "description": "消息页码", "default": 1},
					"count": {"type": "integer", "minimum": 1, "maximum": 1000000, "description": "每页消息数量", "default": 20},
				},
				"required": ["security_id"],
			},
		),
		ToolDefinition(
			name="boss_mark",
			description="给联系人添加或移除标签（新招呼/沟通中/已约面/不合适/收藏等）",
			input_schema={
				"type": "object",
				"properties": {
					"security_id": {"type": "string", "description": "联系人的 uid（推荐）或 security_id"},
					"tag": {
						"type": "string",
						"minLength": 1,
						"enum": [
							"新招呼",
							"沟通中",
							"已约面",
							"已获取简历",
							"已交换电话",
							"已交换微信",
							"不合适",
							"牛人发起",
							"收藏",
							"1", "2", "3", "4", "5", "6", "7", "8", "11",
						],
						"description": "标签名称，或与之一一对应的数字 ID（1/2/3/4/5/6/7/8/11）；其他数字会被拒绝",
					},
					"remove": {"type": "boolean", "description": "是否移除标签", "default": False},
				},
				"required": ["security_id", "tag"],
			},
		),
		ToolDefinition(
			name="boss_exchange",
			description="请求交换联系方式（手机号或微信）",
			input_schema={
				"type": "object",
				"properties": {
					"security_id": {"type": "string", "description": "联系人的 uid（推荐）或 security_id"},
					"type": {"type": "string", "description": "交换类型", "enum": ["phone", "wechat"], "default": "phone"},
				},
				"required": ["security_id"],
			},
		),
		ToolDefinition(
			name="boss_apply",
			description="发起投递或立即沟通动作；按本地投递记录和待处理预约防重，结果未知时先核对、勿盲目重试",
			input_schema={
				"type": "object",
				"properties": {
					"security_id": {"type": "string", "minLength": 1, "description": "职位的 security_id"},
					"job_id": {"type": "string", "minLength": 1, "description": "职位的 encrypt_job_id"},
					"lid": {"type": "string", "description": "与 security_id 同一列表项的访问上下文（取自 search 结果，可选）"},
				},
				"required": ["security_id", "job_id"],
			},
		),
		ToolDefinition(
			name="boss_batch_greet",
			description="搜索后批量打招呼（上限 10）；支持关键词、城市、薪资、经验、学历、行业、规模、阶段与职位类型筛选，未传 limit 时默认最多 5 个；受本地 daily_greet_limit 每日上限约束（0 表示不限制），超出额度的候选记入 skipped",
			input_schema={
				"type": "object",
				"properties": {
					"query": {"type": "string", "minLength": 1, "description": "搜索关键词"},
					"city": {"type": "string", "description": "城市名称"},
					"salary": {"type": "string", "description": "薪资范围（如 20-50K）"},
					"experience": {"type": "string", "description": "经验要求（如 3-5年）"},
					"education": {"type": "string", "description": "学历要求（如 本科）"},
					# 与 Click 的 click.Choice 一致（batch-greet 只接受单值，不支持逗号多选）。
					"industry": {"type": "string", "enum": list(INDUSTRY_CODES), "description": "行业类型（可选值见 boss schema）"},
					"scale": {"type": "string", "enum": list(SCALE_CODES), "description": "公司规模（如 100-499人）"},
					"stage": {"type": "string", "enum": list(STAGE_CODES), "description": "融资阶段（如 已上市、A轮）"},
					"job_type": {"type": "string", "enum": list(JOB_TYPE_CODES), "description": "职位类型（全职/兼职/实习）"},
					"message": {"type": "string", "description": "自定义打招呼消息；缺省使用平台默认招呼语"},
					"exclude_keyword": {"type": "string", "description": "本地排除职位标题包含该关键词的岗位，支持逗号分隔多个（不区分大小写）"},
					"skip_direct_post": {"type": "boolean", "description": "跳过 ATS 直投岗位（仅当 atsDirectPost 为布尔 true 时跳过）", "default": False},
					"limit": {"type": "integer", "description": "最大打招呼数量", "default": 5, "minimum": 0, "maximum": 10},
					"dry_run": {"type": "boolean", "description": "预览模式", "default": False},
				},
				"required": ["query"],
			},
		),
		ToolDefinition(
			name="boss_show",
			description="按编号快速查看上次搜索或推荐结果中的职位详情；返回的 index_snapshot 给出编号所属快照的来源、页码、条数与保存时间",
			input_schema={
				"type": "object",
				"properties": {
					"number": {"type": "integer", "minimum": 1, "description": "职位编号（从搜索结果中获取，从 1 开始）"},
				},
				"required": ["number"],
			},
		),
		ToolDefinition(
			name="boss_export",
			description="导出搜索结果为 CSV / JSON / HTML 文件，支持 BOSS 直聘搜索页 URL 复用筛选条件。默认脱敏 job_id/security_id/boss_name，HTML 始终省略平台标识、招聘者姓名和薪资。不传 output_file 时 csv/json 在信封内返回 jobs 列表，html 在 data.content 返回报表正文。",
			input_schema={
				"type": "object",
				"properties": {
					"query": {"type": "string", "description": "搜索关键词；提供 url 时可省略"},
					"url": {"type": "string", "description": "BOSS 直聘搜索页完整 URL（可省略 query 直接复用网页筛选）"},
					"city": {"type": "string", "description": "城市名称（如 北京、广州）"},
					"salary": {"type": "string", "description": "薪资范围（如 20-50K）"},
					"experience": {"type": "string", "description": "经验要求，支持逗号分隔多选"},
					"education": {"type": "string", "description": "学历要求，支持逗号分隔多选"},
					"industry": {"type": "string", "description": "行业类型，支持逗号分隔多选"},
					"scale": {"type": "string", "description": "公司规模，支持逗号分隔多选"},
					"stage": {"type": "string", "description": "融资阶段，支持逗号分隔多选"},
					"job_type": {"type": "string", "description": "职位类型，支持逗号分隔多选"},
					"welfare": {"type": "string", "description": "福利筛选，逗号分隔 AND 逻辑（如 双休,五险一金）；需要逐个查详情，更慢、风控风险更高"},
					"active": {"type": "string", "description": "只导出 HR 活跃度不低于该档的职位；标准值 online / today / 3d / week / 2w / month / half-year，也支持 3day、3日 等别名；活跃度未知的职位被排除并计入 hints.active_filter"},
					"count": {"type": "integer", "minimum": 1, "description": "导出数量", "default": 50},
					"format": {"type": "string", "enum": ["csv", "json", "html"], "description": "输出格式", "default": "csv"},
					"output_file": {"type": "string", "description": "输出文件路径；不传时 csv/json 在信封内返回 jobs 列表，html 在 data.content 返回 HTML 正文"},
					"include_private": {"type": "boolean", "description": "CSV/JSON/stdout 保留 job_id/security_id/boss_name 明文；HTML 始终省略平台标识、招聘者姓名和薪资", "default": False},
				},
				"required": [],
				# query 与 url 至少给一个：两者都没有时 CLI 返回 INVALID_PARAM（Issue #1532）。
				"anyOf": [{"required": ["query"]}, {"required": ["url"]}],
			},
		),
		ToolDefinition(
			name="boss_pipeline",
			description="聚合聊天和面试数据，生成统一候选进度视图",
			input_schema={
				"type": "object",
				"properties": {
					"days_stale": {"type": "integer", "minimum": 0, "description": "超过 N 天未推进则标记为 follow_up", "default": 3},
				},
				"required": [],
			},
		),
		ToolDefinition(
			name="boss_follow_up",
			description="筛出需要优先跟进的候选项（未读、超时未推进、面试）",
			input_schema={
				"type": "object",
				"properties": {
					"days_stale": {"type": "integer", "minimum": 0, "description": "超过 N 天未推进视为待跟进", "default": 3},
				},
				"required": [],
			},
		),
		ToolDefinition(
			name="boss_digest",
			description="汇总新增职位、待跟进会话和面试项的只读日报（支持 md 输出便于邮件/飞书直发）",
			input_schema={
				"type": "object",
				"properties": {
					"days_stale": {"type": "integer", "minimum": 0, "maximum": 36500, "description": "超过 N 天未推进视为待跟进", "default": 3},
					"format": {"type": "string", "description": "输出格式", "enum": ["json", "md"], "default": "json"},
					"output": {"type": "string", "description": "Markdown 输出路径（仅 format=md 时生效，只给 output 会返回 INVALID_PARAM）"},
				},
				"required": [],
				# output 只在 md 分支生效：默认 json 下给出路径会被拒绝（Issue #1546）。
				"if": {"required": ["output"]},
				"then": {"required": ["format"], "properties": {"format": {"const": "md"}}},
			},
		),
		ToolDefinition(
			name="boss_config",
			description="查看和修改配置项",
			input_schema={
				"type": "object",
				"properties": {
					"action": {"type": "string", "enum": ["list", "get", "set", "reset"], "description": "操作类型"},
					"key": {"type": "string", "description": "配置项名称"},
					"value": {"type": "string", "description": "配置值（仅 set 时需要）"},
				},
				"required": ["action"],
				# key 只属于 get/set/reset（Issue #1532）；set 还需要 value。
				# list 分支显式禁止 key，与映射层的「list 不接受 key」同源
				# （Issue #2339）。
				"if": {"properties": {"action": {"enum": ["get", "set", "reset"]}}, "required": ["action"]},
				"then": {"required": ["key"]},
				"else": {"not": {"required": ["key"]}},
				"allOf": [
					{
						"if": {"properties": {"action": {"const": "set"}}, "required": ["action"]},
						"then": {"required": ["key", "value"]},
					},
					# value 只属于 set（Issue #2795）：其它 action 下映射层必然拒绝。
					{
						"if": {"properties": {"action": {"enum": ["list", "get", "reset"]}}, "required": ["action"]},
						"then": {"not": {"required": ["value"]}},
					},
				],
			},
		),
		ToolDefinition(
			name="boss_clean",
			description="清理过期缓存和临时文件",
			input_schema={
				"type": "object",
				"properties": {
					"dry_run": {"type": "boolean", "description": "仅预览不删除", "default": False},
					"all": {
						"type": "boolean",
						"description": "全量清理并删除防重记录（打招呼/投递、招聘者招呼与工作地点），之后可能重复招呼或发送；不能用于清理单个预约",
						"default": False,
					},
					"days": {
						"type": "integer",
						"minimum": 0,
						"maximum": 36500,
						"description": "清理超过指定天数的快照和导出文件",
						"default": 30,
					},
					"pending_claims": {
						"type": "string",
						"minLength": 32,
						"description": "释放失败信封中的 claim_reference；仅清除对应预约，不连带清理默认缓存；须单独使用，不能与 all 或显式 days 同时使用",
					},
				},
				"required": [],
				"not": {
					"required": ["pending_claims"],
					"anyOf": [
						{"properties": {"all": {"const": True}}, "required": ["all"]},
						{"required": ["days"]},
					],
				},
			},
		),
		ToolDefinition(
			name="boss_stats",
			description="投递转化漏斗统计（只读聚合打招呼、投递、候选池、监控数据，含本地日历日今日计数）",
			input_schema={
				"type": "object",
				"properties": {
					"days": {"type": "integer", "minimum": 0, "maximum": 36500, "description": "统计窗口天数", "default": 30},
					"format": {"type": "string", "enum": ["json", "html"], "description": "输出格式；html 生成自包含报表", "default": "json"},
					"output_file": {"type": "string", "description": "HTML 输出路径（仅 format=html 时生效，只给 output_file 会返回 INVALID_PARAM）"},
				},
				"required": [],
				# output_file 只在 html 分支生效：默认 json 下给出路径会被拒绝（Issue #1546）。
				"if": {"required": ["output_file"]},
				"then": {"required": ["format"], "properties": {"format": {"const": "html"}}},
			},
		),
		ToolDefinition(
			name="boss_agent_run",
			description="招聘自动化：运行一轮自动扫描、决策、阈值控制、执行和线索生成。MCP 缺省 dry_run=true 仅演练；真实执行需显式 dry_run=false（CLI `agent run` 自身缺省为 live）",
			input_schema={
				"type": "object",
				"properties": {
					"dry_run": {
						"type": "boolean",
						"description": "只演练决策，不执行真实平台动作；MCP 缺省 true，真实执行需显式传 false",
						"default": True,
					},
					"limit": {"type": "integer", "minimum": 1, "description": "本轮最多处理多少个会话"},
					"resume": {
						"type": "boolean",
						"default": False,
						"description": "仅在操作者明确确认已完成官方验证、已核实未确认动作并要求恢复时设为 true；保留已确认动作和队列 checkpoint，普通 run 不解除停止状态",
					},
				},
				"required": [],
				# resume 必须显式 dry_run=false：缺省 true 时映射层（与 CLI）拒绝
				# `--dry-run --resume`，schema 不能放行这个必失败组合（Issue #2798，
				# 同 #1591 的保护）。
				"if": {"properties": {"resume": {"const": True}}, "required": ["resume"]},
				"then": {"properties": {"dry_run": {"const": False}}, "required": ["dry_run"]},
			},
		),
		ToolDefinition(
			name="boss_agent_train",
			description="招聘自动化：训练校准模式，默认演练满足阈值的动作",
			input_schema={
				"type": "object",
				"properties": {
					"limit": {"type": "integer", "minimum": 1, "description": "本轮最多处理多少个会话"},
				},
				"required": [],
			},
		),
		ToolDefinition(
			name="boss_agent_review",
			description="招聘自动化兼容接口：查看旧版本遗留的人工复核队列",
			input_schema={"type": "object", "properties": {}, "required": []},
		),
		ToolDefinition(
			name="boss_agent_review_approve",
			description="招聘自动化兼容接口：处理旧版本复核项并写入 pending 队列",
			input_schema={
				"type": "object",
				"properties": {
					"id": {"type": "string", "description": "review item id"},
				},
				"required": ["id"],
			},
		),
		ToolDefinition(
			name="boss_agent_review_reject",
			description="招聘自动化兼容接口：拒绝旧版本复核项并记录跳过事件",
			input_schema={
				"type": "object",
				"properties": {
					"id": {"type": "string", "description": "review item id"},
					"reason": {"type": "string", "default": "human-rejected", "description": "拒绝原因"},
				},
				"required": ["id"],
			},
		),
		ToolDefinition(
			name="boss_agent_pending",
			description="招聘自动化兼容接口：查看旧版本遗留的待执行动作队列",
			input_schema={"type": "object", "properties": {}, "required": []},
		),
		ToolDefinition(
			name="boss_agent_stats",
			description="招聘自动化：查看执行、跳过、历史队列和熔断统计",
			input_schema={"type": "object", "properties": {}, "required": []},
		),
		ToolDefinition(
			name="boss_agent_history",
			description="招聘自动化：按本地 action-log 的追加顺序倒序查看历史，可按状态筛选；pagination.skipped_oversized_lines 报告本次扫描跳过的超限行数",
			input_schema={
				"type": "object",
				"properties": {
					"limit": {
						"type": "integer",
						"minimum": 1,
						"maximum": 500,
						"default": 50,
						"description": "最多返回多少条最新事件",
					},
					"status": {
						"type": "string",
						"enum": [status.value for status in EventStatus],
						"description": "只返回指定状态的事件",
					},
				},
				"required": [],
			},
		),
		ToolDefinition(
			name="boss_agent_stop",
			description="招聘自动化：打开熔断，停止后续自动执行",
			input_schema={
				"type": "object",
				"properties": {
					"reason": {"type": "string", "description": "熔断原因", "default": "manual-stop"},
				},
				"required": [],
			},
		),
		ToolDefinition(
			name="boss_ai_reply",
			description="基于招聘者消息生成回复草稿（2-3 条候选，支持简历参考和语气偏好）",
			input_schema={
				"type": "object",
				"properties": {
					"recruiter_message": {"type": "string", "description": "招聘者消息文本"},
					"context": {"type": "string", "description": "会话上下文（可选）"},
					"resume": {"type": "string", "description": "参考简历名称（可选）"},
					"tone": {
						"type": "string",
						"description": "语气偏好",
						"enum": ["简洁专业", "热情积极", "谨慎确认"],
						"default": "简洁专业",
					},
				},
				"required": ["recruiter_message"],
			},
		),
		ToolDefinition(
			name="boss_ai_interview_prep",
			description="基于目标职位描述生成模拟面试题与准备建议（支持简历参考定制题目）",
			input_schema={
				"type": "object",
				"properties": {
					"jd_text": {"type": "string", "description": "目标职位描述文本"},
					"resume": {"type": "string", "description": "参考简历名称（可选）"},
					"count": {"type": "integer", "minimum": 1, "description": "题量，默认 10", "default": 10},
				},
				"required": ["jd_text"],
			},
		),
		ToolDefinition(
			name="boss_ai_chat_coach",
			description="基于聊天记录诊断沟通状态并给出下一步行动建议与现成消息模板",
			input_schema={
				"type": "object",
				"properties": {
					"chat_text": {"type": "string", "description": "聊天记录文本"},
					"resume": {"type": "string", "description": "参考简历名称（可选）"},
					"style": {
						"type": "string",
						"description": "沟通风格偏好（如 简洁专业/积极主动/谨慎稳重）",
						"default": "简洁专业",
					},
				},
				"required": ["chat_text"],
			},
		),
		ToolDefinition(
			name="boss_resume_list",
			description="列出所有本地简历（名称、创建时间、关联职位数）",
			input_schema={"type": "object", "properties": {}, "required": []},
		),
		ToolDefinition(
			name="boss_resume_show",
			description="查看指定简历的完整内容（基本信息、教育、工作经历、技能、项目）",
			input_schema={
				"type": "object",
				"properties": {
					"name": {"type": "string", "description": "简历名称"},
				},
				"required": ["name"],
			},
		),
		ToolDefinition(
			name="boss_resume_init",
			description="从默认模板初始化一份本地简历；同名简历已存在时拒绝，不覆盖现有内容。只写本机，不访问平台。",
			input_schema={
				"type": "object",
				"properties": {
					"name": {"type": "string", "minLength": 1, "description": "简历名称（省略时为 default）"},
					"template": {
						"type": "string",
						"enum": ["default"],
						"default": "default",
						"description": "模板名称；当前仅提供 default",
					},
				},
				"required": [],
			},
		),
		ToolDefinition(
			name="boss_resume_delete",
			description=(
				"删除一份本地简历及其职位关联；不可恢复，只影响本机文件。"
				"删除前先用 boss_resume_list 核对简历名称。"
			),
			input_schema={
				"type": "object",
				"properties": {
					"name": {"type": "string", "minLength": 1, "description": "要删除的简历名称"},
				},
				"required": ["name"],
			},
		),
		ToolDefinition(
			name="boss_resume_clone",
			description=(
				"把一份本地简历复制成新版本；目标名称已存在时拒绝，不覆盖现有内容。"
				"只写本机文件，不访问平台。"
			),
			input_schema={
				"type": "object",
				"properties": {
					"name": {"type": "string", "minLength": 1, "description": "源简历名称"},
					"new_name": {"type": "string", "minLength": 1, "description": "新简历名称"},
				},
				"required": ["name", "new_name"],
			},
		),
		ToolDefinition(
			name="boss_resume_diff",
			description="对比两份本地简历的字段差异，返回字段级差异列表；只读本机文件，不访问平台。",
			input_schema={
				"type": "object",
				"properties": {
					"name1": {"type": "string", "minLength": 1, "description": "第一份简历名称"},
					"name2": {"type": "string", "minLength": 1, "description": "第二份简历名称"},
				},
				"required": ["name1", "name2"],
			},
		),
		ToolDefinition(
			name="boss_resume_link",
			description=(
				"把职位关联到本地简历，写本机关联表，不产生平台请求；"
				"之后可用 boss_resume_applications 查看关联与状态。"
			),
			input_schema={
				"type": "object",
				"properties": {
					"name": {"type": "string", "minLength": 1, "description": "简历名称"},
					"security_id": {"type": "string", "minLength": 1, "description": "职位访问标识（从搜索结果获取）"},
					"job_id": {"type": "string", "minLength": 1, "description": "职位 ID（从搜索结果获取）"},
					"title": {"type": "string", "description": "职位名称（可选，仅用于本地展示）"},
					"company": {"type": "string", "description": "公司名称（可选，仅用于本地展示）"},
				},
				"required": ["name", "security_id", "job_id"],
			},
		),
		ToolDefinition(
			name="boss_resume_applications",
			description="查看指定本地简历关联的所有职位及状态；只读本机关联表，不访问平台。",
			input_schema={
				"type": "object",
				"properties": {
					"name": {"type": "string", "minLength": 1, "description": "简历名称"},
				},
				"required": ["name"],
			},
		),
		ToolDefinition(
			name="boss_resume_export",
			description=(
				"把本地简历导出为 JSON / HTML / PDF 文件；PDF 需要本机浏览器内核（与 CLI 一致）。"
				"只读本机简历文件，不访问平台；json 省略 output_file 时在 data 中返回简历 JSON，"
				"html / pdf 省略时保存到默认导出路径。"
			),
			input_schema={
				"type": "object",
				"properties": {
					"name": {"type": "string", "minLength": 1, "description": "简历名称"},
					"format": {
						"type": "string",
						"enum": ["pdf", "json", "html"],
						"default": "json",
						"description": "导出格式；pdf 需要本机安装浏览器内核",
					},
					"output_file": {"type": "string", "description": "输出文件路径（不指定则保存到默认导出目录）"},
				},
				"required": ["name"],
			},
		),
		ToolDefinition(
			name="boss_resume_import",
			description=(
				"从 JSON 文件导入本地简历；force=true 覆盖同名简历并丢弃本地已有编辑。"
				"只写本机文件，不访问平台。"
			),
			input_schema={
				"type": "object",
				"properties": {
					"file_path": {"type": "string", "minLength": 1, "description": "要导入的 JSON 文件路径"},
					"force": {"type": "boolean", "default": False, "description": "覆盖同名简历"},
				},
				"required": ["file_path"],
			},
		),
		ToolDefinition(
			name="boss_resume_edit",
			description=(
				"编辑本地简历的一个文本叶子字段（如 title、personal_info.layout）；"
				"字段路径与取值由 CLI 校验。只写本机文件，不访问平台。"
			),
			input_schema={
				"type": "object",
				"properties": {
					"name": {"type": "string", "minLength": 1, "description": "简历名称"},
					"field": {"type": "string", "minLength": 1, "description": "字段路径（如 title、personal_info.layout）"},
					"value": {
						"type": "string",
						"description": "新值；MCP 侧必须非空，清空字段请使用 CLI 的 resume edit --value \"\"",
					},
				},
				"required": ["name", "field", "value"],
			},
		),
		ToolDefinition(
			name="boss_ai_analyze_jd",
			description="分析职位描述并评估简历匹配度，输出匹配分数和差距分析",
			input_schema={
				"type": "object",
				"properties": {
					"jd_text": {"type": "string", "description": "职位描述文本（与 job_id 二选一）"},
					"job_id": {"type": "string", "description": "从缓存读取职位描述的 job_id（与 jd_text 二选一）"},
					"resume": {"type": "string", "description": "对比的本地简历名称"},
				},
				"required": ["resume"],
				# 两个 JD 来源互斥且至少给一个：同时给出或都不给时 CLI 返回
				# INVALID_PARAM（Issue #1529、#1576）。
				"not": {"required": ["jd_text", "job_id"]},
				"anyOf": [
					{"required": ["jd_text"]},
					{"required": ["job_id"]},
				],
			},
		),
		ToolDefinition(
			name="boss_ai_optimize",
			description="基于目标职位描述优化简历（输出优化后结构，不直接写回磁盘）",
			input_schema={
				"type": "object",
				"properties": {
					"resume": {"type": "string", "description": "简历名称"},
					"jd_text": {"type": "string", "description": "目标职位描述"},
				},
				"required": ["resume", "jd_text"],
			},
		),
		ToolDefinition(
			name="boss_ai_suggest",
			description="基于目标职位给出简历改进建议（按优先级排序，不修改简历）",
			input_schema={
				"type": "object",
				"properties": {
					"resume": {"type": "string", "description": "简历名称"},
					"jd_text": {"type": "string", "description": "目标职位描述"},
				},
				"required": ["resume", "jd_text"],
			},
		),
		ToolDefinition(
			name="boss_ai_fit",
			description="基于本地简历和候选池已缓存职位详情生成逐岗匹配度、能力缺口和关键词命中报告",
			input_schema={
				"type": "object",
				"properties": {
					"resume": {"type": "string", "description": "简历名称"},
					"limit": {"type": "integer", "minimum": 1, "description": "最多分析的候选池职位数", "default": 20},
				},
				"required": ["resume"],
			},
		),
		ToolDefinition(
			name="boss_ai_suggest_keywords",
			description="基于候选池职位分析推荐搜索关键词组合",
			input_schema={
				"type": "object",
				"properties": {
					"limit": {"type": "integer", "minimum": 1, "description": "候选池职位数上限", "default": 20},
				},
				"required": [],
			},
		),
		ToolDefinition(
			name="boss_ai_resume_optimize",
			description="基于目标岗位优化简历措辞（仅建议，不修改简历）",
			input_schema={
				"type": "object",
				"properties": {
					"resume": {"type": "string", "description": "简历名称"},
					"jd_text": {"type": "string", "description": "目标职位描述文本"},
					"job_id": {"type": "string", "description": "从缓存读取职位描述的 job_id（与 jd_text 二选一）"},
				},
				"required": ["resume"],
				# 两个 JD 来源互斥且至少给一个：同时给出或都不给时 CLI 返回
				# INVALID_PARAM（Issue #1529、#1576）。
				"not": {"required": ["jd_text", "job_id"]},
				"anyOf": [
					{"required": ["jd_text"]},
					{"required": ["job_id"]},
				],
			},
		),
		ToolDefinition(
			name="boss_ai_cover_letter",
			description="基于本地简历与目标岗位起草求职信/自我介绍草稿（仅草稿，不发送），可选有界评审-修订",
			input_schema={
				"type": "object",
				"properties": {
					"resume": {"type": "string", "description": "简历名称"},
					"jd_text": {"type": "string", "description": "目标职位描述文本"},
					"job_id": {"type": "string", "description": "从缓存读取职位描述的 job_id（与 jd_text 二选一）"},
					"tone": {
						"type": "string",
						"description": "求职信语气",
						"enum": ["简洁专业", "热情积极", "谨慎稳重"],
						"default": "简洁专业",
					},
					"lang": {"type": "string", "description": "输出语言（zh 中文 / en 英文）", "enum": ["zh", "en"], "default": "zh"},
					"review_rounds": {
						"type": "integer",
						"minimum": 0,
						"maximum": 3,
						"default": 0,
						"description": "评审-修订轮数：0=单次生成（默认），1-3=最多评审轮数，硬上限 3",
					},
				},
				"required": ["resume"],
				# 两个 JD 来源互斥且至少给一个：同时给出或都不给时 CLI 返回
				# INVALID_PARAM（Issue #1529、#1576）。
				"not": {"required": ["jd_text", "job_id"]},
				"anyOf": [
					{"required": ["jd_text"]},
					{"required": ["job_id"]},
				],
			},
		),
		ToolDefinition(
			name="boss_watch_list",
			description="列出所有已保存的监控条件",
			input_schema={"type": "object", "properties": {}, "required": []},
		),
		ToolDefinition(
			name="boss_watch_run",
			description="执行监控并返回新增职位列表；name 与 all 互斥，必须且只能提供一个",
			input_schema={
				"type": "object",
				"properties": {
					# 与 CLI `watch run` 同口径：`all=true` 跑全部已保存 watch，
					# 部分记录损坏 / 命中风控时 CLI 有专门口径（Issue #2695）。
					"name": {"type": "string", "description": "监控名称；与 all 互斥"},
					"all": {"type": "boolean", "description": "运行所有已保存的监控；与 name 互斥"},
				},
				"required": [],
				# CLI 用「name 或 all 恰好一个」拒绝缺省与同时给出；schema 必须
				# 编码同一约束，否则「schema 合法但命令必失败」（Issue #2792）。
				# all=false 等同省略，与 name 同时出现不算冲突。not 的子 schema 必须
				# 同时要求两个键，否则 name-only 会被误拒（Issue #2794）。
				"anyOf": [
					{"required": ["name"]},
					{"properties": {"all": {"const": True}}, "required": ["all"]},
				],
				"not": {"required": ["name", "all"], "properties": {"all": {"const": True}}},
			},
		),
		ToolDefinition(
			name="boss_preset_list",
			description="列出所有搜索预设",
			input_schema={"type": "object", "properties": {}, "required": []},
		),
		ToolDefinition(
			name="boss_shortlist_list",
			description="查看候选池中的所有职位",
			input_schema={"type": "object", "properties": {}, "required": []},
		),
		ToolDefinition(
			name="boss_favorites_list",
			description="预览 BOSS 职位收藏单页及有效状态（不落库）。分页证据见 pagination.has_more / has_more_source（缺失 hasMore 时为 null）。",
			input_schema={
				"type": "object",
				"properties": {
					"page": {"type": "integer", "minimum": 1, "maximum": 1000000, "default": 1, "description": "页码"},
				},
				"required": [],
			},
		),
		ToolDefinition(
			name="boss_favorites_sync",
			description=(
				"把 BOSS 职位收藏同步到本地候选池：远端只读拉取，本地按 job_id upsert 并刷新访问 ID。"
				"分页受安全上限约束，data.pages_scanned / truncated 报告完整性，"
				"重复页仍声明有后续时计数只覆盖已扫描前缀。"
			),
			input_schema={"type": "object", "properties": {}, "required": []},
		),
		ToolDefinition(
			name="boss_shortlist_add",
			description="将职位加入本地候选池，可附加本地标签和备注",
			input_schema={
				"type": "object",
				"properties": {
					"security_id": {"type": "string", "minLength": 1, "description": "职位安全 ID"},
					"job_id": {"type": "string", "minLength": 1, "description": "加密职位 ID"},
					"title": {"type": "string", "default": "", "description": "职位名称（可选，便于本地列表识别）"},
					"company": {"type": "string", "default": "", "description": "公司名称（可选）"},
					"city": {"type": "string", "default": "", "description": "城市（可选）"},
					"salary": {"type": "string", "default": "", "description": "薪资（可选）"},
					"source": {
						"type": "string",
						"default": None,
						"description": (
							"来源，如 search/recommend/show/manual；省略时新记录记为 manual，"
							"重复加入保留原来源；不能为空白"
						),
					},
					"lid": {"type": "string", "default": "", "description": "与 security_id 同一列表项的访问上下文（可选；不推断有效期）"},
					"tags": {"type": "string", "description": "本地标签，逗号分隔"},
					"note": {"type": "string", "description": "本地备注"},
				},
				"required": ["security_id", "job_id"],
			},
		),
		ToolDefinition(
			name="boss_shortlist_annotate",
			description="更新本地候选池职位的标签和备注；至少提供 add_tags、remove_tags 或 note 之一",
			input_schema={
				"type": "object",
				"properties": {
					"security_id": {"type": "string", "description": "职位安全 ID"},
					"job_id": {"type": "string", "description": "加密职位 ID"},
					"add_tags": {"type": "array", "items": {"type": "string", "minLength": 1}, "minItems": 1, "description": "要添加的本地标签（每个标签不能为空）"},
					"remove_tags": {"type": "array", "items": {"type": "string", "minLength": 1}, "minItems": 1, "description": "要移除的本地标签（每个标签不能为空）"},
					"note": {"type": "string", "description": "替换本地备注；空串表示清空"},
				},
				"required": ["security_id", "job_id"],
				# 空 note 是「清空备注」的合法意图，所以只约束至少给一个修改字段。
				"anyOf": [
					{"required": ["add_tags"]},
					{"required": ["remove_tags"]},
					{"required": ["note"]},
				],
			},
		),
		ToolDefinition(
			name="boss_shortlist_compare",
			description="本地对比候选池职位，可按标签过滤",
			input_schema={
				"type": "object",
				"properties": {
					"tag": {"type": "string", "minLength": 1, "description": "只比较包含该标签的本地候选职位；省略时比较全部"},
				},
				"required": [],
			},
		),
		ToolDefinition(
			name="boss_shortlist_remove",
			description="从候选池移除职位",
			input_schema={
				"type": "object",
				"properties": {
					"security_id": {"type": "string", "description": "职位安全 ID"},
					"job_id": {"type": "string", "description": "加密职位 ID"},
				},
				"required": ["security_id", "job_id"],
			},
		),
		ToolDefinition(
			name="boss_preset_add",
			description="保存搜索预设",
			input_schema={
				"type": "object",
				"properties": {
					"name": {"type": "string", "minLength": 1, "description": "预设名称"},
					"query": {"type": "string", "minLength": 1, "description": "搜索关键词"},
					"city": {"type": "string", "description": "城市（可选）"},
					"salary": {"type": "string", "description": "薪资范围（可选）"},
					"experience": {"type": "string", "description": "经验要求（可选）"},
					"education": {"type": "string", "description": "学历要求（可选）"},
					# preset/watch 的 add 用 click.Choice 校验，只接受单值。
					"industry": {"type": "string", "enum": list(INDUSTRY_CODES), "description": "行业类型（可选）"},
					"scale": {"type": "string", "enum": list(SCALE_CODES), "description": "公司规模（可选）"},
					"stage": {"type": "string", "enum": list(STAGE_CODES), "description": "融资阶段（可选）"},
					"job_type": {"type": "string", "enum": list(JOB_TYPE_CODES), "description": "职位类型（可选）"},
					"welfare": {"type": "string", "description": "福利筛选（可选）"},
					"active": {
						"type": "string",
						"minLength": 1,
						"description": "HR 活跃度下限（可选）：online / today / 3d / week / 2w / month / half-year，也支持 3day、3日 等 CLI 别名；不设筛选请省略",
					},
				},
				"required": ["name", "query"],
			},
		),
		ToolDefinition(
			name="boss_preset_remove",
			description="删除指定搜索预设",
			input_schema={
				"type": "object",
				"properties": {
					"name": {"type": "string", "description": "预设名称"},
				},
				"required": ["name"],
			},
		),
		ToolDefinition(
			name="boss_watch_add",
			description="保存增量监控的搜索条件",
			input_schema={
				"type": "object",
				"properties": {
					"name": {"type": "string", "minLength": 1, "description": "监控名称"},
					"query": {"type": "string", "minLength": 1, "description": "搜索关键词"},
					"city": {"type": "string", "description": "城市（可选）"},
					"salary": {"type": "string", "description": "薪资范围（可选）"},
					"experience": {"type": "string", "description": "经验要求（可选）"},
					"education": {"type": "string", "description": "学历要求（可选）"},
					# preset/watch 的 add 用 click.Choice 校验，只接受单值。
					"industry": {"type": "string", "enum": list(INDUSTRY_CODES), "description": "行业类型（可选）"},
					"scale": {"type": "string", "enum": list(SCALE_CODES), "description": "公司规模（可选）"},
					"stage": {"type": "string", "enum": list(STAGE_CODES), "description": "融资阶段（可选）"},
					"job_type": {"type": "string", "enum": list(JOB_TYPE_CODES), "description": "职位类型（可选）"},
					"welfare": {"type": "string", "description": "福利筛选（可选）"},
					# 与 CLI `watch add --active` / 向导 add 动作同口径（Issue #2704）。
					"active": {"type": "string", "minLength": 1, "description": "HR 活跃度下限：online / today / 3d / week / 2w / month / half-year（可选，也认 3day、3日 等写法）"},
				},
				"required": ["name", "query"],
			},
		),
		ToolDefinition(
			name="boss_watch_remove",
			description="删除指定监控",
			input_schema={
				"type": "object",
				"properties": {
					"name": {"type": "string", "description": "监控名称"},
				},
				"required": ["name"],
			},
		),
		ToolDefinition(
			name="boss_hr_whoami",
			description="招聘者模式：查看当前登录态是否处于招聘者侧。identity 为 1 才算就绪；profile_recruit 只回显，不切换身份",
			input_schema={"type": "object", "properties": {}, "required": []},
		),
		ToolDefinition(
			name="boss_hr_applications",
			description="招聘者模式：查看候选人投递申请列表；结果信封 pagination 给出平台 hasMore 证据（缺失为 null）",
			input_schema={
				"type": "object",
				"properties": {
					"job_id": {"type": "string", "description": "按职位筛选（可选）"},
					"label_id": {"type": "integer", "minimum": 0, "description": "标签筛选（0=全部, 1=新招呼, 2=沟通中）", "default": 0},
					"page": {"type": "integer", "minimum": 1, "description": "页码", "default": 1},
				},
				"required": [],
			},
		),
		ToolDefinition(
			name="boss_hr_candidates",
			description="招聘者模式：搜索候选人；结果信封 pagination 给出平台 hasMore 证据（缺失为 null）",
			input_schema={
				"type": "object",
				"properties": {
					"query": {"type": "string", "description": "搜索关键词（可选，不传时返回默认候选集）"},
					"city": {"type": "string", "description": "城市筛选（cityCode，如 101020100；-2=全国）"},
					"job_id": {"type": "string", "description": "按职位筛选"},
					"experience": {"type": "string", "description": "经验要求，如 -3,-3（应届）/ -1,-1（不限）"},
					"degree": {"type": "string", "description": "学历要求，如 201,201 / -1,-1"},
					"age": {"type": "string", "description": "年龄范围，如 20,25"},
					"school_level": {"type": "string", "description": "学校层次（如 1101）"},
					"activeness": {"type": "string", "description": "活跃度，如 2"},
					"source": {"type": "string", "description": "来源编码（默认 4）"},
					"salary": {"type": "string", "description": "薪资范围，如 -1,3"},
					"select": {"type": "boolean", "description": "是否带 select=true", "default": False},
					"page": {"type": "integer", "minimum": 1, "description": "页码", "default": 1},
				},
				"required": [],
			},
		),
		ToolDefinition(
			name="boss_hr_recommendations",
			description="招聘者模式：读取推荐牛人完整卡片和首次开聊所需参数；结果信封 pagination 给出平台 hasMore 证据（缺失为 null）",
			input_schema={
				"type": "object",
				"properties": {
					"job_id": {"type": "string", "description": "招聘职位的加密 ID"},
					"page": {"type": "integer", "minimum": 1, "description": "页码", "default": 1},
				},
				"required": ["job_id"],
			},
		),
		ToolDefinition(
			name="boss_hr_greet",
			description="招聘者模式：单次建立会话、发送首次招呼；需操作者明确批准，不发送已读回执",
			input_schema={
				"type": "object",
				"properties": {
					"geek_id": {"type": "string", "description": "推荐卡片 encryptGeekId"},
					"job_id": {"type": "string", "description": "推荐卡片 encryptJobId"},
					"expect_id": {"type": "string", "description": "推荐卡片 expectId"},
					"lid": {"type": "string", "description": "推荐卡片 lid"},
					"security_id": {"type": "string", "description": "推荐卡片 securityId"},
					"suid": {"type": "string", "description": "可选 suid，当前通常为空", "default": ""},
					"message": {"type": "string", "description": "首次招呼内容"},
					"yes": {"type": "boolean", "default": False, "description": "人工确认位；只有操作者明确批准此候选人和话术后才置 true，不得自行推断或在确认失败后自动改为 true"},
					"dry_run": {"type": "boolean", "default": False, "description": "只预览候选人和话术，不发送"},
				},
				"required": ["geek_id", "job_id", "expect_id", "lid", "security_id", "message"],
			},
		),
		ToolDefinition(
			name="boss_hr_collect",
			description="招聘者模式：收藏推荐牛人详情上的候选人（网页右上角星标）；需操作者明确批准，只加入一次，不含取消和列表",
			input_schema={
				"type": "object",
				"properties": {
					"geek_id": {"type": "string", "description": "推荐卡片 encryptGeekId（即收藏接口 encryptMarkId）"},
					"security_id": {"type": "string", "description": "推荐卡片 securityId"},
					"yes": {
						"type": "boolean",
						"default": False,
						"description": "人工确认位；只有操作者明确批准收藏该候选人后才置 true，不得自行推断",
					},
					"dry_run": {"type": "boolean", "default": False, "description": "只预览，不请求平台"},
				},
				"required": ["geek_id", "security_id"],
			},
		),
		ToolDefinition(
			name="boss_hr_location",
			description="招聘者模式：向已有会话发送工作地点卡片；需操作者明确批准，同一会话不重复发送",
			input_schema={
				"type": "object",
				"properties": {
					"friend_id": {"type": "integer", "minimum": 1, "description": "候选人会话 friend_id"},
					"yes": {
						"type": "boolean",
						"default": False,
						"description": "人工确认位；只有操作者明确批准向该会话发送工作地点后才置 true，不得自行推断",
					},
					"dry_run": {"type": "boolean", "default": False, "description": "只预览，不请求平台、不写发送记录"},
				},
				"required": ["friend_id"],
			},
		),
		ToolDefinition(
			name="boss_hr_chat",
			description="招聘者模式：查看与候选人的沟通列表（含未读数和最近消息摘要）；结果信封 pagination 给出平台 hasMore 证据（缺失为 null）",
			input_schema={
				"type": "object",
				"properties": {
					"page": {"type": "integer", "minimum": 1, "description": "页码", "default": 1},
					"job_id": {"type": "string", "description": "按职位筛选"},
					"label_id": {"type": "integer", "minimum": 0, "description": "标签筛选（0=全部, 1=新招呼, 2=沟通中）", "default": 0},
					"summary_limit": {
						"type": "integer",
						"description": "最多给前多少个会话补最近消息（每 50 个一次串行请求；0=不请求，上限 300）",
						"default": 100,
						"minimum": 0,
						"maximum": 300,
					},
				},
				"required": [],
			},
		),
		ToolDefinition(
			name="boss_hr_chatmsg",
			description="招聘者模式：查看与指定候选人的聊天消息历史；信封 pagination 给出游标分页证据（has_more / next_max_msg_id）",
			input_schema={
				"type": "object",
				"properties": {
					"friend_id": {"type": "integer", "minimum": 1, "description": "候选人会话 friend_id"},
					"count": {"type": "integer", "minimum": 1, "description": "消息数量", "default": 20},
					"max_msg_id": {"type": "integer", "minimum": 1, "description": "向前翻页的最大消息 ID"},
				},
				"required": ["friend_id"],
			},
		),
		ToolDefinition(
			name="boss_hr_last_messages",
			description="招聘者模式：批量查看候选人最近消息摘要；按页取沟通列表时信封 pagination 给出平台 hasMore 证据（--friend-id 直查为 null）",
			input_schema={
				"type": "object",
				"properties": {
					"friend_ids": {
						"type": "array",
						"items": {"type": "integer", "minimum": 1},
						"minItems": 1,
						"description": "候选人会话 friend_id 列表；不传时从 hr chat 页获取当前页候选人",
					},
					"page": {"type": "integer", "minimum": 1, "description": "沟通列表页码", "default": 1},
					"job_id": {"type": "string", "description": "按职位筛选"},
					"label_id": {"type": "integer", "minimum": 0, "description": "标签筛选（0=全部, 1=新招呼, 2=沟通中）", "default": 0},
					"limit": {
						"type": "integer",
						"description": "最多查询多少个会话（每 50 个一次串行请求，上限 300）",
						"default": 100,
						"minimum": 1,
						"maximum": 300,
					},
				},
				"required": [],
			},
		),
		ToolDefinition(
			name="boss_hr_resume",
			description="招聘者模式：查看候选人在线简历",
			input_schema={
				"type": "object",
				"properties": {
					"geek_id": {"type": "string", "description": "候选人 encryptGeekId（请求参数 uid）"},
					"job_id": {"type": "string", "description": "职位 encryptJobId（请求参数 encryptJid）"},
					"security_id": {"type": "string", "description": "候选人的 security_id"},
					"raw": {"type": "boolean", "description": "输出原始 API 数据", "default": False},
				},
				"required": ["geek_id", "job_id", "security_id"],
			},
		),
		ToolDefinition(
			name="boss_hr_exchange",
			description="招聘者模式：请求交换候选人手机号或微信",
			input_schema={
				"type": "object",
				"properties": {
					"friend_id": {"type": "integer", "minimum": 1, "description": "候选人会话 friend_id"},
					"type": {"type": "string", "description": "交换类型", "enum": ["phone", "wechat"], "default": "phone"},
				},
				"required": ["friend_id"],
			},
		),
		ToolDefinition(
			name="boss_hr_reply",
			description="招聘者模式：回复候选人消息",
			input_schema={
				"type": "object",
				"properties": {
					"friend_id": {"type": "integer", "minimum": 1, "description": "候选人会话 friend_id"},
					"message": {"type": "string", "minLength": 1, "description": "回复消息内容"},
				},
				"required": ["friend_id", "message"],
			},
		),
		ToolDefinition(
			name="boss_hr_request_resume",
			description="招聘者模式：请求候选人分享附件简历",
			input_schema={
				"type": "object",
				"properties": {
					"friend_id": {"type": "integer", "minimum": 1, "description": "候选人会话 friend_id"},
				},
				"required": ["friend_id"],
			},
		),
		ToolDefinition(
			name="boss_hr_jobs",
			description="招聘者模式：查看职位管理列表，或执行上线/下线操作",
			input_schema={
				"type": "object",
				"properties": {
					"action": {"type": "string", "description": "操作类型", "enum": ["list", "online", "offline"], "default": "list"},
					"job_id": {"type": "string", "description": "职位 ID（online/offline 时必填）"},
					"page": {"type": "integer", "minimum": 1, "description": "职位管理列表页码，仅 list 使用", "default": 1},
				},
				"required": [],
				# online/offline 需要 job_id：缺参时映射层返回 INVALID_PARAM（Issue #1532）。
				# page 只属于 list，但显式 page=1 是默认值，映射层按 #2339 容忍；
				# list 分支禁止 job_id，否则「schema 合法但命令必失败」（Issue #2795）。
				"if": {"properties": {"action": {"enum": ["online", "offline"]}}, "required": ["action"]},
				"then": {"required": ["job_id"], "properties": {"page": {"const": 1}}},
				"else": {"not": {"required": ["job_id"]}},
			},
		),
		ToolDefinition(
			name="boss_hr_accept_resume",
			description="招聘者模式：同意指定候选人的附件简历请求；仅在操作者明确批准后传 yes=true，不自动下载或重试",
			input_schema={
				"type": "object",
				"properties": {
					"friend_id": {"type": "integer", "minimum": 1, "description": "候选人会话 friend_id"},
					"message_id": {"type": "integer", "minimum": 1, "description": "附件简历请求消息 mid"},
					"yes": {"type": "boolean", "default": False, "description": "操作者已明确批准同意这条请求"},
					"dry_run": {"type": "boolean", "default": False, "description": "只预览，不请求平台"},
				},
				"required": ["friend_id", "message_id"],
			},
		),
		ToolDefinition(
			name="boss_hr_download_resume",
			description="招聘者模式：下载指定候选人已收到且允许访问的附件简历；不自动同意、不覆盖已有文件",
			input_schema={
				"type": "object",
				"properties": {
					"friend_id": {"type": "integer", "minimum": 1, "description": "候选人会话 friend_id"},
					"message_id": {"type": "integer", "minimum": 1, "description": "已收到附件的消息 mid，不是请求 mid"},
					"output": {"type": "string", "description": "本地输出文件路径，扩展名必须匹配附件格式"},
				},
				"required": ["friend_id", "message_id", "output"],
			},
		),
		ToolDefinition(
			name="boss_hr_jobs_detail",
			description="招聘者模式：查看指定职位的完整详情（包括岗位描述 postDescription）",
			input_schema={
				"type": "object",
				"properties": {
					"enc_job_id": {"type": "string", "description": "职位的加密 ID（encryptJobId）"},
				},
				"required": ["enc_job_id"],
			},
		),
	]


#: 必填但允许空串的参数：CLI 不拒绝它们，声明 minLength 会挡掉当前合法的调用。
#: `hr greet --lid` 是唯一一处「required 但平台可能给空值」的上下文字段：
#: lid 只作访问上下文，CLI 只拒绝空白目标 ID（geek_id / job_id / expect_id /
#: security_id），lid 空串照常放行（Issue #2789）。
_EMPTY_ALLOWED_REQUIRED: dict[str, frozenset[str]] = {
	"boss_hr_greet": frozenset({"lid"}),
	# 空串是显式清空备注（Issue #872 / #1607），不能因 anyOf 条件必填被加上 minLength。
	"boss_shortlist_annotate": frozenset({"note"}),
	# config set 把某些键的空串解析为 null，是 CLI 支持的显式清空语义（Issue #1640）。
	"boss_config": frozenset({"value"}),
}


def _conditionally_required_string_names(schema: dict[str, Any]) -> set[str]:
	"""收集 ``if/then`` 与 ``allOf`` 条件分支里必填的字符串参数名。"""
	names: set[str] = set()

	def visit(node: Any) -> None:
		if not isinstance(node, dict):
			return
		# then / else 都是条件必填：wizard 的 role / platform / goal 在
		# else 分支必填，漏收集会让空串通过入口校验再去 CLI 吃 INVALID_PARAM
		# （Issue #2026）。
		for key in ("then", "else"):
			branch = node.get(key)
			if isinstance(branch, dict) and isinstance(branch.get("required"), list):
				names.update(name for name in branch["required"] if isinstance(name, str))
		# anyOf 的分支同样是条件必填：export 的 query/url 与 AI 工具的 jd_text/job_id
		# 允许空串会在 MCP 入口生成必然失败或被静默吞掉的 argv（Issue #1608）。
		branches = node.get("anyOf")
		if isinstance(branches, list):
			for branch in branches:
				if isinstance(branch, dict) and isinstance(branch.get("required"), list):
					names.update(name for name in branch["required"] if isinstance(name, str))
		branches = node.get("allOf")
		if isinstance(branches, list):
			for branch in branches:
				visit(branch)

	visit(schema)
	return names


def _with_required_string_bounds(tool: ToolDefinition) -> ToolDefinition:
	"""给必填字符串补 ``minLength: 1``（Issue #1533）。

	工具目录里必填的字符串几乎都是标识、名称或正文：空串在任何 CLI 路径上
	都不可能成功（多数命令还额外拒绝纯空白）。逐个属性手写 minLength 会漏，这里
	统一派生；显式声明过的边界与 `_EMPTY_ALLOWED_REQUIRED` 登记的参数不覆盖。
	条件必填的 run_id / key / value / job_id 也按同一规则处理，否则 schema 允许
	空串，MCP 入口会生成 ``wizard --status ""`` 这样的空参数（Issue #1593）。
	"""
	properties = tool.input_schema.get("properties")
	required = tool.input_schema.get("required")
	if not isinstance(properties, dict) or not isinstance(required, list):
		return tool
	exempt = _EMPTY_ALLOWED_REQUIRED.get(tool.name, frozenset())
	names = set(required) | _conditionally_required_string_names(tool.input_schema)
	updated: dict[str, Any] = {}
	changed = False
	for name, prop in properties.items():
		if (
			name in names
			and name not in exempt
			and isinstance(prop, dict)
			and prop.get("type") == "string"
			and "minLength" not in prop
		):
			updated[name] = {**prop, "minLength": 1}
			changed = True
		else:
			updated[name] = prop
	if not changed:
		return tool
	return replace(tool, input_schema={**tool.input_schema, "properties": updated})


def build_tool_catalog(data: dict[str, Any] | None = None) -> list[ToolDefinition]:
	"""构造独立目录，保证导出不能改写原生 schema 或后续运行时工具。"""
	schema = build_schema_with_availability(data)
	tools = []
	for tool in _tool_definitions(schema):
		# call_tool 在进入 CLI 前会拒绝 inputSchema.properties 之外的顶层参数；
		# 声明 additionalProperties: false 让客户端按同一份契约在发送前校验，
		# 而不是先发一次才从 INVALID_PARAM 得知。嵌套对象（如 wizard 的 inputs）
		# 由各 goal 自行解释，因此只约束顶层，新 dict 也避免改写原生 schema。
		tool = replace(
			tool,
			input_schema={**tool.input_schema, "additionalProperties": False},
		)
		tool = _with_required_string_bounds(tool)
		availability = tool_availability(tool.name, schema)
		if availability:
			# availability_note 自带「可用性: 」前缀，这里不能再拼一次，
			# 否则导出给 Agent 的描述会出现「可用性: 可用性: ...」。
			tool = replace(tool, description=f"{tool.description} [{availability_note(availability)}]")
		# usage 指引集中登记在 usage_metadata.USAGE_METADATA：未登记的工具保持
		# usage=None，导出的描述与结构与此前逐字节一致（纯新增，不触碰既有契约）。
		usage = usage_for(tool.name)
		if usage:
			# 指引追加在描述末尾（含可用性说明之后）：三种工具格式导出与运行时
			# tools/list 共用本目录，native schema 不承载本批提示。
			tool = replace(
				tool,
				usage=usage,
				description=f"{tool.description}\n{render_usage_section(usage)}",
			)
		tools.append(tool)
	return tools
