"""clean 命令测试 — 覆盖缓存清理的各种场景。"""

import json
import os
import shlex
import sqlite3
import time
from pathlib import Path

import pytest
from click.testing import CliRunner

from boss_agent_cli.commands.clean import _format_size, _human_bytes
from boss_agent_cli.main import cli


def _invoke(*args, tmp_path=None):
	runner = CliRunner()
	cli_args = []
	if tmp_path is not None:
		cli_args.extend(["--data-dir", str(tmp_path)])
	cli_args.extend(args)
	result = runner.invoke(cli, cli_args)
	return result.exit_code, json.loads(result.output) if result.output.strip() else None


def _setup_db(tmp_path, *, expired_search=0, fresh_search=0, greets=0, recruiter_greets=0, applies=0, locations=0, job_descs=0):
	"""在临时目录中创建测试数据库。"""
	db_dir = tmp_path / "cache"
	db_dir.mkdir(parents=True, exist_ok=True)
	db_path = db_dir / "boss_agent.db"
	conn = sqlite3.connect(str(db_path))
	conn.executescript("""
		CREATE TABLE IF NOT EXISTS search_cache (cache_key TEXT PRIMARY KEY, response TEXT NOT NULL, created_at REAL NOT NULL);
		CREATE TABLE IF NOT EXISTS greet_records (security_id TEXT PRIMARY KEY, job_id TEXT NOT NULL, greeted_at REAL NOT NULL);
		CREATE TABLE IF NOT EXISTS recruiter_greet_records (geek_id TEXT NOT NULL, job_id TEXT NOT NULL, status TEXT NOT NULL, updated_at REAL NOT NULL, PRIMARY KEY (geek_id, job_id));
		CREATE TABLE IF NOT EXISTS apply_records (security_id TEXT NOT NULL, job_id TEXT NOT NULL, applied_at REAL NOT NULL, PRIMARY KEY (security_id, job_id));
		CREATE TABLE IF NOT EXISTS recruiter_location_records (friend_id TEXT PRIMARY KEY, job_id TEXT NOT NULL, name TEXT NOT NULL, status TEXT NOT NULL, updated_at REAL NOT NULL);
		CREATE TABLE IF NOT EXISTS job_desc_cache (job_id TEXT PRIMARY KEY, description TEXT NOT NULL, created_at REAL NOT NULL);
	""")
	now = time.time()
	for i in range(expired_search):
		conn.execute("INSERT INTO search_cache VALUES (?, ?, ?)", (f"expired_{i}", f"resp_{i}", now - 100000))
	for i in range(fresh_search):
		conn.execute("INSERT INTO search_cache VALUES (?, ?, ?)", (f"fresh_{i}", f"resp_{i}", now))
	for i in range(greets):
		conn.execute("INSERT INTO greet_records VALUES (?, ?, ?)", (f"s{i}", f"j{i}", now))
	for i in range(recruiter_greets):
		conn.execute("INSERT INTO recruiter_greet_records VALUES (?, ?, ?, ?)", (f"g{i}", f"j{i}", "sent", now))
	for i in range(applies):
		conn.execute("INSERT INTO apply_records VALUES (?, ?, ?)", (f"s{i}", f"j{i}", now))
	for i in range(locations):
		conn.execute(
			"INSERT INTO recruiter_location_records VALUES (?, ?, ?, ?, ?)",
			(str(i), f"j{i}", "", "sent", now),
		)
	for i in range(job_descs):
		conn.execute("INSERT INTO job_desc_cache VALUES (?, ?, ?)", (f"j{i}", f"desc_{i}", now))
	conn.commit()
	conn.close()
	return db_path


# ── 基本功能 ────────────────────────────────────────────────────────


def test_clean_empty_data_dir(tmp_path):
	"""空数据目录不应报错。"""
	code, parsed = _invoke("clean", tmp_path=tmp_path)
	assert code == 0
	assert parsed["ok"] is True
	assert parsed["data"]["total_bytes_freed"] == 0


