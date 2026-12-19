import json
from unittest.mock import MagicMock, patch

import pytest
from click.testing import CliRunner

from boss_agent_cli.auth.curl_import import parse_curl_auth
from boss_agent_cli.auth.manager import AuthManager, AuthRequired
from boss_agent_cli.schema.data import SCHEMA_DATA
from boss_agent_cli.main import cli


_CURL = "curl 'https://www.zhipin.com/wapi/test' -b 'wt2=test-session; bst=current; __zp_stoken__=test-stoken'"


def test_parse_curl_keeps_native_token_shape_only():
	result = parse_curl_auth(
		_CURL + " -H 'User-Agent: TestAgent' -H 'zp_token: stale' "
		"-H 'traceid: discard' --data-raw 'friendIds=discard'"
	)
	assert result == {
		"cookies": {"wt2": "test-session", "bst": "current", "__zp_stoken__": "test-stoken"},
		"stoken": "test-stoken", "user_agent": "TestAgent",
	}


def test_parse_curl_keeps_boss_auth_cookie_allowlist():
	result = parse_curl_auth(
		"curl 'https://www.zhipin.com/wapi/test' "
		"-b 'wt2=test-session; __zp_stoken__=test-stoken; bst=test-bst; wbg=test-wbg; zp_at=test-zp-at'"
	)
	assert result["cookies"] == {
		"wt2": "test-session",
		"__zp_stoken__": "test-stoken",
		"bst": "test-bst",
		"wbg": "test-wbg",
		"zp_at": "test-zp-at",
	}
	assert result["stoken"] == "test-stoken"


@pytest.mark.parametrize("name", ["_ga", "Hm_lvt_test", "sessionid", "irrelevant"])
def test_parse_curl_filters_unrelated_cookies(name):
	result = parse_curl_auth(
		f"curl 'https://www.zhipin.com/wapi/test' -b 'wt2=test-session; {name}=tracking; __zp_stoken__=test-stoken'"
	)
	assert result["cookies"] == {"wt2": "test-session", "__zp_stoken__": "test-stoken"}
	assert result["stoken"] == "test-stoken"


@pytest.mark.parametrize("options", [
	"-b 'wt2=x=a==' -A TestAgent",
	"--cookie='wt2=x=a==' --user-agent=TestAgent",
	"--header='Cookie: wt2=x=a==' --header='user-agent: TestAgent'",
	"-b'wt2=x=a==' -H'user-agent: TestAgent'",
])
def test_parse_curl_supported_cookie_and_header_forms(options):
	assert parse_curl_auth(f"curl --url https://www.zhipin.com {options}") == {
		"cookies": {"wt2": "x=a=="}, "stoken": "", "user_agent": "TestAgent",
	}


def test_parse_curl_multiline_and_quoted_apostrophe():
	command = "curl https://www.zhipin.com \\\n -b 'wt2=x' \\\n -H 'user-agent: agent'\"'\"'s browser'"
	assert parse_curl_auth(command)["user_agent"] == "agent's browser"


@pytest.mark.parametrize("url", [
	"https://evil.test", "https://www.zhipin.com.evil.test", "http://www.zhipin.com",
	"https://evil.test@www.zhipin.com", "https://www.zhipin.com:8080", "https://www.zhipin.com:invalid",
])
def test_parse_curl_rejects_non_boss_request(url):
	with pytest.raises(ValueError):
		parse_curl_auth(f"curl '{url}' -b 'wt2=x'")


@pytest.mark.parametrize("command", [
	"", "echo curl -b 'wt2=x'", "curl -b 'wt2=x'", "curl https://www.zhipin.com -H",
	"curl https://www.zhipin.com -b '/private/cookies.txt'",
	"curl https://www.zhipin.com -H @/private/headers.txt",
	"curl https://www.zhipin.com -b 'not_wt2=x'", _CURL + " 'unterminated",
	_CURL + " ; touch /tmp/must-not-run", _CURL + " https://evil.test",
	_CURL + " -H 'User-Agent: value\r\nInjected: value'",
])
def test_parse_curl_invalid_input(command):
	with pytest.raises(ValueError):
		parse_curl_auth(command)


def test_import_verifies_then_uses_existing_encrypted_store(tmp_path, monkeypatch):
	monkeypatch.setenv("BOSS_AGENT_MACHINE_ID", "curl-test-machine")
	manager = AuthManager(tmp_path)
	with patch.object(manager, "_verify_cookie", return_value=True) as verify, patch.object(manager, "login") as login:
		result = manager.import_curl(_CURL)
	verify.assert_called_once_with(parse_curl_auth(_CURL))
	login.assert_not_called()
	assert result["_method"] == "cURL 导入"
	assert AuthManager(tmp_path).get_token() == parse_curl_auth(_CURL)
	assert b"test-session" not in (tmp_path / "auth" / "session.enc").read_bytes()


def test_import_failed_verification_does_not_replace_session(tmp_path):
	manager = AuthManager(tmp_path)
	manager._token = {"cookies": {"wt2": "existing"}}
	with patch.object(manager, "_verify_cookie", return_value=False), patch.object(manager._store, "save") as save:
		with pytest.raises(AuthRequired):
			manager.import_curl(_CURL)
	save.assert_not_called()
	assert manager.get_token()["cookies"]["wt2"] == "existing"


def test_import_unsupported_platform_does_not_verify(tmp_path):
	manager = AuthManager(tmp_path, platform="otherplat")
	with patch.object(manager, "_verify_cookie") as verify:
		with pytest.raises(ValueError):
			manager.import_curl(_CURL)
	verify.assert_not_called()


