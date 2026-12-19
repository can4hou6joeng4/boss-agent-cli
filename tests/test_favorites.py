"""favorites list/sync 命令测试。

参考 test_new_commands.py 的 history 测试组（@patch 装饰器栈 + _ctx_mock），
而非 test_shortlist.py 的纯本地模式——favorites 需要调 platform.job_favorites。
"""
import json
import shlex
from unittest.mock import patch

import pytest
from click.testing import CliRunner

from boss_agent_cli.main import cli


def _ctx_mock(mock_cls):
	"""mock get_platform_instance 返回的 platform 实例（context manager）。"""
	instance = mock_cls.return_value
	instance.__enter__ = lambda self: self
	instance.__exit__ = lambda self, *a: None
	instance.unwrap_data.side_effect = lambda response: response.get("zpData") if "zpData" in response else response.get("data")
	instance.is_success.side_effect = lambda response: response.get("code", 0) in (0, 200)
	return instance


def _make_card(
	sid="sec_test1",
	jid="job_test1",
	name="示例职位",
	company="示例公司",
	city="北京",
	salary="25-40K",
	labels=None,
	job_valid_status=1,
	drop=(),
):
	"""构造 geekGetJob card（字段名以 mitmproxy 实测为准；drop 可删除指定 key 模拟脏数据）。"""
	card = {
		"securityId": sid,
		"encryptJobId": jid,
		"jobName": name,
		"brandName": company,
		"cityName": city,
		"jobSalary": salary,
		"jobLabels": labels if labels is not None else ["双休"],
		"jobValidStatus": job_valid_status,
	}
	for key in drop:
		card.pop(key, None)
	return card


def _shortlist_items(tmp_path):
	"""读取本地候选池（shortlist list 为纯本地命令，不触平台）。"""
	runner = CliRunner()
	result = runner.invoke(cli, ["--data-dir", str(tmp_path), "--json", "shortlist", "list"])
	assert result.exit_code == 0
	return json.loads(result.output)["data"]


# ── list ──────────────────────────────────────────────────────────


@patch("boss_agent_cli.commands.favorites.get_platform_instance")
@patch("boss_agent_cli.commands.favorites.AuthManager")
def test_favorites_list_success(mock_auth_cls, mock_platform_cls):
	platform = _ctx_mock(mock_platform_cls)
	platform.job_favorites.return_value = {
		"code": 0,
		"zpData": {"cardList": [_make_card()], "hasMore": False},
	}
	runner = CliRunner()
	result = runner.invoke(cli, ["--json", "favorites", "list"])
	assert result.exit_code == 0
	parsed = json.loads(result.output)
	assert parsed["ok"] is True
	assert len(parsed["data"]) == 1
	item = parsed["data"][0]
	# list 预览脱敏 security_id/job_id（issue #354 契约 + 维护者要求），完整值落库后从 shortlist list 取
	assert item["security_id"] == "[REDACTED]"
	assert item["job_id"] == "[REDACTED]"
	assert item["title"] == "示例职位"
	assert item["company"] == "示例公司"
	assert item["salary"] == "25-40K"
	assert item["job_status"] == "active"
	assert item["source"] == "favorites"
	assert parsed["pagination"]["has_more"] is False
	assert parsed["pagination"]["status_counts"] == {"active": 1, "inactive": 0, "unknown": 0}
	platform.job_favorites.assert_called_once_with(page=1, tag=4, is_active=True)


@patch("boss_agent_cli.commands.favorites.get_platform_instance")
@patch("boss_agent_cli.commands.favorites.AuthManager")
def test_favorites_list_exposes_mixed_job_statuses(mock_auth_cls, mock_platform_cls):
	platform = _ctx_mock(mock_platform_cls)
	platform.job_favorites.return_value = {
		"code": 0,
		"zpData": {
			"cardList": [
				_make_card(jid="job_active", job_valid_status=1),
				_make_card(jid="job_inactive", job_valid_status=2),
				_make_card(jid="job_unknown", job_valid_status=99),
				_make_card(jid="job_missing", drop=("jobValidStatus",)),
			],
			"hasMore": False,
		},
	}
	result = CliRunner().invoke(cli, ["--json", "favorites", "list"])
	assert result.exit_code == 0
	parsed = json.loads(result.output)
	assert [item["job_status"] for item in parsed["data"]] == ["active", "inactive", "unknown", "unknown"]
	assert parsed["pagination"]["status_counts"] == {"active": 1, "inactive": 1, "unknown": 2}


