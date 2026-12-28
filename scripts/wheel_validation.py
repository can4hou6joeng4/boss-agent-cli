"""PEP 427 wheel filename, WHEEL and RECORD validation helpers."""

from __future__ import annotations

import base64
import binascii
import csv
import hashlib
import io
import itertools
from email.parser import BytesParser
from pathlib import PurePosixPath
import re
import zipfile


MAX_CONTROL_FILE_SIZE = 1024 * 1024
MAX_MEMBER_SIZE = 128 * 1024 * 1024
MAX_TOTAL_SIZE = 512 * 1024 * 1024
MAX_MEMBER_COUNT = 10_000
MAX_COMPRESSION_RATIO = 1_000
_TAG_PART = re.compile(r"^[A-Za-z0-9_]+$")
_BUILD_TAG = re.compile(r"^[0-9][A-Za-z0-9]*$")
_SIZE = re.compile(r"^(?:0|[1-9][0-9]*)$")
_DIGEST = re.compile(r"^[A-Za-z0-9_-]+$")
_DIST_INFO = re.compile(r"^(?P<distribution>[^/]+)-(?P<version>[^/]+)\.dist-info$")
_HASHES = {"sha256": hashlib.sha256, "sha384": hashlib.sha384, "sha512": hashlib.sha512}


class WheelValidationError(ValueError):
	"""Raised when a wheel violates its archive metadata contract."""


def _failure(message: str) -> WheelValidationError:
	return WheelValidationError(message)


def _parse_filename(filename: str, version: str) -> tuple[str, str]:
	if not filename.endswith(".whl"):
		raise _failure(f"wheel 文件名格式无效：{filename}")
	parts = filename.removesuffix(".whl").split("-")
	if len(parts) not in {5, 6} or any(not part for part in parts):
		raise _failure(f"wheel 文件名格式无效：{filename}")
	distribution, found_version = parts[:2]
	if distribution != "boss_agent_cli" or found_version != version:
		raise _failure(f"wheel 文件名与项目版本 {version} 不一致")
	if len(parts) == 6 and not _BUILD_TAG.fullmatch(parts[2]):
		raise _failure(f"wheel build tag 无效：{parts[2]}")
	tags = parts[-3:]
	if any(any(not item or not _TAG_PART.fullmatch(item) for item in tag.split(".")) for tag in tags):
		raise _failure(f"wheel 文件名 tag 无效：{filename}")
	return f"{distribution}-{version}.dist-info", "-".join(tags)


def _expand_tag(value: str) -> set[tuple[str, str, str]]:
	parts = value.split("-")
	if len(parts) != 3 or any(not part for part in parts):
		raise _failure(f"WHEEL Tag 格式无效：{value}")
	fields = [field.split(".") for field in parts]
	if any(any(not item or not _TAG_PART.fullmatch(item) for item in field) for field in fields):
		raise _failure(f"WHEEL Tag 格式无效：{value}")
	if any(len(field) != len(set(field)) for field in fields):
		raise _failure(f"WHEEL Tag 重复：{value}")
	return {tuple(combo) for combo in itertools.product(*fields)}


def _canonical_record_path(value: str) -> str:
	path = PurePosixPath(value)
	if (
		not value
		or value != path.as_posix()
		or path.is_absolute()
		or any(part in {"", ".", ".."} for part in path.parts)
		or "\\" in value
	):
		raise _failure(f"RECORD 路径不规范：{value}")
	return value


def _decode_digest(value: str, algorithm: str) -> bytes:
	if algorithm not in _HASHES or not _DIGEST.fullmatch(value) or "=" in value:
		raise _failure(f"RECORD 哈希算法或编码无效：{algorithm}")
	try:
		raw = base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))
	except (ValueError, binascii.Error) as exc:
		raise _failure(f"RECORD 哈希编码无效：{algorithm}") from exc
	if base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=") != value:
		raise _failure(f"RECORD 哈希编码无效：{algorithm}")
	return raw


def _read_control(archive: zipfile.ZipFile, info: zipfile.ZipInfo) -> bytes:
	if info.file_size > MAX_CONTROL_FILE_SIZE:
		raise _failure(f"wheel 控制文件异常大：{info.filename}")
	try:
		return archive.read(info)
	except (OSError, RuntimeError, EOFError, zipfile.BadZipFile) as exc:
		raise _failure(f"wheel 控制文件读取失败：{info.filename}") from exc


