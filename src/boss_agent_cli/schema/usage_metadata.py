"""工具选择指引（usage 元数据）的真源与序列化。

借鉴 open-vetta ``docs/agent/tool-routing-evaluation.md`` 的模式：在 name /
description 之外，给「易混对」的高价值工具附一段可选的 ``usage`` 指引，让宿主
Agent 判断「当前任务是否适用该工具」，而不只是「这个工具叫什么、收什么参数」。

设计边界（与仓库既有约定一致）：

- **纯新增**：``usage`` 是 ``ToolDefinition`` 的可选字段，未填写的工具不带该键，
  导出结构、七键信封、``schema_version`` 与工具计数都不变。
- **单一真源**：指引集中登记在 ``USAGE_METADATA``，序列化只在 ``render_usage_section``
  一处；三种工具格式导出与运行时 ``tools/list`` 共用同一份文本，native schema
  不承载本批提示。
- **只给高价值工具**：优先覆盖「只读查询 vs 写操作采集」「写操作须确认」
  「停止后不自动换通道重试」「建议只记录不写盘」这几组易混对；其余工具保持无 usage。

语义说明见 ``docs/tool-usage-metadata.md``。
"""

from __future__ import annotations

from typing import Any


#: usage 各字段的渲染顺序与中文标签；只渲染登记里实际给出的键。
_USAGE_FIELD_LABELS: tuple[tuple[str, str], ...] = (
	("target", "适用范围"),
	("use_when", "何时使用"),
	("avoid_when", "何时避免"),
	("alternatives", "替代方案"),
)

#: 工具名 → 选择指引。键必须是 ``build_tool_catalog`` 里的真实工具名；
#: ``alternatives`` 里引用的工具名也必须是真实工具名（守卫测试会核对）。
#: 只登记高价值「易混对」，不追求 92 个工具全覆盖。
USAGE_METADATA: dict[str, dict[str, Any]] = {
	"boss_search": {
		"target": "按关键词与筛选条件只读检索职位列表，不产生任何平台写入。",
		"use_when": "需要拉取或筛选岗位、查看有哪些职位时。",
		"avoid_when": "想对职位发起打招呼 / 投递等写操作时——那是写操作，须先取得操作者明确批准再调用对应写工具。",
		"alternatives": "boss_recommend（个性化推荐）、boss_show（按编号看上次结果）、boss_detail（看单个职位详情）。",
	},
	"boss_greet": {
		"target": "向招聘者发起打招呼，是一次平台写操作。",
		"use_when": "操作者已明确批准对该职位打招呼，且已从 search / detail 拿到 security_id 与 job_id 时。",
		"avoid_when": "只想了解岗位、或尚未获得操作者批准时；先用只读工具查看，不要以打招呼代替查询。",
		"alternatives": "boss_batch_greet（批量、需批准）、boss_apply（投递）、boss_detail（先看详情）。",
	},
	"boss_apply": {
		"target": "对职位发起投递或立即沟通，是一次平台写操作；本地投递记录与待处理预约用于防重，结果未知时先核对，勿盲目重试。",
		"use_when": "宿主仅在操作者已明确授权后选择调用；授权由宿主负责，本工具不提供运行时审批参数。",
		"avoid_when": "只是查看岗位或未获批准时；不要在只读查询的语境里顺手投递。",
		"alternatives": "boss_greet（打招呼）、boss_detail（先看详情）。",
	},
	"boss_batch_greet": {
		"target": "搜索后批量打招呼（上限 10），是一组平台写操作。",
		"use_when": "操作者已批准批量打招呼、且要按筛选条件批量发起时。",
		"avoid_when": "只想预览或只处理单个职位时——预览用 dry_run=true，单个用 boss_greet。",
		"alternatives": "boss_greet（单个）、boss_search（先筛选条件）。",
	},
	"boss_hr_collect": {
		"target": "收藏招聘者模式下的推荐候选人，是一次需操作者明确批准的平台写操作。",
		"use_when": "操作者已明确批准收藏该候选人、并把 yes 置为 true 时。",
		"avoid_when": "尚未获得批准时；未批准调用会返回 CONFIRMATION_REQUIRED，绝不能自行加 yes 越权执行。",
		"alternatives": "boss_hr_greet（开聊）、boss_hr_recommendations（先读推荐卡片）。",
	},
	"boss_hr_greet": {
		"target": "招聘者模式下向候选人发送首次招呼，是一次需操作者明确批准的平台写操作。",
		"use_when": "操作者已批准向该候选人发起首次招呼、并带齐推荐卡片参数时。",
		"avoid_when": "未获批准或只需读取候选人时；不要以打招呼代替只读查看。",
		"alternatives": "boss_hr_recommendations（先读推荐卡片）、boss_hr_collect（收藏）。",
	},
	"boss_wizard": {
		"target": "推进 / 恢复 / 查询 / 停止与真人共享的持久化 workflow；run / resume / stop 会写本地状态，status 只读。",
		"use_when": "需要推进持久化 workflow（含 crawl_start 等写流程），或用 status 查询、用 stop 停止已运行的任务时。",
		"avoid_when": "只读查询任务状态时用 status，不要用 run 重启；命中平台风控或任务已停止后不要自行 resume，须由操作者显式恢复。",
		"alternatives": "boss_crawl_status（只读看采集状态）、boss_agent_run（招聘自动化一轮）。",
	},
	"boss_ai_suggest": {
		"target": "基于目标职位给出简历改进建议（按优先级排序），仅建议、不修改简历。",
		"use_when": "想要简历改进建议、只记录不落地时。",
		"avoid_when": "想真正改写本地简历文件时——本工具不写盘；改简历须走显式的简历编辑流程并取得批准。",
		"alternatives": "boss_ai_optimize（输出优化后结构、不写盘）、boss_resume_show（看现有简历）。",
	},
}


def usage_for(tool_name: str) -> dict[str, Any] | None:
	"""返回某个工具的选择指引；未登记的工具返回 None（导出结构不变）。"""
	usage = USAGE_METADATA.get(tool_name)
	return usage if usage else None


def render_usage_section(usage: dict[str, Any]) -> str:
	"""把 usage 指引渲染成追加到工具描述末尾的文本小节。

只渲染登记里实际给出且非空的键，按 ``_USAGE_FIELD_LABELS`` 的顺序。返回值以
换行开头，便于直接拼在描述之后。文本刻意不含「可用性:」等既有信封措辞，
避免与 ``availability_note`` 的装饰逻辑相互干扰。
	"""
	lines = [
		f"【{label}】{str(usage[key]).strip().rstrip('。；;')}"
		for key, label in _USAGE_FIELD_LABELS
		if str(usage.get(key) or "").strip()
	]
	if not lines:
		return ""
	return "\n工具选择指引：" + "；".join(lines) + "。"
