"""按平台名构造 Platform / RecruiterPlatform 实例（不依赖 Click context）。

命令层经 ``commands._platform`` / ``commands._recruiter_platform`` 从 ctx 取参数后调用这里；
wizard 直接调用。刻意不从 ``platforms/__init__`` re-export，避免导入平台注册表时拉起 HTTP / 浏览器客户端。
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from boss_agent_cli.config import DEFAULT_REQUEST_DELAY
from boss_agent_cli.api.browser_source import BrowserSourceUnsupported, resolve_policy
from boss_agent_cli.api.client import BossClient
from boss_agent_cli.api.recruiter_client import BossRecruiterClient
from boss_agent_cli.platforms import Platform, get_platform, get_recruiter_platform
from boss_agent_cli.platforms.recruiter_base import RecruiterPlatform

if TYPE_CHECKING:
	from boss_agent_cli.auth.manager import AuthManager


# 已接好内部 client 的平台名（Issue #3631）。_REGISTRY 里出现、但不在这里的平台
# 说明 factory 还没接它的 client 构造，必须显式报错，绝不能静默落到 BossClient。
# 新增平台 SOP（docs/platform-abstraction.md Step 3/5）：登记 client 构造时同步加名。
_CANDIDATE_CLIENT_PLATFORMS: frozenset[str] = frozenset({"zhipin"})
_RECRUITER_CLIENT_PLATFORMS: frozenset[str] = frozenset({"zhipin"})


def _build_client(
	name: str,
	auth: "AuthManager",
	delay: tuple[float, float],
	cdp_url: str | None,
	browser_source: str | None,
) -> Any:
	"""按平台名构造对应的内部 client。

	- 非 ``auto`` 的浏览器来源只对有浏览器通道的 client（zhipin/BossClient）有意义；
	  其他（未来注册的、无浏览器通道的）平台配非 auto 来源时显式抛
	  ``BrowserSourceUnsupported``，由命令层转成 ``NOT_SUPPORTED`` 信封。
	- 未接 client 构造的平台（不在 ``_CANDIDATE_CLIENT_PLATFORMS``）显式抛
	  ``NotImplementedError``：factory 尚未按其协议实现 client 解析，静默返回
	  zhipin 的 BossClient 会把新平台的请求发到错误端点（Issue #3631）。
	"""
	policy = resolve_policy(browser_source)
	# 守卫必须先于 client 构造（与 build_recruiter_platform_instance 同一顺序）：
	# 非 auto 来源对没有浏览器通道的平台一律 NOT_SUPPORTED，先于「未接构造」判定。
	# 与 build_recruiter_platform_instance 同一写法：唯一有浏览器通道的是 zhipin（BossClient）。
	# 任何其他平台配非 auto 来源都在此抛 BrowserSourceUnsupported（→ NOT_SUPPORTED），
	# 而不是落到占位适配器返回不带 recovery_action 的 NOT_SUPPORTED。守卫写成通用式（name != "zhipin"）而非名称
	# 白名单，未来新增无浏览器通道的平台不会静默落到 BossClient。
	if name != "zhipin" and policy.fail_closed:
		raise BrowserSourceUnsupported(name, policy.name)
	# auto 来源同样按注册表解析 client（Issue #3631）：factory 只为已接好构造的平台
	# 返回 BossClient；其余平台显式报错，不静默错配 zhipin client。
	if name not in _CANDIDATE_CLIENT_PLATFORMS:
		raise NotImplementedError(
			f"platform {name!r} has no client wiring in platforms/factory.py; "
			"add its client construction there before use (Issue #3631)"
		)
	# 默认 zhipin 走 BossClient
	return BossClient(auth, delay=delay, cdp_url=cdp_url, browser_source=policy.name)


def build_platform_instance(
	name: str,
	auth: "AuthManager",
	*,
	delay: tuple[float, float] = DEFAULT_REQUEST_DELAY,
	cdp_url: str | None = None,
	browser_source: str | None = None,
) -> Platform:
	"""Build a candidate platform without requiring a Click context."""
	plat_cls = get_platform(name)
	client = _build_client(name, auth, delay, cdp_url, browser_source)
	return plat_cls(client)


def build_recruiter_platform_instance(
	name: str,
	auth: "AuthManager",
	*,
	delay: tuple[float, float] = DEFAULT_REQUEST_DELAY,
	cdp_url: str | None = None,
	browser_source: str | None = None,
) -> RecruiterPlatform:
	"""Build a recruiter platform without requiring a Click context.

	非 ``auto`` 来源只对有浏览器通道的 zhipin 招聘者 client 有意义；其余平台
	没有招聘者浏览器通道，显式抛 ``BrowserSourceUnsupported``（命令层转
	``NOT_SUPPORTED``），与 ``_build_client`` 同一写法。

	未接 client 构造的平台（不在 ``_RECRUITER_CLIENT_PLATFORMS`` 且未注册
	``<name>-recruiter`` 适配器）显式抛 ``NotImplementedError``，不静默落到
	``BossRecruiterClient``（Issue #3631，与 ``_build_client`` 同口径）。
	"""
	policy = resolve_policy(browser_source)
	# 守卫必须先于 get_recruiter_platform：非 zhipin 平台未注册 recruiter 适配器，
	# 晚判会被 registry 的 ValueError 抢先，BrowserSourceUnsupported 永远到不了。
	if name != "zhipin" and policy.fail_closed:
		raise BrowserSourceUnsupported(name, policy.name)
	recruiter_name = f"{name}-recruiter"
	# 注册表判定先于 client 接线守卫：未登记「平台 + recruiter 适配器」的名字是
	# 参数错误（ValueError），与既有契约一致；两者都登记了但 factory 还没接
	# client 构造，才是接线缺口（NotImplementedError，Issue #3631）。
	plat_cls = get_recruiter_platform(recruiter_name)
	# recruiter 注册表按构造动态拼装（f"{name}-recruiter"），静态守卫查不到；
	# 「适配器已注册」与「client 已接好」是两个门槛：前者由 get_recruiter_platform
	# 判定，后者查 _RECRUITER_CLIENT_PLATFORMS（Issue #3631）。
	if name not in _RECRUITER_CLIENT_PLATFORMS:
		raise NotImplementedError(
			f"platform {name!r} has no recruiter client wiring in platforms/factory.py; "
			"add its client construction there before use (Issue #3631)"
		)
	client = BossRecruiterClient(auth, delay=delay, cdp_url=cdp_url, browser_source=policy.name)
	return plat_cls(client)


__all__ = ["build_platform_instance", "build_recruiter_platform_instance"]
