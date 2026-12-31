# Agent Quickstart

面向 AI Agent 的最短上手路径：先识别能力，再通过细粒度命令或 `boss wizard --input-json` 执行候选者、招聘者和长任务 workflow。

历史 `assisted` / `research` 配置均开放全部已实现能力。Agent 必须调用 `boss schema`，按 role、platform、availability 和 goal catalog 路由；平台未实现分支返回 `NOT_SUPPORTED`。

## 1) 安装与环境准备

推荐使用 `uv` 安装，也可按需选用 `pipx install boss-agent-cli` 或 `pip install boss-agent-cli`。

```bash
uv tool install boss-agent-cli
```

先离线读取能力，无需登录或浏览器。

```bash
boss schema --format native
boss --json platforms
```

确认两个信封都包含 `"ok": true`，第一条的 `data.commands` 包含命令目录，第二条的 `data.default` 为 `zhipin`。MCP 客户端可调用 `boss_schema` 并传入 `{"format":"native"}` 获取相同的能力目录。

如需诊断，运行一次 `boss doctor`。它默认检查站点连通性，内核缺失时会给出安装命令。信封成功仅代表诊断已执行，请查看 `data.summary` 和 `data.checks` 判断状态。

需要认证时，由操作者在自己的终端登录。用 `boss status` 检查本地会话，仅在需要在线只读验证时使用 `boss status --live`。

```bash
boss login
boss status
```

如果你不是直接在终端里手动跑命令，而是准备把它接进 Agent 宿主，先看 [Agent Host Examples](agent-hosts.md) 选择对应接入模板。

## 2) 三步跑通 Agent workflow

```bash
# Step 1: 拉取自描述能力
boss schema

# Step 2: 搜索并定位目标职位
boss search "Golang" --city 广州 --welfare "双休,五险一金"
# 复杂筛选可复用用户在网页上选好的 URL
boss search --url 'https://www.zhipin.com/web/geek/jobs?query=Golang&city=101280100&experience=104,105'

# Step 3: 查看详情并整理本地候选池
boss detail <security_id>
boss shortlist add <security_id> <job_id>
```

也可一次提交共享 workflow，并用返回的 `run_id` 查询或恢复：

```bash
boss --json wizard --input-json '{"role":"candidate","platform":"zhipin","goal":"job_search","inputs":{"query":"Golang","welfare_conditions":["双休"]}}'
boss --json wizard --status <run_id>
boss --json wizard --resume <run_id>
```

解析约定：
- `stdout` 只读 JSON 信封
- `ok=true` 代表成功，`ok=false` 时读取 `error.code` 与 `error.recovery_action`
- `boss schema` 除了返回 `supported_platforms` / `supported_recruiter_platforms`，还会给每个命令附带 `availability`，可直接按 `role/platform` 做工具路由
- 只能通过 MCP 接入时，调用只读工具 `boss_schema`（参数 `format`）读取同一份能力真源，无需另开 CLI
- `boss show <#>` 的编号绑定最近一次 `search` / `recommend` 的快照，`data.index_snapshot` 给出 `source` / `page` / `count` / `saved_at`；`search` / `recommend` 的 `pagination.index_snapshot` 返回同一份快照身份，可直接与 `show` 的字段比对。重跑搜索或翻页后旧编号会指向新结果，必须重新定位

### Agent 授权边界

默认只做搜岗、读取详情、管理本地候选池、导出本地报告和基于已确认事实的草稿。不得因用户泛泛表示“想找工作”就调用 `boss apply`、`boss greet`、`boss batch-greet` 或任何平台写操作。

只有用户在当前对话点名具体岗位，并在点击前再次确认时，才可执行一次沟通或投递。每次外部动作后必须读取平台明确结果，再询问是否继续下一个；不得建立外发队列、无人值守批量操作、复用同一话术或重试结果不明的写操作。遇到 `ACCOUNT_RISK`、`ENVIRONMENT_RISK`、验证码/安全页或限流时，保存 checkpoint 并停止，不得绕过平台控制。