@patch("boss_agent_cli.commands.favorites.get_platform_instance")
@patch("boss_agent_cli.commands.favorites.AuthManager")
def test_favorites_list_hints_avoid_detail_with_redacted_sid(mock_auth_cls, mock_platform_cls):
	"""list 脱敏 sid，hints 须引导 sync→--json shortlist list→detail --job-id，不得退回裸 detail <sid>。"""
	platform = _ctx_mock(mock_platform_cls)
	platform.job_favorites.return_value = {
		"code": 0,
		"zpData": {"cardList": [_make_card()], "hasMore": False},
	}
	runner = CliRunner()
	result = runner.invoke(cli, ["--json", "favorites", "list"])
	assert result.exit_code == 0
	next_actions = json.loads(result.output)["hints"]["next_actions"]
	joined = " ".join(next_actions)
	# 链路三要素：sync 落库 → --json shortlist list 取 id（--json 必须前置）→ detail 带 --job-id
	assert "favorites sync" in joined
	assert "--json shortlist list" in joined
	assert "detail --help" in joined
	# 不带 --job-id 的 detail 模板已收窄为帮助命令，不能再给出裸 detail <security_id>。
	import re
	assert not any(re.search(r"detail <security_id>(?! --job-id)", a) for a in next_actions)


@patch("boss_agent_cli.commands.favorites.get_platform_instance")
@patch("boss_agent_cli.commands.favorites.AuthManager")
def test_favorites_list_hints_omit_next_page_when_no_more(mock_auth_cls, mock_platform_cls):
	"""hasMore=false 时不能建议 --page N+1：Agent 照着执行只会拿到空页。"""
	platform = _ctx_mock(mock_platform_cls)
	platform.job_favorites.return_value = {
		"code": 0,
		"zpData": {"cardList": [_make_card()], "hasMore": False},
	}
	result = CliRunner().invoke(cli, ["--json", "favorites", "list", "--page", "3"])
	assert result.exit_code == 0
	next_actions = json.loads(result.output)["hints"]["next_actions"]
	assert all("--page" not in action for action in next_actions)


@patch("boss_agent_cli.commands.favorites.get_platform_instance")
@patch("boss_agent_cli.commands.favorites.AuthManager")
def test_favorites_list_hints_include_next_page_when_has_more(mock_auth_cls, mock_platform_cls):
	"""hasMore=true 时保留下一页提示，页码基于当前页 +1。"""
	platform = _ctx_mock(mock_platform_cls)
	platform.job_favorites.return_value = {
		"code": 0,
		"zpData": {"cardList": [_make_card()], "hasMore": True},
	}
	result = CliRunner().invoke(cli, ["--json", "favorites", "list", "--page", "2"])
	assert result.exit_code == 0
	next_actions = json.loads(result.output)["hints"]["next_actions"]
	assert any("favorites list --page 3" in action for action in next_actions)


@pytest.mark.parametrize(
	("platform_has_more", "expected"),
	[(True, True), (False, False), ("missing", None)],
)
@patch("boss_agent_cli.commands.favorites.get_platform_instance")
@patch("boss_agent_cli.commands.favorites.AuthManager")
def test_favorites_list_pagination_reports_platform_evidence(
	mock_auth_cls, mock_platform_cls, platform_has_more, expected, tmp_path,
):
	"""缺失 hasMore 时返回 null，不能伪造成 false；三态都必须记录来源。"""
	platform = _ctx_mock(mock_platform_cls)
	zp_data = {"cardList": [_make_card()]}
	if platform_has_more != "missing":
		zp_data["hasMore"] = platform_has_more
	platform.job_favorites.return_value = {"code": 0, "zpData": zp_data}
	result = CliRunner().invoke(cli, ["--data-dir", str(tmp_path), "--json", "favorites", "list", "--page", "2"])
	assert result.exit_code == 0
	parsed = json.loads(result.output)
	pagination = parsed["pagination"]
	assert pagination["page"] == 2
	assert pagination["has_more"] is expected
	assert pagination["has_more_source"] == ("platform_hasMore" if expected is not None else "unknown")
	assert pagination["total"] == 1
	assert pagination["total_kind"] == "returned_page_count"
	next_pages = [action for action in parsed["hints"]["next_actions"] if "favorites list --page" in action]
	operator_actions = parsed["hints"]["operator_actions"]
	if expected is True:
		assert [shlex.split(action) for action in next_pages] == [
			["boss", "--data-dir", str(tmp_path.resolve()), "favorites", "list", "--page", "3"],
		]
		assert len(operator_actions) == 3
	elif expected is False:
		assert next_pages == []
		assert len(operator_actions) == 3
	else:
		assert next_pages == []
		assert operator_actions[-1] == "平台未提供可靠的下一页标记，不能仅凭本页数量判断是否还有记录"
		assert len(operator_actions) == 4


