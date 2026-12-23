from typing import Any

import click

from boss_agent_cli.auth.manager import AuthManager
from boss_agent_cli.cache.store import CacheStore
from boss_agent_cli.commands._platform import get_platform_instance
from boss_agent_cli.display import (
	boss_command_for_ctx,
	handle_auth_errors,
	handle_error_output,
	handle_not_supported,
	handle_output,
	handle_platform_error_output,
	render_action_result,
	render_simple_list,
)
from boss_agent_cli.services.job_identity import deduplicate_job_result
from boss_agent_cli.services.pagination import MAX_TRUSTED_PAGE, list_pagination, page_can_advance

MAX_FAVORITES_PAGES = 50
FAVORITES_TAG = 4
JOB_STATUS_ACTIVE = "active"
JOB_STATUS_INACTIVE = "inactive"
JOB_STATUS_UNKNOWN = "unknown"


def _hint_command(ctx: click.Context, command: str) -> str:
	"""收藏翻页、同步与候选池查询沿用当前登录态及数据目录。"""
	return boss_command_for_ctx(ctx, command, include_data_dir=True)


class FavoritesPageLimitExceeded(RuntimeError):
	"""The remote list still has more data after the bounded page budget."""


class FavoritesResponseInvalid(ValueError):
	"""成功包络里的 zpData / cardList 形状漂移（非对象 / 非列表）。

	旧实现把这两种漂移 `return [], resp` 交给调用方：sync 拿到空列表与
	error_response=None，落成 ok=true 或 UNKNOWN，Agent 无法判断该重试还是
	核对（Issue #1468）。现在显式抛出，由 sync 输出与 `favorites list` 同类的
	可重试 NETWORK_ERROR。
	"""


def _text(value: Any) -> str:
	"""文本字段恒为 str：非字符串（含 null / 数字 / dict）归空串（Issue #1807）。"""
	return value if isinstance(value, str) else ""


def _normalize_job_status(card: dict[str, Any]) -> str:
	"""将 BOSS jobValidStatus 归一化为稳定的 Agent 输出值。"""
	raw_status = card.get("jobValidStatus")
	if type(raw_status) is int and raw_status == 1:
		return JOB_STATUS_ACTIVE
	if type(raw_status) is int and raw_status == 2:
		return JOB_STATUS_INACTIVE
	if type(raw_status) is str and raw_status == "1":
		return JOB_STATUS_ACTIVE
	if type(raw_status) is str and raw_status == "2":
		return JOB_STATUS_INACTIVE
	return JOB_STATUS_UNKNOWN


def _count_job_statuses(cards: list[dict[str, Any]]) -> dict[str, int]:
	counts = {
		JOB_STATUS_ACTIVE: 0,
		JOB_STATUS_INACTIVE: 0,
		JOB_STATUS_UNKNOWN: 0,
	}
	for card in cards:
		counts[_normalize_job_status(card)] += 1
	return counts


def _card_to_shortlist_item(card: dict[str, Any]) -> dict[str, Any]:
	"""geekGetJob card → shortlist record；ID 不是字符串时归空串，由入库层按缺主键跳过。

	字段名以 mitmproxy 实测为准（securityId/encryptJobId/jobName/brandName/cityName/jobSalary）。
	NOT NULL 字段（title/company/city/salary）兜底空串，防脏 card 触发 IntegrityError。
	"""
	labels = card.get("jobLabels")
	lid = card.get("lid")
	security_id = card.get("securityId")
	job_id = card.get("encryptJobId")
	# 类型漂移的 ID 不能 str() 成 Python repr 落库（"True" / "5" /
	# "{'a': 1}"），那会进候选池再喂给 apply / greet（Issue #1807）。
	tags = labels if isinstance(labels, list) else []
	return {
		"security_id": _text(security_id),
		"job_id": _text(job_id),
		"lid": lid if isinstance(lid, str) else "",
		"title": _text(card.get("jobName")),
		"company": _text(card.get("brandName")),
		"city": _text(card.get("cityName")),
		"salary": _text(card.get("jobSalary")),
		"job_status": _normalize_job_status(card),
		"source": "favorites",
		"tags": [tag for tag in tags if isinstance(tag, str) and tag],
		"note": "",
	}


def _redact_for_display(item: dict[str, Any]) -> dict[str, Any]:
	"""脱敏预览输出：security_id/job_id/lid → [REDACTED]（照 export 脱敏约定，issue #354 契约）。

	list 预览不回显完整标识；sync 落库仍存完整值（用户从 shortlist list 取值喂 AI 命令）。
	"""
	redacted = dict(item)
	for key in ("security_id", "job_id", "lid"):
		if key in redacted:
			redacted[key] = "[REDACTED]"
	return redacted