def test_clean_dry_run_does_not_delete(tmp_path):
	"""预览模式不应实际删除数据。"""
	_setup_db(tmp_path, expired_search=5)
	code, parsed = _invoke("clean", "--dry-run", tmp_path=tmp_path)
	assert code == 0
	assert parsed["data"]["dry_run"] is True
	# 搜索缓存应报告 5 条可清理
	search_result = next(r for r in parsed["data"]["results"] if r["target"] == "搜索缓存")
	assert search_result["cleaned"] == 5
	# 但数据库中数据应仍在
	conn = sqlite3.connect(str(tmp_path / "cache" / "boss_agent.db"))
	count = conn.execute("SELECT COUNT(*) FROM search_cache").fetchone()[0]
	conn.close()
	assert count == 5


@pytest.mark.parametrize("dry_run", [(), ("--dry-run",)])
def test_clean_reports_search_cache_schema_drift_as_envelope(tmp_path, dry_run):
	"""search_cache 表缺列时 clean 也要给信封：它正是缓存异常时的恢复入口（Issue #1139）。"""
	db_dir = tmp_path / "cache"
	db_dir.mkdir()
	conn = sqlite3.connect(str(db_dir / "boss_agent.db"))
	conn.execute("CREATE TABLE search_cache (cache_key TEXT PRIMARY KEY)")
	conn.commit()
	conn.close()

	code, parsed = _invoke("clean", *dry_run, tmp_path=tmp_path)

	assert code == 1
	assert parsed["ok"] is False
	assert parsed["error"]["code"] == "CACHE_DATABASE_INVALID"
	assert "no such column" in parsed["error"]["message"]


def test_clean_deletes_expired_search_cache(tmp_path):
	"""正常模式应删除过期搜索缓存。"""
	_setup_db(tmp_path, expired_search=3, fresh_search=2)
	code, parsed = _invoke("clean", tmp_path=tmp_path)
	assert code == 0
	search_result = next(r for r in parsed["data"]["results"] if r["target"] == "搜索缓存")
	assert search_result["cleaned"] == 3
	# 新鲜缓存应保留
	conn = sqlite3.connect(str(tmp_path / "cache" / "boss_agent.db"))
	count = conn.execute("SELECT COUNT(*) FROM search_cache").fetchone()[0]
	conn.close()
	assert count == 2


def test_clean_all_deletes_everything(tmp_path):
	"""全量清理应删除所有缓存和记录。"""
	_setup_db(
		tmp_path,
		expired_search=2,
		fresh_search=3,
		greets=5,
		recruiter_greets=4,
		applies=2,
		locations=3,
		job_descs=6,
	)
	code, parsed = _invoke("clean", "--all", tmp_path=tmp_path)
	assert code == 0
	search_result = next(r for r in parsed["data"]["results"] if r["target"] == "搜索缓存")
	assert search_result["cleaned"] == 5  # 全部
	greet_result = next(r for r in parsed["data"]["results"] if r["target"] == "打招呼记录")
	assert greet_result["cleaned"] == 5
	recruiter_greet_result = next(r for r in parsed["data"]["results"] if r["target"] == "招聘者打招呼记录")
	assert recruiter_greet_result["cleaned"] == 4
	apply_result = next(r for r in parsed["data"]["results"] if r["target"] == "投递记录")
	assert apply_result["cleaned"] == 2
	location_result = next(r for r in parsed["data"]["results"] if r["target"] == "工作地点发送记录")
	assert location_result["cleaned"] == 3
	job_desc_result = next(r for r in parsed["data"]["results"] if r["target"] == "职位描述缓存")
	assert job_desc_result["cleaned"] == 6
	conn = sqlite3.connect(str(tmp_path / "cache" / "boss_agent.db"))
	assert conn.execute("SELECT COUNT(*) FROM recruiter_location_records").fetchone()[0] == 0
	assert conn.execute("SELECT COUNT(*) FROM recruiter_greet_records").fetchone()[0] == 0
	assert conn.execute("SELECT COUNT(*) FROM job_desc_cache").fetchone()[0] == 0
	conn.close()


