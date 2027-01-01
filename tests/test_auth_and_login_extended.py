"""auth/token_store.py + commands/login.py 覆盖率补齐。"""

import json
import os
import shlex
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from click.testing import CliRunner

from boss_agent_cli.auth.token_store import TokenStore
from boss_agent_cli.main import cli
from boss_agent_cli.services.bounded_subprocess import BoundedProcessResult, BoundedSubprocessError

_DEFAULT_DATA_DIR = str((Path.home() / ".boss-agent").resolve())


# ══════════════ TokenStore ══════════════


def _make_store(tmp_path: Path) -> TokenStore:
	return TokenStore(tmp_path / "auth")


def test_machine_id_env_override_takes_priority(tmp_path, monkeypatch):
	monkeypatch.setenv("BOSS_AGENT_MACHINE_ID", "env-override-id")
	store = _make_store(tmp_path)
	assert store._get_machine_id() == "env-override-id"


@patch.dict(os.environ, {}, clear=False)
def test_machine_id_linux_reads_machine_id_file(tmp_path, monkeypatch):
	"""Linux 平台读取 /etc/machine-id。"""
	monkeypatch.delenv("BOSS_AGENT_MACHINE_ID", raising=False)
	store = _make_store(tmp_path)

	fake_content = "linux-machine-abc123\n"
	with (
		patch("boss_agent_cli.auth.token_store.platform.system", return_value="Linux"),
		patch("boss_agent_cli.auth.token_store.Path") as mock_path_cls,
	):
		fake_machine_file = MagicMock()
		fake_machine_file.exists.return_value = True
		fake_machine_file.read_text.return_value = fake_content
		mock_path_cls.return_value = fake_machine_file

		result = store._get_machine_id()
		assert result == "linux-machine-abc123"


def test_machine_id_linux_file_missing_falls_back_to_hostname(tmp_path, monkeypatch):
	"""Linux 上 /etc/machine-id 缺失时应走 hostname fallback。"""
	monkeypatch.delenv("BOSS_AGENT_MACHINE_ID", raising=False)
	store = _make_store(tmp_path)

	with (
		patch("boss_agent_cli.auth.token_store.platform.system", return_value="Linux"),
		patch("boss_agent_cli.auth.token_store.Path") as mock_path_cls,
	):
		fake_machine_file = MagicMock()
		fake_machine_file.read_text.side_effect = FileNotFoundError
		mock_path_cls.return_value = fake_machine_file

		result = store._get_machine_id()
		# fallback 是 sha256 hex 字符串，长度 64
		assert len(result) == 64
		assert all(c in "0123456789abcdef" for c in result)


def test_machine_id_linux_permission_error_does_not_fallback(tmp_path, monkeypatch):
	"""Linux 上 machine-id 权限错误必须保留，不能改用不同的 fallback ID。"""
	monkeypatch.delenv("BOSS_AGENT_MACHINE_ID", raising=False)
	store = _make_store(tmp_path)

	with (
		patch("boss_agent_cli.auth.token_store.platform.system", return_value="Linux"),
		patch("boss_agent_cli.auth.token_store.Path") as mock_path_cls,
	):
		fake_machine_file = MagicMock()
		fake_machine_file.read_text.side_effect = PermissionError("permission denied")
		mock_path_cls.return_value = fake_machine_file

		with pytest.raises(PermissionError, match="permission denied"):
			store._get_machine_id()


def test_machine_id_windows_reg_query(tmp_path, monkeypatch):
	"""Windows 平台通过 reg query 读取 MachineGuid。"""
	monkeypatch.delenv("BOSS_AGENT_MACHINE_ID", raising=False)
	store = _make_store(tmp_path)

	fake_stdout = (
		"\r\nHKEY_LOCAL_MACHINE\\SOFTWARE\\Microsoft\\Cryptography\r\n    MachineGuid    REG_SZ    abc-windows-guid\r\n"
	)
	fake_result = BoundedProcessResult(returncode=0, stdout=fake_stdout.encode(), stderr=b"")

	with (
		patch("boss_agent_cli.auth.token_store.platform.system", return_value="Windows"),
		patch("boss_agent_cli.auth.token_store.shutil.which", return_value="/windows/reg.exe"),
		patch("boss_agent_cli.auth.token_store.run_bounded", return_value=fake_result) as bounded,
	):
		result = store._get_machine_id()
		assert result == "abc-windows-guid"
		assert bounded.call_args.kwargs["timeout"] > 0
		assert bounded.call_args.kwargs["stdout_limit_bytes"] > 0


