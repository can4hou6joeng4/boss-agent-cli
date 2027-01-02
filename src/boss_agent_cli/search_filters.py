"""Reusable search pipeline — list-page prefiltering + welfare / HR-active detail fallback.

Centralizes filtering logic shared by search, batch-greet, and export commands.
"""

import difflib
import re
import threading
from collections.abc import Iterable
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any, Callable
from urllib.parse import parse_qs, urlparse

from boss_agent_cli.api import endpoints
from boss_agent_cli.api.client import PlatformRiskError
from boss_agent_cli.api.request_budget import RequestBudgetExceeded, is_request_stop, request_control, request_controls_active
from boss_agent_cli.api.models import BOSS_INTERNSHIP_RESPONSE_JOB_TYPE, JobItem, field_list, is_boss_online
from boss_agent_cli.services.job_identity import deduplicate_job_result
from boss_agent_cli.services.pagination import MAX_TRUSTED_PAGE
from boss_agent_cli.services.text_files import is_utf8_encodable

# ── Ordinal lookups for threshold comparisons ───────────────────────

# 城市码表里的「全国」是平台的不限城市码，不是具体城市
NATIONWIDE_CITY = "全国"


def city_constraint(city: str | None) -> str | None:
	"""本地比较用的城市条件；全国视为没有城市条件。"""
	return None if city == NATIONWIDE_CITY else city


class UnsupportedCityError(ValueError):
	"""城市名不在支持列表内。

	单列一个类型，命令层才能把城市错误和「薪资 / 经验写错」分开给出指引
	（前者指向 ``boss cities``，后者消息里已列出可选值）。
	"""


def ensure_text_encodable(label: str, value: str | None) -> None:
	"""搜索文本必须能按严格 UTF-8 编码（Issue #2528）。

	argv 里的非法字节经 surrogateescape 解码成孤立代理项；这类关键词进入
	httpx 组 URL 参数时抛 ``UnicodeEncodeError``，被全局兜成带磁盘指引的
	``LOCAL_IO_ERROR``，而同一条输入重试多少次都复现。命令入口与存量记录
	校验共用这一份判定，把「输入非法」与「本地存储故障」分开。
	"""
	if isinstance(value, str) and not is_utf8_encodable(value):
		raise ValueError(f"{label}含有无法按 UTF-8 编码的字符（如孤立代理项），请换成普通 Unicode 文本")


def ensure_supported_city(city: str | None) -> None:
	"""校验城市名；未知城市必须在命令层报参数错误。

	留到 ``search_jobs`` 里才发现时，`ValueError` 会被兜底成可重试的
	`NETWORK_ERROR`，拿同一个非法城市重试永远修不好。
	"""
	ensure_text_encodable("城市", city)
	if city and city not in endpoints.CITY_CODES:
		raise UnsupportedCityError(f"未知城市: {city}，请换成支持的城市名（boss cities 可查看）")


_EXPERIENCE_ORDER: dict[str, int] = {
	"应届": 0,
	"1年以内": 1,
	"1-3年": 2,
	"3-5年": 3,
	"5-10年": 4,
	"10年以上": 5,
}

# 平台/用户常见经验写法 → 规范标签（用于阈值排序；查询码解析也复用）。
# 在校生在 boss.yaml 中另有平台码 108：resolve_search_code_params 会先直查
# yaml 保留 108，阈值比较则按「应届」排序，避免未知值被直接放行。
_EXPERIENCE_ALIASES: dict[str, str] = {
	"应届生": "应届",
	"应届毕业生": "应届",
	"在校/应届": "应届",
	"在校生": "应届",
	"1年以下": "1年以内",
	"不限": "经验不限",
}


def normalize_experience_label(value: str) -> str:
	"""把经验要求别名归一到规范标签；未知值原样返回。"""
	text = value.strip()
	return _EXPERIENCE_ALIASES.get(text, text)


_EDUCATION_ORDER: dict[str, int] = {
	"初中及以下": 0,
	"中专/中技": 1,
	"高中": 2,
	"大专": 3,
	"本科": 4,
	"硕士": 5,
	"博士": 6,
}

# ── Welfare keywords ────────────────────────────────────────────────

WELFARE_KEYWORDS: dict[str, list[str]] = {
	"双休": ["双休", "周末双休", "五天工作制", "5天工作制"],
	"五险一金": ["五险一金"],
	"五险": ["五险一金", "五险"],
	"年终奖": ["年终奖"],
	"带薪年假": ["带薪年假"],
	"餐补": ["餐补", "包吃", "免费午餐"],
	"住房补贴": ["住房补贴", "住房补助"],
	"定期体检": ["定期体检"],
	"股票期权": ["股票期权"],
	"加班补助": ["加班补助"],
}

# ── HR active level ─────────────────────────────────────────────────

# 平台 activeTimeDesc 文案 → 活跃度等级（越大越活跃）。列表页有时直接给这个字段，
# 没有时从 job_card 的 activeTimeDesc 取。
_ACTIVE_DESC_RANK: dict[str, int] = {
	"在线": 7,
	"刚刚活跃": 7,
	"今日活跃": 6,
	"3日内活跃": 5,
	"本周活跃": 4,
	"2周内活跃": 3,
	"本月活跃": 2,
	"近半年活跃": 1,
	"半年前活跃": 0,
}

# --active 取值 → 最低等级。
ACTIVE_LEVELS: dict[str, int] = {
	"online": 7,
	"today": 6,
	"3d": 5,
	"week": 4,
	"2w": 3,
	"month": 2,
	"half-year": 1,
}

_ACTIVE_LEVEL_ALIASES: dict[str, str] = {
	"在线": "online",
	"刚刚活跃": "online",
	"now": "online",
	"1d": "today",
	"1day": "today",
	"今日": "today",
	"今天": "today",
	"今日活跃": "today",
	"3day": "3d",
	"3days": "3d",
	"3日": "3d",
	"3天": "3d",
	"三天": "3d",
	"3日内": "3d",
	"3日内活跃": "3d",
	"1w": "week",
	"7d": "week",
	"本周": "week",
	"一周": "week",
	"本周活跃": "week",
	"2week": "2w",
	"2weeks": "2w",
	"14d": "2w",
	"2周": "2w",
	"两周": "2w",
	"2周内": "2w",
	"2周内活跃": "2w",
	"1m": "month",
	"30d": "month",
	"本月": "month",
	"一个月": "month",
	"本月活跃": "month",
	"halfyear": "half-year",
	"half_year": "half-year",
	"6m": "half-year",
	"半年": "half-year",
	"近半年": "half-year",
	"近半年活跃": "half-year",
}


def resolve_active_level(value: str | None) -> str | None:
	"""把 --active 的取值（含别名）规范成 ACTIVE_LEVELS 的键；空值返回 None。"""
	ensure_text_encodable("活跃度", value)
	if value is None:
		return None
	text = re.sub(r"\s+", "", str(value)).lower()
	if not text:
		return None
	if text in ACTIVE_LEVELS:
		return text
	level = _ACTIVE_LEVEL_ALIASES.get(text)
	if level is None:
		choices = ", ".join(ACTIVE_LEVELS)
		raise ValueError(f"未知活跃度: {value}，可选 {choices}（也认 3day、3日 等写法）")
	return level


# 数值型相对时间文案（如「5分钟前活跃」「10天前活跃」）：平台除了固定文案外
# 还可能返回这类带数字的写法。只识别明确的相对时间文案并折算成距今天数，
# 再套用现有等级；不认识的文案仍返回 None（继续按 unknown 排除）。
_ACTIVE_DESC_REL_RE = re.compile(r"^(\d+)(分钟|小时|天|日|周|个月|年)(前|内)?(?:活跃)?$")
_ACTIVE_DESC_JUST_NOW_TEXTS = frozenset({"刚刚活跃", "现在活跃", "当前活跃"})
_ACTIVE_DESC_FIXED_DAYS: dict[str, int] = {
	"昨天活跃": 1,
	"昨日活跃": 1,
	"前天活跃": 2,
	"上个月活跃": 30,
	"上月活跃": 30,
}
# 超过 6 位的数字统一按上限处理：既避免 int() 的 4300 位限制与浮点溢出，
# 也足够让天 / 周 / 月 / 年都落到「半年前活跃」以下。
_ACTIVE_DESC_COUNT_DIGITS = 6
_ACTIVE_DESC_COUNT_CAP = 999_999


