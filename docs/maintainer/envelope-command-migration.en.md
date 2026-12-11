# Envelope command migration contract (3.x → 4.0)

> Applies to backend 4.0.0, envelope 2.0. [Release notes and upgrade order](../releases/4.0.0.md#english)
> [Command reference](../commands.en.md) · [ADR0004](../adr/0004-envelope-and-error-contract.md) · [中文](envelope-command-migration.md)

## Protocol and authority

The seven keys remain `{ok, schema_version, command, data, pagination, error, hints}`. This source emits `schema_version="2.0"` together with package 4.0.0; no package 3.x/envelope 2.0 mixture, dual command value or runtime switch. Released installations keep their own versioned contract. Do not rewrite historical records.

Identity comes from registered Click Command objects: dotted layers, preserved intra-segment hyphens, recruiter root `hr`. Single-segment capabilities such as `chat-summary` remain whole. These are output identities, not new callable CLI/schema/MCP names. Unresolved failures use the deepest certain namespace; `boss`/`mcp` are entry diagnostics. Neither kind may succeed.

Low-level `make_parser(ctx).parse_args(copy_args)` gathers route evidence only, without conversion, default factories or parameter/business callbacks. Normal Click validation remains authoritative. Root parameter rejection uses `boss`; deeper rejection uses the deepest certain path; business initialization failures keep the selected leaf. Help/version/TTY/sysexits behavior is preserved. The outer ContextVar scope covers errors/output and resets; only registered Command targets get a child scope in `ctx.invoke`. Bare config shares the real list Command object.

## Branch evidence

| Evidence | command |
|---|---|
| missing key for config get / missing page value for hr jobs list | `config.get` / `hr.jobs.list` |
| root unknown option or rejected root type before hr tokens | `boss`; never skip the rejection point |
| one wizard selector, even missing its value | corresponding `wizard.run/resume/status/stop` |
| two different selectors, including consumed status then missing resume value | `wizard` |
| `wizard --resume --stop` | `wizard.resume`; stop is consumed as the value |
| repeated same selector | existing Click last-value behavior |
| bare boss/wizard before choosing | `wizard`; interactive rounds scope only after selection and reset on return |
| complete hr resume parse without consumed exchange | `hr.resume.show` |
| incomplete ordinary option without exchange | `hr.resume` |
| consumed exchange then another missing option value | `hr.resume.exchange` |
| exchange token consumed by a positional/security-id value | `hr.resume.show` |
| rejected `--exchange=false` | `hr.resume`, not false |

## Output helpers and MCP

Identity is frozen before redaction/dump: explicit validated identity wins over scope. Historical `command` arguments remain internal policy keys and cannot infer wire identity. Direct Python success without an operation returns `INTERNAL_ERROR`; unidentified errors retain classification, recoverability, redacted recovery and safety evidence under a diagnostic root. Higher-level business APIs are not refactored. Helper callers validate with `cli_operation.identity_for_name` and pass identity or enter `operation_scope`.

One MCP dispatcher produces lazy `InvocationPlan(route_tokens, render_tail)`, retaining `_build_args`, required/action/null/default/KeyError/ValueError and unknown-key precedence. Config missing/invalid action uses `config`; get missing key uses `config.get`; hr_jobs defaults to list. Wizard without run_id defaults to run, but nonempty run_id without action stays `wizard` with INVALID_PARAM; status missing run_id stays `wizard.status`. Tool diagnostics use `error.details.tool`.

Actual launch argv including host globals and wizard timeout injection is authoritative. Spawn failure after a valid leaf retains that leaf and unsent semantics. Supported 2.0 children with registered identities pass through unchanged. Unsupported normal children fail conservatively through CLI_ERROR; already-run writes use existing may_write uncertainty, without replay. ACCOUNT_RISK/ENVIRONMENT_RISK precedes version/identity rejection and always stops. Only a matching version and identity may carry the child’s recovery hints and checkpoint. Otherwise the server emits a fresh envelope with the recognized risk code and its own guidance, not the child’s data or replay markers. No network version probe is added.

## Historical mapping

The table uses frozen baseline registered paths, static outputs and MCP argv/action inventory; static provenance is not evidence of every business exit running. Dynamic helper values are not claimed as statically resolved. Critical defaults are called out; all other defaults remain in the existing catalog/reference.

Old `config`, `resume`, `shortlist`, `watch`, `preset`, `wizard` and `recruiter-resume` are one-to-many. Request-side argv/tool/action is required to recover intent. Tools and operations are not one-to-one. Never rewrite old records by guessing from their command string.

| Operation | CLI path/discriminator | Historical static value/boundary | MCP tool/action/default |
|---|---|---|---|
| `schema` | `boss schema` / registered leaf | `schema` | boss_schema / catalog defaults unchanged |
| `wizard.run` | `boss wizard` / --input-json / interactive run | `wizard` | boss_wizard / action=run / MCP defaults to run only without nonempty run_id |
| `wizard.resume` | `boss wizard` / --resume <run_id> | `wizard` | boss_wizard / action=resume / catalog defaults unchanged |
| `wizard.status` | `boss wizard` / --status <run_id> | `wizard` | boss_wizard / action=status / catalog defaults unchanged |
| `wizard.stop` | `boss wizard` / --stop <run_id> | `wizard` | boss_wizard / action=stop / catalog defaults unchanged |
| `login` | `boss login` / registered leaf | `login` | — / catalog defaults unchanged |
| `logout` | `boss logout` / registered leaf | `logout` | — / catalog defaults unchanged |
| `status` | `boss status` / registered leaf | `status` | boss_status / catalog defaults unchanged |
| `platforms` | `boss platforms` / registered leaf | `platforms` | — / catalog defaults unchanged |
| `doctor` | `boss doctor` / registered leaf | `doctor` | boss_doctor / catalog defaults unchanged |
| `search` | `boss search` / registered leaf | `search` | boss_search / catalog defaults unchanged |
| `detail` | `boss detail` / registered leaf | `detail` | boss_detail / catalog defaults unchanged |
| `greet` | `boss greet` / registered leaf | `greet` | boss_greet / catalog defaults unchanged |
| `batch-greet` | `boss batch-greet` / registered leaf | `batch-greet` | boss_batch_greet / catalog defaults unchanged |
| `recommend` | `boss recommend` / registered leaf | `recommend` | boss_recommend / catalog defaults unchanged |
| `export` | `boss export` / registered leaf | `export` | boss_export / catalog defaults unchanged |
| `cities` | `boss cities` / registered leaf | `cities` | boss_cities / catalog defaults unchanged |
| `me` | `boss me` / registered leaf | `me` | boss_me / catalog defaults unchanged |
| `chat` | `boss chat` / registered leaf | `chat` | boss_chat / catalog defaults unchanged |
| `chatmsg` | `boss chatmsg` / registered leaf | `chatmsg` | boss_chatmsg / catalog defaults unchanged |
| `chat-summary` | `boss chat-summary` / registered leaf | `chat-summary` | boss_chat_summary / catalog defaults unchanged |
| `mark` | `boss mark` / registered leaf | `mark` | boss_mark / catalog defaults unchanged |
| `exchange` | `boss exchange` / registered leaf | `exchange` | boss_exchange / catalog defaults unchanged |
| `interviews` | `boss interviews` / registered leaf | `interviews` | boss_interviews / catalog defaults unchanged |
| `show` | `boss show` / registered leaf | `show` | boss_show / catalog defaults unchanged |
| `history` | `boss history` / registered leaf | `history` | boss_history / catalog defaults unchanged |
| `watch.add` | `boss watch add` / registered leaf | `watch` | boss_watch_add / catalog defaults unchanged |
| `watch.list` | `boss watch list` / registered leaf | `watch` | boss_watch_list / catalog defaults unchanged |
| `watch.remove` | `boss watch remove` / registered leaf | `watch` | boss_watch_remove / catalog defaults unchanged |
| `watch.run` | `boss watch run` / registered leaf | `watch` | boss_watch_run / catalog defaults unchanged |
| `pipeline` | `boss pipeline` / registered leaf | `pipeline` | boss_pipeline / catalog defaults unchanged |
| `follow-up` | `boss follow-up` / registered leaf | `follow-up` | boss_follow_up / catalog defaults unchanged |
| `apply` | `boss apply` / registered leaf | `apply` | boss_apply / catalog defaults unchanged |
| `shortlist.add` | `boss shortlist add` / registered leaf | `shortlist` | boss_shortlist_add / catalog defaults unchanged |
| `shortlist.list` | `boss shortlist list` / registered leaf | `shortlist` | boss_shortlist_list / catalog defaults unchanged |
| `shortlist.annotate` | `boss shortlist annotate` / registered leaf | `shortlist` | boss_shortlist_annotate / catalog defaults unchanged |
| `shortlist.compare` | `boss shortlist compare` / registered leaf | `shortlist` | boss_shortlist_compare / catalog defaults unchanged |
| `shortlist.remove` | `boss shortlist remove` / registered leaf | `shortlist` | boss_shortlist_remove / catalog defaults unchanged |
| `favorites.list` | `boss favorites list` / registered leaf | `favorites-list` | boss_favorites_list / catalog defaults unchanged |
| `favorites.sync` | `boss favorites sync` / registered leaf | `favorites-sync` | boss_favorites_sync / catalog defaults unchanged |
| `preset.add` | `boss preset add` / registered leaf | `preset` | boss_preset_add / catalog defaults unchanged |
| `preset.list` | `boss preset list` / registered leaf | `preset` | boss_preset_list / catalog defaults unchanged |
| `preset.remove` | `boss preset remove` / registered leaf | `preset` | boss_preset_remove / catalog defaults unchanged |
| `digest` | `boss digest` / registered leaf | `digest` | boss_digest / catalog defaults unchanged |
| `config.list` | `boss config list` / registered leaf | `config` | boss_config / action=list / CLI bare config → list; MCP action required |
| `config.get` | `boss config get` / registered leaf | `config` | boss_config / action=get / catalog defaults unchanged |
| `config.set` | `boss config set` / registered leaf | `config` | boss_config / action=set / catalog defaults unchanged |
| `config.reset` | `boss config reset` / registered leaf | `config` | boss_config / action=reset / catalog defaults unchanged |
| `clean` | `boss clean` / registered leaf | `clean` | boss_clean / catalog defaults unchanged |
| `crawl.configure` | `boss crawl configure` / registered leaf | `crawl.configure` | — / catalog defaults unchanged |
| `crawl.run` | `boss crawl run` / registered leaf | `crawl` | — / catalog defaults unchanged |
| `crawl.start` | `boss crawl start` / registered leaf | `crawl.start` | — / catalog defaults unchanged |
| `crawl.resume` | `boss crawl resume` / registered leaf | `crawl, crawl.resume; auth: crawl.resume` | — / catalog defaults unchanged |
| `crawl.status` | `boss crawl status` / registered leaf | `crawl.status` | boss_crawl_status / catalog defaults unchanged |
| `crawl.stop` | `boss crawl stop` / registered leaf | `crawl.stop` | — / catalog defaults unchanged |
| `crawl.results` | `boss crawl results` / registered leaf | `crawl.results` | boss_crawl_results / catalog defaults unchanged |
| `crawl.shortlist` | `boss crawl shortlist` / registered leaf | `crawl.shortlist` | boss_crawl_shortlist / catalog defaults unchanged |
| `resume.init` | `boss resume init` / registered leaf | `resume` | boss_resume_init / catalog defaults unchanged |
| `resume.list` | `boss resume list` / registered leaf | `resume` | boss_resume_list / catalog defaults unchanged |
| `resume.show` | `boss resume show` / registered leaf | `resume` | boss_resume_show / catalog defaults unchanged |
| `resume.edit` | `boss resume edit` / registered leaf | `resume` | boss_resume_edit / catalog defaults unchanged |
| `resume.delete` | `boss resume delete` / registered leaf | `resume` | boss_resume_delete / catalog defaults unchanged |
| `resume.export` | `boss resume export` / registered leaf | `resume` | boss_resume_export / catalog defaults unchanged |
| `resume.import` | `boss resume import` / registered leaf | `resume` | boss_resume_import / catalog defaults unchanged |
| `resume.clone` | `boss resume clone` / registered leaf | `resume` | boss_resume_clone / catalog defaults unchanged |
| `resume.diff` | `boss resume diff` / registered leaf | `resume` | boss_resume_diff / catalog defaults unchanged |
| `resume.link` | `boss resume link` / registered leaf | `resume` | boss_resume_link / catalog defaults unchanged |
| `resume.applications` | `boss resume applications` / registered leaf | `resume` | boss_resume_applications / catalog defaults unchanged |
| `ai.config` | `boss ai config` / registered leaf | `ai-config` | — / catalog defaults unchanged |
| `ai.analyze-jd` | `boss ai analyze-jd` / registered leaf | `ai-analyze-jd` | boss_ai_analyze_jd / catalog defaults unchanged |
| `ai.polish` | `boss ai polish` / registered leaf | `ai-polish` | — / catalog defaults unchanged |
| `ai.optimize` | `boss ai optimize` / registered leaf | `ai-optimize` | boss_ai_optimize / catalog defaults unchanged |
| `ai.suggest` | `boss ai suggest` / registered leaf | `ai-suggest` | boss_ai_suggest / catalog defaults unchanged |
| `ai.fit` | `boss ai fit` / registered leaf | `ai-fit` | boss_ai_fit / catalog defaults unchanged |
| `ai.reply` | `boss ai reply` / registered leaf | `ai-reply` | boss_ai_reply / catalog defaults unchanged |
| `ai.interview-prep` | `boss ai interview-prep` / registered leaf | `ai-interview-prep` | boss_ai_interview_prep / catalog defaults unchanged |
| `ai.chat-coach` | `boss ai chat-coach` / registered leaf | `ai-chat-coach` | boss_ai_chat_coach / catalog defaults unchanged |
| `ai.suggest-keywords` | `boss ai suggest-keywords` / registered leaf | `ai-suggest-keywords` | boss_ai_suggest_keywords / catalog defaults unchanged |
| `ai.resume-optimize` | `boss ai resume-optimize` / registered leaf | `ai-resume-optimize` | boss_ai_resume_optimize / catalog defaults unchanged |
| `ai.cover-letter` | `boss ai cover-letter` / registered leaf | `ai-cover-letter` | boss_ai_cover_letter / catalog defaults unchanged |
| `ai.local.status` | `boss ai local status` / registered leaf | `ai.local.status` | — / catalog defaults unchanged |
| `ai.local.configure` | `boss ai local configure` / registered leaf | `ai.local.configure` | — / catalog defaults unchanged |
| `ai.local.pull` | `boss ai local pull` / registered leaf | `ai.local.pull` | — / catalog defaults unchanged |
| `ai.local.import` | `boss ai local import` / registered leaf | `ai.local.import` | — / catalog defaults unchanged |
| `ai.local.smoke` | `boss ai local smoke` / registered leaf | `ai.local.smoke` | — / catalog defaults unchanged |
| `agent.run` | `boss agent run` / registered leaf | `agent.run` | boss_agent_run / catalog defaults unchanged |
| `agent.crawl` | `boss agent crawl` / registered leaf | `agent.crawl` | — / catalog defaults unchanged |
| `agent.train` | `boss agent train` / registered leaf | `agent.train` | boss_agent_train / catalog defaults unchanged |
| `agent.review.list` | `boss agent review list` / registered leaf | `agent.review.list` | boss_agent_review / catalog defaults unchanged |
| `agent.review.approve` | `boss agent review approve` / registered leaf | `agent.review.approve` | boss_agent_review_approve / catalog defaults unchanged |
| `agent.review.reject` | `boss agent review reject` / registered leaf | `agent.review.reject` | boss_agent_review_reject / catalog defaults unchanged |
| `agent.pending.list` | `boss agent pending list` / registered leaf | `agent.pending.list` | boss_agent_pending / catalog defaults unchanged |
| `agent.history` | `boss agent history` | `agent.history` | boss_agent_history |
| `agent.stats` | `boss agent stats` / registered leaf | `agent.stats` | boss_agent_stats / catalog defaults unchanged |
| `agent.control` | `boss agent control` / registered leaf | `agent.control` | — / catalog defaults unchanged |
| `agent.stop` | `boss agent stop` / registered leaf | `agent.stop` | boss_agent_stop / catalog defaults unchanged |
| `stats` | `boss stats` / registered leaf | `stats` | boss_stats / catalog defaults unchanged |
| `hr.whoami` | `boss hr whoami` / registered leaf | `recruiter-whoami` | boss_hr_whoami / catalog defaults unchanged |
| `hr.applications` | `boss hr applications` / registered leaf | `recruiter-applications` | boss_hr_applications / catalog defaults unchanged |
| `hr.resume.show` | `boss hr resume` / complete parse; no consumed --exchange | `recruiter-resume` | boss_hr_resume / catalog defaults unchanged |
| `hr.resume.exchange` | `boss hr resume` / --exchange + --friend-id | `recruiter-resume` | boss_hr_exchange / type=phone |
| `hr.chat` | `boss hr chat` / registered leaf | `recruiter-chat` | boss_hr_chat / catalog defaults unchanged |
| `hr.chatmsg` | `boss hr chatmsg` / registered leaf | `recruiter-chatmsg` | boss_hr_chatmsg / catalog defaults unchanged |
| `hr.last-messages` | `boss hr last-messages` / registered leaf | `recruiter-last-messages` | boss_hr_last_messages / catalog defaults unchanged |
| `hr.jobs.list` | `boss hr jobs list` / registered leaf | `recruiter-jobs-list` | boss_hr_jobs / action=list / MCP action defaults to list |
| `hr.jobs.offline` | `boss hr jobs offline` / registered leaf | `recruiter-jobs-offline` | boss_hr_jobs / action=offline / catalog defaults unchanged |
| `hr.jobs.online` | `boss hr jobs online` / registered leaf | `recruiter-jobs-online` | boss_hr_jobs / action=online / catalog defaults unchanged |
| `hr.jobs.detail` | `boss hr jobs detail` / registered leaf | `recruiter-jobs-detail` | boss_hr_jobs_detail / catalog defaults unchanged |
| `hr.candidates` | `boss hr candidates` / registered leaf | `recruiter-candidates` | boss_hr_candidates / catalog defaults unchanged |
| `hr.reply` | `boss hr reply` / registered leaf | `recruiter-reply` | boss_hr_reply / catalog defaults unchanged |
| `hr.request-resume` | `boss hr request-resume` / registered leaf | `recruiter-request-resume` | boss_hr_request_resume / catalog defaults unchanged |
| `hr.accept-resume` | `boss hr accept-resume` / registered leaf | `dynamic helper (not statically resolved); auth: recruiter-accept-resume` | boss_hr_accept_resume / catalog defaults unchanged |
| `hr.download-resume` | `boss hr download-resume` / registered leaf | `dynamic helper (not statically resolved); auth: recruiter-download-resume` | boss_hr_download_resume / catalog defaults unchanged |
| `hr.recommendations` | `boss hr recommendations` / registered leaf | `recruiter-recommendations` | boss_hr_recommendations / catalog defaults unchanged |
| `hr.greet` | `boss hr greet` / registered leaf | `recruiter-greet` | boss_hr_greet / catalog defaults unchanged |
| `hr.collect` | `boss hr collect` / registered leaf | `recruiter-collect` | boss_hr_collect / catalog defaults unchanged |
| `hr.location` | `boss hr location` / registered leaf | `recruiter-location` | boss_hr_location / catalog defaults unchanged |

## Safety and verification boundaries

Internal recruiter keys, authentication/compliance/tool_policy, role/effect/approval/stop/budget/replay and recovery commands keep their existing evidence. `.show` does not imply read-only. Names never determine retries, permissions or uncertainty. Fallback retains only already-present strict boolean outcome_unknown/replay_safe/request_sent; final ok/exit/is_error agree. No evidence means no invented unknown marker.

Compare tree/parameters/tools with independently frozen expectations; new callbacks/custom-parser metadata trigger review. The AST guard freezes internal keys only; identity and real-exit tests guard wire values. Offline tests do not replace platform success, independent integration review or release verification. Eval/scenario/verify_release format versions remain distinct from the envelope; historical results stay unchanged.

### Desktop host release checks (boss-cli)

Backend fixtures passing does not establish desktop host compatibility. Before releasing the next major, feed offline process fixtures (fixed exit status, stdout, and stderr; no login or platform access) through the actual boss-cli CLI adapter and result handling entry points. Record the version or commit and results for both repositories in the release verification record.

| Case | Pass condition |
| --- | --- |
| Two different operations under the same command group both return the 3.x `config` identifier (`schema_version=1.0`) | Each result stays associated with its original invocation; the shared legacy identifier must not drive dispatch. |
| Next-major success, MCP argument rejection, and nested subprocess failure | Select the parser by envelope version first. Use the same identifier for the same operation when it can be determined. An unsupported version must not lead to a follow-on write. |
| A write returns an unknown outcome (or exits nonzero with invalid stdout) | Preserve reconciliation guidance when available. The host neither replays automatically nor presents the result as a confirmed failure or an unsent request. |
