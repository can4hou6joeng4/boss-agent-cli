#!/usr/bin/env python3
"""生成 `cache/boss_agent.db` 表结构快照（本地状态 schema 漂移守卫）。

在临时目录里用 `CacheStore` 走一遍「全新库初始化」路径（建表 + 幂等迁移），
导出 `sqlite_master` 的全部对象 DDL 与关键 PRAGMA，写成键排序、无时间戳、
无本机路径的稳定 JSON。快照落盘到 `docs/maintainer/state-schema.snapshot.json`。

表结构变了而快照没更新，`tests/test_state_schema_snapshot.py` 会失败，逼开发者
在同一 PR 里重新生成本快照并按 `docs/maintainer/upgrade-guide.md` 补升级说明。

```bash
uv run python scripts/generate_state_schema_snapshot.py            # 写入快照文件
uv run python scripts/generate_state_schema_snapshot.py --stdout   # 只打印不落盘
```
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
	sys.path.insert(0, str(SRC))

SNAPSHOT_PATH = ROOT / "docs" / "maintainer" / "state-schema.snapshot.json"

# 快照说明的固定元信息：不含时间戳、主机名与绝对路径，保证同一代码下逐字节稳定。
SNAPSHOT_META: dict[str, str] = {
	"database": "cache/boss_agent.db",
	"source": "src/boss_agent_cli/cache/store.py (CacheStore._init_tables)",
	"note": "由 scripts/generate_state_schema_snapshot.py 生成；表结构变更后须同 PR 重新生成。",
}

# 结构相关 PRAGMA：只收录确定性取值，journal_mode 随建库时 umask 波动不收录。
PRAGMA_NAMES: tuple[str, ...] = (
	"foreign_keys",
	"integrity_check",
	"legacy_alter_table",
	"recursive_triggers",
	"user_version",
)


def build_snapshot(db_path: Path) -> dict[str, Any]:
	"""在给定路径建库并导出结构快照。

	只依赖 `CacheStore` 的建库建表路径，不写入任何业务数据；导出内容限定为
	`sqlite_master` 的 DDL 与固定 PRAGMA，不含用户数据、行内容或路径信息。
	"""
	from boss_agent_cli.cache.store import CacheStore

	store = CacheStore(db_path)
	try:
		conn = store._conn
		objects = [
			{"name": row[0], "sql": row[1], "type": row[2]}
			for row in conn.execute(
				"SELECT name, sql, type FROM sqlite_master WHERE sql IS NOT NULL ORDER BY type, name"
			).fetchall()
		]
		pragma_values: dict[str, Any] = {}
		for name in PRAGMA_NAMES:
			rows = conn.execute(f"PRAGMA {name}").fetchall()
			values = [row[0] for row in rows]
			pragma_values[name] = values[0] if len(values) == 1 else values
		return {
			"meta": dict(SNAPSHOT_META),
			"objects": objects,
			"pragma": pragma_values,
			"sqlite_master_rows": len(objects),
		}
	finally:
		conn.close()


def render(snapshot: dict[str, Any]) -> str:
	"""渲染为排序稳定、末尾带换行的 JSON 文本（与测试比对口径一致）。"""
	return json.dumps(snapshot, ensure_ascii=False, indent="\t", sort_keys=True) + "\n"


def main(argv: list[str] | None = None) -> int:
	parser = argparse.ArgumentParser(description="生成 cache/boss_agent.db 表结构快照")
	parser.add_argument("--stdout", action="store_true", help="只打印快照，不写文件")
	args = parser.parse_args(argv)
	with tempfile.TemporaryDirectory(prefix="boss-schema-snapshot-") as tmp:
		snapshot = build_snapshot(Path(tmp) / "boss_agent.db")
	text = render(snapshot)
	if args.stdout:
		sys.stdout.write(text)
		return 0
	SNAPSHOT_PATH.parent.mkdir(parents=True, exist_ok=True)
	SNAPSHOT_PATH.write_text(text, encoding="utf-8", newline="\n")
	print(f"已写入 {SNAPSHOT_PATH.relative_to(ROOT)}（{len(snapshot['objects'])} 个 schema 对象）")
	return 0


if __name__ == "__main__":
	raise SystemExit(main())