# ── 索引缓存 ────────────────────────────────────────────────────────


def test_clean_default_leaves_recruiter_records_and_job_desc_cache(tmp_path):
	"""默认 clean 不触碰招聘者打招呼记录和职位描述缓存，避免悄悄删掉去重记录。"""
	_setup_db(tmp_path, greets=1, recruiter_greets=2, job_descs=3)

	code, parsed = _invoke("clean", tmp_path=tmp_path)

	assert code == 0
	target_names = {r["target"] for r in parsed["data"]["results"]}
	assert "招聘者打招呼记录" not in target_names
	assert "职位描述缓存" not in target_names
	conn = sqlite3.connect(str(tmp_path / "cache" / "boss_agent.db"))
	assert conn.execute("SELECT COUNT(*) FROM recruiter_greet_records").fetchone()[0] == 2
	assert conn.execute("SELECT COUNT(*) FROM job_desc_cache").fetchone()[0] == 3
	conn.close()


def test_clean_index_cache(tmp_path):
	"""应清理索引缓存文件。"""
	cache_dir = tmp_path / "cache"
	cache_dir.mkdir(parents=True, exist_ok=True)
	idx = cache_dir / "index_cache.json"
	idx.write_text('{"test": 1}', encoding="utf-8")
	code, parsed = _invoke("clean", tmp_path=tmp_path)
	assert code == 0
	idx_result = next(r for r in parsed["data"]["results"] if r["target"] == "索引缓存")
	assert idx_result["cleaned"] == 1
	assert not idx.exists()


# ── 文件清理 ────────────────────────────────────────────────────────


def test_clean_old_snapshots(tmp_path):
	"""应清理超过指定天数的快照文件。"""
	snap_dir = tmp_path / "chat-history"
	snap_dir.mkdir(parents=True, exist_ok=True)
	# 创建旧文件
	import os
	old_file = snap_dir / "old.json"
	old_file.write_text("[]", encoding="utf-8")
	old_time = time.time() - 31 * 86400
	os.utime(old_file, (old_time, old_time))
	# 创建新文件
	new_file = snap_dir / "new.json"
	new_file.write_text("[]", encoding="utf-8")
	code, parsed = _invoke("clean", "--days", "30", tmp_path=tmp_path)
	assert code == 0
	snap_result = next(r for r in parsed["data"]["results"] if r["target"] == "聊天快照")
	assert snap_result["cleaned"] == 1
	assert not old_file.exists()
	assert new_file.exists()


def test_clean_rejects_negative_days_without_deleting(tmp_path):
	"""`--days -1` 会把 cutoff 推到未来，目录里所有文件都算过期：必须按参数错误拒绝。"""
	snap_dir = tmp_path / "chat-history"
	snap_dir.mkdir(parents=True)
	export_dir = tmp_path / "chat-export"
	export_dir.mkdir(parents=True)
	snapshot = snap_dir / "snapshot.json"
	snapshot.write_text("[]", encoding="utf-8")
	export = export_dir / "沟通列表-2020-01-01.json"
	export.write_text("{}", encoding="utf-8")

	code, parsed = _invoke("clean", "--days", "-1", tmp_path=tmp_path)
	assert code == 1
	assert parsed["ok"] is False
	assert parsed["error"]["code"] == "INVALID_PARAM"
	assert snapshot.exists()
	assert export.exists()


def test_clean_rejects_overflowing_days(tmp_path):
	"""天数值大到把 `time.time() - days * 86400` 溢出时，也要给 INVALID_PARAM 信封。"""
	snap_dir = tmp_path / "chat-history"
	snap_dir.mkdir(parents=True)
	snapshot = snap_dir / "snapshot.json"
	snapshot.write_text("[]", encoding="utf-8")

	code, parsed = _invoke("clean", "--days", "9" * 400, tmp_path=tmp_path)
	assert code == 1
	assert parsed["ok"] is False
	assert parsed["error"]["code"] == "INVALID_PARAM"
	assert snapshot.exists()


