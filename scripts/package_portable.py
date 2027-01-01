#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///

# --- How to run ---
# 1. Install uv (if not installed):
#      curl -LsSf https://astral.sh/uv/install.sh | sh
# 2. Run directly (no venv, no pip install needed):
#      uv run scripts/package_portable.py [--platform macos-arm64] [--output dist/portable]
# 3. Or make executable and run:
#      chmod +x scripts/package_portable.py && ./scripts/package_portable.py
# ------------------

"""Build a portable installer bundle for boss-agent-cli."""

from __future__ import annotations

import argparse
from email.parser import BytesParser
import importlib.util
import math
import os
import re
import shutil
import signal
import stat
import subprocess
import sys
import threading
import time
import tomllib
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import IO, Any, Final, Sequence

try:
	from wheel_validation import WheelValidationError, _parse_filename, validate_wheel_archive
except ModuleNotFoundError:
	_validation_spec = importlib.util.spec_from_file_location(
		"_boss_agent_wheel_validation", Path(__file__).with_name("wheel_validation.py")
	)
	if _validation_spec is None or _validation_spec.loader is None:
		raise
	_validation_module = importlib.util.module_from_spec(_validation_spec)
	_validation_spec.loader.exec_module(_validation_module)
	WheelValidationError = _validation_module.WheelValidationError
	_parse_filename = _validation_module._parse_filename
	validate_wheel_archive = _validation_module.validate_wheel_archive


ROOT: Final = Path(__file__).resolve().parents[1]
DEFAULT_PLATFORM: Final = "macos-arm64"
# uv build 可能首次下载构建依赖；默认 10 分钟上限，并允许通过 CLI / 环境变量调整。
DEFAULT_BUILD_TIMEOUT_SECONDS: Final = 600.0
_MAX_BUILD_TIMEOUT_SECONDS: Final = 86400.0
_BUILD_TIMEOUT_ENV: Final = "BOSS_PORTABLE_BUILD_TIMEOUT"
_BUILD_COMMAND: Final = ("uv", "build", "--wheel")
# 每条输出流只保留尾部用于诊断，避免异常刷屏把内存吃光。
_OUTPUT_LIMIT_BYTES: Final = 1 * 1024 * 1024
_DIAGNOSTIC_TAIL_LINES: Final = 12
_DIAGNOSTIC_LINE_LIMIT: Final = 300
_TASK_KILL_TIMEOUT_SECONDS: Final = 10.0
_KILL_WAIT_SECONDS: Final = 5.0
# 父进程正常退出后先短暂等待管道 EOF；超过仍未关闭说明后代继承了管道，
# 立即回收进程组，而不是把完整清理宽限耗在正常路径。
_EXIT_DRAIN_GRACE_SECONDS: Final = 0.2
_DRAIN_GRACE_SECONDS: Final = 5.0
_REDACTED: Final = "[REDACTED]"
_ASCII_KEY_BOUNDARY: Final = r"(?:(?<![A-Za-z0-9])|(?-i:(?<=[a-z])(?=[A-Z])))"
_TEXT_VALUE_TERMINATORS: Final = r"\s,;，。、；：（）「」『』【】《》！？…—"
_URL_USERINFO: Final = re.compile(r"(?P<prefix>[A-Za-z][A-Za-z0-9+.\-]*://[^\s:/@]*:)(?P<userinfo>[^\s]*)")
_HOST_AFTER_USERINFO: Final = re.compile(
	r"(?:(?:[A-Za-z0-9][A-Za-z0-9\-]*\.)+[A-Za-z0-9\-]+(?::[0-9]+)?"
	r"|[A-Za-z0-9][A-Za-z0-9\-]*:[0-9]+"
	r"|localhost(?::[0-9]+)?"
	r"|\[[0-9A-Fa-f:.]+(?:%25[A-Za-z0-9._~-]+)?\](?::[0-9]+)?)(?![\w.\-:])"
)
_LOOSE_HOST_AFTER_USERINFO: Final = re.compile(
	r"(?:[A-Za-z0-9][A-Za-z0-9.\-]*(?::[0-9]+)?|\[[0-9A-Fa-f:.]+(?:%25[A-Za-z0-9._~-]+)?\](?::[0-9]+)?)(?![\w.\-:])"
)
_IDNA_LABEL: Final = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?$")
_URL_TOKEN_USERINFO: Final = re.compile(r"(?P<prefix>[A-Za-z][A-Za-z0-9+.\-]*://)(?P<userinfo>[^\s:/@]+@[^\s]+)")