def test_machine_id_unknown_system_uses_fingerprint_fallback(tmp_path, monkeypatch):
	"""未识别的 system 应走最终兜底（sha256 hostname+system+machine）。"""
	monkeypatch.delenv("BOSS_AGENT_MACHINE_ID", raising=False)
	store = _make_store(tmp_path)

	with patch("boss_agent_cli.auth.token_store.platform.system", return_value="UnknownOS"):
		result = store._get_machine_id()
		# 应返回 64 位 sha256 hex
		assert len(result) == 64


def test_machine_id_bounded_query_failure_falls_back(tmp_path, monkeypatch):
	"""机器 ID 查询超时、超限或启动失败时应走兜底。"""
	monkeypatch.delenv("BOSS_AGENT_MACHINE_ID", raising=False)
	store = _make_store(tmp_path)

	for failure in (OSError("denied"), BoundedSubprocessError("spawn failed")):
		with (
			patch("boss_agent_cli.auth.token_store.platform.system", return_value="Darwin"),
			patch("boss_agent_cli.auth.token_store.shutil.which", return_value="/usr/sbin/ioreg"),
			patch("boss_agent_cli.auth.token_store.run_bounded", side_effect=failure),
		):
			result = store._get_machine_id()
			# 异常被吃掉，走 fingerprint 兜底
			assert len(result) == 64


def test_save_and_load_token_round_trip(tmp_path, monkeypatch):
	monkeypatch.setenv("BOSS_AGENT_MACHINE_ID", "stable-test-id")
	store = _make_store(tmp_path)
	token = {"cookies": {"wt2": "abc"}, "stoken": "s1", "user_agent": "UA"}

	store.save(token)
	loaded = store.load()
	assert loaded == token


def test_load_returns_none_on_corrupted_session(tmp_path, monkeypatch):
	"""session.enc 被篡改时 decrypt 失败应返回 None 而不是抛异常。"""
	monkeypatch.setenv("BOSS_AGENT_MACHINE_ID", "stable-test-id")
	store = _make_store(tmp_path)
	store.save({"cookies": {"wt2": "x"}, "stoken": "s"})

	# 写入垃圾数据到 session.enc
	session_path = tmp_path / "auth" / "session.enc"
	session_path.write_bytes(b"garbage-not-encrypted")

	assert store.load() is None


def test_load_returns_none_when_file_missing(tmp_path):
	store = _make_store(tmp_path)
	assert store.load() is None


def test_clear_removes_session_file_only(tmp_path, monkeypatch):
	"""clear 应删除 session.enc 但保留 salt。"""
	monkeypatch.setenv("BOSS_AGENT_MACHINE_ID", "stable-id")
	store = _make_store(tmp_path)
	store.save({"cookies": {"wt2": "x"}, "stoken": "s"})

	session_path = tmp_path / "auth" / "session.enc"
	salt_path = tmp_path / "auth" / "salt"
	assert session_path.exists()
	assert salt_path.exists()

	store.clear()

	assert not session_path.exists()
	assert salt_path.exists()  # salt 保留


def test_clear_idempotent_when_file_missing(tmp_path):
	store = _make_store(tmp_path)
	# 不应抛异常
	store.clear()
	store.clear()


def test_refresh_lock_acquire_and_release(tmp_path):
	store = _make_store(tmp_path)
	lock_path = tmp_path / "auth" / "refresh.lock"

	with store.refresh_lock():
		# 进入锁期间文件应存在
		# （open 后又立刻 close，但我们在 yield 之前 close 后再执行 yield 内容；
		#  实际文件是否存在取决于实现，这里弱断言）
		pass

	# 退出后锁文件应被清理
	assert not lock_path.exists()


def test_refresh_lock_clears_even_on_exception(tmp_path):
	"""with 块内抛异常时 lock 文件仍应被清理。"""
	store = _make_store(tmp_path)
	lock_path = tmp_path / "auth" / "refresh.lock"

	with pytest.raises(RuntimeError, match="boom"):
		with store.refresh_lock():
			raise RuntimeError("boom")

	assert not lock_path.exists()