def collect_favorites_items(
	platform: Any,
	*,
	max_pages: int = MAX_FAVORITES_PAGES,
) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
	"""兼容只需要条目的调用方；完整性信息由 collect_favorites_page 提供。"""
	items, error_response, _pages_scanned, _truncated = collect_favorites_page(platform, max_pages=max_pages)
	return items, error_response


def collect_favorites_page(
	platform: Any,
	*,
	max_pages: int = MAX_FAVORITES_PAGES,
) -> tuple[list[dict[str, Any]], dict[str, Any] | None, int, bool]:
	"""安全聚合多页职位收藏，保留原始顺序并报告重复页早停的完整性。

	返回 (items, error_response, pages_scanned, truncated)：
	- 成功聚合：([cards...], None, 已请求页数, 是否因仍有后续的重复页早停)
	- 任一页平台失败：([], raw_response, 已请求页数, False)
	- 成功包络但 zpData / cardList 形状漂移：抛 FavoritesResponseInvalid

	v1 固定 isActive=true；平台仍可能返回 jobValidStatus=2 的失效职位，调用方必须按字段判断。
	encryptJobId 做 seen_signature（比 securityId 稳定，避免 securityId 跨请求变化导致重复页检测失效）。
	同一职位（按职位 ID）跨页重复出现时只保留首条（Issue #2753）。
	"""
	items: list[dict[str, Any]] = []
	page = 1
	seen_signatures: set[tuple[str, ...]] = set()
	seen_job_ids: set[str] = set()
	pages_scanned = 0
	truncated = False

	for _ in range(max_pages):
		resp = platform.job_favorites(page=page, tag=FAVORITES_TAG, is_active=True)
		pages_scanned += 1
		if not platform.is_success(resp):
			return [], resp, pages_scanned, False

		platform_data = platform.unwrap_data(resp)
		if not isinstance(platform_data, dict):
			# 平台失败有 is_success 分支；成功包络里的形状漂移是协议问题，
			# 不能用空列表伪装成功（Issue #1468）。
			raise FavoritesResponseInvalid("职位收藏响应格式无效：zpData 不是对象")
		# 只有 null / 缺失才归空页；``{}`` / ``""`` / ``0`` 这类假值非列表同样是
		# 形状漂移，不能静默变成「没有收藏」（Issue #1856）。
		raw_page_items = platform_data.get("cardList")
		page_items = [] if raw_page_items is None else raw_page_items
		if not isinstance(page_items, list):
			raise FavoritesResponseInvalid("职位收藏响应格式无效：cardList 不是列表")
		if not page_items:
			break

		dict_items = [item for item in page_items if isinstance(item, dict)]
		if not dict_items:
			# 页面非空但没有任何对象元素：重复页签名恒为空、聚合只会堆垃圾，
			# 翻满上限后还会误报「收藏太多」（Issue #1857）。
			raise FavoritesResponseInvalid("职位收藏响应格式无效：cardList 元素不是对象")

		identities = [_text(item.get("encryptJobId")).strip() for item in dict_items]
		# 类型漂移或纯空白 ID 与缺失同口径，不能 str() 后充当重复页证据（Issue #2954）。
		# 卡片缺少 encryptJobId 时签名恒为空，无法判断是否重复页；此时继续聚合，
		# 避免把缺字段的新页面当成重复页丢掉（终止交给 hasMore / max_pages）。
		if any(identities):
			signature = tuple(identities)
			if signature in seen_signatures:
				# 与沟通聚合同口径：只有平台明确 ``hasMore=False`` 才能证明列表结束；
				# 缺失 / null / 类型漂移都是「无法证明完整」。保留早停避免重复请求，
				# 但结果只是前缀，必须标记不完整（Issue #2956 / #3233 的
				# friend_list_pages 口径）。
				if platform_data.get("hasMore") is not False:
					truncated = True
				break
			seen_signatures.add(signature)
		# 整页签名只挡「整页重复」：翻页期间收藏列表前移时，上一页末尾的卡片会在
		# 下一页开头再出现一次，sync 的 existing_count / active_count 随之虚高。
		# 按职位 ID 跨页保留首条，与 search / export 的聚合同口径；没有可用职位
		# ID 的卡片照旧保留（Issue #2753）。
		items.extend(deduplicate_job_result(dict_items, seen_job_ids=seen_job_ids))

		if platform_data.get("hasMore") is False:
			break
		page += 1
	else:
		raise FavoritesPageLimitExceeded(
			f"职位收藏超过安全分页上限 {max_pages} 页，未写入不完整结果"
		)

	return items, None, pages_scanned, truncated