### 候选人 crawl 编排

安装 `pip install "boss-agent-cli[crawl]"`（或 `uv tool install "boss-agent-cli[crawl]"`；源码仓库内为 `uv sync --extra crawl`） 后，crawl 只使用 `<data-dir>/crawl/chrome-profile` 独立 profile。可用细粒度 CLI 创建任务，再使用 MCP 读取或本地导入已有任务；也可通过 `boss_wizard` 直接推进共享 crawl workflow：

```text
boss crawl start <query> --city <city> --pages <n>
→ 得到 run_id
→ boss_crawl_status(run_id)
→ boss_crawl_results(run_id)
→ boss_crawl_shortlist(run_id, all=true)
→ boss_ai_fit(resume)
```

CLI 中，`boss agent crawl --run-id <run_id> --resume <简历名>` 只处理已完成任务并完成 shortlist 与 ai fit。使用 `--query` 和 `--city` 可新开真实采集：

```bash
boss agent crawl --query "AI 工程师" --city 杭州 --pages 3 --with-detail --resume <简历名>
```

默认不注入 Hook。只有拥有相应授权时，才可在 CLI 显式传 `--hook-profile screenshot-full --hook-dir <含 SHA256SUMS 的目录>`；项目不随包发布第三方脚本。需要立即终止时执行 `boss crawl stop <run_id>`。停止生效后按只读的 `boss crawl status <run_id>` 核对；`crawl resume` 会先清除停止标记，只能由操作者显式决定，前台 `run` / `resume` 与 `agent crawl` 的恢复指引也不会把它列为机器执行步骤。当 `crawl_status` 返回 `risk_stopped` 时，同 `data_dir` 的风险锁会在浏览器构造前阻断所有新采集和恢复；保留 `run_id`，由用户确认官方目标业务页恢复后执行 `boss clean --risk-lock`，再显式 `boss crawl resume <run_id>`。恢复步骤属于 `operator_actions`，Agent 不自行清锁。`budget_stopped` 需处理预算后恢复；两者均不应重新建任务或循环重试。`throttle_stopped` 是本地共享请求预算等待超时（不是任务预算耗尽），等待后用 `crawl resume` 从断点继续。本地状态、结果和导入仍可用。

同一 `run_id` 同时只允许一个执行器：另一次 `crawl start` / `crawl resume` / wizard 采集步骤还在执行时，后到者返回 `CRAWL_BUSY`，不发出请求、不推进断点，也不清除停止请求。按 `hints.next_actions` 查 `boss crawl status <run_id>`，等当前执行结束后再恢复；不要并发恢复同一个 `run_id`，也不要为了让位去 `--stop` 一次正常的执行。`status` / `results` / `stop` 不受影响，不同 `run_id` 互不阻塞；执行进程异常退出后执行权由操作系统自动释放，无须清理锁文件。

### 招聘者 workflow

招聘者命令覆盖候选人搜索、投递申请、简历、聊天、联系方式交换、消息回复和职位管理：

```bash
# Step 1: 同样先做能力发现
boss schema

# Step 2: 搜索候选人、查看沟通并管理职位
boss hr candidates "Python" --city 101010100
boss hr chat --page 1
boss hr jobs list
```

建议做法：
- 先把 `boss schema` 里的 `hr` 命令组当作招聘者能力真源
- `boss hr <subcommand>` 会自动切到 recruiter 角色，不需要额外推断 `--role`
- 求职者与招聘者两端都遵守同一套 `stdout JSON / stderr 日志` 契约
- 当前 `hr` 与招聘者侧 `agent` 自动化只支持 `zhipin-recruiter`
- 平台返回 `ACCOUNT_RISK`、`RATE_LIMITED` 或 `ENVIRONMENT_RISK` 时停止当前批次，按 `error.recovery_action` 处理，不要无界换通道重试

