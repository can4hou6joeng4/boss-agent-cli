"""CHANGELOG 结构：`[Unreleased]` 在最前，已发布版本严格降序（Issue #1676）。

3.4.92 发版时把 `## [Unreleased]` 原地替换成版本标题、又在原段落后插入新的
`[Unreleased]`，导致 3.4.92 段落在文件中停在了 3.4.91 上方。发版流程是手工
替换标题，没有结构化断言时同类错位会再次发生。

3.x 及更早的历史段已拆分归档到 `docs/changelog-archive.md`：CHANGELOG.md
只保留 `[Unreleased]` 与 4.x 段，两者版本段不得重叠，历史也不得回流。
"""

import re
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
_CHANGELOG = _ROOT / "CHANGELOG.md"
_ARCHIVE = _ROOT / "docs" / "changelog-archive.md"
_HEADING = re.compile(r"^## \[([^\]]+)\]")

#: CHANGELOG.md 只保留该大版本及以上的已发布段（3.x 及更早归档）。
_CHANGELOG_MIN_MAJOR = 4
#: 拆分后 CHANGELOG.md 约 64 KB；上限留出增长余量，同时防止 3.x 历史整段回流。
_CHANGELOG_MAX_BYTES = 150 * 1024
#: 归档当前有 400+ 个版本段；下限只防历史被误删，不锁死具体数量。
_ARCHIVE_MIN_SECTIONS = 100


def _section_names(path: Path = _CHANGELOG) -> list[str]:
	return [
		match.group(1)
		for line in path.read_text(encoding="utf-8").splitlines()
		if (match := _HEADING.match(line))
	]


def _released(names: list[str]) -> list[str]:
	return [name for name in names if name != "Unreleased"]


def _version_key(version: str) -> tuple[int, ...]:
	return tuple(int(part) for part in version.split("."))


def test_unreleased_is_the_first_section() -> None:
	names = _section_names()
	assert names, "CHANGELOG.md 没有任何版本段"
	assert names[0] == "Unreleased"


def test_released_versions_are_strictly_descending() -> None:
	released = [name for name in _section_names() if name != "Unreleased"]
	assert all(
		_version_key(previous) > _version_key(current)
		for previous, current in zip(released, released[1:])
	), "CHANGELOG 版本段必须严格降序；发版时不要移动或重复插入旧版本标题"


def test_changelog_only_keeps_current_major_sections() -> None:
	released = _released(_section_names())
	assert released, "CHANGELOG.md 没有任何已发布版本段"
	older = [name for name in released if _version_key(name) < (_CHANGELOG_MIN_MAJOR, 0, 0)]
	assert not older, (
		f"CHANGELOG.md 只应保留 {_CHANGELOG_MIN_MAJOR}.x 及以上版本段；"
		f"更早的历史请归档到 docs/changelog-archive.md：{older[:5]}"
	)


def test_archive_exists_and_only_contains_older_sections() -> None:
	assert _ARCHIVE.exists(), "docs/changelog-archive.md 不存在；3.x 及更早历史不能丢"
	names = _section_names(_ARCHIVE)
	assert names, "docs/changelog-archive.md 没有任何版本段"
	assert "Unreleased" not in names, "归档只收历史版本段，不应包含 Unreleased"
	newer = [name for name in names if _version_key(name) >= (_CHANGELOG_MIN_MAJOR, 0, 0)]
	assert not newer, (
		f"docs/changelog-archive.md 只应收录 {_CHANGELOG_MIN_MAJOR}.x 之前的版本段，"
		f"新版本变更仍记录在 CHANGELOG.md：{newer[:5]}"
	)
	assert len(names) >= _ARCHIVE_MIN_SECTIONS, (
		f"归档版本段只剩 {len(names)} 个（下限 {_ARCHIVE_MIN_SECTIONS}），疑似历史被误删"
	)


def test_changelog_and_archive_versions_are_disjoint_and_combined_descending() -> None:
	changelog = _released(_section_names())
	archive = _section_names(_ARCHIVE)
	overlap = sorted(set(changelog) & set(archive))
	assert not overlap, f"CHANGELOG.md 与 docs/changelog-archive.md 版本段重叠: {overlap[:5]}"
	combined = changelog + archive
	assert len(combined) == len(set(combined)), "CHANGELOG 与归档合并后存在重复版本段"
	assert all(
		_version_key(previous) > _version_key(current)
		for previous, current in zip(combined, combined[1:])
	), "CHANGELOG 与归档合并后版本段必须整体严格降序，归档不得插入新版本段"


def test_changelog_stays_within_size_budget() -> None:
	size = _CHANGELOG.stat().st_size
	assert size < _CHANGELOG_MAX_BYTES, (
		f"CHANGELOG.md 已达 {size} 字节（上限 {_CHANGELOG_MAX_BYTES}）；"
		"3.x 及更早历史应归档到 docs/changelog-archive.md，不要回流"
	)