def _parse_active_desc_count(digits: str) -> int:
	normalized = digits.lstrip("0") or "0"
	if len(normalized) > _ACTIVE_DESC_COUNT_DIGITS:
		return _ACTIVE_DESC_COUNT_CAP
	try:
		return int(normalized)
	except (ValueError, OverflowError):
		# 与 parse_salary_range 同口径：异常数字串不能让整次搜索失败。
		return _ACTIVE_DESC_COUNT_CAP


def _parse_active_desc_days(text: str) -> int | float | None:
	"""把数值型相对时间文案折算成距今天数；不认识返回 None。

	分钟 / 小时级以及「刚刚 / 现在 / 当前 + 活跃」返回 float（按口径归刚活跃），
	「0 天」返回 int 0（视为今日）；其余单位折算成非负 int 天数。
	"""
	if text in _ACTIVE_DESC_JUST_NOW_TEXTS:
		return 0.0
	if text in _ACTIVE_DESC_FIXED_DAYS:
		return _ACTIVE_DESC_FIXED_DAYS[text]
	match = _ACTIVE_DESC_REL_RE.fullmatch(text)
	if match is None:
		return None
	digits, unit, direction = match.group(1), match.group(2), match.group(3)
	if unit in ("分钟", "小时"):
		if direction != "前":
			return None
		per_day = 1440 if unit == "分钟" else 24
		return _parse_active_desc_count(digits) / per_day
	if unit in ("天", "日", "周"):
		if direction not in ("前", "内"):
			return None
		multiplier = 1 if unit in ("天", "日") else 7
		return _parse_active_desc_count(digits) * multiplier
	if unit == "个月":
		# 认「N个月前/内(活跃)」以及「N个月(活跃)」这类写法。
		if direction not in (None, "前", "内"):
			return None
		return _parse_active_desc_count(digits) * 30
	if direction != "前":  # unit == "年"，只认「N年前(活跃)」
		return None
	return _parse_active_desc_count(digits) * 365


def _active_rank_for_days(days: int | float) -> int:
	if isinstance(days, float):
		return 7
	if days <= 0:
		return 6
	if days <= 3:
		return 5
	if days <= 7:
		return 4
	if days <= 14:
		return 3
	if days <= 30:
		return 2
	if days <= 180:
		return 1
	return 0


def active_desc_rank(desc: Any) -> int | None:
	"""activeTimeDesc 文案对应的等级；不认识的文案返回 None。

	固定文案精确匹配优先；数值型相对时间文案折算成距今天数后映射到同一等级。
	"""
	if not isinstance(desc, str):
		return None
	text = re.sub(r"\s+", "", desc)
	rank = _ACTIVE_DESC_RANK.get(text)
	if rank is not None:
		return rank
	days = _parse_active_desc_days(text)
	if days is None:
		return None
	return _active_rank_for_days(days)


def list_active_decision(raw_item: dict[str, Any], level: str) -> tuple[str, str]:
	"""只看列表字段判断活跃度：返回 (pass|reject|unknown|detail, 文案)。

	- bossOnline 为在线（True / 1 / "1"）：满足任何等级，不查详情
	- 列表带 activeTimeDesc 且认识：直接按等级判断
	- 列表带 activeTimeDesc 但不认识：unknown（详情里也是同一个字段，不再多查）
	- level=online 且列表既不在线也没有文案：直接排除——在线状态只看列表，永不查详情
	- 其余情况需要查详情
	"""
	if is_boss_online(raw_item.get("bossOnline")):
		return ("pass", "在线")
	desc = raw_item.get("activeTimeDesc")
	if isinstance(desc, str) and desc.strip():
		rank = active_desc_rank(desc)
		if rank is None:
			return ("unknown", desc.strip())
		return ("pass" if rank >= ACTIVE_LEVELS[level] else "reject", desc.strip())
	if level == "online":
		return ("reject", "离线")
	return ("detail", "")


_MAX_FILTER_PAGES = 5
_WELFARE_WORKERS = 3
# --active（不带 --welfare）的翻页硬上限：online 只看列表，和普通搜索一样只翻 1 页；
# 其余档位先看 1 页，结果不够且仍有职位要查详情时才继续，最多 3 页。
_ACTIVE_MAX_PAGES = 3
# 没有显式 limit 时，--active 的目标条数（凑够就不再翻页）。
_ACTIVE_DEFAULT_TARGET = 10


def detail_filter_max_pages(welfare: Any, active: str | None) -> int:
	"""search / watch / wizard 共用的默认翻页上限。

	--welfare 维持原来的 5 页；只有 --active 时 online 为 1 页，其余档位 3 页。
	"""
	if welfare:
		return _MAX_FILTER_PAGES
	if active == "online":
		return 1
	if active:
		return _ACTIVE_MAX_PAGES
	return 1


def detail_channel_for(obj: Any) -> str:
	"""按 click ctx.obj 选详情通道：配了 CDP 或指定了浏览器来源时只走浏览器 job_card。"""
	if not isinstance(obj, dict):
		return "auto"
	if obj.get("cdp_url") or (obj.get("browser_source") or "auto") != "auto":
		return "browser"
	return "auto"


def client_is_browser_only(client: Any) -> bool:
	"""平台 / client 是否处于只走浏览器通道的 CDP 模式（测试替身一律视为否）。"""
	check = getattr(client, "is_browser_only", None)
	if not callable(check):
		return False
	try:
		return check() is True
	except Exception:
		return False


_BOSS_SEARCH_HOSTS = {"www.zhipin.com", "zhipin.com"}
_BOSS_SEARCH_PATHS = {"/web/geek/job", "/web/geek/jobs"}
_URL_PARAM_ALIASES = {
	"query": "query",
	"city": "city",
	"salary": "salary",
	"experience": "experience",
	"degree": "degree",
	"education": "degree",
	"industry": "industry",
	"scale": "scale",
	"stage": "stage",
	"jobType": "jobType",
	"job_type": "jobType",
	"position": "position",
}
_URL_SEARCH_PARAM_KEYS = {
	"city",
	"salary",
	"experience",
	"degree",
	"industry",
	"scale",
	"stage",
	"jobType",
	"position",
}


class SearchUrlParseError(ValueError):
	"""Raised when a user-supplied BOSS search URL cannot be safely used."""


@dataclass(frozen=True)
class ParsedSearchUrl:
	query: str
	params: dict[str, str]
	page: int | None = None


def _first_query_value(parsed: dict[str, list[str]], key: str) -> str:
	values = parsed.get(key, [])
	for value in values:
		candidate = value.strip()
		if candidate:
			return candidate
	return ""


def parse_boss_search_url(search_url: str) -> ParsedSearchUrl:
	"""Parse a user-copied BOSS search URL into whitelisted API search params."""
	try:
		parts = urlparse(search_url)
		host = (parts.hostname or "").lower()
		port = parts.port
	except ValueError as exc:
		# 畸形链接（如无效 IPv6 主机名、越界端口）会让 urlparse 同步抛 ValueError，
		# 此前被命令层兜成可重试的 NETWORK_ERROR，指引只会让人重试
		# （Issue #2546）。
		raise SearchUrlParseError("搜索 URL 格式无效，请检查链接是否完整") from exc
	scheme = parts.scheme.lower()
	# 与 is_secure_zhipin_url 同口径：只剥离一个尾点，双尾点仍视为非平台主机。
	if host.endswith("."):
		host = host[:-1]
	allowed_port = 443 if scheme == "https" else 80
	if (
		scheme not in {"http", "https"}
		or host.endswith(".")
		or host not in _BOSS_SEARCH_HOSTS
		or port not in (None, allowed_port)
		or parts.username is not None
		or parts.password is not None
	):
		raise SearchUrlParseError("仅支持 zhipin.com 的职位搜索 URL")
	if parts.path.rstrip("/") not in _BOSS_SEARCH_PATHS:
		raise SearchUrlParseError("仅支持 BOSS 直聘求职者职位搜索页 URL")

	query_values = parse_qs(parts.query, keep_blank_values=False)
	params: dict[str, str] = {}
	for source_key, target_key in _URL_PARAM_ALIASES.items():
		value = _first_query_value(query_values, source_key)
		if value:
			params[target_key] = value

	query = params.pop("query", "")
	page = None
	if raw_page := _first_query_value(query_values, "page"):
		try:
			page = max(1, int(raw_page))
		except ValueError as exc:
			raise SearchUrlParseError("URL 中的 page 参数不是有效数字") from exc
		# URL 里的页码与 --page 同口径钳制：它会被原样带进搜索请求与下一页
		# 提示，超长页码在 `page + 1` 字符串化时会抛 ValueError（Issue #2546）。
		page = min(page, MAX_TRUSTED_PAGE)

	if not query and not any(key in params for key in _URL_SEARCH_PARAM_KEYS):
		raise SearchUrlParseError("URL 中没有可用的搜索参数")
	return ParsedSearchUrl(query=query, params=params, page=page)


