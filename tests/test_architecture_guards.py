"""Architecture guard tests that enforce the layering rules from CLAUDE.md.

这些测试用静态 import 分析（``ast``）在 CI 里守护「架构」章节的分层约定，而不是
靠评审人眼。规则来源（``CLAUDE.md`` 的「架构」要点）：

- ``commands/`` 只放两类模块：定义 Click 命令的模块，和 ``_`` 前缀的 CLI 支撑模块
  （``_platform`` / ``_recruiter_platform`` / ``_login_errors`` / ``_doctor_checks`` /
  ``_contact_lookup`` 等）。不依赖 click / display 的可复用逻辑放 ``services/``。
- wizard 可以依赖 ``_`` 支撑模块和 ``services/``，但不得 import 命令模块。
- 命令层不直接构造 ``BossClient`` / ``BossRecruiterClient``，统一走
  ``_platform.get_platform_instance`` / ``_recruiter_platform``（实际构造在
  ``platforms/factory.py``）。

存量违规用显式豁免清单冻结（见各规则旁的 ``_*_EXEMPTIONS`` 常量），禁止新增：新增
违规必须走重构，而不是往清单里加条目。当前三条规则对**违规**（命令模块依赖、
表现层反向依赖、命令层直连客户端）均为零存量，豁免清单为空。
"""

from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src" / "boss_agent_cli"

#: 命令层禁止直接 import / 构造的客户端类（必须经 ``_platform`` / ``_recruiter_platform``）。
_FORBIDDEN_CLIENTS = frozenset({"BossClient", "BossRecruiterClient"})

#: R1 存量豁免（冻结，禁止新增）：wizard 对 ``commands/`` 下**命令模块**（非 ``_``
#: 前缀）的依赖豁免。``_`` 前缀支撑模块按 CLAUDE.md 属合法依赖，不走此清单（直接放行）。
#: 当前现状：wizard 未依赖任何命令模块，清单为空；此常量是「禁止新增命令模块依赖」的
#: 冻结点——若未来确需保留某处，在此登记 ``相对路径|被 import 的模块`` 与原因，而非放宽规则。
_R1_WIZARD_COMMAND_EXEMPTIONS: dict[str, str] = {}


def _iter_python_files(package: str) -> list[Path]:
	"""列出 ``src/boss_agent_cli/<package>`` 下所有 ``.py`` 文件（含子包）。"""
	base = SRC / package
	if not base.is_dir():
		return []
	return sorted(base.rglob("*.py"))


def _relative(path: Path) -> str:
	return path.relative_to(SRC).as_posix()


def _imported_dotted_modules(tree: ast.AST) -> list[tuple[int, str]]:
	"""收集 ``import x`` / ``from x import y`` 的完整点分模块名与行号。

	本仓库不使用相对 import（``level == 0``），所以 ``node.module`` 始终是
	``boss_agent_cli.*`` 这样的绝对模块名；``import x.y`` 也会把 ``x.y`` 记为被引用模块。
	返回 ``(lineno, dotted)``。
	"""
	found: list[tuple[int, str]] = []
	for node in ast.walk(tree):
		if isinstance(node, ast.Import):
			for alias in node.names:
				found.append((node.lineno, alias.name))
		elif isinstance(node, ast.ImportFrom):
			if node.level:  # 相对 import：本仓库不存在，保守跳过
				continue
			if node.module:
				found.append((node.lineno, node.module))
	return found


def _wizard_imports_command_modules() -> list[str]:
	"""wizard/ 不得 import ``commands/`` 下的命令模块（``_`` 前缀支撑模块除外）。"""
	violations: list[str] = []
	for path in _iter_python_files("wizard"):
		tree = ast.parse(path.read_text(encoding="utf-8"))
		rel = _relative(path)
		for lineno, dotted in _imported_dotted_modules(tree):
			parts = dotted.split(".")
			# 只关心 boss_agent_cli.commands.* 及其子包（如 commands/recruiter/*）
			if len(parts) < 3 or parts[0] != "boss_agent_cli" or parts[1] != "commands":
				continue
			# 叶子模块名以 _ 开头 => _ 前缀 CLI 支撑模块，CLAUDE.md 允许 wizard 依赖
			if parts[-1].startswith("_"):
				continue
			key = f"{rel}|{dotted}"
			if key in _R1_WIZARD_COMMAND_EXEMPTIONS:
				continue  # 存量豁免，冻结
			violations.append(
				f"{rel}:{lineno} 不得 import 命令模块 {dotted}"
				"（_ 前缀支撑模块除外；wizard 只能依赖 _ 支撑模块与 services/）"
			)
	return violations


