"""职位纯文本分享卡生成。

面向分享与 AI 消费的纯文本职位卡：字段顺序固定，逐行中文标签，只输出
有效字段。输入来自 ``detail`` 的 ``data`` 字典，平台响应可能缺失、类型
漂移或带控制字符；这里按白名单读取字段并统一清洗，绝不输出
``security_id`` / ``lid`` 等内部标识。
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

from boss_agent_cli.api.models import job_public_url, usable_job_id
from boss_agent_cli.services.text_files import sanitize_surrogates, strip_control

# 完整移除终端转义序列，再交给 ``strip_control`` 兜底剩余控制字符：只剥 ESC
# 字节会把 CSI / OSC 的参数和终止符残留成 ``[31m`` / ``]8;;url`` 可见文本。
# 覆盖 OSC（ESC ] … BEL / ST）、8-bit C1 OSC / CSI、CSI 与其它 ESC 序列；
# 正常换行与制表符不在移除范围内。
_ESCAPE_SEQUENCE = re.compile(
	r"\x1b\][^\x07\x1b]*(?:\x07|\x1b\\|$)"
	r"|\x9d[^\x9c]*(?:\x9c|$)"
	r"|\x1b\[[0-?]*[ -/]*[@-~]"
	r"|\x9b[0-?]*[ -/]*[@-~]"
	r"|\x1b[ -/]*[0-~]"
)


def _clean_text(value: Any) -> str:
	"""只接受字符串字段；清洗完整转义序列、C0/C1 控制字符与孤立代理项。"""
	if not isinstance(value, str):
		return ""
	return strip_control(sanitize_surrogates(_ESCAPE_SEQUENCE.sub("", value)))


def _single_line(value: Any) -> str:
	"""单行字段：清洗后把标签值里的换行 / 制表符折叠为空格，避免伪造新行。"""
	cleaned = _clean_text(value)
	return cleaned.replace("\n", " ").replace("\t", " ").strip()


def _skill_list(value: Any) -> list[str]:
	"""列表字段只接受字符串元素；非列表、非字符串元素与空项一律跳过。"""
	if not isinstance(value, (list, tuple)):
		return []
	items: list[str] = []
	for item in value:
		if not isinstance(item, str):
			continue
		cleaned = _single_line(item)
		if cleaned:
			items.append(cleaned)
	return items


def build_job_share_text(detail: Mapping[str, Any]) -> str:
	"""把 detail 结果映射转成纯文本职位分享卡。

	只读取白名单字段，缺失 / 空值 / 类型漂移的字段整行省略；全空输入返回
	空串。``description`` 完整保留（不截断），仅清洗控制字符并保留正常换行。
	"""
	if not isinstance(detail, Mapping):
		return ""

	lines: list[str] = []

	title = _single_line(detail.get("title"))
	if title:
		lines.append(f"职位：{title}")

	company = _single_line(detail.get("company"))
	if company:
		lines.append(f"公司：{company}")

	salary = _single_line(detail.get("salary"))
	if salary and salary != "面议":
		lines.append(f"薪资：{salary}")

	location = " · ".join(
		part for part in (_single_line(detail.get("city")), _single_line(detail.get("district"))) if part
	)
	if location:
		lines.append(f"地点：{location}")

	condition = " · ".join(
		part
		for part in (_single_line(detail.get("experience")), _single_line(detail.get("education")))
		if part
	)
	if condition:
		lines.append(f"条件：{condition}")

	skills = _skill_list(detail.get("skills"))
	if skills:
		lines.append(f"技能：{'、'.join(skills)}")

	boss_name = _single_line(detail.get("boss_name"))
	boss_title = _single_line(detail.get("boss_title"))
	boss_active = _single_line(detail.get("boss_active"))
	boss_extra = "，".join(part for part in (boss_title, boss_active) if part)
	if boss_name and boss_extra:
		recruiter = f"{boss_name}（{boss_extra}）"
	else:
		recruiter = boss_name or boss_extra
	if recruiter:
		lines.append(f"招聘人：{recruiter}")

	address = _single_line(detail.get("address"))
	if address:
		lines.append(f"工作地址：{address}")

	description = _clean_text(detail.get("description")).strip()
	if description:
		lines.append(f"职位详情：\n{description}")

	job_id = usable_job_id(detail.get("job_id"))
	url = job_public_url(job_id) if job_id else ""
	if url:
		lines.append(f"职位链接：{url}")

	return "\n".join(lines)
