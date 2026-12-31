"""BossRecruiterClient unit tests — mock httpx + browser channels."""

import json
import shutil
import subprocess
from unittest.mock import MagicMock, patch

import pytest

from boss_agent_cli.api.recruiter_client import BossRecruiterClient
from boss_agent_cli.api import recruiter_endpoints as ep


def _make_auth(token=None):
	auth = MagicMock()
	auth.get_token.return_value = token or {
		"cookies": {"wt2": "fake"},
		"stoken": "fake_stoken",
		"user_agent": "TestAgent",
	}
	return auth


def test_friend_list_calls_post():
	auth = _make_auth()
	client = BossRecruiterClient(auth)
	mock_result = {"code": 0, "zpData": {"list": []}}
	with patch.object(client, "_request", return_value=mock_result) as mock_req:
		result = client.friend_list(page=1)
		mock_req.assert_called_once_with("POST", ep.BOSS_FRIEND_LIST_URL, data={"labelId": 0, "page": 1})
		assert result == mock_result
	client.close()


def test_greet_list_calls_get():
	auth = _make_auth()
	client = BossRecruiterClient(auth)
	mock_result = {"code": 0, "zpData": {"list": []}}
	with patch.object(client, "_request", return_value=mock_result) as mock_req:
		result = client.greet_list(page=1, job_id="abc")
		mock_req.assert_called_once_with(
			"GET",
			ep.BOSS_GREET_LIST_URL,
			params={"page": 1, "encJobId": "abc"},
		)
		assert result == mock_result
	client.close()


def test_search_geeks_calls_get():
	auth = _make_auth()
	client = BossRecruiterClient(auth)
	mock_result = {"code": 0, "zpData": {"list": []}}
	with patch.object(client, "_request", return_value=mock_result) as mock_req:
		result = client.search_geeks("Python", city="101010100", page=2)
		mock_req.assert_called_once_with(
			"GET",
			ep.BOSS_SEARCH_GEEK_URL,
			params={
				"page": 2,
				"keywords": "Python",
				"tag": "",
				"city": "101010100",
				"gender": "-1",
				"experience": "-1,-1",
				"salary": "-1,-1",
				"age": "-1,-1",
				"applyStatus": "-1",
				"degree": "-1,-1",
				"switchFreq": 0,
				"manageExperience": 0,
				"geekJobRequirements": 0,
				"exchangeResume": 0,
				"viewResume": 0,
				"firstDegree": 0,
				"queryAnd": 0,
				"source": 4,
				"activeness": 0,
				"defaultCondition": 2,
				"hasRcd": 0,
				"filterParams": '{"sortType":1,"region":{"cityCode":"101010100","cityName":"","areas":[]},"overSeaWorkExperience":0,"overSeaWorkLanguage":0,"overSeaWorkWill":0,"manageExperience":0}',
			},
		)
		assert result == mock_result
	client.close()


def test_search_geeks_forwards_new_filters():
	auth = _make_auth()
	client = BossRecruiterClient(auth)
	mock_result = {"code": 0, "zpData": {"list": []}}
	with patch.object(client, "_request", return_value=mock_result) as mock_req:
		result = client.search_geeks(
			"Python",
			page=3,
			job_id="job123",
			experience="3,5",
			degree="201,201",
			age="20,30",
			school_level="1101",
			activeness="2",
			source="5",
			salary="-1,3",
			select=True,
		)
		params = mock_req.call_args.kwargs["params"]
		assert params["jobId"] == "job123"
		assert params["experience"] == "3,5"
		assert params["degree"] == "201,201"
		assert params["age"] == "20,30"
		assert params["schoolLevel"] == "1101"
		assert params["activeness"] == "2"
		assert params["source"] == "5"
		assert params["salary"] == "-1,3"
		assert params["select"] == "true"
		assert params["page"] == 3
		assert result == mock_result
	client.close()


def test_search_geeks_filter_params_city_defaults_to_nationwide():
	auth = _make_auth()
	client = BossRecruiterClient(auth)
	mock_result = {"code": 0, "zpData": {"list": []}}
	with patch.object(client, "_request", return_value=mock_result) as mock_req:
		client.search_geeks("Python")
		params = mock_req.call_args.kwargs["params"]
		filter_params = json.loads(params["filterParams"])
		assert params["city"] == "-2"
		assert filter_params["region"]["cityCode"] == "-2"
	client.close()


