"""决策笔记索引守卫：docs/notes 的索引双向覆盖、按日期倒序，且笔记结构符合体例。

docs/notes/README.md 的「体例」与「Status 状态行」承诺了固定结构，但此前没有
机器校验：索引已漂移（新笔记漏登记、已有行不按日期倒序）。本守卫仿照 ADR 索引
守卫（tests/test_open_source_docs.py 的 test_adr_index_covers_every_record）与
postmortem 索引守卫（tests/test_postmortem_index_guard.py）把这些约定机械化：

- ``docs/notes/README.md`` 的索引表必须与目录内容一一对应：每篇
  ``YYYY-MM-DD-<slug>.md`` 笔记都被索引以相对链接引用，索引里不得出现指向
  不存在文件的链接（防索引漂移双向）。
- 每篇笔记文件名必须是合法日历日期加 slug；索引表按日期降序（新的在前），
  且每行日期与所链接笔记的文件名日期一致。
- 每篇笔记的标题后首行是 ``Status: proposed | implemented | rejected``，
  必须写明可追溯的 Issue / PR 号，并按固定顺序包含三节：
  ``## 决策``、``## 理由与权衡``、``## 影响与推翻条件``。
  体例允许在末尾追加「后续修正」小节，守卫不限制额外小节。
"""

from __future__ import annotations

import re
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NOTES_DIR = ROOT / "docs" / "notes"

_NOTE_FILENAME_PATTERN = re.compile(r"^(\d{4}-\d{2}-\d{2})-[a-z0-9-]+\.md$")
_NOTE_LINK_PATTERN = re.compile(r"\]\((\d{4}-\d{2}-\d{2}-[^)]+\.md)\)")
_INDEX_ROW_PATTERN = re.compile(r"^\|\s*(\d{4}-\d{2}-\d{2})\s*\|")
_STATUS_LINE_PATTERN = re.compile(r"^Status: (proposed|implemented|rejected)$")
_SOURCE_LINE_PATTERN = re.compile(r"^- 来源：.*(?:Issue\s*#\d+|PR\s*#\d+)", re.MULTILINE)
_SECTIONS = ("## 决策", "## 理由与权衡", "## 影响与推翻条件")


def _notes() -> dict[str, date]:
	"""返回 {文件名: 文件名日期}；文件名不合规或日期不存在直接判失败。"""
	notes: dict[str, date] = {}
	for path in sorted(NOTES_DIR.glob("*.md")):
		if path.name == "README.md":
			continue
		match = _NOTE_FILENAME_PATTERN.match(path.name)
		assert match, f"docs/notes/{path.name} 不符合 YYYY-MM-DD-<slug>.md 命名约定"
		raw_date = match.group(1)
		try:
			day = date.fromisoformat(raw_date)
		except ValueError as exc:
			raise AssertionError(f"docs/notes/{path.name} 的日期 {raw_date} 不是合法日历日期") from exc
		notes[path.name] = day
	return notes


def _index_section() -> str:
	"""返回 README 的「## 索引」小节正文；缺失小节直接判失败。"""
	content = (NOTES_DIR / "README.md").read_text(encoding="utf-8")
	marker = "## 索引"
	assert marker in content, "docs/notes/README.md 缺少「## 索引」小节"
	return content.split(marker, 1)[1]


def test_decision_notes_index_covers_every_note() -> None:
	"""索引表必须与目录内容一一对应：无漏登记、无死链接、无重复链接。"""
	notes = _notes()
	assert notes, "docs/notes/ 应至少有一篇决策笔记"

	index = _index_section()
	links = _NOTE_LINK_PATTERN.findall(index)
	dead = sorted({name for name in links if not (NOTES_DIR / name).is_file()})
	assert dead == [], f"索引链接指向不存在的文件：{dead}"
	linked = set(links)
	assert linked == set(notes), f"索引与笔记不一致：缺少 {set(notes) - linked}，多余 {linked - set(notes)}"
	assert len(links) == len(linked), f"索引重复链接了同一篇笔记：{links}"


def test_decision_note_index_is_sorted_newest_first() -> None:
	"""索引表按日期降序（新的在前），且每行日期与链接文件名的日期一致。"""
	notes = _notes()
	rows: list[tuple[date, str]] = []
	for line in _index_section().splitlines():
		row = _INDEX_ROW_PATTERN.match(line)
		if not row:
			continue
		day = date.fromisoformat(row.group(1))
		link = _NOTE_LINK_PATTERN.search(line)
		assert link, f"索引行缺少笔记链接：{line}"
		rows.append((day, link.group(1)))

	assert len(rows) == len(notes), f"索引行数 {len(rows)} 与笔记数 {len(notes)} 不一致"
	assert [day for day, _ in rows] == sorted((day for day, _ in rows), reverse=True), (
		f"索引未按日期降序：{[day.isoformat() for day, _ in rows]}"
	)
	for day, name in rows:
		assert name in notes, f"索引行链接指向不存在的笔记：{name}"
		assert notes[name] == day, (
			f"索引行日期 {day.isoformat()} 与 {name} 的文件名日期 {notes[name].isoformat()} 不一致"
		)


def test_decision_notes_follow_structure_conventions() -> None:
	"""每篇笔记符合体例：标题、Status 首行、Issue/PR 来源行、固定三节及顺序。"""
	for name in _notes():
		content = (NOTES_DIR / name).read_text(encoding="utf-8")
		lines = content.splitlines()
		assert lines and lines[0].startswith("# "), f"{name} 必须以「# 标题」开头"
		first_content = next((line.strip() for line in lines[1:] if line.strip()), "")
		assert _STATUS_LINE_PATTERN.match(first_content), (
			f"{name} 标题后首行必须是「Status: proposed | implemented | rejected」，实际为：{first_content!r}"
		)
		assert _SOURCE_LINE_PATTERN.search(content), f"{name} 缺少带 Issue / PR 号的「- 来源：」行"
		positions: list[int] = []
		for section in _SECTIONS:
			match = re.search(rf"^{re.escape(section)}\s*$", content, re.MULTILINE)
			assert match, f"{name} 缺少「{section}」小节"
			positions.append(match.start())
		assert positions == sorted(positions), f"{name} 的三节顺序必须为：{'、'.join(_SECTIONS)}"