@patch("boss_agent_cli.commands.favorites.get_platform_instance")
@patch("boss_agent_cli.commands.favorites.AuthManager")
def test_favorites_hints_replay_pagination_sync_and_shortlist(mock_auth_cls, mock_platform_cls, tmp_path):
	"""预览脱敏，后继指引必须用原目录的账号翻页、同步，再从同一候选池取完整标识。"""
	data_dir = tmp_path / "jobs [x] team's"
	platform = _ctx_mock(mock_platform_cls)
	platform.job_favorites.side_effect = [
		{"code": 0, "zpData": {"cardList": [_make_card()], "hasMore": True}},
		{"code": 0, "zpData": {"cardList": [], "hasMore": False}},
		{"code": 0, "zpData": {"cardList": [_make_card()], "hasMore": False}},
	]
	runner = CliRunner()
	preview = runner.invoke(cli, ["--data-dir", str(data_dir), "--json", "favorites", "list", "--page", "2"])
	assert preview.exit_code == 0, preview.output
	payload = json.loads(preview.stdout)
	assert payload["data"][0]["security_id"] == "[REDACTED]"
	assert payload["data"][0]["job_id"] == "[REDACTED]"
	actions = payload["hints"]["next_actions"]
	for action in actions:
		assert shlex.split(action)[:3] == ["boss", "--data-dir", str(data_dir.resolve())]
	next_page_hint = next(action for action in actions if "--page" in action)
	assert shlex.split(next_page_hint)[-2:] == ["--page", "3"]
	next_page = runner.invoke(cli, ["--json", *shlex.split(next_page_hint)[1:]])
	assert next_page.exit_code == 0, next_page.output

	sync_hint = next(action for action in actions if action.endswith("favorites sync"))
	synced = runner.invoke(cli, ["--json", *shlex.split(sync_hint)[1:]])
	assert synced.exit_code == 0, synced.output
	payload = json.loads(synced.stdout)
	assert payload["data"]["imported_count"] == 1
	for action in payload["hints"]["next_actions"]:
		assert shlex.split(action)[:3] == ["boss", "--data-dir", str(data_dir.resolve())]

	# 预览给出的 --json shortlist list 直接重放就能读到完整标识。
	list_hint = next(action for action in actions if "--json shortlist list" in action)
	listed = runner.invoke(cli, shlex.split(list_hint)[1:])
	assert listed.exit_code == 0, listed.output
	item = json.loads(listed.stdout)["data"][0]
	assert (item["security_id"], item["job_id"]) == ("sec_test1", "job_test1")
	compare_hint = next(action for action in payload["hints"]["next_actions"] if action.endswith("shortlist compare"))
	compared = runner.invoke(cli, ["--json", *shlex.split(compare_hint)[1:]])
	assert compared.exit_code == 0, compared.output
	assert json.loads(compared.stdout)["data"]["count"] == 1
	assert [call.kwargs["page"] for call in platform.job_favorites.call_args_list] == [2, 3, 1]
	assert [call.args[0].resolve() for call in mock_auth_cls.call_args_list] == [data_dir.resolve()] * 3


# ── sync ──────────────────────────────────────────────────────────


