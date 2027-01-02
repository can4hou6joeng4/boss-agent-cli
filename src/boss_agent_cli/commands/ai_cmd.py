"""AI 简历优化命令组。

子命令：config / analyze-jd / polish / optimize / suggest
"""

import json
import math
import os
import stat
from pathlib import Path
from typing import Any, cast

import click

from boss_agent_cli.ai.config import (
	AIConfigInvalidError,
	AIConfigStore,
	AIConfigValueError,
	DEFAULT_AI_TIMEOUT_SECONDS,
	PROVIDER_BASE_URLS,
	ai_float_setting,
	ai_int_setting,
	ai_text_setting,
	normalize_base_url,
	provider_endpoint,
	validate_ai_settings,
)
from boss_agent_cli.ai.prompts import (
	CHAT_COACH_PROMPT,
	CHAT_REPLY_PROMPT,
	COVER_LETTER_PROMPT,
	COVER_LETTER_REVIEW_PROMPT,
	COVER_LETTER_REVISE_PROMPT,
	INTERVIEW_PREP_PROMPT,
	JD_ANALYSIS_PROMPT,
	RESUME_OPTIMIZE_FOR_JD_PROMPT,
	RESUME_OPTIMIZE_SIMPLE_PROMPT,
	RESUME_POLISH_PROMPT,
	RESUME_SUGGEST_PROMPT,
	SUGGEST_KEYWORDS_PROMPT,
)
from boss_agent_cli.ai.service import AIService, AIServiceError, mask_secret_like, recovery_action_for
from boss_agent_cli.cache.store import CacheStore
from boss_agent_cli.display import (
	boss_command_for_ctx,
	handle_error_output,
	handle_output,
	positional_hint,
	render_action_result,
	render_ai_result,
	shell_argument,
)
from boss_agent_cli.resume.models import resume_to_text
from boss_agent_cli.resume.store import ResumeStore, resume_name_input_error
from boss_agent_cli.services.json_files import path_mode


#: 各 prompt 的 JSON 示例承诺的顶层字段类型；只校验模型实际给出的字段，
#: 不替模型补键、也不改变成功信封的形状（Issue #2865）。
_AI_RESULT_TYPES: dict[str, dict[str, type]] = {
	"analyze-jd": {
		"match_score": int, "match_analysis": str, "matching_points": list,
		"gap_points": list, "suggestions": list, "risk_factors": list,
		"overall_recommendation": str,
	},
	"polish": {"polished_sections": list, "general_suggestions": list, "keyword_additions": list},
	"optimize": {
		"match_score_before": int, "match_score_after": int, "optimized_sections": list,
		"key_adjustments": list, "warnings": list,
	},
	"suggest": {"suggestions": list, "short_term_plan": str, "long_term_plan": str},
	"reply": {
		"intent_analysis": str, "reply_drafts": list, "key_points": list, "avoid": list,
	},
	"interview-prep": {"job_summary": str, "questions": list, "preparation_tips": list},
	"chat-coach": {
		"stage_analysis": str, "recruiter_intent": str, "strengths": list,
		"weaknesses": list, "next_action_recommendation": str,
		"message_templates": list, "avoid_pitfalls": list,
	},
	"resume-optimize": {
		"match_score": int, "key_suggestions": list, "keywords_to_add": list,
		"sections_to_emphasize": list, "sections_to_reduce": list, "warnings": list,
	},
}


#: `@文件` 参数整文件读入内存拼进 prompt 前的字节上限；与 eval runner 输出侧
#: 的有界执行（stdout/stderr 各 1 MiB）同数量级，超过即拒绝而不是无界读取。
_MAX_AI_FILE_ARGUMENT_BYTES = 1 * 1024 * 1024


def _get_ai_config_store(ctx: click.Context) -> AIConfigStore:
	return AIConfigStore(ctx.obj["data_dir"])


def _get_resume_store(ctx: click.Context) -> ResumeStore:
	return ResumeStore(ctx.obj["data_dir"] / "resumes")


def _hint_command(ctx: click.Context, command: str) -> str:
	"""AI 命令的后继与恢复提示沿用本地简历、缓存与 AI 配置所在的数据目录。"""
	return boss_command_for_ctx(ctx, command, include_data_dir=True)


def _mask_provider_echo(provider: str) -> str:
	"""未知 provider 回显用的遮蔽：不像合法 provider 名的值整体按疑似凭据处理。

	合法 provider 名是 ``PROVIDER_BASE_URLS`` 里的短小写枚举；用户常把 API key
	误填进 ``--provider``。``mask_secret_like`` 只遮 sk- / ak- / rk- 前缀，裸密钥
	（OpenRouter 旧格式、JWT、Azure key 等）遮不住，信封层也只认 key=value /
	Bearer / URL userinfo，会原文回显（Issue #3391 同族）。因此凡不像合法名的值
	一律整体遮蔽：宁可少回显一个错误提示，也不把疑似密钥写进终端 / 日志 / 截图。
	"""
	stripped = provider.strip()
	if stripped in PROVIDER_BASE_URLS:
		# 已登记 provider 不会走到这里；防御性保留可读回显。
		return mask_secret_like(stripped)
	# 走到这里说明 provider 不在登记表：无法可靠区分「拼错的 provider 名」与
	# 「误填的裸密钥」（裸密钥也可能全是小写字母）。整体遮蔽最安全——错误消息
	# 已列出全部合法 provider，用户不需要看到自己输错的原值。
	return "***"


def _ai_config_invalid(ctx: click.Context, exc: AIConfigValueError) -> None:
	"""配置项类型漂移统一按 CONFIG_INVALID 上报并给修复命令。"""
	recovery_hint = exc.recovery_hint or "ai config"
	recovery_command = _hint_command(ctx, recovery_hint)
	handle_error_output(
		ctx,
		"ai-config",
		code="CONFIG_INVALID",
		message=str(exc),
		recoverable=True,
		# recovery_action 与 next_actions 必须指向同一个数据目录（Issue #3274）。
		recovery_action=f"{recovery_command} 修正后重试",
		hints={"next_actions": [recovery_command]},
	)
	ctx.exit(1)


def _strict_resolved_base_url(ctx: click.Context, store: Any) -> str | None:
	"""回显实际生效的端点；配置项类型漂移时按 CONFIG_INVALID 拒绝。

	``load_config().get("ai_base_url")`` 拿到 ``true`` 这类漂移值会被
	``provider_endpoint`` 原样当成地址回显（Issue #1967）。
	"""
	try:
		config = store.load_config()
		provider = ai_text_setting(config, "ai_provider")
		base_url = ai_text_setting(config, "ai_base_url")
		# 类型漂移（Issue #1967）与 URL 语法漂移都要在回显前拒绝：执行路径的
		# _create_ai_service() 会先 normalize_base_url()，坏地址在真实调用时报
		# CONFIG_INVALID，配置查看却回显成「生效端点」（Issue #2858）。
		base_url = normalize_base_url(base_url) if base_url else None
	except AIConfigValueError as exc:
		_ai_config_invalid(ctx, exc)
		raise
	return provider_endpoint(provider, base_url)


