"""按标签读取独立验收清单；不生成预期摘要，也不执行发布。"""

import argparse
import hashlib
from pathlib import Path
import re
import stat
import tomllib


def check(tag: str, receipts: Path, artifacts: Path | None) -> int:
	if not re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+(?:(?:a|b|rc)[0-9]+)?", tag):
		raise ValueError("invalid release tag")
	version = tag[1:]
	names = {f"boss_agent_cli-{version}-py3-none-any.whl", f"boss_agent_cli-{version}.tar.gz"}
	receipt_path = receipts / f"{tag}.toml"
	if not stat.S_ISREG(receipt_path.lstat().st_mode):
		raise ValueError("receipt is not a regular file")
	try:
		receipt = tomllib.loads(receipt_path.read_text(encoding="utf-8"))
	# 深嵌套 TOML 在 3.11–3.13 抛 RecursionError；按统一拒绝口径归一为 ValueError。
	except (ValueError, RecursionError) as exc:
		raise ValueError(f"invalid receipt TOML: {exc}") from exc
	epoch = receipt.get("source_date_epoch")
	expected = receipt.get("sha256")
	if type(epoch) is not int or not 315532800 <= epoch <= 4354819199:
		raise ValueError("invalid source_date_epoch")
	if not isinstance(expected, dict) or set(expected) != names or not all(
		isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value) for value in expected.values()
	):
		raise ValueError("missing or invalid independent SHA-256")
	if artifacts is not None:
		if not stat.S_ISDIR(artifacts.lstat().st_mode) or {p.name for p in artifacts.iterdir()} != names:
			raise ValueError("artifact set differs from receipt")
		for name in sorted(names):
			path = artifacts / name
			if not stat.S_ISREG(path.lstat().st_mode):
				raise ValueError(f"not a regular file: {name}")
			with path.open("rb") as stream:
				if hashlib.file_digest(stream, "sha256").hexdigest() != expected[name]:
					raise ValueError(f"SHA-256 mismatch: {name}")
	return epoch


def main() -> None:
	parser = argparse.ArgumentParser(description=__doc__)
	parser.add_argument("tag")
	mode = parser.add_mutually_exclusive_group(required=True)
	mode.add_argument("--epoch", action="store_true")
	mode.add_argument("--artifacts", type=Path)
	args = parser.parse_args()
	try:
		epoch = check(args.tag, Path(__file__).resolve().parents[1] / "release-receipts", args.artifacts)
	except (OSError, ValueError) as exc:
		parser.exit(1, f"Release receipt rejected: {exc}\n")
	if args.epoch:
		print(epoch)


if __name__ == "__main__":
	main()