# ── JSON 信封 ──────────────────────────────────────────────────────


def test_clean_json_envelope(tmp_path):
	"""验证输出符合 JSON 信封规范。"""
	code, parsed = _invoke("clean", tmp_path=tmp_path)
	assert "ok" in parsed
	assert "command" in parsed
	assert parsed["command"] == "clean"
	assert "data" in parsed
	assert "results" in parsed["data"]
	assert "total_bytes_freed" in parsed["data"]
	assert "total_bytes_freed_display" in parsed["data"]


@pytest.mark.parametrize(
	"flags, days",
	[
		([], 0),
		([], 7),
		(["--all"], 7),
		(["--privacy"], 7),
		(["--all", "--privacy"], 7),
	],
	ids=["zero-days", "seven-days", "all", "privacy", "all-and-privacy"],
)
def test_clean_dry_run_hint_executes_previewed_scope(tmp_path, monkeypatch, flags, days):
	"""实际执行预演返回的命令，只清理原目录，并保留原清理范围与天数。"""
	data_dir = tmp_path / "preview data ' $scope"
	other_dir = tmp_path / "default-data"
	data_option = next(param for param in cli.params if param.name == "data_dir")
	monkeypatch.setattr(data_option, "default", str(other_dir))
	_setup_db(data_dir, fresh_search=1, greets=1, recruiter_greets=1, job_descs=1)
	files = [
		data_dir / "chat-history" / "old.json",
		data_dir / "chat-history" / "recent.json",
		data_dir / "resumes" / "draft.json",
		other_dir / "chat-history" / "old.json",
	]
	for path in files:
		path.parent.mkdir(parents=True, exist_ok=True)
		path.write_text("{}", encoding="utf-8")
	old, recent, resume, other = files
	old_time = time.time() - 10 * 86400
	recent_time = time.time() - 2 * 86400
	os.utime(old, (old_time, old_time))
	os.utime(other, (old_time, old_time))
	os.utime(recent, (recent_time, recent_time))

	code, preview = _invoke("clean", *flags, "--days", str(days), "--dry-run", tmp_path=data_dir)

	assert code == 0
	assert all(path.exists() for path in files)
	actions = preview["hints"]["next_actions"]
	assert len(actions) == 1
	argv = shlex.split(actions[0])
	assert argv[0] == "boss"
	assert "--dry-run" not in argv
	assert "--data-dir" in argv
	assert argv[argv.index("--data-dir") + 1] == str(data_dir)
	result = CliRunner().invoke(cli, argv[1:])
	assert result.exit_code == 0, result.output
	assert json.loads(result.stdout)["ok"] is True
	assert not old.exists()
	assert recent.exists() is (days != 0 and "--privacy" not in flags)
	assert resume.exists() is ("--privacy" not in flags)
	assert other.exists()
	with sqlite3.connect(str(data_dir / "cache" / "boss_agent.db")) as conn:
		for table in ("search_cache", "greet_records", "recruiter_greet_records", "job_desc_cache"):
			assert conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == (0 if "--all" in flags else 1)


def test_clean_risk_preview_keeps_scoped_command_only_in_operator_actions(tmp_path):
	"""清锁命令只交给真人，并携带同一目录、范围与保留天数。"""
	data_dir = tmp_path / "preview data ' $scope"
	code, preview = _invoke(
		"clean", "--all", "--privacy", "--days", "7", "--risk-lock", "--dry-run", tmp_path=data_dir,
	)
	assert code == 0
	assert preview["hints"]["next_actions"] == []
	manual = next(item for item in preview["hints"]["operator_actions"] if "预演未解除锁" in item)
	argv = shlex.split(manual.split("执行 ", 1)[1])
	assert argv == ["boss", "--data-dir", str(data_dir), "clean", "--all", "--privacy", "--days", "7", "--risk-lock"]