def _create_ai_service(ctx: click.Context) -> AIService | None:
	"""从配置创建 AIService 实例，未配置时返回 None。

	数值项在构造前统一校验：``ai_temperature`` / ``ai_max_tokens`` 被写成
	字符串或数组时，坏值会被原样塞进请求 payload、由服务商返回 400，调用方
	只看到泛化的平台错误（Issue #1209）。``ValueError`` 由调用方映射成
	``INVALID_PARAM`` 与修复命令，不能兜成可重试的网络错误。
	"""
	store = _get_ai_config_store(ctx)
	config = store.load_config()
	# 字符串项的类型校验必须在 is_configured() 之前（Issue #3103）：空容器 /
	# 0 / False 会被 all([provider, model]) 吞成「未配置」，把坏类型误报成
	# AI_NOT_CONFIGURED，还引导用户白填一遍 API key；现在所有非字符串类型
	# 都先由 ai_text_setting 报出具体的 CONFIG_INVALID。
	model = ai_text_setting(config, "ai_model") or ""
	provider = ai_text_setting(config, "ai_provider")
	raw_base_url = ai_text_setting(config, "ai_base_url")
	if not store.is_configured():
		return None
	api_key = store.get_api_key()
	if not model.strip():
		raise AIConfigValueError(
			"AI 配置项 ai_model 未设置或为空",
			recovery_hint="ai config --model <model>",
		)
	# 空串与 None / 缺键同口径视为未设置，与 ``AIConfigStore.get_base_url`` 一致：
	# 旧版本的 ``--clear-base-url`` 写入的是空串，按 ``is not None`` 判断会把它送进
	# 校验并让每条 AI 命令报 CONFIG_INVALID（Issue #2253）。纯空白串仍按损坏拒绝。
	base_url = normalize_base_url(raw_base_url) if raw_base_url else None
	base_url = provider_endpoint(provider, base_url)
	if not api_key or not base_url:
		return None
	temperature = ai_float_setting(config, "ai_temperature", 0.7)
	max_tokens = ai_int_setting(config, "ai_max_tokens", 4096)
	timeout_seconds = ai_int_setting(config, "ai_timeout_seconds", DEFAULT_AI_TIMEOUT_SECONDS)
	return AIService(
		base_url=base_url,
		api_key=api_key,
		model=model,
		temperature=temperature,
		max_tokens=max_tokens,
		timeout_seconds=timeout_seconds,
	)


def _require_ai_service(ctx: click.Context) -> AIService | None:
	"""获取 AIService，未配置时输出错误信封并返回 None。"""
	try:
		svc = _create_ai_service(ctx)
	except ValueError as exc:
		# 本地配置坏值：重试同一条命令必然复现，给 CONFIG_INVALID 与修复命令，
		# 不能落成可重试的 NETWORK_ERROR（Issue #1209）；独立错误码避免把
		# 「配置修好后可重试」混入纯参数错误的 INVALID_PARAM（Issue #1525）。
		# 字符串项自带更贴题的修复子命令（Issue #1428、#1431），数值项沿用冒烟提示。
		hint = getattr(exc, "recovery_hint", None) or "ai config --max-tokens 4096 --temperature 0.7"
		handle_error_output(
			ctx, "ai",
			code="CONFIG_INVALID",
			message=f"本地 AI 配置损坏：{exc}",
			recoverable=True,
			recovery_action=_hint_command(ctx, hint),
		)
		ctx.exit(1)
		return None
	if svc is None:
		# provider / model / api_key 都在、只缺端点时，笼统的「AI 服务未配置」会把人
		# 引去重填 key；真正要改的是 provider 名或补 base_url。
		provider = _get_ai_config_store(ctx).unresolved_provider()
		if provider is not None:
			handle_error_output(
				ctx, "ai",
				code="AI_NOT_CONFIGURED",
				message=f"AI provider {provider!r} 没有可用端点（provider 未登记或未设置 --base-url）",
				recoverable=True,
				recovery_action=_hint_command(ctx, "ai config --provider <已登记的 provider>")
				+ "，或使用 --base-url 指向自建 OpenAI 兼容端点",
			)
		else:
			handle_error_output(
				ctx, "ai",
				code="AI_NOT_CONFIGURED",
				message="AI 服务未配置",
				recoverable=True,
				recovery_action=_hint_command(ctx, "ai config --provider <provider> --model <model> --api-key <key>"),
			)
		ctx.exit(1)
		return None
	return svc


def _load_resume_text(ctx: click.Context, resume_name: str) -> str | None:
	"""加载简历纯文本；不存在、文件损坏或名称为空 / 过长时输出对应错误。

	损坏与缺失必须分开报：坏文件不报 ``RESUME_NOT_FOUND``，否则 Agent 照
	``resume list`` 只看得到空列表、``resume init`` 又被同名文件挡住
	（``RESUME_ALREADY_EXISTS``），恢复链断在这里（Issue #1369）。

	空名与超长名在访问路径前按 INVALID_PARAM 拒绝：直接读路径会让
	ENAMETOOLONG 被兜成「简历损坏」，消息带出本机绝对路径，指引里的
	``resume delete`` 也无法执行（Issue #2969）。
	"""
	name_error = resume_name_input_error(resume_name)
	if name_error is not None:
		message, recovery = name_error
		list_cmd = _hint_command(ctx, "resume list")
		handle_error_output(
			ctx,
			"ai",
			code="INVALID_PARAM",
			message=message,
			recovery_action=f"{recovery}；用 {list_cmd} 查看已有简历",
			hints={"next_actions": [list_cmd]},
		)
		ctx.exit(1)
		return None
	store = _get_resume_store(ctx)
	resume, load_error = store.get_with_error(resume_name)
	if resume is not None:
		return resume_to_text(resume)
	if load_error is not None:
		delete_cmd = _hint_command(ctx, f"resume delete {positional_hint(resume_name)}")
		handle_error_output(
			ctx,
			"ai",
			code="RESUME_FILE_INVALID",
			message=f"简历文件 '{resume_name}.json' 损坏：{load_error}",
			recovery_action=(
				f"修正 resumes/{resume_name}.json 的 JSON 内容后重试，"
				f"或执行 {delete_cmd} 后重新创建；该文件只存在本机"
			),
			hints={"next_actions": [delete_cmd, _hint_command(ctx, "resume list")]},
		)
		ctx.exit(1)
		return None
	handle_error_output(
		ctx, "ai",
		code="RESUME_NOT_FOUND",
		message=f"简历 '{resume_name}' 不存在",
	)
	ctx.exit(1)
	return None


def _ensure_text_not_blank(
	ctx: click.Context, command: str, label: str, value: str, hint: str
) -> None:
	"""空白文本参数不得照常发起一次计费请求（Issue #1975）。"""
	if value.strip():
		return
	handle_error_output(
		ctx,
		command,
		code="INVALID_PARAM",
		message=f"{label}不能为空或只包含空白字符",
		recovery_action=f"传入{label}或 @文件路径 后重试",
		hints={"next_actions": [_hint_command(ctx, hint)]},
	)
	ctx.exit(1)


def _read_text_argument(ctx: click.Context, value: str) -> str | None:
	"""展开 `@文件路径` 参数；读不出来时输出信封并返回 None。

	`read_text` 对 GBK 保存的 JD、误选的 PDF/图片会抛 `UnicodeDecodeError`，
	传目录会抛 `IsADirectoryError`，权限不足会抛 `PermissionError`；
	这些都不该变成 traceback。
	"""
	if not value.startswith("@"):
		return value
	file_path = Path(value[1:])
	try:
		mode = path_mode(file_path)
	# 路径元数据读不出来时不能报「不存在」：会把权限 / 文件系统错误伪装成
	# 参数错误（Issue #1714）。
	except OSError as exc:
		handle_error_output(
			ctx,
			"ai",
			code="LOCAL_IO_ERROR",
			message=f"读取 {file_path} 的路径状态失败: {exc}",
			recovery_action="确认该路径可读后重试",
		)
		ctx.exit(1)
		return None
	if mode is None:
		handle_error_output(
			ctx,
			"ai",
			code="INVALID_PARAM",
			message=f"文件 '{file_path}' 不存在",
			recovery_action="检查 @ 后面的文件路径是否存在后重试",
		)
		ctx.exit(1)
		return None
	if stat.S_ISDIR(mode):
		handle_error_output(
			ctx,
			"ai",
			code="INVALID_PARAM",
			message=f"'{file_path}' 是目录，需要传入文件路径",
			recovery_action="把 @ 后面的目录换成具体的 UTF-8 文本文件路径后重试",
		)
		ctx.exit(1)
		return None
	# FIFO / 设备 / 悬空链接不能直接 read_text：前者会永久阻塞，后两者没有内容。
	if not stat.S_ISREG(mode):
		handle_error_output(
			ctx,
			"ai",
			code="INVALID_PARAM",
			message=f"'{file_path}' 不是普通文件，无法作为文本读取",
			recovery_action="把 @ 后面的路径换成 UTF-8 文本文件后重试",
		)
		ctx.exit(1)
		return None
	# 误传大文件会在 read_text 时把整文件读进内存再拼进 prompt，账单与超时
	# 都随之失控；先取字节数预检，超限直接拒绝。os.stat 跟随符号链接，与
	# read_text 的读取口径一致；与读之间的 TOCTOU 窗口对本防护可忽略。
	try:
		file_size = os.stat(file_path).st_size
	except OSError as exc:
		handle_error_output(
			ctx,
			"ai",
			code="LOCAL_IO_ERROR",
			message=f"读取 {file_path} 的路径状态失败: {exc}",
			recovery_action="确认该路径可读后重试",
		)
		ctx.exit(1)
		return None
	if file_size > _MAX_AI_FILE_ARGUMENT_BYTES:
		handle_error_output(
			ctx,
			"ai",
			code="INVALID_PARAM",
			message=(
				f"文件 '{file_path}' 大小 {file_size} 字节，"
				f"超过 @文件 参数的 {_MAX_AI_FILE_ARGUMENT_BYTES} 字节上限"
			),
			recovery_action="缩小文件或改为直接粘贴正文后重试",
		)
		ctx.exit(1)
		return None
	try:
		return file_path.read_text(encoding="utf-8")
	except UnicodeDecodeError:
		handle_error_output(
			ctx,
			"ai",
			code="INVALID_PARAM",
			message=f"文件 '{file_path}' 不是 UTF-8 编码的文本；请先转存为 UTF-8 后重试",
			recovery_action="先把文件转存为 UTF-8 文本，再重新传入 @<文件> 路径",
		)
		ctx.exit(1)
		return None
	except OSError as exc:
		handle_error_output(
			ctx, "ai",
			code="LOCAL_IO_ERROR",
			message=f"读取 {file_path} 失败: {exc.strerror or exc}",
		)
		ctx.exit(1)
		return None


