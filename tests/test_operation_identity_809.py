"""信封 2.0 身份的解析、作用域、helper 和独立冻结集合守卫。"""
from __future__ import annotations

import asyncio
import hashlib
import json
from dataclasses import FrozenInstanceError
from importlib.metadata import version
from unittest.mock import Mock

import click
import pytest
from click.testing import CliRunner
from mcp.types import CallToolRequestParams

from boss_agent_cli import mcp_server, output
from boss_agent_cli.cli_operation import BossOperationContext, identity_for_name, resolve_argv
from boss_agent_cli.main import cli
from boss_agent_cli.mcp_args import _build_args, invocation_plan
from boss_agent_cli.mcp_tools import TOOLS
from boss_agent_cli.services.operation_identity import (
	BOSS_IDENTITY, ENVELOPE_KEYS, WireIdentity, current_identity, operation_scope,
)

# 独立预期来自主线 7ce45137 源码/已审核 argv 库存，不调用被测 resolver 生成。
# 以下常量由冻结证据写入，生产不含操作/工具镜像表。
# 2026-12-24 复核更新：唯一漂移为 ai config 新增 --timeout-seconds 选项（Issue #3608，
# PR #3641），新旧两版逐行 diff 确认无 callback / parser / default / 类型漂移。
# 2026-12-31 复核更新：batch-greet 新增 --message / --exclude-keyword / --skip-direct-post
# 三个选项，仅新增参数定义（string/string/bool 选项，无 callback / parser / 默认值漂移）。
# 后续复核：ai analyze-jd 的 jd_text 改为可选位置参数并新增 --job-id，无 callback / parser 漂移。
# 后续复核：detail 新增 --share-text 布尔旗标（默认 false），仅新增选项定义，无 callback / parser 漂移。
# 2026-12-31 复核更新：search 新增 --exclude-company 选项（string，无 callback / parser / 默认值漂移）；boss_search 新增 exclude_company 属性。
# 2026-12-31 复核更新：ai cover-letter 新增 --review-rounds（integer，范围 0-3，默认 0），仅新增一个选项定义。
# 2026-12-31 复核更新：crawl configure 新增 --saturation-pages（integer，默认 None，最小值 1），仅新增一个选项定义。
_FROZEN_METADATA_SHA256 = '35cdcf825183ea039640b2a218b7df9494c8c91d4c56dfd3a056d47d76543112'
# 2026-12-28 高危工具 usage 元数据从 8 个扩至 14 个；仅新增选择指引文案，
# 工具集合、参数 schema 与七键信封均未变化。
# 后续复核：boss_ai_analyze_jd 的 jd_text 改为可选并新增 job_id（与 jd_text 二选一），工具总数不变。
# 本地每日打招呼上限：boss_greet / boss_batch_greet 描述新增 daily_greet_limit 说明，参数 schema 不变。
# 后续复核：boss_detail 新增 share_text 布尔属性（默认 false），工具总数与工具集合不变。
# 2026-12-31 复核更新：boss_search 新增 exclude_company 参数定义，仅新增属性定义。
# 2026-12-31 复核更新：boss_ai_cover_letter 新增 review_rounds 属性并更新描述，工具集合未变化。
_FROZEN_TOOLS_SHA256 = 'f3ec3377313c19e6c3539feea1cfd7d65adfb1ce9d5b578ff550b564fb4fdffa'
_FROZEN_OPERATIONS = ('agent.control', 'agent.crawl', 'agent.history', 'agent.pending.list', 'agent.review.approve', 'agent.review.list', 'agent.review.reject', 'agent.run', 'agent.stats', 'agent.stop', 'agent.train', 'ai.analyze-jd', 'ai.chat-coach', 'ai.config', 'ai.cover-letter', 'ai.fit', 'ai.interview-prep', 'ai.local.configure', 'ai.local.import', 'ai.local.pull', 'ai.local.smoke', 'ai.local.status', 'ai.optimize', 'ai.polish', 'ai.reply', 'ai.resume-optimize', 'ai.suggest', 'ai.suggest-keywords', 'apply', 'batch-greet', 'chat', 'chat-summary', 'chatmsg', 'cities', 'clean', 'config.get', 'config.list', 'config.reset', 'config.set', 'crawl.configure', 'crawl.results', 'crawl.resume', 'crawl.run', 'crawl.shortlist', 'crawl.start', 'crawl.status', 'crawl.stop', 'detail', 'digest', 'doctor', 'exchange', 'export', 'favorites.list', 'favorites.sync', 'follow-up', 'greet', 'history', 'hr.accept-resume', 'hr.applications', 'hr.candidates', 'hr.chat', 'hr.chatmsg', 'hr.collect', 'hr.download-resume', 'hr.greet', 'hr.jobs.detail', 'hr.jobs.list', 'hr.jobs.offline', 'hr.jobs.online', 'hr.last-messages', 'hr.location', 'hr.recommendations', 'hr.reply', 'hr.request-resume', 'hr.resume.exchange', 'hr.resume.show', 'hr.whoami', 'interviews', 'login', 'logout', 'mark', 'me', 'pipeline', 'platforms', 'preset.add', 'preset.list', 'preset.remove', 'recommend', 'resume.applications', 'resume.clone', 'resume.delete', 'resume.diff', 'resume.edit', 'resume.export', 'resume.import', 'resume.init', 'resume.link', 'resume.list', 'resume.show', 'schema', 'search', 'shortlist.add', 'shortlist.annotate', 'shortlist.compare', 'shortlist.list', 'shortlist.remove', 'show', 'stats', 'status', 'watch.add', 'watch.list', 'watch.remove', 'watch.run', 'wizard.resume', 'wizard.run', 'wizard.status', 'wizard.stop')
# 历史冻结行中的 boss_clean `pending_claims + days` 是旧基线；4.2.22 起
# 定向清理与显式 --days 互斥，该行保留用于校验底层 argv/身份映射，合法 MCP
# 输入由 tests/test_mcp_server.py 的边界测试覆盖。
_FROZEN_MCP_ROWS = json.loads(r'''
[{"tool":"boss_agent_history","action":null,"arguments":{"limit":3,"status":"completed"},"argv":["agent","history","--limit","3","--status","completed"],"operation":"agent.history"},{"tool":"boss_wizard","action":"run","arguments":{"action":"run","role":"candidate","platform":"sample","goal":"sample","inputs":{},"requested_steps":["sample"],"timeout":1.0,"max_retries":1},"argv":["wizard","--input-json","{\"role\":\"candidate\",\"platform\":\"sample\",\"goal\":\"sample\",\"inputs\":{},\"requested_steps\":[\"sample\"]}","--timeout","1.0","--max-retries","1"],"operation":"wizard.run"},{"tool":"boss_wizard","action":"resume","arguments":{"action":"resume","run_id":"sample","timeout":1.0,"max_retries":1},"argv":["wizard","--resume","sample","--timeout","1.0","--max-retries","1"],"operation":"wizard.resume"},{"tool":"boss_wizard","action":"status","arguments":{"action":"status","run_id":"sample","max_retries":1},"argv":["wizard","--status","sample","--max-retries","1"],"operation":"wizard.status"},{"tool":"boss_wizard","action":"stop","arguments":{"action":"stop","run_id":"sample","max_retries":1},"argv":["wizard","--stop","sample","--max-retries","1"],"operation":"wizard.stop"},{"tool":"boss_status","action":null,"arguments":{"live":false},"argv":["status"],"operation":"status"},{"tool":"boss_doctor","action":null,"arguments":{},"argv":["doctor"],"operation":"doctor"},{"tool":"boss_schema","action":null,"arguments":{"format":"native"},"argv":["schema","--format","native"],"operation":"schema"},{"tool":"boss_search","action":null,"arguments":{"query":"sample","url":"sample","preset":"sample","city":"sample","salary":"sample","experience":"sample","education":"sample","industry":"电子商务","scale":"100-499人","stage":"A轮","job_type":"全职","welfare":"sample","active":"sample","page":1,"no_cache":false,"with_score":false,"sort":"relevance"},"argv":["search","sample","--url","sample","--preset","sample","--city","sample","--salary","sample","--experience","sample","--education","sample","--industry","电子商务","--scale","100-499人","--stage","A轮","--welfare","sample","--active","sample","--job-type","全职","--page","1","--sort","relevance"],"operation":"search"},{"tool":"boss_crawl_status","action":null,"arguments":{"run_id":"sample"},"argv":["crawl","status","sample"],"operation":"crawl.status"},{"tool":"boss_crawl_results","action":null,"arguments":{"run_id":"sample","page":1,"detail_status":"completed"},"argv":["crawl","results","sample","--page","1","--detail-status","completed"],"operation":"crawl.results"},{"tool":"boss_crawl_shortlist","action":null,"arguments":{"run_id":"sample","selectors":["sample"],"tags":"sample","note":"sample"},"argv":["crawl","shortlist","sample","--selector","sample","--tags","sample","--note","sample"],"operation":"crawl.shortlist"},{"tool":"boss_recommend","action":null,"arguments":{"page":1,"with_score":false},"argv":["recommend","--page","1"],"operation":"recommend"},{"tool":"boss_detail","action":null,"arguments":{"security_id":"sample","job_id":"sample","lid":"sample"},"argv":["detail","sample","--job-id","sample","--lid","sample"],"operation":"detail"},{"tool":"boss_greet","action":null,"arguments":{"security_id":"sample","job_id":"sample","message":"sample"},"argv":["greet","sample","sample","--message","sample"],"operation":"greet"},{"tool":"boss_chat","action":null,"arguments":{"from_who":"boss","days":1,"page":1,"format":"html","output_file":"sample","raw":false},"argv":["chat","--from","boss","--days","1","--page","1","--export","html","--output","sample"],"operation":"chat"},{"tool":"boss_me","action":null,"arguments":{"section":"user","deliver_page":1},"argv":["me","--section","user","--deliver-page","1"],"operation":"me"},{"tool":"boss_cities","action":null,"arguments":{},"argv":["cities"],"operation":"cities"},{"tool":"boss_interviews","action":null,"arguments":{},"argv":["interviews"],"operation":"interviews"},{"tool":"boss_history","action":null,"arguments":{"page":1},"argv":["history","--page","1"],"operation":"history"},{"tool":"boss_chatmsg","action":null,"arguments":{"security_id":"sample","friend_uid":"sample","page":1,"count":1,"raw":false},"argv":["chatmsg","sample","--friend-uid","sample","--page","1","--count","1"],"operation":"chatmsg"},{"tool":"boss_chat_summary","action":null,"arguments":{"security_id":"sample","page":1,"count":1},"argv":["chat-summary","sample","--page","1","--count","1"],"operation":"chat-summary"},{"tool":"boss_mark","action":null,"arguments":{"security_id":"sample","tag":"新招呼","remove":false},"argv":["mark","sample","--label","新招呼"],"operation":"mark"},{"tool":"boss_exchange","action":null,"arguments":{"security_id":"sample","type":"phone"},"argv":["exchange","sample"],"operation":"exchange"},{"tool":"boss_apply","action":null,"arguments":{"security_id":"sample","job_id":"sample","lid":"sample"},"argv":["apply","sample","sample","--lid","sample"],"operation":"apply"},{"tool":"boss_batch_greet","action":null,"arguments":{"query":"sample","city":"sample","salary":"sample","experience":"sample","education":"sample","industry":"不限","scale":"0-20人","stage":"不限","job_type":"全职","limit":1,"dry_run":false},"argv":["batch-greet","sample","--city","sample","--salary","sample","--experience","sample","--education","sample","--industry","不限","--scale","0-20人","--stage","不限","--job-type","全职","--count","1"],"operation":"batch-greet"},{"tool":"boss_show","action":null,"arguments":{"number":1},"argv":["show","1"],"operation":"show"},{"tool":"boss_export","action":null,"arguments":{"query":"sample","url":"sample","city":"sample","salary":"sample","experience":"sample","education":"sample","industry":"电子商务","scale":"100-499人","stage":"A轮","job_type":"全职","welfare":"sample","active":"sample","count":1,"format":"csv","output_file":"sample","include_private":false},"argv":["export","sample","--url","sample","--city","sample","--salary","sample","--experience","sample","--education","sample","--industry","电子商务","--scale","100-499人","--stage","A轮","--job-type","全职","--welfare","sample","--active","sample","--count","1","--format","csv","-o","sample"],"operation":"export"},{"tool":"boss_pipeline","action":null,"arguments":{"days_stale":1},"argv":["pipeline","--days-stale","1"],"operation":"pipeline"},{"tool":"boss_follow_up","action":null,"arguments":{"days_stale":1},"argv":["follow-up","--days-stale","1"],"operation":"follow-up"},{"tool":"boss_digest","action":null,"arguments":{"days_stale":1,"format":"md","output":"sample"},"argv":["digest","--days-stale","1","--format","md","-o","sample"],"operation":"digest"},{"tool":"boss_config","action":"list","arguments":{"action":"list"},"argv":["config","list"],"operation":"config.list"},{"tool":"boss_config","action":"get","arguments":{"action":"get","key":"sample"},"argv":["config","get","sample"],"operation":"config.get"},{"tool":"boss_config","action":"set","arguments":{"action":"set","key":"sample","value":"sample"},"argv":["config","set","sample","sample"],"operation":"config.set"},{"tool":"boss_config","action":"reset","arguments":{"action":"reset","key":"sample"},"argv":["config","reset","sample"],"operation":"config.reset"},{"tool":"boss_clean","action":null,"arguments":{"dry_run":false,"all":false,"days":1,"pending_claims":"sample"},"argv":["clean","--days","1","--pending-claims","sample"],"operation":"clean"},{"tool":"boss_stats","action":null,"arguments":{"days":1,"format":"html","output_file":"sample"},"argv":["stats","--days","1","--format","html","--output","sample"],"operation":"stats"},{"tool":"boss_agent_run","action":null,"arguments":{"dry_run":false,"limit":1,"resume":false},"argv":["agent","run","--limit","1"],"operation":"agent.run"},{"tool":"boss_agent_train","action":null,"arguments":{"limit":1},"argv":["agent","train","--limit","1"],"operation":"agent.train"},{"tool":"boss_agent_review","action":null,"arguments":{},"argv":["agent","review","list"],"operation":"agent.review.list"},{"tool":"boss_agent_review_approve","action":null,"arguments":{"id":"sample"},"argv":["agent","review","approve","sample"],"operation":"agent.review.approve"},{"tool":"boss_agent_review_reject","action":null,"arguments":{"id":"sample","reason":"sample"},"argv":["agent","review","reject","sample","--reason","sample"],"operation":"agent.review.reject"},{"tool":"boss_agent_pending","action":null,"arguments":{},"argv":["agent","pending","list"],"operation":"agent.pending.list"},{"tool":"boss_agent_stats","action":null,"arguments":{},"argv":["agent","stats"],"operation":"agent.stats"},{"tool":"boss_agent_stop","action":null,"arguments":{"reason":"sample"},"argv":["agent","stop","--reason","sample"],"operation":"agent.stop"},{"tool":"boss_ai_reply","action":null,"arguments":{"recruiter_message":"sample","context":"sample","resume":"sample","tone":"简洁专业"},"argv":["ai","reply","sample","--context","sample","--resume","sample","--tone","简洁专业"],"operation":"ai.reply"},{"tool":"boss_ai_interview_prep","action":null,"arguments":{"jd_text":"sample","resume":"sample","count":1},"argv":["ai","interview-prep","sample","--resume","sample","--count","1"],"operation":"ai.interview-prep"},{"tool":"boss_ai_chat_coach","action":null,"arguments":{"chat_text":"sample","resume":"sample","style":"sample"},"argv":["ai","chat-coach","sample","--resume","sample","--style","sample"],"operation":"ai.chat-coach"},{"tool":"boss_resume_list","action":null,"arguments":{},"argv":["resume","list"],"operation":"resume.list"},{"tool":"boss_resume_show","action":null,"arguments":{"name":"sample"},"argv":["resume","show","sample"],"operation":"resume.show"},{"tool":"boss_resume_init","action":null,"arguments":{"name":"sample","template":"default"},"argv":["resume","init","--name","sample","--template","default"],"operation":"resume.init"},{"tool":"boss_resume_delete","action":null,"arguments":{"name":"sample"},"argv":["resume","delete","sample"],"operation":"resume.delete"},{"tool":"boss_resume_clone","action":null,"arguments":{"name":"sample","new_name":"sample"},"argv":["resume","clone","sample","sample"],"operation":"resume.clone"},{"tool":"boss_resume_diff","action":null,"arguments":{"name1":"sample","name2":"sample"},"argv":["resume","diff","sample","sample"],"operation":"resume.diff"},{"tool":"boss_resume_link","action":null,"arguments":{"name":"sample","security_id":"sample","job_id":"sample","title":"sample","company":"sample"},"argv":["resume","link","sample","sample","sample","--title","sample","--company","sample"],"operation":"resume.link"},{"tool":"boss_resume_applications","action":null,"arguments":{"name":"sample"},"argv":["resume","applications","sample"],"operation":"resume.applications"},{"tool":"boss_resume_export","action":null,"arguments":{"name":"sample","format":"pdf","output_file":"sample"},"argv":["resume","export","sample","--format","pdf","--output","sample"],"operation":"resume.export"},{"tool":"boss_resume_import","action":null,"arguments":{"file_path":"sample","force":false},"argv":["resume","import","sample"],"operation":"resume.import"},{"tool":"boss_resume_edit","action":null,"arguments":{"name":"sample","field":"sample","value":"sample"},"argv":["resume","edit","sample","--field","sample","--value","sample"],"operation":"resume.edit"},{"tool":"boss_ai_analyze_jd","action":null,"arguments":{"jd_text":"sample","resume":"sample"},"argv":["ai","analyze-jd","sample","--resume","sample"],"operation":"ai.analyze-jd"},{"tool":"boss_ai_optimize","action":null,"arguments":{"resume":"sample","jd_text":"sample"},"argv":["ai","optimize","sample","--jd","sample"],"operation":"ai.optimize"},{"tool":"boss_ai_suggest","action":null,"arguments":{"resume":"sample","jd_text":"sample"},"argv":["ai","suggest","sample","--jd","sample"],"operation":"ai.suggest"},{"tool":"boss_ai_fit","action":null,"arguments":{"resume":"sample","limit":1},"argv":["ai","fit","--resume","sample","--limit","1"],"operation":"ai.fit"},{"tool":"boss_ai_suggest_keywords","action":null,"arguments":{"limit":1},"argv":["ai","suggest-keywords","--limit","1"],"operation":"ai.suggest-keywords"},{"tool":"boss_ai_resume_optimize","action":null,"arguments":{"resume":"sample","jd_text":"sample","job_id":"sample"},"argv":["ai","resume-optimize","sample","--jd","sample","--job-id","sample"],"operation":"ai.resume-optimize"},{"tool":"boss_ai_cover_letter","action":null,"arguments":{"resume":"sample","jd_text":"sample","job_id":"sample","tone":"简洁专业","lang":"zh"},"argv":["ai","cover-letter","sample","--jd","sample","--job-id","sample","--tone","简洁专业","--lang","zh"],"operation":"ai.cover-letter"},{"tool":"boss_watch_list","action":null,"arguments":{},"argv":["watch","list"],"operation":"watch.list"},{"tool":"boss_watch_run","action":null,"arguments":{"name":"sample","all":false},"argv":["watch","run","sample"],"operation":"watch.run"},{"tool":"boss_preset_list","action":null,"arguments":{},"argv":["preset","list"],"operation":"preset.list"},{"tool":"boss_shortlist_list","action":null,"arguments":{},"argv":["shortlist","list"],"operation":"shortlist.list"},{"tool":"boss_favorites_list","action":null,"arguments":{"page":1},"argv":["favorites","list","--page","1"],"operation":"favorites.list"},{"tool":"boss_favorites_sync","action":null,"arguments":{},"argv":["favorites","sync"],"operation":"favorites.sync"},{"tool":"boss_shortlist_add","action":null,"arguments":{"security_id":"sample","job_id":"sample","title":"sample","company":"sample","city":"sample","salary":"sample","source":"sample","lid":"sample","tags":"sample","note":"sample"},"argv":["shortlist","add","sample","sample","--title","sample","--company","sample","--city","sample","--salary","sample","--source","sample","--lid","sample","--tags","sample","--note","sample"],"operation":"shortlist.add"},{"tool":"boss_shortlist_annotate","action":null,"arguments":{"security_id":"sample","job_id":"sample","add_tags":["sample"],"remove_tags":["sample"],"note":"sample"},"argv":["shortlist","annotate","sample","sample","--add-tag","sample","--remove-tag","sample","--note","sample"],"operation":"shortlist.annotate"},{"tool":"boss_shortlist_compare","action":null,"arguments":{"tag":"sample"},"argv":["shortlist","compare","--tag","sample"],"operation":"shortlist.compare"},{"tool":"boss_shortlist_remove","action":null,"arguments":{"security_id":"sample","job_id":"sample"},"argv":["shortlist","remove","sample","sample"],"operation":"shortlist.remove"},{"tool":"boss_preset_add","action":null,"arguments":{"name":"sample","query":"sample","city":"sample","salary":"sample","experience":"sample","education":"sample","industry":"不限","scale":"0-20人","stage":"不限","job_type":"全职","welfare":"sample","active":"sample"},"argv":["preset","add","sample","sample","--city","sample","--salary","sample","--experience","sample","--education","sample","--industry","不限","--scale","0-20人","--stage","不限","--job-type","全职","--welfare","sample","--active","sample"],"operation":"preset.add"},{"tool":"boss_preset_remove","action":null,"arguments":{"name":"sample"},"argv":["preset","remove","sample"],"operation":"preset.remove"},{"tool":"boss_watch_add","action":null,"arguments":{"name":"sample","query":"sample","city":"sample","salary":"sample","experience":"sample","education":"sample","industry":"不限","scale":"0-20人","stage":"不限","job_type":"全职","welfare":"sample","active":"sample"},"argv":["watch","add","sample","sample","--city","sample","--salary","sample","--experience","sample","--education","sample","--industry","不限","--scale","0-20人","--stage","不限","--job-type","全职","--welfare","sample","--active","sample"],"operation":"watch.add"},{"tool":"boss_watch_remove","action":null,"arguments":{"name":"sample"},"argv":["watch","remove","sample"],"operation":"watch.remove"},{"tool":"boss_hr_whoami","action":null,"arguments":{},"argv":["hr","whoami"],"operation":"hr.whoami"},{"tool":"boss_hr_applications","action":null,"arguments":{"job_id":"sample","label_id":1,"page":1},"argv":["hr","applications","--job-id","sample","--label-id","1","--page","1"],"operation":"hr.applications"},{"tool":"boss_hr_candidates","action":null,"arguments":{"query":"sample","city":"sample","job_id":"sample","experience":"sample","degree":"sample","age":"sample","school_level":"sample","activeness":"sample","source":"sample","salary":"sample","select":false,"page":1},"argv":["hr","candidates","sample","--city","sample","--job-id","sample","--experience","sample","--degree","sample","--age","sample","--school-level","sample","--activeness","sample","--source","sample","--salary","sample","--page","1"],"operation":"hr.candidates"},{"tool":"boss_hr_recommendations","action":null,"arguments":{"job_id":"sample","page":1},"argv":["hr","recommendations","--job-id","sample","--page","1"],"operation":"hr.recommendations"},{"tool":"boss_hr_greet","action":null,"arguments":{"geek_id":"sample","job_id":"sample","expect_id":"sample","lid":"sample","security_id":"sample","suid":"sample","message":"sample","yes":false,"dry_run":false},"argv":["hr","greet","--geek-id","sample","--job-id","sample","--expect-id","sample","--lid","sample","--security-id","sample","--message","sample","--suid","sample"],"operation":"hr.greet"},{"tool":"boss_hr_collect","action":null,"arguments":{"geek_id":"sample","security_id":"sample","yes":false,"dry_run":false},"argv":["hr","collect","--geek-id","sample","--security-id","sample"],"operation":"hr.collect"},{"tool":"boss_hr_location","action":null,"arguments":{"friend_id":1,"yes":false,"dry_run":false},"argv":["hr","location","1"],"operation":"hr.location"},{"tool":"boss_hr_chat","action":null,"arguments":{"page":1,"job_id":"sample","label_id":1,"summary_limit":1},"argv":["hr","chat","--page","1","--job-id","sample","--label-id","1","--summary-limit","1"],"operation":"hr.chat"},{"tool":"boss_hr_chatmsg","action":null,"arguments":{"friend_id":1,"count":1,"max_msg_id":1},"argv":["hr","chatmsg","1","--count","1","--max-msg-id","1"],"operation":"hr.chatmsg"},{"tool":"boss_hr_last_messages","action":null,"arguments":{"friend_ids":[1],"page":1,"job_id":"sample","label_id":1,"limit":1},"argv":["hr","last-messages","--friend-id","1","--page","1","--job-id","sample","--label-id","1","--limit","1"],"operation":"hr.last-messages"},{"tool":"boss_hr_resume","action":null,"arguments":{"geek_id":"sample","job_id":"sample","security_id":"sample","raw":false},"argv":["hr","resume","sample","--job-id","sample","--security-id","sample"],"operation":"hr.resume.show"},{"tool":"boss_hr_exchange","action":null,"arguments":{"friend_id":1,"type":"phone"},"argv":["hr","resume","--exchange","--friend-id","1"],"operation":"hr.resume.exchange"},{"tool":"boss_hr_reply","action":null,"arguments":{"friend_id":1,"message":"sample"},"argv":["hr","reply","1","sample"],"operation":"hr.reply"},{"tool":"boss_hr_request_resume","action":null,"arguments":{"friend_id":1},"argv":["hr","request-resume","1"],"operation":"hr.request-resume"},{"tool":"boss_hr_jobs","action":"list","arguments":{"action":"list","page":1},"argv":["hr","jobs","list","--page","1"],"operation":"hr.jobs.list"},{"tool":"boss_hr_jobs","action":"online","arguments":{"action":"online","job_id":"sample"},"argv":["hr","jobs","online","sample"],"operation":"hr.jobs.online"},{"tool":"boss_hr_jobs","action":"offline","arguments":{"action":"offline","job_id":"sample"},"argv":["hr","jobs","offline","sample"],"operation":"hr.jobs.offline"},{"tool":"boss_hr_accept_resume","action":null,"arguments":{"friend_id":1,"message_id":1,"yes":false,"dry_run":false},"argv":["hr","accept-resume","1","--message-id","1"],"operation":"hr.accept-resume"},{"tool":"boss_hr_download_resume","action":null,"arguments":{"friend_id":1,"message_id":1,"output":"sample"},"argv":["hr","download-resume","1","--message-id","1","--output","sample"],"operation":"hr.download-resume"},{"tool":"boss_hr_jobs_detail","action":null,"arguments":{"enc_job_id":"sample"},"argv":["hr","jobs","detail","sample"],"operation":"hr.jobs.detail"}]
''')



