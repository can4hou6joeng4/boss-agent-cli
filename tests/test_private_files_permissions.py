"""数据目录与 AI 密钥文件的本地权限：只有当前用户可读。

`auth/` 的同类收紧见 `test_token_store_permissions.py`；这里覆盖数据根目录
与 `AIConfigStore`（ai/ 目录、api_key.enc、auth/salt）。
"""

import os
import stat
from datetime import datetime, timezone

import pytest

from boss_agent_cli.automation.models import AutomationEvent
from boss_agent_cli.automation.storage import AutomationStore
from boss_agent_cli.ai.config import AIConfigStore
from boss_agent_cli.ai.local_models import import_local_model
from boss_agent_cli.main import _resolve_data_dir
from boss_agent_cli.cache.store import CacheStore
from boss_agent_cli.resume.store import ResumeStore
from boss_agent_cli.services.private_files import chmod_best_effort, tighten_private_directory

pytestmark = pytest.mark.skipif(os.name == "nt", reason="Windows chmod 不表达 POSIX 权限位")


def _mode(path) -> int:
	return stat.S_IMODE(os.lstat(path).st_mode)


@pytest.fixture
def set_umask():
	old = os.umask(0o022)
	try:
		yield
	finally:
		os.umask(old)


# ── 数据根目录 ─────────────────────────────────────────────


def test_new_data_dir_is_private(tmp_path):
	data_dir = _resolve_data_dir(str(tmp_path / "jobs" / "boss-data"))

	assert data_dir.is_dir()
	assert _mode(data_dir) == 0o700


@pytest.mark.parametrize("mask", [0o000, 0o022], ids=["umask000", "umask022"])
def test_new_data_dir_tightens_created_ancestors(tmp_path, set_umask, mask):
	"""新建的数据目录链不能留下 0755 的中间层。"""
	os.umask(mask)
	data_dir = _resolve_data_dir(str(tmp_path / "jobs" / "nested" / "boss-data"))

	assert _mode(tmp_path / "jobs") == 0o700
	assert _mode(tmp_path / "jobs" / "nested") == 0o700
	assert _mode(data_dir) == 0o700


def test_symlinked_data_dir_does_not_chmod_external_target(tmp_path):
	"""用户显式把 --data-dir 指向符号链接时不得改外部目录权限。"""
	target = tmp_path / "external"
	target.mkdir()
	os.chmod(target, 0o755)
	link = tmp_path / "data-link"
	link.symlink_to(target, target_is_directory=True)

	assert _resolve_data_dir(str(link)) == link
	assert _mode(target) == 0o755


def test_data_dir_through_symlinked_ancestor_keeps_source_permissions(tmp_path):
	"""中间组件是符号链接时，只收紧目标下新建的目录，不改外部已有祖先。"""
	external = tmp_path / "external"
	external.mkdir()
	os.chmod(external, 0o755)
	alias = tmp_path / "alias"
	alias.symlink_to(external, target_is_directory=True)

	data_dir = _resolve_data_dir(str(alias / "jobs" / "boss-data"))

	assert data_dir == alias / "jobs" / "boss-data"
	assert alias.is_symlink()
	assert _mode(external) == 0o755
	assert _mode(external / "jobs") == 0o700
	assert _mode(external / "jobs" / "boss-data") == 0o700


def test_existing_ancestor_permissions_are_left_alone(tmp_path):
	"""已存在的调用方祖先目录保持原样式，不能因为创建子目录被收紧。"""
	parent = tmp_path / "parent"
	parent.mkdir()
	os.chmod(parent, 0o755)

	data_dir = _resolve_data_dir(str(parent / "data"))

	assert _mode(parent) == 0o755
	assert _mode(data_dir) == 0o700


def test_existing_loose_data_dir_is_tightened(tmp_path):
	"""历史安装的 ~/.boss-agent 可能是 0755；启动时尽力收紧。"""
	data_dir = tmp_path / "boss-data"
	data_dir.mkdir()
	os.chmod(data_dir, 0o755)

	assert _resolve_data_dir(str(data_dir)) == data_dir
	assert _mode(data_dir) == 0o700


def test_world_writable_data_dir_is_left_alone(tmp_path):
	"""--data-dir /tmp 这类共享目录不是本程序的数据目录，收紧会破坏其他进程。"""
	shared = tmp_path / "shared"
	shared.mkdir()
	os.chmod(shared, 0o777)

	tighten_private_directory(shared)

	assert _mode(shared) == 0o777


def test_read_only_data_dir_is_left_alone(tmp_path):
	"""只读目录是用户的显式选择；收紧会恢复写权限并掩盖本该报的本地 IO 错误。"""
	frozen = tmp_path / "frozen"
	frozen.mkdir()
	os.chmod(frozen, 0o500)
	try:
		tighten_private_directory(frozen)
		assert _mode(frozen) == 0o500
	finally:
		os.chmod(frozen, 0o700)