def test_clean_hints_after_actual(tmp_path):
	"""实际清理后应提示在同一目录检查环境。"""
	code, parsed = _invoke("clean", tmp_path=tmp_path)
	assert code == 0
	assert shlex.split(parsed["hints"]["next_actions"][0]) == ["boss", "--data-dir", str(tmp_path), "doctor"]


def test_clean_privacy_dry_run_does_not_delete_sensitive_files(tmp_path):
	"""隐私清理预览应报告敏感文件但不删除。"""
	session = tmp_path / "auth" / "session.enc"
	resume = tmp_path / "resumes" / "default.json"
	export = tmp_path / "chat-export" / "messages.json"
	ai_key = tmp_path / "ai" / "api_key.enc"
	for file in (session, resume, export, ai_key):
		file.parent.mkdir(parents=True, exist_ok=True)
		file.write_text("secret", encoding="utf-8")

	code, parsed = _invoke("clean", "--privacy", "--dry-run", tmp_path=tmp_path)

	assert code == 0
	targets = {r["target"]: r for r in parsed["data"]["results"]}
	assert targets["登录会话"]["cleaned"] == 1
	assert targets["本地简历"]["cleaned"] == 1
	assert targets["导出文件"]["cleaned"] >= 1
	assert targets["AI API 密钥"]["cleaned"] == 1
	assert session.exists()
	assert resume.exists()
	assert export.exists()
	assert ai_key.exists()


def test_clean_privacy_deletes_sensitive_files_and_hints_relogin(tmp_path):
	"""显式隐私清理应删除登录会话、本地简历和导出/快照数据。"""
	files = [
		tmp_path / "auth" / "session.enc",
		tmp_path / "resumes" / "default.json",
		tmp_path / "chat-history" / "snapshot.json",
		tmp_path / "chat-export" / "messages.json",
		tmp_path / "ai" / "api_key.enc",
	]
	for file in files:
		file.parent.mkdir(parents=True, exist_ok=True)
		file.write_text("secret", encoding="utf-8")

	code, parsed = _invoke("clean", "--privacy", tmp_path=tmp_path)

	assert code == 0
	assert all(not file.exists() for file in files)
	assert [shlex.split(action) for action in parsed["hints"]["next_actions"]] == [
		["boss", "--data-dir", str(tmp_path), "login"],
		["boss", "--data-dir", str(tmp_path), "doctor"],
	]


def test_clean_privacy_tolerates_database_without_crawl_tables(tmp_path):
	"""旧版本数据目录缺少后加的 crawl 表时，隐私清理不能整条命令 traceback。"""
	_setup_db(tmp_path, expired_search=1)

	code, parsed = _invoke("clean", "--privacy", tmp_path=tmp_path)

	assert code == 0
	assert parsed["ok"] is True
	targets = {r["target"]: r for r in parsed["data"]["results"]}
	assert targets["crawl 任务与导出"]["cleaned"] == 0


def test_clean_all_tolerates_tables_missing_from_old_database(tmp_path):
	"""没有任何业务表的旧库（或空库）按「没有可清理项」处理。"""
	db_dir = tmp_path / "cache"
	db_dir.mkdir(parents=True, exist_ok=True)
	sqlite3.connect(str(db_dir / "boss_agent.db")).close()

	code, parsed = _invoke("clean", "--all", tmp_path=tmp_path)

	assert code == 0
	assert parsed["ok"] is True
	targets = {r["target"]: r for r in parsed["data"]["results"]}
	assert targets["搜索缓存"]["cleaned"] == 0
	assert targets["打招呼记录"]["cleaned"] == 0
	assert targets["招聘者打招呼记录"]["cleaned"] == 0
	assert targets["投递记录"]["cleaned"] == 0
	assert targets["工作地点发送记录"]["cleaned"] == 0
	assert targets["职位描述缓存"]["cleaned"] == 0