def _digest(value):
	return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def test_registered_operation_inventory_and_tool_schema_are_frozen():
	operations = set()
	def visit(command, path=()):
		if isinstance(command, click.Group):
			for name, child in command.commands.items():
				visit(child, (*path, name))
		else:
			name = ".".join(path)
			if name not in ("wizard", "hr.resume"):
				operations.add(name)
	visit(cli)
	operations.update(("wizard.run", "wizard.resume", "wizard.status", "wizard.stop", "hr.resume.show", "hr.resume.exchange"))
	assert operations == set(_FROZEN_OPERATIONS)
	assert all(identity_for_name(name).kind == "operation" for name in operations)
	assert _digest([tool.model_dump(mode="json") for tool in TOOLS]) == _FROZEN_TOOLS_SHA256


def test_complete_parameter_metadata_matches_independent_baseline():
	# Sentinel/default/type 元数据受 Click 版本影响；该快照属于锁定 8.5.1。
	if version("click") != "8.5.1":
		pytest.skip("精确参数快照仅适用于锁定 Click 8.5.1；其它版本需独立兼容验收")
	rows = []
	def collect(command, path=()):
		params = []
		for param in command.get_params(click.Context(command)):
			params.append({"name": param.name, "kind": type(param).__name__, "opts": param.opts, "secondary_opts": param.secondary_opts, "required": param.required, "nargs": param.nargs, "multiple": getattr(param, "multiple", False), "is_flag": getattr(param, "is_flag", False), "count": getattr(param, "count", False), "default": param.default, "type": param.type.to_info_dict(), "callback": None if param.callback is None else [param.callback.__module__, param.callback.__qualname__], "parser": [type(param).__module__, type(param).__qualname__, param.add_to_parser.__func__.__qualname__]})
		rows.append({"path": list(path), "group": isinstance(command, click.Group), "settings": command.context_settings, "allow_interspersed_args": command.allow_interspersed_args, "params": params})
		if isinstance(command, click.Group):
			for name, child in command.commands.items():
				collect(child, (*path, name))
	collect(cli)
	rows = json.loads(json.dumps(rows, ensure_ascii=False, default=lambda value: {"type": type(value).__qualname__, "repr": repr(value)}))
	assert _digest(rows) == _FROZEN_METADATA_SHA256, "参数/callback/custom parser 漂移需适配复核"