@click.group("favorites")
def favorites_group() -> None:
	"""读取 BOSS 职位收藏并同步有效职位（list 远端只读预览，sync 写入本地 shortlist）。"""


@favorites_group.command("list")
@click.option("--page", default=1, type=click.IntRange(1, MAX_TRUSTED_PAGE), show_default=True, help="页码")
@click.pass_context
@handle_auth_errors("favorites-list")
def favorites_list_cmd(ctx: click.Context, page: int) -> None:
	"""预览职位收藏单页（不落库）。

	security_id/job_id 脱敏为 [REDACTED]（遵循导出脱敏约定）；终端表格不显示这两个 ID。
	查看详情或喂给 ai analyze-jd/fit/resume-optimize/chat-coach，需先 favorites sync 落库，
	再用 `boss --json shortlist list` 取完整标识。
	"""
	data_dir = ctx.obj["data_dir"]
	logger = ctx.obj["logger"]

	auth = AuthManager(data_dir, logger=logger, platform=ctx.obj.get("platform", "zhipin"))
	with get_platform_instance(ctx, auth) as platform:
		try:
			raw = platform.job_favorites(page=page, tag=FAVORITES_TAG, is_active=True)
		except NotImplementedError as exc:
			handle_not_supported(ctx, "favorites-list", exc, fallback_message="当前平台不支持职位收藏")
			return
		if not platform.is_success(raw):
			handle_platform_error_output(
				ctx, "favorites-list", platform, raw,
				fallback_message="职位收藏获取失败",
			)
			return
		platform_data = platform.unwrap_data(raw)
		if not isinstance(platform_data, dict):
			# 平台数据形状问题对只读命令是可重试的；handle_platform_error_output
			# 在成功包络上会落到 UNKNOWN（写操作口径「核对是否生效」），对 list
			# 是误导（Issue #1233）。
			handle_error_output(
				ctx,
				"favorites-list",
				code="NETWORK_ERROR",
				message="职位收藏响应格式无效",
				recoverable=True,
				recovery_action=f"重试；若持续出现，用 {_hint_command(ctx, 'doctor')} 检查登录态与网络",
			)
			return
		raw_cards = platform_data.get("cardList")
		cards = [] if raw_cards is None else raw_cards
		if not isinstance(cards, list):
			handle_error_output(
				ctx,
				"favorites-list",
				code="NETWORK_ERROR",
				message="职位收藏响应格式无效",
				recoverable=True,
				recovery_action=f"重试；若持续出现，用 {_hint_command(ctx, 'doctor')} 检查登录态与网络",
			)
			return

	valid_cards = [card for card in cards if isinstance(card, dict)]
	if cards and not valid_cards:
		# 非空响应里没有一个可识别的卡片：与 sync 的 FavoritesResponseInvalid
		# （#1857）同一口径按可重试的格式错误处理，不能用空列表伪装「没有收藏」
		# （Issue #2136）。
		handle_error_output(
			ctx,
			"favorites-list",
			code="NETWORK_ERROR",
			message="职位收藏响应格式无效：cardList 元素不是对象",
			recoverable=True,
			recovery_action=f"重试；若持续出现，用 {_hint_command(ctx, 'doctor')} 检查登录态与网络",
		)
		return
	status_counts = _count_job_statuses(valid_cards)
	items = [_redact_for_display(_card_to_shortlist_item(card)) for card in valid_cards]

	# 与 history / recommend 同一口径：缺失 hasMore 时为 null，不伪造成 false。
	# 与其他列表命令同口径：页码钳制、hasMore 只认布尔都由共享分页服务负责，
	# 4300 位页码加一的字符串化不能把确定性本地错误兜成可重试 NETWORK_ERROR
	# （Issue #3032）。status_counts 是本命令特有证据，保留在同一 pagination 里。
	pagination = list_pagination(platform_data, page=page, rows=items)
	pagination["status_counts"] = status_counts
	has_more = pagination["has_more"]
	next_actions = [
		_hint_command(ctx, "favorites sync"),
		_hint_command(ctx, "--json shortlist list"),
		_hint_command(ctx, "detail <security_id> --job-id <job_id>"),
	]
	operator_actions = [
		"favorites sync 把明确有效的收藏同步到本地候选池（完整字段落库）。",
		"终端表格不显示 security_id / job_id，需要 ID 时加 --json 读取。",
		"httpx 快速通道只用 job_id，security_id 过期不影响取 JD。",
	]
	# 与 history 同一口径：hasMore 为真且页码未到上限时才给 --page N+1，否则
	# 只会把 Agent 送进空页或不可解析的超长页码（Issue #2012、#3032）。
	if has_more is True and page_can_advance(pagination):
		next_actions.append(_hint_command(ctx, f"favorites list --page {pagination['page'] + 1}"))
	elif has_more is True:
		operator_actions.append(
			f"已达可信页码上限（--page {MAX_TRUSTED_PAGE}），平台仍报告有更多记录；"
			"如需继续，请调整筛选条件后重新查询"
		)
	if has_more is None:
		operator_actions.append("平台未提供可靠的下一页标记，不能仅凭本页数量判断是否还有记录")
	hints = {"next_actions": next_actions, "operator_actions": operator_actions}
	handle_output(
		ctx, "favorites-list", items,
		render=lambda data: render_simple_list(
			data, "favorites",
			[
				("title", "title", "bold cyan"),
				("company", "company", "green"),
				("city", "city", "yellow"),
				("salary", "salary", "dim"),
				("job_status", "job_status", "magenta"),
				("source", "source", "magenta"),
			],
		),
		pagination=pagination, hints=hints,
	)


