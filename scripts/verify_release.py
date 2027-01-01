"""检查发布产物，并按显式选项在隔离环境中验证安装；不执行发布。"""

from __future__ import annotations

import argparse
import ast
from email.parser import BytesParser
import importlib.util
import hashlib
import json
import math
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import signal
import stat
import subprocess
import sys
import tarfile
import tempfile
from typing import Any
import zipfile

from package_portable import parse_project_version
try:
	from wheel_validation import WheelValidationError, validate_wheel_archive
except ModuleNotFoundError:
	_validation_spec = importlib.util.spec_from_file_location(
		"_boss_agent_wheel_validation", Path(__file__).with_name("wheel_validation.py")
	)
	if _validation_spec is None or _validation_spec.loader is None:
		raise
	_validation_module = importlib.util.module_from_spec(_validation_spec)
	_validation_spec.loader.exec_module(_validation_module)
	WheelValidationError = _validation_module.WheelValidationError
	validate_wheel_archive = _validation_module.validate_wheel_archive


ROOT = Path(__file__).resolve().parents[1]
_VERSION = re.compile(r"[0-9][A-Za-z0-9.!+\-]*\Z")


class VerificationError(Exception):
	"""发布检查失败，不携带子进程环境或凭据。

	子进程失败时报告会带上 stderr 的有界尾部（见 `_stderr_tail`）：凭据在进入
	错误信息前已抹掉（URL userinfo、`token=` / `password=` 等键值），环境变量
	不会被回显。
	"""