def test_refresh_lock_timeout_breaks_stale_lock(tmp_path, monkeypatch):
	"""已存在的残留 lock 应在超时后被强制释放。"""
	import boss_agent_cli.auth.token_store as ts

	monkeypatch.setattr(ts, "_LOCK_TIMEOUT", 0.05)  # 50ms 超时
	store = _make_store(tmp_path)
	lock_path = tmp_path / "auth" / "refresh.lock"

	# 预先创建一个残留 lock 文件
	lock_path.parent.mkdir(parents=True, exist_ok=True)
	lock_path.touch()
	assert lock_path.exists()

	# 即使有残留锁，也应在短时间内获取到
	with store.refresh_lock():
		pass

	# 退出后应清理
	assert not lock_path.exists()


# ══════════════ commands/login ══════════════


@patch("boss_agent_cli.commands.login.AuthManager")
def test_login_success(mock_auth_cls):
	"""正常登录成功路径。"""
	mock_auth = MagicMock()
	mock_auth.login.return_value = {
		"cookies": {"wt2": "x"},
		"stoken": "s",
		"_method": "Cookie 提取",
	}
	mock_auth_cls.return_value = mock_auth

	runner = CliRunner()
	result = runner.invoke(cli, ["login", "--timeout", "60"])
	assert result.exit_code == 0
	parsed = json.loads(result.output)
	assert parsed["ok"] is True
	assert "Cookie 提取" in parsed["data"]["message"]
	mock_auth.login.assert_called_once()


@patch("boss_agent_cli.commands.login.AuthManager")
def test_login_connection_error_recovery_is_boss_chrome(mock_auth_cls):
	"""ConnectionError 应返回 CDP_UNAVAILABLE + 重新登录恢复建议。"""
	mock_auth = MagicMock()
	mock_auth.login.side_effect = ConnectionError("can't reach chrome")
	mock_auth_cls.return_value = mock_auth

	runner = CliRunner()
	result = runner.invoke(cli, ["login"])
	assert result.exit_code == 1
	parsed = json.loads(result.output)
	assert parsed["error"]["code"] == "CDP_UNAVAILABLE"
	assert shlex.split(parsed["error"]["recovery_action"]) == ["boss", "--data-dir", _DEFAULT_DATA_DIR, "login"]


@patch("boss_agent_cli.commands.login.AuthManager")
def test_login_missing_browser_kernel_recovery_is_patchright_install(mock_auth_cls):
	"""浏览器内核缺失应返回 BROWSER_KERNEL_MISSING + patchright install 恢复动作。

	回归：patchright 升级后所需 chromium 修订版未安装时，BrowserType.launch
	报 Executable doesn't exist；此前被笼统归入 CDP_UNAVAILABLE 且
	recovery_action 给 boss login（重跑无效）。
	"""
	mock_auth = MagicMock()
	mock_auth.login.side_effect = RuntimeError(
		"BrowserType.launch: Executable doesn't exist at "
		"/Users/u/Library/Caches/ms-playwright/chromium-1208/chrome-mac-arm64/"
		"Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing"
	)
	mock_auth_cls.return_value = mock_auth

	runner = CliRunner()
	result = runner.invoke(cli, ["login"])
	assert result.exit_code == 1
	parsed = json.loads(result.output)
	from boss_agent_cli.services.browser_runtime import patchright_install_command

	install = patchright_install_command()
	assert parsed["error"]["code"] == "BROWSER_KERNEL_MISSING"
	assert parsed["error"]["recovery_action"] == install
	assert install in parsed["hints"]["next_actions"]


@patch("boss_agent_cli.commands.login.AuthManager")
def test_login_browser_start_failed_is_non_retryable(mock_auth_cls):
	"""本地浏览器非内核启动失败应返回不可重试的 BROWSER_START_FAILED 七键信封。"""
	from boss_agent_cli.services.browser_runtime import BrowserStartupError

	mock_auth = MagicMock()
	mock_auth.login.side_effect = BrowserStartupError(
		RuntimeError("error while loading shared libraries: libnss3.so: cannot open shared object file")
	)
	mock_auth_cls.return_value = mock_auth

	runner = CliRunner()
	result = runner.invoke(cli, ["login"])
	assert result.exit_code == 1
	parsed = json.loads(result.output)
	assert set(parsed) == {
		"ok",
		"schema_version",
		"command",
		"data",
		"pagination",
		"error",
		"hints",
	}
	assert parsed["ok"] is False
	error = parsed["error"]
	assert error["code"] == "BROWSER_START_FAILED"
	assert error["recoverable"] is False
	assert "boss" in error["recovery_action"]
	assert "doctor" in error["recovery_action"]
	assert "不要自动重试" in error["recovery_action"]
	assert error["recovery_action"] != "重试"
	details = error["details"]
	assert details["origin"] == "local_startup"
	assert details["request_attempted"] is False
	assert details["request_sent"] is False
	assert details["response_received"] is False
	assert "libnss3.so" in details["cause"]
	assert any("doctor" in action for action in parsed["hints"]["next_actions"])