def _split_multi_value(value: str) -> list[str]:
	return [part.strip() for part in value.split(",") if part.strip()]


def parse_exclude_keywords(value: str | None) -> tuple[str, ...]:
	"""解析逗号分隔的本地职位标题排除关键词（大小写不敏感子串匹配）。

	只用于本地筛选，不会发送给平台；显式传入空串 / 纯空白 / 只有分隔符时
	按参数错误拒绝，避免调用方以为排除已生效。不可按 UTF-8 编码的字符同样
	在入口拒绝（Issue #2528）。
	"""
	ensure_text_encodable("排除关键词", value)
	if value is None:
		return ()
	parts = _split_multi_value(value)
	if not parts:
		raise ValueError("排除关键词不能为空；多个关键词用逗号分隔")
	seen: set[str] = set()
	keywords: list[str] = []
	for part in parts:
		folded = part.casefold()
		if folded in seen:
			continue
		seen.add(folded)
		keywords.append(part)
	return tuple(keywords)


def parse_company_filters(raw: str | None) -> tuple[str, ...]:
	"""解析本地排除公司名（英文逗号 / 中文逗号 / 顿号分隔，大小写不敏感）。

	只用于搜索结果本地过滤，不会发送给平台；拆分后去除首尾空白、忽略空项，
	按 casefold 去重并保留首次出现的写法。显式传入空串、纯空白或只有分隔符时
	按参数错误拒绝，避免调用方以为排除已生效。
	"""
	ensure_text_encodable("排除公司", raw)
	if raw is None:
		return ()
	if not isinstance(raw, str):
		raise ValueError("排除公司名必须是字符串")
	parts = [part.strip() for part in raw.replace("，", ",").replace("、", ",").split(",")]
	companies = [part for part in parts if part]
	if not companies:
		raise ValueError("排除公司名不能为空；多个公司名用逗号或顿号分隔")
	seen: set[str] = set()
	unique: list[str] = []
	for company in companies:
		folded = company.casefold()
		if folded in seen:
			continue
		seen.add(folded)
		unique.append(company)
	return tuple(unique)


def filter_jobs_by_company(
	items: list[dict[str, Any]],
	exclude_companies: Iterable[str],
) -> list[dict[str, Any]]:
	"""按公司名本地排除职位：大小写不敏感子串匹配，任一排除词命中即剔除。

	只检查 ``company`` 字段，且字段必须是字符串；缺失、``None``、数字或非对象
	条目原样保留，不崩溃。不做拼音、别名或模糊匹配。
	"""
	terms = [
		term.strip().casefold()
		for term in exclude_companies
		if isinstance(term, str) and term.strip()
	]
	if not terms:
		return list(items)
	filtered: list[dict[str, Any]] = []
	for item in items:
		if isinstance(item, dict):
			company = item.get("company")
			if isinstance(company, str):
				folded = company.casefold()
				if any(term in folded for term in terms):
					continue
		filtered.append(item)
	return filtered


def resolve_lookup_codes(
	value: str | None,
	lookup: dict[str, str],
	label: str,
	*,
	normalize: Callable[[str], str] | None = None,
) -> str | None:
	"""Resolve comma-separated display labels or raw numeric codes into API codes."""
	ensure_text_encodable(label, value)
	if not value:
		return None
	codes: list[str] = []
	for part in _split_multi_value(value):
		# '①' 这类非 ASCII 数字串 `isdigit()` 为真，但不是平台代码；
		# 交给标签表按未知标签拒绝，而不是原样发给平台（Issue #1306）。
		if part.isascii() and part.isdigit():
			code = part
		else:
			found = lookup.get(part)
			if found is None and normalize is not None:
				normalized = normalize(part)
				if normalized != part:
					found = lookup.get(normalized)
			if found is None:
				raise ValueError(_unknown_lookup_message(part, lookup, label))
			code = found
		# 兼容标签可能与正式标签同码（如 10-15K 与 10-20K），按首次出现去重
		if code not in codes:
			codes.append(code)
	return ",".join(codes) if codes else None


_LOOKUP_LIST_LIMIT = 10
_LOOKUP_SAMPLE_SIZE = 8


def _unknown_lookup_message(part: str, lookup: dict[str, str], label: str) -> str:
	"""未知标签附上可选值，调用方（人或 Agent）据此改参数而不是猜。

	字面相近的值优先（``计箅机`` → ``计算机软件``）；完全没有相近值时列出可选值：
	小表全列，大表（如 97 个行业）给出总数和前几项。
	"""
	close = difflib.get_close_matches(part, list(lookup), n=5, cutoff=0.4)
	if close:
		return f"未知{label}: {part}，相近的可选值: {'、'.join(close)}"
	options = list(lookup)
	if len(options) <= _LOOKUP_LIST_LIMIT:
		return f"未知{label}: {part}，可选值: {'、'.join(options)}"
	sample = "、".join(options[:_LOOKUP_SAMPLE_SIZE])
	return f"未知{label}: {part}，共 {len(options)} 个可选值，例如: {sample}"


def build_search_params(
	query: str,
	city: str | None,
	salary: str | None,
	experience: str | None,
	education: str | None,
	industry: str | None,
	scale: str | None,
	stage: str | None,
	job_type: str | None,
	welfare: str | None,
) -> dict[str, str | None]:
	"""构造 search/watch/preset 共用的 10 键搜索参数字典。"""
	return {
		"query": query,
		"city": city,
		"salary": salary,
		"experience": experience,
		"education": education,
		"industry": industry,
		"scale": scale,
		"stage": stage,
		"job_type": job_type,
		"welfare": welfare,
	}


def resolve_search_code_params(
	*,
	salary: str | None = None,
	experience: str | None = None,
	education: str | None = None,
	industry: str | None = None,
	scale: str | None = None,
	stage: str | None = None,
	job_type: str | None = None,
) -> dict[str, str]:
	"""Resolve user-facing search filters into BOSS API parameter codes."""
	params: dict[str, str] = {}
	if code := resolve_lookup_codes(salary, endpoints.SALARY_CODES, "薪资范围"):
		params["salary"] = code
	if code := resolve_lookup_codes(experience, endpoints.EXPERIENCE_CODES, "经验要求", normalize=normalize_experience_label):
		params["experience"] = code
	if code := resolve_lookup_codes(education, endpoints.EDUCATION_CODES, "学历要求"):
		params["degree"] = code
	if code := resolve_lookup_codes(industry, endpoints.INDUSTRY_CODES, "行业类型"):
		params["industry"] = code
	if code := resolve_lookup_codes(scale, endpoints.SCALE_CODES, "公司规模"):
		params["scale"] = code
	if code := resolve_lookup_codes(stage, endpoints.STAGE_CODES, "融资阶段"):
		params["stage"] = code
	if code := resolve_lookup_codes(job_type, endpoints.JOB_TYPE_CODES, "职位类型"):
		params["jobType"] = code
	return params


# ── Salary parsing ──────────────────────────────────────────────────