def test_view_geek_calls_get():
	auth = _make_auth()
	client = BossRecruiterClient(auth)
	mock_result = {"code": 0, "zpData": {"name": "测试候选人"}}
	with patch.object(client, "_request", return_value=mock_result) as mock_req:
		result = client.view_geek("g1", "j1", security_id="s1")
		mock_req.assert_called_once_with(
			"GET",
			ep.BOSS_VIEW_GEEK_URL,
			params={"uid": "g1", "encryptJid": "j1", "securityId": "s1"},
			extra_headers={"x-requested-with": "XMLHttpRequest"},
		)
		assert result == mock_result
	client.close()


def _retired_view_geek_payload():
	return {
		"code": 0,
		"message": "旧简历接口已下线，请关闭相关插件后刷新页面重试",
		"zpData": {},
		"__cli_endpoint_hint__": ep.BOSS_VIEW_GEEK_URL,
	}


def test_view_geek_cdp_reads_page_after_retired_response():
	auth = _make_auth()
	client = BossRecruiterClient(auth, cdp_url="http://127.0.0.1:9333")
	browser = MagicMock()
	browser.evaluate_js.return_value = {
		"ok": True,
		"geekDetailInfo": {"geekBaseInfo": {"name": "测试候选人", "ageDesc": "3年"}},
	}
	with (
		patch.object(client, "_get_browser", return_value=browser),
		patch.object(client, "_request", return_value=_retired_view_geek_payload()) as mock_req,
	):
		result = client.view_geek("g1", "j1", security_id="s1")
	assert result["code"] == 0
	assert result["zpData"]["geekDetailInfo"]["geekBaseInfo"]["name"] == "测试候选人"
	mock_req.assert_called_once()
	assert mock_req.call_args.kwargs["params"] == {"uid": "g1", "encryptJid": "j1", "securityId": "s1"}
	script, arg = browser.evaluate_js.call_args.args
	assert "sigx" not in script and "getFingerprint" not in script
	assert arg == {"geek_id": "g1", "job_id": "j1", "security_id": "s1"}
	client.close()


def test_view_geek_cdp_keeps_direct_response_when_it_is_not_retired():
	auth = _make_auth()
	client = BossRecruiterClient(auth, cdp_url="http://127.0.0.1:9333")
	browser = MagicMock()
	mock_result = {"code": 0, "zpData": {"geekDetailInfo": {"geekBaseInfo": {"name": "测试候选人"}}}}
	with (
		patch.object(client, "_get_browser", return_value=browser),
		patch.object(client, "_request", return_value=mock_result),
	):
		result = client.view_geek("g1", "j1", security_id="s1")
	assert result == mock_result
	browser.evaluate_js.assert_not_called()
	client.close()


def test_view_geek_cdp_keeps_retired_response_when_page_has_no_resume():
	auth = _make_auth()
	client = BossRecruiterClient(auth, cdp_url="http://127.0.0.1:9333")
	browser = MagicMock()
	browser.evaluate_js.return_value = {"ok": False, "error": "page_resume_api_missing"}
	retired = _retired_view_geek_payload()
	with (
		patch.object(client, "_get_browser", return_value=browser),
		patch.object(client, "_request", return_value=retired),
	):
		result = client.view_geek("g1", "j1", security_id="s1")
	assert result == retired
	client.close()


def test_view_geek_cdp_ignores_empty_page_payload():
	auth = _make_auth()
	client = BossRecruiterClient(auth, cdp_url="http://127.0.0.1:9333")
	browser = MagicMock()
	browser.evaluate_js.return_value = {"ok": True, "geekDetailInfo": {"geekBaseInfo": {}}}
	retired = _retired_view_geek_payload()
	with (
		patch.object(client, "_get_browser", return_value=browser),
		patch.object(client, "_request", return_value=retired),
	):
		result = client.view_geek("g1", "j1", security_id="s1")
	assert result == retired
	client.close()