def test_wizard_does_not_import_command_modules() -> None:
	"""wizard 只能依赖 ``_`` 前缀 CLI 支撑模块和 ``services/``，不得 import 命令模块。

	命令模块（``commands/`` 下非 ``_`` 前缀，如 ``login`` / ``agent`` / ``wizard``）是 Click
	命令定义层，反向依赖会把可恢复 workflow runner 与 CLI 入口耦合死。``_`` 前缀支撑模块
	（如 ``_login_errors``）是 CLAUDE.md 明确允许的合法桥接，不在此列。豁免清单
	``_R1_WIZARD_COMMAND_EXEMPTIONS`` 当前为空（零存量）。
	"""
	violations = _wizard_imports_command_modules()
	assert violations == [], "wizard 层 import 了命令模块：\n" + "\n".join(violations)


def _services_imports_forbidden() -> list[str]:
	"""services/ 不得 import click / boss_agent_cli.display / boss_agent_cli.commands。"""
	violations: list[str] = []
	for path in _iter_python_files("services"):
		tree = ast.parse(path.read_text(encoding="utf-8"))
		rel = _relative(path)
		for lineno, dotted in _imported_dotted_modules(tree):
			parts = dotted.split(".")
			if parts[0] == "click":
				violations.append(f"{rel}:{lineno} services 不得依赖 click（{dotted}）")
				continue
			if parts[0] != "boss_agent_cli":
				continue
			# boss_agent_cli.display / boss_agent_cli.commands / boss_agent_cli.commands.*
			if len(parts) >= 2 and parts[1] in {"display", "commands"}:
				violations.append(f"{rel}:{lineno} services 不得依赖 {dotted}")
	return violations


def test_services_do_not_import_click_display_or_commands() -> None:
	"""``services/`` 放命令层与 wizard 共用的纯业务逻辑，不得依赖 click / display / commands。

	CLAUDE.md：「不依赖 click / display 的可复用逻辑放 ``services/``」。services 依赖
	``api`` / ``cache`` / ``auth`` 等是允许的，唯独不能反向依赖表现层（click / display）
	或命令层（commands），否则共用逻辑就被绑死在 CLI 上。
	"""
	violations = _services_imports_forbidden()
	assert violations == [], "services 层依赖了 click/display/commands：\n" + "\n".join(violations)


def _commands_construct_clients() -> list[str]:
	"""commands/ 下非 ``_`` 前缀模块不得直接 import / 构造 BossClient / BossRecruiterClient。"""
	violations: list[str] = []
	for path in _iter_python_files("commands"):
		if path.name.startswith("_") or path.name == "__init__.py":
			continue  # _ 支撑模块与包初始化不受此约束
		tree = ast.parse(path.read_text(encoding="utf-8"))
		rel = _relative(path)
		for node in ast.walk(tree):
			if isinstance(node, ast.ImportFrom):
				for alias in node.names:
					if alias.name in _FORBIDDEN_CLIENTS:
						violations.append(
							f"{rel}:{node.lineno} 直接 import {alias.name}"
							"（命令层须经 _platform/_recruiter_platform，不得直接引用客户端类）"
						)
			elif isinstance(node, ast.Call):
				func = node.func
				name = func.id if isinstance(func, ast.Name) else None
				if name in _FORBIDDEN_CLIENTS:
					violations.append(
						f"{rel}:{node.lineno} 直接构造 {name}"
						"（命令层须经 _platform.get_platform_instance/_recruiter_platform，"
						"实际构造在 platforms/factory.py）"
					)
	return violations


def test_commands_do_not_construct_platform_clients() -> None:
	"""命令层不直接 new ``BossClient`` / ``BossRecruiterClient``，统一走 ``_platform`` / ``_recruiter_platform``。

	CLAUDE.md：「命令层不直接 new BossClient，统一走 ``_platform.get_platform_instance``
	/ ``_recruiter_platform``（只从 ctx 取参数，实际构造在 ``platforms/factory.py``）」。
	``_`` 前缀支撑模块本身不受此约束（它们正是这层封装的入口）。
	"""
	violations = _commands_construct_clients()
	assert violations == [], "命令层直接构造了平台客户端：\n" + "\n".join(violations)
