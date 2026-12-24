"""stoken 新鲜度检查的 24h 阈值与边界覆盖（Issue #3612）。

``_stoken_freshness_check`` 的阈值两侧（「可能仍新鲜」ok / 「可能已过期」warn）
此前零断言：全仓检索「可能已过期」与 ``STOKEN_FRESH_SECONDS`` 均 0 命中，
mtime 口径静默漂移不会被任何测试捕获，过期 stoken 会一直显示健康，
Agent 带着过期登录态反复发请求直到撞风控。

本文件用 ``assess_auth_health`` 的 ``now`` 注入参数固定时间窗，不 sleep、
不依赖墙上时钟；stat 异常分支（文件消失 / 不可读）已由
tests/test_audit_batch52_2131.py 覆盖。
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from boss_agent_cli.auth.health import STOKEN_FRESH_SECONDS, assess_auth_health, auth_dir_for_platform

# 固定注入时钟（2025-12-17 附近的整数秒），边界比较无浮点尾差。
_NOW = 1_766_000_000.0

# 完整登录态：wt2/wbg/zp_at + stoken 齐全，其余检查全部 ok，
# report 级汇总（summary / recovery_action）只由 stoken_freshness 决定。
_TOKEN = {
	"cookies": {"wt2": "t", "wbg": "w", "zp_at": "a"},
	"stoken": "s",
}


def _check(report, name: str):
	return next(item for item in report.checks if item.name == name)


def _session_with_age(tmp_path: Path, age_seconds: float) -> Path:
	"""写入 session 文件并把 mtime 钉在 ``_NOW - age_seconds``。"""
	session_path = auth_dir_for_platform(tmp_path, "zhipin") / "session.enc"
	session_path.parent.mkdir(parents=True)
	session_path.write_bytes(b"ciphertext")
	mtime = _NOW - age_seconds
	os.utime(session_path, (mtime, mtime))
	return session_path


def test_stoken_fresh_seconds_matches_24h() -> None:
	"""阈值常量本身是 24h：口径漂移（如改成 12h）必须在这里失败。"""
	assert STOKEN_FRESH_SECONDS == 24 * 60 * 60


@pytest.mark.parametrize(
	("age_seconds", "expected_status", "expected_fragment"),
	[
		(STOKEN_FRESH_SECONDS - 1, "ok", "仍新鲜"),
		(STOKEN_FRESH_SECONDS, "ok", "仍新鲜"),
		(STOKEN_FRESH_SECONDS + 1, "warn", "可能已过期"),
	],
)
def test_freshness_threshold_boundary(
	tmp_path: Path,
	age_seconds: int,
	expected_status: str,
	expected_fragment: str,
) -> None:
	"""24h 阈值两侧与边界：``<=`` 阈值 ok，``>`` 阈值 warn。"""
	_session_with_age(tmp_path, age_seconds)

	report = assess_auth_health(tmp_path, token=_TOKEN, now=_NOW)

	freshness = _check(report, "stoken_freshness")
	assert freshness.status == expected_status
	assert expected_fragment in freshness.detail
	assert "小时前更新" in freshness.detail


def test_stale_session_warn_recovery_points_to_live_and_cdp(tmp_path: Path) -> None:
	"""超阈值 warn 的恢复指引必须指向 ``status --live`` 与 CDP 刷新。"""
	_session_with_age(tmp_path, STOKEN_FRESH_SECONDS + 3600)

	report = assess_auth_health(tmp_path, token=_TOKEN, now=_NOW)

	freshness = _check(report, "stoken_freshness")
	assert freshness.status == "warn"
	assert "可能已过期" in freshness.detail
	assert freshness.recovery_action is not None
	assert "--live" in freshness.recovery_action
	assert "CDP" in freshness.recovery_action


def test_future_mtime_clamped_to_zero_and_stays_ok(tmp_path: Path) -> None:
	"""时钟漂移（mtime 晚于 now）钳到 0：不报 stale，也不显示负时数。"""
	_session_with_age(tmp_path, -3600)

	report = assess_auth_health(tmp_path, token=_TOKEN, now=_NOW)

	freshness = _check(report, "stoken_freshness")
	assert freshness.status == "ok"
	assert "仍新鲜" in freshness.detail
	# ``max(0.0, now - mtime)`` 的直接观测量：渲染 0.0 而不是 -1.0。
	assert "0.0 小时前更新" in freshness.detail


def test_stoken_missing_skips_freshness_window(tmp_path: Path) -> None:
	"""stoken 缺失时走「无法评估」分支，不落入时间窗判定。"""
	token = {"cookies": {"wt2": "t"}, "stoken": ""}

	report = assess_auth_health(tmp_path, token=token, now=_NOW)

	freshness = _check(report, "stoken_freshness")
	assert freshness.status == "warn"
	assert "无法评估 stoken 新鲜度" in freshness.detail
	assert "CDP" in (freshness.recovery_action or "")


def test_stale_session_degrades_report_summary(tmp_path: Path) -> None:
	"""过期 stoken 必须让 report 级 summary 变 degraded、recovery 冒泡到顶层。"""
	_session_with_age(tmp_path, STOKEN_FRESH_SECONDS + 1)

	report = assess_auth_health(tmp_path, token=_TOKEN, now=_NOW)

	freshness = _check(report, "stoken_freshness")
	assert report.summary == "degraded"
	assert report.recovery_action == freshness.recovery_action