_PAGE_RESUME_HARNESS = r"""
const dialogs = [];
const wrong = {
	__vue__: {
		geekInfo: {securityId: 'other-security'},
		resumeInfo: {geekBaseInfo: {name: '其他人'}, mobile: 'SHOULD_NOT_COPY'},
		$children: [],
	},
};
const inner = {
	geekInfo: {securityId: 'sec-token-should-not-leak'},
	resumeInfo: {},
	$children: [],
};
const pending = {
	__vue__: {
		$options: {name: 'transition'},
		resumeInfo: {},
		$children: [],
	},
	querySelectorAll() {
		return [{__vue__: inner}];
	},
	querySelector(selector) {
		if (selector === '.close-btn') return {click() { pending.closed = true; }};
		return null;
	},
};
dialogs.push(wrong, pending);
global.document = {
	querySelectorAll: () => dialogs,
};
global.window = {top: {iBossRoot: {resume: {
	newChatResumeViewer(geek, option) {
		if (option.source !== 1 || option.from !== 'new-chat') throw new Error('unexpected option');
		if (geek.securityId !== 'sec-token-should-not-leak') throw new Error('unexpected geek');
		setTimeout(() => {
			inner.resumeInfo = {
				geekBaseInfo: {name: '测试候选人', ageDesc: '5年', phone: '000', userId: 1},
				geekWorkExpList: [{company: '示例公司'}],
				mobile: 'SHOULD_NOT_COPY',
				securityId: 'sec-token-should-not-leak',
			};
		}, 30);
	},
}}}};
const fn = __SCRIPT__;
fn({geek_id: 'geek-1', job_id: 'job-1', security_id: 'sec-token-should-not-leak'}).then((result) => {
	console.log(JSON.stringify(result));
});
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="需要 node 运行页面脚本")
def test_online_resume_script_reads_official_dialog_fields(tmp_path):
	from boss_agent_cli.api.recruiter_client import _ONLINE_RESUME_JS

	script = tmp_path / "resume-page.js"
	script.write_text(_PAGE_RESUME_HARNESS.replace("__SCRIPT__", _ONLINE_RESUME_JS), encoding="utf-8")
	# 与其它 Node 回归同一预算：CI 冷启动卡顿可超过 10s（Issue #1029）。
	completed = subprocess.run(["node", str(script)], capture_output=True, text=True, check=True, timeout=30)
	result = json.loads(completed.stdout)
	assert result["ok"] is True
	info = result["geekDetailInfo"]
	assert info["geekBaseInfo"]["name"] == "测试候选人"
	assert info["geekBaseInfo"]["ageDesc"] == "5年"
	assert "phone" not in info["geekBaseInfo"]
	assert "userId" not in info["geekBaseInfo"]
	assert info["geekWorkExpList"][0]["company"] == "示例公司"
	assert "mobile" not in info
	assert "securityId" not in info
	assert "其他人" not in completed.stdout
	assert "sec-token-should-not-leak" not in completed.stdout
	assert result["closed"] is True
	assert "sigx" not in _ONLINE_RESUME_JS
	assert "getFingerprint" not in _ONLINE_RESUME_JS
	assert "view/geek/info/v2" not in _ONLINE_RESUME_JS
	assert "wasm-auth/challenge" not in _ONLINE_RESUME_JS


def test_send_message_calls_browser():
	auth = _make_auth()
	client = BossRecruiterClient(auth)
	mock_result = {"code": 0, "zpData": {}}
	with patch.object(client, "_browser_request", return_value=mock_result) as mock_br:
		result = client.send_message(12345, "你好")
		mock_br.assert_called_once_with(
			"POST",
			ep.BOSS_SEND_MESSAGE_URL,
			data={"gid": 12345, "content": "你好"},
		)
		assert result == mock_result
	client.close()


def test_send_message_by_friend_happy_path():
	"""A' 路径：friend_detail → evaluate_js_with_chat_events → WS 证据命中。"""
	auth = _make_auth()
	client = BossRecruiterClient(auth)
	friend_detail_resp = {
		"code": 0,
		"zpData": {
			"friendList": [
				{
					"uid": 12345,
					"encryptUid": "enc-u",
					"encryptJobId": "enc-j",
					"securityId": "sec-s",
					"friendSource": 0,
					"name": "Tester",
				}
			]
		},
	}
	with (
		patch.object(client, "_request", return_value=friend_detail_resp),
		patch.object(client, "_get_browser") as mock_get_browser,
	):
		mock_browser = MagicMock()
		mock_browser.evaluate_js_with_chat_events.return_value = {
			"value": {"ok": True, "log": ["geekClick called", "sendText returned undefined"]},
			"events": [{"kind": "ws_send", "bytes": 194, "utf8_bits": ["你好"]}],
		}
		mock_get_browser.return_value = mock_browser

		client.chat_history = MagicMock(
			side_effect=[
				{"code": 0, "zpData": {"messages": []}},
				{
					"code": 0,
					"zpData": {
						"messages": [{"mid": 7, "from": {"uid": 9}, "to": {"uid": 12345}, "body": {"text": "你好"}}]
					},
				},
			]
		)
		result = client.send_message_by_friend(12345, "你好")
		assert result["code"] == 0
		assert "events" not in result["zpData"]
		# 验证 friendData 拼装：uid → friendId, uniqueId 由 friendId-friendSource 拼成
		js_arg = mock_browser.evaluate_js_with_chat_events.call_args[0][1]
		assert js_arg["targetFriendId"] == 12345
		assert js_arg["friendData"]["friendId"] == 12345
		assert js_arg["friendData"]["uniqueId"] == "12345-0"
		assert js_arg["content"] == "你好"
	client.close()


