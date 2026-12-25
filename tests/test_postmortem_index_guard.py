"""postmortem 索引守卫：复盘目录必须有索引，索引覆盖每篇记录，元信息格式合法。

postmortem/README.md 的模板与「写作约定」承诺索引人工维护、事实与提交一致，
但此前没有机器校验（README 原文自述「索引由人工维护，暂无脚本校验」）。本守卫
仿照 ADR 索引守卫（tests/test_open_source_docs.py 的
test_adr_index_covers_every_record）把该承诺机械化：

- 每篇 ``postmortem/PM-NNN-<标题>.md`` 必须被 README 索引表以相对链接引用；
  索引里不得出现指向不存在文件的链接（防索引漂移双向）。
- 编号必须从 PM-001 起连续无空洞（防跳号造成的「历史被抹掉」假象）。
- 每篇文件的标题行、严重级别、关联 PR 元信息必须符合 README 模板的固定格式，
  PR 编号形如 ``#NNNN``（防模板悄悄变形后索引表与正文对不上）。
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
POSTMORTEM_DIR = ROOT / "postmortem"

_RECORD_PATTERN = re.compile(r"^PM-(\d{3})-[a-z0-9-]+\.md$")
_INDEX_LINK_PATTERN = re.compile(r"\]\((PM-\d{3}-[^)]+\.md)\)")
_SEVERITY_LINE = re.compile(r"^- 严重级别：(低|中|高)\s*$", re.MULTILINE)
_PR_LINE = re.compile(r"^- 关联 PR：.*#\d{4,}", re.MULTILINE)
_IMPACT_LINE = re.compile(r"^- 影响版本：\S", re.MULTILINE)


def _records() -> dict[str, int]:
	"""返回 {文件名: 编号}；文件名不符合 PM-NNN-短横线标题 约定的直接判失败。"""
	found: dict[str, int] = {}
	for path in sorted(POSTMORTEM_DIR.glob("*.md")):
		if path.name == "README.md":
			continue
		match = _RECORD_PATTERN.match(path.name)
		assert match, f"postmortem/{path.name} 不符合 PM-NNN-短横线标题.md 命名约定"
		found[path.name] = int(match.group(1))
	return found


def test_postmortem_index_covers_every_record() -> None:
	"""索引表必须与目录内容一一对应：无漏登记、无死链接。"""
	records = _records()
	assert records, "postmortem/ 应至少有一份复盘"

	index = (POSTMORTEM_DIR / "README.md").read_text(encoding="utf-8")
	linked = set(_INDEX_LINK_PATTERN.findall(index))
	assert linked == set(records), (
		f"索引与记录不一致：缺少 {set(records) - linked}，多余 {linked - set(records)}"
	)


def test_postmortem_numbers_are_contiguous() -> None:
	"""编号必须从 PM-001 起连续：跳号意味着有复盘被删掉且没有留痕。"""
	numbers = sorted(_records().values())
	assert numbers == list(range(1, len(numbers) + 1)), (
		f"postmortem 编号不连续或有空洞：{numbers}"
	)


def test_postmortem_records_follow_template_metadata() -> None:
	"""每篇复盘的标题与元信息头必须符合 README 模板，且索引表登记了对应 PR。"""
	index = (POSTMORTEM_DIR / "README.md").read_text(encoding="utf-8")
	for name, number in _records().items():
		content = (POSTMORTEM_DIR / name).read_text(encoding="utf-8")
		assert content.startswith(f"# PM-{number:03d}："), (
			f"{name} 标题行必须以「# PM-{number:03d}：」开头"
		)
		assert _SEVERITY_LINE.search(content), f"{name} 缺少「- 严重级别：低/中/高」元信息"
		assert _PR_LINE.search(content), f"{name} 缺少「- 关联 PR：#NNNN」元信息"
		assert _IMPACT_LINE.search(content), f"{name} 缺少「- 影响版本：」元信息"
		for section in ("## 现象", "## 根因", "## 修复", "## 预防"):
			assert section in content, f"{name} 缺少「{section}」小节"
		# 索引表必须登记该篇的编号，且行内含指向该文件的链接（双向防漂移）。
		row = next(
			(line for line in index.splitlines() if line.startswith(f"| PM-{number:03d} |")),
			None,
		)
		assert row is not None, f"索引表缺少 PM-{number:03d} 行"
		assert f"({name})" in row, f"索引表 PM-{number:03d} 行未链接到 {name}"
