from __future__ import annotations

import re
import sys
from pathlib import Path
from xml.etree import ElementTree


_ALLOWED_ROOT = "{http://www.w3.org/2000/svg}svg"
_ALLOWED_ELEMENTS = {
	"svg",
	"defs",
	"style",
	"filter",
	"feTurbulence",
	"feDisplacementMap",
	"linearGradient",
	"stop",
	"rect",
	"text",
	"line",
	"path",
	"circle",
	"a",
}
_ALLOWED_ATTRIBUTES = {
	"viewBox",
	"width",
	"height",
	"id",
	"x",
	"y",
	"filterUnits",
	"baseFrequency",
	"result",
	"type",
	"in",
	"in2",
	"scale",
	"xChannelSelector",
	"yChannelSelector",
	"x1",
	"y1",
	"x2",
	"y2",
	"offset",
	"stop-color",
	"stop-opacity",
	"fill",
	"font-size",
	"font-family",
	"font-weight",
	"text-anchor",
	"fill-opacity",
	"stroke",
	"stroke-width",
	"rx",
	"ry",
	"filter",
	"transform",
	"d",
	"stroke-linecap",
	"stroke-linejoin",
	"cx",
	"cy",
	"r",
	"href",
	"target",
	"rel",
}
_EXTERNAL_REFERENCE = re.compile(r"(?:https?:|//|javascript:|file:|data:text/html)", re.IGNORECASE)
_FONT_DATA_URL = re.compile(r"data:font/woff2;charset=utf-8;base64,[A-Za-z0-9+/=]+")
_FONT_CSS_REFERENCE = re.compile(r"url\((data:font/woff2;charset=utf-8;base64,[A-Za-z0-9+/=]+)\)")
_EXPECTED_FILES = {"star-history.svg", "star-history-dark.svg"}


def validate_svg(path: Path) -> None:
	if path.name not in _EXPECTED_FILES:
		raise ValueError(f"unexpected SVG path: {path.name}")
	if not path.is_file() or path.is_symlink():
		raise ValueError(f"SVG must be a regular file: {path}")
	if path.stat().st_size > 2_000_000:
		raise ValueError(f"SVG exceeds 2 MB: {path.name}")

	root = ElementTree.parse(path).getroot()
	if root.tag != _ALLOWED_ROOT:
		raise ValueError(f"unexpected SVG root: {root.tag}")
	for element in root.iter():
		local_name = element.tag.rsplit("}", 1)[-1].lower()
		if local_name not in {name.lower() for name in _ALLOWED_ELEMENTS}:
			raise ValueError(f"unexpected SVG element: {local_name}")
		for name, value in element.attrib.items():
			local_attribute = name.rsplit("}", 1)[-1].lower()
			if local_attribute not in {attribute.lower() for attribute in _ALLOWED_ATTRIBUTES}:
				raise ValueError(f"unexpected SVG attribute: {local_attribute}")
			if local_attribute.startswith("on"):
				raise ValueError(f"event attribute is forbidden: {local_attribute}")
			if "url(" in value.lower() and not re.fullmatch(r"url\(#[A-Za-z0-9_-]+\)", value):
				raise ValueError(f"unexpected SVG URL reference: {value[:80]}")
			if local_attribute in {"href", "src"}:
				if value.startswith("data:font/woff2;"):
					if not _FONT_DATA_URL.fullmatch(value):
						raise ValueError("invalid embedded font data URL")
				elif value != "https://github.com/carsteneu/mystarhistory":
					raise ValueError(f"unexpected SVG reference: {value[:80]}")
		style_text = element.text or ""
		if local_name == "style":
			style_without_font = _FONT_CSS_REFERENCE.sub("", style_text)
			if (
				"@import" in style_without_font.lower()
				 or "url(" in style_without_font.lower()
				 or _EXTERNAL_REFERENCE.search(style_without_font)
			):
				raise ValueError("unexpected external reference in SVG style")


def main(argv: list[str] | None = None) -> int:
	paths = [Path(value) for value in (sys.argv[1:] if argv is None else argv)]
	if {path.name for path in paths} != _EXPECTED_FILES or len(paths) != len(_EXPECTED_FILES):
		print("expected exactly star-history.svg and star-history-dark.svg", file=sys.stderr)
		return 2
	try:
		for path in paths:
			validate_svg(path)
	except (OSError, ElementTree.ParseError, ValueError) as error:
		print(f"invalid Star History SVG: {error}", file=sys.stderr)
		return 1
	return 0


if __name__ == "__main__":
	raise SystemExit(main())