def test_send_message_by_friend_no_friend_returns_error():
	"""friend_detail 返回空列表时，返回 code=-1 错误信封。"""
	auth = _make_auth()
	client = BossRecruiterClient(auth)
	with patch.object(client, "_request", return_value={"code": 0, "zpData": {"friendList": []}}):
		result = client.send_message_by_friend(99999, "x")
		assert result["code"] == -1
		assert "friend_detail" in result["message"]
		assert result["zpData"]["action"] == "reply"
		assert result["zpData"]["friendId"] == 99999
		assert result["zpData"]["ok"] is False
		assert result["zpData"]["ws_evidence"]["matched_ws_count"] == 0
		# 写前的 friend_detail 读取失败必须带阶段标记：命令层按只读契约输出，
		# 不能把这次从未发出的回复报成「结果未知」（Issue #3446）。
		assert result["__cli_error_stage__"] == "precheck"
	client.close()


def test_exchange_request_by_friend_uses_frontend_component():
	"""exchange_request_by_friend 走 geekClick + ExchangePhone/Resume.handleExChange 前端链路。"""
	auth = _make_auth()
	client = BossRecruiterClient(auth)
	friend = {
		"uid": 1,
		"encryptUid": "u",
		"encryptJobId": "j",
		"encryptExpectId": None,
		"securityId": "sec-old",
		"name": "Tester",
		"friendSource": 0,
	}
	friend_detail_resp = {"code": 0, "zpData": {"friendList": [friend]}}
	page_response = {
		"ok": True,
		"componentName": "ExchangePhone",
		"confirmed": True,
		"log": ["geekClick called", "found ExchangePhone type=1", "handleExChange returned"],
	}
	with (
		patch.object(client, "_request", return_value=friend_detail_resp),
		patch.object(client, "_get_browser") as mock_get_browser,
	):
		mock_browser = MagicMock()
		mock_browser.evaluate_js_with_chat_events.return_value = {
			"value": page_response,
			"events": [{"kind": "ws_send", "bytes": 194, "utf8_bits": ["请求交换联系方式"]}],
		}
		mock_get_browser.return_value = mock_browser

		client.chat_history = MagicMock(
			side_effect=[
				{"code": 0, "zpData": {"messages": []}},
				{
					"code": 0,
					"zpData": {
						"messages": [
							{"mid": 7, "from": {"uid": 9}, "to": {"uid": 1}, "body": {"text": "请求交换联系方式"}}
						]
					},
				},
			]
		)
		result = client.exchange_request_by_friend(1, exchange_type=1)
		assert result["code"] == 0
		assert result["zpData"]["friendId"] == 1
		assert result["zpData"]["componentName"] == "ExchangePhone"
		assert result["zpData"]["exchange_type"] == 1
		assert result["zpData"]["matched_ws_count"] == 1
		js_arg = mock_browser.evaluate_js_with_chat_events.call_args[0][1]
		assert js_arg["componentName"] == "ExchangePhone"
		assert js_arg["targetFriendId"] == 1
	assert js_arg["friendData"]["uniqueId"] == "1-0"
	client.close()


def test_exchange_request_by_friend_maps_wechat_to_exchangewx():
	"""exchange_type=2 应命中 ExchangeWx 前端组件。"""
	auth = _make_auth()
	client = BossRecruiterClient(auth)
	friend_detail_resp = {
		"code": 0,
		"zpData": {
			"friendList": [
				{
					"uid": 1,
					"encryptUid": "u",
					"encryptJobId": "j",
					"securityId": "s",
					"name": "Tester",
					"friendSource": 0,
				}
			]
		},
	}
	with (
		patch.object(client, "_request", return_value=friend_detail_resp),
		patch.object(client, "_get_browser") as mock_get_browser,
	):
		mock_browser = MagicMock()
		mock_browser.evaluate_js_with_chat_events.return_value = {
			"value": {"ok": True, "componentName": "ExchangeWx", "confirmed": True, "log": []},
			"events": [{"kind": "ws_send", "bytes": 194, "utf8_bits": ["请求交换联系方式"]}],
		}
		mock_get_browser.return_value = mock_browser

		client.chat_history = MagicMock(
			side_effect=[
				{"code": 0, "zpData": {"messages": []}},
				{
					"code": 0,
					"zpData": {
						"messages": [
							{"mid": 7, "from": {"uid": 9}, "to": {"uid": 1}, "body": {"text": "请求交换联系方式"}}
						]
					},
				},
			]
		)
		result = client.exchange_request_by_friend(1, exchange_type=2)
		assert result["code"] == 0
		js_arg = mock_browser.evaluate_js_with_chat_events.call_args[0][1]
		assert js_arg["componentName"] == "ExchangeWx"
	client.close()