# 双侧带 K（10k-20k）或仅后缀带 K（20-50K）都要先吃下整个区间，避免只匹配到
# 左侧 10k 把区间误判成 (10, 10)。
_SALARY_RE = re.compile(r"(\d+)(?:\s*K)?(?:\s*[-~]\s*(\d+))?\s*K", re.IGNORECASE)
_SALARY_BELOW_RE = re.compile(r"(\d+)\s*K以下", re.IGNORECASE)
_DAILY_SALARY_PREFIX_RE = re.compile(r"日薪\s*[￥¥]?\s*(\d+)(?:\s*[-~]\s*(\d+))?")
_DAILY_SALARY_SUFFIX_RE = re.compile(r"[￥¥]?\s*(\d+)(?:\s*[-~]\s*(\d+))?\s*元?\s*/\s*天")
_DAILY_WORKDAYS_PER_MONTH = 22


def _daily_salary_to_monthly_k(low: int, high: int) -> tuple[float, float]:
	"""日薪（元/天）按每月 22 个工作日折算为月薪（K）。"""
	return (
		low * _DAILY_WORKDAYS_PER_MONTH / 1000,
		high * _DAILY_WORKDAYS_PER_MONTH / 1000,
	)


def parse_salary_range(value: str) -> tuple[float, float] | None:
	"""Parse salary string like '20-50K' or '200-300元/天' into (low, high) in K.

	日薪按每月 22 个工作日折算（日薪元 × 22 / 1000 = 月薪 K）。Returns None if unparseable.
	"""
	# 平台把 salaryDesc 返回成数字 / null / 对象时按「无法解析」处理：单个坏字段
	# 不能让整次搜索落 INTERNAL_ERROR（Issue #1335）。
	if not isinstance(value, str) or not value or value == "面议":
		return None
	try:
		m = _SALARY_BELOW_RE.search(value)
		if m:
			return (0, int(m.group(1)))
		m = _SALARY_RE.search(value)
		if m:
			low = int(m.group(1))
			high = int(m.group(2)) if m.group(2) else low
			return (low, high)
		m = _DAILY_SALARY_PREFIX_RE.search(value)
		if m:
			low = int(m.group(1))
			high = int(m.group(2)) if m.group(2) else low
			return _daily_salary_to_monthly_k(low, high)
		m = _DAILY_SALARY_SUFFIX_RE.search(value)
		if m:
			low = int(m.group(1))
			high = int(m.group(2)) if m.group(2) else low
			return _daily_salary_to_monthly_k(low, high)
	except (ValueError, OverflowError):
		# 平台返回超长数字串（>4300 位）时 int() 会抛 ValueError：与类型漂移
		# 同口径按「无法解析」处理，不能让单条职位让整次搜索失败（Issue #1889）。
		return None
	return None


# ── Threshold comparisons ───────────────────────────────────────────


def _experience_rank(value: str) -> int | None:
	"""经验文本（支持逗号多选与别名）的最低已知档位；无已知值时返回 None。"""
	ranks = [
		rank
		for part in _split_multi_value(value)
		if (rank := _EXPERIENCE_ORDER.get(normalize_experience_label(part))) is not None
	]
	return min(ranks) if ranks else None


def meets_experience_threshold(candidate: str, required: str | None) -> bool:
	"""Check if candidate experience meets or exceeds required threshold."""
	if not isinstance(required, str):
		return True  # 期望字段漂移（数组 / 对象）按「无要求」处理，Issue #1432
	if not isinstance(candidate, str):
		return True  # unknown experience passes（平台字段漂移，Issue #1335）
	c = _experience_rank(candidate)
	r = _experience_rank(required)
	if c is None:
		return True  # unknown experience passes
	if r is None:
		return True
	return c >= r


def meets_education_threshold(candidate: str, required: str | None) -> bool:
	"""Check if candidate education meets or exceeds required threshold."""
	if not isinstance(required, str):
		return True  # 期望字段漂移（数组 / 对象）按「无要求」处理，Issue #1432
	if not isinstance(candidate, str):
		return True  # unknown education passes（平台字段漂移，Issue #1335）
	c = _EDUCATION_ORDER.get(candidate)
	r = _EDUCATION_ORDER.get(required)
	if c is None:
		return True  # unknown education passes
	if r is None:
		return True
	return c >= r


# ── Data structures ─────────────────────────────────────────────────


@dataclass(frozen=True)
class SearchFilterCriteria:
	query: str
	city: str | None = None
	salary: str | None = None
	experience: str | None = None
	education: str | None = None
	industry: str | None = None
	scale: str | None = None
	stage: str | None = None
	job_type: str | None = None
	raw_params: dict[str, str] = field(default_factory=dict)
	# 本地投递前筛选：关键词匹配职位标题（大小写不敏感子串），不发送给平台。
	exclude_keywords: tuple[str, ...] = ()
	# 只跳过平台原始字段 atsDirectPost 严格为 True 的 ATS 直投岗位。
	skip_direct_post: bool = False


@dataclass
class SearchPipelineStats:
	pages_scanned: int = 0
	jobs_seen: int = 0
	jobs_prefiltered: int = 0
	detail_checks: int = 0
	# 实际发出的 job_card 请求数（福利描述缓存命中不算）。
	detail_requests: int = 0
	jobs_matched: int = 0
	active_rejected: int = 0
	active_unknown: int = 0


@dataclass
class SearchPipelineResult:
	items: list[dict[str, Any]] = field(default_factory=list)
	has_more: bool = False
	# 平台原样报告的 hasMore：True/False 是平台明确给出的，None 表示缺失或非布尔值。
	# 控制流用 has_more（缺失按停止处理），信封必须用 has_more_reported，
	# 否则「平台没说」会被读成「确实没有下一页」（Issue #887）。
	has_more_reported: bool | None = None
	# 扫描终止原因：limit_reached / empty_page / has_more_false /
	# has_more_unknown / active_target_reached / page_budget_exhausted。
	# 导出场景据此区分「取满目标」「平台没有更多」与「页数预算耗尽」
	# （Issue #2657）。
	stop_reason: str = ""
	total: int | None = None
	last_page: int = 0
	# 最后一次扫描页在平台响应里报告的 page：只有有效整数才记录，否则由调用方
	# 回退到请求页。与 has_more_reported 同为「平台原样证据」，不能由本地
	# current_page 冒充（Issue #3118）。
	last_page_reported: int | None = None
	stats: SearchPipelineStats = field(default_factory=SearchPipelineStats)
	# 活跃度文案不认识或拿不到而被排除的职位（文案 → 次数），供命令层写进 hints。
	active_unknown_descs: dict[str, int] = field(default_factory=dict)


def active_filter_hint(level: str, pipeline_result: SearchPipelineResult) -> dict[str, Any]:
	"""把活跃度筛选的统计写进 hints，未知文案单独列出，方便调用方判断是否放宽条件。

	search / export 共用（Issue #2706）：两者都通过 ``run_search_pipeline``
	做活跃度筛选，统计与「为什么被排除」的口径必须一致。
	"""
	stats = pipeline_result.stats
	hint: dict[str, Any] = {
		"level": level,
		"rejected": stats.active_rejected,
		"unknown_excluded": stats.active_unknown,
	}
	unknown = getattr(pipeline_result, "active_unknown_descs", None) or {}
	if unknown:
		hint["unknown_descs"] = dict(unknown)
		hint["note"] = "活跃度文案无法识别或详情未返回的职位已排除"
	detail_requests = getattr(stats, "detail_requests", 0) or 0
	if detail_requests:
		hint["detail_lookups"] = detail_requests
		hint["detail_note"] = (
			f"列表看不出活跃度，逐个查了 {detail_requests} 个职位详情；"
			"非 online 档位更慢、风控风险更高，低风险场景建议用 --active online"
		)
	return hint


class SearchPipelinePlatformError(Exception):
	def __init__(self, code: str, message: str, details: dict[str, Any] | None = None):
		self.code = code
		self.message = message
		self.details = details
		super().__init__(message)


# ── List-page prefilter ─────────────────────────────────────────────