@pytest.mark.parametrize("case", _FROZEN_MCP_ROWS, ids=lambda row: row["tool"] + ":" + str(row["action"]))
def test_independently_frozen_mcp_argv_and_identity(case):
	arguments = dict(case["arguments"])
	plan = invocation_plan(case["tool"], arguments)
	assert plan.render() == case["argv"]
	assert _build_args(case["tool"], arguments) == case["argv"]
	assert resolve_argv(case["argv"]).identity.name == case["operation"]
	# null 保持省略；不污染原 arguments。
	for key in arguments:
		with_null = dict(arguments, **{key: None})
		omitted = {k: v for k, v in arguments.items() if k != key}
		def outcome(value):
			try:
				return ("argv", _build_args(case["tool"], value))
			except (KeyError, ValueError) as error:
				return (type(error).__name__, str(error))
		assert outcome(with_null) == outcome(omitted)
	assert arguments == case["arguments"]


@pytest.mark.parametrize(("args", "name", "complete"), [
	(("config",), "config.list", True),
	(("config", "get"), "config.get", True),
	(("hr", "jobs", "list", "--page"), "hr.jobs.list", False),
	(("--unknown", "hr", "jobs", "list"), "boss", False),
	(("wizard", "--resume"), "wizard.resume", False),
	(("wizard", "--status", "x", "--resume"), "wizard", False),
	(("wizard", "--resume", "--stop"), "wizard.resume", True),
	(("wizard", "--status", "x", "--status", "y"), "wizard.status", True),
	((), "wizard", True),
	(("hr", "resume"), "hr.resume.show", True),
	(("hr", "resume", "--job-id"), "hr.resume", False),
	(("hr", "resume", "--exchange", "--job-id"), "hr.resume.exchange", False),
	(("hr", "resume", "--security-id", "--exchange"), "hr.resume.show", True),
	(("hr", "resume", "--", "--exchange"), "hr.resume.show", True),
	(("hr", "resume", "--exchange=false"), "hr.resume", False),
])
def test_parser_consumption_rules(args, name, complete):
	result = resolve_argv(args)
	assert (result.identity.name, result.parse_complete) == (name, complete)