def test_exchange_request_by_friend_page_error_propagated():
	"""页面侧 Exchange 组件失败时，错误信息进入 CLI 信封。"""
	auth = _make_auth()
	client = BossRecruiterClient(auth)
	friend_detail_resp = {
		"code": 0,
		"zpData": {
			"friendList": [
				{
					"uid": 1,
					"encryptUid": "u",
					"encryptJobId": "j",
					"securityId": "s",
					"name": "Tester",
					"friendSource": 0,
				}
			]
		},
	}
	with (
		patch.object(client, "_request", return_value=friend_detail_resp),
		patch.object(client, "_get_browser") as mock_get_browser,
	):
		mock_browser = MagicMock()
		mock_browser.evaluate_js_with_chat_events.return_value = {
			"value": {"ok": False, "error": "ExchangeResume Vue component not found", "log": []},
			"events": [],
		}
		mock_get_browser.return_value = mock_browser

		result = client.exchange_request_by_friend(1, exchange_type=4)
		assert result["code"] == -1
		assert "ExchangeResume" in result["message"]
		assert result["zpData"]["error"] == "ExchangeResume Vue component not found"
		assert result["zpData"]["action"] == "exchange"
		assert result["zpData"]["friendId"] == 1
		assert result["zpData"]["exchange_type"] == 4
	client.close()


@pytest.mark.skipif(shutil.which("node") is None, reason="需要 node 运行页面脚本")
def test_send_message_by_friend_switch_timeout_is_replay_safe(tmp_path):
	"""执行实际页面脚本：会话切换超时，不调用 sendText，返回 MESSAGE_NOT_SENT。"""
	auth = _make_auth()
	client = BossRecruiterClient(auth)
	friend_detail_resp = {
		"code": 0,
		"zpData": {
			"friendList": [{"uid": 1, "encryptUid": "u", "encryptJobId": "j", "securityId": "s", "friendSource": 0}]
		},
	}
	probe_result = {}

	def evaluate(script, args, *, listen_ms):
		# 只缩短超时预算；保留生产脚本的 geekClick、轮询与早退分支。
		probe = f"""
		let sends = 0;
		const editor = {{
			conversation$: {{friendId: 2}},
			sendText() {{ sends++; }},
		}};
		const geekList = {{$options: {{name: 'geek-list'}}, geekClick() {{}}}};
		globalThis.document = {{
			querySelector(selector) {{
				if (selector === '.chat-user') return {{__vue__: geekList}};
				if (selector === '.boss-chat-editor-input') return {{parentElement: {{__vue__: editor}}}};
				return null;
			}},
		}};
		const result = await ({script})({json.dumps({**args, "switchTimeoutMs": 300})});
		process.stdout.write(JSON.stringify({{result, sends}}));
		"""
		path = tmp_path / "send-switch-timeout.mjs"
		path.write_text(probe, encoding="utf-8")
		completed = subprocess.run(["node", str(path)], capture_output=True, text=True, timeout=30, check=True)
		probe_result.update(json.loads(completed.stdout))
		return {"value": probe_result["result"], "events": []}

	with (
		patch.object(client, "_request", return_value=friend_detail_resp),
		patch.object(client, "_get_browser") as mock_get_browser,
	):
		mock_get_browser.return_value.evaluate_js_with_chat_events.side_effect = evaluate
		client.chat_history = MagicMock(return_value={"code": 0, "zpData": {"messages": []}})

		result = client.send_message_by_friend(1, "x")
		assert probe_result["sends"] == 0
		assert probe_result["result"]["log"] == ["geekClick called"]
		assert probe_result["result"]["error"] == "editor did not switch to target friend in 300ms"
		assert result["code"] == -1
		assert result["__cli_error_code__"] == "MESSAGE_NOT_SENT"
		details = result["__cli_error_details__"]
		assert details["send_attempted"] is False
		assert details["request_sent"] is False
		assert details["outcome_unknown"] is False
		assert details["replay_safe"] is True
		client.chat_history.assert_called_once_with(1, count=20, retry=False)
	client.close()