@dataclass(frozen=True, slots=True)
class PortableConfig:
	project_root: Path
	output_root: Path
	platform: str
	wheel_path: Path | None = None
	timeout: float | None = None


@dataclass(frozen=True, slots=True)
class PortableBuildResult:
	bundle_dir: Path
	archive_path: Path
	wheel_path: Path


class PortableBuildError(Exception):
	"""Raised when the portable package cannot be built."""


@dataclass(frozen=True, slots=True)
class _BuildCommandResult:
	returncode: int
	stdout: bytes
	stderr: bytes
	stdout_truncated: bool
	stderr_truncated: bool
	timed_out: bool


class _TailBuffer:
	"""线程安全的有界尾部缓冲：内存占用不超过 ``limit`` 字节。"""

	def __init__(self, limit: int) -> None:
		self._limit = limit
		self._buffer = bytearray()
		self._lock = threading.Lock()
		self.truncated = False

	def append(self, chunk: bytes) -> None:
		if not chunk:
			return
		with self._lock:
			if len(chunk) > self._limit:
				self._buffer = bytearray(chunk[-self._limit :])
				self.truncated = True
				return
			if len(chunk) == self._limit:
				if self._buffer:
					self.truncated = True
				self._buffer = bytearray(chunk)
				return
			self._buffer.extend(chunk)
			overflow = len(self._buffer) - self._limit
			if overflow > 0:
				del self._buffer[:overflow]
				self.truncated = True

	def snapshot_with_truncation(self) -> tuple[bytes, bool]:
		with self._lock:
			return bytes(self._buffer), self.truncated


def parse_project_version(pyproject_path: Path) -> str:
	"""Read the ``[project]`` version from pyproject.toml.

	正则取文件里第一个 ``version = "..."`` 会把其它表（如 ``[tool.example]``）
	的值当成项目版本（Issue #2264）；按 TOML 解析只看 ``[project]``。
	"""
	try:
		with pyproject_path.open("rb") as stream:
			data = tomllib.load(stream)
	except FileNotFoundError:
		raise PortableBuildError(f"找不到 {pyproject_path}") from None
	except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError, RecursionError) as exc:
		raise PortableBuildError(f"无法读取 {pyproject_path}：{exc}") from exc
	project = data.get("project")
	version = project.get("version") if isinstance(project, dict) else None
	if not isinstance(version, str) or not version.strip():
		raise PortableBuildError(f"version not found in {pyproject_path}")
	return version.strip()