def test_clean_corrupt_database_returns_envelope_before_deleting(tmp_path):
	"""库文件损坏时先给 CACHE_DATABASE_INVALID 信封，且不先删掉登录态。"""
	db_dir = tmp_path / "cache"
	db_dir.mkdir(parents=True, exist_ok=True)
	(db_dir / "boss_agent.db").write_bytes(b"not a database")
	session = tmp_path / "auth" / "session.enc"
	session.parent.mkdir(parents=True, exist_ok=True)
	session.write_text("secret", encoding="utf-8")

	code, parsed = _invoke("clean", "--privacy", tmp_path=tmp_path)

	assert code == 1
	assert parsed["ok"] is False
	assert parsed["error"]["code"] == "CACHE_DATABASE_INVALID"
	assert session.exists()


# ── 释放字节数的显示口径 ──────────────────────────────────────────


@pytest.mark.parametrize(
	"value, expected",
	[
		(0, "0 B"),
		(512, "512 B"),
		(1023, "1023 B"),
		(1024, "1.0 KB"),
		(1536, "1.5 KB"),
		(1048575, "1024.0 KB"),
		(1048576, "1.0 MB"),
		(5242880, "5.0 MB"),
		(1073741824, "1.0 GB"),
		(1610612736, "1.5 GB"),
		(5368709120, "5.0 GB"),
	],
	ids=["zero", "bytes", "below-kb", "kb", "kb-fraction", "kb-overflow", "mb", "mb-fraction", "gb", "gb-fraction", "gb-large"],
)
def test_format_size_uses_the_same_units_as_human_bytes(value, expected):
	"""信封 display 字段与逐行展示同口径：≥ 1 GB 进位到 GB，不再显示上千 MB。"""
	assert _format_size(value) == expected
	assert _human_bytes(value) == expected


def test_clean_display_field_matches_per_row_units(tmp_path):
	"""合计释放的 display 与逐行释放使用同一进位口径（_format_size == _human_bytes）。"""
	_setup_db(tmp_path, expired_search=3)
	code, parsed = _invoke("clean", tmp_path=tmp_path)

	assert code == 0
	total = parsed["data"]["total_bytes_freed"]
	display = parsed["data"]["total_bytes_freed_display"]
	assert display == _format_size(total)
	assert display == _human_bytes(total)


# ── 定向预约清理的边界 ──────────────────────────────────────────────


def _seed_clean_boundary_state(tmp_path):
	"""初始化真实缓存库，并放置普通清理本会删除的缓存、历史与导出文件。"""
	from boss_agent_cli.cache.store import CacheStore

	db_path = tmp_path / "cache" / "boss_agent.db"
	with CacheStore(db_path) as cache:
		cache.claim_candidate_action("security-1", "job-pending", "greet")
		reference = cache.candidate_action_release_reference("job-pending", "greet")
		assert reference is not None
		cache.claim_candidate_action("security-2", "job-sent", "greet")
		cache.mark_candidate_action_sent("security-2", "job-sent", "greet")
		assert cache.claim_recruiter_greet("geek-pending", "job-recruiter") is None
		cache.claim_recruiter_greet("geek-sent", "job-recruiter")
		cache.record_recruiter_greet("geek-sent", "job-recruiter")
		assert cache.claim_location_send(6) is None
		cache.claim_location_send(5)
		cache.record_location_send(5, job_id="job-location")

	now = time.time()
	with sqlite3.connect(db_path) as conn:
		conn.execute("INSERT INTO search_cache VALUES ('expired', '{}', ?)", (now - 100000,))
		conn.execute("INSERT INTO search_cache VALUES ('fresh', '{}', ?)", (now,))
		conn.execute("INSERT INTO job_desc_cache VALUES ('job-desc', 'desc', ?)", (now,))
		conn.commit()
	index = tmp_path / "cache" / "index_cache.json"
	index.write_text("{}", encoding="utf-8")
	history = tmp_path / "chat-history" / "old.json"
	history.parent.mkdir(parents=True)
	history.write_text("{}", encoding="utf-8")
	export = tmp_path / "chat-export" / "old.json"
	export.parent.mkdir(parents=True)
	export.write_text("{}", encoding="utf-8")
	old = now - 31 * 86400
	os.utime(history, (old, old))
	os.utime(export, (old, old))
	return db_path, reference, [index, history, export]


