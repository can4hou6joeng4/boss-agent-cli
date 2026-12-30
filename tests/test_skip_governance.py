"""测试 skip 治理守卫：跳过必须有类别、有上限、有复核期限。

动机（参考 open-vetta 的 check-test-hygiene 思路）：pytest 的 skip/skipif 是
「让红灯消失」的最常见通道——无治理时，测试悄悄跳过不会有人发现，绿灯失去
含金量。本仓库 tests/ 现存 139 处跳过（含模块级标记与可选依赖导入），全部属于
平台/环境相关的合法跳过（Windows 行为差异、文件系统特性、root 权限语义、
外部工具缺失、运行环境能力），但没有登记治理。

治理模型（类别基线，而非逐处登记——逐处登记对现有存量侵入过大且极易
在合并冲突中丢失）：

- 用 AST 扫描 tests/ 下所有 ``@pytest.mark.skip`` / ``@pytest.mark.skipif``
  装饰器与 ``pytest.skip(...)`` 调用，按条件与 reason 归类到
  ``tests/skip-governance-baseline.json`` 登记的类别。
- 每个类别登记容量上限（count）与复核期限（review-by，ISO 日期）。
- 守卫断言：a) 每处跳过都能归入已登记类别（未归类的跳过 = 新增跳过，直接
  失败并要求显式登记评审）；b) 同类计数不得超过上限（防同类跳过无声增长）；
  c) review-by 过期即失败（到期必须人工复核该类是否仍必要）；d) 基线类别
  不得对应零计数的死条目（防基线腐化）。

基线只许收紧不许放宽：调大 count 或延后 review-by 的变更必须在评审说明。
"""

from __future__ import annotations

import ast
import json
import re
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TESTS_DIR = ROOT / "tests"
BASELINE_PATH = TESTS_DIR / "skip-governance-baseline.json"

# 类别判定规则：按 (条件表达式, reason) 的小写文本匹配，规则顺序即优先级。
# 新类别必须先在基线 JSON 登记（含 reason 与 review-by），否则守卫失败。
_CATEGORY_RULES: list[tuple[str, re.Pattern[str]]] = [
	(
		"windows-nt",
		re.compile(
			r"win32|windows|os\.name == ['\"]nt['\"]|\bnt\b|"
			r"posix process sessions|posix process-group semantics"
		),
	),
	(
		"root-or-perm",
		re.compile(r"geteuid|root|chmod|chown|权限位|unreadable|不可读"),
	),
	(
		"fs-feature",
		re.compile(
			r"mkfifo|fifo|symlink|os\.link|hard ?link|硬链接|符号链接|"
		r"utf8|utf-8|posix 文件系统|"
			r"file ?system|文件系统|immutable|darwin"
		),
	),
	(
		"external-tool",
		re.compile(
			r"shutil\.which|which\(|node|\bnpm\b|\bboss\b 入口|importorskip"
		),
	),
	(
		"environment-capability",
		re.compile(
			r"git 工作副本|dbstat|pwd|/dev/zero|整数转换上限|maxdigits|"
			r"unknown_user|未知用户|RuntimeError|"
			r"click|environ|getenv|运行解释器|位数上限|int 字符串"
		),
	),
]


def _classify(condition: str, reason: str) -> str | None:
	"""把一处跳过归入基线类别；无法归类返回 None（守卫会要求显式登记）。"""
	text = f"{condition} {reason}".lower()
	for name, pattern in _CATEGORY_RULES:
		if pattern.search(text):
			return name
	return None