@patch("boss_agent_cli.commands.favorites.get_platform_instance")
@patch("boss_agent_cli.commands.favorites.AuthManager")
def test_favorites_sync_imports_and_persists(mock_auth_cls, mock_platform_cls, tmp_path):
	platform = _ctx_mock(mock_platform_cls)
	platform.job_favorites.return_value = {
		"code": 0,
		"zpData": {
			"cardList": [
				_make_card(sid="sec_a", jid="job_a"),
				_make_card(sid="sec_b", jid="job_b", name="示例职位B"),
			],
			"hasMore": False,
		},
	}
	runner = CliRunner()
	result = runner.invoke(cli, ["--data-dir", str(tmp_path), "--json", "favorites", "sync"])
	assert result.exit_code == 0
	parsed = json.loads(result.output)
	assert parsed["data"]["imported_count"] == 2
	assert parsed["data"]["existing_count"] == 0
	assert parsed["data"]["skipped_count"] == 0
	assert parsed["data"]["active_count"] == 2
	assert parsed["data"]["inactive_count"] == 0
	assert parsed["data"]["unknown_count"] == 0
	items = _shortlist_items(tmp_path)
	assert len(items) == 2
	assert all(item["source"] == "favorites" for item in items)


@patch("boss_agent_cli.commands.favorites.get_platform_instance")
@patch("boss_agent_cli.commands.favorites.AuthManager")
def test_favorites_sync_imports_only_explicit_active_jobs(mock_auth_cls, mock_platform_cls, tmp_path):
	platform = _ctx_mock(mock_platform_cls)
	platform.job_favorites.return_value = {
		"code": 0,
		"zpData": {
			"cardList": [
				_make_card(sid="sec_active", jid="job_active", job_valid_status=1),
				_make_card(sid="sec_inactive", jid="job_inactive", job_valid_status=2),
				_make_card(sid="sec_unknown", jid="job_unknown", job_valid_status=99),
				_make_card(sid="sec_missing", jid="job_missing", drop=("jobValidStatus",)),
			],
			"hasMore": False,
		},
	}
	result = CliRunner().invoke(cli, ["--data-dir", str(tmp_path), "--json", "favorites", "sync"])
	assert result.exit_code == 0
	parsed = json.loads(result.output)
	assert parsed["data"] == {
		"imported_count": 1,
		"existing_count": 0,
		"skipped_count": 0,
		"active_count": 1,
		"inactive_count": 1,
		"unknown_count": 2,
		"pages_scanned": 1,
		"truncated": False,
	}
	items = _shortlist_items(tmp_path)
	assert [item["job_id"] for item in items] == ["job_active"]


@patch("boss_agent_cli.commands.favorites.get_platform_instance")
@patch("boss_agent_cli.commands.favorites.AuthManager")
def test_favorites_sync_multi_page(mock_auth_cls, mock_platform_cls, tmp_path):
	platform = _ctx_mock(mock_platform_cls)

	def effect(*args, **kwargs):
		page = kwargs.get("page", 1)
		if page == 1:
			return {"code": 0, "zpData": {"cardList": [_make_card(sid="sec_a", jid="job_a")], "hasMore": True}}
		if page == 2:
			return {"code": 0, "zpData": {"cardList": [_make_card(sid="sec_b", jid="job_b")], "hasMore": False}}
		return {"code": 0, "zpData": {"cardList": [], "hasMore": False}}

	platform.job_favorites.side_effect = effect
	runner = CliRunner()
	result = runner.invoke(cli, ["--data-dir", str(tmp_path), "--json", "favorites", "sync"])
	assert result.exit_code == 0
	parsed = json.loads(result.output)
	assert parsed["data"]["imported_count"] == 2
	assert len(_shortlist_items(tmp_path)) == 2


@patch("boss_agent_cli.commands.favorites.get_platform_instance")
@patch("boss_agent_cli.commands.favorites.AuthManager")
def test_favorites_sync_middle_page_failure_no_persist(mock_auth_cls, mock_platform_cls, tmp_path):
	platform = _ctx_mock(mock_platform_cls)
	platform.parse_error.return_value = ("RATE_LIMITED", "too fast")

	def effect(*args, **kwargs):
		page = kwargs.get("page", 1)
		if page == 1:
			return {"code": 0, "zpData": {"cardList": [_make_card(sid="sec_a", jid="job_a")], "hasMore": True}}
		return {"code": 9, "message": "too fast"}

	platform.job_favorites.side_effect = effect
	runner = CliRunner()
	result = runner.invoke(cli, ["--data-dir", str(tmp_path), "--json", "favorites", "sync"])
	assert result.exit_code == 1
	parsed = json.loads(result.output)
	assert parsed["error"]["code"] == "RATE_LIMITED"
	# 任一页失败 = 全部丢弃，不部分落库
	assert len(_shortlist_items(tmp_path)) == 0