def test_resolver_never_runs_conversion_default_or_callbacks(monkeypatch):
	seen = Mock(side_effect=AssertionError("路由探针不得调用参数/业务执行"))
	for command in (cli, cli.commands["hr"], cli.commands["hr"].commands["jobs"], cli.commands["hr"].commands["jobs"].commands["list"]):
		monkeypatch.setattr(command, "make_context", seen)
		monkeypatch.setattr(command, "callback", seen)
		for param in command.params:
			monkeypatch.setattr(param, "default", seen)
			monkeypatch.setattr(param, "callback", seen)
			monkeypatch.setattr(param.type, "convert", seen)
	assert resolve_argv(("--role", "bogus", "hr", "jobs", "list", "--page", "not-int")).identity.name == "hr.jobs.list"
	seen.assert_not_called()


@pytest.mark.parametrize(("args", "name"), [
	(("--role", "bogus", "hr", "jobs", "list"), "boss"),
	(("--platform", "bogus", "hr", "jobs", "list"), "boss"),
	(("--delay", "fast", "hr", "jobs", "list"), "boss"),
	(("hr", "jobs", "list", "--page", "not-int"), "hr.jobs.list"),
	(("wizard", "--resume"), "wizard.resume"),
	(("wizard", "--status", "x", "--resume"), "wizard"),
	(("hr", "resume", "--exchange=false"), "hr.resume"),
])
def test_actual_cli_rejection_owns_identity_and_resets(tmp_path, args, name):
	with operation_scope(identity_for_name("status")):
		result = CliRunner().invoke(cli, ["--data-dir", str(tmp_path), "--json", *args])
		assert current_identity().name == "status"
	payload = json.loads(result.stdout)
	assert (result.exit_code, payload["ok"], payload["command"], payload["schema_version"]) == (1, False, name, "2.0")
	assert set(payload) == ENVELOPE_KEYS
	assert payload["error"]["code"] == "INVALID_PARAM"
	assert current_identity() is None