def _call_ai(ctx: click.Context, svc: AIService, prompt: str, expected_types: dict[str, type] | None = None) -> dict[str, Any] | None:
	"""调用 AI 并解析 JSON 结果，失败时输出错误信封。"""
	try:
		raw = svc.chat([
			{"role": "system", "content": "你是求职顾问。所有输出使用 JSON 格式。"},
			{"role": "user", "content": prompt},
		])
	except AIServiceError as exc:
		handle_error_output(
			ctx, "ai",
			code=exc.code,
			message=f"AI 服务调用失败: {exc}",
			recoverable=exc.recoverable,
			recovery_action=recovery_action_for(
				exc,
				"检查网络连接和密钥配置，重试",
				config_command=_hint_command(ctx, "ai config"),
			),
		)
		ctx.exit(1)
		return None

	# 尝试提取 JSON（兼容 markdown 代码块包裹）
	text = raw.strip()
	if text.startswith("```"):
		lines = text.split("\n")
		lines = [ln for ln in lines if not ln.startswith("```")]
		text = "\n".join(lines).strip()

	try:
		parsed = json.loads(text)
	# 超长整数（3.11+）与深嵌套同样是模型输出不可解析，走 AI_PARSE_ERROR 信封。
	except (ValueError, RecursionError):
		handle_error_output(
			ctx, "ai",
			code="AI_PARSE_ERROR",
			message="AI 返回结果解析失败",
			recoverable=True,
			recovery_action="重试（模型输出不稳定时可能发生）",
		)
		ctx.exit(1)
		return None
	if not isinstance(parsed, dict):
		# 顶层是数组 / 字符串 / 数字同样是解析失败：调用方会在
		# `result.setdefault(...)` 处抛 AttributeError，把信封变成 traceback。
		handle_error_output(
			ctx, "ai",
			code="AI_PARSE_ERROR",
			message=f"AI 返回结果不是 JSON 对象（收到 {type(parsed).__name__}）",
			recoverable=True,
			recovery_action="重试（模型输出不稳定时可能发生）",
		)
		ctx.exit(1)
		return None
	if expected_types and not _validate_present_ai_result(ctx, parsed, expected_types):
		return None
	return cast("dict[str, Any]", parsed)


def _ai_value_matches_type(value: Any, want: type) -> bool:
	"""AI 结果的严格类型判定：`bool` 不是 `int` 分数（Issue #3273）。"""
	if want is int and isinstance(value, bool):
		return False
	return isinstance(value, want)


def _validate_present_ai_result(ctx: click.Context, result: dict[str, Any], expected: dict[str, type]) -> bool:
	"""校验模型已给出的字段类型，缺失字段留给各命令自行补缺省（Issue #2865）。"""
	for key, want in expected.items():
		if key not in result:
			continue
		value = result[key]
		if _ai_value_matches_type(value, want):
			continue
		handle_error_output(
			ctx, "ai",
			code="AI_PARSE_ERROR",
			message=f"AI 返回结果字段 {key} 必须是 {want.__name__}（收到 {type(value).__name__}）",
			recoverable=True,
			recovery_action="重试（模型输出不稳定时可能发生）",
		)
		ctx.exit(1)
		return False
	return True


def _fill_and_validate_ai_result(ctx: click.Context, result: dict[str, Any], defaults: dict[str, Any]) -> bool:
	"""补齐缺省字段并校验已知字段类型（Issue #2859）。

	``setdefault`` 只填缺失键：模型把 ``results`` 写成字符串、把
	``greeting_opener`` 写成数字时，错误形状会以 ``ok=true`` 出信封，下游
	Agent 直接迭代/展示时才会崩。与顶层非对象同口径按 ``AI_PARSE_ERROR``
	返回可重试错误，不把坏值伪装成合法结果。
	"""
	for key, default in defaults.items():
		result.setdefault(key, default)
		value = result[key]
		if _ai_value_matches_type(value, type(default)):
			continue
		handle_error_output(
			ctx, "ai",
			code="AI_PARSE_ERROR",
			message=f"AI 返回结果字段 {key} 必须是 {type(default).__name__}（收到 {type(value).__name__}）",
			recoverable=True,
			recovery_action="重试（模型输出不稳定时可能发生）",
		)
		ctx.exit(1)
		return False
	return True


def _call_cover_letter_review(ctx: click.Context, svc: AIService, prompt: str) -> dict[str, Any] | None:
	"""调用 AI 评审求职信并严格校验评审字段，畸形时输出 AI_PARSE_ERROR 信封。"""
	review = _call_ai(ctx, svc, prompt)
	if review is None:
		return None
	if not _validate_cover_letter_review(ctx, review):
		return None
	return review


def _validate_cover_letter_review(ctx: click.Context, review: dict[str, Any]) -> bool:
	"""严格校验评审 JSON：rating 为 1-5 真整数、needs_improvement 为真布尔、feedback 字符串、focus_areas 字符串列表。"""
	expected: dict[str, type] = {
		"rating": int,
		"needs_improvement": bool,
		"feedback": str,
		"focus_areas": list,
	}
	message: str | None = None
	for key, want in expected.items():
		if key not in review:
			message = f"AI 评审结果缺少字段 {key}"
			break
		value = review[key]
		if not _ai_value_matches_type(value, want):
			message = f"AI 返回结果字段 {key} 必须是 {want.__name__}（收到 {type(value).__name__}）"
			break
	if message is None:
		rating = review["rating"]
		if not 1 <= rating <= 5:
			message = f"AI 返回结果字段 rating 必须在 1 到 5 之间（收到 {rating}）"
	if message is None:
		for item in review["focus_areas"]:
			if not isinstance(item, str):
				message = f"AI 返回结果字段 focus_areas 必须是 str 列表（元素收到 {type(item).__name__}）"
				break
	if message is None:
		return True
	handle_error_output(
		ctx, "ai",
		code="AI_PARSE_ERROR",
		message=message,
		recoverable=True,
		recovery_action="重试（模型输出不稳定时可能发生）",
	)
	ctx.exit(1)
	return False


def _fit_missing_detail_item(ctx: click.Context, item: dict[str, Any]) -> dict[str, Any]:
	security_id = str(item.get("security_id") or "")
	hint = (
		f"先 {_hint_command(ctx, f'detail {positional_hint(security_id)}')}"
		if security_id
		else f"先 {_hint_command(ctx, 'detail <security_id>')}"
	)
	return {
		"job_id": item.get("job_id", ""),
		"security_id": security_id,
		"title": item.get("title", ""),
		"company": item.get("company", ""),
		"status": "缺详情",
		"hint": hint,
	}