def test_send_message_by_friend_page_error_propagated():
	"""页面侧 ok=false 时，错误信息进入 CLI 信封。"""
	auth = _make_auth()
	client = BossRecruiterClient(auth)
	friend_detail_resp = {
		"code": 0,
		"zpData": {
			"friendList": [{"uid": 1, "encryptUid": "u", "encryptJobId": "j", "securityId": "s", "friendSource": 0}]
		},
	}
	with (
		patch.object(client, "_request", return_value=friend_detail_resp),
		patch.object(client, "_get_browser") as mock_get_browser,
	):
		mock_browser = MagicMock()
		mock_browser.evaluate_js_with_chat_events.return_value = {
			"value": {"ok": False, "error": "geek-list Vue component not at .chat-user", "log": []},
			"events": [],
		}
		mock_get_browser.return_value = mock_browser

		result = client.send_message_by_friend(1, "x")
		assert result["code"] == -1
		assert "geek-list Vue" in result["message"]
		assert result["zpData"]["action"] == "reply"
	client.close()


def test_send_message_by_friend_sendtext_failure_remains_unknown():
	"""sendText 已调用但失败时不能降级为可重试的 MESSAGE_NOT_SENT。"""
	auth = _make_auth()
	client = BossRecruiterClient(auth)
	friend_detail_resp = {
		"code": 0,
		"zpData": {
			"friendList": [{"uid": 1, "encryptUid": "u", "encryptJobId": "j", "securityId": "s", "friendSource": 0}]
		},
	}
	with (
		patch.object(client, "_request", return_value=friend_detail_resp),
		patch.object(client, "_get_browser") as mock_get_browser,
	):
		mock_browser = MagicMock()
		mock_browser.evaluate_js_with_chat_events.return_value = {
			"value": {"ok": False, "send_attempted": True, "error": "sendText threw", "log": []},
			"events": [],
		}
		mock_get_browser.return_value = mock_browser

		result = client.send_message_by_friend(1, "x")
		assert result["code"] == -1
		assert result["__cli_error_code__"] == "ACTION_UNCONFIRMED"
		assert result["zpData"]["send_attempted"] is True
	client.close()


def test_send_message_by_friend_without_real_ws_send_returns_error():
	"""只出现 suggestion 等旁路流量时，不应乐观判成功。"""
	auth = _make_auth()
	client = BossRecruiterClient(auth)
	private_message = "候选人张三问薪资 30K 可否远程"
	friend_detail_resp = {
		"code": 0,
		"zpData": {
			"friendList": [{"uid": 1, "encryptUid": "u", "encryptJobId": "j", "securityId": "s", "friendSource": 0}]
		},
	}
	with (
		patch.object(client, "_request", return_value=friend_detail_resp),
		patch.object(client, "_get_browser") as mock_get_browser,
	):
		mock_browser = MagicMock()
		mock_browser.evaluate_js_with_chat_events.return_value = {
			"value": {"ok": True, "log": ["sendText returned undefined"]},
			"events": [{"kind": "ws_send", "bytes": 156, "utf8_bits": ["/message/suggest", private_message]}],
		}
		mock_get_browser.return_value = mock_browser

		result = client.send_message_by_friend(1, "x")
		assert result["code"] == -1
		assert "页面动作未在目标聊天记录中得到确认" in result["message"]
		assert result["zpData"]["ws_evidence"]["matched_ws_count"] == 0
		assert "sample_bits" not in result["zpData"]["ws_evidence"]
		# 失败 details 要说明历史回读确实跑过、命中了多少：只给 ws_evidence
		# 时无法区分「没回读」和「回读了但没命中」。
		assert result["zpData"]["history_checked"] is True
		assert result["zpData"]["history_matched_count"] == 0
		assert result["zpData"]["history_attempts"] == 4
		assert result["zpData"]["history_new_count"] == 0
		assert result["zpData"]["history_self_count"] == 0
		assert result["zpData"]["history_recipient_count"] == 0
		assert private_message not in json.dumps(result, ensure_ascii=False)
	client.close()


def test_chat_ws_evidence_counts_frames_without_readable_text():
	"""有发送帧但提取不到文本时，诊断要能和「没有发送帧」区分开（#735）。"""
	client = BossRecruiterClient(_make_auth())
	events = [
		{"kind": "ws_send", "bytes": 120, "utf8_bits": ["hello"]},
		{"kind": "ws_send", "bytes": 300},
		{"kind": "ws_recv", "bytes": 40, "utf8_bits": ["hello"]},
	]
	evidence = client._chat_ws_evidence(events, ["hello"])
	assert evidence == {
		"event_count": 3,
		"ws_send_count": 2,
		"ws_send_without_text": 1,
		"matched_ws_count": 1,
	}
	client.close()