@patch("boss_agent_cli.commands.favorites.get_platform_instance")
@patch("boss_agent_cli.commands.favorites.AuthManager")
def test_favorites_sync_existing_skipped_preserves_created_at(mock_auth_cls, mock_platform_cls, tmp_path):
	runner = CliRunner()
	# 先手动加入候选池（纯本地，不触平台）
	runner.invoke(
		cli,
		["--data-dir", str(tmp_path), "--json", "shortlist", "add", "sec_a", "job_a", "--title", "旧标题", "--source", "manual"],
	)
	original_created_at = _shortlist_items(tmp_path)[0]["created_at"]

	# sync 同一职位
	platform = _ctx_mock(mock_platform_cls)
	platform.job_favorites.return_value = {
		"code": 0,
		"zpData": {"cardList": [_make_card(sid="sec_a", jid="job_a", name="新标题")], "hasMore": False},
	}
	result = runner.invoke(cli, ["--data-dir", str(tmp_path), "--json", "favorites", "sync"])
	assert result.exit_code == 0
	parsed = json.loads(result.output)
	assert parsed["data"]["imported_count"] == 0
	assert parsed["data"]["existing_count"] == 1
	after = _shortlist_items(tmp_path)
	assert len(after) == 1
	# INSERT OR IGNORE 不更新已有行，created_at 保留
	assert after[0]["created_at"] == original_created_at


@patch("boss_agent_cli.commands.favorites.get_platform_instance")
@patch("boss_agent_cli.commands.favorites.AuthManager")
def test_favorites_sync_dirty_card_missing_keys_skipped(mock_auth_cls, mock_platform_cls, tmp_path):
	platform = _ctx_mock(mock_platform_cls)
	dirty = {"jobName": "无ID职位", "jobValidStatus": 1}  # 缺 securityId/encryptJobId
	platform.job_favorites.return_value = {
		"code": 0,
		"zpData": {"cardList": [dirty, _make_card(sid="sec_a", jid="job_a")], "hasMore": False},
	}
	runner = CliRunner()
	result = runner.invoke(cli, ["--data-dir", str(tmp_path), "--json", "favorites", "sync"])
	assert result.exit_code == 0
	parsed = json.loads(result.output)
	assert parsed["data"]["imported_count"] == 1
	assert parsed["data"]["skipped_count"] == 1
	assert len(_shortlist_items(tmp_path)) == 1


@patch("boss_agent_cli.commands.favorites.get_platform_instance")
@patch("boss_agent_cli.commands.favorites.AuthManager")
def test_favorites_sync_notnull_field_fallback(mock_auth_cls, mock_platform_cls, tmp_path):
	platform = _ctx_mock(mock_platform_cls)
	# 缺 jobName/brandName/cityName/jobSalary（NOT NULL 字段）→ _card_to_shortlist_item 兜底空串，不触发 IntegrityError
	card = _make_card(sid="sec_a", jid="job_a", drop=("jobName", "brandName", "cityName", "jobSalary"))
	platform.job_favorites.return_value = {
		"code": 0,
		"zpData": {"cardList": [card], "hasMore": False},
	}
	runner = CliRunner()
	result = runner.invoke(cli, ["--data-dir", str(tmp_path), "--json", "favorites", "sync"])
	assert result.exit_code == 0
	parsed = json.loads(result.output)
	assert parsed["data"]["imported_count"] == 1
	items = _shortlist_items(tmp_path)
	assert items[0]["title"] == ""
	assert items[0]["salary"] == ""


@patch("boss_agent_cli.commands.favorites.get_platform_instance")
@patch("boss_agent_cli.commands.favorites.AuthManager")
def test_favorites_sync_duplicate_in_batch(mock_auth_cls, mock_platform_cls, tmp_path):
	platform = _ctx_mock(mock_platform_cls)
	# cardList 内两张相同 (sid, jid)：聚合阶段按职位 ID 只保留首条，候选池里本来
	# 没有这条职位，所以不能把第二张卡片计成 existing（Issue #2753）。入库层的
	# INSERT OR IGNORE 防护另有 store 级测试覆盖。
	platform.job_favorites.return_value = {
		"code": 0,
		"zpData": {"cardList": [_make_card(sid="sec_a", jid="job_a"), _make_card(sid="sec_a", jid="job_a")], "hasMore": False},
	}
	runner = CliRunner()
	result = runner.invoke(cli, ["--data-dir", str(tmp_path), "--json", "favorites", "sync"])
	assert result.exit_code == 0
	parsed = json.loads(result.output)
	assert parsed["data"]["imported_count"] == 1
	assert parsed["data"]["existing_count"] == 0
	assert parsed["data"]["active_count"] == 1
	assert len(_shortlist_items(tmp_path)) == 1