def _assert_default_data_intact(db_path, files):
	assert all(path.exists() for path in files)
	with sqlite3.connect(db_path) as conn:
		assert conn.execute("SELECT COUNT(*) FROM search_cache").fetchone()[0] == 2
		assert conn.execute("SELECT COUNT(*) FROM job_desc_cache").fetchone()[0] == 1


@pytest.mark.parametrize("dry_run", [False, True], ids=["execute", "dry-run"])
def test_pending_claims_does_not_clean_default_cache_or_history(tmp_path, dry_run):
	db_path, reference, files = _seed_clean_boundary_state(tmp_path)
	args = ["clean", "--pending-claims", reference, *(["--dry-run"] if dry_run else [])]

	code, parsed = _invoke(*args, tmp_path=tmp_path)

	assert code == 0
	assert [row["target"] for row in parsed["data"]["results"]] == ["未完成的动作预约"]
	assert parsed["data"]["results"][0]["cleaned"] == 1
	_assert_default_data_intact(db_path, files)
	with sqlite3.connect(db_path) as conn:
		pending = conn.execute(
			"SELECT COUNT(*) FROM candidate_action_claims WHERE job_id = 'job-pending' AND status = 'pending'"
		).fetchone()[0]
		sent = conn.execute(
			"SELECT COUNT(*) FROM candidate_action_claims WHERE job_id = 'job-sent' AND status = 'sent'"
		).fetchone()[0]
	assert pending == (1 if dry_run else 0)
	assert sent == 1


@pytest.mark.parametrize("dry_run", [False, True], ids=["execute", "dry-run"])
def test_pending_recruiter_greet_does_not_clean_default_cache_or_history(tmp_path, dry_run):
	db_path, _reference, files = _seed_clean_boundary_state(tmp_path)
	args = [
		"clean", "--pending-recruiter-greet", "geek-pending", "job-recruiter",
		*(["--dry-run"] if dry_run else []),
	]

	code, parsed = _invoke(*args, tmp_path=tmp_path)

	assert code == 0
	assert [row["target"] for row in parsed["data"]["results"]] == ["招聘者招呼预约"]
	assert parsed["data"]["results"][0]["cleaned"] == 1
	_assert_default_data_intact(db_path, files)
	with sqlite3.connect(db_path) as conn:
		rows = conn.execute(
			"SELECT geek_id, status FROM recruiter_greet_records ORDER BY geek_id"
		).fetchall()
	assert rows == ([("geek-pending", "pending"), ("geek-sent", "sent")] if dry_run else [("geek-sent", "sent")])


@pytest.mark.parametrize("dry_run", [False, True], ids=["execute", "dry-run"])
def test_pending_recruiter_location_does_not_clean_default_cache_or_history(tmp_path, dry_run):
	db_path, _reference, files = _seed_clean_boundary_state(tmp_path)
	args = ["clean", "--pending-recruiter-location", "6", *(["--dry-run"] if dry_run else [])]

	code, parsed = _invoke(*args, tmp_path=tmp_path)

	assert code == 0
	assert [row["target"] for row in parsed["data"]["results"]] == ["招聘者工作地点预约"]
	assert parsed["data"]["results"][0]["cleaned"] == 1
	_assert_default_data_intact(db_path, files)
	with sqlite3.connect(db_path) as conn:
		rows = conn.execute(
			"SELECT friend_id, status FROM recruiter_location_records ORDER BY friend_id"
		).fetchall()
	assert rows == ([("5", "sent"), ("6", "pending")] if dry_run else [("5", "sent")])