def _build_fit_prompt(resume_text: str, jobs: list[dict[str, Any]]) -> str:
	payload = {
		"resume": resume_text,
		"jobs": jobs,
		"output_schema": {
			"results": [
				{
					"selector": "string",
					"title": "string",
					"match_score": "0-100 integer",
					"gaps": ["string"],
					"keyword_hits": ["string"],
					"recommendation": "string",
				},
			],
		},
	}
	return (
		"请基于本地简历和已缓存职位详情，逐岗评估匹配度。"
		"只返回 JSON，不要包含 markdown。字段必须符合 output_schema。\n\n"
		f"{json.dumps(payload, ensure_ascii=False)}"
	)


@click.group("ai")
def ai_group() -> None:
	"""AI 简历优化。"""


@ai_group.command("config")
@click.option("--provider", default=None, help="AI 提供商（openai/deepseek/moonshot/openrouter/qwen/zhipu/siliconflow/opendesign-go/worldrouter/ollama/vllm/custom）")
@click.option("--model", default=None, help="模型名称（如 gpt-4o / claude-sonnet-4.5 / deepseek-chat）")
@click.option("--api-key", default=None, help="API 密钥（将加密存储；空值会被拒绝，清除密钥请用 --clear-api-key）")
@click.option("--clear-api-key", is_flag=True, default=False, help="删除已存储的 API 密钥（与 --api-key 互斥；没有密钥时也安全）")
@click.option("--base-url", default=None, help="自定义 API 基础地址（provider=custom 或自建代理时使用）")
@click.option("--clear-base-url", is_flag=True, default=False, help="清除已保存的自定义基础地址（与 --base-url 互斥），回到 provider 登记表里的默认端点")
@click.option("--temperature", default=None, type=click.FloatRange(min=0), help="生成温度")
@click.option("--max-tokens", default=None, type=click.IntRange(min=1), help="最大令牌数")
@click.option("--timeout-seconds", default=None, type=click.IntRange(min=1), help="单次 AI 请求的等待上限（秒）")
@click.pass_context
def ai_config_cmd(ctx: click.Context, provider: str | None, model: str | None, api_key: str | None, clear_api_key: bool, base_url: str | None, clear_base_url: bool, temperature: float | None, max_tokens: int | None, timeout_seconds: int | None) -> None:
	"""查看或设置 AI 服务配置"""
	store = _get_ai_config_store(ctx)

	# 无参数时显示当前配置。字符串项必须用 `is not None` 判断：`--model ""`
	# 是显式传入的空值，按真值判断会退化成查看配置，悄悄吞掉调用方的意图
	# （Issue #1499）。
	has_updates = (
		provider is not None
		or model is not None
		or api_key is not None
		or clear_api_key
		or base_url is not None
		or clear_base_url
		or temperature is not None
		or max_tokens is not None
		or timeout_seconds is not None
	)
	if not has_updates:
		config = store.load_config()
		# 诊断输出不能比执行路径更乐观：类型 / 语法漂移的配置在这里就按
		# CONFIG_INVALID 拒绝，避免 ai reply 确定性失败而 ai config 报 ok（Issue #3390）。
		try:
			validate_ai_settings(config)
		except AIConfigValueError as exc:
			_ai_config_invalid(ctx, exc)
			return
		config["api_key_set"] = store.api_key_is_set()
		config.pop("ai_api_key", None)
		# 回显解析后的实际端点：只设 --provider 时 ai_base_url 是空的，
		# 真正生效的地址来自 PROVIDER_BASE_URLS 查表，用户此前无从确认。
		# provider 名相近时（如 openrouter / orcarouter）记混会把 API key 与
		# 简历全文发到另一家，而界面上看不出任何差别。
		config["resolved_base_url"] = _strict_resolved_base_url(ctx, store)
		handle_output(
			ctx, "ai-config", config,
			render=lambda d: render_action_result(
				d, title="ai config", next_steps=[
					_hint_command(ctx, "ai local status"),
					_hint_command(ctx, 'ai analyze-jd "<职位描述>" --resume <name>'),
				]
			),
			hints={"next_actions": [
				_hint_command(ctx, "ai config --provider openai --model gpt-4o --api-key <key>"),
				_hint_command(ctx, "ai local configure --runtime ollama --model qwen3:14b"),
			]},
		)
		return

	# 所有校验都在任何写盘之前完成：显式空值绝不能落成空配置、更不能把已存
	# 密钥覆盖成空串（Issue #1499）。
	if api_key is not None and clear_api_key:
		handle_error_output(
			ctx, "ai-config",
			code="INVALID_PARAM",
			message="--api-key 与 --clear-api-key 不能同时使用",
			recovery_action="设置新密钥用 --api-key <key>，清除已存密钥用 --clear-api-key，二选一",
		)
		ctx.exit(1)
		return
	if provider is not None and not provider.strip():
		handle_error_output(
			ctx, "ai-config",
			code="INVALID_PARAM",
			message="--provider 不能为空或只包含空白字符",
			recovery_action="按 next_actions 传入已登记的 provider 后重试",
			hints={"next_actions": [
				_hint_command(ctx, "ai config --provider openai --model gpt-4o --api-key <key>"),
				_hint_command(ctx, "ai config"),
			]},
		)
		ctx.exit(1)
		return
	if api_key is not None and not api_key.strip():
		handle_error_output(
			ctx, "ai-config",
			code="INVALID_PARAM",
			message="--api-key 不能为空或只包含空白字符；如需清除已存密钥请使用 --clear-api-key",
			recovery_action="传入真实密钥，或用 --clear-api-key 显式清除已存凭据",
			hints={"next_actions": [
				_hint_command(ctx, "ai config --api-key <key>"),
				_hint_command(ctx, "ai config --clear-api-key"),
			]},
		)
		ctx.exit(1)
		return
	if api_key is not None:
		# 密钥要进 HTTP 请求头：首尾空白 / 换行直接去掉；非 ASCII 或控制字符永远
		# 发不出去，落盘后每条 AI 命令都会报成网络或本地 IO 错误（Issue #1952）。
		api_key = api_key.strip()
		if not api_key.isascii() or not api_key.isprintable():
			handle_error_output(
				ctx, "ai-config",
				code="INVALID_PARAM",
				message="--api-key 只能包含可打印的 ASCII 字符；请检查是否混入了换行、中文或全角字符",
				recovery_action="从服务商控制台重新复制密钥后重试",
				hints={"next_actions": [_hint_command(ctx, "ai config --api-key <key>")]},
			)
			ctx.exit(1)
			return

	# provider 写错（如 `openai-cn`）或 provider=custom 没给 base_url 时，端点解析为
	# None：写进配置后每条 AI 命令都只会回「AI 服务未配置」，用户看不出是 provider
	# 名的问题，而配置和 api_key 已经落盘。写入前先拒绝，并列出登记表里的取值。
	if provider is not None:
		# --clear-base-url 表示旧端点即将被丢弃：坏类型的旧值不能再阻塞修复
		# 命令（Issue #3275）。只在没有显式新地址、也没有清除动作时才读取它。
		effective_base_url = base_url
		if effective_base_url is None and not clear_base_url:
			try:
				effective_base_url = ai_text_setting(store.load_config(), "ai_base_url")
			except AIConfigValueError as exc:
				_ai_config_invalid(ctx, exc)
				return
		if provider_endpoint(provider, effective_base_url) is None:
			if provider == "custom":
				message = "provider 'custom' 需要同时传 --base-url（自建 OpenAI 兼容端点）"
			else:
				# 用户常把 API key 误填进 --provider：回显前按与服务端错误体同一份
				# 规则遮蔽 sk- / ak- / rk- 片段（Issue #3391）。但无前缀的裸密钥
				# （OpenRouter 旧格式、JWT、Azure key 等）不含这些前缀，mask_secret_like
				# 遮不住，信封层也只认 key=value / Bearer / URL userinfo，会原文回显。
				# 合法 provider 名是固定的短小写枚举：凡不像合法名的值整体按疑似凭据
				# 遮蔽，宁可少回显也不泄漏（Issue #3391 同族）。
				echo = _mask_provider_echo(provider)
				message = (
					f"未知 AI provider: {echo!r}，"
					f"可选: {', '.join(sorted(PROVIDER_BASE_URLS))}"
				)
			handle_error_output(
				ctx, "ai-config",
				code="INVALID_PARAM",
				message=message,
				recovery_action="按 next_actions 选择可用的 provider 参数后重试",
				hints={"next_actions": [
					_hint_command(ctx, "ai config --provider custom --base-url <url> --model <model> --api-key <key>"),
					_hint_command(ctx, "ai config"),
				]},
			)
			ctx.exit(1)
			return

	# 有参数时更新配置
	updates: dict[str, Any] = {}
	if provider is not None:
		updates["ai_provider"] = provider
	if model is not None:
		if not model.strip():
			# 空白模型名会原样发进请求，由服务商返回 400，之后每条 AI 命令都
			# 报可重试的 AI_API_ERROR；写入前拒绝（Issue #1428）。
			handle_error_output(
				ctx, "ai-config",
				code="INVALID_PARAM",
				message="--model 不能为空或只包含空白字符",
				recovery_action="按 next_actions 传入真实模型名后重试",
				hints={"next_actions": [_hint_command(ctx, "ai config --model <model>")]},
			)
			ctx.exit(1)
			return
		updates["ai_model"] = model.strip()
	if base_url is not None and clear_base_url:
		handle_error_output(
			ctx, "ai-config",
			code="INVALID_PARAM",
			message="--base-url 与 --clear-base-url 只能二选一",
			recovery_action="设置新地址用 --base-url，恢复默认端点用 --clear-base-url",
			hints={"next_actions": [_hint_command(ctx, "ai config --clear-base-url")]},
		)
		ctx.exit(1)
		return
	if clear_base_url:
		# 写回默认值 None（与全新配置一致）：provider_endpoint 按登记表解析
		# （Issue #1967）。旧版本这里写空串，服务构造把它当成非法地址（Issue #2253）。
		updates["ai_base_url"] = None
	if base_url is not None:
		try:
			# 空白串 / 缺 scheme / 非 http(s) 地址会让之后每条 AI 命令抛
			# UnsupportedProtocol 并被兜成可重试的网络错误；写入前拒绝（Issue #1431）。
			updates["ai_base_url"] = normalize_base_url(base_url)
		except AIConfigValueError as exc:
			handle_error_output(
				ctx, "ai-config",
				code="INVALID_PARAM",
				message=str(exc),
				recovery_action="按 next_actions 传入 http(s) 绝对地址后重试",
				hints={"next_actions": [_hint_command(ctx, "ai config --base-url https://api.example.com/v1")]},
			)
			ctx.exit(1)
			return
	if temperature is not None:
		# click.FloatRange 只比较大小：NaN / ±Inf / 1e400 会穿过参数校验，
		# 由 json.dump 写成裸 NaN / Infinity，后续严格解析器读不回来（Issue #1623）。
		if not math.isfinite(temperature):
			handle_error_output(
				ctx, "ai-config",
				code="INVALID_PARAM",
				message="--temperature 必须是有限数字",
				recovery_action="传入 0 以上的有限数字后重试",
				hints={"next_actions": [_hint_command(ctx, "ai config --temperature 0.7")]},
			)
			ctx.exit(1)
			return
		updates["ai_temperature"] = temperature
	if max_tokens is not None:
		updates["ai_max_tokens"] = max_tokens
	if timeout_seconds is not None:
		updates["ai_timeout_seconds"] = timeout_seconds
	# 写后回显 _strict_resolved_base_url 会解析 provider 与 base_url；任一项漂移
	# 都会在密钥 / 配置已落盘后报失败，调用方可能据此重试写密钥（Issue #3307、
	# #3376）。按「本次更新后的有效值」在任何写盘前完整预检一次；显式传入的
	# --provider / --base-url 本身就是要修复的值，不按旧值拦截。
	try:
		existing_config = store.load_config()
		# 必须用成员判断取有效值：``dict.get(key, default)`` 会先求值 default，
		# 旧 provider 类型漂移时连修复命令都会被拒（Issue #3376）。
		if "ai_provider" in updates:
			effective_provider = updates["ai_provider"]
		else:
			effective_provider = ai_text_setting(existing_config, "ai_provider")
		if "ai_base_url" in updates:
			effective_base_url = updates["ai_base_url"]
		else:
			effective_base_url = ai_text_setting(existing_config, "ai_base_url")
		effective_base_url = normalize_base_url(effective_base_url) if effective_base_url else None
		provider_endpoint(effective_provider, effective_base_url)
	except AIConfigValueError as exc:
		_ai_config_invalid(ctx, exc)
		return
	# 先写密钥再写配置：反过来的话密钥写失败会留下「配置已改、密钥没变」的半截
	# 更新，调用方按新配置继续用旧密钥（Issue #1967）。
	if api_key is not None:
		store.save_api_key(api_key)
	elif clear_api_key:
		store.clear_api_key()
	if updates:
		try:
			store.save_config(**updates)
		except AIConfigInvalidError as exc:
			# 写入方不能复用只读接口的容错：坏文件时用默认值覆盖会清空其他设置（Issue #1706）。
			handle_error_output(
				ctx,
				"ai-config",
				code="CONFIG_INVALID",
				message=str(exc),
				recoverable=True,
				recovery_action=f"备份并修正或删除 {exc.path} 后重试",
				details={"api_key_updated": api_key is not None or clear_api_key},
			)
			ctx.exit(1)
			return

	updated_fields = list(updates.keys())
	if api_key is not None or clear_api_key:
		updated_fields.append("api_key")
	handle_output(
		ctx, "ai-config",
		{
			"action": "update",
			"updated_fields": updated_fields,
			"api_key_set": store.api_key_is_set(),
			# 写入后立刻回显生效的端点，让「刚配的这个 provider 会把数据发去哪」
			# 在同一屏内可确认，而不是要再跑一次 boss ai config 才看得到。
			"resolved_base_url": _strict_resolved_base_url(ctx, store),
		},
		render=lambda d: render_action_result(d, title="ai config", next_steps=[_hint_command(ctx, "ai config")]),
		hints={"next_actions": [
			_hint_command(ctx, "ai config"),
			_hint_command(ctx, "ai local status"),
			_hint_command(ctx, "ai analyze-jd --job-id <job_id> --resume <name>"),
		]},
	)


