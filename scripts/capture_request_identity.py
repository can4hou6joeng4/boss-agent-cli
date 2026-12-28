#!/usr/bin/env python3
"""Capture the request identity BOSS 直聘's own pages present.

The httpx channel and the browser channel must look like the same client. This
script records what the real page actually sends (full header values, request
bodies, statuses) so that claim can be checked against evidence instead of
assumed.

使用前置：
  1. 以远程调试端口启动 Chrome，例如
     "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" \\
       --remote-debugging-port=9222 \\
       --user-data-dir="$HOME/.boss-agent/cdp-chrome-profile"
  2. 在该 Chrome 中扫码登录 BOSS 直聘

跑脚本：
  uv run python scripts/capture_request_identity.py --query Python --city 101280100
  uv run python scripts/capture_request_identity.py --url "https://www.zhipin.com/web/geek/recommend"

输出是完整原始记录（含 Cookie 头与响应体），只能写进 .gitignore 覆盖的目录，
不要提交，也不要把内容贴进 issue 或 PR。
"""

from __future__ import annotations

import argparse
import json
import os
import secrets
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

_DEFAULT_CDP_URL = "http://localhost:9222"
_DEFAULT_OUTPUT = ".capture/request-identity.json"
_SEARCH_URL_TPL = "https://www.zhipin.com/web/geek/jobs?query={query}&city={city}"


class OutputPathRejected(ValueError):
	"""输出路径不受约束时拒绝：报告含 Cookie/请求头，不能落到可被提交的路径。"""


class OutputPathUnsafe(OSError):
	"""路径在预检后发生变化，或目标不是可安全替换的普通文件。"""


def _is_within(path: Path, parent: Path) -> bool:
	try:
		path.relative_to(parent)
		return True
	except ValueError:
		return False


def _repo_root() -> Path | None:
	try:
		result = subprocess.run(
			["git", "rev-parse", "--show-toplevel"],
			capture_output=True,
			text=True,
			timeout=10,
			check=False,
		)
	except (OSError, subprocess.SubprocessError):
		return None
	if result.returncode != 0 or not result.stdout.strip():
		return None
	return Path(result.stdout.strip()).resolve()


def _git_check_ignored(repo_root: Path, target: Path) -> bool:
	try:
		result = subprocess.run(
			["git", "check-ignore", "-q", "--", str(target)],
			cwd=repo_root,
			capture_output=True,
			timeout=10,
			check=False,
		)
	except (OSError, subprocess.SubprocessError):
		return False
	return result.returncode == 0


def _validate_output_path(raw: str) -> Path:
	"""输出必须落在 `.capture/`、系统临时目录，或被 `.gitignore` 覆盖的路径。

	该脚本记录完整 Cookie、请求头与响应体，绝不会提交；把 `--output` 限死在
	可忽略位置，避免一次误操作把敏感抓包写到仓库里的受跟踪文件上；符号链接目标
	或允许边界内的符号链接父目录同样拒绝。
	"""
	target = Path(raw).expanduser()
	absolute = target if target.is_absolute() else Path.cwd() / target
	try:
		mode = absolute.lstat().st_mode
	except FileNotFoundError:
		pass
	except OSError as exc:
		raise OutputPathRejected(f"INVALID_PARAM: 无法检查 --output 路径：{raw}") from exc
	else:
		if stat.S_ISLNK(mode):
			raise OutputPathRejected(f"INVALID_PARAM: --output 不能是符号链接：{raw}")
		if stat.S_ISDIR(mode):
			raise OutputPathRejected(f"INVALID_PARAM: --output 不能是目录：{raw}")
		if not stat.S_ISREG(mode):
			raise OutputPathRejected(f"INVALID_PARAM: --output 必须是普通文件：{raw}")
	try:
		resolved = absolute.resolve()
	except (OSError, RuntimeError) as exc:
		raise OutputPathRejected(f"INVALID_PARAM: 无法解析 --output 路径：{raw}") from exc
	temp_root = Path(tempfile.gettempdir()).resolve()
	cwd = Path.cwd().resolve()
	cwd_capture = (cwd / ".capture").resolve()
	if _is_within(resolved, temp_root):
		allowed_root = temp_root
	elif _is_within(resolved, cwd_capture):
		allowed_root = cwd_capture
	else:
		repo_root = _repo_root()
		repo_capture = (repo_root / ".capture").resolve() if repo_root is not None else None
		if repo_capture is not None and _is_within(resolved, repo_capture):
			allowed_root = repo_capture
		elif repo_root is not None and _git_check_ignored(repo_root, resolved):
			allowed_root = repo_root
		else:
			raise OutputPathRejected(
				f"INVALID_PARAM: --output 必须位于 .capture/ 或系统临时目录，或被 .gitignore 覆盖：{raw}"
			)
	_check_no_symlink_parent(
		absolute.parent,
		raw,
		OutputPathRejected,
		prefix="INVALID_PARAM: ",
		resolved_root=allowed_root,
	)
	return resolved