def test_exchange_history_evidence_reports_funnel_counts():
	"""回读诊断要能指出卡在「新消息 / 自己发出 / 收件人」哪一步（#735）。"""
	client = BossRecruiterClient(_make_auth())
	client.chat_history = MagicMock(
		return_value={
			"code": 0,
			"zpData": {
				"messages": [
					{"mid": 1, "time": 1000, "from": {"uid": 999}, "body": {"text": "hello"}},
					{"mid": 2, "time": 2000, "body": {"text": "hello"}},
				]
			},
		}
	)

	evidence = client._exchange_history_evidence(
		7, ("hello",), exchange_type=0, baseline_mids=None, since_ms=0
	)

	assert evidence["new_count"] == 2
	assert evidence["self_count"] == 1
	assert evidence["recipient_count"] == 1
	assert evidence["matched_count"] == 1
	client.close()


def test_exchange_request_by_friend_without_real_ws_send_returns_error():
	"""exchange 也必须命中真实 chat WS 帧，DOM 文案不足以判成功。"""
	auth = _make_auth()
	client = BossRecruiterClient(auth)
	friend_detail_resp = {
		"code": 0,
		"zpData": {
			"friendList": [{"uid": 1, "encryptUid": "u", "encryptJobId": "j", "securityId": "s", "friendSource": 0}]
		},
	}
	with (
		patch.object(client, "_request", return_value=friend_detail_resp),
		patch.object(client, "_get_browser") as mock_get_browser,
		patch("boss_agent_cli.api.recruiter_client.time.sleep"),
	):
		mock_browser = MagicMock()
		mock_browser.evaluate_js_with_chat_events.return_value = {
			"value": {
				"ok": True,
				"componentName": "ExchangeResume",
				"confirmed": True,
				"log": ["handleExChange returned"],
			},
			"events": [{"kind": "ws_send", "bytes": 156, "utf8_bits": ["/message/suggest", "query"]}],
		}
		mock_get_browser.return_value = mock_browser

		result = client.exchange_request_by_friend(1, exchange_type=4)
		assert result["code"] == -1
		assert result["__cli_error_code__"] == "ACTION_UNCONFIRMED"
		assert "boss hr chatmsg 1" in result["message"]
		assert result["zpData"]["action"] == "exchange"
		assert result["zpData"]["ws_evidence"]["matched_ws_count"] == 0
	client.close()


def test_list_jobs_calls_get():
	auth = _make_auth()
	client = BossRecruiterClient(auth)
	mock_result = {"code": 0, "zpData": {"list": []}}
	with patch.object(client, "_request", return_value=mock_result) as mock_req:
		result = client.list_jobs()
		mock_req.assert_called_once_with("GET", ep.BOSS_JOB_LIST_URL, params={"page": 1})
		assert result == mock_result
	client.close()


def test_job_offline_calls_browser():
	auth = _make_auth()
	client = BossRecruiterClient(auth)
	mock_result = {"code": 0, "zpData": {}}
	with patch.object(client, "_browser_request", return_value=mock_result) as mock_br:
		result = client.job_offline("enc123")
		mock_br.assert_called_once_with(
			"POST",
			ep.BOSS_JOB_OFFLINE_URL,
			data={"encryptJobId": "enc123"},
		)
		assert result == mock_result
	client.close()


def test_close_is_idempotent():
	auth = _make_auth()
	client = BossRecruiterClient(auth)
	client.close()
	client.close()  # Should not raise


def test_context_manager():
	auth = _make_auth()
	with BossRecruiterClient(auth) as client:
		assert client is not None


def test_chat_action_missing_tab_is_not_reported_as_unconfirmed():
	"""聊天页不存在是执行前的确定性失败，不能报「动作可能已生效」（Issue #1424）。"""
	from boss_agent_cli.api.browser_client import RecruiterChatTabRequired

	client = BossRecruiterClient(_make_auth())
	browser = MagicMock()
	browser.evaluate_js.side_effect = RecruiterChatTabRequired()

	with (
		patch.object(client, "_check_cdp_risk_lock_raw"),
		patch.object(client, "_get_browser", return_value=browser),
	):
		with pytest.raises(RecruiterChatTabRequired):
			client._run_chat_frontend_action_unpaced(
				friend_data={"friendId": 1},
				action_js="",
				require_security_id=False,
				settle_ms=0,
			)
	client.close()