def _validate_wheel_control_files(
	archive: zipfile.ZipFile,
	filename: str,
	version: str,
	*,
	allow_data: bool,
) -> None:
	dist_info, filename_tag = _parse_filename(filename, version)
	members = archive.infolist()
	if len(members) > MAX_MEMBER_COUNT:
		raise _failure("wheel 成员数量异常")
	seen: set[str] = set()
	files: dict[str, zipfile.ZipInfo] = {}
	total_size = 0
	for info in members:
		name = info.filename
		path = PurePosixPath(name)
		normalized_name = name[:-1] if info.is_dir() and name.endswith("/") else name
		if normalized_name in seen:
			raise _failure(f"wheel 含重复成员：{name}")
		seen.add(normalized_name)
		if info.is_dir():
			if not name.endswith("/") or name != path.as_posix() + "/":
				raise _failure(f"wheel 目录路径不规范：{name}")
			continue
		if name.endswith("/"):
			raise _failure(f"wheel 文件路径不规范：{name}")
		if (
			not name
			or name != path.as_posix()
			or path.is_absolute()
			or "\\" in name
			or any(part in {"", ".", ".."} for part in path.parts)
		):
			raise _failure(f"wheel 含不安全成员路径：{name}")
		top = path.parts[0]
		allowed = {"boss_agent_cli", dist_info}
		if allow_data:
			allowed.add(f"boss_agent_cli-{version}.data")
		if top not in allowed:
			raise _failure(f"wheel 顶层成员布局无效：{name}")
		member_type = info.external_attr >> 16 & 0o170000
		if member_type not in {0, 0o100000}:
			raise _failure(f"wheel 含非普通文件成员：{name}")
		if info.file_size > MAX_MEMBER_SIZE or total_size + info.file_size > MAX_TOTAL_SIZE:
			raise _failure(f"wheel 解压大小超限：{name}")
		if info.file_size > max(1, info.compress_size) * MAX_COMPRESSION_RATIO:
			raise _failure(f"wheel 压缩比异常：{name}")
		total_size += info.file_size
		files[name] = info
	control_prefix = f"{dist_info}/"
	wheel_infos = [info for name, info in files.items() if name == f"{control_prefix}WHEEL"]
	record_infos = [info for name, info in files.items() if name == f"{control_prefix}RECORD"]
	if len(wheel_infos) != 1:
		raise _failure("wheel 缺少唯一的 WHEEL 文件")
	if len(record_infos) != 1:
		raise _failure("wheel 缺少唯一的 RECORD 文件")
	wheel_bytes = _read_control(archive, wheel_infos[0])
	try:
		wheel_bytes.decode("utf-8")
	except UnicodeDecodeError as exc:
		raise _failure("WHEEL 不是有效 UTF-8") from exc
	wheel = BytesParser().parsebytes(wheel_bytes)
	if wheel.get_all("Wheel-Version") is None or len(wheel.get_all("Wheel-Version")) != 1:
		raise _failure("WHEEL 缺少唯一的 Wheel-Version")
	wheel_version = wheel.get("Wheel-Version", "")
	if wheel_version != "1.0":
		raise _failure(f"WHEEL 版本不支持：{wheel_version}")
	if wheel.get_all("Generator") is None or len(wheel.get_all("Generator")) != 1 or not wheel.get("Generator", "").strip():
		raise _failure("WHEEL 缺少唯一的 Generator")
	if wheel.get_all("Root-Is-Purelib") not in (["true"], ["false"]):
		raise _failure("WHEEL 缺少唯一的 Root-Is-Purelib")
	tags = wheel.get_all("Tag")
	if not tags:
		raise _failure("WHEEL 缺少 Tag")
	wheel_tags: set[tuple[str, str, str]] = set()
	for tag in tags:
		expanded = _expand_tag(tag)
		if wheel_tags.intersection(expanded):
			raise _failure("WHEEL Tag 重复")
		wheel_tags.update(expanded)
	filename_expanded = _expand_tag(filename_tag)
	if wheel_tags != filename_expanded:
		raise _failure("WHEEL Tag 与文件名不一致")
	_dist_info_re = _DIST_INFO.fullmatch(dist_info)
	if _dist_info_re is None or _dist_info_re.group("distribution") != "boss_agent_cli" or _dist_info_re.group("version") != version:
		raise _failure("wheel dist-info 目录与版本不一致")
	_validate_record(archive, files, dist_info, _read_control(archive, record_infos[0]))