@patch("boss_agent_cli.commands.favorites.get_platform_instance")
@patch("boss_agent_cli.commands.favorites.AuthManager")
def test_favorites_sync_sid_changed_still_skipped(mock_auth_cls, mock_platform_cls, tmp_path):
	"""C3 实测：securityId 每次请求变化，按 job_id 去重——同职位 sid 变也不重复导入。"""
	runner = CliRunner()
	platform = _ctx_mock(mock_platform_cls)
	# 第一次 sync：sid=v1
	platform.job_favorites.return_value = {
		"code": 0,
		"zpData": {"cardList": [_make_card(sid="sec_v1", jid="job_a")], "hasMore": False},
	}
	r1 = runner.invoke(cli, ["--data-dir", str(tmp_path), "--json", "favorites", "sync"])
	assert r1.exit_code == 0
	assert json.loads(r1.output)["data"]["imported_count"] == 1

	# 第二次 sync：同职位 sid 变成 v2（模拟 securityId 跨请求变化）
	platform.job_favorites.return_value = {
		"code": 0,
		"zpData": {"cardList": [_make_card(sid="sec_v2", jid="job_a")], "hasMore": False},
	}
	r2 = runner.invoke(cli, ["--data-dir", str(tmp_path), "--json", "favorites", "sync"])
	assert r2.exit_code == 0
	parsed = json.loads(r2.output)
	# job_a 已存在 → 跳过，不重复导入（按 job_id 去重，而非不稳的 sid）
	assert parsed["data"]["imported_count"] == 0
	assert parsed["data"]["existing_count"] == 1
	items = _shortlist_items(tmp_path)
	assert len(items) == 1
	assert items[0]["security_id"] == "sec_v2"


@patch("boss_agent_cli.commands.favorites.get_platform_instance")
@patch("boss_agent_cli.commands.favorites.AuthManager")
def test_favorites_sync_null_identifiers_are_skipped(mock_auth_cls, mock_platform_cls, tmp_path):
	platform = _ctx_mock(mock_platform_cls)
	platform.job_favorites.return_value = {
		"code": 0,
		"zpData": {
			"cardList": [
				_make_card(sid=None, jid="job_a"),
				_make_card(sid="sec_b", jid=None),
			],
			"hasMore": False,
		},
	}
	result = CliRunner().invoke(cli, ["--data-dir", str(tmp_path), "--json", "favorites", "sync"])
	assert result.exit_code == 0
	parsed = json.loads(result.output)
	assert parsed["data"] == {
		"imported_count": 0,
		"existing_count": 0,
		"skipped_count": 2,
		"active_count": 2,
		"inactive_count": 0,
		"unknown_count": 0,
		"pages_scanned": 1,
		"truncated": False,
	}
	assert _shortlist_items(tmp_path) == []


def test_collect_favorites_keeps_second_page_when_cards_lack_encrypt_job_id():
	"""卡片刻意缺少 encryptJobId 时签名恒为空，不能把第二页当成重复页丢掉。"""
	from unittest.mock import MagicMock

	from boss_agent_cli.commands.favorites import collect_favorites_items

	platform = MagicMock()
	platform.is_success.return_value = True
	platform.unwrap_data.side_effect = lambda response: response["zpData"]
	platform.job_favorites.side_effect = [
		{"code": 0, "zpData": {"cardList": [_make_card(jid="job_1", drop=("encryptJobId",))], "hasMore": True}},
		{"code": 0, "zpData": {"cardList": [_make_card(jid="job_2", drop=("encryptJobId",))], "hasMore": False}},
	]

	items, error = collect_favorites_items(platform)

	assert error is None
	assert len(items) == 2
	assert platform.job_favorites.call_count == 2


