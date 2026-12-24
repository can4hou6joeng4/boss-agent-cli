"""`cache/boss_agent.db` 表结构快照漂移守卫。

本地状态 schema 的破坏性变更是成本最高的错误面之一：用户库里的旧结构一旦与
代码期望不符，轻则断点丢失，重则被误判成库损坏。`upgrade-guide.md` 已要求
「本地状态破坏性变更同 PR 写升级说明」，本测试再补一道机器校验：在临时目录
按当前代码建库导出结构，与仓库内 `docs/maintainer/state-schema.snapshot.json`
逐键比对——表结构变了而快照没更新即失败，逼开发者同 PR 重新生成快照并补
升级说明。

借鉴 deepseek-harness persistence-changes 的简化版，完全离线、确定性：
不触网、不依赖运行顺序与时钟，快照内容不含本机路径与主机名。
"""

from __future__ import annotations

import importlib.util
import json
import sys
import tempfile
from pathlib import Path
from types import ModuleType
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
SNAPSHOT_PATH = ROOT / "docs" / "maintainer" / "state-schema.snapshot.json"


def _load_generator() -> ModuleType:
	spec = importlib.util.spec_from_file_location(
		"generate_state_schema_snapshot",
		ROOT / "scripts" / "generate_state_schema_snapshot.py",
	)
	assert spec is not None
	assert spec.loader is not None
	module = importlib.util.module_from_spec(spec)
	sys.modules["generate_state_schema_snapshot"] = module
	spec.loader.exec_module(module)
	return module


def _build_current_snapshot() -> dict[str, Any]:
	generator = _load_generator()
	with tempfile.TemporaryDirectory(prefix="boss-schema-test-") as tmp:
		return generator.build_snapshot(Path(tmp) / "boss_agent.db")


def _index_objects(snapshot: dict[str, Any]) -> dict[tuple[str, str], str]:
	return {(obj["type"], obj["name"]): obj["sql"] for obj in snapshot["objects"]}


def _describe_drift(current: dict[str, Any], recorded: dict[str, Any]) -> list[str]:
	problems: list[str] = []
	current_objects = _index_objects(current)
	recorded_objects = _index_objects(recorded)
	for key in sorted(set(recorded_objects) - set(current_objects)):
		problems.append(f"缺少 {key[0]} {key[1]}：快照里有、当前代码建不出来")
	for key in sorted(set(current_objects) - set(recorded_objects)):
		problems.append(f"新增 {key[0]} {key[1]}：当前代码建出来了、快照里没有")
	for key in sorted(set(current_objects) & set(recorded_objects)):
		if current_objects[key] != recorded_objects[key]:
			problems.append(
				f"DDL 变化 {key[0]} {key[1]}：\n  当前: {current_objects[key]!r}\n  快照: {recorded_objects[key]!r}"
			)
	if current.get("pragma") != recorded.get("pragma"):
		problems.append(f"PRAGMA 变化：当前 {current.get('pragma')!r}，快照 {recorded.get('pragma')!r}")
	if current.get("meta") != recorded.get("meta"):
		problems.append(f"meta 变化：当前 {current.get('meta')!r}，快照 {recorded.get('meta')!r}")
	return problems


_REGEN_HINT = (
	"如属有意的本地状态变更，请同 PR 重新生成快照"
	"（uv run python scripts/generate_state_schema_snapshot.py）"
	"并按 docs/maintainer/upgrade-guide.md 写升级说明。"
)


def test_repo_snapshot_matches_current_schema() -> None:
	"""当前代码建出的 schema 必须与仓库内快照一致，否则同 PR 更新快照与升级说明。"""
	assert SNAPSHOT_PATH.is_file(), f"缺少快照文件 {SNAPSHOT_PATH}，先运行生成器"
	recorded = json.loads(SNAPSHOT_PATH.read_text(encoding="utf-8"))
	current = _build_current_snapshot()
	problems = _describe_drift(current, recorded)
	assert not problems, "cache/boss_agent.db 表结构快照已漂移：\n" + "\n".join(problems) + "\n" + _REGEN_HINT


def test_rendered_snapshot_is_byte_stable() -> None:
	"""快照文本必须逐字节稳定：键排序、无时间戳、无本机路径，同一代码重复导出结果相同。"""
	generator = _load_generator()
	with tempfile.TemporaryDirectory(prefix="boss-schema-stability-") as tmp:
		first = generator.build_snapshot(Path(tmp) / "boss_agent.db")
		second = generator.build_snapshot(Path(tmp) / "boss_agent.db")
	text = generator.render(first)
	assert text == generator.render(second), "同一代码两次导出的快照不一致，生成器不确定"
	assert text == SNAPSHOT_PATH.read_text(encoding="utf-8"), "仓库快照与生成器输出不逐字节一致，请重新运行生成器"


def test_snapshot_contains_no_machine_specific_paths() -> None:
	"""快照内容不得夹带绝对路径、家目录或用户数据，保证跨机器可比对。"""
	generator = _load_generator()
	with tempfile.TemporaryDirectory(prefix="boss-schema-portable-") as tmp:
		snapshot = generator.build_snapshot(Path(tmp) / "boss_agent.db")
	text = generator.render(snapshot)
	lower = text.lower()
	for marker in (str(ROOT).lower(), "/users/", "/home/", str(Path.home()).lower(), "users\\"):
		assert marker not in lower, f"快照内容含机器相关路径标记: {marker!r}"