@ai_group.command("analyze-jd")
@click.argument("jd_text", required=False, default=None)
@click.option("--job-id", default=None, help="从缓存读取职位描述的 job_id")
@click.option("--resume", "resume_name", required=True, help="对比的本地简历名称")
@click.pass_context
def ai_analyze_jd_cmd(
	ctx: click.Context, jd_text: str | None, job_id: str | None, resume_name: str
) -> None:
	"""分析职位描述并评估简历匹配度

	JD_TEXT 可以是职位描述文本，也可以是 @文件路径 读取文件内容；也可以改用 --job-id 从缓存读取。
	"""
	if jd_text is not None and job_id is not None:
		handle_error_output(
			ctx,
			"ai",
			code="INVALID_PARAM",
			message="JD_TEXT 与 --job-id 只能二选一，不能同时提供",
			recovery_action="只保留 JD_TEXT <职位描述> 或 --job-id <编号> 后重新执行",
		)
		ctx.exit(1)
		return

	svc = _require_ai_service(ctx)
	if svc is None:
		return

	if not jd_text and not job_id:
		search_cmd = _hint_command(ctx, "search <关键词>")
		handle_error_output(
			ctx,
			"ai",
			code="INVALID_PARAM",
			message="需要指定 JD_TEXT 或 --job-id",
			recovery_action=f"补上 JD_TEXT <职位描述> 或 --job-id <编号> 后重试；编号可从 {search_cmd} 的结果中取到",
			hints={"next_actions": [search_cmd]},
		)
		ctx.exit(1)
		return

	if job_id:
		# 缓存内容按原文使用，@file 语法只适用于显式 JD_TEXT。
		with CacheStore(ctx.obj["data_dir"] / "cache" / "boss_agent.db") as cache:
			jd_text = cache.get_job_desc(job_id)
		if not jd_text:
			handle_error_output(
				ctx,
				"ai",
				code="CACHE_MISS",
				message=f"job_id '{job_id}' 的职位描述未缓存",
				recoverable=True,
				recovery_action=_hint_command(ctx, f"detail <security_id> --job-id {shell_argument(job_id)}"),
			)
			ctx.exit(1)
			return
	else:
		resolved = _read_text_argument(ctx, jd_text or "")
		if resolved is None:
			return
		jd_text = resolved
		_ensure_text_not_blank(ctx, "ai", "职位描述", jd_text, 'ai analyze-jd "<职位描述>" --resume <name>')

	resume_text = _load_resume_text(ctx, resume_name)
	if resume_text is None:
		return

	prompt = JD_ANALYSIS_PROMPT.format(jd_text=jd_text, resume_text=resume_text)
	result = _call_ai(ctx, svc, prompt, _AI_RESULT_TYPES["analyze-jd"])
	if result is None:
		return

	handle_output(
		ctx, "ai-analyze-jd", result,
		render=lambda d: render_ai_result(d, title="ai-analyze-jd"),
		hints={"next_actions": [
			_hint_command(ctx, f"ai optimize --jd <jd_text> {positional_hint(resume_name)}"),
			_hint_command(ctx, f"ai suggest --jd <jd_text> {positional_hint(resume_name)}"),
		]},
	)