@patch("boss_agent_cli.commands.login.AuthManager")
def test_login_timeout_error_recovery_is_retry(mock_auth_cls):
	"""TimeoutError 应返回 LOGIN_TIMEOUT + 重试建议。"""
	mock_auth = MagicMock()
	mock_auth.login.side_effect = TimeoutError("扫码超时")
	mock_auth_cls.return_value = mock_auth

	runner = CliRunner()
	result = runner.invoke(cli, ["login"])
	assert result.exit_code == 1
	parsed = json.loads(result.output)
	assert parsed["error"]["code"] == "LOGIN_TIMEOUT"
	assert shlex.split(parsed["error"]["recovery_action"]) == ["boss", "--data-dir", _DEFAULT_DATA_DIR, "login"]


@patch("boss_agent_cli.commands.login.AuthManager")
def test_login_generic_exception_wrapped_as_network_error(mock_auth_cls):
	"""泛型异常也应被 wrap 成 NETWORK_ERROR，不裸泄给用户。"""
	mock_auth = MagicMock()
	mock_auth.login.side_effect = RuntimeError("some unexpected error")
	mock_auth_cls.return_value = mock_auth

	runner = CliRunner()
	result = runner.invoke(cli, ["login"])
	assert result.exit_code == 1
	parsed = json.loads(result.output)
	assert parsed["error"]["code"] == "NETWORK_ERROR"
	assert "登录失败" in parsed["error"]["message"]


@patch("boss_agent_cli.commands.login.AuthManager")
def test_login_cdp_flag_propagates_force_cdp(mock_auth_cls):
	"""--cdp 标志应把 force_cdp=True 传到 auth.login。"""
	mock_auth = MagicMock()
	mock_auth.login.return_value = {"cookies": {}, "stoken": "", "_method": "CDP 扫码"}
	mock_auth_cls.return_value = mock_auth

	runner = CliRunner()
	result = runner.invoke(cli, ["login", "--cdp"])
	assert result.exit_code == 0
	kwargs = mock_auth.login.call_args.kwargs
	assert kwargs["force_cdp"] is True


@patch("boss_agent_cli.commands.login.AuthManager")
def test_login_cookie_source_propagates(mock_auth_cls):
	"""--cookie-source 选项应传到 auth.login。"""
	mock_auth = MagicMock()
	mock_auth.login.return_value = {"cookies": {}, "stoken": "", "_method": "Cookie 提取"}
	mock_auth_cls.return_value = mock_auth

	runner = CliRunner()
	result = runner.invoke(cli, ["login", "--cookie-source", "chrome"])
	assert result.exit_code == 0
	kwargs = mock_auth.login.call_args.kwargs
	assert kwargs["cookie_source"] == "chrome"


@patch("boss_agent_cli.commands.login.AuthManager")
def test_login_timeout_error_has_actionable_diagnostics(mock_auth_cls):
	"""Issue #235: Playwright/扫码等待超时不应再被笼统显示为 NETWORK_ERROR。"""
	mock_auth = MagicMock()
	mock_auth.login.side_effect = TimeoutError("Timeout 30000ms exceeded while waiting for page")
	mock_auth_cls.return_value = mock_auth

	runner = CliRunner()
	result = runner.invoke(cli, ["login"])
	assert result.exit_code == 1
	parsed = json.loads(result.output)
	assert parsed["error"]["code"] == "LOGIN_TIMEOUT"
	assert "登录等待超时" in parsed["error"]["message"]
	assert shlex.split(parsed["error"]["recovery_action"]) == ["boss", "--data-dir", _DEFAULT_DATA_DIR, "login"]
	assert any("--timeout 180" in action for action in parsed["hints"]["next_actions"])