def _validated_wheel(wheel_path: Path, version: str) -> Path:
	"""校验外部提供的 wheel 文件、归档路径和发行版元数据。"""
	try:
		mode = wheel_path.lstat().st_mode
	except FileNotFoundError:
		raise PortableBuildError(f"指定的 wheel 不存在：{wheel_path}") from None
	if not stat.S_ISREG(mode):
		raise PortableBuildError(f"指定的 wheel 不是普通文件：{wheel_path}")
	if wheel_path.suffix != ".whl":
		raise PortableBuildError(f"wheel {wheel_path.name} 与项目版本 {version} 不一致")
	try:
		_parse_filename(wheel_path.name, version)
	except WheelValidationError as exc:
		raise PortableBuildError(str(exc)) from exc
	metadata_name = f"boss_agent_cli-{version}.dist-info/METADATA"
	try:
		if not zipfile.is_zipfile(wheel_path):
			raise PortableBuildError(f"wheel 不是有效的 ZIP 归档：{wheel_path.name}")
		with zipfile.ZipFile(wheel_path) as archive:
			members = archive.infolist()
			seen: set[str] = set()
			for member in members:
				name = member.filename
				parts = name.split("/")
				if member.is_dir() and parts[-1] == "":
					parts.pop()
				if (
					not name
					or name.startswith("/")
					or "\\" in name
					or any(part in {"", ".", ".."} for part in parts)
					or re.match(r"^[A-Za-z]:", parts[0] if parts else "") is not None
				):
					raise PortableBuildError(f"wheel 含不安全成员路径：{name}")
				top_level = parts[0]
				if top_level not in {
					"boss_agent_cli",
					f"boss_agent_cli-{version}.dist-info",
					f"boss_agent_cli-{version}.data",
				}:
					raise PortableBuildError(f"wheel 顶层成员布局无效：{name}")
				if name in seen:
					raise PortableBuildError(f"wheel 含重复成员：{name}")
				seen.add(name)
				member_type = stat.S_IFMT(member.external_attr >> 16)
				if member_type not in {0, stat.S_IFREG, stat.S_IFDIR}:
					raise PortableBuildError(f"wheel 含非普通文件成员：{name}")
			metadata_members = [member for member in members if member.filename == metadata_name]
			if len(metadata_members) != 1 or metadata_members[0].is_dir():
				raise PortableBuildError("wheel 缺少唯一的版本元数据")
			metadata_member = metadata_members[0]
			if metadata_member.file_size > 1024 * 1024:
				raise PortableBuildError("wheel 元数据异常大")
			metadata = BytesParser().parsebytes(archive.read(metadata_member))
			if metadata.get_all("Name") != ["boss-agent-cli"] or metadata.get_all("Version") != [version]:
				raise PortableBuildError(f"wheel 元数据与项目版本 {version} 不一致")
			try:
				validate_wheel_archive(archive, wheel_path.name, version, allow_data=True)
			except WheelValidationError as exc:
				raise PortableBuildError(str(exc)) from exc
	except zipfile.BadZipFile as exc:
		raise PortableBuildError(f"wheel ZIP 校验失败：{exc}") from exc
	except (OSError, RuntimeError, EOFError, ValueError) as exc:
		raise PortableBuildError(f"无法校验 wheel：{exc}") from exc
	return wheel_path


def create_portable_bundle(config: PortableConfig) -> PortableBuildResult:
	"""Create the portable directory and zip archive."""
	project_root = config.project_root.resolve()
	version = parse_project_version(project_root / "pyproject.toml")
	# 先校验再删除：--wheel 路径写错或版本不符时不能把上一份可用包删掉。
	wheel_path = config.wheel_path or _build_wheel(project_root, version, timeout=config.timeout)
	wheel_path = _validated_wheel(wheel_path, version)
	bundle_name = f"boss-agent-cli-{version}"
	bundle_dir = config.output_root / bundle_name
	archive_path = project_root / "dist" / f"boss-agent-cli-portable-{version}-{config.platform}.zip"
	staging = config.output_root / f".{bundle_name}.building"
	if staging.exists():
		shutil.rmtree(staging)
	try:
		staging.mkdir(parents=True)
		(staging / "wheels").mkdir()
		(staging / "bin").mkdir()
		(staging / "examples").mkdir()
		shutil.copy2(wheel_path, staging / "wheels" / wheel_path.name)
		_write_executable(staging / "install.sh", _install_sh(wheel_path.name))
		_write_executable(staging / "bin" / "boss", _boss_wrapper())
		_write_executable(staging / "bin" / "boss-doctor", _boss_doctor_wrapper())
		(staging / "README-PORTABLE.md").write_text(_portable_readme(version), encoding="utf-8")
		_write_executable(staging / "examples" / "zhipin-recruiter.sh", _zhipin_example())
		_write_executable(staging / "examples" / "local-model.sh", _local_model_example())
		(staging / "examples" / "opencode.json").write_text(_opencode_example(), encoding="utf-8")
		if bundle_dir.exists():
			shutil.rmtree(bundle_dir)
		staging.rename(bundle_dir)
		archive_path.parent.mkdir(parents=True, exist_ok=True)
		if archive_path.exists():
			archive_path.unlink()
		_zip_dir(bundle_dir, archive_path)
	except OSError as exc:
		shutil.rmtree(staging, ignore_errors=True)
		raise PortableBuildError(f"构建便携包失败：{exc}") from exc
	return PortableBuildResult(bundle_dir=bundle_dir, archive_path=archive_path, wheel_path=wheel_path)