def test_collect_favorites_rejects_incomplete_page_budget():
	from unittest.mock import MagicMock

	from boss_agent_cli.commands.favorites import FavoritesPageLimitExceeded, collect_favorites_items

	platform = MagicMock()
	platform.is_success.return_value = True
	platform.unwrap_data.side_effect = lambda response: response["zpData"]
	platform.job_favorites.side_effect = [
		{"code": 0, "zpData": {"cardList": [_make_card(jid="job_1")], "hasMore": True}},
		{"code": 0, "zpData": {"cardList": [_make_card(jid="job_2")], "hasMore": True}},
	]
	with pytest.raises(FavoritesPageLimitExceeded):
		collect_favorites_items(platform, max_pages=2)


@pytest.mark.parametrize(
	"zp_data",
	["oops", ["oops"], None, {"cardList": "oops"}, {"cardList": {"jobName": "synthetic"}}],
	ids=["zpData-str", "zpData-list", "zpData-null", "cardList-str", "cardList-dict"],
)
def test_collect_favorites_rejects_response_shape_drift(zp_data):
	"""成功包络但 zpData / cardList 形状漂移时不能伪装成空收藏（Issue #1468）。"""
	from unittest.mock import MagicMock

	from boss_agent_cli.commands.favorites import FavoritesResponseInvalid, collect_favorites_items

	platform = MagicMock()
	platform.is_success.return_value = True
	platform.unwrap_data.side_effect = lambda response: response["zpData"]
	platform.job_favorites.return_value = {"code": 0, "zpData": zp_data}

	with pytest.raises(FavoritesResponseInvalid) as excinfo:
		collect_favorites_items(platform)
	assert "职位收藏响应格式无效" in str(excinfo.value)


@patch("boss_agent_cli.commands.favorites.collect_favorites_page")
@patch("boss_agent_cli.commands.favorites.get_platform_instance")
@patch("boss_agent_cli.commands.favorites.AuthManager")
def test_favorites_sync_response_shape_drift_returns_network_error(
	mock_auth_cls, mock_platform_cls, mock_collect, tmp_path,
):
	"""结构漂移不能落成 UNKNOWN/空批次：输出与 list 同类的可重试 NETWORK_ERROR。"""
	from boss_agent_cli.commands.favorites import FavoritesResponseInvalid

	_ctx_mock(mock_platform_cls)
	mock_collect.side_effect = FavoritesResponseInvalid("职位收藏响应格式无效：zpData 不是对象")
	result = CliRunner().invoke(cli, ["--data-dir", str(tmp_path), "--json", "favorites", "sync"])
	assert result.exit_code == 1, result.output
	parsed = json.loads(result.output)
	assert parsed["error"]["code"] == "NETWORK_ERROR"
	assert parsed["error"]["recoverable"] is True
	assert parsed["error"]["recovery_action"] == (
		f"重试；若持续出现，用 boss --data-dir {tmp_path.resolve()} doctor 检查登录态与网络"
	)
	assert _shortlist_items(tmp_path) == []


@patch("boss_agent_cli.commands.favorites.collect_favorites_page")
@patch("boss_agent_cli.commands.favorites.get_platform_instance")
@patch("boss_agent_cli.commands.favorites.AuthManager")
def test_favorites_sync_page_limit_returns_error(mock_auth_cls, mock_platform_cls, mock_collect, tmp_path):
	from boss_agent_cli.commands.favorites import FavoritesPageLimitExceeded

	_ctx_mock(mock_platform_cls)
	mock_collect.side_effect = FavoritesPageLimitExceeded("超过安全分页上限")
	result = CliRunner().invoke(cli, ["--data-dir", str(tmp_path), "--json", "favorites", "sync"])
	assert result.exit_code == 1
	parsed = json.loads(result.output)
	assert parsed["error"]["code"] == "RESULT_LIMIT_REACHED"
	assert parsed["error"]["recoverable"] is True
	assert _shortlist_items(tmp_path) == []


def test_favorites_public_commands_do_not_expose_tag_override():
	runner = CliRunner()
	for command in (["favorites", "list", "--help"], ["favorites", "sync", "--help"]):
		result = runner.invoke(cli, command)
		assert result.exit_code == 0
		assert "--tag" not in result.output