@pytest.mark.parametrize(
	"args, expected_flags",
	[
		(("--all",), ("--all",)),
		(("--privacy",), ("--privacy",)),
		(("--risk-lock",), ("--risk-lock",)),
		(("--days", "7"), ("--days",)),
	],
	ids=["all", "privacy", "risk-lock", "days"],
)
def test_targeted_clean_rejects_combinations_without_deleting(tmp_path, args, expected_flags):
	db_path, reference, files = _seed_clean_boundary_state(tmp_path)

	code, parsed = _invoke(
		"clean", "--pending-claims", reference, *args, tmp_path=tmp_path,
	)

	assert code == 1
	assert parsed["ok"] is False
	assert parsed["error"]["code"] == "INVALID_PARAM"
	for flag in expected_flags:
		assert flag in parsed["error"]["message"]
	_assert_default_data_intact(db_path, files)
	with sqlite3.connect(db_path) as conn:
		assert conn.execute(
			"SELECT COUNT(*) FROM candidate_action_claims WHERE job_id = 'job-pending' AND status = 'pending'"
		).fetchone()[0] == 1
		assert conn.execute("SELECT COUNT(*) FROM greet_records").fetchone()[0] == 0
		assert conn.execute("SELECT COUNT(*) FROM recruiter_greet_records").fetchone()[0] == 2
		assert conn.execute("SELECT COUNT(*) FROM recruiter_location_records").fetchone()[0] == 2


@pytest.mark.parametrize(
	"target_args",
	[
		("--pending-claims", "a" * 32),
		("--pending-recruiter-greet", "geek-pending", "job-recruiter"),
		("--pending-recruiter-location", "6"),
	],
	ids=["claims", "recruiter-greet", "recruiter-location"],
)
def test_targeted_dry_run_hint_has_no_days_and_executes(tmp_path, target_args):
	_seed_clean_boundary_state(tmp_path)

	code, preview = _invoke("clean", *target_args, "--dry-run", tmp_path=tmp_path)

	assert code == 0
	actions = preview["hints"]["next_actions"]
	assert len(actions) == 1
	argv = shlex.split(actions[0])
	assert "--days" not in argv
	assert all(flag not in argv for flag in ("--all", "--privacy", "--risk-lock", "--dry-run"))
	assert argv[argv.index("--data-dir") + 1] == str(tmp_path.resolve())
	executed = CliRunner().invoke(cli, argv[1:])
	assert executed.exit_code == 0, executed.output
	assert json.loads(executed.stdout)["ok"] is True


def test_clean_all_risk_is_disclosed_in_help_schema_and_docs(tmp_path):
	"""全量清理会删防重记录，CLI 帮助、native schema、MCP schema 与双语文档须同步披露。"""
	from boss_agent_cli.schema.data import SCHEMA_DATA
	from boss_agent_cli.schema.tool_catalog import build_tool_catalog

	help_result = CliRunner().invoke(cli, ["clean", "--help"])
	assert help_result.exit_code == 0
	assert "防重记录" in help_result.output
	assert "重复招呼或发送" in help_result.output
	assert "不能用于清理单个预约" in help_result.output
	assert "显式 --days" in help_result.output

	native = SCHEMA_DATA["commands"]["clean"]["options"]["--all"]["description"]
	assert "防重记录" in native and "重复招呼或发送" in native
	tool = next(item for item in build_tool_catalog() if item.name == "boss_clean")
	all_description = tool.input_schema["properties"]["all"]["description"]
	assert "防重记录" in all_description and "重复招呼或发送" in all_description
	for target in ("--pending-claims", "--pending-recruiter-greet", "--pending-recruiter-location"):
		assert "不能与 --all / --privacy / --risk-lock / 显式 --days 同时使用" in SCHEMA_DATA["commands"]["clean"]["options"][target]["description"]

	repo_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
	zh_doc = Path(repo_root, "docs", "commands.md").read_text(encoding="utf-8")
	en_doc = Path(repo_root, "docs", "commands.en.md").read_text(encoding="utf-8")
	assert "防重记录" in zh_doc and "不能用于只清理单个预约" in zh_doc
	assert "deduplication records" in en_doc and "repeat" in en_doc
	assert "default caches, and history files intact" in en_doc
