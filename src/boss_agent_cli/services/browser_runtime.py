"""探测 patchright 所需 Chromium 是否已安装（doctor 检查与 wizard 预检共用）。"""

from __future__ import annotations

import json
import os
import platform
import re
import shlex
import stat
import sys
from pathlib import Path
from typing import Any

#: Playwright / patchright 报告「浏览器内核缺失」的文案。两条来自不同位置：
#: ``chromium.launch()`` 抛 ``Executable doesn't exist at <路径>``；
#: ``sync_playwright().start()`` 在驱动刚升级、内核未装时抛 ``Looks like
#: Playwright was just installed or updated`` 并要求 ``playwright install``。
#: 都是确定性失败：重试同一条命令永远不会成功。
BROWSER_KERNEL_MISSING_SIGNATURES: tuple[str, ...] = (
	"executable doesn't exist",
	"playwright was just installed",
)


def is_browser_kernel_missing(message: str) -> bool:
	"""判断异常文本是否为浏览器内核缺失（大小写不敏感）。"""
	text = (message or "").lower()
	return any(signature in text for signature in BROWSER_KERNEL_MISSING_SIGNATURES)


#: 启动期错误文本里，能直接解释失败原因的诊断行特征（Playwright 报错常把
#: 真正原因放在 ``Browser logs:`` 后面，而不是首行 ``BrowserType.launch:``）。
_STARTUP_DIAGNOSTIC_SIGNATURES: tuple[str, ...] = (
	"error while loading shared libraries",
	"cannot open shared object",
	"libnss3",
	"libatk",
	"libgbm",
	"libxkbcommon",
	"libasound",
	"permission denied",
	"eacces",
	"exec format error",
	"no such file or directory",
	"missing dependencies",
	"failed to launch",
	"browser has been closed",
	"browser closed",
	"crashed",
)

#: 启动命令行在异常文本里的标记：可能带完整路径 / 代理凭据 / profile 目录，
#: 不进入诊断字段。
_LAUNCH_COMMAND_MARKERS: tuple[str, ...] = (
	"<launching>",
	"<launched>",
	"--user-data-dir",
	"--remote-debugging-pipe",
)


def sanitize_browser_startup_cause(exc: BaseException | str) -> str:
	"""把浏览器启动异常压成一行、脱敏后的诊断原因。

	保留 ``libnss3.so`` 这类能定位问题的诊断信息；去掉控制字符、凭据与完整
	启动命令行，长度与其它错误 ``details.cause`` 保持同一上限（300）。
	"""
	from boss_agent_cli.output import redact_sensitive_text
	from boss_agent_cli.services.text_files import strip_control

	if isinstance(exc, BaseException):
		raw = str(exc) or type(exc).__name__
	else:
		raw = str(exc or "")
	lines: list[str] = []
	for raw_line in raw.splitlines():
		line = redact_sensitive_text(strip_control(raw_line)).strip()
		if not line:
			continue
		lower = line.lower()
		if any(marker in lower for marker in _LAUNCH_COMMAND_MARKERS):
			continue
		lines.append(line)
	if not lines:
		return "未知启动错误"
	# 按特征优先级选诊断行，而不是按出现顺序：Playwright 首行常是泛化的
	# 「browser has been closed」，真正原因（libnss3.so 等）在后面。
	ranked: list[tuple[int, int, str]] = []
	for index, line in enumerate(lines):
		lowered = line.lower()
		for rank, signature in enumerate(_STARTUP_DIAGNOSTIC_SIGNATURES):
			if signature in lowered:
				ranked.append((rank, index, line))
				break
	diagnostic = min(ranked)[2] if ranked else lines[0]
	return diagnostic[:300] or "未知启动错误"


class BrowserStartupError(RuntimeError):
	"""本地浏览器或系统依赖启动失败（确定性失败，请求未发出）。

	覆盖浏览器内核已安装、但本机环境仍无法启动 Chromium 的情形（缺少
	``libnss3.so`` 等共享库、无执行权限、启动器立即退出等）。与
	``BROWSER_KERNEL_MISSING`` 分开：内核缺失有专门的安装指引；其余启动失败
	需要先跑 ``boss doctor`` 排查系统依赖，重试或换浏览器通道都不会成功。
	异常本身不携带平台响应、平台码或风控码——启动发生在任何平台请求之前。
	"""

	code = "BROWSER_START_FAILED"

	def __init__(self, cause: BaseException | str) -> None:
		self.cause = sanitize_browser_startup_cause(cause)
		super().__init__(f"本地浏览器或系统依赖启动失败: {self.cause}")

	def details(self) -> dict[str, Any]:
		"""结构化证据：失败发生在本地启动阶段，未向平台发出任何请求。"""
		return {
			"origin": "local_startup",
			"request_attempted": False,
			"request_sent": False,
			"response_received": False,
		}


