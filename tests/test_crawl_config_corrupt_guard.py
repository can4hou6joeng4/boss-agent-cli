"""`crawl configure` 对损坏 config.json 的写入前校验（fail-closed）。

`crawl` 段或顶层不是 JSON 对象时，不能静默丢弃原段后用「默认值 + 本次参数」
整文件覆盖——那会让用户已保存的其他配置无声消失，与「配置错误不静默降级」
契约相悖。与 `ai/config.py` 写入前校验（Issue #1706）同口径。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from click.testing import CliRunner

from boss_agent_cli.commands.crawl import CrawlConfigInvalidError, _save_crawl_config
from boss_agent_cli.main import cli


def _write_config(tmp_path: Path, text: str) -> Path:
	path = tmp_path / "config.json"
	path.write_text(text, encoding="utf-8")
	return path


@pytest.mark.parametrize("payload", ['{"crawl": "not-a-dict"}', '{"crawl": [1, 2]}', '{"crawl": 7}'])
def test_save_rejects_non_object_crawl_section_and_preserves_file(tmp_path: Path, payload: str) -> None:
	path = _write_config(tmp_path, payload)
	original = path.read_bytes()

	with pytest.raises(CrawlConfigInvalidError) as caught:
		_save_crawl_config(tmp_path, {"max_details": 60})
	assert "crawl" in str(caught.value)
	assert path.read_bytes() == original


def test_save_rejects_broken_json_and_preserves_file(tmp_path: Path) -> None:
	path = _write_config(tmp_path, "{broken")
	original = path.read_bytes()

	with pytest.raises(CrawlConfigInvalidError):
		_save_crawl_config(tmp_path, {"max_details": 60})
	assert path.read_bytes() == original


def test_save_rejects_non_object_top_level_and_preserves_file(tmp_path: Path) -> None:
	path = _write_config(tmp_path, "[1, 2]")
	original = path.read_bytes()

	with pytest.raises(CrawlConfigInvalidError):
		_save_crawl_config(tmp_path, {"max_details": 60})
	assert path.read_bytes() == original


def test_save_still_merges_object_crawl_section(tmp_path: Path) -> None:
	path = _write_config(tmp_path, json.dumps({"crawl": {"max_requests": 30}, "platform": "zhipin"}))

	configured = _save_crawl_config(tmp_path, {"max_details": 60, "chrome_path": None})
	assert configured == {"max_requests": 30, "max_details": 60}
	saved = json.loads(path.read_text(encoding="utf-8"))
	assert saved == {"crawl": {"max_requests": 30, "max_details": 60}, "platform": "zhipin"}


def test_save_creates_config_when_missing(tmp_path: Path) -> None:
	configured = _save_crawl_config(tmp_path, {"max_details": 60})
	assert configured == {"max_details": 60}
	assert json.loads((tmp_path / "config.json").read_text(encoding="utf-8")) == {"crawl": {"max_details": 60}}


def test_configure_command_rejects_corrupt_section_with_envelope(tmp_path: Path) -> None:
	_write_config(tmp_path, '{"crawl": "not-a-dict", "platform": "zhipin"}')
	original = (tmp_path / "config.json").read_bytes()

	result = CliRunner().invoke(cli, ["--json", "--data-dir", str(tmp_path), "crawl", "configure", "--max-details", "60"])
	assert result.exit_code == 1
	error = json.loads(result.output)["error"]
	assert error["code"] == "INVALID_PARAM"
	assert error["recoverable"] is False
	assert "crawl" in error["message"]
	assert (tmp_path / "config.json").read_bytes() == original


def test_configure_command_still_succeeds_on_valid_config(tmp_path: Path) -> None:
	_write_config(tmp_path, json.dumps({"crawl": {"max_requests": 30}}))

	result = CliRunner().invoke(cli, ["--json", "--data-dir", str(tmp_path), "crawl", "configure", "--max-details", "60"])
	assert result.exit_code == 0
	out = json.loads(result.output)
	assert out["ok"] is True
	assert out["data"]["crawl"] == {"max_requests": 30, "max_details": 60}
