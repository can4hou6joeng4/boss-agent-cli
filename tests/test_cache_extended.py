"""CacheStore 扩展测试 — 覆盖 saved_search、watch、apply、shortlist 表操作。"""

import pytest

from boss_agent_cli.cache.store import CacheStore


@pytest.fixture()
def store(tmp_path):
	db = tmp_path / "cache" / "test.db"
	s = CacheStore(db)
	yield s
	s.close()


# ── saved_search ────────────────────────────────────────────────────


def test_save_and_get_saved_search(store):
	"""保存搜索条件后应能通过名称获取。"""
	params = {"query": "python", "city": "101010100"}
	store.save_saved_search("daily", params)
	result = store.get_saved_search("daily")
	assert result is not None
	assert result["name"] == "daily"
	assert result["params"] == params


def test_get_nonexistent_saved_search(store):
	"""获取不存在的保存搜索应返回 None。"""
	assert store.get_saved_search("nonexistent") is None


def test_list_saved_searches_order(store, monkeypatch):
	"""列表应按更新时间倒序排列。"""
	clock = [1000.0]
	monkeypatch.setattr("boss_agent_cli.cache.store.time.time", lambda: clock[0])
	store.save_saved_search("old", {"q": "a"})
	clock[0] += 1.0
	store.save_saved_search("new", {"q": "b"})
	results = store.list_saved_searches()
	assert len(results) == 2
	assert results[0]["name"] == "new"
	assert results[1]["name"] == "old"


def test_update_saved_search_preserves_created_at(store, monkeypatch):
	"""更新保存搜索时应保留原始创建时间。"""
	clock = [1000.0]
	monkeypatch.setattr("boss_agent_cli.cache.store.time.time", lambda: clock[0])
	store.save_saved_search("test", {"q": "a"})
	original = store.get_saved_search("test")
	clock[0] += 1.0
	store.save_saved_search("test", {"q": "b"})
	updated = store.get_saved_search("test")
	assert updated["created_at"] == original["created_at"]
	assert updated["updated_at"] > original["updated_at"]
	assert updated["params"] == {"q": "b"}


def test_delete_saved_search(store):
	"""删除保存搜索应返回 True，不存在时返回 False。"""
	store.save_saved_search("test", {"q": "a"})
	assert store.delete_saved_search("test") is True
	assert store.get_saved_search("test") is None
	assert store.delete_saved_search("test") is False


def test_delete_saved_search_cleans_watch_hits(store):
	"""删除保存搜索时应同时清除关联的 watch_hits。"""
	store.save_saved_search("test", {"q": "a"})
	store.record_watch_results("test", [{"security_id": "s1", "job_id": "j1"}])
	store.delete_saved_search("test")
	# 重新录入同名搜索，不应该有旧 watch 记录
	result = store.record_watch_results("test", [{"security_id": "s1", "job_id": "j1"}])
	assert result["new_count"] == 1


# ── watch_hits ──────────────────────────────────────────────────────


def test_watch_new_items(store):
	"""首次录入 watch 结果应全部标记为新增。"""
	items = [
		{"security_id": "s1", "job_id": "j1", "title": "前端"},
		{"security_id": "s2", "job_id": "j2", "title": "后端"},
	]
	result = store.record_watch_results("search1", items)
	assert result["new_count"] == 2
	assert result["seen_count"] == 0
	assert result["total_count"] == 2


def test_watch_seen_items(store):
	"""重复录入相同项目应标记为已见。"""
	items = [{"security_id": "s1", "job_id": "j1"}]
	store.record_watch_results("search1", items)
	result = store.record_watch_results("search1", items)
	assert result["new_count"] == 0
	assert result["seen_count"] == 1


def test_watch_dedupes_across_security_id_rotation_with_account(store):
	"""有账号指纹时，securityId 轮换后同一职位仍算已见。"""
	first = store.record_watch_results("search1", [{"security_id": "s1", "job_id": "j1"}], account="acct_a")
	assert first["new_count"] == 1
	result = store.record_watch_results("search1", [{"security_id": "s2", "job_id": "j1"}], account="acct_a")
	assert result["new_count"] == 0
	assert result["seen_count"] == 1


def test_watch_accounts_are_isolated(store):
	"""不同账号看到同一职位时不应共享已见记录。"""
	store.record_watch_results("search1", [{"security_id": "s1", "job_id": "j1"}], account="acct_a")
	result = store.record_watch_results("search1", [{"security_id": "s8", "job_id": "j1"}], account="acct_b")
	assert result["new_count"] == 1
	assert result["seen_count"] == 0


