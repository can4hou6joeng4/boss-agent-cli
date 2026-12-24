"""职位导出：脱敏与 json / csv / html 文件写入（export 命令与 wizard 共用）。"""

import csv
import html as _html
import io
import math
from typing import Any

from boss_agent_cli.api.models import field_list, field_text, safe_text
from boss_agent_cli.services.chat_utils import sanitize_csv_cell
from boss_agent_cli.services.text_files import sanitize_surrogates, strip_control, write_text_atomic
from boss_agent_cli.services.json_files import (
	degrade_unserializable_records,
	JsonSerializationError,
	strict_json_text,
)


def prepare_export_items(items: list[dict[str, Any]], *, include_private: bool) -> list[dict[str, Any]]:
	# 非对象条目不进入导出：``dict(item)`` / ``item.get`` 会抛 TypeError /
	# AttributeError，把本地形状漂移升级成错误信封（Issue #2162）。CLI 调用方
	# 目前都用 dict_items 过滤，这里是公共边界的纵深防御。
	usable = [item for item in items if isinstance(item, dict)]
	if include_private:
		return usable
	return [redact_export_item(item) for item in usable]


def redact_export_item(item: dict[str, Any]) -> dict[str, Any]:
	redacted = dict(item)
	# boss_title 与 boss_name 同为招聘者标识：平台 bossTitle 常带真实姓名 / 联系方式
	# （如「招聘HR·张三 138xxxx」），只遮 boss_name 等于绕过一半，必须一并遮蔽。
	for key in ("job_id", "job_url", "security_id", "lid", "boss_name", "boss_title"):
		if key in redacted:
			redacted[key] = "[REDACTED]"
	return redacted


def public_html_export_item_from_api(raw: dict[str, Any]) -> dict[str, Any]:
	"""从平台原始条目构造 HTML 导出条目。

	文本字段与管线路径一样走 ``field_text``：容器 / 数字 / 布尔漂移按缺失
	处理，不能把 JSON repr 直接写进 HTML 单元格（Issue #2895）。
	"""
	return {
		"title": field_text(raw, "jobName"),
		"company": field_text(raw, "brandName"),
		"city": field_text(raw, "cityName"),
		"experience": field_text(raw, "jobExperience"),
		"education": field_text(raw, "jobDegree"),
		"skills": field_list(raw, "skills"),
		"welfare": field_list(raw, "welfareList"),
	}


def public_html_export_item_from_job(item: dict[str, Any]) -> dict[str, Any]:
	"""从搜索管线条目（`JobItem.to_dict` 形状）构造 HTML 导出条目。

	`--welfare` / `--active` 导出走 `run_search_pipeline`，拿到的 已经是
	映射后的字典；HTML 的公开字段与 API 版本一致，按同名字段取（Issue #2706）。
	"""
	return {
		"title": field_text(item, "title"),
		"company": field_text(item, "company"),
		"city": field_text(item, "city"),
		"experience": field_text(item, "experience"),
		"education": field_text(item, "education"),
		"skills": field_list(item, "skills"),
		"welfare": field_list(item, "welfare"),
	}


# ── 导出终止原因（CLI `export` 与 wizard export 共用，Issue #2712） ──
#: 搜索管线终止原因 → export 信封既有词汇（Issue #907 / #2657）。
EXPORT_STOP_REASON_ALIASES: dict[str, str] = {
	"limit_reached": "count_reached",
	"has_more_false": "platform_has_more_false",
}

#: 这些终止原因表示导出只是前缀：页数预算耗尽，或活跃度筛选按设计提前
#: 停止且没取满请求条数（Issue #2710）。
EXPORT_TRUNCATED_STOP_REASONS: frozenset[str] = frozenset(
	{"page_budget_exhausted", "active_target_reached"}
)