@ai_group.command("polish")
@click.argument("resume_name")
@click.pass_context
def ai_polish_cmd(ctx: click.Context, resume_name: str) -> None:
	"""通用简历润色优化"""
	svc = _require_ai_service(ctx)
	if svc is None:
		return

	resume_text = _load_resume_text(ctx, resume_name)
	if resume_text is None:
		return

	prompt = RESUME_POLISH_PROMPT.format(resume_text=resume_text)
	result = _call_ai(ctx, svc, prompt, _AI_RESULT_TYPES["polish"])
	if result is None:
		return

	handle_output(
		ctx, "ai-polish", result,
		render=lambda d: render_ai_result(d, title="ai-polish"),
		hints={"next_actions": [_hint_command(ctx, f"resume show {positional_hint(resume_name)}")]},
	)


@ai_group.command("optimize")
@click.argument("resume_name")
@click.option("--jd", "jd_text", required=True, help="目标职位描述文本或 @文件路径")
@click.pass_context
def ai_optimize_cmd(ctx: click.Context, resume_name: str, jd_text: str) -> None:
	"""基于目标职位描述优化简历"""
	svc = _require_ai_service(ctx)
	if svc is None:
		return

	resolved = _read_text_argument(ctx, jd_text)
	if resolved is None:
		return
	jd_text = resolved

	_ensure_text_not_blank(ctx, "ai", "职位描述", jd_text, 'ai optimize <resume> --jd "<职位描述>"')
	resume_text = _load_resume_text(ctx, resume_name)
	if resume_text is None:
		return

	prompt = RESUME_OPTIMIZE_FOR_JD_PROMPT.format(jd_text=jd_text, resume_text=resume_text)
	result = _call_ai(ctx, svc, prompt, _AI_RESULT_TYPES["optimize"])
	if result is None:
		return

	handle_output(
		ctx, "ai-optimize", result,
		render=lambda d: render_ai_result(d, title="ai-optimize"),
		hints={"next_actions": [
			_hint_command(ctx, f"resume show {positional_hint(resume_name)}"),
			_hint_command(ctx, f"resume export --format pdf {positional_hint(resume_name)}"),
		]},
	)


@ai_group.command("suggest")
@click.argument("resume_name")
@click.option("--jd", "jd_text", required=True, help="目标职位描述文本或 @文件路径")
@click.pass_context
def ai_suggest_cmd(ctx: click.Context, resume_name: str, jd_text: str) -> None:
	"""基于目标职位描述给出改进建议（不修改简历）"""
	svc = _require_ai_service(ctx)
	if svc is None:
		return

	resolved = _read_text_argument(ctx, jd_text)
	if resolved is None:
		return
	jd_text = resolved

	_ensure_text_not_blank(ctx, "ai", "职位描述", jd_text, 'ai suggest <resume> "<职位描述>"')
	resume_text = _load_resume_text(ctx, resume_name)
	if resume_text is None:
		return

	prompt = RESUME_SUGGEST_PROMPT.format(jd_text=jd_text, resume_text=resume_text)
	result = _call_ai(ctx, svc, prompt, _AI_RESULT_TYPES["suggest"])
	if result is None:
		return

	handle_output(
		ctx, "ai-suggest", result,
		render=lambda d: render_ai_result(d, title="ai-suggest"),
		hints={"next_actions": [
			_hint_command(ctx, f"ai optimize --jd <jd_text> {positional_hint(resume_name)}"),
			_hint_command(ctx, f"resume show {positional_hint(resume_name)}"),
		]},
	)


@ai_group.command("fit")
@click.option("--resume", "resume_name", required=True, help="本地简历名称")
@click.option("--limit", default=20, type=click.IntRange(min=1), help="最多分析的候选池职位数")
@click.pass_context
def ai_fit_cmd(ctx: click.Context, resume_name: str, limit: int) -> None:
	"""基于本地简历和候选池缓存详情生成逐岗匹配报告。"""
	svc = _require_ai_service(ctx)
	if svc is None:
		return

	resume_text = _load_resume_text(ctx, resume_name)
	if resume_text is None:
		return

	with CacheStore(ctx.obj["data_dir"] / "cache" / "boss_agent.db") as cache:
		shortlist = cache.list_shortlist()[:limit]
		jobs: list[dict[str, Any]] = []
		missing: list[dict[str, Any]] = []
		for item in shortlist:
			job_id = str(item.get("job_id") or "")
			description = cache.get_job_desc(job_id)
			if description:
				jobs.append({
					"job_id": job_id,
					"security_id": item.get("security_id", ""),
					"title": item.get("title", ""),
					"company": item.get("company", ""),
					"city": item.get("city", ""),
					"salary": item.get("salary", ""),
					"description": description,
				})
			else:
				missing.append(_fit_missing_detail_item(ctx, item))

	if not shortlist:
		handle_output(
			ctx,
			"ai-fit",
			{"results": [], "missing": [], "summary": {"analyzed": 0, "missing_details": 0}},
			render=lambda d: render_ai_result(d, title="ai-fit"),
			hints={"next_actions": [_hint_command(ctx, "shortlist add <security_id> <job_id>")]},
		)
		return

	if not jobs:
		handle_output(
			ctx,
			"ai-fit",
			{"results": [], "missing": missing, "summary": {"analyzed": 0, "missing_details": len(missing)}},
			render=lambda d: render_ai_result(d, title="ai-fit"),
			hints={"next_actions": [_hint_command(ctx, "detail <security_id>")],
				"operator_actions": [
					f"候选池职位缺少详情缓存，先逐个 {_hint_command(ctx, 'detail <security_id>')} 后再重试 "
					f"{_hint_command(ctx, f'ai fit --resume {shell_argument(resume_name)}')}"
				]},
		)
		return

	result = _call_ai(ctx, svc, _build_fit_prompt(resume_text, jobs))
	if result is None:
		return

	if not _fill_and_validate_ai_result(ctx, result, {"results": []}):
		return
	result["missing"] = missing
	result["summary"] = {
		"analyzed": len(jobs),
		"missing_details": len(missing),
	}
	handle_output(
		ctx,
		"ai-fit",
		result,
		render=lambda d: render_ai_result(d, title="ai-fit"),
		hints={"next_actions": [_hint_command(ctx, f"ai optimize --jd <jd_text> {positional_hint(resume_name)}")]},
	)