def test_watch_without_account_keeps_legacy_key(store):
	"""没有账号归属时保留旧复合键，不跨 securityId 轮换合并。"""
	store.record_watch_results("search1", [{"security_id": "s1", "job_id": "j1"}])
	result = store.record_watch_results("search1", [{"security_id": "s2", "job_id": "j1"}])
	assert result["new_count"] == 1


def test_watch_mixed_items(store):
	"""混合新旧项目应分别计数。"""
	store.record_watch_results("search1", [{"security_id": "s1", "job_id": "j1"}])
	result = store.record_watch_results("search1", [
		{"security_id": "s1", "job_id": "j1"},
		{"security_id": "s2", "job_id": "j2"},
	])
	assert result["new_count"] == 1
	assert result["seen_count"] == 1


def test_watch_different_searches_independent(store):
	"""不同搜索名的 watch 记录应互相独立。"""
	item = [{"security_id": "s1", "job_id": "j1"}]
	store.record_watch_results("search_a", item)
	result = store.record_watch_results("search_b", item)
	assert result["new_count"] == 1


def test_watch_job_key_fallback_to_hash(store):
	"""无 security_id/job_id 时应用哈希生成 key。"""
	items = [{"title": "神秘职位", "company": "匿名"}]
	result = store.record_watch_results("search1", items)
	assert result["new_count"] == 1
	# 再次录入相同项
	result2 = store.record_watch_results("search1", items)
	assert result2["seen_count"] == 1


# ── apply_records ───────────────────────────────────────────────────


def test_apply_record_and_check(store):
	"""记录投递后应能检测到已投递状态。"""
	assert store.is_applied("s1", "j1") is False
	store.record_apply("s1", "j1")
	assert store.is_applied("s1", "j1") is True


def test_apply_idempotent(store):
	"""重复记录投递不应报错。"""
	store.record_apply("s1", "j1")
	store.record_apply("s1", "j1")
	assert store.is_applied("s1", "j1") is True


def test_apply_different_jobs_independent(store):
	"""不同职位的投递记录应互相独立。"""
	store.record_apply("s1", "j1")
	assert store.is_applied("s1", "j1") is True
	assert store.is_applied("s1", "j2") is False


# ── shortlist_records ───────────────────────────────────────────────


def test_shortlist_add_and_list(store):
	"""添加候选池项后应能列出。"""
	item = {
		"security_id": "s1", "job_id": "j1",
		"title": "前端工程师", "company": "字节",
		"city": "北京", "salary": "25-40K",
		"source": "search",
		"tags": ["前端", "远程", "前端", ""],
		"note": "复盘薪资结构",
	}
	store.add_shortlist(item)
	result = store.list_shortlist()
	assert len(result) == 1
	assert result[0]["title"] == "前端工程师"
	assert result[0]["security_id"] == "s1"
	assert result[0]["tags"] == ["前端", "远程"]
	assert result[0]["note"] == "复盘薪资结构"


def test_shortlist_repeat_add_preserves_local_annotations(store):
	"""重复加入同一职位不能抹掉本地标签、备注和首次加入时间。

	`INSERT OR REPLACE` 会整行替换：脚本重跑一次 `shortlist add`、或换设备后再导
	一次，用户在本地打的标签和备注就没了，界面也不报任何错。
	"""
	store.add_shortlist({"security_id": "s1", "job_id": "j1", "title": "后端", "source": "manual"})
	assert store.set_shortlist_tags("s1", "j1", ["重点"]) is True
	assert store.set_shortlist_note("s1", "j1", "等待回复") is True
	created_at = store.list_shortlist()[0]["created_at"]

	store.add_shortlist({"security_id": "s1", "job_id": "j1", "city": "北京"})

	item = store.list_shortlist()[0]
	assert item["tags"] == ["重点"]
	assert item["note"] == "等待回复"
	assert item["created_at"] == created_at
	assert item["title"] == "后端"
	assert item["city"] == "北京"


def test_shortlist_repeat_add_applies_explicit_values(store):
	"""本次显式给出的新值仍然覆盖旧值。"""
	store.add_shortlist({"security_id": "s1", "job_id": "j1", "tags": ["旧"], "note": "旧备注"})
	store.add_shortlist({"security_id": "s1", "job_id": "j1", "tags": ["新"], "note": "新备注"})

	item = store.list_shortlist()[0]
	assert item["tags"] == ["新"]
	assert item["note"] == "新备注"