def _scan_skips() -> list[tuple[str, int, str, str]]:
	"""返回 [(相对路径, 行号, 条件文本, reason 文本), ...]。"""
	found: list[tuple[str, int, str, str]] = []
	for path in sorted(TESTS_DIR.rglob("*.py")):
		if path.name == Path(__file__).name:
			continue  # 本守卫自身不产生跳过
		tree = ast.parse(path.read_text(encoding="utf-8"))
		pytest_names = _pytest_names(tree)
		pytest_mark_names = _pytest_mark_names(tree)
		pytest_marker_names = _pytest_marker_names(tree)
		imported_skip_names = _imported_skip_names(tree)
		skip_aliases = _module_skip_aliases(
			tree, pytest_names, pytest_mark_names, pytest_marker_names
		)
		for statement in tree.body:
			if not isinstance(statement, (ast.Assign, ast.AnnAssign)):
				continue
			targets = (
				statement.targets
				if isinstance(statement, ast.Assign)
				else [statement.target]
			)
			if not any(
				isinstance(target, ast.Name) and target.id == "pytestmark"
				for target in targets
			):
				continue
			values = (
				statement.value.elts
				if isinstance(statement.value, (ast.List, ast.Tuple))
				else [statement.value]
			)
			for marker in values:
				if not _is_skip_decorator(
					marker, pytest_names, pytest_mark_names, pytest_marker_names
				):
					continue
				condition = (
					ast.unparse(marker.args[0])
					if isinstance(marker, ast.Call) and marker.args
					else ast.unparse(marker)
				)
				reason = ""
				if isinstance(marker, ast.Call):
					for keyword in marker.keywords:
						if keyword.arg == "reason":
							reason = ast.unparse(keyword.value)
				found.append(
					(
						path.relative_to(ROOT).as_posix(),
						statement.lineno,
						condition,
						reason,
					)
				)
		for node in ast.walk(tree):
			if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
				for decorator in node.decorator_list:
					details = _skip_decorator_details(
						decorator,
						skip_aliases,
						pytest_names,
						pytest_mark_names,
						pytest_marker_names,
					)
					if details is None:
						continue
					condition, reason = details
					found.append(
						(
							path.relative_to(ROOT).as_posix(),
							decorator.lineno,
							condition,
							reason,
						)
					)
			if isinstance(node, ast.Call) and _is_skip_call(
				node, pytest_names, imported_skip_names
			):
				name = node.func.attr if isinstance(node.func, ast.Attribute) else node.func.id
				reason = ast.unparse(node.args[0]) if node.args else ""
				condition = ast.unparse(node) if name == "importorskip" else ""
				found.append(
					(
						path.relative_to(ROOT).as_posix(),
						node.lineno,
						condition,
						reason,
					)
				)
	return found


def _pytest_names(tree: ast.Module) -> set[str]:
	"""返回 pytest 模块的本地名称，包含 import 别名。"""
	names = {"pytest"}
	for node in tree.body:
		if isinstance(node, ast.Import):
			for alias in node.names:
				if alias.name == "pytest":
					names.add(alias.asname or alias.name)
	return names


def _pytest_mark_names(tree: ast.Module) -> set[str]:
	"""返回 pytest.mark 的本地名称，包含 from pytest 导入别名。"""
	names = {"mark"}
	for node in tree.body:
		if isinstance(node, ast.ImportFrom) and node.module == "pytest":
			for alias in node.names:
				if alias.name == "mark":
					names.add(alias.asname or alias.name)
	return names


def _pytest_marker_names(tree: ast.Module) -> set[str]:
	"""返回 skip/skipif 装饰器的本地名称。"""
	names = {"skip", "skipif"}
	for node in tree.body:
		if isinstance(node, ast.ImportFrom) and node.module == "pytest.mark":
			for alias in node.names:
				if alias.name in names:
					names.add(alias.asname or alias.name)
	return names


def _imported_skip_names(tree: ast.Module) -> set[str]:
	"""返回 from pytest import skip/importorskip 的本地名称。"""
	names: set[str] = set()
	for node in tree.body:
		if isinstance(node, ast.ImportFrom) and node.module == "pytest":
			for alias in node.names:
				if alias.name in {"skip", "importorskip"}:
					names.add(alias.asname or alias.name)
	return names


def _is_skip_call(
	node: ast.Call, pytest_names: set[str], imported_skip_names: set[str]
) -> bool:
	if isinstance(node.func, ast.Name):
		return node.func.id in imported_skip_names
	return (
		isinstance(node.func, ast.Attribute)
		and node.func.attr in {"skip", "importorskip"}
		and isinstance(node.func.value, ast.Name)
		and node.func.value.id in pytest_names
	)


def _is_skip_decorator(
	decorator: ast.expr,
	pytest_names: set[str],
	pytest_mark_names: set[str],
	pytest_marker_names: set[str],
) -> bool:
	"""判断装饰器是否为 pytest.mark.skip / pytest.mark.skipif。"""
	node = decorator
	if isinstance(node, ast.Call):
		node = node.func
	if isinstance(node, ast.Name):
		return node.id in pytest_marker_names
	if not (isinstance(node, ast.Attribute) and node.attr in pytest_marker_names):
		return False
	value = node.value
	# pytest.mark.skip / pytest.mark.skipif
	if isinstance(value, ast.Attribute) and value.attr == "mark":
		return isinstance(value.value, ast.Name) and value.value.id in pytest_names
	if isinstance(value, ast.Name) and value.id in pytest_mark_names:
		return True
	return False


