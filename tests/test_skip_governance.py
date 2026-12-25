"""测试 skip 治理守卫：跳过必须有类别、有上限、有复核期限。

动机（参考 open-vetta 的 check-test-hygiene 思路）：pytest 的 skip/skipif 是
「让红灯消失」的最常见通道——无治理时，测试悄悄跳过不会有人发现，绿灯失去
含金量。本仓库 tests/ 现存 127 处跳过（装饰器 73 + 运行时 54），全部属于
平台/环境相关的合法跳过（Windows 行为差异、文件系统特性、root 权限语义、
外部工具缺失、运行环境能力），但没有登记治理。

治理模型（类别基线，而非逐处登记——逐处登记对 127 处存量侵入过大且极易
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
		re.compile(r"win32|windows|os\.name == ['\"]nt['\"]|\bnt\b"),
	),
	(
		"root-or-perm",
		re.compile(r"geteuid|root|chmod|chown|权限位|unreadable|不可读"),
	),
	(
		"fs-feature",
		re.compile(
			r"mkfifo|fifo|symlink|os\.link|hard ?link|硬链接|符号链接|"
			r"utf8|utf-8|posix 文件系统|file ?system|文件系统|immutable|darwin"
		),
	),
	(
		"external-tool",
		re.compile(r"shutil\.which|which\(|node|\bnpm\b|\bboss\b 入口"),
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
				if not _is_skip_decorator(marker):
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
					if not _is_skip_decorator(decorator):
						continue
					condition = (
						ast.unparse(decorator.args[0])
						if decorator.args
						else ast.unparse(decorator)
					)
					reason = ""
					for keyword in decorator.keywords:
						if keyword.arg == "reason":
							reason = ast.unparse(keyword.value)
					found.append(
						(
							path.relative_to(ROOT).as_posix(),
							decorator.lineno,
							condition,
							reason,
						)
					)
			if (
				isinstance(node, ast.Call)
				and isinstance(node.func, ast.Attribute)
				and node.func.attr == "skip"
				and isinstance(node.func.value, ast.Name)
				and node.func.value.id == "pytest"
			):
				reason = ast.unparse(node.args[0]) if node.args else ""
				found.append(
					(
						path.relative_to(ROOT).as_posix(),
						node.lineno,
						"",
						reason,
					)
				)
	return found


def _is_skip_decorator(decorator: ast.expr) -> bool:
	"""判断装饰器是否为 pytest.mark.skip / pytest.mark.skipif。"""
	node = decorator
	if isinstance(node, ast.Call):
		node = node.func
	if not (isinstance(node, ast.Attribute) and node.attr in {"skip", "skipif"}):
		return False
	value = node.value
	# pytest.mark.skip / pytest.mark.skipif
	if isinstance(value, ast.Attribute) and value.attr == "mark":
		return isinstance(value.value, ast.Name) and value.value.id == "pytest"
	# import 别名场景（本仓库当前没有，防御性支持 pytest.skipif 直用形态）
	return isinstance(value, ast.Name) and value.id == "pytest"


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