@patch("boss_agent_cli.commands.favorites.get_platform_instance")
@patch("boss_agent_cli.commands.favorites.AuthManager")
def test_favorites_list_not_supported(mock_auth_cls, mock_platform_cls):
	platform = _ctx_mock(mock_platform_cls)
	platform.job_favorites.side_effect = NotImplementedError("job_favorites not supported")
	runner = CliRunner()
	result = runner.invoke(cli, ["--json", "favorites", "list"])
	assert result.exit_code == 1
	parsed = json.loads(result.output)
	assert parsed["error"]["code"] == "NOT_SUPPORTED"


def test_favorites_schema_exposes_subcommands():
	from boss_agent_cli.schema.data import SCHEMA_DATA
	spec = SCHEMA_DATA["commands"]["favorites"]
	assert set(spec["subcommands"].keys()) == {"list", "sync"}
	assert set(spec["options"].keys()) == {"list", "sync"}
	assert "39 个顶层命令" in SCHEMA_DATA["description"]


# ── 边界与合规（维护者 #354 要求覆盖）──────────────────────────


@patch("boss_agent_cli.commands.favorites.get_platform_instance")
@patch("boss_agent_cli.commands.favorites.AuthManager")
def test_favorites_list_empty(mock_auth_cls, mock_platform_cls):
	"""空收藏列表：cardList=[] → ok=True，data=[]，total=0。"""
	platform = _ctx_mock(mock_platform_cls)
	platform.job_favorites.return_value = {"code": 0, "zpData": {"cardList": [], "hasMore": False}}
	runner = CliRunner()
	result = runner.invoke(cli, ["--json", "favorites", "list"])
	assert result.exit_code == 0
	parsed = json.loads(result.output)
	assert parsed["ok"] is True
	assert parsed["data"] == []
	assert parsed["pagination"]["total"] == 0
	assert parsed["pagination"]["status_counts"] == {"active": 0, "inactive": 0, "unknown": 0}


@patch("boss_agent_cli.commands.favorites.get_platform_instance")
@patch("boss_agent_cli.commands.favorites.AuthManager")
def test_favorites_list_auth_expired(mock_auth_cls, mock_platform_cls):
	"""登录态失效（AuthRequired）→ AUTH_REQUIRED 信封，exit 1，recoverable=True。"""
	from boss_agent_cli.auth.manager import AuthRequired
	platform = _ctx_mock(mock_platform_cls)
	platform.job_favorites.side_effect = AuthRequired("登录状态已失效")
	runner = CliRunner()
	result = runner.invoke(cli, ["--json", "favorites", "list"])
	assert result.exit_code == 1
	parsed = json.loads(result.output)
	assert parsed["ok"] is False
	assert parsed["error"]["code"] == "AUTH_REQUIRED"
	assert parsed["error"]["recoverable"] is True


def test_favorites_not_blocked_in_assisted_mode():
	"""favorites 不登记 compliance，assisted 默认模式放行（不在 low_risk blocked 清单）。"""
	from boss_agent_cli.compliance import low_risk_blocked_commands
	blocked = low_risk_blocked_commands()
	assert not any(cmd.startswith("favorites") for cmd in blocked)


def test_favorites_fixture_drives_card_mapping():
	"""脱敏 fixture（真实字段名，C1 实测）验证 _card_to_shortlist_item 映射，锁字段名。"""
	import json
	from pathlib import Path
	from boss_agent_cli.commands.favorites import _card_to_shortlist_item
	fixture_path = Path(__file__).parent / "fixtures" / "favorites_card.json"
	cards = json.loads(fixture_path.read_text(encoding="utf-8"))["zpData"]["cardList"]
	item = _card_to_shortlist_item(cards[0])
	assert item["security_id"] == "sec_sample_REDACTED"
	assert item["job_id"] == "job_sample_REDACTED"
	assert item["title"] == "示例职位标题"
	assert item["company"] == "示例公司"
	assert item["salary"] == "12-24K"
	assert item["city"] == "北京"
	assert item["job_status"] == "active"
	assert item["source"] == "favorites"

	assert _card_to_shortlist_item(cards[1])["job_status"] == "inactive"

	cards[0]["jobLabels"] = "not-a-list"
	assert _card_to_shortlist_item(cards[0])["tags"] == []

	assert _card_to_shortlist_item({})["job_status"] == "unknown"
	assert _card_to_shortlist_item({"jobValidStatus": True})["job_status"] == "unknown"