def _module_skip_aliases(
	tree: ast.Module,
	pytest_names: set[str],
	pytest_mark_names: set[str],
	pytest_marker_names: set[str],
) -> dict[str, ast.expr]:
	"""收集模块级别名到 skip 装饰器表达式的映射。

	例如 ``_requires_chromium = pytest.mark.skipif(...)``。只收集 tree.body 顶层
	赋值，且右侧本身必须是 skip 装饰器；``pytestmark`` 由独立的模块级标记逻辑处理。
	"""
	aliases: dict[str, ast.expr] = {}
	for statement in tree.body:
		if not isinstance(statement, (ast.Assign, ast.AnnAssign)):
			continue
		if statement.value is None:
			continue
		if not _is_skip_decorator(
			statement.value, pytest_names, pytest_mark_names, pytest_marker_names
		):
			continue
		targets = (
			statement.targets
			if isinstance(statement, ast.Assign)
			else [statement.target]
		)
		for target in targets:
			if isinstance(target, ast.Name) and target.id != "pytestmark":
				aliases[target.id] = statement.value
	return aliases


def _skip_decorator_details(
	decorator: ast.expr,
	aliases: dict[str, ast.expr],
	pytest_names: set[str],
	pytest_mark_names: set[str],
	pytest_marker_names: set[str],
) -> tuple[str, str] | None:
	"""装饰器为 skip/skipif（含模块级别名）时返回 (condition, reason)，否则 None。"""
	marker = decorator
	if isinstance(decorator, ast.Name) and decorator.id in aliases:
		marker = aliases[decorator.id]
	if not _is_skip_decorator(
		marker, pytest_names, pytest_mark_names, pytest_marker_names
	):
		return None
	condition = (
		ast.unparse(marker.args[0])
		if isinstance(marker, ast.Call) and marker.args
		else ast.unparse(marker)
	)
	reason = ""
	if isinstance(marker, ast.Call):
		for keyword in marker.keywords:
			if keyword.arg == "reason":
				reason = ast.unparse(keyword.value)
	return condition, reason


def _load_baseline() -> dict[str, dict[str, object]]:
	data = json.loads(BASELINE_PATH.read_text(encoding="utf-8"))
	categories = data["categories"]
	assert isinstance(categories, dict) and categories, "基线 categories 不能为空"
	for name, entry in categories.items():
		assert isinstance(entry.get("count"), int) and entry["count"] >= 0, (
			f"基线类别 {name} 缺少非负整数 count"
		)
		assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(entry.get("review-by", ""))), (
			f"基线类别 {name} 的 review-by 必须是 ISO 日期（YYYY-MM-DD）"
		)
		date.fromisoformat(str(entry["review-by"]))  # 校验日期合法
		assert str(entry.get("reason", "")).strip(), f"基线类别 {name} 缺少 reason"
	return categories


def test_no_ungoverned_test_skips() -> None:
	"""每处 skip/skipif 必须归入基线类别，且同类计数不得超过登记上限。"""
	categories = _load_baseline()
	counts: dict[str, int] = {name: 0 for name in categories}
	ungoverned: list[str] = []
	for rel_path, lineno, condition, reason in _scan_skips():
		category = _classify(condition, reason)
		if category is None:
			ungoverned.append(f"{rel_path}:{lineno} cond={condition[:60]} reason={reason[:60]}")
			continue
		if category not in counts:
			ungoverned.append(
				f"{rel_path}:{lineno} 类别 {category} 未在基线登记（cond={condition[:60]}）"
			)
			continue
		counts[category] += 1

	assert not ungoverned, (
		"发现未治理的测试跳过：新增 skip 必须先在 "
		"tests/skip-governance-baseline.json 登记类别评审，或在既有类别容量内新增。"
		"\n" + "\n".join(ungoverned)
	)
	overflow = {
		name: (counts[name], entry["count"])
		for name, entry in categories.items()
		if counts[name] > int(entry["count"])
	}
	assert not overflow, (
		f"以下类别的跳过数超过基线容量（只能收紧不能放宽；确需增加请在评审中说明）：{overflow}"
	)


