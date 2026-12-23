"""Autonomous recruiter decision policy."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from boss_agent_cli.automation.config import AutomationConfig
from boss_agent_cli.automation.models import (
	CandidateKey,
	CandidateSnapshot,
	Conversation,
	Decision,
	MatchScore,
	PlatformAction,
)
from boss_agent_cli.automation.scoring import score_candidate


@dataclass(frozen=True, slots=True)
class ConversationStatus:
	has_questionnaire: bool
	has_follow_up: bool
	has_exchange: bool
	candidate_after_questionnaire: bool
	candidate_after_follow_up: bool
	interview_time: str


def decide_action(
	conversation: Conversation,
	config: AutomationConfig,
	prior: dict[str, Any],
) -> Decision:
	"""Choose the next action for a candidate conversation."""
	candidate = conversation.candidate or snapshot_from_conversation(conversation)
	candidate_key = candidate.key
	escalation = _escalation_reason(conversation)
	if escalation:
		return Decision(
			action=PlatformAction.QUEUE_REVIEW,
			confidence=0.25,
			reason=escalation,
			candidate_key=candidate_key,
			requires_human=True,
			risk_flags=("candidate-escalation",),
		)

	matching = score_candidate(candidate)
	status = _conversation_status(conversation, prior, config)
	if status.has_exchange and status.interview_time:
		return Decision(
			action=PlatformAction.CREATE_INTERVIEW_LEAD,
			confidence=min(0.86, matching.score / 100),
			reason=f"candidate provided interview time; candidate score {matching.score}",
			candidate_key=candidate_key,
			interview_time=status.interview_time,
			matching=matching,
			risk_flags=matching.risk_flags,
		)
	if status.has_exchange:
		return _skip(candidate_key, "contact already exchanged", matching)
	if status.has_follow_up:
		if status.candidate_after_follow_up:
			return _scored_decision(
				config,
				PlatformAction.EXCHANGE_CONTACT,
				"",
				"candidate replied after follow-up",
				candidate_key,
				matching,
			)
		return _skip(candidate_key, "waiting for candidate reply after follow-up", matching)
	if status.has_questionnaire:
		if status.candidate_after_questionnaire:
			return _scored_decision(
				config,
				PlatformAction.SEND_FOLLOW_UP,
				config.follow_up_message,
				"candidate replied after questionnaire",
				candidate_key,
				matching,
			)
		return _skip(candidate_key, "waiting for candidate reply after questionnaire", matching)
	if not conversation.incoming_messages:
		return _skip(candidate_key, "no incoming candidate message", matching)
	return _scored_decision(
		config,
		PlatformAction.SEND_QUESTIONNAIRE,
		config.questionnaire_message,
		"new candidate needs questionnaire",
		candidate_key,
		matching,
	)


def snapshot_from_conversation(conversation: Conversation) -> CandidateSnapshot:
	# 只看候选人一侧：我方 follow_up / 问卷 / 自定义话术里的关键词、意图与风险
	# 措辞不能变成候选人的简历证据。此前 outgoing 消息会被拼进来，「沟通」等
	# 话术词可把分数抬过自动执行阈值，「隐私」还会变成候选人的风险标记
	# （Issue #3193）。没有方向信息时才按 `_candidate_texts` 的既有兜底退回
	# 全部消息。
	text = "\n".join((
		conversation.title,
		conversation.item_title,
		*_candidate_texts(conversation),
	))
	return CandidateSnapshot(
		key=CandidateKey(
			conversation.title or str(conversation.fingerprint) or "unknown-candidate"
		),
		name=conversation.title or str(conversation.fingerprint) or "unknown-candidate",
		title=conversation.item_title,
		resume_text=text,
		city=_extract_first(
			text,
			("上海", "北京", "广州", "深圳", "杭州", "成都", "武汉"),
		),
		experience_years=_extract_years(text),
		education=_extract_first(
			text,
			("博士", "硕士", "本科", "大专", "中专", "高中", "初中"),
		),
		last_active_at=(
			"active"
			if any(token in text for token in ("刚刚", "今天", "今日", "在线"))
			else ""
		),
		intent_signals=tuple(
			token
			for token in ("想看机会", "有兴趣", "可面试", "近期到岗", "观望", "暂不考虑")
			if token in text
		),
		risk_flags=tuple(
			token for token in ("投诉", "举报", "骚扰", "隐私") if token in text
		),
		do_not_contact=any(
			token in text for token in ("不要再联系", "别联系", "拉黑", "骚扰")
		),
	)


def _scored_decision(
	config: AutomationConfig,
	action: PlatformAction,
	message: str,
	reason: str,
	candidate_key: CandidateKey,
	matching: MatchScore,
) -> Decision:
	confidence = min(0.9, matching.score / 100)
	return Decision(
		action=action,
		confidence=confidence,
		reason=f"{reason}; candidate score {matching.score}",
		candidate_key=candidate_key,
		message=message,
		# requires_human 的置信度门跟随操作者配置的 auto_execute_threshold，
		# 不再硬编码默认值 0.82：否则操作者显式调低阈值（config 明确允许，
		# 只做 [0,1] 与 human_review_threshold<=auto_execute_threshold 校验）
		# 对问卷 / 跟进 / 交换联系方式这三个动作静默失效，而同 confidence 下
		# 由 decide_action 直接构造的 CREATE_INTERVIEW_LEAD 却照常自动执行——
		# 同一 confidence、不同动作、不同结果的配置契约不一致（Issue #3600）。
		# 保留 #3557 的纵深防御语义：requires_human 仍是决策层「必须人工」的硬
		# 信号，_common_gate 依旧优先于 risk_flags / 置信度拦截它；这里只是把它的
		# 阈值来源从硬编码常量改成配置，让「必须人工」与操作者的自动执行意图对齐。
		requires_human=confidence < config.auto_execute_threshold,
		matching=matching,
		risk_flags=matching.risk_flags,
	)


def _skip(candidate_key: CandidateKey, reason: str, matching: MatchScore) -> Decision:
	return Decision(
		action=PlatformAction.SKIP,
		confidence=0.9,
		reason=reason,
		candidate_key=candidate_key,
		matching=matching,
	)


def _conversation_status(
	conversation: Conversation,
	prior: dict[str, Any],
	config: AutomationConfig,
) -> ConversationStatus:
	texts = [message[1] for message in conversation.ordered_messages] or [
		*conversation.outgoing_messages,
		*conversation.incoming_messages,
	]
	questionnaire_index = _last_index(texts, config.questionnaire_message)
	follow_up_index = _last_index(texts, config.follow_up_message)
	return ConversationStatus(
		has_questionnaire=questionnaire_index >= 0
		or prior_sent(prior, "questionnaire_sent_at"),
		has_follow_up=follow_up_index >= 0
		or prior_sent(prior, "follow_up_sent_at"),
		# 只看候选人说的话：我方话术里出现「交换微信」不是候选人已交换
		# （与 _escalation_reason 的 #1945 同口径，Issue #2227）；裸「交换微信」
		# 还会命中否定 / 疑问句，已完成语义只由明确措辞认定（Issue #2367）。
		has_exchange=prior_sent(prior, "exchange_contact_at")
		or any(_exchange_completed(text) for text in _candidate_texts(conversation)),
		candidate_after_questionnaire=_replied_after(
			conversation, questionnaire_index, prior, "questionnaire_sent_at"
		),
		candidate_after_follow_up=_replied_after(
			conversation, follow_up_index, prior, "follow_up_sent_at"
		),
		interview_time=_latest_interview_time(conversation),
	)


def prior_sent(prior: dict[str, Any], key: str) -> bool:
	"""prior 时间戳只认本模块写出的 ISO 时间字符串。

	state.json 是本地可编辑状态，字段值类型可能漂移：``"false"`` 是真值、
	``0`` 是假值，直接 ``bool()`` 会让「是否已发送问卷 / 已交换」的判定反转，
	从未发出的动作被跳过，或已发出的动作被重复执行（Issue #2365）。写入侧
	固定为 ``now_iso()``（``datetime.isoformat``），解析不了的字符串一律按缺失
	处理，与 ``_replied_after`` 的转型口径一致。队列路径必须与本模块共用同一
	判定，否则同一份漂移值会被两边解释成相反的事实（Issue #2450）。
	"""
	value = prior.get(key)
	if not isinstance(value, str):
		return False
	try:
		datetime.fromisoformat(value.strip())
	except ValueError:
		return False
	return True


#: 候选人明确表示已完成联系方式交换的措辞。裸「交换微信」不能作数：
#: 「还没交换微信呢」「可以交换微信吗」同样包含该词（Issue #2367）。
_EXCHANGE_DONE_TOKENS = ("已交换", "已经交换", "微信已加", "加了微信", "加过微信", "微信加上了")


def _exchange_completed(text: str) -> bool:
	return any(token in text for token in _EXCHANGE_DONE_TOKENS)


def _latest_interview_time(conversation: Conversation) -> str:
	"""按最近消息优先提取面试时间；候选人改期后取到的是新时间（Issue #2228）。

	旧实现把 incoming 拼成一段再 ``search``，返回最旧的一处匹配；改期消息
	与历史时间都会被误当成当前约定。单条消息内部同样按「最新陈述优先」：
	「明天下午3点不行，改到周五下午4点」应取周五（Issue #2364）。
	"""
	if conversation.ordered_messages:
		texts = [
			text for direction, text in reversed(conversation.ordered_messages) if direction == "incoming"
		]
	else:
		texts = list(reversed(conversation.incoming_messages))
	for text in texts:
		interview_time = _extract_interview_time(text)
		if interview_time:
			return interview_time
		if _cancels_interview(text):
			# 最新消息明确否定 / 取消且没有给出新时刻：继续向更旧消息回退会取出
			# 已作废的历史时间，操作者会按被取消的时刻赴约（Issue #3194）。
			return ""
	return ""


def _last_index(items: list[str], marker: str) -> int:
	if not marker:
		return -1
	for index in range(len(items) - 1, -1, -1):
		if marker in items[index]:
			return index
	return -1


def _has_incoming_after(conversation: Conversation, marker_index: int) -> bool:
	if marker_index < 0:
		return False
	return any(
		index > marker_index and direction == "incoming" and text.strip()
		for index, (direction, text) in enumerate(conversation.ordered_messages)
	)


def _replied_after(
	conversation: Conversation,
	marker_index: int,
	prior: dict[str, Any],
	key: str,
) -> bool:
	"""候选人是否在我方话术之后回复过。

	有方向的转录里能定位到话术时以转录为准：prior 时间戳在发送成功后必然写入，
	而 ``incoming_messages`` 至少含触发问卷的旧消息，用它兜底会让下一轮无条件
	判成「已回复」并自动发出追问 / 交换联系方式（Issue #1944）。

	定位不到话术但转录有方向信息时同样以转录为准（Issue #2133）：本地 AI 会
	改写问卷 / 追问的实际文本（#1511），操作者也可能中途修改模板，此时 prior
	必然为真、``incoming_messages`` 又含触发旧消息，退回 prior 兜底等于无条件
	「已回复」。看我方最后一条 outgoing 消息之后候选人是否回复。

	没有任何我方消息锚点时（转录只截取了候选人一侧，或方向解析漂移）不再用
	prior 兜底断言「已回复」：``incoming_messages`` 至少含触发问卷的旧消息，
	按它自动发送追问 / 交换联系方式会让一条历史消息变成真实写动作的依据
	（Issue #2229）。保守按未回复处理，等待方向信息恢复或人工核对。
	"""
	if marker_index >= 0 and conversation.ordered_messages:
		return _has_incoming_after(conversation, marker_index)
	if conversation.ordered_messages:
		last_outgoing = -1
		for index, (direction, _) in enumerate(conversation.ordered_messages):
			if direction == "outgoing":
				last_outgoing = index
		if last_outgoing >= 0:
			return _has_incoming_after(conversation, last_outgoing)
	return (
		prior_sent(prior, key)
		and bool(conversation.incoming_messages)
		and bool(conversation.outgoing_messages)
	)


def _candidate_texts(conversation: Conversation) -> tuple[str, ...]:
	"""候选人一侧的文本；完全没有方向信息时才退回全部消息。"""
	incoming = (
		*conversation.incoming_messages,
		*(text for direction, text in conversation.ordered_messages if direction == "incoming"),
	)
	if incoming or conversation.outgoing_messages or conversation.ordered_messages:
		return incoming
	return tuple(conversation.all_messages)


def _escalation_reason(conversation: Conversation) -> str:
	# 只看候选人说的话：我方话术里出现「隐私 / 收费」等词不是候选人升级（Issue #1945）。
	text = "\n".join(_candidate_texts(conversation))
	for token in ("不要再联系", "投诉", "举报", "骚扰", "隐私", "收费", "押金"):
		if token in text:
			return f"candidate escalation detected: {token}"
	return ""


def _extract_first(text: str, options: tuple[str, ...]) -> str:
	return next((item for item in options if item in text), "")


def _extract_years(text: str) -> float | None:
	match = re.search(r"(\d+(?:\.\d+)?)\s*年", text)
	return float(match.group(1)) if match else None


_INTERVIEW_DAY = r"(?:今天|明天|后天|周[一二三四五六日]|星期[一二三四五六日天])"
_INTERVIEW_PERIOD = r"(?:上午|下午|晚上|中午)?"
# H:MM / H：MM / H点MM / H点M / H点半 / H点一刻 / H点三刻
# 「点分」同样要求完整数字边界：3点100 不能截成 3:10（Issue #3261）。
_INTERVIEW_MINUTES = (
	r"(?:(?P<colon>[：:])(?P<colon_minutes>\d{2})(?!\d)"
	r"|点(?:(?P<ban>半)|(?P<quarter>[一三])刻|(?P<point_minutes>\d{1,2})(?!\d)分?|(?=$|\D)))"
)
_INTERVIEW_TIME = re.compile(
	r"(?P<prefix>" + _INTERVIEW_DAY + r"\s*" + _INTERVIEW_PERIOD + r"\s*\d{1,2})" + _INTERVIEW_MINUTES
)

#: 紧邻时间之后出现即视为该时刻被否定 / 撤销；同一位置后续若给出新时刻，
#: 由「最后一个有效匹配」规则覆盖。推迟 / 改期但没给新时刻时宁可等待补充，
#: 不能把作废时刻写进面试线索（Issue #3194）。
_INTERVIEW_CANCEL_TOKENS = (
	"不行",
	"不太行",
	"没空",
	"不方便",
	"不太方便",
	"去不了",
	"来不了",
	"取消",
	"算了",
	"改到",
	"改成",
	"改期",
	"推迟",
	"换个时间",
	"不去了",
)


def _cancels_interview(text: str) -> bool:
	return any(token in text for token in _INTERVIEW_CANCEL_TOKENS)


def _extract_interview_time(text: str) -> str:
	"""Extract one spoken-time expression as ``<day><period> H:MM``.

	候选人说的是口语时间，可能是「3点30」「3点半」「3:30」「3点一刻」。旧实现
	把「点」一律替换成 `:00`，于是「3点30」变成 `3:0030`、「3点半」静默截成
	`3:00`——操作者会按 15:00 赴约而候选人说的是 15:30（Issue #891）。这里显式
	解析每种分钟形态；识别不出时返回空串，调用方据此不生成面试线索。

	同一条消息里出现多个时间时取最后一个有效匹配：「明天下午3点不行，改到
	周五下午4点」是改期，写最旧的时刻会让操作者按作废时间赴约（Issue #2364）。
	越界时刻（25点 / 99 分）跳过而不是让整条消息失效。
	"""
	interview_time = ""
	matches = list(_INTERVIEW_TIME.finditer(text))
	for index, match in enumerate(matches):
		hour = match.group("prefix")
		hour_digits = re.search(r"\d{1,2}$", hour)
		if hour_digits is None or int(hour_digits.group()) > 23:
			# 「25点」不是时间；写进面试线索会让操作者按一个不存在的时刻赴约（Issue #1946）。
			continue
		if match.group("colon"):
			minutes = match.group("colon_minutes")
		elif match.group("ban"):
			minutes = "30"
		elif match.group("quarter"):
			minutes = "15" if match.group("quarter") == "一" else "45"
		elif match.group("point_minutes"):
			minutes = match.group("point_minutes").zfill(2)
		else:
			minutes = "00"
		if int(minutes) > 59:
			continue
		# 时间之后、下一个时间之前的文字若是否定 / 撤销措辞，这一处不算有效约定：
		# 「明天下午3点不行」不能产出 15:00（Issue #3194）。
		trailing_end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
		if _cancels_interview(text[match.end():trailing_end]):
			continue
		# 保留日期/时段原样（旧格式如「周二 14:00」继续带内部空格），仅去首尾空白。
		interview_time = f"{hour.strip()}:{minutes}"
	return interview_time
