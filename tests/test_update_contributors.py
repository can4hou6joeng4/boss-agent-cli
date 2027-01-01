"""scripts/update_contributors.py：只在贡献者或布局变化时改写 CONTRIBUTORS.svg。"""

from __future__ import annotations

import importlib
import json
import sys
import urllib.request
from email.message import Message
from pathlib import Path
from xml.etree import ElementTree

import pytest

ROOT = Path(__file__).resolve().parents[1]
SVG_NS = "http://www.w3.org/2000/svg"
XLINK_NS = "http://www.w3.org/1999/xlink"


def _module(monkeypatch):
	monkeypatch.syspath_prepend(str(ROOT / "scripts"))
	monkeypatch.delitem(sys.modules, "update_contributors", raising=False)
	return importlib.import_module("update_contributors")


def _svg(avatar: str, name: str = "alice") -> str:
	data = f"data:image/png;base64,{avatar}"
	return f'<svg><image xlink:href="{data}" href="{data}" /><text>{name}</text></svg>\n'


def _user(login: str = "alice", html_url: str = "https://github.com/alice") -> dict:
	return {
		"login": login,
		"html_url": html_url,
		"url": f"https://api.github.com/users/{login}",
		"avatar_url": "https://avatars.githubusercontent.com/u/1?v=4",
	}


def _stub_fetch(module, monkeypatch, *, name: str, content_type: str, image: bytes = b"avatar"):
	def fake_fetch(url, raw=False):
		return (image, content_type) if raw else {"name": name}

	monkeypatch.setattr(module, "fetch", fake_fetch)


class _FakeResponse:
	def __init__(self, data: bytes, content_type: str | None = None):
		self._data = data
		self.headers = Message()
		if content_type is not None:
			self.headers["Content-Type"] = content_type

	def __enter__(self):
		return self

	def __exit__(self, exc_type, exc, traceback):
		return False

	def read(self):
		return self._data


def test_fetch_raw_missing_content_type_returns_empty_string(monkeypatch):
	module = _module(monkeypatch)
	monkeypatch.setattr(urllib.request, "urlopen", lambda *args, **kwargs: _FakeResponse(b"avatar-bytes"))

	data, content_type = module.fetch("https://avatars.githubusercontent.com/u/1?s=144", raw=True)

	assert data == b"avatar-bytes"
	assert content_type == ""


@pytest.mark.parametrize("error", [RecursionError, ValueError], ids=["deeply-nested", "invalid-json"])
def test_fetch_wraps_unparseable_json_response(monkeypatch, error):
	module = _module(monkeypatch)
	monkeypatch.setattr(urllib.request, "urlopen", lambda *args, **kwargs: _FakeResponse(b"not-json"))

	def raise_error(*args, **kwargs):
		raise error("parse failed")

	monkeypatch.setattr(module.json, "loads", raise_error)
	with pytest.raises(ValueError, match="invalid JSON response from https://api.github.com/users/alice"):
		module.fetch("https://api.github.com/users/alice")


def test_import_makes_no_network_calls(monkeypatch):
	def refuse(*args, **kwargs):
		raise AssertionError("导入脚本不应发网络请求")

	monkeypatch.setattr(urllib.request, "urlopen", refuse)
	module = _module(monkeypatch)
	assert callable(module.main)


def test_avatar_bytes_alone_keep_existing_file(tmp_path, monkeypatch):
	"""头像 CDN 给出另一种编码时不改写，避免每次合并都刷出新的贡献者 PR。"""
	module = _module(monkeypatch)
	out = tmp_path / "CONTRIBUTORS.svg"
	out.write_text(_svg("AAAA"), encoding="utf-8")

	assert module.write_if_changed(_svg("BBBB"), str(out)) is False
	assert "AAAA" in out.read_text(encoding="utf-8")


@pytest.mark.parametrize("change", ["name", "contributor"])
def test_layout_change_rewrites_file(tmp_path, monkeypatch, change):
	module = _module(monkeypatch)
	out = tmp_path / "CONTRIBUTORS.svg"
	out.write_text(_svg("AAAA"), encoding="utf-8")
	new_svg = _svg("BBBB", name="bob") if change == "name" else _svg("AAAA") + _svg("CCCC", name="carol")

	assert module.write_if_changed(new_svg, str(out)) is True
	assert out.read_text(encoding="utf-8") == new_svg


def test_missing_file_is_written(tmp_path, monkeypatch):
	module = _module(monkeypatch)
	out = tmp_path / "CONTRIBUTORS.svg"

	assert module.write_if_changed(_svg("AAAA"), str(out)) is True
	assert out.exists()


def test_checked_in_svg_layout_ignores_only_embedded_images(monkeypatch):
	module = _module(monkeypatch)
	svg = (ROOT / "CONTRIBUTORS.svg").read_text(encoding="utf-8")

	stripped = module.layout(svg)
	assert "base64," not in stripped
	assert stripped.count("<image ") == svg.count("<image ")
	assert stripped.count("clip-path=") == svg.count("clip-path=")