def prefilter_job(
	raw_item: dict[str, Any],
	criteria: SearchFilterCriteria,
	*,
	platform_name: str | None = None,
) -> tuple[bool, list[str]]:
	"""Fast prefilter using list-page fields only. Returns (pass, rejection_reasons)."""
	reasons: list[str] = []

	# City filter
	city = city_constraint(criteria.city)
	if city:
		item_city = raw_item.get("cityName", "")
		# 非字符串城市字段按未知放行：`int in str` 会抛 TypeError，让整次搜索
		# 落 INTERNAL_ERROR（Issue #1335）。
		if isinstance(item_city, str) and item_city and city not in item_city:
			reasons.append(f"城市不匹配: {item_city} != {city}")

	# Salary filter — reject only if candidate max is below required min
	if criteria.salary:
		req_range = parse_salary_range(criteria.salary)
		item_range = parse_salary_range(raw_item.get("salaryDesc", ""))
		if req_range and item_range:
			if item_range[1] < req_range[0]:
				# 日志原因里不写薪资原值与期望值：职位薪资与用户的期望薪资都属于
				# 私有数据，CodeQL 会按明文记录敏感数据告警（Issue #1394）；具体
				# 数值仍保留在搜索结果的 data 里，TTY 表格也照常展示。
				reasons.append("薪资不足: 低于期望下限")

	# Experience filter
	if criteria.experience:
		item_exp = raw_item.get("jobExperience", "")
		if not meets_experience_threshold(item_exp, criteria.experience):
			reasons.append(f"经验不足: {item_exp} < {criteria.experience}")

	# Education filter
	if criteria.education:
		item_edu = raw_item.get("jobDegree", "")
		if not meets_education_threshold(item_edu, criteria.education):
			reasons.append(f"学历不足: {item_edu} < {criteria.education}")

	# 本地排除关键词：只匹配职位标题（raw jobName 即 JobItem.title），大小写不敏感。
	if criteria.exclude_keywords:
		raw_title = raw_item.get("jobName")
		if not isinstance(raw_title, str):
			raw_title = raw_item.get("title")
		title_text = raw_title if isinstance(raw_title, str) else ""
		folded_title = title_text.casefold()
		for keyword in criteria.exclude_keywords:
			if keyword and keyword.casefold() in folded_title:
				reasons.append(f"职位标题命中排除关键词: {keyword}")
				break

	# ATS 直投：只认平台原始字段严格布尔 True；缺失 / False / 字符串 "true" / 1 都放行。
	if criteria.skip_direct_post and raw_item.get("atsDirectPost") is True:
		reasons.append("ATS 直投岗位已跳过")

	_, job_type_reasons = prefilter_platform_job_type(raw_item, criteria, platform_name=platform_name)
	reasons.extend(job_type_reasons)

	return (len(reasons) == 0, reasons)


def prefilter_platform_job_type(
	raw_item: dict[str, Any],
	criteria: SearchFilterCriteria,
	*,
	platform_name: str | None = None,
) -> tuple[bool, list[str]]:
	"""Fail closed when a platform exposes a verified employment-type enum."""
	reasons: list[str] = []
	# BOSS request jobType=1902 returns a mixed campus/intern pool. For a
	# strict internship-only search, trust the response enum rather than the
	# title or request filter alone.
	if platform_name == "zhipin" and _requests_internship_only(criteria):
		raw_job_type = raw_item.get("jobType")
		if str(raw_job_type) != str(BOSS_INTERNSHIP_RESPONSE_JOB_TYPE):
			reasons.append(f"岗位类型不匹配: jobType={raw_job_type!r} != 实习(4)")

	return (len(reasons) == 0, reasons)


def _requests_internship_only(criteria: SearchFilterCriteria) -> bool:
	requested = set(_split_multi_value(criteria.job_type or ""))
	if requested in ({"实习"}, {"1902"}):
		return True
	raw_job_type = criteria.raw_params.get("jobType", "")
	return not requested and set(_split_multi_value(raw_job_type)) == {"1902"}


# ── Welfare matching ────────────────────────────────────────────────


#: ASCII 关键词的边界 lookaround：只把 ASCII 字母数字视作词字符，不用依赖
#: locale 的 ``\b``（中文等非 ASCII 字符不算词字符，因此 ``AI工具`` 中的 ``AI``
#: 仍能按边界命中）。
_ASCII_ALNUM_LEFT = r"(?<![A-Za-z0-9])"
_ASCII_ALNUM_RIGHT = r"(?![A-Za-z0-9])"


@lru_cache(maxsize=256)
def _ascii_welfare_pattern(keyword: str) -> re.Pattern[str]:
	"""编译纯 ASCII 福利关键词的边界正则；lru_cache 线程安全，正则可共享复用。"""
	return re.compile(_ASCII_ALNUM_LEFT + re.escape(keyword) + _ASCII_ALNUM_RIGHT)


def resolve_welfare_keywords(label: str) -> list[str]:
	"""Resolve a welfare label to matching keywords."""
	return WELFARE_KEYWORDS.get(label, [label])


def _check_welfare_in_text(keywords: list[str], text: str) -> bool:
	"""判断任一福利关键词是否命中文本（区分大小写，与既有行为一致）。

	规则：
	- 非字符串、空字符串与纯空白关键词跳过，避免 ``"" in text`` 恒真或 TypeError；
	- 含任意非 ASCII 字符的关键词（``双休``、``五险一金``、``AI工具``、``C++开发``）
	  保持子串匹配；
	- 所有字符 ord < 128 的纯 ASCII 关键词（字母 / 数字 / 符号，如 ``Go``、``AI``、
	  ``SQL``、``C++``、``R&D``、``Work Life``）按 ASCII 边界匹配：前后不能紧邻
	  ASCII 字母数字，避免 ``Go`` 命中 ``Google``、``SQL`` 命中 ``MySQL``、``C++``
	  命中 ``C++Builder``；中文等非 ASCII 字符不阻挡边界，所以 ``Go 后端`` 与
	  ``AI工具`` 仍能命中 ``Go`` / ``AI``。
	"""
	for keyword in keywords:
		if not isinstance(keyword, str) or not keyword.strip():
			continue
		if keyword.isascii():
			if _ascii_welfare_pattern(keyword).search(text):
				return True
		elif keyword in text:
			return True
	return False


def match_all_welfare(
	conditions: list[tuple[str, list[str]]],
	welfare_list: list[str],
	description: str,
) -> list[str]:
	"""Check all welfare conditions (AND). Returns match descriptions or empty list."""
	# field_list() 只保证容器是 list：平台可能混入数字 / null / 对象等漂移元素，
	# 直接 join 会让整次搜索落成 INTERNAL_ERROR。与 dict_items() 同口径跳过
	# 非字符串元素；description 非字符串按空文本处理（Issue #1329）。
	text = " ".join(item for item in welfare_list if isinstance(item, str))
	description = description if isinstance(description, str) else ""
	full_text = text + " " + description
	results = []
	for label, keywords in conditions:
		if _check_welfare_in_text(keywords, text):
			results.append(f"{label}(标签)")
		elif description and _check_welfare_in_text(keywords, full_text):
			results.append(f"{label}(描述)")
		else:
			return []
	return results


def compute_match_score(item: dict[str, Any], welfare_results: list[str], criteria: SearchFilterCriteria) -> int:
	"""Compute a local 0-100 match score from already-fetched item fields."""
	score = 0

	for result in welfare_results:
		if result.endswith("(标签)"):
			score += 12
		elif result.endswith("(描述)"):
			score += 8

	city = city_constraint(criteria.city)
	if city and city in str(item.get("city", "")):
		score += 12

	if criteria.salary:
		item_range = parse_salary_range(str(item.get("salary", "")))
		criteria_range = parse_salary_range(criteria.salary)
		if item_range and criteria_range and item_range[1] >= criteria_range[0]:
			score += 12

	if criteria.experience and meets_experience_threshold(str(item.get("experience", "")), criteria.experience):
		score += 10

	if criteria.education and meets_education_threshold(str(item.get("education", "")), criteria.education):
		score += 10

	if criteria.query:
		query = criteria.query.lower()
		skills = item.get("skills", [])
		if not isinstance(skills, list):
			skills = []
		searchable = f"{item.get('title', '')} {' '.join(str(skill) for skill in skills)}".lower()
		if query and query in searchable:
			score += 10

	if item.get("welfare"):
		score += 4

	return min(score, 100)