def test_skip_baseline_entries_are_not_stale() -> None:
	"""基线条目不得过期、不得是零计数的死条目。"""
	today = date.today()
	categories = _load_baseline()
	counts: dict[str, int] = {name: 0 for name in categories}
	for _rel_path, _lineno, condition, reason in _scan_skips():
		category = _classify(condition, reason)
		if category in counts:
			counts[category] += 1

	stale = [
		name
		for name, entry in categories.items()
		if date.fromisoformat(str(entry["review-by"])) < today
	]
	assert not stale, (
		f"以下基线类别的复核期限已过期：{stale}。"
		"请人工复核该类跳过是否仍必要（续期 review-by 或删减条目），过期本身即失败。"
	)
	dead = [name for name, count in counts.items() if count == 0]
	assert not dead, (
		f"以下基线类别计数为零（条目已失去对应跳过，请从基线移除防漂移）：{dead}"
	)


def test_skip_scanner_handles_pytest_alias_and_importorskip() -> None:
	tree = ast.parse(
		"""
import pytest as pt

@pt.mark.skipif(True, reason="Windows only")
def test_alias():
	pt.importorskip("optional_package")
	pt.skip("Windows only")
	"""
	)
	pytest_names = _pytest_names(tree)
	pytest_mark_names = _pytest_mark_names(tree)
	pytest_marker_names = _pytest_marker_names(tree)
	rows = []
	for node in ast.walk(tree):
		if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
			for decorator in node.decorator_list:
				if _is_skip_decorator(
					decorator, pytest_names, pytest_mark_names, pytest_marker_names
				):
					rows.append("decorator")
		if isinstance(node, ast.Call) and _is_skip_call(
			node, pytest_names, _imported_skip_names(tree)
		):
			rows.append("call")

	assert rows == ["decorator", "call", "call"]


def test_skip_scanner_resolves_module_level_marker_alias() -> None:
	tree = ast.parse(
		"""
import os
import pytest
from pytest.mark import skipif as s

_requires_chromium = pytest.mark.skipif(
	os.environ.get("BOSS_E2E_CHROMIUM") != "1",
	reason="真实 Chromium E2E 需要 BOSS_E2E_CHROMIUM=1",
)
_always_skip = pytest.mark.skip(reason="条件性跳过")
_from_import_skip = s(False, reason="from-import 别名")
_annotated_skip: object = pytest.mark.skipif(True, reason="AnnAssign 别名")
_regular_decorator = mock.patch("module.attr")
_custom_mark = pytest.mark.slow

@_requires_chromium
def test_requires_chromium():
	pass

@_always_skip
def test_always_skip():
	pass

@_from_import_skip
def test_from_import_skip():
	pass

@_annotated_skip
def test_annotated_skip():
	pass

@_regular_decorator
@_custom_mark
def test_regular_decorator():
	pass
"""
	)
	pytest_names = _pytest_names(tree)
	pytest_mark_names = _pytest_mark_names(tree)
	pytest_marker_names = _pytest_marker_names(tree)
	aliases = _module_skip_aliases(
		tree, pytest_names, pytest_mark_names, pytest_marker_names
	)
	assert set(aliases) == {
		"_requires_chromium",
		"_always_skip",
		"_from_import_skip",
		"_annotated_skip",
	}
	rows: list[tuple[str, str, str]] = []
	for node in ast.walk(tree):
		if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
			for decorator in node.decorator_list:
				details = _skip_decorator_details(
					decorator,
					aliases,
					pytest_names,
					pytest_mark_names,
					pytest_marker_names,
				)
				if details is not None:
					rows.append((node.name, *details))

	assert rows == [
		(
			"test_requires_chromium",
			"os.environ.get('BOSS_E2E_CHROMIUM') != '1'",
			"'真实 Chromium E2E 需要 BOSS_E2E_CHROMIUM=1'",
		),
		("test_always_skip", "pytest.mark.skip(reason='条件性跳过')", "'条件性跳过'"),
		("test_from_import_skip", "False", "'from-import 别名'"),
		("test_annotated_skip", "True", "'AnnAssign 别名'"),
	]
	assert _classify(rows[0][1], rows[0][2]) == "environment-capability"
