"""导出文本的原子写入。

`Path.write_text` / `open("w")` 会先截断目标文件再写入：写到一半被中断
（Ctrl-C、进程被杀、磁盘写满）就留下半截报表，并破坏上一次的完整导出。
职位、日报、统计 HTML 与聊天记录导出都由人或 Agent 直接打开，统一走
「同目录临时文件 + os.replace」，失败时保留原文件。

JSON 状态走 `json_files.write_json_atomic`；本模块只服务 `-o` 导出的文本。
"""

from __future__ import annotations

import os
import re
import tempfile
from pathlib import Path

from boss_agent_cli.services.output_path import refuse_non_regular_target


def is_utf8_encodable(text: str) -> bool:
	"""文本能否按严格 UTF-8 编码（Issue #2499）。

	argv 里的非法 UTF-8 字节经 surrogateescape 解码成孤立代理项；这类值作为
	sqlite 参数绑定时抛 ``UnicodeEncodeError``，被全局兜成带磁盘指引的
	``LOCAL_IO_ERROR``。命令入口用它把「输入非法」与「本地存储故障」分开。
	"""
	try:
		text.encode("utf-8")
	except UnicodeEncodeError:
		return False
	return True


def sanitize_surrogates(text: str) -> str:
	"""孤立代理项按 backslashreplace 归一，stdout / 文件路径同口径（Issue #2017）。

	Linux 上 argv 里的非 UTF-8 字节（如数据目录路径）经 surrogateescape 解码为
	孤立代理字符；严格 UTF-8 编码会抛 ``UnicodeEncodeError``，把已经成功的
	文件写出报成失败（Issue #2109）。HTML / JSON / CSV 等文本产物统一先过这里。
	"""
	if is_utf8_encodable(text):
		return text
	return text.encode("utf-8", "backslashreplace").decode("utf-8")


#: C0（保留制表符与换行）与 C1 控制字符。与 ``display._CONTROL_CHARS``
#: 同源：平台文本里的 ESC / OSC / CSI 会改写终端标题、伪造可点击链接或
#: 清屏（Issue #2245）；digest 日报与 chat / job 导出产物不经 Rich 终端
#: 出口，文档直出与导出文件同样会带着原始控制字符落盘（Issue #3618）。
#: 内核放在 services 层是因为 ``display`` 反向依赖 ``output`` / services，
#: 终端与文档两类出口必须共用同一份剥离口径。
_CONTROL_CHARS = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")


def strip_control(value: str) -> str:
	"""剥离终端控制字符，保留制表符与换行（描述类字段需要多行渲染）。

	不经 Rich markup 的出口（``click.echo`` 菜单、文档直出、导出文件）都用
	它清洗外部文本。CSV 单元格须逐格先过这里再进公式防护：ESC 打头的
	公式剥掉前导控制字符后不再被前缀判定跳过（Issue #3618）。整份 CSV 文本
	不要过这里，会破坏 csv 模块按 CRLF 写行与 CR 单元格清理的既有契约
	（Issue #2459）。
	"""
	return _CONTROL_CHARS.sub("", value)


def write_text_atomic(
	path: str | os.PathLike[str],
	body: str,
	*,
	encoding: str = "utf-8",
	newline: str | None = None,
) -> Path:
	"""原子替换写入文本文件；失败时保留原文件，不留下临时文件。"""
	from boss_agent_cli.services.private_files import ensure_private_directory, normalize_private_path

	target = normalize_private_path(Path(path))
	refuse_non_regular_target(target)
	ensure_private_directory(target.parent)
	temporary: Path | None = None
	try:
		# 与 json_files 同口径：临时名不含目标文件名，避免长文件名的 ENAMETOOLONG
		# （Issue #1985）。
		fd, temporary_name = tempfile.mkstemp(prefix=".boss-text-", dir=target.parent)
		temporary = Path(temporary_name)
		# 与 json_files 同口径：孤立代理字符无法按 UTF-8 编码，严格模式会让
		# 导出在写盘时抛 UnicodeEncodeError、命令丢掉信封（Issue #1294）。
		# backslashreplace 写出 ``\udcff`` 字面转义，导出文件仍可正常打开。
		with os.fdopen(fd, "w", encoding=encoding, newline=newline, errors="backslashreplace") as handle:
			handle.write(body)
			handle.flush()
			os.fsync(handle.fileno())
		refuse_non_regular_target(target)
		os.replace(temporary, target)
	except OSError as error:
		# fd 级写入（write / flush / fsync）失败的异常没有 filename：补上目标路径，
		# 调用方才会把它归成本地文件错误，而不是一次值得重试的网络异常
		# （与 file_lock._acquire 同口径，Issue #1400）。
		if error.filename is None:
			error.filename = str(target)
		raise
	finally:
		if temporary is not None:
			try:
				temporary.unlink(missing_ok=True)
			except OSError:
				# 清理是 best-effort：失败不能覆盖提交阶段的主错误，
				# 也不能让已经成功的原子写入被报成失败（Issue #3163）。
				pass
	return target
