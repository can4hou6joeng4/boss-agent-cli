"""回归：浏览器 fetch 的最终 URL 必须先于 HTTP 状态码分类校验。"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

from boss_agent_cli.api.browser_client import _FETCH_SCRIPT


def _run_fetch_script(tmp_path: Path, *, status: int, final_url: str) -> dict[str, Any]:
	node = shutil.which("node")
	if node is None:
		pytest.skip("此离线 JavaScript 回归需要 Node")

	probe = f"""
globalThis.fetch = async () => ({{
  status: {status},
  url: {json.dumps(final_url)},
  headers: {{
    get: (name) => name === 'Retry-After' ? '60' : 'text/html',
  }},
  text: async () => '<html><title>外部响应</title></html>',
}});
const response = await ({_FETCH_SCRIPT})({{
  method: 'GET',
  url: 'https://www.zhipin.com/wapi/zpgeek/job/detail.json',
  timeoutMs: 100,
}});
process.stdout.write(JSON.stringify(response));
"""
	path = tmp_path / f"fetch-status-{status}.mjs"
	path.write_text(probe, encoding="utf-8")
	result = subprocess.run([node, str(path)], capture_output=True, text=True, timeout=30, check=True)
	return json.loads(result.stdout)


@pytest.mark.parametrize("status", [403, 429])
@pytest.mark.parametrize(
	"final_url",
	[
		"https://evil.example/redirect",
		"http://www.zhipin.com/redirect",
		"https://user:pass@www.zhipin.com/redirect",
		"https://@www.zhipin.com/redirect",
		"https://:@www.zhipin.com/redirect",
		"https://www.zhipin.com../redirect",
		"https://www.zhipin.com:8443/redirect",
	],
)
def test_fetch_script_rejects_external_final_url_before_status_classification(
	tmp_path: Path, status: int, final_url: str
) -> None:
	"""不安全终址的 403/429 不能伪装成 BOSS 风控或限流响应。"""
	response = _run_fetch_script(tmp_path, status=status, final_url=final_url)

	assert response["__cli_unsafe_final_url__"] is True
	assert response["code"] == -1
	assert response["__cli_security_response__"]["url"] == final_url
	assert "__cli_rate_limit__" not in response


@pytest.mark.parametrize(
	("status", "expected_code"),
	[(403, 36), (429, 9)],
)
def test_fetch_script_keeps_platform_status_for_trusted_final_url(
	tmp_path: Path, status: int, expected_code: int
) -> None:
	"""可信 HTTPS BOSS 终址仍使用既有 403/429 平台分类。"""
	response = _run_fetch_script(
		tmp_path,
		status=status,
		final_url="https://www.zhipin.com/wapi/zpgeek/job/detail.json",
	)

	assert response["code"] == expected_code
	assert "__cli_unsafe_final_url__" not in response
	if status == 429:
		assert response["__cli_rate_limit__"] == {"retry_after": "60"}