def _check_no_symlink_parent(
	parent: Path,
	raw: str,
	error_type: type[Exception],
	*,
	prefix: str = "",
	resolved_root: Path | None = None,
) -> None:
	"""Walk existing canonical parents and reject a symlink anywhere in the path."""
	link_parent = parent
	try:
		root_boundary = resolved_root.resolve() if resolved_root is not None else None
	except (OSError, RuntimeError) as exc:
		raise error_type(f"{prefix}无法解析 --output 允许边界：{raw}") from exc
	while True:
		if root_boundary is not None:
			try:
				resolved_parent = link_parent.resolve()
			except (OSError, RuntimeError) as exc:
				raise error_type(f"{prefix}无法解析 --output 父目录：{raw}") from exc
			try:
				resolved_parent.relative_to(root_boundary)
			except ValueError:
				break
		try:
			mode = link_parent.lstat().st_mode
		except (FileNotFoundError, NotADirectoryError):
			pass
		except OSError as exc:
			raise error_type(f"{prefix}无法检查 --output 父目录：{raw}") from exc
		else:
			if stat.S_ISLNK(mode):
				raise error_type(f"{prefix}--output 父目录不能是符号链接：{raw}")
		if link_parent.parent == link_parent:
			break
		link_parent = link_parent.parent


def _validate_write_target(output_path: Path) -> Path:
	"""Re-check the output target immediately before writing and reject symlinks."""
	try:
		checked = _validate_output_path(str(output_path))
	except (OSError, OutputPathRejected, RuntimeError) as exc:
		raise OutputPathUnsafe(f"输出路径不再符合边界约束：{exc}") from exc
	try:
		resolved = output_path.resolve()
	except (OSError, RuntimeError) as exc:
		raise OutputPathUnsafe(f"无法解析输出路径：{exc}") from exc
	if checked != resolved:
		raise OutputPathUnsafe("输出路径在预检后发生了变化")
	try:
		mode = output_path.lstat().st_mode
	except FileNotFoundError:
		pass
	except OSError as exc:
		raise OutputPathUnsafe(f"无法检查输出路径：{exc}") from exc
	else:
		if stat.S_ISLNK(mode):
			raise OutputPathUnsafe("目标路径不能是符号链接")
		if not stat.S_ISREG(mode):
			raise OutputPathUnsafe("目标路径必须是普通文件")
	return checked


