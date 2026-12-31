"""把 job_card 响应映射为统一职位字段（detail / show / wizard 共用）。"""

import math
from typing import Any

from boss_agent_cli.api.models import (
	company_info_from_brand,
	employment_type_from_raw,
	field_dict,
	field_list,
	field_text,
	safe_text,
	scalar_or_none,
	usable_job_id,
)
from boss_agent_cli.services.json_files import strict_json_text


def _text_item(value: Any) -> str:
	"""列表元素渲染为文本：null / 非有限数 → 空串，容器 → JSON 文本，布尔 → true/false，标量 → str。"""
	if value is None:
		return ""
	if isinstance(value, (dict, list, tuple)):
		# 与 job_export._cell_text 同口径：strict_json_text 递归把嵌套的非有限数
		# 归一为 null 并禁止 NaN / Infinity 字面量（Issue #1977）；平台若返回
		# 超深嵌套 / 超大整数无法序列化，展示字段按缺失处理，不能让整条命令
		# 失败（Issue #2065、#2115）。
		try:
			return strict_json_text(value, indent=None)
		except OSError:
			return ""
	if isinstance(value, float) and not math.isfinite(value):
		return ""
	if isinstance(value, bool):
		# 与 job_export._cell_text / display.job_field_text 同口径：布尔用 JSON
		# 字面量，``safe_text`` 会输出 Python 的 ``True`` / ``False``（Issue #3202）。
		return "true" if value else "false"
	return safe_text(value)


def text_items(data: Any, key: str) -> list[str]:
	"""列表字段逐个归一为文本并丢弃空元素，不把 repr / None 交给展示层。

	平台把标签字段漂移成单个字符串时按一条处理，与 ``display.label_items``
	同口径（Issue #2247 / #3355）；其余非列表形态仍按缺失处理。
	"""
	value = data.get(key) if isinstance(data, dict) else None
	items = [value] if isinstance(value, str) else field_list(data, key)
	return [text for item in items if (text := _text_item(item))]


def stable_job_id(card: Any, fallback: str = "") -> str:
	"""返回与 job 卡片输出一致的稳定职位 ID，供招呼记录查询复用。

	``security_id`` 每次请求都会轮换；详情 / 展示通道拿到卡片后，必须用
	``encryptJobId`` 查询招呼态，才能与输出里的 ``job_id`` 保持同一身份
	（Issue #3323）。卡片缺少可用 ID 时才回退到调用方已有的 ID。
	"""
	if not isinstance(card, dict):
		return usable_job_id(fallback)
	return usable_job_id(card.get("encryptJobId")) or usable_job_id(fallback)


def _card_company_info(card: dict[str, Any]) -> dict[str, str]:
	"""归一 job_card 里的公司信息；卡片未携带相关字段时保持三个空串。

	优先复用与详情接口一致的 ``brandComInfo``；卡片若直接携带平台已知的
	行业 / 规模 / 融资阶段字段（列表项的 ``brand*`` 命名、详情的 ``*Name``
	命名或短键 ``industry`` / ``scale`` / ``stage``），逐字段回填缺失项，
	不推测平台未返回的内容。
	"""
	info = company_info_from_brand(field_dict(card, "brandComInfo"))
	fallbacks = (
		("industry", ("brandIndustry", "industryName", "industry")),
		("scale", ("brandScaleName", "scaleName", "scale")),
		("stage", ("brandStageName", "stageName", "stage")),
	)
	for target, keys in fallbacks:
		if info[target]:
			continue
		for key in keys:
			text = field_text(card, key)
			if text.strip():
				info[target] = text
				break
	return info


def build_job_from_card(card: dict[str, Any], *, security_id: str, greeted: bool, lid: str = "") -> dict[str, Any]:
	"""把 job_card 响应映射为统一职位字段 dict（show / detail 浏览器兜底通道共用）。"""
	if not isinstance(card, dict):
		# 调用方（show / detail / wizard）都已先走 field_dict；公共边界上非对象
		# 入参按空卡片处理，``card.get`` 的 AttributeError 不能让整条命令落成
		# INTERNAL_ERROR（Issue #2162）。
		card = {}
	raw_job_type = card.get("jobType")
	# 纯空白的调用方 lid 是真值但不是可用标识，不能遮蔽卡片里的合法值；
	# 校验只看 strip 结果，输出仍保留原值（与 security_id 的 strip 口径同族，
	# Issue #1879 / #3211 / #3355）。
	card_lid = card.get("lid")
	usable_lid = lid if isinstance(lid, str) and lid.strip() else card_lid if isinstance(card_lid, str) else ""
	return {
		"job_id": stable_job_id(card),
		"title": field_text(card, "jobName"),
		"company": field_text(card, "brandName"),
		"company_info": _card_company_info(card),
		"salary": field_text(card, "salaryDesc"),
		"city": field_text(card, "cityName"),
		"experience": field_text(card, "experienceName"),
		"education": field_text(card, "degreeName"),
		"description": field_text(card, "postDescription"),
		"address": field_text(card, "address"),
		"skills": text_items(card, "jobLabels"),
		"boss_name": field_text(card, "bossName"),
		"boss_title": field_text(card, "bossTitle"),
		"boss_active": field_text(card, "activeTimeDesc", "离线"),
		"security_id": security_id,
		"lid": usable_lid,
		"raw_job_type": scalar_or_none(raw_job_type),
		"employment_type": employment_type_from_raw(raw_job_type),
		"days_per_week": field_text(card, "daysPerWeekDesc"),
		"least_month": field_text(card, "leastMonthDesc"),
		"pay_type": field_text(card, "payTypeDesc"),
		"greeted": greeted,
	}
