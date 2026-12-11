# 信封 command 迁移契约（3.x → 4.0）

> 适用版本：后端 4.0.0，信封 2.0。[发行说明与升级顺序](../releases/4.0.0.md)
> [命令参考](../commands.md) · [ADR0004](../adr/0004-envelope-and-error-contract.md) · [English](envelope-command-migration.en.md)

## 协议与真源

七键不变：`{ok, schema_version, command, data, pagination, error, hints}`。本源码统一产出 `schema_version="2.0"`；package 4.0.0 与协议同时迁移，不提供 3.x/2.0 混搭、双值 command 或运行时切换开关。发行版按自己的信封版本消费，不改写历史记录。

`command` 只标识操作：从真实 Click 注册对象生成，点号分层，段内连字符保留，招聘者根为 `hr`。`chat-summary` 等单段能力不拆分。操作标识不是新的 CLI 拼写、schema 命令或 MCP 工具名。只有失败可用最深确定 namespace；`boss` 和 `mcp` 是入口诊断根，namespace/diagnostic 不可成功。

低层 `make_parser(ctx).parse_args(copy_args)` 仅取路由证据，不执行类型转换、默认值工厂、参数或业务 callback。正常 Click 校验仍权威；根参数拒绝为 `boss`，深层拒绝为最深确定路径，已选叶子的业务初始化错误保留叶子。help/version/TTY/sysexits 沿用既有行为。最外层 ContextVar scope 覆盖异常和输出并复位；`ctx.invoke` 只有已注册 Command 才建子 scope，普通 callable 保留外层身份。裸 config 与真实 list callback 共用默认目标对象。

## 分支与拒绝点

| 调用证据 | command |
|---|---|
| `config get` 缺 key；`hr jobs list --page` 缺值 | `config.get`；`hr.jobs.list` |
| 根未知选项/根参数类型错误，后有 hr token | `boss`，不能越过拒绝点 |
| 唯一 wizard selector，即使缺值 | 对应 `wizard.run/resume/status/stop` |
| 两个不同 selector，含 status 已消费、resume 缺值 | `wizard` |
| `wizard --resume --stop` | `wizard.resume`，stop 是 resume 的值 |
| 同一 selector 重复 | Click 最后值规则，不新增拒绝 |
| 裸 boss / wizard 尚未选择动作 | `wizard`；每轮交互选定后切 scope，回菜单复位 |
| hr resume 完整解析，未消费 exchange | `hr.resume.show` |
| hr resume 缺普通选项值，未消费 exchange | `hr.resume` |
| 已消费 exchange 后另一选项缺值 | `hr.resume.exchange` |
| exchange token 被位置参数/security-id 消费 | `hr.resume.show` |
| `--exchange=false` 被拒绝 | `hr.resume`，不视为 false |

## 输出 helper 与 MCP 边界

输出层在脱敏/dump 前固定身份：显式已校验 `identity` 优先，其次 scope；旧 `command` 实参仍是内部 policy key，不用于反推 wire。直接 Python success helper 无操作身份或使用 namespace 时返回 `INTERNAL_ERROR`；无身份 error helper 用诊断根，保留原错误分类、recoverable、脱敏恢复和安全证据。高层 Python 业务 API 不因此重构。直接 helper 调用方应经 `cli_operation.identity_for_name` 校验并传 identity，或使用 `operation_scope`。

MCP 同一 dispatcher 形成惰性 `InvocationPlan(route_tokens, render_tail)`，`_build_args` 兼容接口保留；真实 prefix 只声明一次，required/action/null/default/KeyError/ValueError 和 unknown-key 校验优先级不变。缺/非法 config action 为 `config`；合法 get 缺 key 为 `config.get`；hr_jobs 默认 list；wizard 无 run_id 默认 run，有非空 run_id 缺 action 为 `wizard` 和原 INVALID_PARAM；status 缺 run_id 仍 `wizard.status`。工具诊断放 `error.details.tool`。

实际 launch argv（含宿主全局参数和 wizard timeout 注入）是权威。有效叶子 spawn 失败保留叶子及原未派发语义。正常 child 只接受 2.0 和合法身份，受支持 child 原样透传；旧/未知正常 child 沿 CLI_ERROR 保守失败，已运行写操作按原 may_write 报未知且不重发。ACCOUNT_RISK/ENVIRONMENT_RISK 先于版本/身份拒绝，始终停止。仅版本和身份匹配时透传恢复指引和断点；不匹配时只采用已登记的风险码，以服务端指引生成新信封，不关联子进程的断点、数据或重放标记。无额外版本探针或网络请求。

## 历史迁移映射

下表来自冻结基线的注册树、静态出口和 MCP argv/action 库存，不把静态来源当作全部业务出口运行证明。动态 helper 旧值不伪装成静态确值。默认字段仅标关键分歧；其余默认/参数以工具目录和命令参考为准，迁移不修改它们。

旧 `config`、`resume`、`shortlist`、`watch`、`preset`、`wizard`、`recruiter-resume` 为一对多；仅凭旧信封无法还原动作。请求侧 argv/tool/action 必须一起升级；MCP 工具与操作也不是一对一。不要原地重写历史记录。

| 操作 | CLI 路径/判别 | 历史静态值/边界 | MCP tool/action/default |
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

## 安全与验证边界

内部 `recruiter-*`、认证/compliance/tool_policy、role/effect/approval/stop/budget/replay 与恢复命令保持既有判定。`.show` 不表示只读；不由名字判断重试、权限或结果未知。fallback 仅保留类型严格为 boolean 的既有 `outcome_unknown/replay_safe/request_sent`，最终 ok/exit/is_error 一致；无证据不补未知标记。

树/参数/工具与独立冻结预期对照，新增参数 callback 或自定义 parser metadata 触发复核。静态 AST 守卫仅冻结内部 key；最终 wire 由身份/真实出口专项验证。离线测试不能代替真实平台成功、独立集成审阅或发行验证。eval/scenario/verify_release 自身格式版本与信封版本分开，历史结果不改写。

### 桌面宿主发布验收（boss-cli）

后端通过自己的 fixture 不代表桌面工作台已兼容。发布新 major 前，在 boss-cli 的真实 CLI 适配器和结果处理入口注入离线进程 fixture（固定退出码、stdout、stderr；不登录、不访问平台），在两个仓库的发布验证记录中保留各自的版本或提交和执行结果。

| 用例 | 通过条件 |
| --- | --- |
| 同一命令组的两次不同操作都返回 3.x 的 `config`（`schema_version=1.0`） | 两次结果仍关联各自的原始调用，不能靠共享的旧标识分派。 |
| 新 major 的成功、MCP 参数拒绝、深层子进程失败 | 先按信封版本选解析器；同一可判定操作使用同一标识；不兼容版本不能继续执行后续写操作。 |
| 写操作返回结果未知（以及非零退出且 stdout 无法解析） | 能保留后端核对提示时保留；工作台不自动重放，也不把结果显示为确定失败或未发送。 |