def _open_directory_no_follow(path: Path) -> int:
	"""Open an absolute directory from root without following any symlink component."""
	flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0)
	parts = path.parts
	if path.is_absolute() and parts and parts[0] == os.sep:
		fd = os.open(os.sep, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
		parts = parts[1:]
	else:
		fd = os.open(".", os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
	try:
		for part in parts:
			next_fd = os.open(part, flags, dir_fd=fd)
			os.close(fd)
			fd = next_fd
	except OSError as exc:
		os.close(fd)
		raise OutputPathUnsafe(f"输出父目录不能包含符号链接或无法打开：{path}") from exc
	return fd


def _write_private_output(output_path: Path, payload: str) -> None:
	"""Atomically write a private transcript without following path symlinks."""
	target = _validate_write_target(output_path)
	parent = target.parent
	parent.mkdir(parents=True, exist_ok=True)
	_validate_write_target(target)
	tmp_name = f".{target.name[:32]}.capture-{os.getpid()}-{secrets.token_hex(8)}.tmp"
	parent_fd: int | None = None
	tmp_created = False
	fd = -1
	try:
		dir_fd_supported = (
			hasattr(os, "O_NOFOLLOW")
			and os.open in os.supports_dir_fd
			and os.unlink in os.supports_dir_fd
			and os.rename in os.supports_dir_fd
		)
		if dir_fd_supported:
			parent_fd = _open_directory_no_follow(parent)
			before = parent.lstat()
			if stat.S_ISLNK(before.st_mode) or not stat.S_ISDIR(before.st_mode):
				raise OutputPathUnsafe("输出父目录已不是普通目录")
			opened = os.fstat(parent_fd)
			if (before.st_dev, before.st_ino) != (opened.st_dev, opened.st_ino):
				raise OutputPathUnsafe("输出父目录已发生变化")
			fd = os.open(
				tmp_name,
				os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0),
				0o600,
				dir_fd=parent_fd,
			)
			tmp_created = True
		else:
			tmp_path = parent / tmp_name
			fd = os.open(
				tmp_path,
				os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0),
				0o600,
			)
			tmp_created = True
		try:
			_validate_write_target(target)
			if hasattr(os, "fchmod"):
				os.fchmod(fd, 0o600)
			with os.fdopen(fd, "w", encoding="utf-8") as handle:
				fd = -1
				handle.write(payload)
				handle.flush()
				os.fsync(handle.fileno())
			_validate_write_target(target)
			if parent_fd is not None:
				os.replace(tmp_name, target.name, src_dir_fd=parent_fd, dst_dir_fd=parent_fd)
			else:
				os.replace(parent / tmp_name, target)
		finally:
			if fd >= 0:
				os.close(fd)
	finally:
		if tmp_created:
			try:
				if parent_fd is not None:
					os.unlink(tmp_name, dir_fd=parent_fd)
				else:
					(parent / tmp_name).unlink()
			except (FileNotFoundError, OSError):
				pass
		if parent_fd is not None:
			os.close(parent_fd)


def _is_boss_url(url: str) -> bool:
	"""按 host 判断，而不是子串匹配。

	`"zhipin.com" in url` 会把 `https://evil.example/?zhipin.com` 也当成目标站点
	（CodeQL 的 py/incomplete-url-substring-sanitization）。这里显式解析 host。
	"""
	try:
		host = urlsplit(url or "").hostname or ""
	except ValueError:
		return False
	host = host.lower()
	return host == "zhipin.com" or host.endswith(".zhipin.com")


def _find_boss_page(context: Any) -> Any:
	for page in context.pages:
		if _is_boss_url(page.url):
			return page
	raise SystemExit("当前 context 里没有 zhipin.com 页面，请先在 Chrome 中打开并登录")


def _serialize_headers(request: Any) -> dict[str, str]:
	"""Return headers without issuing a CDP round trip.

	Calling ``request.all_headers()`` from inside an event handler re-enters the
	connection for every request and stalls the page, which suppresses the very
	XHRs this script is trying to record. Only ``request.headers`` (a snapshot
	already carried by the event) is read here.
	"""
	try:
		return {str(k): str(v) for k, v in (request.headers or {}).items()}
	except Exception as exc:  # pragma: no cover - depends on live CDP state
		return {"__header_read_error__": f"{type(exc).__name__}: {exc}"}