def test_shortlist_batch_refresh_ignores_existing_target_key_instead_of_rollback(store):
	"""同 job_id 两行、刷新旧行时撞目标主键，不能整批回滚（Issue #1466）。

	``existing_by_job_id`` 按 created_at ASC 建字典（较晚写入的旧 sid 胜出）；
	批量导入新 sid 时 UPDATE 旧行会与已存在的新 sid 行撞 (security_id, job_id)
	主键。旧实现抛 IntegrityError → CacheDatabaseInvalid 并回滚整批。
	"""
	store.add_shortlist({"security_id": "sid-new", "job_id": "j1", "source": "favorites"})
	store.add_shortlist({"security_id": "sid-old", "job_id": "j1", "source": "favorites"})
	# 固定时间戳，确保字典选中较晚的旧行（created_at ASC 的最后一行）。
	store._conn.execute(
		"UPDATE shortlist_records SET created_at = CASE security_id WHEN 'sid-new' THEN 1.0 ELSE 2.0 END"
	)
	store._conn.commit()

	result = store.add_shortlist_batch([
		{"security_id": "sid-new", "job_id": "j1", "source": "favorites"},
	])

	assert result == {"imported_count": 0, "existing_count": 1, "skipped_count": 0}
	assert [item["security_id"] for item in store.list_shortlist()] == ["sid-new"]


def test_shortlist_batch_refresh_propagates_unrelated_database_errors(store):
	"""冲突安全不等于吞错：真正的数据库异常仍按缓存层契约上抛。"""
	from boss_agent_cli.cache.store import CacheDatabaseInvalid

	store.add_shortlist({"security_id": "sid-old", "job_id": "j1", "source": "favorites"})
	store._conn.execute("DROP TABLE shortlist_records")
	store._conn.commit()

	with pytest.raises(CacheDatabaseInvalid):
		store.add_shortlist_batch([{"security_id": "sid-new", "job_id": "j1", "source": "favorites"}])


def test_shortlist_set_tags_and_note(store):
	"""候选池标签和备注应能独立更新。"""
	store.add_shortlist({"security_id": "s1", "job_id": "j1", "title": "", "company": "", "city": "", "salary": "", "source": ""})
	assert store.set_shortlist_tags("s1", "j1", ["远程", "双休", "远程"]) is True
	assert store.set_shortlist_note("s1", "j1", "等待 HR 回复") is True

	result = store.list_shortlist()
	assert result[0]["tags"] == ["远程", "双休"]
	assert result[0]["note"] == "等待 HR 回复"
	assert store.set_shortlist_tags("missing", "j1", ["x"]) is False
	assert store.set_shortlist_note("missing", "j1", "x") is False


def test_shortlist_is_shortlisted(store):
	"""检查候选池存在性。"""
	assert store.is_shortlisted("s1", "j1") is False
	store.add_shortlist({"security_id": "s1", "job_id": "j1", "title": "", "company": "", "city": "", "salary": "", "source": ""})
	assert store.is_shortlisted("s1", "j1") is True


def test_shortlist_remove(store):
	"""移除候选池项应返回 True，不存在时返回 False。"""
	store.add_shortlist({"security_id": "s1", "job_id": "j1", "title": "", "company": "", "city": "", "salary": "", "source": ""})
	assert store.remove_shortlist("s1", "j1") is True
	assert store.is_shortlisted("s1", "j1") is False
	assert store.remove_shortlist("s1", "j1") is False


def test_shortlist_order_by_created_desc(store, monkeypatch):
	"""候选池列表应按创建时间倒序。"""
	clock = [1000.0]
	monkeypatch.setattr("boss_agent_cli.cache.store.time.time", lambda: clock[0])
	for i in range(3):
		store.add_shortlist({"security_id": f"s{i}", "job_id": f"j{i}", "title": f"job{i}", "company": "", "city": "", "salary": "", "source": ""})
		clock[0] += 1.0
	result = store.list_shortlist()
	assert result[0]["title"] == "job2"
	assert result[2]["title"] == "job0"


# ── context manager ────────────────────────────────────────────────


def test_context_manager(tmp_path):
	"""CacheStore 应支持 with 语句。"""
	db = tmp_path / "cache" / "ctx.db"
	with CacheStore(db) as store:
		store.record_greet("s1", "j1")
		assert store.is_greeted("s1") is True
