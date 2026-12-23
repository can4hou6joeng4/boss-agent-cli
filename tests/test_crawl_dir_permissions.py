"""crawl 采集目录树的本地权限：只有当前用户可读（Issue #3601）。

`crawl/chrome-profile/` 承载 boss login 播种的登录态（Default/Cookies 里的 wt2 /
bst / zp_at 等加密 token），`crawl/runs/<id>/jobs.*` 是采集产物；两者原先跟随
umask 落成 0755 / 0644。这里断言新建目录收紧到 0700、产物文件 0600，且已存在的
目录不被重新 chmod——与 cache/、resumes/、ai/、auth/ 同口径。
"""

import os
import sys
import types
from pathlib import Path

import pytest

from boss_agent_cli.crawler.exporter import write_run_outputs
from boss_agent_cli.crawler.transport import DrissionCrawlerSession

pytestmark = pytest.mark.skipif(os.name == "nt", reason="Windows chmod 不表达 POSIX 权限位")


def _mode(path) -> int:
	return os.stat(path).st_mode & 0o777


# ── chrome-profile（transport.open）────────────────────────────


def _stub_drission(monkeypatch) -> None:
	"""注入一个最小 DrissionPage 替身，让 open() 能离线跑完目录创建而不启动浏览器。"""
	class Options:
		def set_local_port(self, *args, **kwargs) -> None:
			pass

		def set_user_data_path(self, *args, **kwargs) -> None:
			pass

		def set_browser_path(self, *args, **kwargs) -> None:
			pass

		def set_user_agent(self, *args, **kwargs) -> None:
			pass

		def existing_only(self, *args, **kwargs) -> None:
			pass

	class Listener:
		def start(self, *args, **kwargs) -> None:
			pass

	class Page:
		url = "about:blank"
		html = ""

		def __init__(self) -> None:
			self.listen = Listener()

		def run_cdp(self, *args, **kwargs) -> None:
			pass

		def get(self, *args, **kwargs) -> None:
			pass

	monkeypatch.setitem(
		sys.modules,
		"DrissionPage",
		types.SimpleNamespace(ChromiumOptions=Options, ChromiumPage=lambda options: Page()),
	)


def _open_session(monkeypatch, profile_path: Path, port: int) -> None:
	_stub_drission(monkeypatch)
	session = DrissionCrawlerSession(
		profile_path=profile_path,
		chrome_path=None,
		cdp_port=port,
		hook_profile="none",
		hook_dir=None,
	)
	session.open()


def test_new_chrome_profile_and_parents_are_private(monkeypatch, tmp_path):
	"""新建的 crawl/chrome-profile 及其父链收紧到 0700：承载 boss 登录 Cookie，
	不能让同机其他用户读取。data_dir 本身是调用方已存在的目录，保持原样。"""
	os.umask(0o022)
	data_dir = tmp_path / "boss-data"
	data_dir.mkdir()
	os.chmod(data_dir, 0o755)

	_open_session(monkeypatch, data_dir / "crawl" / "chrome-profile", 9333)

	assert _mode(data_dir / "crawl") == 0o700
	assert _mode(data_dir / "crawl" / "chrome-profile") == 0o700
	# 已存在的 data_dir 是调用方的目录，不重新收紧（与 cache/resumes 一致）。
	assert _mode(data_dir) == 0o755


def test_existing_loose_chrome_profile_is_left_alone(monkeypatch, tmp_path):
	"""已存在的 profile 目录不被重新 chmod：ensure_private_directory 只管新建，
	重新收紧会破坏调用方显式锁定的权限（与 resumes/、cache/ 目录同口径）。"""
	os.umask(0o022)
	crawl = tmp_path / "crawl"
	(crawl / "chrome-profile").mkdir(parents=True)
	os.chmod(crawl, 0o755)
	os.chmod(crawl / "chrome-profile", 0o755)

	_open_session(monkeypatch, crawl / "chrome-profile", 9334)

	assert _mode(crawl) == 0o755
	assert _mode(crawl / "chrome-profile") == 0o755


# ── 采集产物（exporter.write_run_outputs）─────────────────────


def _job() -> dict[str, str]:
	return {"title": "AI 工程师", "salary": "20-30K", "city": "杭州"}


def test_new_runs_dir_and_artifacts_are_private(tmp_path):
	"""新建的 crawl/runs/<id> 及产物收紧到 0700 / 0600：产物含公司、薪资、地址、
	职位描述等 PII，不能让同机其他用户读取。"""
	os.umask(0o022)
	data_dir = tmp_path / "boss-data"
	data_dir.mkdir()
	os.chmod(data_dir, 0o755)
	run_dir = data_dir / "crawl" / "runs" / "run1"

	write_run_outputs(run_dir, [_job()])

	assert _mode(data_dir / "crawl") == 0o700
	assert _mode(data_dir / "crawl" / "runs") == 0o700
	assert _mode(run_dir) == 0o700
	for name in ("jobs.json", "jobs.csv", "jobs.xlsx"):
		assert _mode(run_dir / name) == 0o600
	# 已存在的 data_dir 保持原样。
	assert _mode(data_dir) == 0o755


def test_existing_loose_run_dir_is_left_alone(tmp_path):
	"""已存在的输出目录不被重新 chmod：只收紧本次新建的目录（与 cache/resumes 一致）。"""
	os.umask(0o022)
	run_dir = tmp_path / "runs" / "run1"
	run_dir.mkdir(parents=True)
	os.chmod(run_dir, 0o755)

	write_run_outputs(run_dir, [_job()])

	assert _mode(run_dir) == 0o755
	# 产物文件仍收紧到 0600：产物是本程序写入的私有数据。
	for name in ("jobs.json", "jobs.csv", "jobs.xlsx"):
		assert _mode(run_dir / name) == 0o600