@ai_group.command("reply")
@click.argument("recruiter_message")
@click.option("--context", default="", help="会话上下文（可选，或 @文件路径）")
@click.option("--resume", "resume_name", default=None, help="参考简历名称（可选）")
@click.option("--tone", default="简洁专业", type=click.Choice(["简洁专业", "热情积极", "谨慎确认"]), help="语气偏好")
@click.pass_context
def ai_reply_cmd(ctx: click.Context, recruiter_message: str, context: str, resume_name: str | None, tone: str) -> None:
	"""基于招聘者消息生成回复草稿（2-3 条候选）

	RECRUITER_MESSAGE 为招聘者发来的消息文本，或 @文件路径 读取文件内容。
	"""
	svc = _require_ai_service(ctx)
	if svc is None:
		return

	def _resolve_text(value: str) -> str:
		resolved = _read_text_argument(ctx, value)
		if resolved is None:
			ctx.exit(1)
		return resolved

	recruiter_message = _resolve_text(recruiter_message)
	if not recruiter_message.strip():
		# 空消息会照常发起一次计费请求，结果只是泛化的回复文本（Issue #1975）。
		handle_error_output(
			ctx, "ai-reply",
			code="INVALID_PARAM",
			message="招聘者消息不能为空或只包含空白字符",
			recovery_action="传入要回复的招聘者消息文本或 @文件路径 后重试",
			hints={"next_actions": [_hint_command(ctx, 'ai reply "<招聘者消息>" --resume <name>')]},
		)
		ctx.exit(1)
		return
	context_text = _resolve_text(context) if context else "（无）"

	resume_text = "（未指定）"
	if resume_name is not None:
		# 显式空串交给 _load_resume_text 报「简历名称不能为空」，不能静默当成未指定
		# 后照常发起请求（Issue #1951）。
		loaded = _load_resume_text(ctx, resume_name)
		if loaded is None:
			return
		resume_text = loaded

	prompt = CHAT_REPLY_PROMPT.format(
		recruiter_message=recruiter_message,
		context=context_text,
		resume_text=resume_text,
		tone=tone,
	)
	result = _call_ai(ctx, svc, prompt, _AI_RESULT_TYPES["reply"])
	if result is None:
		return

	handle_output(
		ctx, "ai-reply", result,
		render=lambda d: render_ai_result(d, title="ai-reply"),
		hints={"next_actions": [
			_hint_command(ctx, "chatmsg <uid>"),
		], "operator_actions": [
			"复制草稿到 BOSS 聊天框手动发送",
			f"uid 见 {_hint_command(ctx, 'chat')} 输出",
		]},
	)


@ai_group.command("interview-prep")
@click.argument("jd_text")
@click.option("--resume", "resume_name", default=None, help="参考简历名称（可选，根据简历真实经历定制问题）")
@click.option("--count", default=10, type=click.IntRange(min=1), help="题量，默认 10")
@click.pass_context
def ai_interview_prep_cmd(ctx: click.Context, jd_text: str, resume_name: str | None, count: int) -> None:
	"""基于目标职位生成模拟面试题

	JD_TEXT 是目标职位描述文本，或 @文件路径 读取文件内容。
	"""
	svc = _require_ai_service(ctx)
	if svc is None:
		return

	resolved = _read_text_argument(ctx, jd_text)
	if resolved is None:
		return
	jd_text = resolved

	_ensure_text_not_blank(ctx, "ai", "职位描述", jd_text, 'ai interview-prep "<职位描述>"')
	resume_text = "（未指定）"
	if resume_name is not None:
		# 显式空串交给 _load_resume_text 报「简历名称不能为空」，不能静默当成未指定
		# 后照常发起请求（Issue #1951）。
		loaded = _load_resume_text(ctx, resume_name)
		if loaded is None:
			return
		resume_text = loaded

	prompt = INTERVIEW_PREP_PROMPT.format(
		jd_text=jd_text,
		resume_text=resume_text,
		count=count,
	)
	result = _call_ai(ctx, svc, prompt, _AI_RESULT_TYPES["interview-prep"])
	if result is None:
		return

	handle_output(
		ctx, "ai-interview-prep", result,
		render=lambda d: render_ai_result(d, title="ai-interview-prep"),
		hints={"next_actions": [
			_hint_command(ctx, "ai chat-coach <chat_text>"),
		], "operator_actions": [
			"对照 questions 逐题准备答案",
		]},
	)


@ai_group.command("chat-coach")
@click.argument("chat_text")
@click.option("--resume", "resume_name", default=None, help="参考简历名称（可选）")
@click.option("--style", default="简洁专业", help="沟通风格偏好（如 简洁专业/积极主动/谨慎稳重）")
@click.pass_context
def ai_chat_coach_cmd(ctx: click.Context, chat_text: str, resume_name: str | None, style: str) -> None:
	"""基于聊天记录给出沟通技巧诊断与下一步建议

	CHAT_TEXT 是聊天记录文本，或 @文件路径 读取文件内容。
	"""
	svc = _require_ai_service(ctx)
	if svc is None:
		return

	resolved = _read_text_argument(ctx, chat_text)
	if resolved is None:
		return
	chat_text = resolved
	_ensure_text_not_blank(ctx, "ai", "聊天记录", chat_text, 'ai chat-coach "<聊天记录>"')
	_ensure_text_not_blank(ctx, "ai", "沟通风格", style, "ai chat-coach <chat_text> --style 简洁专业")

	resume_text = "（未指定）"
	if resume_name is not None:
		# 显式空串交给 _load_resume_text 报「简历名称不能为空」，不能静默当成未指定
		# 后照常发起请求（Issue #1951）。
		loaded = _load_resume_text(ctx, resume_name)
		if loaded is None:
			return
		resume_text = loaded

	prompt = CHAT_COACH_PROMPT.format(
		chat_text=chat_text,
		resume_text=resume_text,
		style=style,
	)
	result = _call_ai(ctx, svc, prompt, _AI_RESULT_TYPES["chat-coach"])
	if result is None:
		return

	handle_output(
		ctx, "ai-chat-coach", result,
		render=lambda d: render_ai_result(d, title="ai-chat-coach"),
		hints={"operator_actions": [
			"按 next_action_recommendation 的建议行动",
			"message_templates 可直接复制发送",
		]},
	)


@ai_group.command("suggest-keywords")
@click.option("--limit", default=20, type=click.IntRange(min=1), help="候选池职位数上限")
@click.pass_context
def ai_suggest_keywords_cmd(ctx: click.Context, limit: int) -> None:
	"""基于候选池分析推荐搜索关键词组合"""
	svc = _require_ai_service(ctx)
	if svc is None:
		return

	with CacheStore(ctx.obj["data_dir"] / "cache" / "boss_agent.db") as cache:
		shortlist = cache.list_shortlist()[:limit]

	if not shortlist:
		handle_output(
			ctx,
			"ai-suggest-keywords",
			{"keyword_groups": [], "patterns": [], "search_suggestions": []},
			render=lambda d: render_ai_result(d, title="ai-suggest-keywords"),
			hints={"next_actions": [_hint_command(ctx, "shortlist add <security_id> <job_id>")]},
		)
		return

	shortlist_data = json.dumps([
		{
			"title": item.get("title", ""),
			"company": item.get("company", ""),
			"city": item.get("city", ""),
			"salary": item.get("salary", ""),
			"tags": item.get("tags", ""),
		}
		for item in shortlist
	], ensure_ascii=False)

	prompt = SUGGEST_KEYWORDS_PROMPT.format(shortlist_data=shortlist_data)
	result = _call_ai(ctx, svc, prompt)
	if result is None:
		return

	if not _fill_and_validate_ai_result(ctx, result, {
		"keyword_groups": [], "patterns": [], "search_suggestions": [],
	}):
		return
	handle_output(
		ctx,
		"ai-suggest-keywords",
		result,
		render=lambda d: render_ai_result(d, title="ai-suggest-keywords"),
		hints={"next_actions": [
			_hint_command(ctx, "search <推荐关键词>"),
			_hint_command(ctx, "preset add <name> <关键词>"),
		]},
	)