def test_tighten_tolerates_chmod_failure(tmp_path, monkeypatch):
	"""不支持 chmod 的挂载点（网络盘、部分容器卷）不能阻断启动。"""
	data_dir = tmp_path / "boss-data"
	data_dir.mkdir()
	os.chmod(data_dir, 0o755)

	def _raise(_path, _mode):
		raise PermissionError("chmod not supported")

	monkeypatch.setattr(os, "chmod", _raise)
	chmod_best_effort(data_dir, 0o700)
	tighten_private_directory(data_dir)

	assert _mode(data_dir) == 0o755


# ── AI 密钥 ────────────────────────────────────────────────


def test_ai_key_files_are_private(tmp_path, monkeypatch):
	monkeypatch.setenv("BOSS_AGENT_MACHINE_ID", "test-machine")
	store = AIConfigStore(tmp_path)

	store.save_api_key("sk-test-not-real")

	assert _mode(tmp_path / "ai") == 0o700
	assert _mode(tmp_path / "ai" / "api_key.enc") == 0o600
	assert _mode(tmp_path / "auth") == 0o700
	assert _mode(tmp_path / "auth" / "salt") == 0o600
	assert store.get_api_key() == "sk-test-not-real"


@pytest.mark.parametrize("mask", [0o000, 0o022], ids=["umask000", "umask022"])
def test_ai_store_tightens_created_parent_chain(tmp_path, monkeypatch, set_umask, mask):
	"""AIConfigStore 首次落在嵌套路径时，新建的每一级目录都必须私有。"""
	monkeypatch.setenv("BOSS_AGENT_MACHINE_ID", "test-machine")
	os.umask(mask)
	AIConfigStore(tmp_path / "nested" / "data")

	assert _mode(tmp_path / "nested") == 0o700
	assert _mode(tmp_path / "nested" / "data") == 0o700
	assert _mode(tmp_path / "nested" / "data" / "ai") == 0o700


def test_ai_store_symlinked_ai_dir_does_not_chmod_external_target(tmp_path, monkeypatch):
	"""AI 目录是符号链接时不得把外部目录改成 0700。"""
	monkeypatch.setenv("BOSS_AGENT_MACHINE_ID", "test-machine")
	target = tmp_path / "external-ai"
	target.mkdir()
	os.chmod(target, 0o755)
	ai_dir = tmp_path / "ai"
	ai_dir.symlink_to(target, target_is_directory=True)

	AIConfigStore(tmp_path)

	assert _mode(target) == 0o755


def test_ai_store_through_symlinked_ancestor_keeps_legacy_ancestor(tmp_path, monkeypatch):
	"""经符号链接祖先创建 ai/ 时，不改外部既有祖先，只收紧新建目录。"""
	monkeypatch.setenv("BOSS_AGENT_MACHINE_ID", "test-machine")
	external = tmp_path / "external"
	external.mkdir()
	os.chmod(external, 0o755)
	alias = tmp_path / "alias"
	alias.symlink_to(external, target_is_directory=True)

	AIConfigStore(alias)

	assert alias.is_symlink()
	assert _mode(external) == 0o755
	assert _mode(external / "ai") == 0o700


def test_existing_loose_ai_key_files_are_tightened(tmp_path, monkeypatch):
	monkeypatch.setenv("BOSS_AGENT_MACHINE_ID", "test-machine")
	AIConfigStore(tmp_path).save_api_key("sk-test-not-real")
	os.chmod(tmp_path / "ai", 0o755)
	os.chmod(tmp_path / "ai" / "api_key.enc", 0o644)
	os.chmod(tmp_path / "auth", 0o755)
	os.chmod(tmp_path / "auth" / "salt", 0o644)

	reopened = AIConfigStore(tmp_path)

	assert _mode(tmp_path / "ai") == 0o700
	assert _mode(tmp_path / "ai" / "api_key.enc") == 0o600
	assert _mode(tmp_path / "auth" / "salt") == 0o600
	assert reopened.get_api_key() == "sk-test-not-real"


# ── 简历目录 ──────────────────────────────────────────────


def test_new_resumes_dir_is_private(tmp_path):
	"""简历目录的文件名含候选人 / 简历名（PII）：新建目录必须收紧到 0700，
	与 ai/、auth/ 同口径，不能让同机其他用户枚举到有哪些简历。"""
	ResumeStore(tmp_path / "resumes")

	assert _mode(tmp_path / "resumes") == 0o700


def test_existing_resumes_dir_permissions_are_left_alone(tmp_path):
	"""已存在的 resumes/ 不被重新收紧：调用方可能有意把它锁成不可读 / 只写
	（运维收紧，或测试用 0o300 模拟不可读目录），ensure_private_directory 只
	管新建，重新放宽读权限会破坏这种显式选择。"""
	resumes = tmp_path / "resumes"
	resumes.mkdir()
	os.chmod(resumes, 0o755)

	ResumeStore(resumes)

	# 已存在的目录权限保持原样（不收紧也不放宽）。
	assert _mode(resumes) == 0o755