def _matching_revision_override(overrides: Any) -> str | None:
	"""从驱动的 revisionOverrides 中挑出当前平台对应的修订版。

	驱动按 ``revisionOverrides[hostPlatform]`` 覆盖基础修订版；只读基础 revision
	会把 special 构建误报缺失（Issue #3257）。优先用单项按平台族筛选，避免
	在 Python 里复刻完整的 Linux 发行版探测；存在多项时再用 macOS 的 Darwin
	版本号换算出精确的 hostPlatform。无法唯一判定时返回 None，维持基础修订版。
	"""
	if not isinstance(overrides, dict):
		return None
	keys = [key.strip() for key in overrides if isinstance(key, str) and key.strip()]
	if not keys:
		return None
	explicit = os.environ.get("PLAYWRIGHT_HOST_PLATFORM_OVERRIDE")
	if isinstance(explicit, str) and explicit.strip() in keys:
		return explicit.strip()
	if sys.platform == "darwin":
		keys = [key for key in keys if key.startswith("mac")]
	elif sys.platform == "win32":
		keys = [key for key in keys if key.startswith("win")]
	else:
		keys = [key for key in keys if not key.startswith(("mac", "win"))]
	if not keys:
		return None
	arm = platform.machine().lower() in ("arm64", "aarch64")
	with_arch = [key for key in keys if key.endswith(("-arm64", "-x64"))]
	if with_arch:
		suffix = "-arm64" if arm else "-x64"
		matching = [key for key in with_arch if key.endswith(suffix)]
		if matching:
			keys = matching
	if len(keys) == 1:
		return keys[0]
	if sys.platform == "darwin":
		try:
			major = int(platform.release().split(".", 1)[0])
		except ValueError:
			return None
		if major < 18:
			mac_version: float | int = 10.13
		elif major == 18:
			mac_version = 10.14
		elif major == 19:
			mac_version = 10.15
		elif major < 25:
			mac_version = 11 + (major - 20)
		else:
			mac_version = min(major + 1, 26)
		exact = f"mac{mac_version:g}{'-arm64' if arm and mac_version >= 11 else ''}"
		if exact in keys:
			return exact
	return None


def _valid_revision(value: Any) -> str | None:
	"""修订版是标量时返回归一化文本；bool / 容器 / 空白按缺失。"""
	if isinstance(value, bool) or not isinstance(value, (str, int)):
		return None
	text = str(value).strip()
	return text or None


def patchright_chromium_revision_info() -> tuple[str | None, str | None]:
	"""读取驱动 browsers.json 的 chromium 修订与平台覆盖键。

	返回 ``(revision, override_host)``；``override_host`` 非空时驱动使用
	``chromium_<host>_special-<revision>`` 目录名（Issue #3257）。
	"""
	try:
		import patchright

		browsers_json = Path(patchright.__file__).resolve().parent / "driver" / "package" / "browsers.json"
		data = json.loads(browsers_json.read_text(encoding="utf-8"))
	except Exception:
		return None, None
	# 文件形状漂移（顶层是数组、browsers 不是数组、混入 null）时按「读不到」
	# 处理，不能让 doctor 因本地 JSON 结构异常丢掉信封（Issue #1318）。
	browsers = data.get("browsers") if isinstance(data, dict) else None
	if not isinstance(browsers, list):
		return None, None
	for browser in browsers:
		if not isinstance(browser, dict):
			continue
		if browser.get("name") == "chromium":
			revision = _valid_revision(browser.get("revision"))
			if revision is None:
				return None, None
			host = _matching_revision_override(browser.get("revisionOverrides"))
			if host is not None:
				override_revision = _valid_revision(browser["revisionOverrides"][host])
				if override_revision is None:
					return None, None
				return override_revision, host
			return revision, None
	return None, None


def patchright_chromium_revision() -> str | None:
	"""读取 patchright 自带 browsers.json 声明的 chromium 修订版。"""
	return patchright_chromium_revision_info()[0]