def test_parameter_callback_rejection_and_business_initialization_are_distinct(tmp_path, monkeypatch):
	option = next(p for p in cli.params if p.name == "data_dir")
	def reject(*args):
		raise click.BadParameter("synthetic parameter rejection")
	monkeypatch.setattr(option, "callback", reject)
	result = CliRunner().invoke(cli, ["--data-dir", str(tmp_path), "--json", "config", "get", "log_level"])
	assert json.loads(result.stdout)["command"] == "boss"
	monkeypatch.undo()
	monkeypatch.setattr("boss_agent_cli.main.create_hook_bus", Mock(side_effect=TypeError("synthetic initialization failure")))
	result = CliRunner().invoke(cli, ["--data-dir", str(tmp_path), "--json", "config", "get", "log_level"])
	payload = json.loads(result.stdout)
	assert payload["command"] == "config.get"
	assert payload["error"]["code"] == "INTERNAL_ERROR"
	assert current_identity() is None


def test_registered_context_invoke_and_callable_restore_scope(tmp_path):
	ctx = BossOperationContext(cli, obj={"data_dir": tmp_path, "config": {}})
	with operation_scope(identity_for_name("status")):
		assert ctx.invoke(lambda: current_identity().name) == "status"
		with pytest.raises(SystemExit):
			ctx.invoke(cli.commands["config"].commands["get"], key="invalid-synthetic-key")
		assert current_identity().name == "status"