#: 失败报告保留的 stderr 末尾行数：uv / git 的诊断总在最后几行。
_STDERR_TAIL_LINES = 12
#: 单行上限，防止异常长的输出把报告撑大。
_STDERR_LINE_LIMIT = 300
#: 超时终止进程组后等待管道关闭的宽限；后代仍持有管道时不能再次永久阻塞。
_TIMEOUT_CLEANUP_GRACE_SECONDS = 5.0
#: 环境变量名里按整段识别的敏感词；用于过滤继承给安装/探针子进程的凭据。
_SENSITIVE_ENV_PARTS = frozenset(
	{"TOKEN", "SECRET", "KEY", "COOKIE", "PASSWORD", "PASSWD", "CREDENTIAL", "CREDENTIALS"}
)
#: 普通文本成员的最大扫描大小；过大的文本无法证明未含凭据，因此拒绝产物。
_CONTENT_SCAN_LIMIT = 8 * 1024 * 1024
_PYTHON_AST_NODE_LIMIT = 100_000
_PYTHON_CONSTANT_DEPTH_LIMIT = 64
_PYTHON_CONSTANT_FOLD_NODE_LIMIT = 100_000
_CONTENT_CREDENTIAL_PATTERNS = (
	("aws_access_key_id", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b", re.ASCII)),
	("github_token", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}\b", re.ASCII)),
	("github_fine_grained_token", re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b", re.ASCII)),
	("google_api_key", re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b", re.ASCII)),
	("slack_token", re.compile(r"\bxox[baprs]-[0-9A-Za-z-]{20,}\b", re.ASCII)),
	("private_key", re.compile(r"-----BEGIN (?:[A-Z0-9]+ )?PRIVATE KEY-----", re.ASCII)),
)


def _redact_credentials(line: str) -> str:
	"""抹掉一行 stderr 里常见的凭据形态（Issue #1107）。

	必须在截断之前调用：先截断会把 `user:pass@host` 的 `@` 切掉，正则再也
	认不出 userinfo，凭据前缀便原样留在报告里。
	"""
	# URL / 协议相对地址的 userinfo：https://user:pass@host、//user:pass@host。
	line = re.sub(r"(?<=//)[^/\s]+@", "[REDACTED]@", line)
	# 无 scheme 的 userinfo（索引配置、scp 风格地址）：user:pass@host/path。
	line = re.sub(r"(?<![\w./-])[^\s/:@]+:[^\s/@]+@", "[REDACTED]@", line)
	# Authorization: Basic <base64>；Cookie / Set-Cookie 头的值整体抹掉。
	line = re.sub(
		r"(?i)\b(authorization\s*:\s*basic)\s+[A-Za-z0-9+/=_-]{4,}",
		r"\1 [REDACTED]",
		line,
	)
	line = re.sub(r"(?i)\b((?:set-)?cookie\s*:)\s*[^\r\n]+", r"\1 [REDACTED]", line)
	# 环境变量式敏感键：GITHUB_TOKEN=、PYPI_API_TOKEN=、AWS_SECRET_ACCESS_KEY= 等。
	line = re.sub(
		r"(?i)\b([A-Za-z0-9_.-]*(?:_TOKEN|_SECRET|_KEY|_COOKIE|_PASSWORD|_PASSWD))\s*=\s*[^\s&;]*",
		r"\1=[REDACTED]",
		line,
	)
	# *CREDENTIAL* 形态的键名（Google Application Credentials 等）。
	line = re.sub(
		r"(?i)\b([A-Za-z0-9_.-]*CREDENTIAL[A-Za-z0-9_.-]*)\s*=\s*[^\s&;]*",
		r"\1=[REDACTED]",
		line,
	)
	# 查询串与键值对里的常见凭据字段。
	line = re.sub(
		r"(?i)\b(token|password|passwd|secret|api[_-]?key|access[_-]?token|auth)=[^\s&]+",
		r"\1=[REDACTED]",
		line,
	)
	# Authorization: Bearer xxx；只抹看起来像令牌的长串，避免误伤普通单词。
	return re.sub(r"(?i)\b(bearer)\s+[A-Za-z0-9._~+/=-]{8,}", r"\1 [REDACTED]", line)


def _stderr_tail(stderr: str) -> str:
	"""取 stderr 末尾若干行作为失败原因；凭据先抹掉、再截断（Issue #1107）。"""
	lines = [_redact_credentials(line.rstrip()) for line in stderr.splitlines() if line.strip()]
	if not lines:
		return ""
	return "\n".join(line[:_STDERR_LINE_LIMIT] for line in lines[-_STDERR_TAIL_LINES:])


def describe_error(exc: BaseException) -> str:
	"""失败项的原因：``VerificationError`` 原样，其余带类型与有界消息。"""
	if isinstance(exc, VerificationError):
		return str(exc)
	message = " ".join(str(exc).split())
	return f"{type(exc).__name__}: {message[:300]}" if message else type(exc).__name__


def _failure_message(tool: str, returncode: int, stderr: str) -> str:
	"""失败信息 = 退出码 + stderr 尾部；没有输出时保持原来的一句话。"""
	message = f"{tool} 失败，退出码 {returncode}"
	tail = _stderr_tail(stderr)
	return f"{message}：{tail}" if tail else message


def run_command(
	argv: list[str],
	*,
	cwd: Path,
	timeout: float,
	env: dict[str, str] | None = None,
	allow_failure: bool = False,
) -> str:
	process = subprocess.Popen(
		argv,
		cwd=cwd,
		env=env,
		text=True,
		encoding="utf-8",
		# 本地化的 uv / git / 构建后端会输出非 UTF-8 字节；诊断尾部本来就是
		# 给人看的文本，替换字符好过让一次成功的命令报成 UnicodeDecodeError。
		errors="replace",
		stdout=subprocess.PIPE,
		stderr=subprocess.PIPE,
		start_new_session=os.name != "nt",
	)
	try:
		try:
			stdout, stderr = process.communicate(timeout=timeout)
		except subprocess.TimeoutExpired as exc:
			if os.name == "nt":
				try:
					subprocess.run(
						["taskkill", "/PID", str(process.pid), "/T", "/F"],
						stdout=subprocess.DEVNULL,
						stderr=subprocess.DEVNULL,
						timeout=10,
						check=False,
					)
				except (OSError, subprocess.SubprocessError):
					pass
				try:
					process.kill()
				except OSError:
					pass
			else:
				try:
					os.killpg(process.pid, signal.SIGKILL)
				except OSError:
					pass
			try:
				process.communicate(timeout=_TIMEOUT_CLEANUP_GRACE_SECONDS)
			except (subprocess.TimeoutExpired, OSError):
				pass
			raise VerificationError(f"{Path(argv[0]).name} 超时（{timeout:g} 秒）") from exc
		if process.returncode:
			if allow_failure:
				try:
					report = json.loads(stdout)
				except (ValueError, RecursionError):
					# 超长整数抛裸 ValueError、极深嵌套抛 RecursionError，都不是
					# JSONDecodeError，同样按非 JSON 失败报告处理。
					report = None
				if isinstance(report, dict) and report.get("ok") is False:
					return stdout
			raise VerificationError(_failure_message(Path(argv[0]).name, process.returncode, stderr))
		return stdout
	finally:
		if process.returncode is None:
			try:
				process.wait(timeout=_TIMEOUT_CLEANUP_GRACE_SECONDS)
			except (subprocess.TimeoutExpired, OSError):
				pass
		for stream in (process.stdout, process.stderr):
			if stream is not None:
				try:
					stream.close()
				except OSError:
					pass


def source_version(root: Path) -> str:
	version = parse_project_version(root / "pyproject.toml")
	tree = ast.parse((root / "src/boss_agent_cli/__init__.py").read_text(encoding="utf-8"))
	values = [
		ast.literal_eval(node.value)
		for node in tree.body
		if isinstance(node, ast.Assign)
		and any(isinstance(target, ast.Name) and target.id == "__version__" for target in node.targets)
	]
	if values != [version] or not _VERSION.fullmatch(version):
		raise VerificationError("项目版本与源码 __version__ 不一致或无效")
	return version


def check_git(
	root: Path,
	version: str,
	*,
	timeout: float,
	require_clean: bool,
	tag: str | None,
	require_master: bool = False,
) -> dict[str, Any]:
	def git(*args: str) -> str:
		return run_command(["git", *args], cwd=root, timeout=timeout).strip()

	head = git("rev-parse", "HEAD")
	clean = not git("status", "--porcelain", "--untracked-files=all")
	if require_clean and not clean:
		raise VerificationError("工作树不干净，不能作为发布门禁证据")
	if tag and (tag != f"v{version}" or git("rev-parse", "--verify", f"refs/tags/{tag}^{{commit}}") != head):
		raise VerificationError("标签版本或目标提交与当前源码不一致")
	result: dict[str, Any] = {"commit": head, "clean": clean, "tag": tag}
	if require_master:
		try:
			master = git("rev-parse", "--verify", "refs/remotes/origin/master^{commit}")
		except VerificationError as exc:
			raise VerificationError("无法解析 origin/master，请先执行 git fetch origin master") from exc
		# 只要求 HEAD 是 origin/master 的祖先（tag 指向 master 可达提交），
		# 不要求 HEAD 等于 origin/master 的 tip。
		try:
			base = git("merge-base", head, master)
		except VerificationError as exc:
			raise VerificationError("当前提交与 origin/master 没有共同历史，不能作为发布提交") from exc
		if base != head:
			raise VerificationError("当前提交不是 origin/master 的祖先，不能作为发布提交")
		result.update(master=master, master_ancestor=True)
	return result


def check_member(name: str, version: str, *, sdist: bool, link: bool = False, directory: bool = False) -> None:
	path = PurePosixPath(name)
	parts = path.parts
	canonical = path.as_posix()
	if link or path.is_absolute() or ".." in parts or "\\" in name or re.match(r"^[A-Za-z]:", canonical):
		raise VerificationError(f"不允许的归档路径：{name}")
	if name != canonical and not (directory and name == f"{canonical}/"):
		raise VerificationError(f"不允许的非规范归档路径：{name}")
	if sdist:
		if not parts or parts[0] != f"boss_agent_cli-{version}":
			raise VerificationError("源码包根目录与版本不一致")
		parts = parts[1:]
	blocked = {".git", ".claude", ".boss-agent", "__pycache__", "CLAUDE.md", "AGENTS.md"}
	if any(p in blocked or p.startswith((".venv", ".env")) for p in parts):
		raise VerificationError(f"产物含本地配置或生成文件：{name}")
	if parts and (parts[0] == "extension" or parts == ("config.json",)):
		raise VerificationError(f"产物含不应分发的文件：{name}")
	if any(parts[i : i + 2] == ("boss_agent_cli", "bridge") for i in range(len(parts))):
		raise VerificationError(f"产物含已移除组件：{name}")


def check_metadata(raw: bytes, version: str) -> None:
	metadata = BytesParser().parsebytes(raw)
	if metadata.get_all("Name") != ["boss-agent-cli"] or metadata.get_all("Version") != [version]:
		raise VerificationError("归档包名或版本元数据不匹配")
	if "bridge" in metadata.get_all("Provides-Extra", []):
		raise VerificationError("产物仍声明已移除的 bridge extra")


def tracked_files(root: Path, *, timeout: float) -> set[str]:
	"""返回仓库根下被 git 跟踪的文件路径。

	构建后端只读取项目根的 ``.gitignore``，不读 ``.git/info/exclude``：本地被
	排除的草稿、素材或测试会被静默打进 sdist（v3.3.0 准备时源码包因此从
	6.5 MB 涨到 78 MB），而 ``--require-clean`` 用的 ``git status`` 看不到被
	忽略的文件。产物成员必须能对应到跟踪文件，才能发现这类混入。
	"""
	output = run_command(["git", "ls-files", "-z"], cwd=root, timeout=timeout)
	return {name for name in output.split("\0") if name}


#: 构建后端自己生成、不对应任何跟踪文件的成员（源码包元数据）。
_GENERATED_MEMBERS = {"PKG-INFO"}
#: 源码包完整性失败时最多展示的缺失路径数。
_SDIST_MISSING_LIMIT = 20
#: 源码包误含本应排除的文件时最多展示的路径数。
_SDIST_FORBIDDEN_LIMIT = 20


def check_tracked_members(names: list[str], tracked: set[str], *, version: str) -> None:
	"""产物中每个非生成成员都必须来自被 git 跟踪的文件。"""
	for name in names:
		path = PurePosixPath(name)
		parts = path.parts
		if not parts or name.endswith("/"):
			continue
		if parts[0] == f"boss_agent_cli-{version}":
			parts = parts[1:]
		elif parts[0] == "boss_agent_cli" and len(parts) > 1:
			# wheel 成员是包内相对路径，对应仓库里的 src/ 目录。
			parts = ("src", *parts)
		elif parts[0] == f"boss_agent_cli-{version}.data":
			# wheel .data 是安装器生成的脚本/数据区，不对应源码树 tracked 文件。
			continue
		elif parts[0].startswith(f"boss_agent_cli-{version}.dist-info"):
			continue
		if not parts:
			continue
		relative = "/".join(parts)
		if relative in _GENERATED_MEMBERS or relative in tracked:
			continue
		raise VerificationError(f"产物含未被 git 跟踪的文件：{name}")


def _sdist_tracked_exclusion_reason(path: str) -> str | None:
	"""返回源码包完整性检查允许排除的 tracked 路径及原因。"""
	# 发布签收清单是仓库内的审计材料，构建配置 /release-receipts 已显式排除。
	if path.startswith("release-receipts/"):
		return "发布签收清单只保存在仓库中"
	# 演示媒体体积大，构建配置 /demo/**/*.mp4 与 /demo/**/*.gif 已显式排除。
	if path.startswith("demo/") and PurePosixPath(path).suffix in {".mp4", ".gif"}:
		return "演示媒体不随源码包分发"
	return None


def _sdist_member_paths(names: list[str], *, version: str) -> set[str]:
	"""把源码包成员名转换为仓库根相对路径；目录不参与反向比较。"""
	root = f"boss_agent_cli-{version}"
	paths = set()
	for name in names:
		path = PurePosixPath(name)
		if name.endswith("/") or len(path.parts) < 2 or path.parts[0] != root:
			continue
		paths.add("/".join(path.parts[1:]))
	return paths


def _duplicate_members(names: list[str]) -> list[str]:
	"""列出归一化后重复的成员名；重复项会让校验与安装看到不同内容。"""
	seen: set[str] = set()
	duplicates: list[str] = []
	for name in names:
		normalized = PurePosixPath(name).as_posix()
		if normalized in seen and normalized not in duplicates:
			duplicates.append(normalized)
		seen.add(normalized)
	return duplicates


def _wheel_member_paths(names: list[str]) -> set[str]:
	"""把 wheel 成员名转换为仓库根相对路径，忽略 dist-info 生成项。"""
	paths: set[str] = set()
	for name in names:
		path = PurePosixPath(name)
		if name.endswith("/") or not path.parts:
			continue
		parts = path.parts
		if parts[0] == "boss_agent_cli":
			paths.add("/".join(("src", *parts)))
	return paths


def check_wheel_layout(name: str, version: str) -> None:
	"""拒绝 wheel 中包和 dist-info 以外的顶层成员。"""
	parts = PurePosixPath(name).parts
	if not parts or parts[0] not in {"boss_agent_cli", f"boss_agent_cli-{version}.dist-info"}:
		raise VerificationError(f"wheel 顶层成员布局不正确：{name}")


def check_wheel_completeness(wheel_names: list[str], tracked: set[str], *, version: str) -> dict[str, Any]:
	"""要求每个 tracked 运行时文件都进入 wheel（反向完整性校验）。"""
	required = {
		path
		for path in tracked
		if path.startswith("src/boss_agent_cli/")
	}
	archived = _wheel_member_paths(wheel_names)
	missing = sorted(required - archived)
	if missing:
		shown = ", ".join(missing[:_SDIST_MISSING_LIMIT])
		if len(missing) > _SDIST_MISSING_LIMIT:
			shown += f"；其余 {len(missing) - _SDIST_MISSING_LIMIT} 个已截断"
		raise VerificationError(f"wheel 缺少 {len(missing)} 个运行时文件：{shown}")
	return {
		"ok": True,
		"required_count": len(required),
		"included_count": len(required & archived),
		"missing_count": 0,
		"missing": [],
	}


def check_sdist_completeness(sdist_names: list[str], tracked: set[str], *, version: str) -> dict[str, Any]:
	"""要求所有 tracked 文件都进入 sdist，且不得混入被排除的文件（反向校验）。"""
	archived = _sdist_member_paths(sdist_names, version=version)
	excluded = {path: reason for path in tracked if (reason := _sdist_tracked_exclusion_reason(path)) is not None}
	required = tracked - set(excluded)
	missing = sorted(required - archived)
	if missing:
		shown = ", ".join(missing[:_SDIST_MISSING_LIMIT])
		if len(missing) > _SDIST_MISSING_LIMIT:
			shown += f"；其余 {len(missing) - _SDIST_MISSING_LIMIT} 个已截断"
		raise VerificationError(f"源码包缺少 {len(missing)} 个被 git 跟踪的文件：{shown}")
	forbidden_present = sorted(
		path for path in archived if _sdist_tracked_exclusion_reason(path) is not None
	)
	if forbidden_present:
		shown = ", ".join(forbidden_present[:_SDIST_FORBIDDEN_LIMIT])
		if len(forbidden_present) > _SDIST_FORBIDDEN_LIMIT:
			shown += f"；其余 {len(forbidden_present) - _SDIST_FORBIDDEN_LIMIT} 个已截断"
		raise VerificationError(f"源码包误含 {len(forbidden_present)} 个本应排除的文件：{shown}")
	return {
		"ok": True,
		"tracked_count": len(tracked),
		"sdist_file_count": len(archived),
		"required_count": len(required),
		"included_count": len(required & archived),
		"excluded_count": len(excluded),
		"excluded": sorted(excluded),
		"missing_count": 0,
		"missing": [],
		"forbidden_count": 0,
		"forbidden_present": [],
	}


def _scan_text(name: str, text: str) -> None:
	for rule, pattern in _CONTENT_CREDENTIAL_PATTERNS:
		if pattern.search(text):
			raise VerificationError(f"产物文件内容疑似包含敏感凭据：{name}（规则 {rule}）")


def _constant_string(
	node: ast.expr,
	*,
	depth: int = 0,
	fold_budget: list[int],
) -> str | bytes | None:
	fold_budget[0] += 1
	if fold_budget[0] > _PYTHON_CONSTANT_FOLD_NODE_LIMIT:
		raise VerificationError("Python 常量折叠超过扫描节点上限")
	if depth > _PYTHON_CONSTANT_DEPTH_LIMIT:
		raise VerificationError("Python 常量折叠超过扫描深度上限")
	if isinstance(node, ast.Constant) and isinstance(node.value, (str, bytes)):
		return node.value
	if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
		left = _constant_string(node.left, depth=depth + 1, fold_budget=fold_budget)
		right = _constant_string(node.right, depth=depth + 1, fold_budget=fold_budget)
		if type(left) is type(right) and isinstance(left, (str, bytes)) and isinstance(right, (str, bytes)):
			combined = left + right
			if len(combined) <= _CONTENT_SCAN_LIMIT:
				return combined
	return None


def _scan_python_constants(name: str, text: str) -> None:
	try:
		module = ast.parse(text)
	except SyntaxError:
		return
	except RecursionError as exc:
		raise VerificationError("Python 源码超过 AST 扫描深度上限") from exc

	pending: list[ast.AST] = [module]
	node_count = 0
	fold_budget = [0]
	while pending:
		node = pending.pop()
		node_count += 1
		children = list(ast.iter_child_nodes(node))
		if node_count + len(pending) + len(children) > _PYTHON_AST_NODE_LIMIT:
			raise VerificationError("Python 源码超过 AST 扫描节点上限")
		if isinstance(node, ast.Constant) and isinstance(node.value, (str, bytes)):
			value = node.value
		elif isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
			value = _constant_string(node, fold_budget=fold_budget)
		else:
			value = None
		if isinstance(value, str):
			_scan_text(name, value)
		elif isinstance(value, bytes):
			_scan_text(name, value.decode("latin-1"))
		pending.extend(children)


def _scan_content(name: str, payload: bytes) -> None:
	if len(payload) > _CONTENT_SCAN_LIMIT:
		raise VerificationError(f"产物文件内容超过敏感扫描上限：{name}")
	# All registered signatures are ASCII. Scan raw bytes regardless of NULs or
	# text encoding, then decode common text formats for UTF-16 and Python escapes.
	_scan_text(name, payload.decode("latin-1"))
	texts: list[str] = []
	if payload.startswith((b"\xff\xfe", b"\xfe\xff")):
		try:
			texts.append(payload.decode("utf-16"))
		except UnicodeDecodeError:
			pass
	elif b"\x00" in payload:
		for encoding in ("utf-16-le", "utf-16-be"):
			try:
				texts.append(payload.decode(encoding))
			except UnicodeDecodeError:
				continue
	else:
		try:
			texts.append(payload.decode("utf-8"))
		except UnicodeDecodeError:
			pass
	for text in texts:
		_scan_text(name, text)
		if name.endswith(".py"):
			_scan_python_constants(name, text)


def check_artifacts(directory: Path, version: str, *, root: Path | None = None, timeout: float = 180) -> dict[str, Any]:
	wheels = sorted(directory.glob("*.whl"))
	sdists = sorted(directory.glob("*.tar.gz"))
	if len(wheels) != 1 or len(sdists) != 1:
		raise VerificationError("产物目录必须恰好包含一个 wheel 和一个源码包，不能混入旧版本")
	wheel, sdist = wheels[0], sdists[0]
	if sdist.name != f"boss_agent_cli-{version}.tar.gz":
		raise VerificationError("产物文件名与目标版本不一致")
	member_names: list[str] = []
	with zipfile.ZipFile(wheel) as archive:
		wheel_members = archive.infolist()
		wheel_duplicates = _duplicate_members([item.filename for item in wheel_members])
		if wheel_duplicates:
			raise VerificationError(f"wheel 含重复成员：{', '.join(wheel_duplicates[:5])}")
		for member in wheel_members:
			check_member(
				member.filename,
				version,
				sdist=False,
				link=stat.S_ISLNK(member.external_attr >> 16),
				directory=member.is_dir(),
			)
			check_wheel_layout(member.filename, version)
		try:
			validate_wheel_archive(archive, wheel.name, version, allow_data=False)
		except WheelValidationError as exc:
			raise VerificationError(str(exc)) from exc
		for member in wheel_members:
			if not member.is_dir():
				if member.file_size > _CONTENT_SCAN_LIMIT:
					raise VerificationError(f"产物文件内容超过敏感扫描上限：{member.filename}")
				_scan_content(member.filename, archive.read(member))
		member_names.extend(item.filename for item in wheel_members if not item.is_dir())
		metadata_name = f"boss_agent_cli-{version}.dist-info/METADATA"
		if archive.namelist().count(metadata_name) != 1:
			raise VerificationError("wheel 缺少唯一的版本元数据")
		if archive.getinfo(metadata_name).file_size > 1024 * 1024:
			raise VerificationError("wheel 元数据异常大")
		check_metadata(archive.read(metadata_name), version)
	with tarfile.open(sdist) as archive:
		members = archive.getmembers()
		sdist_duplicates = _duplicate_members([item.name for item in members])
		if sdist_duplicates:
			raise VerificationError(f"源码包含重复成员：{', '.join(sdist_duplicates[:5])}")
		for sdist_member in members:
			if sdist_member.type == tarfile.GNUTYPE_SPARSE or (
				sdist_member.isfile() and sdist_member.name.endswith("/")
			):
				raise VerificationError(f"源码包包含不允许的成员类型或路径：{sdist_member.name}")
			check_member(
				sdist_member.name,
				version,
				sdist=True,
				link=not (sdist_member.isfile() or sdist_member.isdir()),
				directory=sdist_member.isdir(),
			)
		for sdist_member in members:
			if sdist_member.isfile():
				if sdist_member.size > _CONTENT_SCAN_LIMIT:
					raise VerificationError(f"产物文件内容超过敏感扫描上限：{sdist_member.name}")
				stream = archive.extractfile(sdist_member)
				if stream is None:
					raise VerificationError(f"源码包成员读取失败：{sdist_member.name}")
				with stream:
					_scan_content(sdist_member.name, stream.read())
		member_names.extend(item.name for item in members if item.isfile())
		metadata_members = [
			m for m in members if m.name == f"boss_agent_cli-{version}/PKG-INFO" and m.isfile()
		]
		if len(metadata_members) != 1 or metadata_members[0].size > 1024 * 1024:
			raise VerificationError("源码包缺少唯一或合理大小的元数据")
		stream = archive.extractfile(metadata_members[0])
		if stream is None:
			raise VerificationError("源码包元数据不是普通文件")
		with stream:
			check_metadata(stream.read(), version)
	sdist_member_names = [item.name for item in members if item.isfile()]
	wheel_member_names = [item.filename for item in wheel_members]
	wheel_completeness = None
	sdist_completeness = None
	if root is not None:
		tracked = tracked_files(root, timeout=timeout)
		check_tracked_members(member_names, tracked, version=version)
		wheel_completeness = check_wheel_completeness(wheel_member_names, tracked, version=version)
		sdist_completeness = check_sdist_completeness(sdist_member_names, tracked, version=version)
	files = []
	for path in (wheel, sdist):
		digest = hashlib.sha256()
		with path.open("rb") as stream:
			for chunk in iter(lambda: stream.read(1024 * 1024), b""):
				digest.update(chunk)
		files.append({"name": path.name, "sha256": digest.hexdigest(), "size": path.stat().st_size})
	result: dict[str, Any] = {"wheel": str(wheel.resolve()), "files": files}
	if sdist_completeness is not None:
		result["sdist_completeness"] = sdist_completeness
	if wheel_completeness is not None:
		result["wheel_completeness"] = wheel_completeness
	return result


def _is_sensitive_env_key(key: str) -> bool:
	"""判断环境变量名是否携带凭据，供安装/探针子进程过滤继承环境。

	只按 `_` 分隔的整段匹配敏感词，避免把 `MONKEY` 之类普通变量误杀；
	`*_CREDENTIAL*` 覆盖 `GOOGLE_APPLICATION_CREDENTIALS` 这类命名。
	"""
	parts = {part for part in key.upper().split("_") if part}
	if parts & _SENSITIVE_ENV_PARTS:
		return True
	return any("CREDENTIAL" in part for part in parts)


def environment(venv: Path, *, windows: bool | None = None) -> tuple[Path, dict[str, str]]:
	windows = os.name == "nt" if windows is None else windows
	bin_dir = venv / ("Scripts" if windows else "bin")
	env = {
		key: value
		for key, value in os.environ.items()
		if key != "VIRTUAL_ENV"
		and not key.startswith(("PYTHON", "BOSS_", "UV_", "PIP_"))
		and not _is_sensitive_env_key(key)
	}
	env.update(PATH=str(bin_dir) + os.pathsep + env.get("PATH", ""), PYTHONUTF8="1", PYTHONNOUSERSITE="1")
	return bin_dir / ("python.exe" if windows else "python"), env


def verify(args: argparse.Namespace, root: Path = ROOT) -> dict[str, Any]:
	steps = [{"name": name, "status": "not_run"} for name in ("source", "git", "artifacts", "venv", "install", "probe")]
	report: dict[str, Any] = {"ok": False, "schema_version": "1.0", "version": None, "steps": steps}

	def step(name: str, operation: Any) -> Any:
		item = next(item for item in steps if item["name"] == name)
		print(f"检查 {name}", file=sys.stderr)
		try:
			result = operation()
		except Exception as exc:
			item.update(status="failed", error=describe_error(exc))
			raise
		item.update(status="passed", result=result)
		return result

	try:
		version = args.pypi_version or step("source", lambda: source_version(root))
		report["version"] = version
		step(
			"git",
			lambda: check_git(
				root,
				version,
				timeout=args.timeout,
				require_clean=args.require_clean,
				tag=args.tag,
				require_master=getattr(args, "require_master", False),
			),
		)
		artifacts = (
			step("artifacts", lambda: check_artifacts(args.artifacts, version, root=root, timeout=args.timeout))
			if args.artifacts
			else None
		)
		if args.fresh_install or args.pypi_version:
			uv = shutil.which("uv")
			with tempfile.TemporaryDirectory(prefix="boss-release-verify-") as temporary:
				work = Path(temporary)
				venv = work / "venv"
				python, env = environment(venv)

				def create_venv() -> dict[str, str]:
					if not uv:
						raise VerificationError("缺少 uv，无法创建隔离安装环境")
					run_command(
						[uv, "--no-config", "venv", "--python", args.python, str(venv)],
						cwd=work,
						env=env,
						timeout=args.timeout,
					)
					return {"python": args.python}

				step("venv", create_venv)
				requirement = f"boss-agent-cli[mcp]=={version}" if args.pypi_version else f"{artifacts['wheel']}[mcp]"
				step(
					"install",
					lambda: run_command(
						[
							uv,
							"--no-config",
							"pip",
							"install",
							"--python",
							str(python),
							"--index-url",
							"https://pypi.org/simple",
							# 新 venv 仍共享索引缓存：刚发布的版本可能尚未出现在旧元数据中。
							# 定向刷新目标包，依赖包继续复用缓存；本地 wheel 无需刷新。
							*(["--refresh-package", "boss-agent-cli"] if args.pypi_version else []),
							requirement,
						],
						cwd=work,
						env=env,
						timeout=args.timeout,
					),
				)

				def probe() -> dict[str, Any]:
					output = run_command(
						[
							str(python),
							str(ROOT / "scripts/_release_probe.py"),
							"--version",
							version,
							"--timeout",
							str(args.timeout),
						],
						cwd=work,
						env=env,
						timeout=args.timeout + 5,
						allow_failure=True,
					)
					try:
						result = json.loads(output)
					except (ValueError, RecursionError) as exc:
						# 探针输出可能被超长整数或极深嵌套破坏，按探针失败报告而不是裸解析异常。
						raise VerificationError(f"安装探针输出无法解析：{exc}") from exc
					if not isinstance(result, dict) or result.get("ok") is not True or result.get("version") != version:
						detail = result.get("error", "版本不匹配") if isinstance(result, dict) else "报告不是对象"
						raise VerificationError(f"安装探针失败：{detail}")
					if (
						result.get("cli") != "passed"
						or result.get("mcp") != "passed"
						or result.get("preview_sent") is not False
						or result.get("unapproved_code") != "CONFIRMATION_REQUIRED"
						or not isinstance(result.get("tool_count"), int)
						or result["tool_count"] <= 0
					):
						raise VerificationError("安装探针缺少完整的 CLI/MCP 验证证据")
					return result

				step("probe", probe)
		report["ok"] = True
	except Exception as exc:
		if not any(item["status"] == "failed" for item in steps):
			steps.append({"name": "environment", "status": "failed", "error": describe_error(exc)})
	return report


def write_report(report: dict[str, Any], *, stream=None) -> None:
	"""报告是唯一机器可读输出：stdout 编码不支持中文时退回 ASCII 转义。"""
	stream = stream or sys.stdout
	text = json.dumps(report, ensure_ascii=False) + "\n"
	try:
		stream.write(text)
	except UnicodeEncodeError:
		stream.write(json.dumps(report) + "\n")


def main(argv: list[str] | None = None) -> int:
	parser = argparse.ArgumentParser(description=__doc__)
	source = parser.add_mutually_exclusive_group(required=True)
	source.add_argument("--artifacts", type=Path)
	source.add_argument("--pypi-version")
	parser.add_argument("--fresh-install", action="store_true")
	parser.add_argument("--python", default="3.11")
	parser.add_argument("--timeout", type=float, default=180)
	parser.add_argument("--require-clean", action="store_true")
	parser.add_argument(
		"--require-master",
		action="store_true",
		help=(
			"require HEAD to be an ancestor of origin/master (the tagged commit is "
			"reachable from the master tip; not necessarily the master tip itself)"
		),
	)
	parser.add_argument("--tag")
	parser.add_argument("--json", action="store_true", help="兼容显式 JSON 标志；报告始终输出 JSON")
	args = parser.parse_args(argv)
	if (
		not math.isfinite(args.timeout)
		or args.timeout <= 0
		or (args.pypi_version and not _VERSION.fullmatch(args.pypi_version))
	):
		parser.error("timeout 必须为正数，版本必须为不含路径或空白的版本号")
	if args.fresh_install and not args.artifacts:
		parser.error("--fresh-install 只适用于 --artifacts")
	report = verify(args)
	write_report(report)
	return 0 if report["ok"] else 1


if __name__ == "__main__":
	raise SystemExit(main())