def _capture(
	*, cdp_url: str, target_url: str, settle_seconds: float, max_body_bytes: int
) -> dict[str, Any]:
	try:
		from patchright.sync_api import sync_playwright
	except ImportError as exc:  # pragma: no cover - optional extra
		raise SystemExit(f"需要 patchright：{exc}") from exc

	records: list[dict[str, Any]] = []
	bodies: dict[str, str] = {}

	with sync_playwright() as pw:
		try:
			browser = pw.chromium.connect_over_cdp(cdp_url)
		except Exception as exc:
			raise SystemExit(f"无法连接 CDP Chrome ({cdp_url}): {exc}") from exc

		context = browser.contexts[0] if browser.contexts else browser.new_context()
		page = _find_boss_page(context)

		tracked: list[Any] = []

		def on_request(request: Any) -> None:
			if "/wapi/" in request.url:
				tracked.append(request)
			entry: dict[str, Any] = {
				"kind": "request",
				"url": request.url,
				"method": request.method,
				"resource_type": request.resource_type,
				"headers": _serialize_headers(request),
				"post_data": request.post_data,
				"timestamp": request.timing.get("startTime") if request.timing else None,
			}
			records.append(entry)

		def on_response(response: Any) -> None:
			entry: dict[str, Any] = {
				"kind": "response",
				"url": response.url,
				"status": response.status,
				"headers": dict(response.headers) if response.headers else {},
			}
			records.append(entry)
			if response.request.resource_type not in {"xhr", "fetch"} or response.status != 200:
				return
			try:
				bodies[response.url] = response.text()[:max_body_bytes]
			except Exception as exc:  # pragma: no cover - depends on live CDP state
				bodies[response.url] = f"<read_error {type(exc).__name__}: {exc}>"

		page.on("request", on_request)
		page.on("response", on_response)

		page.goto(target_url, wait_until="domcontentloaded", timeout=30000)
		time.sleep(settle_seconds)

		final_url = page.url

		# 业务请求的完整 header（含浏览器网络栈补的 Accept-Language / Sec-Fetch-*）
		# 只能在事件处理器之外读取。
		full_headers: dict[str, dict[str, str]] = {}
		post_data: dict[str, Any] = {}
		for request in tracked:
			try:
				full_headers[request.url] = dict(request.all_headers())
				post_data[request.url] = request.post_data
			except Exception as exc:  # pragma: no cover - depends on live CDP state
				full_headers[request.url] = {"__header_read_error__": f"{type(exc).__name__}: {exc}"}

	return {
		"cdp_url": cdp_url,
		"requested_url": target_url,
		"final_url": final_url,
		"captured_at_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
		"record_count": len(records),
		"records": records,
		"business_full_headers": full_headers,
		"business_post_data": post_data,
		"xhr_bodies": bodies,
	}


def main(argv: list[str] | None = None) -> int:
	parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
	parser.add_argument("--cdp-url", default=_DEFAULT_CDP_URL)
	parser.add_argument("--url", help="直接指定要访问的页面 URL")
	parser.add_argument("--query", default="Python", help="搜索关键词（未指定 --url 时使用）")
	parser.add_argument("--city", default="101280100", help="城市编码（未指定 --url 时使用）")
	parser.add_argument("--settle-seconds", type=float, default=25.0)
	parser.add_argument("--max-body-bytes", type=int, default=200_000)
	parser.add_argument("--output", default=_DEFAULT_OUTPUT)
	args = parser.parse_args(argv)

	try:
		output_path = _validate_output_path(args.output)
	except OutputPathRejected as exc:
		print(str(exc), file=sys.stderr)
		return 2

	target_url = args.url or _SEARCH_URL_TPL.format(query=args.query, city=args.city)
	report = _capture(
		cdp_url=args.cdp_url,
		target_url=target_url,
		settle_seconds=args.settle_seconds,
		max_body_bytes=args.max_body_bytes,
	)

	payload = json.dumps(report, ensure_ascii=False, indent=2)
	try:
		_write_private_output(output_path, payload)
	except (OutputPathUnsafe, OSError) as exc:
		print(f"INVALID_PARAM: 无法安全写入 --output：{exc}", file=sys.stderr)
		return 2

	business = [r for r in report["records"] if r["kind"] == "response" and "/wapi/" in r["url"]]
	print(json.dumps({
		"output": str(output_path),
		"final_url": report["final_url"],
		"records": report["record_count"],
		"business_responses": [
			{"url": r["url"].split("?")[0], "status": r["status"]} for r in business[:20]
		],
	}, ensure_ascii=False, indent=2))
	if "verify" in report["final_url"] or "403" in report["final_url"]:
		print("警告：落到了安全验证/限制页", file=sys.stderr)
	return 0


if __name__ == "__main__":
	raise SystemExit(main())