@favorites_group.command("sync")
@click.pass_context
@handle_auth_errors("favorites-sync")
def favorites_sync_cmd(ctx: click.Context) -> None:
	"""同步明确有效的职位收藏到本地候选池（远端只读，本地 upsert 并刷新访问 ID）。"""
	data_dir = ctx.obj["data_dir"]
	logger = ctx.obj["logger"]

	auth = AuthManager(data_dir, logger=logger, platform=ctx.obj.get("platform", "zhipin"))
	with get_platform_instance(ctx, auth) as platform:
		try:
			cards, error_response, pages_scanned, truncated = collect_favorites_page(platform)
		except NotImplementedError as exc:
			handle_not_supported(ctx, "favorites-sync", exc, fallback_message="当前平台不支持职位收藏")
			return
		except FavoritesPageLimitExceeded as exc:
			handle_error_output(
				ctx,
				"favorites-sync",
				code="RESULT_LIMIT_REACHED",
				message=str(exc),
				recoverable=True,
				recovery_action="缩小远端收藏数量后重试",
			)
			return
		except FavoritesResponseInvalid as exc:
			# 成功包络但结构漂移：与 list 同一契约，可重试，不能落成 UNKNOWN 或
			# 静默导入空批次（Issue #1468）。
			handle_error_output(
				ctx,
				"favorites-sync",
				code="NETWORK_ERROR",
				message=str(exc),
				recoverable=True,
				recovery_action=f"重试；若持续出现，用 {_hint_command(ctx, 'doctor')} 检查登录态与网络",
			)
			return
		if error_response is not None:
			# sync 的远端调用全是 GET，本地 upsert 只在取数成功后发生；取数阶段的
			# 失败仍是可重试的只读错误，不能报「核对本次写操作是否生效」（#3107）。
			handle_platform_error_output(
				ctx, "favorites-sync", platform, error_response,
				fallback_message="职位收藏同步失败", read_only_operation=True,
			)
			return

		valid_cards = [card for card in cards if isinstance(card, dict)]
		status_counts = _count_job_statuses(valid_cards)
		active_cards = [card for card in valid_cards if _normalize_job_status(card) == JOB_STATUS_ACTIVE]
		items = [_card_to_shortlist_item(card) for card in active_cards]

		with CacheStore(ctx.obj["data_dir"] / "cache" / "boss_agent.db") as cache:
			result = cache.add_shortlist_batch(items, source="favorites")

	warnings = ["收藏列表重复页仍声明有后续，已提前停止；本次同步不完整，计数仅覆盖已扫描前缀。"] if truncated else []
	handle_output(
		ctx, "favorites-sync",
		{
			"imported_count": result["imported_count"],
			"existing_count": result["existing_count"],
			"skipped_count": result["skipped_count"],
			"active_count": status_counts[JOB_STATUS_ACTIVE],
			"inactive_count": status_counts[JOB_STATUS_INACTIVE],
			"unknown_count": status_counts[JOB_STATUS_UNKNOWN],
			"pages_scanned": pages_scanned,
			"truncated": truncated,
		},
		render=lambda d: render_action_result(
			d,
			title="favorites sync",
			next_steps=[
				_hint_command(ctx, "shortlist list"),
				_hint_command(ctx, "shortlist compare"),
			],
		),
		hints={
			"next_actions": [
				_hint_command(ctx, "shortlist list"),
				_hint_command(ctx, "shortlist compare"),
				_hint_command(ctx, "apply <security_id> <job_id>"),
				_hint_command(ctx, "greet <security_id> <job_id>"),
			],
			"warnings": warnings,
			"operator_actions": warnings,
		},
	)