def _unwrap_platform_data(client: Any, response: dict[str, Any]) -> dict[str, Any]:
	"""Read a platform envelope while tolerating legacy test doubles."""
	unwrap = getattr(client, "unwrap_data", None)
	if callable(unwrap):
		data = unwrap(response)
		if isinstance(data, dict):
			return data
	for key in ("zpData", "data"):
		data = response.get(key)
		if isinstance(data, dict):
			return data
	return {}


@dataclass
class _DetailOutcome:
	item: dict[str, Any] | None = None
	fresh_desc: str | None = None
	active_state: str = ""
	active_desc: str = ""
	requested: bool = False


def _job_card_fetcher(client: Any, detail_channel: str) -> Callable[[str, str], dict[str, Any]]:
	"""detail_channel=browser 时只走浏览器通道（CDP 模式），平台没有该方法再退回 job_card。"""
	fetch: Callable[[str, str], dict[str, Any]] = client.job_card
	if detail_channel == "browser":
		browser_fetch = getattr(client, "job_card_browser", None)
		if callable(browser_fetch):
			fetch = browser_fetch
	return fetch


def _fetch_and_check(
	client: Any,
	welfare_conditions: list[tuple[str, list[str]]],
	criteria: SearchFilterCriteria,
	raw_item: dict[str, Any],
	cached_desc: str | None = None,
	*,
	active_level: str | None = None,
	need_active: bool = False,
	list_welfare: list[str] | None = None,
	list_active_desc: str = "",
	before_detail_request: Callable[[], None] | None = None,
	detail_channel: str = "auto",
) -> _DetailOutcome:
	"""Single job: (复用缓存或取详情) + 福利 / 活跃度判断。不访问 cache（线程安全）。

	cached_desc 命中且不需要查活跃度时跳过 job_card 请求；活跃度会变，
	need_active=True 时总是取一次新详情（描述缓存只省福利那部分）。
	list_welfare 是列表标签已经命中的福利结果，此时只需要补活跃度。
	"""
	welfare_list = field_list(raw_item, "welfareList")
	outcome = _DetailOutcome()
	desc = ""
	card_active = ""
	need_desc = bool(welfare_conditions) and not list_welfare
	if need_active or (need_desc and not isinstance(cached_desc, str)):
		if before_detail_request is not None:
			before_detail_request()
		outcome.requested = True
		try:
			card_raw = _job_card_fetcher(client, detail_channel)(
				raw_item.get("securityId", ""),
				raw_item.get("lid", ""),
			)
			if not client.is_success(card_raw):
				code, message = client.parse_error(card_raw)
				raise SearchPipelinePlatformError(code, message or "职位详情获取失败")
			card_data = _unwrap_platform_data(client, card_raw)
			card = card_data.get("jobCard", {}) or {}
			# postDescription 可能是数组 / 对象 / 数字：非字符串进 put_job_desc
			# 会抛 sqlite3.ProgrammingError（--active 串行路径落 NETWORK_ERROR，
			# 无线程池路径命中项被静默丢弃）。按平台文本字段缺失处理（Issue #1335）；
			# 不能 str() 成 "['双休']"，否则福利关键词会从坏结构里误命中。
			raw_desc = card.get("postDescription") if isinstance(card, dict) else None
			desc = raw_desc if isinstance(raw_desc, str) else ""
			raw_active = card.get("activeTimeDesc")
			card_active = raw_active.strip() if isinstance(raw_active, str) else ""
			outcome.fresh_desc = desc  # 仅新取到的描述需写回缓存（主线程处理）
		except NotImplementedError:
			raise SearchPipelinePlatformError(
				"NOT_SUPPORTED",
				"当前平台暂不支持活跃度详情筛选，请去掉 --active 后重试"
				if need_active else "当前平台暂不支持福利详情筛选，请去掉 --welfare 后重试",
			)
		except (OSError, KeyError, TypeError, AttributeError):
			desc = ""
		if isinstance(cached_desc, str) and not desc:
			desc = cached_desc
	elif isinstance(cached_desc, str):
		desc = cached_desc

	active_desc = list_active_desc
	if need_active and active_level is not None:
		active_desc = card_active
		rank = active_desc_rank(card_active)
		if rank is None:
			outcome.active_state = "unknown"
			outcome.active_desc = card_active
			return outcome
		outcome.active_desc = card_active
		if rank < ACTIVE_LEVELS[active_level]:
			outcome.active_state = "reject"
			return outcome
		outcome.active_state = "pass"

	if welfare_conditions:
		match_results = list_welfare or match_all_welfare(welfare_conditions, welfare_list, desc)
		if not match_results:
			return outcome
	else:
		match_results = []

	item = JobItem.from_api(raw_item)
	d = item.to_dict()
	if active_desc:
		d["boss_active_desc"] = active_desc
	if match_results:
		d["welfare_match"] = "✅ " + ", ".join(match_results)
	d["match_score"] = compute_match_score(d, match_results, criteria)
	outcome.item = d
	return outcome


def _fetch_and_check_guarded(
	stop: threading.Event,
	client: Any,
	welfare_conditions: list[tuple[str, list[str]]],
	criteria: SearchFilterCriteria,
	raw_item: dict[str, Any],
	cached_desc: str | None = None,
	**kwargs: Any,
) -> _DetailOutcome:
	"""线程池 worker 入口：平台错误 / 风控一旦出现，同池后续任务不再触网。

	停止标志由 **worker 自己** 在抛出前置位，而不是等主线程收到异常再取消队列——
	主线程的 ``cancel_futures`` 只能取消尚未出队的任务，worker 在主线程反应过来之前
	往往已经取出了下一项（Python 3.14 下几乎必然）。标志置位后被取出的任务直接返回
	空结果，保证「命中风控后不再继续下一项」不依赖线程调度时机（Issue #419）。
	"""
	if stop.is_set():
		return _DetailOutcome()
	def check_stopped() -> None:
		if stop.is_set():
			raise RequestBudgetExceeded("详情批次已停止，请求未发出", code="WORKFLOW_STOPPED")
	try:
		with request_control(check=check_stopped):
			return _fetch_and_check(client, welfare_conditions, criteria, raw_item, cached_desc, **kwargs)
	except (SearchPipelinePlatformError, PlatformRiskError):
		stop.set()
		raise
	except Exception as error:
		if is_request_stop(error):
			stop.set()
		raise


@dataclass
class _DetailTask:
	raw_item: dict[str, Any]
	need_active: bool = False
	list_welfare: list[str] | None = None
	list_active_desc: str = ""


def _record_detail_outcome(
	outcome: _DetailOutcome,
	raw_item: dict[str, Any],
	cache: Any,
	logger: Any,
	matched: list[dict[str, Any]],
	stats: SearchPipelineStats | None,
	unknown_descs: dict[str, int] | None,
	*,
	account: str = "",
) -> None:
	"""主线程处理单个详情结果：写回描述缓存、统计活跃度、收集匹配项。"""
	company = raw_item.get("brandName", "")
	title = raw_item.get("jobName", "")
	if outcome.requested and stats is not None:
		stats.detail_requests += 1
	# 写回缓存（主线程，sqlite 安全）：仅新取到的描述，键用稳定的 encryptJobId
	if outcome.fresh_desc:
		cache.put_job_desc(raw_item.get("encryptJobId", ""), outcome.fresh_desc)
	result = outcome.item
	if outcome.active_state == "reject":
		if stats is not None:
			stats.active_rejected += 1
		logger.info(f"  ❌ {company} - {title}（HR 活跃度不足: {outcome.active_desc}）")
	elif outcome.active_state == "unknown":
		if stats is not None:
			stats.active_unknown += 1
		if unknown_descs is not None:
			key = outcome.active_desc or "(空)"
			unknown_descs[key] = unknown_descs.get(key, 0) + 1
		logger.info(f"  ❌ {company} - {title}（HR 活跃度未知: {outcome.active_desc or '详情未返回'}）")
	elif result:
		# is_greeted 在主线程中安全访问 cache；job_id（encryptJobId）跨请求稳定，
		# securityId 每次搜索都会轮换，但两者都要有账号指纹才作为去重依据。
		sid = result.get("security_id", "")
		job_key = str(result.get("job_id") or "")
		if sid or job_key:
			result["greeted"] = cache.is_greeted(sid, job_id=job_key, account=account)
		matched.append(result)
		logger.info(f"  ✅ {company} - {title}（详情匹配）")
	else:
		logger.info(f"  ❌ {company} - {title}")