def test_scope_is_immutable_reentrant_and_async_isolated():
	identity = identity_for_name("config.get")
	with pytest.raises(FrozenInstanceError):
		identity.name = "invented"
	with pytest.raises(ValueError):
		WireIdentity("invented", "operation")
	with pytest.raises(ValueError):
		identity_for_name("invented")
	async def one(name):
		with operation_scope(identity_for_name(name)):
			await asyncio.sleep(0)
			assert current_identity().name == name
			with operation_scope(BOSS_IDENTITY):
				assert current_identity().name == "boss"
			assert current_identity().name == name
	async def exercise():
		await asyncio.gather(one("config.get"), one("hr.jobs.list"))
	asyncio.run(exercise())
	assert current_identity() is None


@pytest.mark.parametrize("path", [("resume",), ("agent", "pending"), ("agent", "review")])
def test_missing_subcommand_is_structured_at_registered_parse(monkeypatch, path):
	group = cli
	for name in path:
		group = group.commands[name]
	ctx = BossOperationContext(group, info_name=path[-1])
	conversion = Mock(side_effect=AssertionError("缺子命令拒绝不能运行参数转换"))
	def convert(value):
		return conversion(value)
	parameter = click.Option(["--synthetic"], type=convert, default=conversion, callback=conversion)
	monkeypatch.setattr(group, "params", [*group.params, parameter])
	make_context = Mock(side_effect=AssertionError("不能再次构建高层 context"))
	monkeypatch.setattr(group, "make_context", make_context)
	with operation_scope(identity_for_name("config.get")):
		with pytest.raises(click.UsageError) as caught:
			group.parse_args(ctx, [])
		assert type(caught.value).__name__ == "MissingSubcommandError"
		assert caught.value.ctx is ctx
		assert current_identity().name == ".".join(path)
		conversion.assert_not_called()
		make_context.assert_not_called()
	assert current_identity() is None
	# 外部独立 parse 也保留真实 ctx，且不创建 invocation scope。
	with pytest.raises(click.UsageError) as caught:
		group.parse_args(ctx, [])
	assert type(caught.value).__name__ == "MissingSubcommandError"
	assert caught.value.ctx is ctx
	assert current_identity() is None