def test_login_curl_stdin_uses_auth_manager_without_disclosing_input(tmp_path):
	with patch("boss_agent_cli.commands.login.AuthManager") as auth:
		auth.return_value.import_curl.return_value = {"_method": "cURL 导入", "cookies": {"wt2": "test-session"}}
		result = CliRunner().invoke(cli, ["--data-dir", str(tmp_path), "login", "--curl-file", "-"], input=_CURL)
		auth.return_value.import_curl.assert_called_once_with(_CURL)
		auth.return_value.login.assert_not_called()
	assert json.loads(result.output)["ok"] is True
	assert "test-session" not in result.output


@pytest.mark.parametrize(
	("options", "conflict"),
	[(["--cdp"], "--cdp"), (["--cookie-source", "chrome"], "--cookie-source"), (["--force"], "--force")],
)
def test_login_curl_conflicting_sources_are_rejected(tmp_path, options, conflict):
	"""互斥选项要报出具体冲突项，而不是被兜成「导入失败、可重试」。

	原来带 ``--curl-file`` 时所有异常都落到「cURL 登录态导入失败，未完成会话更新」，
	``recoverable=True`` 且没有 ``next_actions``：Agent 会拿同一组互斥选项重试，
	真正该删的 ``--cdp`` / ``--force`` / ``--cookie-source`` 从来没被点名。
	"""
	with patch("boss_agent_cli.commands.login.AuthManager") as auth:
		result = CliRunner().invoke(cli, ["--data-dir", str(tmp_path), "login", "--curl-file", "-", *options], input=_CURL)
		auth.return_value.import_curl.assert_not_called()
		auth.return_value.login.assert_not_called()
	payload = json.loads(result.output)
	assert payload["error"]["code"] == "INVALID_PARAM"
	assert payload["error"]["message"] == f"--curl-file 不能与 {conflict} 同时使用"
	assert payload["error"]["recoverable"] is False
	assert conflict in payload["error"]["recovery_action"]
	assert payload["hints"]["next_actions"] == ["boss login --help"]


def test_login_force_with_cookie_source_reports_conflict(tmp_path):
	"""``--force --cookie-source`` 是同一类用法错误，同样要给出下一步。"""
	with patch("boss_agent_cli.commands.login.AuthManager") as auth:
		result = CliRunner().invoke(
			cli, ["--data-dir", str(tmp_path), "login", "--force", "--cookie-source", "chrome"]
		)
		auth.return_value.login.assert_not_called()
	payload = json.loads(result.output)
	assert payload["error"]["code"] == "INVALID_PARAM"
	assert "--force" in payload["error"]["message"] and "--cookie-source" in payload["error"]["message"]
	assert payload["error"]["recoverable"] is False
	assert payload["hints"]["next_actions"] == ["boss login --help"]


def test_login_curl_does_not_echo_unexpected_error_or_fallback(tmp_path):
	with patch("boss_agent_cli.commands.login.AuthManager") as auth:
		auth.return_value.import_curl.side_effect = RuntimeError("test-session leaked by library")
		result = CliRunner().invoke(cli, ["--data-dir", str(tmp_path), "login", "--curl-file", "-"], input=_CURL)
		auth.return_value.login.assert_not_called()
	assert json.loads(result.output)["ok"] is False
	assert "test-session" not in result.output
	assert "next_actions" not in json.loads(result.output)["hints"]


def test_login_curl_file_option_is_in_schema_and_reads_utf8(tmp_path):
	assert "--curl-file" in SCHEMA_DATA["commands"]["login"]["options"]
	assert "--force" in SCHEMA_DATA["commands"]["login"]["options"]
	path = tmp_path / "request.txt"
	path.write_text(_CURL, encoding="utf-8")
	with patch("boss_agent_cli.commands.login.AuthManager") as auth:
		auth.return_value.import_curl.return_value = {"_method": "cURL 导入"}
		result = CliRunner().invoke(cli, ["--data-dir", str(tmp_path), "login", "--curl-file", str(path)])
		auth.return_value.import_curl.assert_called_once_with(_CURL)
	assert json.loads(result.output)["ok"] is True


def test_import_verifies_user_info_instead_of_replaying_curl(tmp_path):
	from boss_agent_cli.api import endpoints
	from _verify_client_helpers import install_verify_client

	manager = AuthManager(tmp_path)
	with patch("httpx.Client") as client_cls, patch.object(manager._store, "save"):
		response = MagicMock()
		response.url = endpoints.USER_INFO_URL
		response.json.return_value = {"code": 0}
		install_verify_client(client_cls, response=response)
		manager.import_curl(_CURL + " --request POST --data-raw 'must-not-send'")
	client = client_cls.return_value.__enter__.return_value
	client.get.assert_called_once_with(endpoints.USER_INFO_URL)
	assert "data" not in client.get.call_args.kwargs
	assert "must-not-send" not in str(client.get.call_args)


@pytest.mark.parametrize(("name", "value"), [
	("wt2", "another-account"),
	("__zp_stoken__", "another-stoken"),
	("bst", "another-bst"),
])
def test_parse_curl_rejects_conflicting_cookies(name, value):
	with pytest.raises(ValueError):
		parse_curl_auth(_CURL + f" -H 'cookie: {name}={value}'")


def test_parse_curl_preserves_literal_shell_text_without_execution():
	with patch("subprocess.run") as run:
		result = parse_curl_auth(_CURL + " -H 'user-agent: $(must-not-run)'")
	run.assert_not_called()
	assert result["user_agent"] == "$(must-not-run)"
