from __future__ import annotations

import argparse
import runpy
import sys
from datetime import datetime
from pathlib import Path


def _arguments(argv: list[str] | None = None) -> argparse.Namespace:
	parser = argparse.ArgumentParser()
	parser.add_argument("--script", type=Path, required=True)
	parser.add_argument("--dates", type=Path, required=True)
	parser.add_argument("--repo", required=True)
	parser.add_argument("--output", type=Path, required=True)
	parser.add_argument("--dark", action="store_true")
	return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
	args = _arguments(argv)
	if not args.script.is_file() or args.script.is_symlink():
		print("pinned Star History script must be a regular file", file=sys.stderr)
		return 2
	try:
		dates = sorted(line.strip() for line in args.dates.read_text(encoding="utf-8").splitlines() if line.strip())
	except OSError as error:
		print(f"could not read stargazer dates: {error}", file=sys.stderr)
		return 1
	if not dates:
		print("stargazer date list is empty", file=sys.stderr)
		return 1
	for date in dates:
		try:
			parsed_date = datetime.fromisoformat(date.replace("Z", "+00:00"))
		except ValueError:
			print("stargazer date list contains an invalid timestamp", file=sys.stderr)
			return 1
		if parsed_date.tzinfo is None:
			print("stargazer timestamp is missing a timezone", file=sys.stderr)
			return 1

	try:
		namespace = runpy.run_path(str(args.script), run_name="mystarhistory_without_credentials")
	except (OSError, SyntaxError) as error:
		print(f"could not load pinned Star History generator: {error}", file=sys.stderr)
		return 1
	generate = namespace.get("generate_svg")
	normalize_color = namespace.get("normalize_color")
	if not callable(generate) or not callable(normalize_color):
		print("pinned Star History generator has an unsupported interface", file=sys.stderr)
		return 1
	try:
		generate(
			args.repo,
			dates,
			str(args.output),
			normalize_color("#dd4528"),
			"Star History",
			dark=args.dark,
		)
	except (OSError, ValueError, TypeError) as error:
		print(f"could not generate Star History SVG: {error}", file=sys.stderr)
		return 1
	return 0


if __name__ == "__main__":
	raise SystemExit(main())