def _build_wheel(project_root: Path, version: str, *, timeout: float | None = None) -> Path:
	effective_timeout = _resolve_timeout(timeout)
	result = _run_build_command(project_root, effective_timeout)
	if result.timed_out:
		diagnostic = _bounded_diagnostic(result)
		message = f"uv build --wheel 超时（{effective_timeout:g} 秒），已终止进程树"
		raise PortableBuildError(f"{message}：{diagnostic}" if diagnostic else message)
	if result.returncode != 0:
		diagnostic = _bounded_diagnostic(result)
		message = f"uv build --wheel 失败，退出码 {result.returncode}"
		raise PortableBuildError(f"{message}：{diagnostic}" if diagnostic else message)
	# 只挑当前版本：dist/ 里残留的旧 wheel 可能 mtime 更新（恢复的产物、时钟偏移）。
	wheels = sorted(
		(project_root / "dist").glob(f"boss_agent_cli-{version}-*.whl"),
		key=lambda item: item.stat().st_mtime,
	)
	if not wheels:
		raise PortableBuildError(f"uv build 没有产出 {version} 的 boss_agent_cli wheel")
	return wheels[-1]


def _validate_timeout(value: object) -> float:
	if isinstance(value, bool) or not isinstance(value, (int, float)):
		raise PortableBuildError("timeout 必须为有限正数")
	timeout = float(value)
	if not math.isfinite(timeout) or timeout <= 0:
		raise PortableBuildError("timeout 必须为有限正数")
	if timeout > _MAX_BUILD_TIMEOUT_SECONDS:
		raise PortableBuildError(f"timeout 不得超过 {_MAX_BUILD_TIMEOUT_SECONDS:g} 秒")
	return timeout


def _resolve_timeout(timeout: float | None) -> float:
	if timeout is not None:
		return _validate_timeout(timeout)
	raw = os.environ.get(_BUILD_TIMEOUT_ENV, "").strip()
	if not raw:
		return DEFAULT_BUILD_TIMEOUT_SECONDS
	try:
		value = float(raw)
	except ValueError as exc:
		raise PortableBuildError(
			f"{_BUILD_TIMEOUT_ENV} 必须是 (0, {_MAX_BUILD_TIMEOUT_SECONDS:g}] 内的有限秒数"
		) from exc
	try:
		return _validate_timeout(value)
	except PortableBuildError as exc:
		raise PortableBuildError(f"{_BUILD_TIMEOUT_ENV} 无效：{exc}") from exc


def _positive_timeout(raw: str) -> float:
	try:
		return _validate_timeout(float(raw))
	except (ValueError, PortableBuildError) as exc:
		raise argparse.ArgumentTypeError(str(exc)) from exc


def _terminate_process_tree(process: subprocess.Popen[bytes]) -> None:
	"""终止 uv build 进程树；POSIX 用进程组 SIGKILL，Windows 尽力 taskkill。

	已知限制：Windows 父进程先退出时 ``taskkill /T`` 可能漏掉已孤立的后代，
	只能靠 kill 后等待宽限和输出线程上限兜底，不保证回收全部残留进程。
	"""
	if os.name == "nt":
		try:
			subprocess.run(
				["taskkill", "/PID", str(process.pid), "/T", "/F"],
				stdin=subprocess.DEVNULL,
				stdout=subprocess.DEVNULL,
				stderr=subprocess.DEVNULL,
				timeout=_TASK_KILL_TIMEOUT_SECONDS,
				check=False,
			)
		except (OSError, subprocess.SubprocessError):
			pass
		try:
			process.kill()
		except OSError:
			pass
		return
	try:
		os.killpg(process.pid, signal.SIGKILL)
	except OSError:
		pass


def _drain_stream(stream: IO[bytes], sink: _TailBuffer) -> None:
	try:
		while True:
			chunk = stream.read(65536)
			if not chunk:
				break
			sink.append(chunk)
	except (OSError, ValueError):
		pass


def _wait_for_exit(process: subprocess.Popen[bytes]) -> None:
	try:
		process.wait(timeout=_KILL_WAIT_SECONDS)
	except (OSError, subprocess.SubprocessError):
		pass


def _join_threads(threads: Sequence[threading.Thread], timeout: float) -> None:
	deadline = time.monotonic() + timeout
	for thread in threads:
		remaining = max(0.0, deadline - time.monotonic())
		thread.join(timeout=remaining)


