"""Click command registration helpers."""

import click

from boss_agent_cli.commands import (
	ai_cmd,
	ai_local,
	agent,
	apply,
	chat,
	chat_summary,
	chatmsg,
	cities,
	clean,
	crawl,
	config_cmd,
	detail,
	digest,
	doctor,
	exchange,
	export,
	favorites,
	greet,
	history,
	interviews,
	login,
	logout,
	mark,
	me,
	pipeline,
	platforms,
	preset,
	recommend,
	resume_cmd,
	schema,
	search,
	shortlist,
	show,
	stats,
	status,
	watch,
	wizard,
)
from boss_agent_cli.commands.recruiter import applications as recruiter_applications
from boss_agent_cli.commands.recruiter import accept_resume as recruiter_accept_resume
from boss_agent_cli.commands.recruiter import download_resume as recruiter_download_resume
from boss_agent_cli.commands.recruiter import candidates as recruiter_candidates
from boss_agent_cli.commands.recruiter import chat as recruiter_chat
from boss_agent_cli.commands.recruiter import collect as recruiter_collect
from boss_agent_cli.commands.recruiter import jobs as recruiter_jobs
from boss_agent_cli.commands.recruiter import location as recruiter_location
from boss_agent_cli.commands.recruiter import reply as recruiter_reply
from boss_agent_cli.commands.recruiter import request_resume as recruiter_request_resume
from boss_agent_cli.commands.recruiter import recommendations as recruiter_recommendations
from boss_agent_cli.commands.recruiter import resume as recruiter_resume
from boss_agent_cli.commands.recruiter import whoami as recruiter_whoami
from boss_agent_cli.display import handle_error_output, shell_argument
from boss_agent_cli.platforms import list_recruiter_platforms


def register_candidate_commands(cli: click.Group) -> None:
	"""Register candidate and shared top-level commands."""
	cli.add_command(schema.schema_cmd, "schema")
	cli.add_command(wizard.wizard_cmd, "wizard")
	cli.add_command(login.login_cmd, "login")
	cli.add_command(logout.logout_cmd, "logout")
	cli.add_command(status.status_cmd, "status")
	cli.add_command(platforms.platforms_cmd, "platforms")
	cli.add_command(doctor.doctor_cmd, "doctor")
	cli.add_command(search.search_cmd, "search")
	cli.add_command(detail.detail_cmd, "detail")
	cli.add_command(greet.greet_cmd, "greet")
	cli.add_command(greet.batch_greet_cmd, "batch-greet")
	cli.add_command(recommend.recommend_cmd, "recommend")
	cli.add_command(export.export_cmd, "export")
	cli.add_command(cities.cities_cmd, "cities")
	cli.add_command(me.me_cmd, "me")
	cli.add_command(chat.chat_cmd, "chat")
	cli.add_command(chatmsg.chatmsg_cmd, "chatmsg")
	cli.add_command(chat_summary.chat_summary_cmd, "chat-summary")
	cli.add_command(mark.mark_cmd, "mark")
	cli.add_command(exchange.exchange_cmd, "exchange")
	cli.add_command(interviews.interviews_cmd, "interviews")
	cli.add_command(show.show_cmd, "show")
	cli.add_command(history.history_cmd, "history")
	cli.add_command(watch.watch_group, "watch")
	cli.add_command(pipeline.pipeline_cmd, "pipeline")
	cli.add_command(pipeline.follow_up_cmd, "follow-up")
	cli.add_command(apply.apply_cmd, "apply")
	cli.add_command(shortlist.shortlist_group, "shortlist")
	cli.add_command(favorites.favorites_group, "favorites")
	cli.add_command(preset.preset_group, "preset")
	cli.add_command(digest.digest_cmd, "digest")
	cli.add_command(config_cmd.config_group, "config")
	cli.add_command(clean.clean_cmd, "clean")
	cli.add_command(crawl.crawl_group, "crawl")
	cli.add_command(resume_cmd.resume_group, "resume")
	ai_cmd.ai_group.add_command(ai_local.ai_local_group, "local")
	cli.add_command(ai_cmd.ai_group, "ai")
	cli.add_command(agent.agent_group, "agent")
	cli.add_command(stats.stats_cmd, "stats")


@click.group("hr", help="招聘者模式快捷命令")
@click.pass_context
def hr_group(ctx: click.Context) -> None:
	ctx.obj["role"] = "recruiter"
	platform_name = ctx.obj.get("platform") or "zhipin"
	recruiter_name = f"{platform_name}-recruiter"
	supported = list_recruiter_platforms()
	if recruiter_name not in supported:
		# 当前平台不支持招聘者模式：恢复命令强制切回 zhipin，同时保留原数据目录。
		data_dir = ctx.obj.get("data_dir")
		recovery_action = "boss --platform zhipin"
		if data_dir is not None:
			recovery_action += f" --data-dir {shell_argument(str(data_dir.resolve()))}"
		recovery_action += " hr ..."
		handle_error_output(
			ctx,
			"hr",
			code="PLATFORM_NOT_SUPPORTED",
			message=(
				f"招聘者模式暂不支持平台 {platform_name!r}；"
				f"当前仅支持: {', '.join(supported)}"
			),
			recoverable=True,
			recovery_action=recovery_action,
		)
		raise SystemExit(1)


def register_recruiter_commands(cli: click.Group) -> None:
	"""Register recruiter shortcut commands."""
	cli.add_command(hr_group, "hr")
	hr_group.add_command(recruiter_whoami.whoami_cmd, "whoami")
	hr_group.add_command(recruiter_applications.applications_cmd, "applications")
	hr_group.add_command(recruiter_resume.resume_cmd, "resume")
	hr_group.add_command(recruiter_chat.recruiter_chat_cmd, "chat")
	hr_group.add_command(recruiter_chat.recruiter_chatmsg_cmd, "chatmsg")
	hr_group.add_command(recruiter_chat.recruiter_last_messages_cmd, "last-messages")
	hr_group.add_command(recruiter_jobs.jobs_group, "jobs")
	hr_group.add_command(recruiter_candidates.candidates_cmd, "candidates")
	hr_group.add_command(recruiter_reply.reply_cmd, "reply")
	hr_group.add_command(recruiter_request_resume.request_resume_cmd, "request-resume")
	hr_group.add_command(recruiter_accept_resume.accept_resume_cmd, "accept-resume")
	hr_group.add_command(recruiter_download_resume.download_resume_cmd, "download-resume")
	hr_group.add_command(recruiter_recommendations.recommendations_cmd, "recommendations")
	hr_group.add_command(recruiter_recommendations.greet_cmd, "greet")
	hr_group.add_command(recruiter_collect.collect_cmd, "collect")
	hr_group.add_command(recruiter_location.location_cmd, "location")