def _check_details_parallel(
	client: Any,
	cache: Any,
	logger: Any,
	welfare_conditions: list[tuple[str, list[str]]],
	criteria: SearchFilterCriteria,
	tasks: list[_DetailTask],
	matched: list[dict[str, Any]],
	*,
	active_level: str | None = None,
	stats: SearchPipelineStats | None = None,
	unknown_descs: dict[str, int] | None = None,
	sequential: bool = False,
	before_detail_request: Callable[[], None] | None = None,
	detail_channel: str = "auto",
	max_matches: int | None = None,
	account: str = "",
) -> int:
	"""Detail check, append matched to list. cache 操作在主线程完成。

	主线程先查职位描述缓存命中者跳过取详情；未命中者入线程池取详，
	取回的新描述由主线程写回缓存——所有 cache I/O 留在主线程（sqlite 非线程安全）。
	需要查活跃度的任务总是重新取详情，描述缓存只对福利判断有用。

	sequential=True（--active 需要查详情时）：不开线程池，主线程逐个取详情，
	每次真正发请求前调用 before_detail_request 做间隔（CrawlBudget 也在主线程用 sqlite）。
	max_matches 限制本次补充的匹配数量：有目标时串行，达到目标即停止，返回实际检查数。
	"""
	if max_matches is not None and max_matches <= 0:
		return 0
	# Workflow controls may read the main thread's SQLite checkpoint. Keep those
	# operations sequential rather than moving that connection into a worker.
	sequential = sequential or max_matches is not None or request_controls_active()
	initial_matches = len(matched)
	# 主线程预取缓存：命中的描述随提交一并传入 worker，避免 worker 触网。
	# 键用 encryptJobId（跨搜索稳定）；securityId 每次搜索都变，不能做键。
	cached_by_item = {
		id(task.raw_item): cache.get_job_desc(task.raw_item.get("encryptJobId", ""))
		if welfare_conditions and not task.list_welfare else None
		for task in tasks
	}
	cache_hits = sum(
		1 for task in tasks
		if isinstance(cached_by_item[id(task.raw_item)], str) and not task.need_active
	)
	if cache_hits:
		logger.info(f"  详情缓存命中 {cache_hits}/{len(tasks)}，跳过对应取详情请求")

	if sequential:
		checked = 0
		for task in tasks:
			if max_matches is not None and len(matched) - initial_matches >= max_matches:
				break
			checked += 1
			raw_item = task.raw_item
			company = raw_item.get("brandName", "")
			title = raw_item.get("jobName", "")
			try:
				outcome = _fetch_and_check(
					client, welfare_conditions, criteria, raw_item, cached_by_item[id(raw_item)],
					active_level=active_level,
					need_active=task.need_active,
					list_welfare=task.list_welfare,
					list_active_desc=task.list_active_desc,
					before_detail_request=before_detail_request,
					detail_channel=detail_channel,
				)
			except SearchPipelinePlatformError:
				if stats is not None:
					stats.detail_requests += 1
				logger.info(f"  ❌ {company} - {title}（详情接口失败）")
				raise
			except PlatformRiskError:
				if stats is not None:
					stats.detail_requests += 1
				logger.info(f"  ❌ {company} - {title}（平台风控，停止扫描）")
				raise
			except Exception as error:
				if is_request_stop(error):
					raise
				logger.info(f"  ❌ {company} - {title}（查询失败）")
				continue
			_record_detail_outcome(outcome, raw_item, cache, logger, matched, stats, unknown_descs, account=account)
		return checked

	stop = threading.Event()
	pool = ThreadPoolExecutor(max_workers=_WELFARE_WORKERS)
	failed = False
	try:
		futures = {
			pool.submit(
				_fetch_and_check_guarded,
				stop, client, welfare_conditions, criteria, task.raw_item, cached_by_item[id(task.raw_item)],
				active_level=active_level,
				need_active=task.need_active,
				list_welfare=task.list_welfare,
				list_active_desc=task.list_active_desc,
				detail_channel=detail_channel,
			): task.raw_item
			for task in tasks
		}
		for future in as_completed(futures):
			raw_item = futures[future]
			company = raw_item.get("brandName", "")
			title = raw_item.get("jobName", "")
			try:
				outcome = future.result()
				_record_detail_outcome(outcome, raw_item, cache, logger, matched, stats, unknown_descs, account=account)
			except SearchPipelinePlatformError:
				logger.info(f"  ❌ {company} - {title}（详情接口失败）")
				stop.set()
				failed = True
				raise
			except PlatformRiskError:
				# 风控异常形态（job_card 在 httpx 失败后降级到浏览器通道时抛出）。
				# 响应字典形态已在 _fetch_and_check 里经 parse_error 包成 SearchPipelinePlatformError，
				# 这一支专门堵「异常形态被 except Exception 吞掉、扫描继续跑完整页」的缺口（Issue #419）。
				logger.info(f"  ❌ {company} - {title}（平台风控，停止扫描）")
				stop.set()
				failed = True
				raise
			except Exception as error:
				if is_request_stop(error):
					stop.set()
					failed = True
					raise
				logger.info(f"  ❌ {company} - {title}（查询失败）")
	finally:
		if failed:
			stop.set()
			pool.shutdown(wait=False, cancel_futures=True)
		else:
			pool.shutdown(wait=True)
	return len(tasks)


# ── Main pipeline ───────────────────────────────────────────────────