def _validate_record(
	archive: zipfile.ZipFile,
	files: dict[str, zipfile.ZipInfo],
	dist_info: str,
	raw: bytes,
) -> None:
	try:
		text = raw.decode("utf-8")
	except UnicodeDecodeError as exc:
		raise _failure("RECORD 不是有效 UTF-8") from exc
	try:
		rows = list(csv.reader(io.StringIO(text, newline=""), strict=True))
	except csv.Error as exc:
		raise _failure("RECORD CSV 格式无效") from exc
	record_name = f"{dist_info}/RECORD"
	if not rows:
		raise _failure("RECORD 为空")
	row_map: dict[str, tuple[str, str]] = {}
	for row in rows:
		if len(row) != 3:
			raise _failure("RECORD 每行必须有三列")
		path = _canonical_record_path(row[0])
		if path in row_map:
			raise _failure(f"RECORD 含重复路径：{path}")
		row_map[path] = (row[1], row[2])
	if row_map.get(record_name) != ("", ""):
		raise _failure("RECORD 自身必须使用空哈希和大小")
	allowed_sidecars = {f"{dist_info}/RECORD.jws", f"{dist_info}/RECORD.p7s"}
	for path, (digest, size) in row_map.items():
		if path == record_name:
			continue
		if path not in files:
			raise _failure(f"RECORD 引用不存在的成员：{path}")
		if path in allowed_sidecars and not digest and not size:
			try:
				with archive.open(files[path]) as stream:
					for _ in iter(lambda: stream.read(1024 * 1024), b""):
						pass
			except zipfile.BadZipFile as exc:
				raise _failure(f"wheel ZIP CRC 校验失败：{path}") from exc
			except (OSError, RuntimeError, EOFError) as exc:
				raise _failure(f"wheel 成员读取失败：{path}") from exc
			continue
		if not digest or "=" not in digest or not _SIZE.fullmatch(size):
			raise _failure(f"RECORD 哈希或大小无效：{path}")
		algorithm, encoded = digest.split("=", 1)
		expected_digest = _decode_digest(encoded, algorithm)
		try:
			actual_size = int(size)
		except ValueError as exc:
			raise _failure(f"RECORD 大小无效：{path}") from exc
		if actual_size > MAX_MEMBER_SIZE or actual_size != files[path].file_size:
			raise _failure(f"RECORD 大小不匹配：{path}")
		hasher = _HASHES[algorithm]()
		try:
			with archive.open(files[path]) as stream:
				for chunk in iter(lambda: stream.read(1024 * 1024), b""):
					hasher.update(chunk)
		except zipfile.BadZipFile as exc:
			raise _failure(f"wheel ZIP CRC 校验失败：{path}") from exc
		except (OSError, RuntimeError, EOFError, zipfile.BadZipFile) as exc:
			raise _failure(f"wheel 成员读取失败：{path}") from exc
		if hasher.digest() != expected_digest:
			raise _failure(f"RECORD 哈希不匹配：{path}")
	for path in files:
		if path in row_map:
			continue
		if path in allowed_sidecars:
			try:
				with archive.open(files[path]) as stream:
					for _ in iter(lambda: stream.read(1024 * 1024), b""):
						pass
			except (OSError, RuntimeError, EOFError, zipfile.BadZipFile) as exc:
				raise _failure(f"wheel 成员读取失败：{path}") from exc
			continue
		raise _failure(f"RECORD 缺少成员：{path}")


def validate_wheel_archive(archive: zipfile.ZipFile, filename: str, version: str, *, allow_data: bool) -> None:
	"""Validate wheel control files and member integrity in an open ZIP archive."""
	# Callers may pass either a bare artifact name or an absolute path.  The
	# filename grammar applies to the archive basename, never to its directory.
	archive_name = filename.replace("\\", "/").rsplit("/", 1)[-1]
	_validate_wheel_control_files(archive, archive_name, version, allow_data=allow_data)