@pytest.mark.parametrize("mode", ["resilient", "no-help", "default", "leaf"])
def test_missing_subcommand_guard_preserves_other_empty_parse_modes(monkeypatch, mode):
	command = cli.commands["resume"]
	if mode == "leaf":
		command = command.commands["list"]
	elif mode == "no-help":
		monkeypatch.setattr(command, "no_args_is_help", False)
	elif mode == "default":
		monkeypatch.setattr(command, "no_args_is_help", False)
		monkeypatch.setattr(command, "invoke_without_command", True)
	ctx = BossOperationContext(command, info_name=command.name, resilient_parsing=mode == "resilient")
	with operation_scope(identity_for_name("config.get")):
		assert command.parse_args(ctx, []) == []
		assert current_identity().name == "config.get"
	assert current_identity() is None


def test_empty_unregistered_children_keep_native_click_parse(monkeypatch):
	group = cli.commands["resume"]
	monkeypatch.setattr(group, "commands", {})
	ctx = BossOperationContext(group, info_name="resume")
	# 没有真实子命令时保留 Click 自己的出口，两版原生异常不同。
	with pytest.raises((click.UsageError, click.exceptions.Exit)) as caught:
		group.parse_args(ctx, [])
	assert type(caught.value).__name__ != "MissingSubcommandError"
	assert current_identity() is None