@patch("boss_agent_cli.commands.login.AuthManager")
def test_login_connection_error_has_cdp_diagnostics(mock_auth_cls):
	mock_auth = MagicMock()
	mock_auth.login.side_effect = ConnectionError(
		"CDP 不可用：请先以 --remote-debugging-port=9222 启动带调试端口的 Chrome"
	)
	mock_auth_cls.return_value = mock_auth

	runner = CliRunner()
	result = runner.invoke(cli, ["login", "--cdp"])
	assert result.exit_code == 1
	parsed = json.loads(result.output)
	assert parsed["error"]["code"] == "CDP_UNAVAILABLE"
	assert "Chrome 调试连接不可用" in parsed["error"]["message"]
	# boss-chrome 从来不是本 CLI 的命令；next_actions 只放真实 boss 命令，
	# 启动调试端口属于真人操作（Issue #1473）。
	assert not any("boss-chrome" in action for action in parsed["hints"]["next_actions"])
	assert any(
		"--remote-debugging-port=9222" in action
		for action in parsed["hints"]["operator_actions"]
	)


@patch("boss_agent_cli.commands.login.AuthManager")
def test_login_risk_control_error_is_not_suggested_as_plain_network_retry(mock_auth_cls):
	mock_auth = MagicMock()
	mock_auth.login.side_effect = RuntimeError("HTTP 403 forbidden risk control")
	mock_auth_cls.return_value = mock_auth

	runner = CliRunner()
	result = runner.invoke(cli, ["login"])
	assert result.exit_code == 1
	parsed = json.loads(result.output)
	assert parsed["error"]["code"] == "LOGIN_RISK_CONTROL"
	assert "风控" in parsed["error"]["message"]
	# 风控是硬边界：登记表声明不可恢复，恢复动作取登记表原文（Issue #1390）。
	from boss_agent_cli.schema.error_codes import ERROR_CODES

	assert parsed["error"]["recoverable"] is False
	assert parsed["error"]["recovery_action"] == ERROR_CODES["LOGIN_RISK_CONTROL"]["recovery_action"]
	# 风控下没有安全的可执行命令可推荐；指引全部走面向真人的通道。
	assert parsed["hints"]["next_actions"] == []
	assert any("暂停自动化重试" in action for action in parsed["hints"]["operator_actions"])


@patch("boss_agent_cli.commands.login.AuthManager")
def test_login_credential_extraction_error_has_cookie_hints(mock_auth_cls):
	mock_auth = MagicMock()
	mock_auth.login.side_effect = RuntimeError("cookie exists but stoken extraction failed")
	mock_auth_cls.return_value = mock_auth

	runner = CliRunner()
	result = runner.invoke(cli, ["login"])
	assert result.exit_code == 1
	parsed = json.loads(result.output)
	assert parsed["error"]["code"] == "LOGIN_CREDENTIAL_EXTRACTION_FAILED"
	assert "提取凭证失败" in parsed["error"]["message"]
	assert any("--cookie-source" in action for action in parsed["hints"]["next_actions"])


@patch("boss_agent_cli.commands.login.AuthManager")
def test_login_generic_error_keeps_network_fallback_with_doctor_hint(mock_auth_cls):
	mock_auth = MagicMock()
	mock_auth.login.side_effect = RuntimeError("unexpected upstream response")
	mock_auth_cls.return_value = mock_auth

	runner = CliRunner()
	result = runner.invoke(cli, ["login"])
	assert result.exit_code == 1
	parsed = json.loads(result.output)
	assert parsed["error"]["code"] == "NETWORK_ERROR"
	assert "登录失败" in parsed["error"]["message"]
	assert ["boss", "--data-dir", _DEFAULT_DATA_DIR, "doctor"] in [
		shlex.split(action) for action in parsed["hints"]["next_actions"]
	]


# ── login 错误 hints 的双受众通道拆分（R5 / A11）─────────────


