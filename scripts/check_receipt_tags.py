"""校验新增/变更的发布回执 tag 与 pyproject 版本一致，防止演练门禁空转。

`.github/workflows/rehearse-receipt.yml` 由 `release-receipts/*.toml` 或 `*.constraints` 变更触发，
但重建用的是 pyproject 版本推导的 tag。若新增回执却没有 bump 版本（或 bump 与
回执拆成两个 PR），演练会重建旧版本，新增回执从未被校验却给出绿灯。这里把推导
逻辑收敛成可测的纯函数：从「变更的回执或约束文件名」推导 tag，并要求它等于
「由 pyproject 推导的 tag」。
"""

from __future__ import annotations

import argparse
from pathlib import Path
import re
import sys
import tomllib


def tag_from_version(version: str) -> str:
	"""把 pyproject 版本号转成发布 tag（`4.3.0` -> `v4.3.0`）。"""
	if not re.fullmatch(r"\d+\.\d+\.\d+(?:(?:a|b|rc)\d+)?", version):
		raise ValueError(f"invalid project version: {version!r}")
	return f"v{version}"


def changed_receipt_tags(changed_paths: list[str]) -> list[str]:
	"""从变更回执 TOML 或构建约束路径里取出 tag 集合（已排序）。

	只看 `release-receipts/` 下一层的 `.toml` 和 `.constraints`；其它路径忽略。
	"""
	tags: set[str] = set()
	pattern = re.compile(r"^release-receipts/([^/]+)\.(?:toml|constraints)$")
	for raw in changed_paths:
		path = raw.strip()
		if not path:
			continue
		match = pattern.search(path)
		if match:
			tags.add(match.group(1))
	return sorted(tags)


def expected_tag_from_pyproject(pyproject: Path) -> str:
	"""从 pyproject.toml 的 `[project].version` 推导发布 tag。"""
	try:
		data = tomllib.loads(pyproject.read_text(encoding="utf-8"))
	# 深嵌套 TOML 在 3.11–3.13 抛 RecursionError；与语法错误同样归为 ValueError。
	except (ValueError, RecursionError) as exc:
		raise ValueError(f"invalid pyproject TOML: {exc}") from exc
	return tag_from_version(data["project"]["version"])


def assert_tag_matches_receipts(changed_paths: list[str], expected_tag: str) -> str:
	"""要求「变更的回执 tag 集合」恰好等于「pyproject 推导的 tag」，返回该 tag。

	失败时抛 `SystemExit`，并用清晰的中文错误指明修法，避免 CI 只给一句 traceback。
	"""
	tags = changed_receipt_tags(changed_paths)
	if not tags:
		raise SystemExit(
			"rehearse-receipt: 未在本次变更中发现 release-receipts/*.toml 或 *.constraints；"
			"请确认 paths 触发条件与 git diff 一致。"
		)
	if len(tags) > 1:
		raise SystemExit(
			f"rehearse-receipt: 一次 PR 只能校验一个发布回执，实际变更了 {tags}。"
		)
	(tag,) = tags
	if tag != expected_tag:
		raise SystemExit(
			f"rehearse-receipt: 回执 tag（{tag}）与 pyproject 版本推导的 tag"
			f"（{expected_tag}）不一致：新增/变更回执时必须同步 bump pyproject 版本，"
			"或二者放在同一个 PR 里。否则演练会重建旧版本，新增回执从未被校验。"
		)
	return tag


def _read_changed_paths_from_file(listing: Path) -> list[str]:
	return [line for line in listing.read_text(encoding="utf-8").splitlines() if line.strip()]


def main(argv: list[str] | None = None) -> None:
	parser = argparse.ArgumentParser(description=__doc__)
	parser.add_argument("--changed-files", type=Path, required=True, help="每行一个变更文件路径")
	parser.add_argument("--pyproject", type=Path, default=Path("pyproject.toml"))
	parser.add_argument("--print-only", action="store_true", help="成功后打印校验通过的 tag")
	args = parser.parse_args(argv)

	expected = expected_tag_from_pyproject(args.pyproject)
	tag = assert_tag_matches_receipts(_read_changed_paths_from_file(args.changed_files), expected)
	if args.print_only:
		sys.stdout.write(f"{tag}\n")


if __name__ == "__main__":
	main()
