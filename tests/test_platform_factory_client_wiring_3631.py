"""platforms/factory.py 的 client 接线守卫测试（Issue #3631）。

factory 只为「已接好 client 构造」的平台返回对应 client；登记进 ``_REGISTRY``
但没在 factory 接线的平台必须显式报错，不能静默拿到 zhipin 的 BossClient /
BossRecruiterClient——那会把新平台的请求发到错误端点、用错认证。
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

import boss_agent_cli.platforms as platforms
from boss_agent_cli.api.browser_source import BrowserSourceUnsupported
from boss_agent_cli.platforms import Platform, RecruiterPlatform
from boss_agent_cli.platforms.factory import (
	_RECRUITER_CLIENT_PLATFORMS,
	build_platform_instance,
	build_recruiter_platform_instance,
)


class _StubPlatform(Platform):
	"""最小可实例化平台：只用于验证 factory 分发，不触网。"""

	name = "stub"
	display_name = "Stub 平台"
	base_url = "https://stub.example"

	def is_success(self, response): return True
	def unwrap_data(self, response): return response
	def parse_error(self, response): return ("UNKNOWN", "")
	def search_jobs(self, query, **filters): return {}
	def job_detail(self, job_id): return {}
	def recommend_jobs(self, page=1): return {}
	def user_info(self): return {}


class _StubRecruiterPlatform(RecruiterPlatform):
	"""最小可实例化招聘者平台：只用于验证 factory 分发，不触网。"""

	name = "stub-recruiter"
	display_name = "Stub 招聘者"
	base_url = "https://stub.example"

	def is_success(self, response): return True
	def unwrap_data(self, response): return response
	def parse_error(self, response): return ("UNKNOWN", "")
	def friend_list(self, page=1, label_id=0, job_id=None): return {}
	def greet_list(self, page=1, job_id=None): return {}
	def search_geeks(self, query, **filters): return {}
	def view_geek(self, geek_id, job_id, security_id=None): return {}
	def chat_history(self, gid, *, count=20, max_msg_id=None): return {}
	def send_message(self, gid, content): return {}
	def list_jobs(self, page=1): return {}


class TestCandidateFactoryClientWiring:
	"""build_platform_instance：auto 来源也按注册表解析 client。"""

	def test_zhipin_still_builds_boss_client(self) -> None:
		"""既有行为回归：zhipin 在 auto 与非 auto 来源下都走 BossClient。"""
		auth = MagicMock()
		for source in (None, "stored-cookie"):
			with patch("boss_agent_cli.platforms.factory.BossClient") as mock_cls:
				platform = build_platform_instance("zhipin", auth, browser_source=source)
			assert platform.name == "zhipin"
			mock_cls.assert_called_once()
			assert mock_cls.call_args.kwargs["browser_source"] == (source or "auto")

	def test_registered_platform_without_client_wiring_raises(self) -> None:
		"""登记进 _REGISTRY 但 factory 未接线的平台：auto 来源必须显式报错。

		此前 factory 对任意平台名无条件返回 BossClient，auto 来源下守卫不生效，
		新平台会静默拿到 zhipin client（Issue #3631）。
		"""
		platforms._REGISTRY["stub"] = _StubPlatform
		try:
			auth = MagicMock()
			with patch("boss_agent_cli.platforms.factory.BossClient") as mock_cls:
				with pytest.raises(NotImplementedError, match="stub"):
					build_platform_instance("stub", auth)
			mock_cls.assert_not_called()
		finally:
			platforms._REGISTRY.pop("stub", None)

	def test_wired_platform_name_is_explicit_set(self) -> None:
		"""守卫是显式集合而非「非 zhipin 一律拒绝」：新平台接线时在这里登记。"""
		from boss_agent_cli.platforms.factory import _CANDIDATE_CLIENT_PLATFORMS

		assert "zhipin" in _CANDIDATE_CLIENT_PLATFORMS
		assert "stub" not in _CANDIDATE_CLIENT_PLATFORMS

	def test_unwired_platform_with_fail_closed_source_reports_not_supported_first(self) -> None:
		"""非 auto 来源的 BrowserSourceUnsupported 守卫先于「未接线」判定。

		两个都是确定性失败，但 NOT_SUPPORTED 是登记过的错误码、带 recovery_action，
		顺序颠倒会让新平台在显式来源下拿到没有恢复指引的 NotImplementedError。
		"""
		platforms._REGISTRY["stub"] = _StubPlatform
		try:
			with pytest.raises(BrowserSourceUnsupported):
				build_platform_instance("stub", MagicMock(), browser_source="stored-cookie")
		finally:
			platforms._REGISTRY.pop("stub", None)

	def test_unknown_platform_still_rejected_by_registry(self) -> None:
		"""未登记的平台仍由注册表报 ValueError，不被 client 守卫抢先。"""
		with pytest.raises(ValueError, match="unknown platform"):
			build_platform_instance("never-registered", MagicMock())


class TestRecruiterFactoryClientWiring:
	"""build_recruiter_platform_instance：同口径的 client 接线守卫。"""

	def test_zhipin_recruiter_still_builds_client(self) -> None:
		auth = MagicMock()
		for source in (None, "stored-cookie"):
			with patch("boss_agent_cli.platforms.factory.BossRecruiterClient") as mock_cls:
				platform = build_recruiter_platform_instance("zhipin", auth, browser_source=source)
			assert platform.name == "zhipin-recruiter"
			mock_cls.assert_called_once()

	def test_registered_recruiter_platform_without_client_wiring_raises(self) -> None:
		"""招聘者侧同口径：适配器已注册但 client 未接线时显式报错。"""
		platforms._RECRUITER_REGISTRY["stub-recruiter"] = _StubRecruiterPlatform
		try:
			with patch("boss_agent_cli.platforms.factory.BossRecruiterClient") as mock_cls:
				with pytest.raises(NotImplementedError, match="stub"):
					build_recruiter_platform_instance("stub", MagicMock())
			mock_cls.assert_not_called()
		finally:
			platforms._RECRUITER_REGISTRY.pop("stub-recruiter", None)

	def test_recruiter_wired_platform_name_is_explicit_set(self) -> None:
		assert "zhipin" in _RECRUITER_CLIENT_PLATFORMS
		assert "stub" not in _RECRUITER_CLIENT_PLATFORMS