#: 截断结果给真人的说明；CLI `export` 与向导导出面板共用，避免同一份
#: stop_reason 在两个入口得到不同解释（Issue #3054）。
TRUNCATED_OPERATOR_ACTION = (
	"本次导出扫描到内部页数上限，结果可能不完整；请缩小筛选条件后重试，或用 --url 精确筛选"
)
# 活跃度筛选在列表字段即可判定时会提前停止（不再为多翻页逐个查详情）；
# 没取满 --count 时结果同样不完整，需要单独的说明，不能套用页数上限文案
# （Issue #2710）。
ACTIVE_TRUNCATED_OPERATOR_ACTION = (
	"本次导出在活跃度筛选可判定的范围内提前停止，结果可能不完整；"
	"可减小 --count、放宽 --active 档位或去掉 --active 后重试"
)


def truncation_operator_action(stop_reason: str) -> str:
	"""截断结果的真人说明：活跃度提前停止与页数预算耗尽要分开解释。"""
	if stop_reason == "active_target_reached":
		return ACTIVE_TRUNCATED_OPERATOR_ACTION
	return TRUNCATED_OPERATOR_ACTION


def export_stop_reason(raw: str) -> str:
	"""把管线终止原因映射成 export 信封词汇；未知原因原样返回。"""
	return EXPORT_STOP_REASON_ALIASES.get(raw, raw)


def export_is_truncated(stop_reason: str, *, item_count: int, requested: int) -> bool:
	"""导出少于请求条数时，只有计入截断的终止原因才表示结果不完整。

	取满请求条数时永远是完整结果：管线此时通常已报 ``limit_reached``，
	但调用方自己判定 `stop_reason` 时也不能让 ``active_target_reached``
	把恰好取满的结果标成截断。
	"""
	if item_count >= requested:
		return False
	return stop_reason in EXPORT_TRUNCATED_STOP_REASONS


def _sanitize_surrogates(text: str) -> str:
	"""兼容旧调用点：实现已收敛到 services.text_files（Issue #2017、#2109）。"""
	return sanitize_surrogates(text)


def _cell_text(value: Any) -> str:
	"""单元格文本：null / 非有限数 → 空串，容器 → JSON 文本，标量 → str。

	旧的 ``str()`` 兜底会把元素级 null 导出成字面量 ``None``、把 dict / list
	导出成 Python repr，同一份数据的 JSON 分支却把非有限数归一为 null、
	HTML 顶层 null 渲染为空（Issue #1851 #1853 #1916）。顶层单元格与列表元素
	共用这一口径。
	"""
	if value is None:
		return ""
	if isinstance(value, bool):
		# JSON 分支是 true / false：str(True) 会让 CSV / HTML 出现 Python
		# 字面量（Issue #2018）。
		return "true" if value else "false"
	if isinstance(value, (dict, list, tuple)):
		# 容器先递归归一非有限数，否则嵌套 Infinity / NaN 会写成非标准 JSON
		# 字面量，与 JSON 分支的 null 口径不一致（Issue #1977）。深嵌套无法
		# 序列化时按缺失处理，单个坏单元格不能中止整份导出（Issue #2016）。
		try:
			return _sanitize_surrogates(strict_json_text(value, indent=None))
		except OSError:
			return ""
	if isinstance(value, float) and not math.isfinite(value):
		return ""
	# 标量兜底走 safe_text：超过 4300 位的整数在裸 str() 直接抛 ValueError，
	# 会中止整份导出；与容器分支 / job_card 同口径按缺失处理（Issue #2114）。
	return _sanitize_surrogates(safe_text(value))


def _join_cells(value: list[Any]) -> str:
	"""列表单元格按文本拼接：空元素跳过，容器序列化为 JSON 文本。"""
	return ", ".join(text for item in value if (text := _cell_text(item)))


#: 保留既有导出标记文案，共享降级实现见 services.json_files（Issue #2593）。
_DEGRADED_JOB_MESSAGE = "该条职位包含无法序列化的字段（如嵌套过深），已省略原始内容"


