"""Issue #3257 / #3258：驱动修订覆盖与 doctor 来源策略门控。"""

import json
import sys
import tempfile
import types
from pathlib import Path
from typing import Any
from unittest.mock import patch

from click.testing import CliRunner

from boss_agent_cli.main import cli
from boss_agent_cli.services import browser_runtime


class _Resp:
    status_code = 200

    def json(self) -> dict[str, str]:
        return {"Browser": "Chrome/1", "User-Agent": "ua"}


def _fake_patchright(root: Path, overrides: dict[str, str], monkeypatch: Any) -> None:
    package = root / "fake_patchright" / "driver" / "package"
    package.mkdir(parents=True)
    (root / "fake_patchright" / "__init__.py").write_text("")
    (package / "browsers.json").write_text(
        json.dumps(
            {
                "browsers": [
                    {
                        "name": "chromium",
                        "revision": "100",
                        "revisionOverrides": overrides,
                    },
                    {
                        "name": "chromium-headless-shell",
                        "revision": "100",
                        "revisionOverrides": overrides,
                    },
                ]
            }
        ),
        encoding="utf-8",
    )
    module = types.ModuleType("patchright")
    module.__file__ = str(root / "fake_patchright" / "__init__.py")
    monkeypatch.setitem(sys.modules, "patchright", module)


def test_revision_override_and_special_dir_are_honored(monkeypatch: Any) -> None:
    root = Path(tempfile.mkdtemp(prefix="boss-browser-3257-"))
    _fake_patchright(root, {"mac15-arm64": "999"}, monkeypatch)
    cache = root / "cache"
    for name in ("chromium_mac15_arm64_special-999", "chromium_headless_shell_mac15_arm64_special-999"):
        directory = cache / name
        directory.mkdir(parents=True)
        (directory / "INSTALLATION_COMPLETE").write_text("", encoding="utf-8")
    monkeypatch.setenv("PLAYWRIGHT_BROWSERS_PATH", str(cache))
    # CI 在 Linux 上跑：显式指定覆盖键，避免用本机平台族筛掉 mac15-arm64。
    monkeypatch.setenv("PLAYWRIGHT_HOST_PLATFORM_OVERRIDE", "mac15-arm64")

    revision, host = browser_runtime.patchright_chromium_revision_info()
    installed = browser_runtime.installed_browser_dirs()
    status, _ = browser_runtime.evaluate_patchright_chromium(revision, installed, override_host=host)

    assert (revision, host) == ("999", "mac15-arm64")
    assert len(installed) == 2
    assert status == "ok"


def test_incomplete_entry_does_not_impersonate_unreadable_cache_root(monkeypatch: Any) -> None:
    root = Path(tempfile.mkdtemp(prefix="boss-browser-incomplete-3257-"))
    for name in ("chromium-100", "chromium_headless_shell-100"):
        (root / name).mkdir(parents=True)
    monkeypatch.setenv("PLAYWRIGHT_BROWSERS_PATH", str(root))

    assert browser_runtime.installed_browser_dirs() == []
    assert browser_runtime.unreadable_browser_cache_dirs() == []
    assert browser_runtime.evaluate_patchright_chromium("100", [])[0] == "error"


def _doctor_payload(data_dir: Path, source: str) -> dict[str, Any]:
    with (
        patch("boss_agent_cli.commands.doctor.probe_cdp", return_value="ws://127.0.0.1:9222/devtools/browser/x"),
        patch("boss_agent_cli.commands.doctor.httpx.get", return_value=_Resp()),
    ):
        result = CliRunner().invoke(
            cli, ["--json", "--data-dir", str(data_dir), "--browser-source", source, "doctor"]
        )
    assert result.exit_code == 0, result.output
    return json.loads(result.stdout)


def test_httpx_only_doctor_does_not_offer_cdp_or_login(tmp_path: Path) -> None:
    payload = _doctor_payload(tmp_path, "httpx-only")
    checks = {item["name"]: item for item in payload["data"]["checks"]}

    assert not any("login" in action for action in payload["hints"].get("next_actions", []))
    assert "不启用" in checks["cdp"]["detail"]
    assert "不启用" in checks["browser_channel"]["detail"]


def test_auto_doctor_keeps_existing_cdp_and_login_guidance(tmp_path: Path) -> None:
    payload = _doctor_payload(tmp_path, "auto")
    checks = {item["name"]: item for item in payload["data"]["checks"]}

    assert checks["cdp"]["status"] == "ok"
    assert checks["browser_channel"]["status"] == "ok"
    assert any("login" in action for action in payload["hints"].get("next_actions", []))