def test_render_escapes_contributor_fields_and_prevents_markup_injection(monkeypatch):
	module = _module(monkeypatch)
	login = 'alice"><script>alert(1)</script>&'
	name = "Alice \" & <Admin> '"
	html_url = 'https://github.com/alice" onmouseover="alert(1)'
	_stub_fetch(module, monkeypatch, name=name, content_type="image/png")

	svg, rows = module.render([_user(login=login, html_url=html_url)])
	root = ElementTree.fromstring(svg)

	assert rows == 1
	assert "<script" not in svg
	assert {element.tag.rsplit("}", 1)[-1] for element in root.iter()} == {
		"svg",
		"g",
		"defs",
		"clipPath",
		"circle",
		"a",
		"image",
		"text",
	}
	assert all(not attribute.lower().startswith("on") for element in root.iter() for attribute in element.attrib)

	clip = root.find(f".//{{{SVG_NS}}}clipPath")
	anchor = root.find(f".//{{{SVG_NS}}}a")
	image = root.find(f".//{{{SVG_NS}}}image")
	text = root.find(f".//{{{SVG_NS}}}text")
	assert clip is not None and anchor is not None and image is not None and text is not None
	assert clip.attrib["id"] == f"cp-{login}"
	assert anchor.attrib["href"] == html_url
	assert anchor.attrib[f"{{{XLINK_NS}}}href"] == html_url
	assert anchor.attrib["title"] == name
	assert image.attrib["clip-path"] == f"url(#cp-{login})"
	assert image.attrib["href"] == image.attrib[f"{{{XLINK_NS}}}href"]
	assert text.text == name


@pytest.mark.parametrize(
	("content_type", "expected"),
	[
		("image/png", "image/png"),
		("IMAGE/WEBP; charset=binary", "image/webp"),
		("image/jpeg; charset=utf-8", "image/jpeg"),
		(" image/gif ; foo=bar", "image/gif"),
	],
)
def test_render_allows_only_supported_avatar_mime_types(monkeypatch, content_type, expected):
	module = _module(monkeypatch)
	_stub_fetch(module, monkeypatch, name="alice", content_type=content_type, image=b"png-bytes")

	svg, _ = module.render([_user()])
	root = ElementTree.fromstring(svg)
	image = root.find(f".//{{{SVG_NS}}}image")

	assert image is not None
	assert image.attrib["href"] == f"data:{expected};base64,cG5nLWJ5dGVz"
	assert image.attrib[f"{{{XLINK_NS}}}href"] == image.attrib["href"]


@pytest.mark.parametrize(
	"content_type",
	["", "   ", "text/html", "image/svg+xml", "image/svg+xml; charset=utf-8", "application/octet-stream"],
)
def test_render_rejects_unsupported_avatar_mime_types(monkeypatch, content_type):
	module = _module(monkeypatch)
	_stub_fetch(module, monkeypatch, name="alice", content_type=content_type)

	with pytest.raises(ValueError, match="unsupported avatar Content-Type"):
		module.render([_user()])


def test_main_fails_closed_without_writing_svg_for_unsupported_avatar(monkeypatch):
	module = _module(monkeypatch)
	user = _user()

	def fake_fetch(url, raw=False):
		if raw:
			return b"<svg/>", "image/svg+xml"
		if "contributors" in url:
			return [{**user, "type": "User"}]
		return {"name": "alice"}

	monkeypatch.setattr(module, "fetch", fake_fetch)
	monkeypatch.setattr(
		module,
		"write_if_changed",
		lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("不应写入 SVG")),
	)

	with pytest.raises(ValueError, match="unsupported avatar Content-Type"):
		module.main()


def test_main_rejects_missing_avatar_content_type_without_rendering_or_writing_svg(monkeypatch):
	module = _module(monkeypatch)
	user = _user()
	responses = [
		_FakeResponse(json.dumps([{**user, "type": "User"}]).encode(), "application/json"),
		_FakeResponse(json.dumps({"name": "alice"}).encode(), "application/json"),
		_FakeResponse(b"<svg/>"),
	]
	requested_urls = []

	def fake_urlopen(req, timeout):
		requested_urls.append(req.full_url)
		return responses.pop(0)

	monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
	monkeypatch.setattr(
		module,
		"write_if_changed",
		lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("不应写入 SVG")),
	)

	with pytest.raises(ValueError, match="unsupported avatar Content-Type: ''"):
		module.main()

	assert requested_urls == [
		f"https://api.github.com/repos/{module.REPO}/contributors?per_page=100",
		user["url"],
		f"{user['avatar_url']}&s=144",
	]


def test_checked_in_svg_is_well_formed_xml():
	ElementTree.parse(ROOT / "CONTRIBUTORS.svg")