def test_missing_subcommand_does_not_preempt_ancestor_rejection(tmp_path, monkeypatch):
	import boss_agent_cli.main as main

	group = cli.commands["agent"].commands["pending"]
	parse = Mock(wraps=group.parse_args)
	monkeypatch.setattr(group, "parse_args", parse)
	initialization = Mock(side_effect=AssertionError("根参数拒绝不能初始化业务"))
	monkeypatch.setattr(main, "create_hook_bus", initialization)
	with operation_scope(identity_for_name("status")):
		for prefix in (["--platform", "unknown"], ["--delay", "bad"], ["--unknown"], ["--role", "unknown"]):
			result = CliRunner().invoke(cli, ["--json", "--data-dir", str(tmp_path), *prefix, "agent", "pending"])
			payload = json.loads(result.output)
			assert result.exit_code == 1
			assert (payload["command"], payload["error"]["code"]) == ("boss", "INVALID_PARAM")
			assert current_identity().name == "status"
		parse.assert_not_called()
		initialization.assert_not_called()
	assert current_identity() is None


def test_missing_subcommand_exception_restores_outer_scope(tmp_path):
	with operation_scope(identity_for_name("config.get")):
		with pytest.raises(click.UsageError):
			cli.main(["--json", "--data-dir", str(tmp_path), "agent", "pending"], standalone_mode=False)
		assert current_identity().name == "config.get"
	assert current_identity() is None


def test_direct_helpers_do_not_reverse_legacy_names_and_freeze_before_redaction(monkeypatch):
	payload = json.loads(output.envelope_success("recruiter-whoami", {}))
	assert (payload["ok"], payload["command"], payload["error"]["code"]) == (False, "boss", "INTERNAL_ERROR")
	for name in ("config", "wizard", "hr.resume", "mcp"):
		payload = json.loads(output.envelope_success("ignored", {}, identity=identity_for_name(name)))
		assert payload["ok"] is False
	original = json.loads(output.envelope_error("recruiter-resume", code="ACTION_UNCONFIRMED", message="synthetic", details={"outcome_unknown": True, "replay_safe": False, "request_sent": False}))
	assert original["command"] == "boss"
	assert original["error"]["code"] == "ACTION_UNCONFIRMED"
	assert original["error"]["details"]["request_sent"] is False
	with operation_scope(identity_for_name("status")):
		payload = json.loads(output.envelope_success("old", {}, identity=identity_for_name("config.get")))
		assert payload["command"] == "config.get"
		def fail_redaction(*args, **kwargs):
			from boss_agent_cli.services.operation_identity import set_identity
			set_identity(identity_for_name("hr.reply"))
			raise ValueError("synthetic redaction failure")
		monkeypatch.setattr(output, "_redact_sensitive", fail_redaction)
		payload = json.loads(output.envelope_success("old", {}, identity=identity_for_name("config.get")))
		assert (payload["command"], payload["ok"]) == ("config.get", False)
	assert current_identity() is None


@pytest.mark.parametrize(("tool", "arguments", "name"), [
	("boss_config", {}, "config"),
	("boss_config", {"action": "get", "key": 1, "unexpected": True}, "config.get"),
	("boss_hr_jobs", {"page": "bad"}, "hr.jobs.list"),
	("boss_wizard", {"action": "status"}, "wizard.status"),
	("boss_wizard", {"run_id": "x"}, "wizard"),
	("boss_unknown", {}, "mcp"),
])
def test_mcp_predispatch_identity_and_validation_precedence(monkeypatch, tool, arguments, name):
	launch = Mock(side_effect=AssertionError("参数拒绝不得派发"))
	monkeypatch.setattr(mcp_server, "_run_boss_async", launch)
	result = asyncio.run(mcp_server.call_tool(None, CallToolRequestParams(name=tool, arguments=arguments)))
	assert result.is_error is True
	payload = json.loads(result.content[0].text)
	assert (payload["command"], payload["schema_version"], payload["ok"]) == (name, "2.0", False)
	assert set(payload) == ENVELOPE_KEYS
	assert payload["error"]["details"]["tool"] == tool
	if "unexpected" in arguments:
		assert "未知参数" in payload["error"]["message"]
	assert "outcome_unknown" not in payload["error"]["details"]
	launch.assert_not_called()
	assert current_identity() is None


@pytest.mark.parametrize("schema", ["1.0", "99.0", "2.0"])
def test_child_version_and_risk_priority(schema):
	child = {"ok": True, "schema_version": schema, "command": "config.get", "data": {}, "pagination": None, "error": None, "hints": None}
	result = mcp_server._parse_cli_output(("config", "get", "log_level"), json.dumps(child), "", returncode=0, may_write=True)
	if schema == "2.0":
		assert result == child
	else:
		assert result["error"]["code"] == "CLI_ERROR"
		assert result["error"]["details"]["outcome_unknown"] is True
		assert "版本或操作身份不受支持" in result["error"]["message"]
	child.update(ok=False, command="legacy-unregistered", error={"code": "ACCOUNT_RISK", "message": "stop", "recoverable": False, "recovery_action": "do not retry", "details": {"checkpoint": "synthetic"}}, hints={"operator_actions": ["stop"]})
	result = mcp_server._parse_cli_output(("config", "get", "log_level"), json.dumps(child), "", returncode=1)
	assert (result["schema_version"], result["command"]) == ("2.0", "config.get")
	from boss_agent_cli.display import risk_error_contract
	assert result["error"]["code"] == "ACCOUNT_RISK" and result["error"]["recoverable"] is False
	assert (result["error"]["recovery_action"], result["hints"]) == risk_error_contract("ACCOUNT_RISK")
	assert result["data"] is None and result["pagination"] is None
	assert "checkpoint" not in result["error"].get("details", {})