def _default_browser_cache_dirs() -> list[Path]:
	"""与驱动 ``computeDefaultCacheDirectory`` 同优先级选择唯一缓存根。

	驱动只会读取当前平台对应的一个目录；把多个平台候选混在一起会让 doctor
	在错误的根上命中并报「已安装」（Issue #2318）：

	- Windows：``LOCALAPPDATA``，缺失时回退 ``~/AppData/Local``；
	- macOS：``~/Library/Caches``（不读 XDG）；
	- 其它（Linux）：``XDG_CACHE_HOME``，缺失时回退 ``~/.cache``。
	"""
	if sys.platform == "win32":
		base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
	elif sys.platform == "darwin":
		base = Path.home() / "Library" / "Caches"
	else:
		base = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
	return [base / "ms-playwright"]


def _playwright_env(name: str) -> str | None:
	"""按驱动 ``getFromENV`` 的顺序读取环境变量。

	驱动依次读同名变量、``npm_config_<name>`` 与
	``npm_package_config_<name>``（``driver/package/lib/coreBundle.js`` 的
	``getFromENV``）；从 npm 脚本启动 CLI 时 Node 只注入后两者。只读第一个
	变量会让 doctor 与驱动定位到不同缓存根，误报已装 / 未装（Issue #2559）。
	"""
	for key in (name, f"npm_config_{name.lower()}", f"npm_package_config_{name.lower()}"):
		value = os.environ.get(key)
		if value is not None:
			return value
	return None


def patchright_browser_cache_dirs() -> list[Path]:
	"""按驱动的缓存位置检测浏览器，显式配置时不混入默认缓存。"""
	if configured := _playwright_env("PLAYWRIGHT_BROWSERS_PATH"):
		if configured == "0":
			try:
				import patchright

				package_root = Path(patchright.__file__).resolve().parent / "driver" / "package"
			except Exception:
				# 无法定位驱动包时不借用默认缓存冒充包内安装。
				return []
			return [package_root / ".local-browsers"]
		cache = Path(configured)
		if not cache.is_absolute():
			# 与驱动一致：相对路径以 INIT_CWD（未设置时为当前目录）为基准。
			base = Path(_playwright_env("INIT_CWD") or Path.cwd())
			cache = Path(os.path.abspath(base / cache))
		return [cache]
	return _default_browser_cache_dirs()


#: 驱动安装目录：标准 ``chromium-<rev>`` 与平台覆盖的
#: ``chromium_<host>_special-<rev>``（Issue #3257）。
_CHROMIUM_DIR_PATTERN = re.compile(
	r"^chromium(?:_headless_shell)?(?:_[A-Za-z0-9._-]+_special)?-[A-Za-z0-9._-]+$"
)

#: 驱动安装完成后写入的标记文件；缺失说明目录只是残留或安装未完成。
_INSTALLATION_MARKER = "INSTALLATION_COMPLETE"

#: 缓存根解析整体失败时的占位条目：doctor 据此报「无法确认」而不是引导重装。
_CACHE_ROOT_UNKNOWN = Path("<浏览器缓存根无法确定>")


def _is_usable_browser_entry(entry: Path) -> bool | None:
	"""缓存条目是否为完整安装：必须是目录且带安装完成标记。

	只看目录名会把悬空符号链接、空目录或同名普通文件当成「已安装」，doctor
	通过后 ``chromium.launch()`` 仍报 ``Executable doesn't exist``（Issue #2318）。
	``stat()`` 跟随符号链接：指向完整安装的链接仍可用，悬空链接按 OSError 拒绝。

	条目元数据或标记文件读取遇到权限等非 ``FileNotFoundError`` 错误时，
	不能当作确定性缺失——返回 ``None`` 让调用方计入不可读，doctor 才会提示
	「无法确认」而不是误导用户重装（与 ``_scan_browser_cache`` 的根目录口径一致）。
	"""
	try:
		mode = entry.stat().st_mode
	except FileNotFoundError:
		return False
	except (OSError, ValueError, RuntimeError):
		return None
	if not stat.S_ISDIR(mode):
		return False
	try:
		marker_mode = (entry / _INSTALLATION_MARKER).stat().st_mode
	except FileNotFoundError:
		return False
	except (OSError, ValueError, RuntimeError):
		return None
	return stat.S_ISREG(marker_mode)