def _degrade_unserializable(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
	"""兼容旧调用点；逐条降级已收敛到共享服务。"""
	return degrade_unserializable_records(items, message=_DEGRADED_JOB_MESSAGE)


def _degraded_item(item: Any) -> dict[str, Any]:
	"""兼容旧调用点；逐字段筛选已收敛到共享服务。"""
	return _degrade_unserializable([item])[0]


def write_export_file(items: list[dict[str, Any]], fmt: str, path: str) -> None:
	if fmt == "json":
		# 导出产物的单个数值漂移不应中止整份文件：超长整数按 null 输出，
		# 与 CSV / HTML 通道的降级口径一致（Issue #2387）。深嵌套字段会让
		# 整体序列化抛 RecursionError（strict_json_text 包装成 EINVAL 的
		# OSError）：逐条降级，坏条目保留可序列化的正常字段并标注省略原因，其余职位
		# 照常写出（Issue #2546）。
		try:
			text = strict_json_text(items, null_oversized_ints=True)
		except JsonSerializationError:
			text = strict_json_text(_degrade_unserializable(items), null_oversized_ints=True)
		write_text_atomic(path, text)
	elif fmt == "csv":
		if not items:
			write_text_atomic(path, "")
			return
		fields = [
			"title",
			"company",
			"salary",
			"city",
			"district",
			"employment_type",
			"raw_job_type",
			"days_per_week",
			"least_month",
			"experience",
			"education",
			"skills",
			"welfare",
			"industry",
			"scale",
			"boss_name",
			"boss_title",
			"job_id",
			"security_id",
		]
		buffer = io.StringIO()
		writer = csv.DictWriter(buffer, fieldnames=fields, extrasaction="ignore")
		writer.writeheader()
		for item in items:
			if not isinstance(item, dict):
				# 非对象条目跳过：``dict(item)`` 与 ``item.get`` 会让整份
				# 导出落成 TypeError / AttributeError（Issue #2162）。
				continue
			row = dict(item)
			if isinstance(row.get("skills"), list):
				row["skills"] = _join_cells(row["skills"])
			if isinstance(row.get("welfare"), list):
				row["welfare"] = _join_cells(row["welfare"])
			# CSV 公式注入防护；与 chat 导出一致（剥 Tab/CR，Issue #876）。
			# null / 非有限数写成空单元格、容器转 JSON 文本，与 HTML / JSON
			# 路径同口径（Issue #1354 #1793 #1916）。单元格先剥控制字符再进
			# 公式防护（Issue #3618）：``\x1b=cmd`` 剥成 ``=cmd`` 后仍被前缀
			# 判定拦截；不整份剥，避免破坏 csv 模块的 CRLF 行结构。
			row = {k: sanitize_csv_cell(strip_control(_cell_text(v))) for k, v in row.items()}
			writer.writerow(row)
		# csv 模块按行写出 ``\r\n``；文本模式默认会再翻译一次换行，Windows 上
		# 落盘变成 ``\r\r\n``（Issue #1401）。与 chat 导出同口径关掉翻译。
		write_text_atomic(path, buffer.getvalue(), newline="")
	else:
		# 共享 service 不能对未知格式静默不写文件（Issue #1853）；调用方
		# （export / wizard）已在入口限制为 json / csv，这里兜底防回归。
		raise ValueError(f"不支持的导出格式: {fmt}")


# 向后兼容别名：旧测试与调用方按模块内私有名取用。
_sanitize_csv_cell = sanitize_csv_cell


def render_html_export(items: list[dict[str, Any]]) -> str:
	"""将搜索结果渲染为自包含 HTML 表格字符串（export 的 -o 与 stdout 共用）。"""

	def esc(value: Any) -> str:
		# 平台字段类型漂移（数字 / 对象）时 html.escape 直接抛 AttributeError，
		# 整次 HTML 导出落成 INTERNAL_ERROR；csv 已用 _cell_text 兜底，这里统一
		# 同口径（Issue #1296）。null 字段是「缺失」，不能渲染成字面量 "None"，
		# 容器序列化为 JSON 文本而不是 Python repr（Issue #1354 #1916）。
		return _html.escape(_cell_text(value))

	if not items:
		return "<html><body><p>无数据</p></body></html>"

	# 非对象条目没有可展示字段：先过滤，总数与渲染行数保持同源，不能让
	# 「共 N 条」把被跳过的坏条目也算进去（Issue #2162、#2345）。
	usable = [item for item in items if isinstance(item, dict)]
	rows = []
	index = 0
	for item in usable:
		index += 1
		skills = item.get("skills", [])
		if isinstance(skills, list):
			# 空元素不渲染成空标签；容器元素走 JSON 文本（Issue #1916）。
			skills_html = " ".join(
				f'<span class="tag sk">{esc(s)}</span>' for s in skills if _cell_text(s)
			)
		elif skills is None:
			# null 是缺失，不能渲染成字面量 "None"（Issue #1853）。
			skills_html = ""
		else:
			skills_html = esc(skills)
		welfare = item.get("welfare", [])
		if isinstance(welfare, list):
			welfare_html = " ".join(
				f'<span class="tag wf">{esc(w)}</span>' for w in welfare if _cell_text(w)
			)
		elif welfare is None:
			welfare_html = ""
		else:
			welfare_html = esc(welfare)
		rows.append(
			f"<tr>"
			f"<td>{index}</td>"
			f"<td class='title'>{esc(item.get('title', ''))}</td>"
			f"<td class='company'>{esc(item.get('company', ''))}</td>"
			f"<td>{esc(item.get('city', ''))}</td>"
			f"<td>{esc(item.get('experience', ''))}</td>"
			f"<td>{esc(item.get('education', ''))}</td>"
			f"<td>{skills_html}</td>"
			f"<td>{welfare_html}</td>"
			f"</tr>"
		)

	html_content = f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>BOSS 直聘搜索结果导出</title>
<style>
  :root {{ --green: #00b38a; --bg: #f8f9fa; }}
  * {{ margin: 0; padding: 0; box-sizing: border-box; }}
  body {{ font-family: -apple-system, "PingFang SC", "Helvetica Neue", sans-serif;
         background: var(--bg); color: #333; line-height: 1.6; padding: 20px; max-width: 1100px; margin: 0 auto; }}
  h1 {{ text-align: center; font-size: 20px; margin-bottom: 4px; }}
  .sub {{ text-align: center; color: #888; font-size: 13px; margin-bottom: 16px; }}
  table {{ width: 100%; border-collapse: collapse; font-size: 13px; }}
  th {{ background: #f0f0f0; font-weight: 600; text-align: left; padding: 6px 8px; white-space: nowrap; }}
  td {{ padding: 6px 8px; border-bottom: 1px solid #eee; vertical-align: top; }}
  tr:hover {{ background: #f5faf8; }}
  .title {{ font-weight: 600; }}
  .company {{ color: var(--green); font-weight: 600; }}
  .dim {{ color: #888; }}
  .tag {{ display: inline-block; padding: 1px 6px; border-radius: 4px; font-size: 11px; margin: 1px; }}
  .sk {{ background: #e8f5e9; color: #2e7d32; }}
  .wf {{ background: #fff3e0; color: #e65100; }}
</style></head><body>
<h1>BOSS 直聘搜索结果</h1>
<div class="sub">共 {len(usable)} 条</div>
<table>
  <thead><tr>
    <th>#</th><th>岗位</th><th>公司</th><th>城市</th>
    <th>经验</th><th>学历</th><th>技能</th><th>福利</th>
  </tr></thead>
  <tbody>{"".join(rows)}</tbody>
</table>
</body></html>"""
	# 平台文本里的 ESC / OSC / CSI 在 HTML 出口剥离（Issue #3618）：``html.escape``
	# 不转义 ``\x1b``，title / company / skills 等招聘者外部可控字段原样进 HTML，
	# tty 直出与 ``-o`` 落盘后浏览器 / cat 打开同样触发终端注入。
	return strip_control(html_content)


def write_html_export(items: list[dict[str, Any]], path: str) -> None:
	"""将搜索结果导出为 HTML 表格文件。"""
	write_text_atomic(path, render_html_export(items))
