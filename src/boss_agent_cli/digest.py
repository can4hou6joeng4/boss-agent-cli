import time
from typing import Any

from boss_agent_cli.api.models import dict_items
from boss_agent_cli.services.chat_utils import escape_md_cell as _escape_md_cell
from boss_agent_cli.services.text_files import sanitize_surrogates, strip_control


def build_digest(*, new_matches: list[dict[str, Any]], follow_ups: list[dict[str, Any]], interviews: list[dict[str, Any]]) -> dict[str, Any]:
	return {
		"new_match_count": len(new_matches),
		"follow_up_count": len(follow_ups),
		"interview_count": len(interviews),
		"new_matches": new_matches,
		"follow_ups": follow_ups,
		"interviews": interviews,
		"summary": f"{len(new_matches)} new matches, {len(follow_ups)} follow-ups, {len(interviews)} interviews",
	}


def _fmt_follow_up(item: dict[str, Any]) -> str:
	company = _escape_md_cell(item.get("company") or "-")
	title = _escape_md_cell(item.get("title") or "-")
	stage = _escape_md_cell(item.get("stage") or "")
	relation = _escape_md_cell(item.get("relation") or "")
	unread = item.get("unread") or 0
	last_msg = _escape_md_cell(item.get("last_msg") or "")
	last_time = _escape_md_cell(item.get("last_time") or "")
	reason = _escape_md_cell(item.get("reason") or "")
	header_parts = [f"**{company}**"]
	if title and title != "-":
		header_parts.append(f"· {title}")
	if relation:
		header_parts.append(f"· {relation}")
	if stage:
		header_parts.append(f"· 阶段：{stage}")
	if unread:
		header_parts.append(f"· 未读 {unread}")
	if last_time:
		header_parts.append(f"· {last_time}")
	line = "- " + " ".join(header_parts)
	if reason:
		line += f"\n  原因：{reason}"
	if last_msg and last_msg != "-":
		line += f"\n  > {last_msg}"
	return line


def _fmt_new_match(item: dict[str, Any]) -> str:
	company = _escape_md_cell(item.get("company") or "-")
	title = _escape_md_cell(item.get("title") or "-")
	relation = _escape_md_cell(item.get("relation") or "")
	unread = item.get("unread") or 0
	last_msg = _escape_md_cell(item.get("last_msg") or "")
	last_time = _escape_md_cell(item.get("last_time") or "")
	header = f"**{company}**"
	if title and title != "-":
		header += f" · {title}"
	if relation:
		header += f" · {relation}"
	if unread:
		header += f" · 未读 {unread}"
	if last_time:
		header += f" · {last_time}"
	line = f"- {header}"
	if last_msg and last_msg != "-":
		line += f"\n  > {last_msg}"
	return line


def _fmt_interview(item: dict[str, Any]) -> str:
	company = _escape_md_cell(item.get("company") or "-")
	title = _escape_md_cell(item.get("title") or "-")
	interview_time = _escape_md_cell(item.get("last_time") or "")
	status = _escape_md_cell(item.get("last_msg") or "")
	parts = [f"**{title}**"]
	if company and company != "-":
		parts.append(f"（{company}）")
	if interview_time:
		parts.append(f"· {interview_time}")
	if status and status != "-":
		parts.append(f"· {status}")
	return "- " + " ".join(parts)


def render_digest_markdown(data: dict[str, Any], *, generated_at: str | None = None) -> str:
	"""把 build_digest 产出的结构化数据渲染为 Markdown 文本，可直接发邮件/飞书。"""
	if generated_at is None:
		generated_at = time.strftime("%Y-%m-%d %H:%M:%S")

	# 非对象条目按缺失过滤（与 #2162 的导出服务边界同口径）：列表元素是
	# null / 字符串 / 数字时不能整份日报渲染失败（Issue #2214）。
	new_matches = dict_items(data.get("new_matches"))
	follow_ups = dict_items(data.get("follow_ups"))
	interviews = dict_items(data.get("interviews"))

	lines: list[str] = []
	lines.append("# 每日求职摘要")
	lines.append("")
	lines.append(f"_生成时间：{generated_at}_")
	lines.append("")

	lines.append("## 核心指标")
	lines.append("")
	lines.append("| 维度 | 数量 |")
	lines.append("|------|------|")
	lines.append(f"| 新匹配（待回复） | {len(new_matches)} |")
	lines.append(f"| 待跟进 | {len(follow_ups)} |")
	lines.append(f"| 面试 | {len(interviews)} |")
	lines.append("")
	if data.get("truncated"):
		# 聚合不完整时计数只是已扫描页的前缀（页数上限或重复页仍有后续）；
		# 这份 Markdown 常被直接转发，不带说明会被当成全量日报（Issue #885、#2956）。
		pages = data.get("chat_pages_scanned")
		lines.append(f"> 注意：沟通列表未能完整翻完（已扫描前 {pages} 页），以上计数只覆盖这些页。")
		lines.append("")

	lines.append("## 新匹配")
	lines.append("")
	if not new_matches:
		lines.append("_暂无新匹配_")
	else:
		for item in new_matches:
			lines.append(_fmt_new_match(item))
	lines.append("")

	lines.append("## 待跟进")
	lines.append("")
	if not follow_ups:
		lines.append("_暂无待跟进_")
	else:
		for item in follow_ups:
			lines.append(_fmt_follow_up(item))
	lines.append("")

	lines.append("## 面试")
	lines.append("")
	if not interviews:
		lines.append("_暂无面试_")
	else:
		for item in interviews:
			lines.append(_fmt_interview(item))
	lines.append("")

	lines.append("---")
	lines.append("")
	lines.append("_由 `boss digest --format md` 生成 · [boss-agent-cli](https://github.com/can4hou6joeng4/boss-agent-cli)_")
	lines.append("")

	# 平台文本可能含孤立代理字符（如被截断的 emoji）：在渲染出口按
	# backslashreplace 归一，`-o` 的 bytes 计算、`--json` 的 data.content 与
	# md 直写 stdout 三个分支才不会再抛 UnicodeEncodeError，也不会出现
	# 「文件已写出却报失败」（Issue #2142，与 stats #2109 同口径）。
	# 同一出口剥离 ESC / OSC / CSI 等控制字符（Issue #3618）：last_msg 等字段
	# 由招聘者外部可控，日报常被直接转发，原样落盘后 `cat` 同样触发终端注入。
	return strip_control(sanitize_surrogates("\n".join(lines)))