def _scan_browser_cache() -> tuple[list[Path], list[Path]]:
	"""展开缓存条目，并收集「存在但无法读取」的缓存根 / 条目。

	``Path.exists()`` 在 3.14 只吞部分 errno，权限错误会抛到 doctor 顶层，
	整份自检报告变成 LOCAL_IO_ERROR（Issue #2103）。按 lstat 口径只把
	``FileNotFoundError`` 当缺失；其余 OSError 记为不可读——既不能让 doctor
	崩溃，也不能当成「未安装内核」引导用户重复下载。

	缓存根枚举在 cwd 已删除 / HOME 无法解析 / 环境变量含 NUL 时也会抛
	``OSError`` / ``RuntimeError`` / ``ValueError``：统一按不可读兜底，不能让
	确定性的本地配置问题打穿整份自检（Issue #2317）。整份解析失败时用
	:data:`_CACHE_ROOT_UNKNOWN` 占位，doctor 据此报「无法确认」（Issue #2559）。
	"""
	try:
		bases = patchright_browser_cache_dirs()
	except (OSError, ValueError, RuntimeError):
		# 缓存根解析不出来时不能落成「未安装」：doctor 会引导用户重复下载。
		return [], [_CACHE_ROOT_UNKNOWN]

	entries: list[Path] = []
	unreadable: list[Path] = []
	for base in bases:
		try:
			link_mode = base.lstat().st_mode
		except FileNotFoundError:
			continue
		except (OSError, ValueError, RuntimeError):
			unreadable.append(base)
			continue
		if stat.S_ISLNK(link_mode):
			try:
				mode = base.stat().st_mode
			except (OSError, ValueError, RuntimeError):
				# 悬空 / 无法跟随的链接：glob 与 listdir 都会返回空或抛错，
				# 不能报成「未安装」并引导用户重复下载（Issue #2559）。
				unreadable.append(base)
				continue
		else:
			mode = link_mode
		if not stat.S_ISDIR(mode):
			# 缓存根本身是普通文件：枚举会返回空，不能报成「未安装」
			# 并引导用户重复下载。
			unreadable.append(base)
			continue
		try:
			# 不能用 Path.glob：3.9–3.13 对不可读目录静默返回空列表，
			# 权限错误会被当成「没有安装任何内核」（Issue #2559）。
			names = os.listdir(base)
		except FileNotFoundError:
			# stat 之后目录被删除：与开头的缺失分支同口径。
			continue
		except (OSError, ValueError, RuntimeError):
			# 目录存在但不可读（权限）：单独上报，不当作缺失。
			unreadable.append(base)
			continue
		candidates = [base / name for name in names if _CHROMIUM_DIR_PATTERN.match(name)]
		for entry in candidates:
			usable = _is_usable_browser_entry(entry)
			if usable is True:
				entries.append(entry)
			elif usable is None:
				# 条目存在但元数据或完成标记读不出来（权限等）：不是确定性缺失，
				# 计入不可读让 doctor 提示「无法确认」而不是引导重装。
				unreadable.append(entry)
			# 名称匹配但安装不完整（残留 / 悬空链接 / 同名文件）是确定性缺失；
			# 不并入 unreadable，否则 doctor 会把 error 降级成「无法确认」
			# 并误导用户去排查权限（Issue #3257）。
	return entries, unreadable


def installed_browser_dirs() -> list[Path]:
	"""展开缓存根目录下的完整浏览器安装（``chromium-*`` / ``chromium_headless_shell-*``）。

	``evaluate_patchright_chromium`` 按条目名精确匹配修订版，只能接收展开后的
	条目；直接把缓存根目录传进去永远匹配不上（见 Issue #1060 的向导预检）。
	只有带 ``INSTALLATION_COMPLETE`` 标记的目录才算已安装：悬空链接、空目录
	与同名普通文件都会让 ``chromium.launch()`` 报 Executable doesn't exist
	（Issue #2318）。
	"""
	return _scan_browser_cache()[0]


def unreadable_browser_cache_dirs() -> list[Path]:
	"""存在但无法读取的缓存根。

	doctor 据此提示「无法确认」，而不是当成缺失去重装（Issue #2103、#2318、
	#2317）。名称匹配但缺少完成标记的条目是确定性缺失，不进这份名单
	（Issue #3257）。
	"""
	return _scan_browser_cache()[1]