def _run_build_command(project_root: Path, timeout: float) -> _BuildCommandResult:
	"""有界执行 ``uv build --wheel``：超时/清理异常时回收进程树，输出只留尾部。"""
	popen_kwargs: dict[str, Any] = {
		"cwd": project_root,
		"stdin": subprocess.DEVNULL,
		"stdout": subprocess.PIPE,
		"stderr": subprocess.PIPE,
	}
	if os.name == "nt":
		popen_kwargs["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
	else:
		popen_kwargs["start_new_session"] = True
	try:
		process = subprocess.Popen(list(_BUILD_COMMAND), **popen_kwargs)
	except OSError as exc:
		raise PortableBuildError(f"无法启动 {' '.join(_BUILD_COMMAND)}：{exc}") from exc

	stdout = _TailBuffer(_OUTPUT_LIMIT_BYTES)
	stderr = _TailBuffer(_OUTPUT_LIMIT_BYTES)
	stream_readers = [
		(process.stdout, threading.Thread(target=_drain_stream, args=(process.stdout, stdout), daemon=True)),
		(process.stderr, threading.Thread(target=_drain_stream, args=(process.stderr, stderr), daemon=True)),
	]
	started: list[threading.Thread] = []
	timed_out = False
	try:
		try:
			for _stream, thread in stream_readers:
				thread.start()
				started.append(thread)
		except RuntimeError as exc:
			_terminate_process_tree(process)
			_wait_for_exit(process)
			_join_threads(started, _DRAIN_GRACE_SECONDS)
			process.returncode = 1
			raise PortableBuildError(f"uv build 无法启动输出读取线程：{exc}") from exc
		try:
			process.wait(timeout=timeout)
		except subprocess.TimeoutExpired:
			timed_out = True
			_terminate_process_tree(process)
			_wait_for_exit(process)
		except OSError as exc:
			raise PortableBuildError(f"等待 uv build --wheel 失败：{exc}") from exc
		except subprocess.SubprocessError as exc:
			raise PortableBuildError(f"等待 uv build --wheel 失败：{exc}") from exc

		# 父进程已退出但后代仍持有输出管道时，读取线程不会自行结束。先给一个
		# 极短 EOF 窗口，随后立即回收进程组；正常无后代的 uv build 不会为此等待。
		if not timed_out:
			_join_threads(started, _EXIT_DRAIN_GRACE_SECONDS)
		if timed_out or any(thread.is_alive() for thread in started):
			if not timed_out:
				_terminate_process_tree(process)
				_wait_for_exit(process)
			_join_threads(started, _DRAIN_GRACE_SECONDS)
	finally:
		if process.poll() is None:
			_terminate_process_tree(process)
			_wait_for_exit(process)
		for stream, thread in stream_readers:
			if stream is None or thread.is_alive():
				continue
			try:
				stream.close()
			except OSError:
				pass

	returncode = process.returncode if isinstance(process.returncode, int) else 1
	stdout_bytes, stdout_truncated = stdout.snapshot_with_truncation()
	stderr_bytes, stderr_truncated = stderr.snapshot_with_truncation()
	return _BuildCommandResult(
		returncode=returncode,
		stdout=stdout_bytes,
		stderr=stderr_bytes,
		stdout_truncated=stdout_truncated,
		stderr_truncated=stderr_truncated,
		timed_out=timed_out,
	)


def _loose_host_after_userinfo_matches(host: str) -> bool:
	authority, separator, _ = host.partition("/")
	if not separator:
		authority, separator, _ = host.partition("?")
	if not separator:
		authority, separator, _ = host.partition("#")
	if not authority or "@" in authority:
		return False
	if _LOOSE_HOST_AFTER_USERINFO.match(authority) is not None:
		return True
	if any(char in authority for char in "[]\\") or authority.count(":") > 1:
		return False
	name, separator, port = authority.partition(":")
	if separator and (not port.isascii() or not port.isdigit() or int(port) > 65535):
		return False
	if not name:
		return False
	try:
		ascii_name = name.encode("idna").decode("ascii")
	except UnicodeError:
		return False
	return all(_IDNA_LABEL.fullmatch(label) for label in ascii_name.split("."))


def _strict_host_after_userinfo_matches(host: str) -> bool:
	if _HOST_AFTER_USERINFO.match(host) is not None:
		return True
	authority, separator, _ = host.partition("/")
	if not separator:
		authority, separator, _ = host.partition("?")
	if not separator:
		authority, separator, _ = host.partition("#")
	if not authority or "@" in authority:
		return False
	if any(char in authority for char in "[]\\") or authority.count(":") > 1:
		return False
	name, separator, port = authority.partition(":")
	if separator:
		if not port.isascii() or not port.isdigit() or int(port) > 65535:
			return False
	elif name.lower() == "localhost":
		return True
	if not name:
		return False
	try:
		ascii_name = name.encode("idna").decode("ascii")
	except UnicodeError:
		return False
	labels = ascii_name.split(".")
	if len(labels) < 2:
		return False
	return all(_IDNA_LABEL.fullmatch(label) for label in labels)


def _redact_url_userinfo(match: re.Match[str]) -> str:
	userinfo = match.group("userinfo")
	for at in (position for position, char in enumerate(userinfo) if char == "@"):
		if at <= 0:
			continue
		password, host = userinfo[:at], userinfo[at + 1 :]
		if "/" in password or "@" in password:
			if not _strict_host_after_userinfo_matches(host) and not (
				"@" in password and _loose_host_after_userinfo_matches(host)
			):
				continue
		elif not _loose_host_after_userinfo_matches(host):
			continue
		return f"{match.group('prefix')}{_REDACTED}@{host}"
	return match.group(0)


def _redact_token_userinfo(match: re.Match[str]) -> str:
	userinfo = match.group("userinfo")
	authority_end = len(userinfo)
	for marker in "/?#":
		position = userinfo.find(marker)
		if position >= 0:
			authority_end = min(authority_end, position)
	at = userinfo[:authority_end].rfind("@")
	host = userinfo[at + 1 :]
	if at <= 0 or not _loose_host_after_userinfo_matches(host):
		return match.group(0)
	return f"{match.group('prefix')}{_REDACTED}@{host}"


def _redact_diagnostic(line: str) -> str:
	"""抹掉一行诊断里的常见凭据形态，必须在截断之前调用。"""
	line = _URL_USERINFO.sub(_redact_url_userinfo, line)
	line = _URL_TOKEN_USERINFO.sub(_redact_token_userinfo, line)
	line = re.sub(r"(?<![\w./-])[^\s/:@]+:[^\s/@]+@", f"{_REDACTED}@", line)
	line = re.sub(
		r"(?i)\b(authorization\s*:\s*basic)\s+[A-Za-z0-9+/=_-]{4,}",
		r"\1 [REDACTED]",
		line,
	)
	line = re.sub(
		rf"(?i){_ASCII_KEY_BOUNDARY}(?P<key>(?:set-)?cookie)\s*:\s*[^{_TEXT_VALUE_TERMINATORS}]+",
		r"\g<key>: [REDACTED]",
		line,
	)
	line = re.sub(
		rf"(?i){_ASCII_KEY_BOUNDARY}(?P<key>[A-Za-z0-9_.-]*(?:_TOKEN|_SECRET|_KEY|_COOKIE|_PASSWORD|_PASSWD))\s*=\s*[^{_TEXT_VALUE_TERMINATORS}&;]*",
		r"\g<key>=[REDACTED]",
		line,
	)
	line = re.sub(
		rf"(?i){_ASCII_KEY_BOUNDARY}(?P<key>[A-Za-z0-9_.-]*CREDENTIAL[A-Za-z0-9_.-]*)\s*=\s*[^{_TEXT_VALUE_TERMINATORS}&;]*",
		r"\g<key>=[REDACTED]",
		line,
	)
	line = re.sub(
		rf"(?i){_ASCII_KEY_BOUNDARY}(?P<key>token|password|passwd|secret|api[_-]?key|access[_-]?token|auth)=[^{_TEXT_VALUE_TERMINATORS}&]+",
		r"\g<key>=[REDACTED]",
		line,
	)
	return re.sub(
		rf"(?i){_ASCII_KEY_BOUNDARY}(?P<key>bearer)\s+[A-Za-z0-9._~+/=-]{{8,}}",
		r"\g<key> [REDACTED]",
		line,
	)


def _bounded_diagnostic(result: _BuildCommandResult) -> str:
	def lines_for(raw: bytes, truncated: bool) -> list[str]:
		raw_lines = raw.decode("utf-8", errors="replace").splitlines()
		if truncated and raw_lines:
			# 保留的是字节尾部，首行可能从凭据/URL 中间开始；丢弃残行以免脱敏
			# 规则因缺少键名或 @ 而失效。
			raw_lines = raw_lines[1:]
		return [_redact_diagnostic(line.rstrip())[:_DIAGNOSTIC_LINE_LIMIT] for line in raw_lines if line.strip()]

	stderr_lines = lines_for(result.stderr, result.stderr_truncated)
	stdout_lines = lines_for(result.stdout, result.stdout_truncated)
	lines = stderr_lines or stdout_lines
	truncated = result.stderr_truncated if stderr_lines else result.stdout_truncated
	if not lines:
		return "输出已截断" if result.stderr_truncated or result.stdout_truncated else ""
	total_lines = len(lines)
	shown = lines[-_DIAGNOSTIC_TAIL_LINES:]
	diagnostic = "\n".join(shown)
	if total_lines > len(shown):
		diagnostic = f"（仅显示末尾 {len(shown)} / {total_lines} 行）\n{diagnostic}"
	if truncated:
		diagnostic += f"\n（输出已截断，仅保留末尾 {_OUTPUT_LIMIT_BYTES} 字节）"
	return diagnostic


def _write_executable(path: Path, content: str) -> None:
	path.write_text(content, encoding="utf-8")
	mode = path.stat().st_mode
	path.chmod(mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


def _zip_dir(source: Path, archive_path: Path) -> None:
	with zipfile.ZipFile(archive_path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
		for path in sorted(source.rglob("*")):
			archive.write(path, path.relative_to(source.parent))


def _install_sh(wheel_name: str) -> str:
	return f"""#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${{BASH_SOURCE[0]}}")" && pwd)"
WHEEL="$ROOT_DIR/wheels/{wheel_name}"

if [[ "$(uname -s)" != "Darwin" ]]; then
  echo "This portable bundle is built for macOS. Continue only if you know what you are doing." >&2
fi

if ! command -v uv >/dev/null 2>&1; then
  echo "uv is required. Install it with: brew install uv" >&2
  exit 1
fi

# 安装后即提供 boss-mcp，必须带上 mcp extra（同时带入 jsonschema）。
uv tool install --force "${{WHEEL}}[mcp]"

if command -v boss >/dev/null 2>&1; then
  boss --help >/dev/null
fi

# 内核安装必须用运行 boss 的同一个解释器：`uv tool install` 只把 boss /
# boss-mcp 放进 PATH，而 `uv tool run patchright` 会独立解析一个 patchright
# 版本，可能与 wheel 内的修订版不一致。boss 入口脚本的 shebang 就是工具环境
# 解释器，直接用它调模块入口（Issue #1060）。
BOSS_PYTHON=""
if command -v boss >/dev/null 2>&1; then
  BOSS_PYTHON="$(sed -n '1s/^#!//p' "$(command -v boss)")"
fi
if [[ -z "$BOSS_PYTHON" || ! -x "$BOSS_PYTHON" ]]; then
  BOSS_PYTHON="$(command -v python3 || true)"
fi
KERNEL_INSTALL=("$BOSS_PYTHON" -m patchright install chromium)
KERNEL_INSTALL_SHELL=("$BOSS_PYTHON" -m patchright install chromium-headless-shell)

if [[ "${{BOSS_AGENT_INSTALL_BROWSER:-0}}" == "1" ]]; then
  if "${{KERNEL_INSTALL[@]}}"; then
    echo "patchright chromium installed"
  else
    echo "patchright chromium install failed. You can retry: ${{KERNEL_INSTALL[*]}}" >&2
  fi
else
  echo "browser kernel skipped. To install it now: BOSS_AGENT_INSTALL_BROWSER=1 ./install.sh"
  echo "manual retry command: ${{KERNEL_INSTALL[*]}}"
  echo "if headless shell is missing: ${{KERNEL_INSTALL_SHELL[*]}}"
fi

cat <<'MSG'
boss-agent-cli portable install complete.

Try:
  boss schema --format native
  boss ai local status
  boss --data-dir ./.boss-agent agent stats
MSG
"""


def _boss_wrapper() -> str:
	return """#!/usr/bin/env bash
set -euo pipefail
exec boss "$@"
"""


def _boss_doctor_wrapper() -> str:
	return """#!/usr/bin/env bash
set -euo pipefail
exec boss doctor "$@"
"""


def _portable_readme(version: str) -> str:
	return f"""# boss-agent-cli portable bundle

Version: {version}

This bundle installs the `boss` and `boss-mcp` CLI entry points from the included wheel.
It does not include login sessions, cookies, Chrome user data, cache files, or local model weights.

## Install

```bash
./install.sh
```

## Use in any project

Shared global state:

```bash
boss ai local status
boss --role recruiter agent stats
```

Project-local state:

```bash
boss --data-dir ./.boss-agent ai local status
boss --data-dir ./.boss-agent --role recruiter agent run --dry-run --limit 1
```

## MCP

The installer includes the `[mcp]` extra, so the `boss-mcp` entry point and its
MCP dependencies are available immediately after installation. MCP hosts can
launch it directly:

```bash
boss-mcp --data-dir ./.boss-agent
```

## Windows notes

If `uv tool update-shell` times out, temporarily expose global tools in PowerShell:

```powershell
$env:PATH = "$env:USERPROFILE\\.local\\bin;$env:PATH"
```

If patchright reports a missing headless shell in the global tool environment,
run the kernel install with the same interpreter that runs boss. `boss doctor`
prints the full runnable command for this installation:

```powershell
boss doctor   # e.g. <python> -m patchright install chromium-headless-shell
```

Before live platform checks, run `boss login`; `AUTH_REQUIRED` means no login
session is saved yet, not that the CLI is broken.

## Local model

```bash
boss ai local configure --runtime ollama --model qwen3:14b
boss ai local pull --model qwen3:14b --confirm-download
boss ai local smoke
```

## OpenCode

Copy `examples/opencode.json` into an OpenCode project to expose the installed
`boss-mcp` server with project-local state in `./.boss-agent`.

Model weights stay outside this bundle.
"""


def _zhipin_example() -> str:
	return """#!/usr/bin/env bash
set -euo pipefail
boss --data-dir ./.boss-agent --platform zhipin --role recruiter agent run --dry-run --limit 1
boss --data-dir ./.boss-agent --platform zhipin --role recruiter agent stats
"""


def _local_model_example() -> str:
	return """#!/usr/bin/env bash
set -euo pipefail
boss --data-dir ./.boss-agent ai local configure --runtime ollama --model qwen3:14b
boss --data-dir ./.boss-agent ai local status
"""


def _opencode_example() -> str:
	return """{
  "$schema": "https://opencode.ai/config.json",
  "mcp": {
    "boss-agent": {
      "type": "local",
      "command": [
        "boss-mcp",
        "--data-dir",
        "./.boss-agent"
      ],
      "enabled": true,
      "timeout": 10000
    }
  }
}
"""


def main(argv: Sequence[str] | None = None) -> int:
	parser = argparse.ArgumentParser(description="Build a portable boss-agent-cli installer bundle")
	parser.add_argument("--platform", default=DEFAULT_PLATFORM, help="bundle platform suffix")
	parser.add_argument("--output", type=Path, default=Path("dist/portable"), help="portable bundle output directory")
	parser.add_argument("--wheel", type=Path, default=None, help="reuse an existing wheel instead of running uv build")
	parser.add_argument(
		"--timeout",
		type=_positive_timeout,
		default=None,
		help=f"uv build timeout in seconds (default: {DEFAULT_BUILD_TIMEOUT_SECONDS:g}, env: {_BUILD_TIMEOUT_ENV})",
	)
	args = parser.parse_args(argv)
	try:
		result = create_portable_bundle(
			PortableConfig(
				project_root=ROOT,
				output_root=(ROOT / args.output).resolve() if not args.output.is_absolute() else args.output,
				platform=args.platform,
				wheel_path=args.wheel.resolve() if args.wheel else None,
				timeout=args.timeout,
			)
		)
	except PortableBuildError as exc:
		print(f"error: {exc}", file=sys.stderr)
		return 1
	print(f"bundle: {result.bundle_dir}")
	print(f"archive: {result.archive_path}")
	print(f"wheel: {result.wheel_path}")
	return 0


if __name__ == "__main__":
	raise SystemExit(main())