def run_search_pipeline(
	client: Any,
	cache: Any,
	logger: Any,
	*,
	criteria: SearchFilterCriteria,
	start_page: int = 1,
	max_pages: int = 1,
	limit: int | None = None,
	welfare_conditions: list[tuple[str, list[str]]] | None = None,
	skip_greeted: bool = False,
	before_list_request: Callable[[], None] | None = None,
	active: str | None = None,
	before_detail_request: Callable[[], None] | None = None,
	detail_channel: str = "auto",
	account: str = "",
	continue_when_has_more_unknown: bool = False,
) -> SearchPipelineResult:
	"""Run the full search pipeline: API search → list prefilter → welfare / active detail fallback.

	--active 的请求量控制（#451 回归修复）：
	- online 只看列表，永不查详情，只翻 1 页；
	- 其余档位不带 --welfare 时最多 _ACTIVE_MAX_PAGES 页，且只有「结果不足目标条数、
	  本页仍有职位需要查详情」时才翻下一页；
	- 需要查详情时串行取详情，每次请求前调用 before_detail_request 做间隔；
	  detail_channel=browser 时只走浏览器通道取 job_card。
	- CDP 模式（client.is_browser_only()，或 detail_channel=browser）下福利补详情也串行，
	  不开线程池，避免多个请求同时打到用户 Chrome。

	``continue_when_has_more_unknown`` 只给导出场景使用：平台缺失 / 非布尔的
	``hasMore`` 不等于「没有下一页」，顶层 `export` 会按 count / max_pages
	预算继续扫描（Issue #903）。搜索类调用保持默认 False，仍按保守口径停止。
	"""
	stats = SearchPipelineStats()
	matched: list[dict[str, Any]] = []
	seen_job_ids: set[str] = set()
	unknown_descs: dict[str, int] = {}
	active_level = resolve_active_level(active)
	current_page = start_page
	last_page_scanned = 0
	last_page_reported: int | None = None
	has_more = False
	has_more_reported: bool | None = None
	# 循环自然跑完 max_pages 才算预算耗尽；下面每个 break 覆盖成具体原因。
	stop_reason = "page_budget_exhausted"
	active_only = bool(active_level) and not welfare_conditions
	if active_only:
		max_pages = min(max_pages, detail_filter_max_pages(None, active_level))
	active_target = limit or _ACTIVE_DEFAULT_TARGET
	enrichment_target = limit or (active_target if active_only and active_level != "online" else None)

	for _ in range(max_pages):
		if limit and len(matched) >= limit:
			stop_reason = "limit_reached"
			break

		logger.info(f"正在搜索第 {current_page} 页...")
		search_filters: dict[str, Any] = {
			"city": criteria.city,
			"salary": criteria.salary,
			"experience": criteria.experience,
			"education": criteria.education,
			"industry": criteria.industry,
			"scale": criteria.scale,
			"stage": criteria.stage,
			"job_type": criteria.job_type,
			"page": current_page,
		}
		if criteria.raw_params:
			search_filters["raw_params"] = criteria.raw_params

		if before_list_request is not None:
			before_list_request()
		raw = client.search_jobs(
			criteria.query,
			**search_filters,
		)
		if not client.is_success(raw):
			code, message = client.parse_error(raw)
			details = None
			if isinstance(raw, dict):
				error = raw.get("error")
				if isinstance(error, dict) and isinstance(error.get("details"), dict):
					details = error["details"]
			raise SearchPipelinePlatformError(code, message or "搜索结果获取失败", details=details)
		platform_data = _unwrap_platform_data(client, raw)
		raw_page = platform_data.get("page")
		last_page_reported = (
			raw_page
			if isinstance(raw_page, int) and not isinstance(raw_page, bool) and 1 <= raw_page <= MAX_TRUSTED_PAGE
			else None
		)
		raw_job_list = platform_data.get("jobList")
		job_list = field_list(platform_data, "jobList")
		last_page_scanned = current_page
		stats.pages_scanned += 1
		stats.jobs_seen += len(job_list)

		if not job_list:
			if isinstance(raw_job_list, list):
				# 显式空列表是平台确认的空页：既有契约（Issue #2657）。
				stop_reason = "empty_page"
				break
			# 缺容器 / null / 非列表不能证明列表结束。与顶层 export 快路径同口径
			# （Issue #2932、#3042）：只有平台明确 hasMore=false 才停止；未知时
			# 按 continue_when_has_more_unknown 决定是否继续，翻满预算由循环末尾
			# 的默认原因报 page_budget_exhausted（导出侧据此标 truncated）。
			raw_has_more = platform_data.get("hasMore")
			has_more = raw_has_more is True
			has_more_reported = raw_has_more if isinstance(raw_has_more, bool) else None
			if raw_has_more is False:
				stop_reason = "has_more_false"
				break
			if raw_has_more is not True and not continue_when_has_more_unknown:
				stop_reason = "has_more_unknown"
				break
			current_page += 1
			continue

		# Phase 1: list-page prefilter
		survivors = []
		for raw_item in deduplicate_job_result(job_list, seen_job_ids=seen_job_ids):
			ok, reasons = prefilter_job(raw_item, criteria, platform_name=getattr(client, "name", None))
			if not ok:
				stats.jobs_prefiltered += 1
				logger.info(f"  预筛排除: {raw_item.get('jobName', '')} ({', '.join(reasons)})")
				continue
			if skip_greeted and cache.is_greeted(
				str(raw_item.get("securityId") or ""),
				job_id=str(raw_item.get("encryptJobId") or ""),
				account=account,
			):
				continue
			survivors.append(raw_item)

		# Phase 2: welfare / active filtering or direct collection
		page_needed_detail = False
		page_matched: list[dict[str, Any]] = []
		if welfare_conditions or active_level:
			need_detail: list[_DetailTask] = []
			for raw_item in survivors:
				active_desc = ""
				need_active = False
				if active_level:
					decision, active_desc = list_active_decision(raw_item, active_level)
					if decision == "reject":
						stats.active_rejected += 1
						logger.info(f"  活跃度排除: {raw_item.get('jobName', '')} ({active_desc})")
						continue
					if decision == "unknown":
						stats.active_unknown += 1
						unknown_descs[active_desc] = unknown_descs.get(active_desc, 0) + 1
						logger.info(f"  活跃度未知，排除: {raw_item.get('jobName', '')} ({active_desc})")
						continue
					need_active = decision == "detail"
				match_results: list[str] = []
				if welfare_conditions:
					match_results = match_all_welfare(welfare_conditions, field_list(raw_item, "welfareList"), "")
				if need_active or (welfare_conditions and not match_results):
					need_detail.append(_DetailTask(
						raw_item,
						need_active=need_active,
						list_welfare=match_results or None,
						list_active_desc=active_desc,
					))
					continue
				item = JobItem.from_api(raw_item)
				item.greeted = cache.is_greeted(item.security_id, job_id=item.job_id, account=account)
				if skip_greeted and item.greeted:
					continue
				d = item.to_dict()
				if active_desc:
					d["boss_active_desc"] = active_desc
				if match_results:
					d["welfare_match"] = "✅ " + ", ".join(match_results)
				d["match_score"] = compute_match_score(d, match_results, criteria)
				page_matched.append(d)
				stats.jobs_matched += 1
				logger.info(f"  ✅ {item.company} - {item.title}（{'标签匹配' if match_results else '列表活跃度匹配'}）")

			if need_detail:
				reason = "标签未命中" if not active_level else "列表信息不足"
				# CDP 模式（配置或本进程已接上 CDP Chrome）：详情只走浏览器 job_card，且不并发。
				if detail_channel != "browser" and client_is_browser_only(client):
					detail_channel = "browser"
				# 有 --active 或 CDP 模式时串行 + 间隔取详情（单独或叠加 --welfare 都一样保守）
				sequential = bool(active_level) or detail_channel == "browser" or enrichment_target is not None
				remaining = (
					max(0, enrichment_target - len(matched) - len(page_matched))
					if enrichment_target is not None else None
				)
				if remaining is None or remaining > 0:
					logger.info(f"  {reason} {len(need_detail)} 个，{'逐个' if sequential else '并行'}查详情...")
					before = len(page_matched)
					checked = _check_details_parallel(
						client, cache, logger, welfare_conditions or [], criteria, need_detail, page_matched,
						active_level=active_level, stats=stats, unknown_descs=unknown_descs,
						sequential=sequential,
						before_detail_request=before_detail_request if sequential else None,
						detail_channel=detail_channel,
						max_matches=remaining,
						account=account,
					)
					page_needed_detail = checked > 0
					stats.detail_checks += checked
					stats.jobs_matched += len(page_matched) - before

			# Post-filter skip_greeted for detail-matched items
			if skip_greeted:
				page_matched = [m for m in page_matched if not m.get("greeted", False)]
		else:
			for raw_item in survivors:
				item = JobItem.from_api(raw_item)
				item.greeted = cache.is_greeted(item.security_id, job_id=item.job_id, account=account)
				if skip_greeted and item.greeted:
					continue
				d = item.to_dict()
				d["match_score"] = compute_match_score(d, [], criteria)
				page_matched.append(d)
				stats.jobs_matched += 1

		# 标签、描述缓存和网络补充均按原列表顺序输出，避免完成顺序改变编号。
		positions = {
			(str(item.get("encryptJobId") or ""), str(item.get("securityId") or ""), str(item.get("lid") or "")): index
			for index, item in enumerate(survivors)
		}
		page_matched.sort(key=lambda item: positions.get(
			(str(item.get("job_id") or ""), str(item.get("security_id") or ""), str(item.get("lid") or "")),
			len(survivors),
		))
		matched.extend(page_matched)

		raw_has_more = platform_data.get("hasMore")
		# 控制流：缺失/非布尔默认视为「本页之后不再翻」，避免无界请求；
		# 导出场景（continue_when_has_more_unknown）按 count / max_pages
		# 继续扫描，与顶层 `boss export` 的 #903 口径一致。
		has_more = raw_has_more is True
		has_more_reported = raw_has_more if isinstance(raw_has_more, bool) else None
		if raw_has_more is False:
			stop_reason = "has_more_false"
			break
		if raw_has_more is not True and not continue_when_has_more_unknown:
			stop_reason = "has_more_unknown"
			break
		if limit and len(matched) >= limit:
			stop_reason = "limit_reached"
			break
		if active_only and (len(matched) >= active_target or not page_needed_detail):
			# 已凑够，或本页全靠列表字段判定完——不再为活跃度多翻页
			stop_reason = "active_target_reached"
			break
		current_page += 1

	if limit:
		matched = matched[:limit]

	return SearchPipelineResult(
		items=matched,
		has_more=has_more,
		has_more_reported=has_more_reported,
		stop_reason=stop_reason,
		total=len(matched),
		last_page=last_page_scanned,
		last_page_reported=last_page_reported,
		stats=stats,
		active_unknown_descs=unknown_descs,
	)