def patchright_importable() -> bool:
	"""patchright 是否可在当前解释器导入。

	内核安装与浏览器启动都走这个解释器，不依赖 PATH：``uv tool install`` /
	``pipx install`` 只把 ``boss`` / ``boss-mcp`` 暴露到 PATH，把 patchright 当成
	PATH 上缺失的可执行文件是误报（Issue #1060）。
	"""
	try:
		import patchright  # noqa: F401
	except Exception:
		return False
	return True


_WINDOWS_BARE_PATH = re.compile(r"[A-Za-z0-9_.:\\/+=-]+")


def interpreter_invocation(executable: str | None = None, *, windows: bool | None = None) -> str:
	"""把解释器路径写成可照抄执行的命令前缀。

	POSIX 用 ``shlex.quote``。Windows 不能套用：它的安全字符集不含反斜杠，任何
	路径都会被包上单引号——PowerShell 把引号开头的行当表达式（缺调用运算符
	``&``），cmd.exe 根本不把单引号当引号，两边都执行不了（Issue #1072）。
	Windows 上路径不含需转义字符时原样输出（PowerShell 与 cmd 均可执行），否则
	按 PowerShell 写成 ``& '<路径>'``，与 doctor 命令提示的引用约定一致。
	"""
	path = sys.executable if executable is None else executable
	on_windows = os.name == "nt" if windows is None else windows
	if not on_windows:
		return shlex.quote(path)
	if _WINDOWS_BARE_PATH.fullmatch(path):
		return path
	return "& '" + path.replace("'", "''") + "'"


def patchright_install_command() -> str:
	"""返回当前安装形态下可直接执行的内核安装命令。

	``patchright install chromium`` 要求 ``patchright`` 在 PATH 上，而
	``uv tool install`` / ``pipx install`` 只暴露 ``boss`` 与 ``boss-mcp`` 两个入口，
	依赖的可执行文件留在工具环境里——按该提示执行会得到 ``command not found``
	（Issue #1060）。改用运行本 CLI 的同一个解释器调模块入口：它必然能导入
	patchright，且版本与启动浏览器时一致，不会装成另一个修订版。
	"""
	return f"{interpreter_invocation()} -m patchright install chromium"


def patchright_headless_shell_command() -> str:
	""":func:`patchright_install_command` 的 headless shell 变体。"""
	return f"{interpreter_invocation()} -m patchright install chromium-headless-shell"


def evaluate_patchright_chromium(
	required_revision: str | None,
	installed: list[Path],
	*,
	override_host: str | None = None,
) -> tuple[str, str]:
	"""Return (status, detail) for the patchright_chromium doctor check.

	缺内核是确定性失败：重试原命令不会成功，detail 直接给出可执行安装命令。
	``override_host`` 来自驱动的 revisionOverrides；目录前缀也要跟着换，否则
	special 构建即使已安装也会被当成缺失（Issue #3257）。
	"""
	if required_revision:
		# 驱动把 hostPlatform 里的 '-' 也换成 '_' 才拼进目录名。
		host_dir = override_host.replace("-", "_") if override_host else None
		chromium_prefix = f"chromium_{host_dir}_special" if host_dir else "chromium"
		headless_prefix = (
			f"chromium_headless_shell_{host_dir}_special" if host_dir else "chromium_headless_shell"
		)
		expected = f"{chromium_prefix}-{required_revision}"
		expected_headless = f"{headless_prefix}-{required_revision}"
		has_chromium = any(p.name == expected for p in installed)
		has_headless = any(p.name == expected_headless for p in installed)
		if has_chromium and has_headless:
			return "ok", f"已安装 patchright 所需修订版 {expected} 与 {expected_headless}"
		if has_chromium:
			return (
				"error",
				f"已安装 {expected}，但缺少 {expected_headless}；如全局 tool 环境启动失败，运行 "
				f"{patchright_headless_shell_command()}",
			)
		found = "、".join(sorted(p.name for p in installed)) or "无"
		return (
			"error",
			f"patchright 需要 {expected}，本机缓存仅有：{found}；boss login 启动内置浏览器会失败，"
			f"请运行 {patchright_install_command()}",
		)
	if installed:
		return "ok", f"检测到 {len(installed)} 个 Chromium 安装（无法确认 patchright 所需修订版）"
	return (
		"warn",
		f"未检测到 patchright/Playwright Chromium 缓存；如需登录或导出，运行 {patchright_install_command()}",
	)