@pytest.mark.parametrize(
	"side_effect,expected_code",
	[
		(TimeoutError("login timeout"), "LOGIN_TIMEOUT"),
		(RuntimeError("Executable doesn't exist at /x"), "BROWSER_KERNEL_MISSING"),
		(ConnectionError("cdp refused"), "CDP_UNAVAILABLE"),
		(RuntimeError("HTTP 403 forbidden risk control"), "LOGIN_RISK_CONTROL"),
		(RuntimeError("401 unauthorized"), "LOGIN_EXPIRED"),
		(RuntimeError("cookie stoken extraction failed"), "LOGIN_CREDENTIAL_EXTRACTION_FAILED"),
		(RuntimeError("boom"), "NETWORK_ERROR"),
	],
)
@patch("boss_agent_cli.commands.login.AuthManager")
def test_login_error_hints_split_by_audience(mock_auth_cls, side_effect, expected_code):
	"""next_actions 只放真命令，自然语言指引一律走 operator_actions。"""
	mock_auth = MagicMock()
	mock_auth.login.side_effect = side_effect
	mock_auth_cls.return_value = mock_auth

	result = CliRunner().invoke(cli, ["login"])
	assert result.exit_code == 1
	hints = json.loads(result.output)["error"]
	parsed = json.loads(result.output)
	assert parsed["error"]["code"] == expected_code
	# 只有风控码不可恢复；其余登录错误码保持既有的可重试语义（Issue #1390）。
	assert parsed["error"]["recoverable"] is (expected_code != "LOGIN_RISK_CONTROL")

	hints = parsed["hints"]
	assert set(hints) == {"next_actions", "operator_actions"}
	# 每个分类都必须给真人留下可读指引。
	assert hints["operator_actions"], f"{expected_code} 缺少 operator_actions"

	# next_actions 必须是可执行命令，不是叙述句。内核安装提示用运行本 CLI 的
	# 解释器（可能是绝对路径，见 Issue #1060），其余一律以 boss 开头。
	for action in hints["next_actions"]:
		assert action.startswith(("boss", "patchright", sys.executable)), (
			f"{expected_code} 的 next_actions 混入了非命令条目: {action!r}"
		)
		assert "，" not in action and "。" not in action
	# boss-chrome 不是本 CLI 的命令；任何登录错误都不能把它当可执行动作（Issue #1473）。
	assert "boss-chrome" not in hints["next_actions"]


@patch("boss_agent_cli.commands.login.AuthManager")
def test_login_success_hints_stay_agent_only(mock_auth_cls):
	"""登录成功是终态，不需要人再做什么——不产出 operator_actions。"""
	mock_auth = MagicMock()
	mock_auth.login.return_value = {"_method": "cookie", "token": "t"}
	mock_auth_cls.return_value = mock_auth

	result = CliRunner().invoke(cli, ["login"])
	assert result.exit_code == 0
	hints = json.loads(result.output)["hints"]
	assert "next_actions" in hints
	assert not hints.get("operator_actions")


@patch("boss_agent_cli.commands.login.AuthManager")
def test_login_force_flag_propagates_force_relogin(mock_auth_cls):
	"""--force 应把 force_relogin=True 传到 auth.login，且与 --cdp 正交。"""
	mock_auth = MagicMock()
	mock_auth.login.return_value = {"cookies": {}, "stoken": "", "_method": "CDP 扫码"}
	mock_auth_cls.return_value = mock_auth

	result = CliRunner().invoke(cli, ["login", "--cdp", "--force"])
	assert result.exit_code == 0
	kwargs = mock_auth.login.call_args.kwargs
	assert kwargs["force_relogin"] is True
	assert kwargs["force_cdp"] is True


@patch("boss_agent_cli.commands.login.AuthManager")
def test_login_force_rejects_cookie_source(mock_auth_cls):
	"""--force 跳过 Cookie 提取，与 --cookie-source 互斥，按 INVALID_PARAM 拒绝且不触发登录。"""
	result = CliRunner().invoke(cli, ["login", "--force", "--cookie-source", "chrome"])
	assert result.exit_code == 1
	parsed = json.loads(result.output)
	assert parsed["ok"] is False
	assert parsed["error"]["code"] == "INVALID_PARAM"
	assert parsed["error"]["recoverable"] is False
	mock_auth_cls.return_value.login.assert_not_called()


@patch("boss_agent_cli.commands.login.AuthManager")
def test_login_platform_risk_uses_shared_risk_contract(mock_auth_cls):
	"""复用探测命中风控时，login 信封与其他命令的 ACCOUNT_RISK 契约一致，不建议重试登录。"""
	from boss_agent_cli.api.client import AccountRiskError
	from boss_agent_cli.display import risk_error_message

	mock_auth_cls.return_value.login.side_effect = AccountRiskError(
		"BOSS 直聘风控拦截 fixture-platform-response (code 36)", is_cdp=True
	)

	result = CliRunner().invoke(cli, ["login", "--cdp"])
	assert result.exit_code == 1
	parsed = json.loads(result.output)
	assert parsed["error"]["code"] == "ACCOUNT_RISK"
	assert parsed["error"]["recoverable"] is False
	assert parsed["error"]["message"] == risk_error_message("ACCOUNT_RISK")
	assert "fixture-platform-response" not in parsed["error"]["message"]
	assert "停止自动化访问" in parsed["error"]["recovery_action"]
	assert parsed["hints"]["next_actions"]