## 3) 失败恢复与排障

推荐顺序：

```bash
boss doctor
boss logout
boss login
boss status
```

常见恢复动作：
- `AUTH_REQUIRED` / `AUTH_EXPIRED` / `TOKEN_REFRESH_FAILED`：重新执行 `boss login`
- `ACCOUNT_RISK` / `ENVIRONMENT_RISK`：停止自动化访问并锁存本地状态；code `31`（IP/环境限制）/ `32`（账号限制）/ `35` / `36`、环境类或含糊的 code `37`、HTTP 403 和官方 `403.html` 访问受限页及 `verify.html` / `security.html` 都进入停止分支，`error.details.risk_lock` 保留原始原因、可用业务码和 `explicit_resume_required`
- `ENVIRONMENT_RISK_LOCKED`：历史环境锁尚未显式解除，请求未发出；令牌变化、httpx / headless / CDP 通道切换与 `login --ignore-risk-lock` 都不放行。由用户在原会话的官方目标业务页确认恢复，执行 `boss clean --risk-lock` 后显式恢复任务；主页正常不代表目标页恢复，本地清锁不代表平台解封，再次命中风险立即重锁。Agent 不应自行清锁
- 访问受限页的恢复时间只作平台提示，不自动刷新或清锁；移动端可用不能代替网页目标页验收
- code `37` 只有凭据语义和明确过期/登录失效语义同时存在时才允许有限刷新；裸 `token` / `stoken`、非法或安全验证文案均停止，安全验证和环境异常优先于过期文案
- `wt2` 存在但 `stoken` 缺失：通常为部分登录态；使用 Chrome CDP 远程调试端口后运行 `boss login --cdp`，或重新执行 `boss login`
- `RATE_LIMITED`：已声明可重放的读取可有限冷却；写操作先核对是否生效
- `REQUEST_BUDGET_EXHAUSTED`：共享执行锁、60 秒预算或冷却超出本次等待时限，本次操作未发出；保留 checkpoint，检查并发与 `retry_after_seconds` 后显式恢复，不自动重试或清锁。同 `data_dir` 默认共享，可用 `request_budget_dir` 显式分组；见 [共享预算配置](commands.md#共享请求预算与冷却)。写后确认中断仍为 `ACTION_UNCONFIRMED`，先核对结果
- `NOT_SUPPORTED`：切换 schema catalog 中支持该 goal 的平台或 workflow
- `BROWSER_KERNEL_MISSING`：patchright 所需 Chromium 修订版未安装（`search` / `detail` / `greet` / `chat` / `me` / `wizard` 等启动浏览器的命令，以及 `resume export --format pdf` 都会返回此码）。这是确定性失败，重试与 `--resume` 都不会成功；按 `recovery_action` 执行内核安装命令（信封给的是运行 boss 的解释器 + `-m patchright install chromium`，在 `uv tool install` 环境里也能直接执行），再用 `hints.next_actions` 里本次数据目录的 `boss doctor` 核对已安装版本
- `BROWSER_START_FAILED`：本地浏览器或系统依赖启动失败（非内核缺失，如缺共享库、无执行权限或启动器立即退出），请求未发出。不要自动重试：先运行 `boss doctor` 检查浏览器内核与系统依赖，按 `error.details.cause` 修复后手动重新执行
- 结果未知的写操作：CLI 与 MCP 信封的 `error.details` 都带 `replay_safe`；为 `false`（或 `outcome_unknown=true`）时动作可能已生效，先核对平台实际状态，禁止自动重试。读取被中断时 `replay_safe=true`，可按通道规则重试。`ACTION_UNCONFIRMED`、`GREET_RESULT_UNKNOWN`、`LOCATION_RESULT_UNKNOWN`、`RESUME_ACCEPT_RESULT_UNKNOWN` 由错误码登记表统一补 `replay_safe: false` 与 `outcome_unknown: true`；只有 `request_sent=false` 且 `outcome_unknown=false` 都以严格布尔值明确证明请求未发送时，MCP 才接受这些登记为不可重放错误的上下文覆盖 `replay_safe=true`。`LOCAL_STATE_WRITE_FAILED` 覆盖已确认成功、已证明未发出或平台明确拒绝、以及结果未知三类路径：登记表只统一补 `replay_safe: false`，具体路径在 `error.details` 中给出 `outcome_unknown`、`request_sent`、`sent` / `applied` / `greeted` 等精确证据；已确认成功不要重发，已证明未发出或明确拒绝按 `recovery_action` 的定向清理指引处理，`outcome_unknown=true` 时先在官方页面核对；`UNKNOWN` 表示平台响应无法识别，同样禁止自动重试（浏览器通道对写请求拿到非 JSON 响应时直接归为 `ACTION_UNCONFIRMED`）。即使命令只带回 `sent: null` / `accepted: null` 也以这两个字段为准
- `ACTION_UNCONFIRMED`：先核对已发出的写操作；求职者用 `boss chat` 查招呼、`boss me --section deliver` 查投递，招聘者用 `boss hr chatmsg <friend_id>` 查会话。直接使用信封的 `hints.next_actions` 可保留本次数据目录；禁止自动重发。wizard 的写步骤在请求发出前就把这条记录落在步骤上：执行进程在结果确认前被终止，`--resume` 不会重放该步骤，而是返回同一错误码与 `recovery_action` 里的核对命令（该失败走 `error` 信封、不带 `hints`）
- `UNKNOWN`：平台返回了未识别的错误。写操作的响应无法证明动作没有发生，按上面「结果未知的写操作」处理；不要因为它不是 `ACTION_UNCONFIRMED` 就当成网络抖动重试。`batch-greet` 与 `boss wizard` 也会就地停批，不会自动重发
- `WORKFLOW_TIMEOUT`：正常 wizard 超时保留 `run_id`，调整超时后显式 `boss wizard --resume <run_id>`；若 MCP 返回 `outcome_unknown=true`，先核对未确认的动作，禁止直接重试
- `WORKFLOW_BUSY`：同一 `run_id` 同时只允许一次执行；另一次调用（另一个终端、Agent 或 MCP 调用）还在执行时，本次调用不执行任何步骤、不改动 checkpoint。按 `hints.next_actions` 用 `boss wizard --status <run_id>` 查看进度，等它结束后再恢复；不要并发恢复同一个 `run_id`，也不要为了让位去 `--stop` 一次正常的执行。`--status` 与 `--stop` 不受影响，不同 `run_id` 互不阻塞；执行进程异常退出后执行权自动归还，无须清理
- `CRAWL_BUSY`：同一 crawl `run_id` 同时只允许一次执行；另一次 `crawl start` / `crawl resume` / wizard 采集步骤还在执行时，本次调用不发出请求、不推进断点、也不清除停止请求。按 `hints.next_actions` 用 `boss crawl status <run_id>` 查看进度，等它结束后再恢复；不要并发恢复同一个 `run_id`，也不要为了让位去 `--stop` 一次正常的执行。`status` / `results` / `stop` 不受影响，不同 `run_id` 互不阻塞；执行进程异常退出后执行权由操作系统自动释放，无须清理锁文件
- `CRAWL_UNAVAILABLE`：采集运行环境不可用，最常见的是默认安装没有带 `crawl` 可选依赖。入口在创建任务、启动后台进程之前就返回它，重试或恢复不会改变结果；按 `error.recovery_action` 安装 `boss-agent-cli[crawl]` 后重新执行原命令。
- `INVALID_PARAM`：校正参数（城市、福利、页码等）；MCP 侧还包括未知工具名、不符合 `inputSchema` 声明类型的参数（例如把 `dry_run` 传成字符串 `"true"`；数组参数按 `items.type` 逐元素校验，错误带下标，如 `add_tags[1] 应为 string，收到 bool`），以及 `inputSchema.properties` 之外的未知参数（工具的 schema 已声明顶层 `additionalProperties: false`）。枚举参数（`format` / `sort` / `from_who` / `section` / `detail_status` / `status` / `tone` / `lang` / `type`）传显式空串会原样到达 CLI，得到带可选值列表的取值诊断，不会静默落回默认值；任意已声明参数传 `null` 与不传等价（入口在类型检查与参数映射之前剔除 `null` 值），必填参数传 `null` 按缺参返回 `INVALID_PARAM`。`boss_wizard.action` 的非法值（如 `resum`、`STOP`、空串）同样在进入 CLI 前被拒绝并列出 `run / resume / status / stop`，不会静默新建一次 workflow run；只有缺省或 `null` 才落回默认的 `run`
- MCP 入口也会在启动 `boss` 子进程前执行 `tools/list` 公布的 JSON Schema 条件约束，包括 `anyOf`、`oneOf`、`not`、`if` / `then` / `else` 与 `allOf`；例如搜索缺少 `query` / `url` / `preset`、或 `agent run` 请求在 `resume=true` 时仍设置 `dry_run=true`，都会返回 `INVALID_PARAM`，不会启动 CLI。
- `CONFIG_INVALID`：本地配置（`config.json` / AI 配置）损坏或取值类型、枚举非法，命令在发起平台请求前停止。先按 `recovery_action` 用 `boss config reset <项>` / `boss ai config` / `boss ai local configure` 修复，再重新执行；修复前原样重跑会复现，`boss wizard` 也不会自动重试同一步

缺少或写错子命令时，`hints.next_actions` 会列出各子命令的帮助命令（例如 `boss resume init --help`）。先读取帮助，再按目标与必填参数执行具体动作。

MCP 工具的查询、预设名与消息按字面传入，`-draft`、`--help`、`--` 都可作为文本值。直接使用 CLI 时，把选项放在 `--` 前、位置参数放在其后，例如 `boss preset add --city 北京 -- -draft -synthetic`。

## 4) 工具协议直出

招聘者自动化的停止状态不会被普通 `agent run` 清除。操作者在原浏览器完成官方验证、核对受阻页面及未确认动作后，可明确调用 `boss --role recruiter agent run --resume`；MCP `boss_agent_run.resume=true` 同样需要该明确恢复指令。恢复复用已确认动作的防重记录。

不同 Agent host 需要不同形态的工具定义，`boss schema --format` 一次产出：

```bash
boss schema --format openai-tools     # OpenAI Functions / Tools API
boss schema --format anthropic-tools  # Claude Tool Use API
boss schema --format mcp-tools        # Model Context Protocol Tools
```

三个工具格式均来自运行时共享的 92 个 MCP 工具目录，名称与输入参数保持一致；原生格式继续按 39 个顶层命令描述 CLI。

每个 MCP 工具声明相同的七键信封 `outputSchema`；`tools/call` 同时返回旧版兼容的 `content[0].text` 和可直接消费的 `structuredContent`。`boss schema --format mcp-tools` 与运行时 `tools/list` 使用同一份 `outputSchema`。

高价值「易混对」工具（只读查询 vs 写操作、需确认的写、record-only 建议等）的描述末尾附带可选的 `usage` 选择指引（【适用范围】/【何时使用】/【何时避免】/【替代方案】）；三种工具格式导出与运行时 `tools/list` 共用指引来源，native schema 不承载本批提示。其余工具描述不变，语义与覆盖范围见 [工具选择指引](tool-usage-metadata.md)。

输出可直接喂给对应 host，无需手写适配。

延伸阅读：
- [Agent Host Examples](agent-hosts.md)
- [Capability Matrix](capability-matrix.md)

## 5) Agent 输出约定（注意力预算）

本节是文档约定，不改变任何命令的运行时行为。目标只有一个：让一次输出尽量少占用宿主 Agent 与真人的注意力——信封里只放真正需要被读、被执行的内容，其余留给人。以下四条与 `src/boss_agent_cli/display.py` 的 hints 生成逻辑一一对应，可直接对照实现。

本节只约定「放多少」；具体措辞——哪些词可以出现在用户面前、`error.message` 与 `recovery_action` 该怎么写——见 [面向用户文案原则](copy-guidelines.md)。

### 5.1 下一步只给一个，且只在需要行动时出现

`hints.next_actions` 是给宿主 Agent 直接执行的通道，只在「Agent 必须行动，或能用上这条结果」时才出现；一次只给一个最直接的下一步，不堆砌候选。面向真人的自然语言说明走 `hints.operator_actions`，TTY 下只渲染后者，避免给每条命令的输出加噪音。

例子：`CONTACT_NOT_FOUND` 是确定性结果，信封的 `next_actions` 只给一条刷新沟通列表的命令（求职者 `boss chat`、招聘者 `boss hr chatmsg <friend_id>`），而不是让 Agent 重放原命令或列出多条备选，见 `platform_error_contract`；`executable_next_actions` 还会把非命令的自然语言从 `next_actions` 里剔除，只保留可直接执行的命令。

### 5.2 错误先说「现在该做什么」，再给原因

`ok=false` 的信封把「下一步动作」放在前面、原因放在后面；`recoverable=false` 的错误不要让 Agent 重试。

例子：结果未知的写操作返回 `ACTION_UNCONFIRMED`，信封 message 以「动作可能已生效：先用 `boss chat` / `boss hr chatmsg <friend_id>` 核对平台记录，不要自动重试」开头——先给核对动作，再隐含原因；它由错误码登记表统一补 `recoverable=false` 与 `replay_safe=false`，所以 Agent 不能自动重发，见 `unconfirmed_write_contract_for_ctx`。

### 5.3 长流程按影响停止，不按努力停止

`crawl` 与招聘自动化这类长流程的停止语义是「命中风险即停并保存断点」，而不是「多试几次直到成功」。命中风险码就停止当前 workflow、保存 checkpoint，不做无界重试；恢复由真人显式决定。

例子：`crawl` 执行器命中风险时把任务落成 `risk_stopped`，checkpoint 保存 `next_page` 与 `resume_command`（`src/boss_agent_cli/crawler/service.py`），同 `data_dir` 的风险锁会在浏览器构造前阻断新采集与恢复；清锁与恢复属于 `operator_actions`，Agent 不自行清锁。`budget_stopped` 处理完预算再恢复，`throttle_stopped` 等待后用 `boss crawl resume <run_id>` 从断点继续——三者都不重新建任务、不循环重试。

### 5.4 建议类输出默认只记录，不自动执行写动作

record-only：AI 建议、匹配、诊断这类输出默认只产信封、只记录，不自动触发任何平台写操作；是否落地由真人确认。

例子：`boss ai suggest` 与 `boss ai polish` 的职责就是「仅建议，不修改简历」（`src/boss_agent_cli/commands/ai_cmd.py` 命令说明），返回的 `next_actions` 指向本地命令（如 `boss ai optimize` / `boss resume show`）而非 `boss apply` / `boss greet`；结合上面的 [Agent 授权边界](#agent-授权边界)，泛泛的「想找工作」不会触发任何平台写操作。

### 5.5 报告结论时标注证据等级

向用户汇报能力或修复时，先说明结论依据到哪一级：源码检查、离线单测 / fixture、CLI 信封断言、TTY 渲染观察、真实账号只读验证、经用户确认的写操作。低一级证据不能表述为高一级结论；例如离线 mock 通过只说明契约路径成立，不代表真实平台已验证。写操作还需按 `replay_safe` / `outcome_unknown` 说明结果是否确定；未验证的能力直说未验证。