@ai_group.command("resume-optimize")
@click.argument("resume_name")
@click.option("--jd", "jd_text", default=None, help="目标职位描述文本或 @文件路径")
@click.option("--job-id", default=None, help="从缓存读取职位描述的 job_id")
@click.pass_context
def ai_resume_optimize_cmd(ctx: click.Context, resume_name: str, jd_text: str | None, job_id: str | None) -> None:
	"""基于目标岗位优化简历措辞（仅建议，不修改简历）"""
	if jd_text is not None and job_id is not None:
		# 两者同时给时旧实现静默用缓存 JD 覆盖显式 JD（Issue #1529）。
		handle_error_output(
			ctx,
			"ai",
			code="INVALID_PARAM",
			message="--jd 与 --job-id 只能二选一，不能同时提供",
			recovery_action="只保留 --jd <职位描述> 或 --job-id <编号> 后重新执行",
		)
		ctx.exit(1)
		return

	svc = _require_ai_service(ctx)
	if svc is None:
		return

	if not jd_text and not job_id:
		search_cmd = _hint_command(ctx, "search <关键词>")
		handle_error_output(
			ctx,
			"ai",
			code="INVALID_PARAM",
			message="需要指定 --jd 或 --job-id",
			recovery_action=f"补上 --jd <职位描述> 或 --job-id <编号> 后重试；编号可从 {search_cmd} 的结果中取到",
			hints={"next_actions": [search_cmd]},
		)
		ctx.exit(1)
		return

	# 从缓存加载 JD；缓存内容按原文使用，@file 语法只适用于显式 --jd（Issue #1637）。
	if job_id:
		with CacheStore(ctx.obj["data_dir"] / "cache" / "boss_agent.db") as cache:
			jd_text = cache.get_job_desc(job_id)
		if not jd_text:
			handle_error_output(
				ctx, "ai",
				code="CACHE_MISS",
				message=f"job_id '{job_id}' 的职位描述未缓存",
				recoverable=True,
				recovery_action=_hint_command(ctx, f"detail <security_id> --job-id {shell_argument(job_id)}"),
			)
			ctx.exit(1)
			return
	else:
		resolved = _read_text_argument(ctx, jd_text or "")
		if resolved is None:
			return
		jd_text = resolved
		_ensure_text_not_blank(ctx, "ai", "职位描述", jd_text, 'ai resume-optimize <resume> --jd <职位描述>')

	resume_text = _load_resume_text(ctx, resume_name)
	if resume_text is None:
		return

	prompt = RESUME_OPTIMIZE_SIMPLE_PROMPT.format(jd_text=jd_text, resume_text=resume_text)
	result = _call_ai(ctx, svc, prompt, _AI_RESULT_TYPES["resume-optimize"])
	if result is None:
		return

	handle_output(
		ctx, "ai-resume-optimize", result,
		render=lambda d: render_ai_result(d, title="ai-resume-optimize"),
		hints={"next_actions": [
			_hint_command(ctx, f"resume edit {positional_hint(resume_name)}"),
			_hint_command(ctx, f"ai optimize --jd <jd_text> {positional_hint(resume_name)}"),
		]},
	)


@ai_group.command("cover-letter")
@click.argument("resume_name")
@click.option("--jd", "jd_text", default=None, help="目标职位描述文本或 @文件路径")
@click.option("--job-id", default=None, help="从缓存读取职位描述的 job_id")
@click.option(
	"--tone", default="简洁专业", type=click.Choice(["简洁专业", "热情积极", "谨慎稳重"]), help="求职信语气"
)
@click.option("--lang", default="zh", type=click.Choice(["zh", "en"]), help="输出语言（zh 中文 / en 英文）")
@click.option(
	"--review-rounds",
	type=click.IntRange(0, 3),
	default=0,
	show_default=True,
	help="评审-修订轮数：0=单次生成（默认），1-3=最多评审轮数，硬上限 3",
)
@click.pass_context
def ai_cover_letter_cmd(
	ctx: click.Context,
	resume_name: str,
	jd_text: str | None,
	job_id: str | None,
	tone: str,
	lang: str,
	review_rounds: int,
) -> None:
	"""基于本地简历与目标岗位起草求职信/自我介绍（仅草稿，不发送）"""
	if jd_text is not None and job_id is not None:
		# 两者同时给时旧实现静默用缓存 JD 覆盖显式 JD（Issue #1529）。
		handle_error_output(
			ctx,
			"ai",
			code="INVALID_PARAM",
			message="--jd 与 --job-id 只能二选一，不能同时提供",
			recovery_action="只保留 --jd <职位描述> 或 --job-id <编号> 后重新执行",
		)
		ctx.exit(1)
		return

	svc = _require_ai_service(ctx)
	if svc is None:
		return

	if not jd_text and not job_id:
		search_cmd = _hint_command(ctx, "search <关键词>")
		handle_error_output(
			ctx,
			"ai",
			code="INVALID_PARAM",
			message="需要指定 --jd 或 --job-id",
			recovery_action=f"补上 --jd <职位描述> 或 --job-id <编号> 后重试；编号可从 {search_cmd} 的结果中取到",
			hints={"next_actions": [search_cmd]},
		)
		ctx.exit(1)
		return

	# 从缓存加载 JD（键为 encryptJobId）；缓存内容不展开 @file（Issue #1637）。
	if job_id:
		with CacheStore(ctx.obj["data_dir"] / "cache" / "boss_agent.db") as cache:
			jd_text = cache.get_job_desc(job_id)
		if not jd_text:
			handle_error_output(
				ctx, "ai",
				code="CACHE_MISS",
				message=f"job_id '{job_id}' 的职位描述未缓存",
				recoverable=True,
				recovery_action=_hint_command(ctx, f"detail <security_id> --job-id {shell_argument(job_id)}"),
			)
			ctx.exit(1)
			return
	else:
		resolved = _read_text_argument(ctx, jd_text or "")
		if resolved is None:
			return
		jd_text = resolved
		_ensure_text_not_blank(ctx, "ai", "职位描述", jd_text, 'ai cover-letter <resume> --jd <职位描述>')

	resume_text = _load_resume_text(ctx, resume_name)
	if resume_text is None:
		return

	lang_label = "英文（English）" if lang == "en" else "中文"
	prompt = COVER_LETTER_PROMPT.format(jd_text=jd_text, resume_text=resume_text, tone=tone, lang=lang_label)
	result = _call_ai(ctx, svc, prompt)
	if result is None:
		return

	defaults = {"greeting_opener": "", "cover_letter": "", "highlights": []}
	if not _fill_and_validate_ai_result(ctx, result, defaults):
		return

	if review_rounds > 0:
		review_history: list[dict[str, Any]] = []
		last_rating: int | None = None
		for round_no in range(1, review_rounds + 1):
			review_prompt = COVER_LETTER_REVIEW_PROMPT.format(
				jd_text=jd_text,
				resume_text=resume_text,
				tone=tone,
				lang=lang_label,
				draft=json.dumps(result, ensure_ascii=False),
			)
			review = _call_cover_letter_review(ctx, svc, review_prompt)
			if review is None:
				return
			rating = review["rating"]
			needs_improvement = review["needs_improvement"]
			feedback = review["feedback"]
			focus_areas = list(review["focus_areas"])
			review_history.append({
				"round": round_no,
				"rating": rating,
				"needs_improvement": needs_improvement,
				"feedback": feedback,
				"focus_areas": focus_areas,
			})
			last_rating = rating
			if not needs_improvement or round_no >= review_rounds:
				break
			revise_prompt = COVER_LETTER_REVISE_PROMPT.format(
				jd_text=jd_text,
				resume_text=resume_text,
				tone=tone,
				lang=lang_label,
				draft=json.dumps(result, ensure_ascii=False),
				rating=rating,
				feedback=feedback,
				focus_areas=json.dumps(focus_areas, ensure_ascii=False),
			)
			revised = _call_ai(ctx, svc, revise_prompt)
			if revised is None:
				return
			if not _fill_and_validate_ai_result(ctx, revised, defaults):
				return
			result = revised
		result["review_rounds_used"] = len(review_history)
		result["review_rating"] = last_rating
		result["review_history"] = review_history
	handle_output(
		ctx, "ai-cover-letter", result,
		render=lambda d: render_ai_result(d, title="ai-cover-letter"),
		hints={
			"note": "仅为 AI 生成的草稿，请自行核对真实性后再使用；本命令不发送任何消息",
			"next_actions": [
				_hint_command(ctx, f"ai interview-prep <jd_text> --resume {shell_argument(resume_name)}"),
			],
		},
	)