# ── 缓存库 ────────────────────────────────────────────────


def test_new_cache_dir_and_db_are_private(tmp_path):
	"""缓存库装候选池姓名 / 公司、简历关联等 PII：cache/ 目录与库文件必须收紧到
	0700 / 0600，与 ai/、auth/、resumes/ 同口径，不能让同机其他用户读到候选人数据。"""
	CacheStore(tmp_path / "cache" / "boss_agent.db")

	assert _mode(tmp_path / "cache") == 0o700
	assert _mode(tmp_path / "cache" / "boss_agent.db") == 0o600


def test_existing_loose_cache_db_is_tightened_dir_left_alone(tmp_path):
	"""库文件本身按 0600 收紧（与 auth/session.enc 同口径）；但已存在的 cache/ 目录
	不被重新收紧——和 resumes/ 一致，避免破坏调用方有意锁定的目录。"""
	cache = tmp_path / "cache"
	cache.mkdir()
	db = cache / "boss_agent.db"
	db.write_text("", encoding="utf-8")
	os.chmod(cache, 0o755)
	os.chmod(db, 0o644)

	CacheStore(db)

	# 库文件被收紧；已存在目录保持原样。
	assert _mode(db) == 0o600
	assert _mode(cache) == 0o755


# ── automation 目录（候选人昵称与动作审计，Issue #3610）──────────


def _automation_event() -> AutomationEvent:
	return AutomationEvent(
		ts=datetime.now(timezone.utc).isoformat(),
		platform="zhipin",
		role="后端工程师",
		candidate_key="候选人昵称",
		action="greet",
		status="AUTO_EXECUTED",
		confidence=0.9,
		reason="测试事件",
	)


def test_new_automation_dir_and_jsonl_are_private(tmp_path, set_umask):
	"""automation/ 含候选人昵称与动作审计日志：目录 0700、首建 JSONL 0600，
	与 auth/、resumes/ 同口径，不能让同机其他用户读到候选人数据。"""
	store = AutomationStore(tmp_path / "data")

	store.append_event(_automation_event())

	assert _mode(tmp_path / "data" / "automation") == 0o700
	assert _mode(tmp_path / "data" / "automation" / "archive") == 0o700
	assert _mode(tmp_path / "data" / "automation" / "action-log.jsonl") == 0o600


def test_new_interview_leads_csv_is_private(tmp_path, set_umask):
	"""interview-leads.csv 首行即候选人昵称（PII）：首建走 mkstemp 已是 0600，
	断言防回归。"""
	store = AutomationStore(tmp_path / "data")

	assert store.append_interview_lead("候选人昵称", "2026-12-24 10:00", "测试") is True

	assert _mode(tmp_path / "data" / "automation" / "interview-leads.csv") == 0o600


def test_existing_loose_automation_dir_and_jsonl_are_left_alone(tmp_path, set_umask):
	"""已存在的 automation/ 目录与旧 JSONL 不追溯收紧：调用方可能有意设置权限，
	「只管新建」是 Issue #3610 明确接受的取舍。"""
	data_dir = tmp_path / "data"
	automation = data_dir / "automation"
	automation.mkdir(parents=True)
	jsonl = automation / "action-log.jsonl"
	jsonl.write_text("", encoding="utf-8")
	os.chmod(automation, 0o755)
	os.chmod(jsonl, 0o644)

	store = AutomationStore(data_dir)
	store.append_event(_automation_event())

	assert _mode(automation) == 0o755
	assert _mode(jsonl) == 0o644


# ── models 目录（模型 manifest 与配置，Issue #3610）──────────────


def test_new_models_dir_is_private(tmp_path, set_umask):
	"""models/ 与数据目录其余部分同口径：新建时收紧到 0700。"""
	source = tmp_path / "model.bin"
	source.write_bytes(b"weights")

	import_local_model(tmp_path / "data", source, "qwen-local")

	assert _mode(tmp_path / "data" / "models") == 0o700
	assert _mode(tmp_path / "data" / "models" / "qwen-local") == 0o700


def test_existing_loose_models_dir_is_left_alone(tmp_path, set_umask):
	"""已存在的 models/ 目录不被重新收紧：与 resumes/、cache/ 一致的
	「只管新建」口径。"""
	data_dir = tmp_path / "data"
	models = data_dir / "models"
	models.mkdir(parents=True)
	os.chmod(models, 0o755)
	source = tmp_path / "model.bin"
	source.write_bytes(b"weights")

	import_local_model(data_dir, source, "qwen-local")

	assert _mode(models) == 0o755