def test_pick_chat_target_ws_raises_pre_dispatch_error_when_cdp_http_unreachable(monkeypatch):
	"""CDP HTTP /json 不可达发生在脚本发送前：必须是具名异常（Issue #1455）。"""
	import urllib.request

	from boss_agent_cli.api.browser_client import ChatTabCdpUnreachable, _pick_chat_target_ws

	def _boom(*args, **kwargs):
		raise OSError("connection refused")

	monkeypatch.setattr(urllib.request, "urlopen", _boom)

	with pytest.raises(ChatTabCdpUnreachable):
		_pick_chat_target_ws("http://127.0.0.1:9222")


def test_exchange_request_propagates_cdp_unreachable_before_dispatch():
	"""未派发的 CDP 失败不能被吞成 ACTION_UNCONFIRMED（Issue #1455）。"""
	from boss_agent_cli.api.browser_client import ChatTabCdpUnreachable

	client = BossRecruiterClient(_make_auth())
	friend_detail_resp = {
		"code": 0,
		"zpData": {
			"friendList": [{"uid": 1, "encryptUid": "u", "encryptJobId": "j", "securityId": "s", "friendSource": 0}]
		},
	}
	with (
		patch.object(client, "_request", return_value=friend_detail_resp),
		patch.object(client, "_get_browser") as mock_get_browser,
		patch("boss_agent_cli.api.recruiter_client.time.sleep"),
	):
		mock_browser = MagicMock()
		mock_browser.evaluate_js_with_chat_events.side_effect = ChatTabCdpUnreachable("cannot reach CDP")
		mock_get_browser.return_value = mock_browser

		with pytest.raises(ChatTabCdpUnreachable):
			client.exchange_request_by_friend(1, exchange_type=4)
	client.close()


def test_page_risk_failure_keeps_token_expired_distinct_from_environment_risk():
	"""code 37 token 失效不是环境风险：不得写「风控」字样或声明风险锁（Issue #1456）。"""
	client = BossRecruiterClient(_make_auth())

	response = client._page_risk_failure(
		action="reply",
		friend_id=7,
		risk={"code": 37, "message": "登录状态已失效，请重新登录", "path": "/wapi/zpchat/message/send"},
		result={"ok": False, "log": []},
		events=[],
		expected_bits=["hi"],
	)

	assert response["__cli_error_code__"] == "TOKEN_REFRESH_FAILED"
	assert "风控" not in response["message"]
	assert "risk_lock" not in response["__cli_error_details__"]
	assert response["zpData"]["page_risk"]["code"] == 37
	client.close()


def test_page_error_message_never_echoes_sensitive_fields():
	"""分页错误只取白名单标量，token / 手机号 / 大字段不得进入错误消息。"""
	token = "tok_" + "live_" + "5f3c9a2e"
	phone = "138" + "0013" + "8000"
	large = "x" * 5000
	result = {
		"ok": False,
		"error": "component missing",
		"token": token,
		"phone": phone,
		"payload": large,
		"nested": {"secret": token},
	}

	message = BossRecruiterClient._page_error_message(result)

	assert message == "component missing"
	for leaked in (token, phone, large, "payload", "nested"):
		assert leaked not in message


def test_page_error_message_ignores_non_scalar_safe_fields():
	"""白名单字段不是标量时也不得回显，退化为固定文案。"""
	token = "tok_" + "live_" + "5f3c9a2e"
	result = {"error": {"message": "boom", "token": token}, "token": token}

	message = BossRecruiterClient._page_error_message(result)

	assert message == "页面未返回可用的结果"
	assert token not in message
	assert "boom" not in message


def test_page_error_message_unknown_structure_uses_fixed_text():
	"""非 dict 的原始对象不得用 repr 回显。"""

	class OpaquePageResult:
		def __repr__(self) -> str:
			return "OpaquePageResult(token='" + "tok_" + "live_" + "5f3c9a2e" + "', phone='138" + "0013" + "8000')"

	message = BossRecruiterClient._page_error_message(OpaquePageResult())

	assert message == "页面返回了非预期结果"
	assert "tok_" + "live_" + "5f3c9a2e" not in message
	assert "138" + "0013" + "8000" not in message


def test_page_error_message_truncates_oversized_error_text():
	"""白名单字段过长时截断，避免把大对象整段写进日志。"""
	message = BossRecruiterClient._page_error_message({"error": "E" * 5000})

	assert len(message) == 300
	assert message == "E" * 300
