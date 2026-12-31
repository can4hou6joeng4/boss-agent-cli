# 命令参考

> 能力真源是 `boss schema`（机器可读的完整自描述：命令、参数、平台支持与错误码）。
> 本页是面向人类的速查表；当两者不一致时，以 `boss schema` 实际输出为准。
> 英文版见 [commands.en.md](commands.en.md)。

```bash
boss schema                            # 完整能力 JSON（Agent 首先调用）
boss schema --format openai-tools      # 导出 OpenAI Functions / Tools 定义
boss schema --format anthropic-tools   # 导出 Claude Tool Use 定义
boss schema --format mcp-tools         # 导出 Model Context Protocol Tools 定义
boss <命令> --help                      # 查看单个命令选项
```

兼容配置：`boss config set operating_mode assisted|research`。两种模式均可调用全部已实现能力；schema 仍提供风险和数据分类，平台缺失能力返回 `NOT_SUPPORTED`。

## 目录

- [命令还是 wizard](#命令还是-wizard)
- [基础操作](#基础操作)
- [职位搜索](#职位搜索)
- [可恢复批量采集](#可恢复批量采集)
- [求职动作](#求职动作)
- [沟通跟进](#沟通跟进)
- [流水线监控](#流水线监控)
- [招聘者模式](#招聘者模式)
- [简历与 AI](#简历与-ai)
- [系统管理](#系统管理)
- [搜索筛选参数详解](#搜索筛选参数详解)

## 命令还是 wizard

顶层命令和 `boss wizard` 是两套并行的能力面，分工写在 `boss schema` 的 `conventions.command_vs_wizard`：

- **单次、无状态的能力调用** → 顶层命令（`boss search` / `boss detail` / `boss greet` …）
- **需要跨步骤状态、可恢复、或中途要把指引递给真人** → `boss wizard`（goal 取值见 `wizard_catalog`）

信封的 `hints` 同样按受众分成两条通道（`conventions.hints`）：

| 字段 | 受众 | 形式 |
|------|------|------|
| `hints.next_actions` | AI Agent | `boss xxx` 命令，Agent 直接执行 |
| `hints.operator_actions` | 真人操作者 | 自然语言，通常需要离开终端完成（扫码、在浏览器里调整筛选、处理风控验证） |

TTY 下只把 `operator_actions` 渲染到 stderr；`next_actions` 是纯 Agent 通道，不渲染。Agent 拿到 `operator_actions` 时应转述给操作者，而不是自己编措辞。

`next_actions` 只放可直接执行的命令；需要调用方补全占位符的模板不会原样进入该字段，信封出口会把它收窄为同一命令路径的 `--help`。`operator_actions` 与 `error.recovery_action` 仍可包含需要人工判断的模板或说明。

**信封与退出码**：机器模式下每条命令在 stdout 输出一个七键 JSON 信封；`stats` / `export` 的 HTML 与 `digest` 的 Markdown 默认直出是文档化的面向人工例外，显式 `--json` 仍返回信封。默认 `exit 0` ⇔ `ok=true`、`exit 1` ⇔ `ok=false`。可选全局 `--exit-codes sysexits` 按错误类别返回语义化退出码（77 认证；75 限流/预算/超时/workflow 占用；78 参数/配置；69 风控/平台不支持；70 内部错误；其余 1），供脚本按失败类型分支；信封内容不变。全局选项（`--json`、`--data-dir`、`--platform`、`--cdp-url` 等）必须写在子命令之前，例如 `boss --json search 关键词`；写在子命令后面会返回 `INVALID_PARAM`，并说明该选项是全局的。

后端自 **4.0.0** 起使用信封 `schema_version="2.0"`。`command` 从真实 CLI 注册路径生成：点号分层、段内连字符保留、招聘者根为 `hr`（如 `config.get`、`hr.jobs.list`、`ai.analyze-jd`）；`chat-summary` 等单段命令不拆分。wizard 四动作使用 `wizard.run/resume/status/stop`，`hr resume` 分为 `hr.resume.show/exchange`。无法确定动作的失败使用最深 namespace；入口诊断根为 `boss` / `mcp`，均不能用于成功。按完整字符串匹配，不由名字推断读写、权限或重放。旧 3.x 的一对多值不能反向还原操作，需结合请求 argv / tool / action 迁移；详见 [信封 command 迁移契约](maintainer/envelope-command-migration.md)。发行版仍须按自己的信封版本消费，本文不是发布公告。

## 基础操作

| 命令 | 说明 |
|------|------|
| `boss` / `boss wizard` | TTY 下启动纯向导；`--input-json` 供 Agent 执行共享 workflow，`--status/--resume/--stop <run_id>` 管理持久化任务 |
| `boss schema` | 输出完整工具能力描述 JSON（39 个顶层命令 + hr 分组展开，Agent 首先调用） |
| `boss platforms` | 本地平台注册与能力状态（不触网；支持 `--platform` 单平台过滤与 `--capability` 反查，附 `capability_status_legend`） |
| `boss login` | 用户主动登录（按平台走 Cookie / CDP / 浏览器扫码降级链路）；`--force` 不复用任何既有登录态，跳过本地 Cookie 提取、CDP 下清掉当前 context 内目标平台的 cookie 后重新扫码；BOSS 本地风险锁未解除时拒绝登录，`--ignore-risk-lock` 仅保留参数兼容，不能放行 |
| `boss logout` | 退出登录 |
| `boss status` | 检查登录态（默认仅本地；`--live` 才执行低频只读验证） |
| `boss doctor` | 诊断环境、依赖、凭据完整性和网络；默认仅本地诊断，不读取浏览器 Cookie。`--probe-cookies` 才提取浏览器 Cookie，`--live-probe` 才执行低频只读探测。探测到求职者侧登录态时先标出身份，不继续请求招聘者接口 |
| `boss me` | 我的信息（用户/简历/期望/投递记录） |

登录恢复命令保留原数据目录：使用 `--data-dir` 时，认证错误的 `error.recovery_action`、`hints.next_actions` 和真人扫码指引会携带经过 shell 参数转义的绝对目录，换工作目录后仍可照提示登录。登录成功后的状态检查、搜索与推荐提示，以及 `status` 的后继操作，使用同一目录。向导等待登录时的登录与续跑指引、认证失败与超时 checkpoint、任务不存在或记录损坏时的恢复提示，以及 `status` / `doctor` 信封里的 `auth_health` 诊断字段（含检查项的恢复动作），也保留目录，避免被引导到默认目录下的其他会话。向导动作层返回的恢复命令同样保留目录与平台：AI 未配置或 API 报错时的 `ai config`、watch 参数损坏时的删除与重建命令、`config reset crawl`，以及不支持 `hook_profile` 时的 `crawl run` 指引，都定位到触发本次 workflow 的 `--data-dir`，不会把新密钥写进默认目录或去默认目录删改同名监控。静态 `boss schema` 仍展示通用命令示例。恢复文案只改写原文中的命令示例，不再扫描刚插入的命令；数据目录包含 `boss doctor` 等文字、或已有命令中的路径参数带引号时，路径均按字面保留；前文名称或路径中的词内撇号不会打乱后续命令的引用边界。

`boss me --section deliver --deliver-page 2` 单独查看投递记录时，信封 `pagination` 给出分页证据：`page` 优先使用平台返回的有效页码，否则回显请求页；`has_more` 仅在平台返回布尔 `hasMore` 时为 `true` / `false`，缺失或类型不明确时为 `null`，`has_more_source=unknown`。`total` 是本页 `list` 数组的条数（`total_kind=returned_page_count`）；列表字段缺失或类型不符时为 `null`，不代表全量投递数。仅 `has_more=true` 时附加下一页命令；未知时 `operator_actions` 说明不能凭本页数量判断。默认 `boss me` 汇总四段信息、或只查其他 section 时，顶层 `pagination` 保持 `null`。MCP 对应调用是 `boss_me(section="deliver", deliver_page=2)`。

`me` 的 `user` 段把姓名、邮箱、手机号与头像统一输出为 `[REDACTED]`，JSON 信封与终端一致；`identity` 是平台身份枚举，保留原值。需要完整个人资料请走受控导出，不要把只读命令输出当作个人资料副本。

`me` 各 section 的搜索与推荐后继命令，以及投递记录的下一页命令，均携带当前平台和经过 shell 转义的绝对 `--data-dir`；照抄提示即可沿用原登录态，无须手动补回目录。

BOSS 的 code `31`（IP/环境限制）/ `32`（账号限制）/ `35` / `36`、环境类或含糊的 code `37`、HTTP 403 和官方 `403.html` 访问受限页及 `verify.html` / `security.html` 安全页会停止请求并锁存本地状态。明确的凭据过期才能进入有限刷新；仅出现 `token` / `stoken` 或同时要求安全验证时不能刷新。风险锁沿用 `cdp_risk_lock.json` 文件名，覆盖候选人与招聘者的 httpx、CDP、headless、聊天页动作、登录、导入、刷新和同 `data_dir` 的独立 crawl；更换令牌或通道不会自动清除锁。`error.details.risk_lock` 保留原始风险原因、可用业务码与 `explicit_resume_required`；账号风险仍返回 `ACCOUNT_RISK`，历史环境锁继续返回 `ENVIRONMENT_RISK_LOCKED`。

由用户在原会话的官方目标业务页确认恢复后，执行 `boss clean --risk-lock` 解除本地阻断，再显式恢复原任务。主页可访问不代表职位页或聊天页已恢复；该清理命令不解除服务器风险，也不验证线上恢复。`--dry-run` 仅预览；再次命中风险会立即重锁。Agent 不应自行执行清锁。风控信封的 `error.recovery_action` 与 `hints.next_actions` 中出现的 `clean --risk-lock` 与 `doctor` 会携带触发该错误的数据目录与平台（`boss --data-dir <绝对路径> clean --risk-lock`）：锁文件位于 `<data_dir>/cdp_risk_lock.json`；主文件不可写时锁写入后备位置 `<data_dir>/cache/cdp_risk_lock.json`，读取与 `clean --risk-lock` 同时覆盖两处，照抄裸命令只会在默认目录空转、返回 `local_lock_removed: false` 而不报错。`doctor` 的 `cdp_risk_lock` 检查项与风险锁解锁指引同样定位本次诊断目录；静态 `boss schema` 的 `error_codes` 仍展示通用示例。

访问受限页展示的恢复时间只作平台提示，不触发定时刷新或自动清锁；移动端可用也不能证明网页端限制已解除。已有受限页时，`login --force` 在清除 Cookie 前同样停止。

浏览器来源耗尽（`BROWSER_SESSION_NOT_FOUND` / `CDP_UNAVAILABLE` / `BROWSER_DISABLED`）的信封同样保留本次数据目录与平台：`error.recovery_action`、`hints.next_actions` 与 `hints.operator_actions` 里出现的 `doctor`、`status --live`、`login --cdp`、`clean --risk-lock` 都改写成 `boss --data-dir <绝对路径> ...`。`doctor` 检查的是该目录的登录态、缓存与风险锁；静态 `boss schema` 与来源策略表本身仍展示通用示例。

`--cdp-url` / `config set cdp_url` 只接受 `127.0.0.1`、`::1` 或字面量 `localhost` 上的本机 HTTP(S) 调试地址，且 `/json/version`、`/json` 返回的 WebSocket 必须与基址同主机、同端口。远程 CDP 地址会被拒绝；需要远程调试时应在目标机器本地运行 CLI。

### 浏览器 Cookie 提取与 macOS 钥匙串

`boss login` 默认先从本机浏览器提取 BOSS Cookie，按 chrome、firefox、edge、brave、opera、chromium、vivaldi、arc、librewolf、safari 的顺序尝试，`--cookie-source` 可只指定一个。macOS 上 Chromium 系浏览器的 Cookie 由钥匙串里的「<浏览器> Safe Storage」加密，读取时系统会弹出授权框。CLI 会先以只读方式查看 Cookie 库中明文的域名和名称两列：确认某个浏览器没有 `zhipin.com` 的 `wt2` 登录记录，就直接跳过它，不读取钥匙串；找不到 Cookie 库或无法读取时，仍按原方式交给 browser-cookie3。这一步不读取任何 Cookie 值。同一浏览器有多个配置（Default、Profile 1……）时，macOS 上直接读取含登录记录的那个配置（按 Default、Profile N、测试版的顺序取第一个），钥匙串仍只读一次；其他系统仍由 browser-cookie3 读取默认配置。`boss doctor` 默认不读取浏览器 Cookie，`--probe-cookies` 走同一套逻辑。显式用 `--cookie-source` 指定浏览器却没提取到时，stderr 会说明是读取失败还是该浏览器没有登录 Cookie；拿不到解密密钥（macOS 钥匙串未授权、Windows 上新版 Chrome / Edge 的 App-Bound 加密、Linux 密钥环未解锁）时，提示改用 `--cdp` 或 `--curl-file`。自动探测全部落空时，只汇总无法解密的浏览器。

### 风控失败时保留窗口

命中平台风控 / 安全页时，CLI 自建的扫码浏览器默认立即关闭。`boss login --keep-open-on-risk <秒>`（0–600，默认 0）可在关闭前保留窗口供本人查看平台提示：只保留窗口，不继续导航、不重试、也不解锁；仅交互终端生效，非交互环境不会等待。CDP 复用你已有的浏览器窗口，不受该参数影响。

### 从常用 Chrome 导入登录态

先在自己的 Chrome 中启用远程调试，并保留一个已登录的 BOSS 官网标签页。用 `boss login --existing-chrome --chrome-cdp-url "<本机 WebSocket 地址>"` 指定连接地址，再在终端亲自确认。Chrome 如显示调试连接确认框，由用户在浏览器中确认。

此入口仅用于交互 CLI。`--json` 或非 TTY 调用在连接前返回 `INVALID_PARAM`。命中平台风控时停止，保留原有 Chrome 窗口和标签页。`--keep-open-on-risk` 仅用于 CLI 自建的扫码窗口。参见 [Chrome 导入步骤](getting-started.md#复用常用-chrome-的登录态)。

### 从浏览器 cURL 导入登录态

浏览器 Cookie 自动提取不可用时，可将自己已登录的 `https://www.zhipin.com` 请求通过 **Copy as cURL (bash)** 复制为原始文本，保存为仅自己可读的文件：

```bash
boss login --curl-file /path/to/private-request.txt
# macOS：从剪贴板通过标准输入导入，避免把凭据写入命令参数
pbpaste | boss login --curl-file -
```

仅支持常见 POSIX cURL 格式，不支持 PowerShell/cmd 或 Markdown 转义文本；不能与 `--cdp` / `--cookie-source` 混用。只保留内联 Cookie 中 BOSS 登录 / 接口所需的 `wt2`、`__zp_stoken__`、`bst`、`wbg`、`zp_at`，并提取 User-Agent；其他 Cookie 一律丢弃，不会被重新种到 `.zhipin.com`。不会执行 cURL、读取其中引用的文件或重放请求体。使用现有用户信息接口做一次只读验证，验证通过后**替换当前 BOSS 原生加密会话**，不合并不同账号的旧 Cookie；验证失败不会覆盖原会话或自动打开浏览器。

导入是登录态的另一种输入方式，不是绕过登录或风控，也不能复制浏览器指纹。后续过期刷新仍遵循原有 AuthManager / 浏览器来源策略，不能保证永远无需浏览器。`zp_token` 请求头不单独保存；招聘请求仍从当前 `bst` Cookie 派生。原始 cURL 文件和剪贴板含登录凭据，CLI 不会替你清除，请妥善处理，不要提交到仓库或发送到聊天中。

## 职位搜索

| 命令 | 说明 |
|------|------|
| `boss search <query>` | 搜索职位（支持 `--url` 网页筛选、逗号多选、`--welfare` 筛选、`--active` HR 活跃度筛选、`--exclude-company` 本地排除公司、`--sort score` 本地排序、`--preset` 预设） |
| `boss recommend` | 获取个性化推荐职位 |
| `boss detail <security_id>` | 职位详情（`--job-id` 走快速通道；`--share-text` 附加纯文本分享卡） |
| `boss show <#>` | 按编号查看上次搜索结果 |
| `boss cities` | 44 个支持城市（含不限城市的「全国」） |

`boss detail` 输出的 `data` 含 `company_info` 对象，固定三个字符串字段：`industry`（行业）、`scale`（规模）、`stage`（融资阶段），分别归一自平台 `brandComInfo` 的 `industryName` / `scaleName` / `stageName`。字段缺失、类型漂移或纯空白时为空串，三个键始终存在；浏览器 `job_card` 兜底通道也输出同一形状，卡片未携带公司字段时三键均为空串，复用该映射的 `show` 与向导详情同样输出 `company_info`。TTY 详情面板仅在字段非空时展示 `industry` / `scale` / `stage`。

`boss detail --share-text` 在成功结果的 `data` 中附加 `share_text` 字符串：按固定中文标签逐行输出有效字段（职位、公司、薪资、地点、条件、技能、招聘人、工作地址、完整描述、职位链接），薪资为空或 `面议`、缺少可用 `job_id` 等字段整行省略；描述不截断并清洗终端控制字符，不输出 `security_id` / `lid` 等内部标识。默认关闭时输出与之前一致；TTY 下以独立的 `share text` 面板展示。MCP `boss_detail` 同步提供布尔参数 `share_text`。

`recommend` 的 `pagination.has_more` 只在平台返回布尔 `hasMore` 时取 `true` 或 `false`；缺失或类型不明确时为 `null`，`has_more_source=unknown`，不会给出下一页执行提示。仅 `true` 提示翻页；`false` 与 `null` 不触发额外探测。兼容字段 `total` 仍是本次返回条数，`total_kind=returned_page_count`，不代表全量职位数。下一页命令保留本次的 `--with-score`，翻页后仍返回 `match_score`。

`search` 与 `recommend` 同一口径：信封 `pagination.has_more` 只在平台返回布尔 `hasMore` 时是 `true` / `false`，缺失或类型不明确时为 `null`、`has_more_source=unknown`，并在 `hints.operator_actions` 说明不能仅凭本页条数判断是否还有结果。`pagination.page` 优先使用平台响应里的有效 `page`（管线扫描多页时取最后扫描页），否则回显并钳制请求页；信封、下一页命令、索引快照与向导 `candidate_search` 步骤同源（Issue #3118）。`total_kind=returned_page_count`。向导 `candidate_search` 步骤的内嵌分页结构相同。

`search` 的下一页命令（信封 `hints.next_actions` 与终端 `more:` 提示是同一条）保留本次调用生效的全部条件：位置参数关键词、`--url`、城市 / 薪资 / 经验 / 学历 / 行业 / 规模 / 融资阶段 / 职位类型、`--exclude-company`、`--with-score`、`--sort score`、`--no-cache`，只把 `--page` 换成 N+1（N 是上面的有效页码，而不是本次请求页）；`--preset` 展开成等价的显式筛选。所有值按 POSIX shell 规则转义，可直接复制执行。带 `--welfare` / `--active` 的搜索需要逐个查详情，分页语义不同，不提供下一页提示。

`search` 与 `preset` 的全部后继命令（`detail` / `apply` / `greet`、翻页、`preset list` / `preset add` / `preset remove`）都保留本次调用的 `--data-dir` 与平台，并按 shell 参数转义，照抄即可在同一数据目录里执行。搜索缓存只保存结果与分页证据，不保存 `hints`：命中时按本次调用参数重建提示，缓存键不含 `--sort`，未排序的调用也不会拿到上一次 `--sort score` 的翻页命令。带 `--exclude-company` 的调用跳过读取旧缓存，避免命中全量缓存而绕过本地过滤；写入仍保存未过滤的完整结果，之后的普通搜索可正常命中。

`recommend`、`show`、`detail` 的后继操作与错误恢复指引也保留原 `--data-dir` 与平台。`search`（包括缓存命中）和 `recommend` 的终端表尾使用同一目录的 `show` 命令；详情页的投递、打招呼提示同样沿用该目录。路径中的空格、引号或 Rich 标签按字面保留，复制执行时仍指向同一登录态与索引。

终端职位表的编号查看提示只在本次列表已写入编号索引时出现，即 `search`（含缓存命中）与 `recommend` 索引写入成功时；索引写入失败时不出现。`history`、`watch run`、`batch-greet --dry-run` 与未指定 `-o` 的 `export` 只展示结果、不写编号索引，因此不再打印 `boss show <#>` 提示——这些命令的表格编号与 `show` 读取的索引没有对应关系，照提示执行会打开另一条职位，随后的 `apply` / `greet` 也会落到错误职位上。

`boss show <#>` 的编号只对最近一次 `search` / `recommend` 建立的索引快照有效：每次搜索或推荐都会整份覆盖缓存，重跑任一命令后旧编号会静默指向新结果。成功信封的 `data.index_snapshot` 返回 `source`（`search:<关键词>` 或 `recommend`）、`page`（建立快照的页码，旧版本缓存为 `null`）、`count` 与 `saved_at`（Unix 秒）；`search` / `recommend` 成功写入索引后也会在 `pagination.index_snapshot` 返回同一份快照身份，写入失败或没有缓存时该字段缺失——此时不要把本次结果与旧编号配对。Agent 应把编号和这份快照身份一起保存，发现来源、页码或时间不匹配时重新搜索定位，而不是继续使用旧编号。

## 可恢复批量采集

`crawl` 是用户显式触发的有界 Chrome 任务。默认安装不带采集依赖，首次使用需安装 `pip install "boss-agent-cli[crawl]"`（或 `uv tool install "boss-agent-cli[crawl]"`；源码仓库内为 `uv sync --extra crawl`）。`uv tool install` 每次按给定的依赖组重建工具环境，已经装过 `mcp` 时要一次列全：`uv tool install "boss-agent-cli[crawl,mcp]"`，信封里的恢复指引会按当前环境给出完整写法。未安装时 `crawl run` / `start` / `resume`、`agent crawl --query` 与向导采集步骤返回 `CRAWL_UNAVAILABLE`，不创建任务也不启动后台进程，`status` / `results` / `stop` / `shortlist` 不受影响。采集器只启动 `<data-dir>/crawl/chrome-profile` 这个独立 profile，不接管日常 Chrome。请求数、详情数、墙钟时间和重试由固定预算控制，每一步持久化 checkpoint，并可用 `stop` 停止。

```powershell
boss crawl configure --max-requests 20 --max-details 50 --max-seconds 600 --max-retries 1 --saturation-pages 3
boss crawl run "AI" --city 杭州 --pages 3 --with-detail `
  --hook-profile screenshot-full --hook-dir E:\boss-agent-cli-local-hooks\AntiDebug_Breaker
boss crawl resume <run_id>
boss crawl stop <run_id>
```

配置值在开始运行时按类型与范围校验：`max_requests` / `max_details` / `max_seconds` / `saturation_pages` 必须 ≥ 1，`saturation_pages` 默认 `3`；`max_retries` 可以设为 `0` 表示不重试，`cdp_port` 必须在 1-65535 之间，`chrome_path` 必须是字符串或 `null`。在连续 `saturation_pages` 个列表页没有成功持久化任何新职位时，采集会触发饱和保护，保存可恢复断点并停止；这不是平台明确结束，不会把 `list_finished` 或任务状态标成 `completed`。成功执行 `crawl resume <run_id>` 后会清除饱和原因并将连续无新增计数归零。显式空 `--chrome-path`（`crawl configure` 与 `crawl run`）在写盘或创建任务之前返回 `INVALID_PARAM`，不会被当成当前目录。`config set crawl` 在写入时即按同一组规则校验并拒绝非法值（不落盘）；手工编辑写入的错误类型 / 越界值由 `crawl run` / `start` 返回 `INVALID_PARAM`，`boss wizard` 的采集动作返回 `CONFIG_INVALID`（修正后可重新执行）并指出配置项，不会悄悄套用默认值或落到 `INTERNAL_ERROR`。向导的采集动作只接受 `hook_profile=none`（自定义 Hook 需显式运行 `boss crawl run --hook-profile screenshot-full --hook-dir`），`pages` 输入（含恢复）要求 ≥ 1 的整数，非法值返回 `INVALID_PARAM`。

| 命令 | 说明 |
|------|------|
| `boss crawl configure [--chrome-path PATH] [--port N] [--max-* N] [--saturation-pages N]` | 设置 crawl 专用 Chrome、请求/详情/墙钟/重试预算和连续无新增页数上限（默认 3）；profile 固定为 `<data-dir>/crawl/chrome-profile` |
| `boss crawl run <query> --city <城市或代码> [--pages N] [--with-detail]` | 串行采集；`--pages` 默认 `5` 且必须为正数；`--with-detail` 串行补全职位详情 |
| `boss crawl start <query> --city <城市或代码> [...]` | 创建后台任务并立即返回 `run_id`；供本地任务调度使用 |
| `boss crawl status <run_id>` / `boss crawl results <run_id>` | 仅读取 SQLite 中的页游标、风险状态、详情进度和已持久化职位；不打开浏览器。`status` 探测执行锁并回报 `executor_active`，`running` 无执行器时标记 `running_stale`、`queued` 超出交接窗口时标记 `queue_overdue`，queued / running 的任务同时回报待处理的 `stop_requested`；执行器已退出而停止请求未被消费时，下一步建议 `crawl stop` 按断点结算，而不是会先清除标记的 `crawl resume --background`；向导与 MCP 的 `crawl_status` 步骤同口径 |
| `boss crawl resume <run_id> [--pages N] [--with-detail] [--background]` | 从页游标、已见职位和待补详情队列恢复；`--background` 立即返回以便轮询；可提高正数页数上限并补全详情，不重复写入已完成项 |
| `boss crawl stop <run_id>` | 请求运行中任务在下一个安全点停止并保留 checkpoint；仅对 queued / running 生效。执行器已退出（执行锁空闲）时按断点结算 `stopped` 并回报 `stale_recovered`；结算写入的停止标记没有执行器会消费，因此该命令本身也只把只读 `crawl status` 列为机器下一步，显式恢复 `crawl resume` 只作为 `operator_actions` 的人工指引；向导与 MCP 的 `crawl_stop` 步骤同口径。停止生效后，前台 `crawl run` / `crawl resume` 与 `agent crawl` 的恢复指引只给只读的 `crawl status`，不会把会清除停止标记的 `crawl resume` 列为机器执行的下一步（包括执行器先因节流等待或整体超时自行退出、停止标记尚未被消费的 `throttle_stopped` / `timeout_stopped` 情形，以及停止请求在最后一页导出期间到达、任务仍照常完成但 `completed` 行上残留未消费标记时的 `agent crawl` 详情补全分支）。已结束的任务返回 `CRAWL_RUN_FINISHED`。断点内容（`params` / `hook_results` / 计数列）损坏时仍先写停止标记，成功信封带 `checkpoint_corrupt: true`，`operator_actions` 说明不能 resume、确认执行器退出后再新建任务；`status` 不是已知枚举值时按记录损坏返回 `CACHE_RECORD_INVALID` |
| `boss crawl shortlist <run_id> (--all \| --selector <csel_...>)` | 将 crawl 结果导入原项目的本地候选池；不请求平台，保留内部职位关联和详情缓存供 `boss ai fit` 使用 |

MCP 的 `boss_crawl_shortlist.selectors` 与 `boss_wizard.requested_steps` 若显式提供，必须是非空数组，元素为非空且互不重复的字符串。工具 schema 声明这些约束，入口在启动 CLI 子进程前按 `INVALID_PARAM` 拒绝非法值。

同一采集 `run_id` 同时只允许一个执行器。重叠的前台恢复返回 `CRAWL_BUSY`（`recoverable: true`，`--exit-codes sysexits` 下为 75），不发出请求、不修改断点或清除停止请求；`hints.next_actions` 只给原数据目录的 `crawl status <run_id>`，等当前执行结束后再恢复。新建采集、后台 worker 与向导采集步骤共用这项互斥；向导的失败信封与该失败任务的状态查询同样只建议查看内部采集状态。`--background` 对有待恢复工作的非排队任务先探测执行锁，再立即返回供轮询：仍被占用时返回 `running`，不另起 worker，也不清除停止请求；原 worker 已退出、锁已释放但记录仍为 `running` 时，会启动恢复并返回 `queued`。父进程在启动前释放探测锁，worker 重新取得执行权后才读取最新断点，保留已提交页面和累计预算。刚进入 `queued` 的任务继续等待原 worker；排队超过 30 秒仍未被接手（后台进程被强制终止等）时，同样先探测执行锁——仍被占用返回 `running`，空闲则重新启动 worker，此时 `crawl status` 的 `hints.next_actions` 也会给出 `crawl resume <run_id> --background`。`status` / `results` / `stop` 在执行期间照常可用；锁按 `run_id` 隔离，进程退出后由操作系统释放，不需手工删除锁文件。同一数据目录的采集共用一个 Chrome 配置目录（`crawl/chrome-profile`）：另一个 run 的采集 Chrome 仍在运行时，新 run 不会删除它的 `SingletonLock`，而是返回 `CRAWL_PROFILE_BUSY`（`recoverable: true`），不发出请求；只有锁里记录的进程已不存在或 pid 无法解析（如超大数值）时才按陈旧锁清理。附着已有调试端口前，会用配置目录 `SingletonLock` 记录的 Chrome 主进程 pid 与 CDP 报告的浏览器进程比对；Windows 没有该锁时退回读进程命令行的 `--user-data-dir`。确认不了归属（例如端口被日常 Chrome 占用）时返回 `CRAWL_PROFILE_BUSY`，不注入 boss login 的 Cookie、不注册 Hook，也不会退出对方的浏览器。同一配置目录的打开流程另有一把跨进程锁，两个 run 同时启动时只有一个能进入。无法准备执行锁时返回 `LOCAL_IO_ERROR`，不发出请求。Python API 的 `CrawlService.resume()` 在任务被占用时抛出 `CrawlBusyError`，可在当前执行结束后再次恢复。

后台 worker 的输出不回传给调用方，所以登录态由父进程先查：`crawl start` 与需要启动 worker 的 `crawl resume --background` 在本地登录态缺失、没有 Cookie 或缺少 `wt2` 时直接返回 `AUTH_REQUIRED`，不创建任务、不解除停止请求、不启动进程；参数错误仍先于登录检查报出，已完成或仍在排队的任务不受影响。worker 若在接手之前退出（登录态在启动瞬间失效、风险锁等），而任务仍显示 `queued` 或 `running`，会把它落为 `stopped` 并在 `error` 写明「后台任务未能开始执行」与错误码，`crawl status` 可见，登录或解除阻断后用 `crawl resume` 重新启动；任务已处于终态（上一次执行的结果）或另一个执行器持有执行权时不改写，此时再次执行 `crawl resume --background` 会由父进程报出原因。

采集在浏览器打开、抓页或补详情时收到 `SystemExit` / `KeyboardInterrupt` 等退出信号，会先保存 `stopped`、页游标、待补详情和已消耗预算，再向外传播原退出信号；不会把未完成任务标为 `completed`。显式执行 `crawl resume <run_id>` 后续跑未完成页面和详情，已提交页面不重抓。

职位列表监听按关键词、城市和页码校验响应归属，首屏允许省略页码。风控与限流响应在校验前处理。

采集浏览器没起来（Chrome 未安装、`chrome_path` 配错、调试端口被占用或上次保留的窗口已关闭）属于确定性本地失败：`crawl run/resume`、`crawl start` 与 `agent crawl` 返回 `CRAWL_UNAVAILABLE`，本次没有发出请求，恢复指引检查 Chrome 安装、`chrome_path` 与调试端口，而不是只提示安装可选依赖。配置 `BOSS_EGRESS_PROBE_URL` 后若出口地区与客户端声明的语言/时区矛盾，采集在创建任务前以 `EGRESS_CONTRADICTION`（`recoverable: false`）停止，`error.details.egress` 列出矛盾项。本地共享请求预算等待超时（另一个进程占用或平台冷却未结束）落成 `throttle_stopped`：run 自身预算没有耗尽，等待后用 `crawl resume` 从断点继续；只有 `CrawlLimitExceeded`（任务预算耗尽）才是 `budget_stopped` 并需要新建任务。

采集任务的状态、结果、停止、恢复及候选池后继命令，以及 `checkpoint.resume_command`，都显式携带原 `--data-dir` 的绝对路径；换一个工作目录执行提示时仍定位同一份本地任务。任务不存在或记录损坏时的核对提示同样保留目录。采集服务、向导采集动作与 `agent crawl` 返回的任务恢复指引也保留目录，避免误读或停止默认目录中的同名任务。风险停止仍须先完成人工恢复；人工解锁提示中的 `boss clean --risk-lock` 也携带原数据目录，解锁后显式执行恢复命令。运行结果 `data.error` 与错误信封 `error.message` 里的同类命令（如「由用户执行 `boss clean --risk-lock`」）同样改写为原数据目录的完整命令。

`crawl results` 的后继导入命令还携带本次返回职位的全部 `--selector`，只导入所见结果；`--page` / `--detail-status` 的筛选范围因此保持不变。空结果改为提示查看同一 run 的 `crawl status`。路径、run_id 和 selector 按 shell 参数转义，终端与信封使用同一条命令。

默认 Hook 为 `none`。`screenshot-full` 仅在用户明确选择 `--hook-profile screenshot-full --hook-dir <目录>` 时启用；目录必须由用户拥有相应授权，并提供原始 7 个脚本及 `SHA256SUMS`。缺少 `--hook-dir` 时 `crawl run` / `crawl start` 在创建任务、打开浏览器之前返回 `INVALID_PARAM`；`--hook-dir` 与其它 profile 同时给出或显式为空时同样在创建任务之前拒绝，不会静默忽略目录。项目不再发布这些第三方脚本，运行前逐文件校验 SHA-256 并记录脚本标识与摘要；不记录 Cookie、请求头或完整请求体。

候选人侧可用 `boss agent crawl --run-id <run_id> --resume <简历名>` 执行“完成的 crawl → shortlist → ai fit → 按匹配分排序”，不会启动浏览器；`boss agent crawl --query <关键词> --city <城市> --resume <简历名>` 会新建真实采集，与 `crawl run` 一样把 `boss login` 的登录 Cookie 与 User-Agent 注入独立采集浏览器；本地登录态缺失、没有 Cookie 或缺少 `wt2` 时在打开浏览器之前返回 `AUTH_REQUIRED`，不创建任务。已有同 `data_dir` 风险锁时，run/start/resume 和 agent 的新采集在浏览器构造、连接及后台拉起前阻断；resume 只恢复自身断点，不能清锁。新风险保持 `risk_stopped` outcome、已采集队列与 checkpoint，并在 `data.risk_lock` 保留结构化原因和可用业务码，未知业务码为 `null`；人工恢复步骤只放在 `hints.operator_actions`，不提供可自动执行的恢复动作。状态、结果、本地 shortlist 导入和读取已完成 run 仍可用。`--run-id` 只分析已有任务：同时给出 `--city`、显式 `--pages` 或 `--with-detail` 时在读取任务之前返回 `INVALID_PARAM`，不再静默丢弃这些新采集参数；`--run-id` 与 `--query` 同时出现（含空串）按互斥参数拒绝，显式空 `--query` 同样在创建任务之前拒绝。带 `--query` 时显式为空的 `--city` 单独报「--city 的值不能为空」，不再误报成未提供城市（Issue #2604）。

列表项缺少 `securityId` 时不会伪造空详情：该职位保持待补状态，详情状态记为 `missing-security-id`，可用 `crawl results --detail-status pending` 查看，后续恢复会重试补全。

详情接口重试耗尽仍失败的条目（如平台对已下架 / 无权限职位返回空 `jobCard`）保留待补状态并记为 `detail-error`，本轮继续翻页与导出，不会因单个职位卡死采集；同一轮内不重复重试同一条目，后续 `crawl resume` 会再次尝试，`crawl status` 的 `details_pending` 仍如实反映缺口。

每页完成后更新 `<data-dir>/crawl/runs/<run_id>/jobs.json`、`jobs.csv` 和带筛选/冻结首行的 `jobs.xlsx`。XLSX 保留完整值但所有数据行固定为单行和统一行高，长内容仅在表格中截断显示。JSON/CSV/XLSX 不包含 `security_id`、职位 ID、selector、招聘者姓名或职位；`crawl results` 同样不暴露平台标识与招聘者信息，但会返回供本地导入使用的 selector。真实平台标识保留在受限本地 SQLite 状态，`boss clean --privacy` 会删除 crawl 运行、预算和导出以及 `ai/api_key.enc`。风险码 `31` / `32` / `35` / `36` / `37`、code `38` 的身份资料流程、安全页、职位列表容器异常、预算耗尽或 stop 请求都会保存断点并停止；code `38` 不等同于验证码。stdout 始终只输出 JSON 信封和恢复命令。

恢复到第 2 页或更深的断点时，采集会在打开浏览器前比较到达该页所需的最低请求数与任务的剩余预算。如果预算不足，返回 `budget_stopped` 并记录目标页和请求数。可用 `crawl results <run_id>` 读取已有数据。实际发送的导航和翻页请求仍逐次计入预算。

## 求职动作

| 命令 | 说明 |
|------|------|
| `boss greet <sid> <jid>` | 向指定招聘者打招呼；重复记录返回 `ALREADY_GREETED`；受本地配置 `daily_greet_limit` 每日上限约束（默认 `0` 不限制），达到上限时在发起平台请求前返回 `LOCAL_GREET_LIMIT`（`error.details` 含 `limit` / `used` / `outcome_unknown: false` / `request_sent: false`）；请求派发前失败（未登录、代理配置非法、首页导航失败、浏览器内核缺失）会释放本地预约，修复后可重试 |
| `boss batch-greet <query>` | 搜索后按显式 `--count` 批量打招呼，支持 `--dry-run`、`--message <文本>` 自定义招呼语、`--exclude-keyword` 本地排除标题关键词与 `--skip-direct-post` 跳过 ATS 直投岗位；受 `daily_greet_limit` 约束：开始前已达上限时不发任何请求并返回 `LOCAL_GREET_LIMIT`，剩余额度不足时只发送额度内候选，超出候选记入 `skipped` 并注明本地每日上限；`--dry-run` 不受上限限制且不计数；命中 `ACCOUNT_RISK` / `ENVIRONMENT_RISK` 立即停批并返回 `ok:false`，已成功项随 `error.details.greeted` 带回；单条招呼结果未确认（`ACTION_UNCONFIRMED`，请求已发出但响应中断）同样立即停批，返回 `ok:false` 且 `error.details` 带 `outcome_unknown: true` / `replay_safe: false`，不自动重发 |
| `boss apply <sid> <jid>` | 发起投递或立即沟通；重复记录返回 `ALREADY_APPLIED`；派发前失败与 `greet` 同样释放预约 |
| `boss exchange <uid-or-sid>` | 请求交换手机号或微信；优先使用 `boss chat` 输出的稳定 `uid` |

`batch-greet --dry-run` 的执行提示保留本次数据目录以及显式给出的 `--browser-source` / `--cdp-url` / `--delay`、`--message`、`--exclude-keyword`、`--skip-direct-post`，只去掉 `--dry-run`；照提示执行时使用的登录态、去重缓存、浏览器通道与节流区间与预览一致。自定义消息等自由文本按 shell 参数转义，复制即可重放。结果中的 `skipped`（以及 `skipped_count`）列出未进入发送环节的岗位与 `reason`（本地筛选命中、ATS 直投、已在本地招呼记录中、超出本地每日上限或标识无效），`--dry-run` 同样可见，且被跳过的岗位不会写入招呼记录。

本地每日打招呼上限按本地时区当天 00:00 至当前时间统计本地招呼记录中的已成功招呼数，`daily_greet_limit` 为 `0` 表示不限制。达到上限时 `greet` 与 `batch-greet` 都不会发出平台请求（`batch-greet` 在搜索前拒绝），返回可恢复错误码 `LOCAL_GREET_LIMIT`，错误详情带 `limit`、`used`、`outcome_unknown: false` 与 `request_sent: false`，恢复指引提示按本地日历日明日再试或提高 `daily_greet_limit`。`batch-greet` 在剩余额度小于选中数量时只对额度内候选发送，超出部分进入 `skipped`（`reason` 说明本地每日上限），`skipped_count` 与实际跳过条数一致。`--dry-run` 不实际发送、不受本地上限限制，也不计入当日招呼数。向导的 `greet` goal（`candidate_greet` 动作）复用同一本地上限：达到上限时不会构造平台或发出请求，workflow 以可恢复错误 `LOCAL_GREET_LIMIT` 保存失败检查点（不自动重试、不写招呼记录）。

`batch-greet` 的投递前本地筛选不会发送给平台：`--exclude-keyword` 支持逗号分隔多个关键词，对职位标题做大小写不敏感子串匹配（如 `--exclude-keyword 外包,驻场`）；`--skip-direct-post` 仅在平台原始字段 `atsDirectPost` 严格为布尔 `true` 时跳过，缺失、`false`、字符串 `"true"` 或 `1` 都不会误杀。两者都在本地预过滤、预约与 `--count` 截断之前生效。例如：

```bash
boss batch-greet "Python 后端" --city 北京 --exclude-keyword 外包,驻场 --skip-direct-post --message "您好，我对该岗位很感兴趣" --dry-run
```

`greet --message` 与 `batch-greet` 的 `--message` / `--city` / `--salary` / `--experience` / `--education` / `--exclude-keyword` 显式传空串或纯空白时按 `INVALID_PARAM` 拒绝，提示不发起任何平台调用；`--exclude-keyword` 只有分隔符或含无法按 UTF-8 编码的字符、`--message` 含无法按 UTF-8 编码的字符同样在入口拒绝。省略选项仍分别使用默认招呼语与不筛选。这避免变量未展开时静默发出默认正文，或在无限定范围的搜索结果上批量招呼（Issue #2602 / #2603）。

`apply` / `greet` / `batch-greet` 的后继命令保留原 `--data-dir` 与平台：投递成功或被重复记录拦截后查看投递记录、跟进会话，以及招呼后的搜索、推荐、会话提示，均使用同一目录。空编号的搜索恢复指引和重复操作的 `error.recovery_action` 同样携带目录。批量招呼已发送但记账失败时，只提示在原目录核对会话，不自动重发；目录里的空格、引号与 Rich 标签按 shell 参数转义并按字面显示。

## 沟通跟进

| 命令 | 说明 |
|------|------|
| `boss chat [--raw]` | 查看沟通列表，支持分页和来源筛选；`--raw` 在普通输出中为每条记录附加 `raw` 原始联系人对象（保留原始键名与编码），与 `--export` 合用时不影响导出文件、快照与 diff |
| `boss chatmsg <uid-or-sid> [--friend-uid UID] [--raw]` | 查看聊天历史；优先使用 `boss chat` 输出的稳定 `uid`，`--raw` 保留结构化 body、链接和职位卡片字段；已知 `uid` 与本次 `security_id` 时用 `--friend-uid UID <security_id>` 跳过沟通列表扫描 |
| `boss chat-summary <uid-or-sid>` | 基于聊天历史生成结构化摘要；优先使用稳定 `uid` |
| `boss mark <uid-or-sid> --label X` | 添加或移除联系人标签；优先使用稳定 `uid`；标签名或对应数字 ID（1/2/3/4/5/6/7/8/11），其他数字会被拒绝 |
| `boss interviews` | 面试邀请 |
| `boss history` | 浏览历史 |

`boss chat --page N` 返回 `pagination`：`page` 优先使用平台返回的有效页码，否则回显请求页；`has_more` 只在平台返回布尔 `hasMore` 时取 `true` 或 `false`，缺失或类型不明确时为 `null`，`has_more_source` 相应为 `platform_hasMore` 或 `unknown`；`total` 是本页经 `--from` / `--days` 筛选后的条数，`total_kind=returned_page_count`，不代表平台上的会话总数。只有 `has_more=true` 时 `hints.next_actions` 才附加下一页命令并保留筛选参数；`has_more=null` 时 `hints.operator_actions` 说明不能仅凭本页条数判断是否还有记录。

`boss chat --export <格式>` 同时保存当日 `chat-history/YYYY-MM-DD.json` 快照并与上次快照对比。快照记录本次平台页面返回的全部联系人，`--from` / `--days` 只筛选导出正文与变化摘要；`data.diff.removed` 仅在本次覆盖完整列表（第 1 页且平台明确 `hasMore=false`）时才可能非空，否则为空且 `complete=false`，Markdown / HTML 摘要注明“本次采集不完整，未判断消失”。同日多次导出按稳定 `uid`（旧数据回退 `security_id`）合并为并集。采集完整性写在快照旁的 `YYYY-MM-DD.meta`（快照本身仍是 JSON 数组，旧快照无标记时按完整处理）；上一份快照不完整时 `data.diff.added` 为空且 `baseline_complete=false`，摘要注明“上次采集不完整，未判断新增”，不把当时没翻到的联系人误报为新增。

`history` 的详情、投递、打招呼与下一页提示保留本次 `--data-dir` 与平台：`hints.next_actions` 与终端表尾的 `more:` 命令都携带按 shell 参数转义的绝对目录，换工作目录照抄提示时仍读取同一登录态与浏览记录。目录中的空格、引号与 Rich 标签按字面显示。

`boss chatmsg <uid> --page N` 与 `boss chat-summary <uid> --page N` 同样返回所读消息页的分页证据：`page` 优先使用平台返回的有效页码，否则回显请求页；`has_more` 仅在平台返回布尔 `hasMore` 时为 `true` / `false`，缺失或类型不明确时为 `null`（`has_more_source=unknown`）；`total` 是本页消息条数（`total_kind=returned_page_count`），不代表会话消息总数。仅 `has_more=true` 时附加下一页命令并保留本次 `--count`；`chatmsg --raw` 的翻页命令同时保留 `--raw`，下一页继续输出保真字段。`null` 时 `operator_actions` 说明不能凭本页数量判断。`messages` 缺失或类型不符时依次按 `historyMsgList` / `messageList` 回退，三组都不可用时按空列表处理、`total=0`；向导的 `candidate_chat_history` / `recruiter_chat_history` 与 `chatmsg` 共用同一解析。

沟通类命令的后继提示保留本次 `--data-dir`：`chat` / `chatmsg` / `chat-summary` / `mark` / `exchange` 的 `hints.next_actions`（`detail`、`chatmsg`、下一页等）、`CONTACT_NOT_FOUND` 的 `boss chat` 以及 `chat --export` 的 `config reset export_dir` 恢复命令都携带经过 shell 参数转义的绝对目录与平台；换工作目录执行提示时仍使用同一登录态、缓存与快照。

## 流水线监控

| 命令 | 说明 |
|------|------|
| `boss pipeline` | 聚合会话和面试数据生成候选进度 |
| `boss follow-up` | 筛选需要跟进的会话和面试项 |
| `boss digest` | 汇总新增职位、待跟进会话和面试项 |
| `boss watch add/list/remove/run` | 保存、列出、删除或执行增量职位监控（`add` 支持与 `search` 相同的筛选，含 `--active` 活跃度下限；`run` 的点名与 `--all` 只能选一个） |
| `boss shortlist add/list/annotate/compare/remove` | 本地候选池：支持标签、备注和离线对比 |
| `boss favorites list/sync` | 求职者侧职位收藏：list 只读预览有效状态；sync 只将明确有效职位写入本地职位池 shortlist（按职位去重、刷新动态访问 ID，保留首次收藏时间），不修改平台收藏 |
| `boss preset add/list/remove` | 搜索预设 |

`preset` 与 `watch` 共用当前数据目录下的搜索记录。同名的 `add` 会更新同一条记录，任一命令的 `remove` 都会删除该记录及其监控历史。终端列表和新增确认只显示已设置的筛选条件，列表中的创建时间按本地时区显示到分钟。`boss watch run --all` 在终端逐项展示统计、失败原因和新增职位。

`boss pipeline` / `boss follow-up` / `boss digest` 都会翻完沟通列表，最多 50 页。达到该上限而平台仍声称有下一页时，结果只是前缀：`pipeline` / `follow-up` 在信封 `pagination` 给出 `pages_scanned` 与 `truncated`（`total` 仍按本次返回条数计，`total_kind=returned_page_count`）；`digest` 与 `wizard` 的 `pipeline` / `digest` 在 `data` 里给出 `chat_pages_scanned` 与 `truncated`。`truncated=true` 时计数只覆盖前 50 页，不能当作全量。

`pipeline` / `follow-up` / `digest` 与 `watch` 的 `hints.next_actions`、TTY `next_steps` 以及嵌入命令的 `operator_actions` 都保留本次调用的 `--data-dir` 与平台。使用自定义数据目录时，`boss watch run <名称>`、`boss watch remove <名称>`、`boss follow-up` 等提示会命中同一份本地记录，而不是默认目录中的同名任务或空列表。

`favorites` 与 `shortlist` 的 `hints.next_actions` 保留原 `--data-dir` 与平台：从收藏预览继续翻页、同步，再读取或比较候选池时，始终使用同一账号与本地目录。`shortlist` 参数错误时的恢复命令也保留目录；加入后的删除提示和缺失条目的重建提示会对两个标识按 shell 参数转义，可直接复制执行。

`boss shortlist add <sid> <jid> --lid <lid>` 可保存与 `sid` 同一列表项的访问上下文，`list` / `compare` 会返回该值；crawl 和 favorites 导入也保留对应上下文，favorites 预览继续脱敏。`lid` 可省略，保存不代表其仍有效，不推断有效期或跨账号身份。`--source` 省略时新记录记为 `manual`；重复加入同一职位时保留已有来源，显式传入 `--source` 才会覆盖。空白 `--source`（空串或只含空白）按 `INVALID_PARAM` 拒绝，避免把未设值的脚本变量写成一条来源。

`boss shortlist annotate` 至少需要一个非空 `--add-tag` / `--remove-tag` 或 `--note`；空标签与空 `--tag` 会返回 `INVALID_PARAM`，不会静默变成「没有过滤」或 `updated: true`。`--note ""` 仍表示清空备注。

`history` / `favorites list` 的 `pagination.has_more` 与 `recommend` / `chat` 同一口径：只有平台返回布尔 `hasMore` 时才是 `true` / `false`；缺失或类型不明确时为 `null`、`has_more_source=unknown`，不会默认成 `false`，也不提示下一页。`total` 始终是本页返回条数（`total_kind=returned_page_count`）。`favorites` 的成功包络里 `cardList` 只有 `null` / 缺失才按空列表处理；`{}` / `""` / `0` 这类假值非列表、以及页内全为非对象元素同样按可重试 `NETWORK_ERROR` 上报，不会伪装成「没有收藏」或翻满上限后的数量超限。

`favorites sync` 批量导入时会把空串或纯空白的访问标识 / 职位 ID 计入 `skipped_count`，不会落库，也不会覆盖同一职位原有的有效访问标识。`crawl shortlist` 从本地断点导入时执行同一规则：这类记录计入 `skipped_count`，不写入候选池。

`favorites sync` 的 `data.pages_scanned` 记录已请求页数，`data.truncated` 标记是否因「重复页仍明确声明有后续」而早停。此时保留已导入的有效职位，但同步不完整、计数仅覆盖已扫描前缀；信封 `hints.warnings` 与终端真人指引会说明重复页原因。正常末页或重复页未明确声明有后续时 `truncated=false`；达到安全分页上限仍报 `RESULT_LIMIT_REACHED`，不写入不完整结果。

## 招聘者模式

招聘者侧原生「收藏牛人」仅支持加入收藏；取消收藏和独立收藏列表查询尚未支持。`boss favorites list/sync` 面向求职者职位收藏；联系人「收藏」标签和本地职位池 `shortlist` 均不能替代原生牛人收藏。

`boss hr whoami` 只读 `getUserInfo`。`identity` 为 1 表示当前登录态在招聘者侧，`ready` 为 true。`profile_recruit` 对应账号资料里的 `recruit`，只回显，不参与判断。双身份账号停在求职者侧时 `ready` 为 false，需要在官方页面切换到「我要招聘」后再查；命令本身不切换身份。

| 命令 | 说明 |
|------|------|
| `boss hr whoami` | 查看当前登录态是否处于招聘者侧；`identity` 为 1 才算就绪，不切换身份 |
| `boss hr applications` | 查看候选人投递申请 |
| `boss hr resume <geek_id> --job-id <id> --security-id <id>` | 查看候选人在线简历 |
| `boss hr resume --exchange --friend-id <friend_id> [--type wechat]` | 请求交换手机号或微信 |
| `boss hr chat` | 查看候选人沟通列表 |
| `boss hr chatmsg <friend_id>` | 查看候选人聊天记录 |
| `boss hr last-messages [--friend-id <id>]` | 批量查看候选人最近消息摘要 |
| `boss hr jobs list [--page N]` / `offline` / `online` / `detail <enc_job_id>` | 职位管理列表、详情与上下线。`list` 读取 `data/list`，默认第 1 页，并把平台的 `page` / `hasMore` / `totalSize` 映射到信封 `pagination`（`hasMore` 缺失时为 `null`） |
| `boss hr candidates <keyword>` | 搜索和筛选候选人 |
| `boss hr reply <friend_id> <message>` | 回复候选人消息 |
| `boss hr request-resume <friend_id>` | 请求候选人分享附件简历 |
| `boss hr accept-resume <friend_id> --message-id <mid> --yes` | 同意候选人发来的指定附件简历请求 |
| `boss hr download-resume <friend_id> --message-id <mid> --output <文件路径>` | 检查权限后下载已收到的指定附件，不覆盖旧文件 |
| `boss hr recommendations --job-id <encJobId>` | 读取推荐牛人完整卡片和首次开聊参数 |
| `boss hr greet ... --message <话术> --yes` | 建立候选人会话并单次发送首次招呼，不修改已读状态 |
| `boss hr collect --geek-id <encryptGeekId> --security-id <securityId> --yes` | 收藏推荐牛人详情上的候选人；一次只加入一人。取消收藏和收藏列表还没有核实协议，本命令不做 |
| `boss hr location <friend_id> --yes` | 向已有会话发送该职位的工作地点卡片；同一会话不重复发送。发送响应内嵌 5xx（`{"code": 500}` / `{"status": 502}` 或数字串形态）、限流（HTTP 429 / 业务码 9）、认证业务码 7 / 37 / HTTP 401、负数或异常超大业务码、顶层 `status` / `status_code` 非 2xx 或无法确认的 `code` 不是明确业务失败：保留本地预约并返回不可重试的 `LOCATION_RESULT_UNKNOWN`，指向 `hr chatmsg <friend_id>` 核对，不能跟随「重试」重发；只有顶层状态缺失或为 2xx，且业务码是明确的合法非零码，或响应显式带有 `request_sent=false` 未发送证据时才释放预约 |

`boss --role recruiter agent history` 从本地 `automation/action-log.jsonl` 按追加顺序倒序返回有限的历史事件，不登录、不请求平台、不改写日志。`--limit` 默认为 50（允许 1–500），`--status` 可按 `AUTO_EXECUTED`、`DRY_RUN`、`STOPPED_BY_SAFETY` 等事件状态筛选。信封 `pagination` 返回 `returned`、`order=desc`、筛选状态和 `has_more`；`has_more` 仅表示读到了额外的匹配事件。`skipped_oversized_lines` 是本次扫描中因单行超过 1 MiB 而跳过的行数，不统计未扫描的行，也无法判断超限行是否匹配筛选条件。该值大于 0 时同时给出人工提示，即使 `has_more=false`，历史也可能不完整。MCP 工具 `boss_agent_history` 使用相同的参数和结果契约。

招聘者命令的后继与恢复提示显式携带原 `--data-dir`：`hr whoami` / `applications` / `resume` / `chat` / `chatmsg` / `last-messages` / `jobs` / `candidates` / `recommendations` / `greet` / `collect` / `reply` / `request-resume` / `accept-resume` / `download-resume` / `location` 的 `hints.next_actions`、终端 `next_steps`、失败与空结果的 `recovery_action`，以及嵌入 `operator_actions` 的核对命令都指回同一份登录态与本地缓存。`hr collect` 只实现已核实的加入收藏：单次 `POST /wapi/zprelation/userMark/add`，表单字段 `markType=5`、`encryptMarkId`（取推荐卡片 `encryptGeekId`）、`securityId`（同一张卡片）。不加参数时返回 `CONFIRMATION_REQUIRED`；`--dry-run` 只预览、不登录、不请求平台。停止开关打开时在任何请求之前拒绝。成功信封给出 `collected=true` 和 `mark_type=5`，不回显 `securityId`。取消收藏和收藏列表缺少脱敏协议，不在本命令里猜测。

```bash
boss hr collect --geek-id <encryptGeekId> --security-id <securityId> --dry-run
boss hr collect --geek-id <encryptGeekId> --security-id <securityId> --yes
```

`hr` 组自身会设置 recruiter 角色，照抄提示无需再补 `--role`，也不会读取默认目录中另一套账号状态；当前平台不支持招聘者模式时，恢复命令固定 `--platform zhipin` 并保留原目录。

`boss hr resume` 默认返回结构化简历；`data.basic.gender` 仅转换已识别的整数编码，字段缺失、`null` 或未知值保留为空字符串，不推断候选人的性别。加 `--raw` 可读取原始响应。查看路径同时传 `--friend-id` 却漏了 `--exchange` 时仍按查看成功返回，但 `hints` 会说明该参数本次未使用，并给出 `hr resume --friend-id <friend_id> --exchange` 后继命令。 查看与 `--exchange` 都按写语义处理：`boss_view_geek` 端点声明 `effect: unknown` / `replay_safe: false`，平台返回未识别错误（`error.code=UNKNOWN`）时不归一成可重试的 `NETWORK_ERROR`，而是按「先核对、勿自动重试」返回；MCP 的 `boss_hr_resume` 同样不在静态只读白名单，超时 / 取消返回 `outcome_unknown=true` 并提示重复查看会再次消耗查看额度（Issue #3443，与向导按写动作派发同口径）。平台在响应体内回传 5xx（如 `{"code": 500}`）时同样按结果未知返回 `ACTION_UNCONFIRMED`（`recoverable=false`、`details.replay_safe=false`），不再给出「重试」；写前的 `friend_detail` / 沟通列表读取失败则相反，按只读契约保持可重试，并明确「未发送」（Issue #3446）。招聘者回复在调用 `sendText()` 前发现会话切换、编辑器加载等前置条件失败时返回 `MESSAGE_NOT_SENT`，携带 `send_attempted: false`、`request_sent: false`、`outcome_unknown: false`、`replay_safe: true`，页面恢复后可以安全重试；调用 `sendText()` 后仍按 `ACTION_UNCONFIRMED` 处理。

先在同一组候选人参数和话术后加 `--dry-run` 预览；操作者明确批准该候选人和话术后，才改为 `--yes` 发送。MCP 的 `yes` 默认不传，Agent 不得自行确认；预览本身不构成人工批准。

`greet` 按候选人和招聘职位的加密 ID 在本地原子预约，成功后记录已发送；响应丢失、进程退出或限流时保留预约，禁止自动重发。使用 `boss hr chat --job-id <id>` 核对会话，必要时在官方页面处理，不要删除记录来重发。

`hr chat` 的沟通列表接口只返回基础会话信息（friendId、姓名、updateTime 等），未读数、最后一条消息和时间按以下顺序补全：CDP 模式下先读聊天页里已加载的会话列表（geek-list 组件的 vue-rx 订阅 `list$` / `allList$`，只读页面内存，不发请求；只覆盖页面已滚动加载的会话，`hints.summary_sources.page_snapshot` 给出条数和 `has_more`，未读数只能从这里拿到）；页面里没有覆盖到的会话再调用最近消息接口 `userLastMsg`：按 friendSource 分组、每批 50 个串行请求，默认只补列表前 100 个会话（单来源最多 2 次最近消息请求，混合来源最多 3 次），`--summary-limit <n>`（0–300，0=不请求）可调整，任一批失败即停止；超出上限的会话按下面的兜底处理，`hints.summary_sources.last_messages_skipped` 标明条数。`last_time` 取消息的毫秒时间戳；`msg_status`（未读/已读）只对自己发出的最后一条消息有值，候选人发来的为 `null`。`hr last-messages` 同样分批，`--limit` 默认 100；都拿不到时 `unread` / `msg_status` / `last_msg` 为 `null`，`last_time` 退回会话的 `updateTime` 并标注 `last_time_source: "updateTime"`（这是会话更新时间，不一定是最后一条消息的时间）。每条记录的 `summary_source` 标明来源（`page` / `last_messages` / `friend_list`），`hints.summary_sources` 给出各来源条数和最近消息接口的错误（如有）。不再输出 `-`、`未知` 这类占位。`hints.total_unread` 是聊天页显示的未读总数（页面 `uncountTab$` 第 1 项，覆盖全部会话），`hints.unread_by_tab` 是原始分项计数（第 2、3 项含义未确认），`hints.total_unread_source` 标明来源；只读页面内存，页面不可用时均为 `null`。

`hr applications` / `hr chat` / `hr candidates` / `hr recommendations` / `hr last-messages` 的列表响应在信封 `pagination` 给出分页证据：`has_more` 只在平台返回布尔 `hasMore` 时为 `true` / `false`，缺失或类型不明确时为 `null`（`has_more_source=unknown`）；`total` 是本页返回条数（`total_kind=returned_page_count`），按实际提取出的联系人行计数（识别 `friendList` / `result` / `list` 三种容器），不代表平台全集。只有 `has_more=true` 才在 `hints.next_actions` 附加保留筛选条件的下一页命令；`null` 时 `hints.operator_actions` 说明不能仅凭本页条数判断是否还有记录。`hr last-messages` 用 `--friend-id` 直查时没有列表页，`pagination` 为 `null`。

`hr chatmsg` 用 `--max-msg-id` 游标向更早消息翻页，信封 `pagination` 相应给出游标证据：`has_more` 只在平台返回布尔 `hasMore` 时取 `true` / `false`，缺失或类型不明确时为 `null`（`has_more_source=unknown`）；`total` 是本页消息条数（`total_kind=returned_page_count`）；`next_max_msg_id` 是本页最旧的可用 `mid`，没有可解析的消息 ID 时为 `null`。只有 `has_more=true` 且存在游标时，`hints.next_actions` 才附加保留本次 `--count` 的下一页命令；`null` 时 `hints.operator_actions` 说明不能凭本页条数判断。游标分页没有页码，因此该命令的 `pagination` 不含 `page`。

`greet` 只发送首次招呼，不建立 MQTT 连接、不清理红点。成功返回 `sent=true`；若发送后本地记录失败，错误信封仍在 `error.details.sent=true` 保留已发送事实，不能因此重发。BOSS 外层 `code=0` 也可能返回权益拦截页；CLI 会识别这类业务拒绝，返回 `GREET_LIMIT`、`error.details.sent=false` 和脱敏平台提示，保留拒绝状态以阻止重发。平台可能按职位限制免费沟通人数，不能把调用方配置的日额度当作平台保证。`chat` / `last-messages` 中未知未读数保留为 `null`，不当作零。

`hr location` 向**已经存在**的候选人会话发送该职位的工作地点卡片。它不接受推荐卡片上的 `securityId`：真正发送前先读本次 `friend_detail`，用其中的会话级 `securityId` 和内部 `jobId` 调用 `POST /wapi/zpchat/message/sendJobLocation`（表单字段 `jobId`、`toUserId`、`securityId`），并且只发一次。不加参数时返回 `CONFIRMATION_REQUIRED`；`--dry-run` 只预览、不登录、不请求平台。`boss agent stop` 打开的 `automation/stop.json` 会在任何请求之前拒绝。同一 `friend_id` 已发送过记为 `LOCATION_ALREADY_SENT`；发送响应返回认证业务码 7 / 37 / HTTP 401、限流、5xx、负数或异常超大业务码、无法确认的业务码或顶层状态非 2xx 时，保留本地预约并返回不可重试的 `LOCATION_RESULT_UNKNOWN`，禁止自动重发；顶层状态非 2xx 时即使响应显式标注 `request_sent=false` 也保留预约；只有顶层状态正常或缺失且业务码为明确的合法非零码，或顶层状态正常或缺失且响应显式标注 `request_sent=false` 时才释放预约。成功信封的 `data.sent` 为 `true`，并给出 `job_id` / `job_name`，不回显 `securityId`。

```bash
boss hr location 10001 --dry-run
boss hr location 10001 --yes
```

`request-resume` 与 `resume --exchange` 在聊天页里调用官方组件完成动作，只点击本次动作新弹出的确认框。成功需要动作后回读聊天记录看到自己新发出的已知请求文案或已识别类型的动作卡片。只有 outgoing WS 帧、页面调用返回成功或未知手机号动作编号时不能确认发送；这些情况返回 `ACTION_UNCONFIRMED`（`recoverable=false`），`error.details` 附带页面日志、确认按钮状态、WS 统计与历史回读核对结果（`history_checked` / `history_matched_count` / `history_attempts` / `history_new_count` / `history_self_count` / `history_recipient_count`）。此时动作可能已经生效，先用 `boss hr chatmsg <friend_id>` 核实，不要直接重试。聊天记录证据也不证明接收方已收到或已读。换手机或微信时如果同时看到了求简历消息，成功结果会带 `side_effects: ["resume_request_detected"]`。`boss agent stop` 打开的 `automation/stop.json` 会在任何请求之前拒绝本次请求；请求抛出异常且无法证明未发出时返回不可重试的 `ACTION_UNCONFIRMED`，能证明未发出的异常按原错误码（参数 / 网络 / CDP 等）输出。动作前或回读时首次命中风险立即停止，不继续轮询；禁用或仍在加载的编辑器不会被强制开启，目标好友必须唯一匹配。

### 自动化停止与显式恢复

普通停止的向导如果绑定内部采集，`wizard --stop` 与后续 `wizard --status` 的 `hints.next_actions` 只提供同一数据目录下的 `crawl status` 和 `wizard --status`。先核对子任务与断点；若需要继续，由操作者在确认风险已解除后明确恢复。恢复会清除子任务的停止标记，Agent 不应自动执行。MCP 的 `boss_wizard` 使用同一契约；已记录的平台风控仍优先给出 `boss doctor` 和人工处理指引。

`boss agent stop --reason <原因>` 保存独立的停止标志，运行中的旧状态快照不能覆盖它。招聘者自动化在动作边界重新读取停止状态，每个已确认动作及时保存防重结果；风险、正常超时或中断时保存已取得的 checkpoint。平台请求已提交但没有确认结果时，先在官方页面核对，禁止自动重发。写动作派发前先落盘 `executing` 标记：请求发出后中断（Ctrl+C、进程被杀、页面风控）时该行保持 `executing`，下一轮按结果未知转成 `verification-required` 并打开熔断。停止判定同时读取 `automation/state.json` 的 `autonomy.circuit_breaker`：即使 `stop.json` 被手工移除，只要磁盘快照仍熔断，所有招聘写入口（`hr location`、`hr request-resume`、`hr reply`、`hr greet`、`hr accept-resume`、`hr resume` 的查看简历与 `--exchange`、`hr jobs online|offline`，以及 wizard / MCP 的同名写动作）都在派发前返回 `CIRCUIT_BREAKER_OPEN`；`--dry-run` 预览同样拦下（与 `hr location` 一致）。状态损坏同样按熔断处理（Issue #2612）。被熔断拦住的写命令只把只读的 `agent stats` 列入机器下一步，会关闭熔断的 `agent run --resume` 只作为 `operator_actions` 的人工指引（与预算熔断分支同口径，Issue #1520）。自动化的页面写动作返回 `ACTION_UNCONFIRMED` 时，本轮事件记为 `PLATFORM_VERIFICATION_REQUIRED` 并打开熔断，对应待执行项标记为 `verification-required` 退出 `pending` 队列；`--resume` 不会把它变回待执行，避免重发可能已生效的动作。

`boss --role recruiter agent stats` 的 `today_executed` 按本地日历日统计：把 `action-log.jsonl` 中带时区的 ISO 时间戳换算到本地时区后与本地今日比较；历史无时区时间戳按其墙上日期视为本地日期，无法解析或非字符串的时间戳不计入。其余 `events` / `auto_executed` / `dry_run` 等计数口径不变。

直接扫描路径（没有待执行队列行）同样在派发前把 `automation/state.json` 会话里的 `inflight_action`（动作、消息 hash、时间、会话 ref）落盘；发送成功后与 `questionnaire_sent_at` / `follow_up_sent_at` / `exchange_contact_at` 一起原子清除。发送后进程被杀或 checkpoint 撞控制锁时标记保留，下一轮不再凭 transcript 重新决策，直接转 `verification-required`、打开熔断并给出核对指引；只有确定请求未发出的异常（聊天页 / CDP 不可达、`request_sent=false` 的预算停止）才释放标记。暂停自动化周期并在官方聊天页核对结果。确认已发出时，先在 `automation/state.json` 写入该会话对应的 ISO 格式阶段时间（`questionnaire_sent_at` / `follow_up_sent_at` / `exchange_contact_at`）。如果 `automation/pending-actions.jsonl` 有对应队列行，再把它标记为 `executed`。确认未发出时，如果有对应队列行，把它恢复为 `pending`。完成上述更新后，删除该会话的 `inflight_action` 标记。只要还有 `verification-required` 队列行，自动化就会跳过该会话的扫描和队列写入（Issue #2452）。

`--dry-run` 只预览决策，不改写任何业务状态：`automation/state.json` 里的对话阶段字段（`questionnaire_sent_at` / `follow_up_sent_at` / `exchange_contact_at`）与 `inflight_action` 标记不会因演练而更新，`pending-actions.jsonl` 里已批准项保持 `pending`，`interview-leads.csv` 也不会追加演练产生的线索。因此先 `--dry-run` 预览、再真实运行，得到的动作序列与从未预览过时一致。预览遇到上一轮中断遗留的 `executing` 行时同样不改写它、不打开熔断，只报告真实运行会把它转为 `verification-required` 并要求人工核对。

招聘自动化命令的后继与恢复提示显式携带原 `--data-dir` 与 `--role recruiter`：`agent run` / `train` / `stats` / `control` / `stop` 与 `agent review list|approve|reject`、`agent pending list` 的 `hints.next_actions`、终端 `next_steps`、`agent control` 返回的 `data.commands`，以及复核项缺失、`automation` 配置损坏时的 `recovery_action` 都指回同一份 `automation/` 状态。`agent` 组不在 `hr` 组下，重放招聘者命令必须显式带角色，否则会按候选人角色读取另一套本地状态。候选人侧的 `agent crawl` 后继命令只保留目录、不强制角色；AI 未配置时给出的 `ai config` 与 AI 匹配失败后的重试命令同样保留目录。

在同一浏览器、同一账号完成官方验证并确认原先受阻页面正常后，由操作者明确恢复：`boss --role recruiter agent run --resume`。该选项解除本地停止状态并复用已确认动作与队列，不代表平台风险已经解除；普通 `agent run` 不解锁。MCP `boss_agent_run` 的 `resume` 默认 `false`，Agent 只有收到操作者明确恢复指令后才可设置为 `true`；恢复必须显式传 `dry_run=false`，与预览（默认 `dry_run=true`）同时给出会在入口返回 `INVALID_PARAM`。wizard 和 crawl 的可恢复 run 继续使用各自的 `--resume <run_id>` / `crawl resume <run_id>`；已被 `wizard --stop` 置为 `stopped` 的 run 保持终止，应新建 workflow 或恢复其内部任务。`wizard --stop <run_id>` 可重复执行：外层停止已经落盘、内部采集停止尚未写完时，重试会补齐停止传播，不会恢复或重跑业务步骤；不存在的任务仍返回 `WORKFLOW_NOT_FOUND`；已完成的任务返回 `WORKFLOW_ALREADY_FINISHED`，给出 `wizard --status <run_id>` 的结果读取指引。写动作结果无法重放时，步骤错误会把 `replay_safe: false` 写入断点：`ACTION_UNCONFIRMED` 表示平台响应无法确认；`LOCAL_STATE_WRITE_FAILED` 覆盖三类语义，需按 `error.details` 区分——`sent` / `applied` / `greeted` 为 `true` 是平台已确认成功、仅本地记账失败，`request_sent` 为 `false` 是已证明未发出或平台明确拒绝、但本地预约未释放，`outcome_unknown=true` 是平台可能已生效但自动化状态未落盘。`--resume` 不会重跑该步骤，只返回原失败与核对指引，确认平台实际状态后应新建 workflow。写请求发出之前，该动作的「结果未知」与核对命令就已经落在执行中的步骤上：执行进程在结果确认前被终止（被 kill、终端关闭、断电）时，步骤会停在 `running` 但带有这条记录，`--resume` 同样不重放，而是把步骤与 run 记为失败并返回 `ACTION_UNCONFIRMED`；只读步骤与尚未走到写请求的中断照常重跑。执行期间查询 `--status` 看到 `running` 步骤带 `ACTION_UNCONFIRMED` 即表示该写请求在途。客户端在写前只读阶段失败时（响应带 `__cli_error_stage__: precheck`，如聊天页发送前的 `friend_detail` 读取）相反：向导撤销预落的写标记，按只读契约归一成可重试的 `NETWORK_ERROR`，与 CLI `hr reply` / `hr request-resume` / `hr resume --exchange` 同口径，不再把一次从未发出的写钉成「结果未知」；阶段名只认精确字符串，缺失或类型漂移时保持写语义（Issue #3449）。失败的 run 若待执行步骤的结果无法重放（`replay_safe: false`），`--status` / `--stop` 的 `hints.next_actions` 不再给 `--resume`，只给 `--status` 与新建 workflow；与 TTY「恢复已有任务」列表的筛选口径一致。同一数据目录上的并发 `agent run` 由执行锁串行化：另一个进程正在执行时，本次调用在发出任何请求前返回 `AUTOMATION_RUN_BUSY`；`agent review approve|reject` 同样与执行中的周期互斥，避免整文件回写的旧快照吞掉刚入队的动作。执行周期内若控制锁被 `agent stop` 等命令占用，平台动作可能已经发出：此时返回 `LOCAL_STATE_WRITE_FAILED`（`outcome_unknown: true`、`replay_safe: false`），恢复指引为先核对官方页面、不自动重发；队列里已确认的动作不会重发，但熔断状态可能落后。`--dry-run` 与 `--resume` 入口的冲突没有产生平台动作，仍返回 `AUTOMATION_BUSY`。风控（`ACCOUNT_RISK` / `ENVIRONMENT_RISK`）落盘的 workflow 断点不再把 `--resume` 交给 Agent：`--status` 的 `hints.next_actions` 只给 `boss doctor`，`hints.operator_actions` 按 `RISK_ERROR_CONTRACTS` 给出真人核对说明；操作者处理完官方页面并清除本地风险锁后仍可显式 `--resume`，锁未清除时请求在发出前被拦下（Issue #2608）。run 级或在途步骤的写前标记漂移（步骤停在 `waiting_input`、run 级 `ACTION_UNCONFIRMED`、错误码大小写变化）同样按结果未知阻断，不再 fail-open 重发写请求（Issue #2609）。

MCP 的长运行使用异步子进程，运行期间仍能调用停止/状态工具。取消或超时会尝试中断并回收子进程；写操作被强制终止后可能有未知副作用，`error.details.outcome_unknown=true` 时不可自动重试；只读工具（如 search / show / status）返回 `outcome_unknown=false` 与 `replay_safe=true`，确认子进程已退出后可直接重试。`boss_hr_greet` / `boss_hr_collect` / `boss_hr_location` / `boss_hr_accept_resume` 只有在显式 `yes=true` 且未开启 `dry_run=true` 时才可能派发平台写入：不带 `yes=true` 且非预览的调用会在认证和平台请求前被确认门（`CONFIRMATION_REQUIRED`）或更早的停止 / 参数 / 重复记录守卫拦下，`dry_run=true` 只做预览；这些调用都不会派发写入，因此超时、取消或输出不可解析时返回 `outcome_unknown=false` 与 `replay_safe=true`，避免把调用引向不存在的平台写入；静态 `readOnlyHint` 仍为 `false`，未开启预览的 `yes=true` 写调用中断仍按结果未知处理。`CLI_ERROR` 同样带这组字段：底层 `boss` 没能启动（不在 MCP server 的 `PATH` 中、`--boss-bin` 路径有误）时进程从未运行，返回 `outcome_unknown=false` 并提示修正安装或 `boss-mcp --boss-bin`；子进程运行后没有输出 JSON 信封时，写工具按结果未知处理（`outcome_unknown=true`），只读工具为 `outcome_unknown=false`；输出的对象缺键、`ok` 不是布尔、`ok` 与退出码矛盾或失败信封缺错误码时同样按 `CLI_ERROR` 收口。宿主追加的可执行文件路径与全局选项在启动前校验，含 NUL / 孤立代理项时返回 `INVALID_PARAM`（`outcome_unknown=false`），子进程不会启动。正常返回的 wizard 超时保留可恢复结果，MCP 等待覆盖其显式超时及保存进度的宽限期；显式超时上限为 900 秒，超过上限的取值在启动子进程前以 `INVALID_PARAM` 拒绝。`--status` / `--stop` 不接受 `--timeout`。工具入口还会按 `inputSchema` 校验条件必填字符串、数值上下界与数组元素长度，空 `run_id` / `job_id` / 标签、越界数值都在调用 CLI 之前返回 `INVALID_PARAM`。工具参数映射保留写工具的显式空串（如 `boss_greet` 的 `message`、`boss_batch_greet` 的筛选项、`boss_hr_candidates` 的 `city` / `job_id`），由 CLI 在平台调用前按 `INVALID_PARAM` 拒绝，不再静默按未传处理（Issue #2615）。

平台要求招聘者先在会话里发过消息，换电话/换微信按钮才会解锁（求简历不受限）。交换前会先看按钮组件是否处于禁用状态（`disabled` 属性、`aria-disabled`、`disabled`/`gray` 等 class、`pointer-events: none`，或组件 props/data 里的禁用标记）；页面上判断不了时，再看动作前读到的完整聊天记录里有没有你发出的消息。确定未解锁时不调用页面交换动作，直接返回 `EXCHANGE_NOT_AVAILABLE`（`recoverable=true`），先回复候选人再试即可；信号拿不准时不拦截，按原流程执行。

### 接收与下载附件简历

先用 `boss hr chatmsg <friend_id>` 核对消息。`accept-resume` 的 `--message-id` 是“对方想发送附件简历”的请求消息 `mid`，不是候选人 ID，也不是附件 ID。先加 `--dry-run` 可离线预览目标（不验证消息状态）；操作者批准后才加 `--yes`。命令重新读取消息和当前会话，确认发送方、请求类型及未处理状态后，单次调用 `exchange/accept`，不自动重试写请求、不新建 MQTT。只有外层 `code=0` 且 `zpData.status=0` 才返回 `accepted=true`；异常或额外确认状态不能当作已同意，需在官方页面核对。

未确认的同意结果使用 `RESUME_ACCEPT_RESULT_UNKNOWN`，保留 `accepted=null`、`recoverable=false`，禁止自动重发；已识别的登录或风险错误仍保留各自错误码，也不自动重试同意操作。未加 `--yes` 时返回 `CONFIRMATION_REQUIRED`，先取得对具体操作的明确批准，不能由 Agent 自行补确认。

同意后，再读取聊天记录，找到附件卡片（`body.hyperLink.hyperLinkType` 为 `1` 或 `9`）。将**附件消息的 mid** 交给下载命令，不能复用请求消息的 mid：

```bash
boss hr accept-resume <friend_id> --message-id <request_mid> --dry-run
boss hr accept-resume <friend_id> --message-id <request_mid> --yes
boss hr chatmsg <friend_id>
boss hr download-resume <friend_id> --message-id <attachment_mid> --output ./resume.pdf
```

下载只支持普通 BOSS 会话（`friendSource=0`），从已收到的卡片读取 `id/encryptId`、`authType`，使用当前会话 `encryptUid` 检查 `preview/check.json`。不可见、过期或返回异常时停止；不能在线预览不等于不能下载。只访问固定的官方 `docdownload.zhipin.com` 地址，不请求卡片任意 URL，不跟随下载重定向、不修改邮箱、不自动同意或索要简历。最大 20 MiB，按文件内容识别 PDF、DOC、DOCX、PNG、JPEG；输出扩展名须匹配，父目录须已存在。以 `O_CREAT|O_EXCL`、私有权限创建文件，不覆盖已有文件，不依赖硬链接；写入异常时清理本次创建的未完成文件，但不保证进程被强制终止后的清理。结果不暴露临时下载凭据。文件签名识别不等于病毒检测，附件仍应视为不可信文件。

二进制下载返回 HTTP 401/403 时使用 `AUTH_REQUIRED`。下载中的 `AUTH_REQUIRED`、`TOKEN_REFRESH_FAILED`、`NETWORK_ERROR` 按 `boss schema` 返回恢复指引，处理登录或网络问题后可重试下载；未识别的平台错误映射为 `NETWORK_ERROR`。`ACCOUNT_RISK`、`ENVIRONMENT_RISK` 仍须停止自动化，不自动登录、刷新或重试。下载可恢复不代表可以重发同意请求。

两条命令均复用 CLI 原生认证。协议来自网页 v11308 静态代码，本次整合使用离线回归测试，不代表所有账号和风控场景均可用；网页的同意接口还注入动态 `sigx`，当前 HTTP 路径不伪造指纹，若被拒绝则停止，不自动启动浏览器绕过验证。MCP 对应 `boss_hr_accept_resume` / `boss_hr_download_resume`，同意与下载成功是两个独立状态，不等于对方已读或红点已清理。

## 简历与 AI

| 命令 | 说明 |
|------|------|
| `boss resume init/list/show/edit/delete/export/import/clone/diff/link/applications` | 本地简历管理 |
| `boss ai config` | 配置 AI 服务 |
| `boss ai local status` | 查看本地模型配置、推荐模型和导入登记 |
| `boss ai local configure --runtime ollama --model qwen3:14b` | 配置本地 Ollama OpenAI 兼容服务 |
| `boss ai local pull --model qwen3:14b --confirm-download` | 显式下载本地模型权重 |
| `boss ai local smoke` | 调用本地模型做一次健康检查 |
| `boss ai analyze-jd [JD_TEXT] --resume <name> [--job-id <job_id>]` | 分析岗位要求（JD 文本或缓存中的职位描述二选一） |
| `boss ai polish` | 润色简历 |
| `boss ai optimize` | 针对目标岗位优化 |
| `boss ai suggest` | 求职建议 |
| `boss ai reply` | 生成招聘者消息回复草稿 |
| `boss ai interview-prep` | 基于 JD 生成模拟面试题 |
| `boss ai chat-coach` | 基于聊天记录给沟通建议 |
| `boss ai cover-letter` | 基于本地简历与目标岗位起草求职信/自我介绍（仅草稿，不发送）；`--review-rounds` 0=单次生成（默认），1-3=最多评审-修订轮数（硬上限 3） |

`boss ai cover-letter --review-rounds N`（0-3，默认 0）：0 只调用一次模型、输出与旧版一致；1-3 在草稿生成后逐轮评审并按需修订，提前满足或达到上限即停止，最终输出追加 `review_rounds_used`、`review_rating` 与 `review_history`。

> 支持 Claude 4.7 / GPT-5 / DeepSeek-V3 / Qwen3 等最新模型，详见 [推荐模型与入口](integrations/ai-models.md)。

AI 配置项（`boss ai config` 查看与设置）：

| 配置项 | 默认值 | 含义 |
| --- | --- | --- |
| `ai_provider` / `ai_model` / `ai_base_url` | `null` | 提供商、模型名与自定义端点 |
| `ai_temperature` | `0.7` | 生成温度 |
| `ai_max_tokens` | `4096` | 单次请求的输出上限 |
| `ai_timeout_seconds` | `60` | 单次 AI 请求的客户端等待上限（秒），正整数；超时返回 `AI_TIMEOUT`，用 `boss ai config --timeout-seconds` 调大，或调小 `--max-tokens`、换更快的模型 |

手工编辑 `ai/config.json` 写入非法类型或越界值（字符串、数组、`0`、负数）时，`ai config` / `ai local status` 与执行路径一致返回 `CONFIG_INVALID` 并给出修复命令，不会静默套用默认值。

简历名是自由文本，可含空格、引号与 shell 元字符。所有以简历名为参数的后继提示（`resume show` / `edit` / `export` / `delete`，含错误消息正文）都按 POSIX shell 规则转义，`shlex.split` 后还原为同一个名字；`resume list` 与 `resume show` / `clone` 遇到损坏文件返回 `RESUME_FILE_INVALID`，给出的 `resume delete` 提示同样可直接复制执行。空名以及拼成 `<name>.json` 后超过文件系统文件名上限的名称，在 `resume`、`ai`、`agent crawl` 与向导入口都按 `INVALID_PARAM` 拒绝，不会先访问路径再把 ENAMETOOLONG 报成「简历损坏」或带出本机绝对路径。

本地简历全部存放在 `--data-dir` 的 `resumes/` 下，因此简历族的后继与恢复提示都显式携带该目录：`resume init` / `list` / `show` / `edit` / `delete` / `export` / `import` / `clone` / `diff` / `link` / `applications` 的 `hints.next_actions`、终端 `next_steps`、错误的 `recovery_action`，以及损坏文件的 `operator_actions` 都指回产生这份简历的目录；`resume link` 后继的 `apply`、取参用的 `search` 与 `init` 后的 `me` 也在同一目录。换一个工作目录照抄提示时，仍操作同一份简历与职位关联，而不会在默认目录另建一份或读取另一个账号的缓存。

AI 命令同样读取 `--data-dir` 中的 AI 配置、`resumes/`、候选池与详情缓存，因此整个 `ai` 命令族的后继与恢复提示都显式携带该目录：`ai config` / `ai local status|configure|pull|import|smoke` 的 `hints.next_actions` 与终端 `next_steps`，`ai analyze-jd` / `polish` / `optimize` / `suggest` / `fit` / `reply` / `interview-prep` / `chat-coach` / `suggest-keywords` / `resume-optimize` / `cover-letter` 的后继命令，以及 AI 未配置、API 报错、缺 JD、`CACHE_MISS`、候选池为空、下载未确认时的 `recovery_action` 都指回同一份配置与简历。照抄提示时不会把新密钥写进默认目录，也不会读取或写入另一个账号的候选池缓存。

`boss ai analyze-jd --resume <name>` 的 `JD_TEXT` 与 `--job-id` 必须且只能提供一个：`JD_TEXT` 支持 `@文件路径`（缓存内容按原文使用，不展开 `@file`）；`--job-id` 从 `--data-dir` 的职位详情缓存读取 JD，未缓存时返回 `CACHE_MISS`，恢复动作给出 `detail <security_id> --job-id <job_id>` 拉取缓存后重试。两者同时提供或都未提供均返回 `INVALID_PARAM`。

## 系统管理

| 命令 | 说明 |
|------|------|
| `boss config list/set/reset` | 配置管理 |
| `boss clean` | 清理缓存；`--all` 清理全部缓存并删除防重记录（含未过期搜索缓存、打招呼/投递记录、招聘者打招呼记录、职位描述缓存和工作地点发送记录），之后可能重复招呼或发送，不能用于只清理单个预约；`--risk-lock` 在用户确认官方目标业务页恢复后显式清除本地风险锁，`--dry-run` 不解除锁，不宣称平台解封；`--pending-claims <reference>` 按释放失败信封中的标识清除本次 greet/apply 预约；`--pending-recruiter-greet <geek_id> <job_id>` 按招聘者招呼信封中的标识清除该候选人的 pending 预约；`--pending-recruiter-location <friend_id>` 按招聘者工作地点信封中的会话标识清除 pending 预约；三个 `--pending-*` 选项只处理指定预约，不连带清理默认缓存或历史文件，且须单独执行，不能与 `--all` / `--privacy` / `--risk-lock` / 显式 `--days` 同时使用 |
| `boss stats` | 投递转化漏斗统计（累计 / 窗口 / 本地日历日今日计数：greeted、applied、shortlist、watch_hits） |
| `boss export <query>` | 导出结果（CSV/JSON/HTML，支持 `--url` 网页筛选；`--welfare` / `--active` 与 `search` 同口径，逐个查详情后过滤） |

`boss stats` 的 `data` 包含 `funnel`（累计）、`window`（最近 `--days` 天滚动窗口）、`today`（本地时区当日 00:00 至今）与 `conversion`；`today` 与 `window` 键集一致（`greeted` / `applied` / `shortlist` / `watch_hits`），按本地日历日划分，不受 UTC 日期或固定 86400 秒偏移影响。缓存尚未建立时 `today` 仍返回全 0，并保留 `note`；TTY 与 HTML 报表同步展示今日计数。

`clean --dry-run` 返回的执行提示会去掉 `--dry-run`，保留本次 `--data-dir` 与清理范围：普通清理保留 `--all` / `--privacy` / `--days`，定向清理只保留对应的 `--pending-*` 标识，不附加 `--days`。路径会正确转义，照提示执行时仍操作预演的数据目录与清理范围。清理后的登录、自检提示也沿用该目录。带 `--risk-lock` 的预演只在 `hints.operator_actions` 提供保留范围的人工执行命令。

`clean --pending-claims <reference>` 只清除释放失败信封中 `error.details.claim_reference` 指定的本次 greet/apply 预约；该标识仅在请求可证明未发出或平台明确拒绝、但本地预约释放失败时返回。其他账号、其他动作、在途或结果未知的预约以及成功记录均保留。每次新建预约使用不同标识，因此旧指引无法删除后续新预约；该选项不并入 `--all`，也不连带清理搜索缓存、索引缓存、过期聊天快照或导出文件，且不能与 `--all` / `--privacy` / `--risk-lock` / 显式 `--days` 混用。`--dry-run` 只预览指定预约，执行指引保留标识与数据目录。若本地状态无法读取而拿不到标识，信封会要求备份缓存并联系维护者，不提供批量清理或直接重发指引。

`clean --pending-recruiter-greet <geek_id> <job_id>` 同样来自 `hr greet` 的 `LOCAL_STATE_WRITE_FAILED` 信封：只删除该候选人与职位组合的 pending 预约，已发送或权益受限的去重记录不动，也不影响其他候选人、求职者侧预约、搜索缓存、索引缓存、过期聊天快照或导出文件。招聘者表没有随机 claim_reference，所以恢复指引携带这两个信封字段；先备份数据目录，用 `--dry-run` 预览后再执行。该选项只处理该预约，不能与 `--all` / `--privacy` / `--risk-lock` / 显式 `--days` 混用，也不进 MCP 工具参数面，须由真人判断。

`clean --pending-recruiter-location <friend_id>` 来自 `hr location` 的同类信封：只删除该会话的 pending 工作地点预约，已发出的卡片记录、其他会话与默认缓存 / 历史文件均不变。同样先备份、预览再执行；只处理该预约，不能与 `--all` / `--privacy` / `--risk-lock` / 显式 `--days` 混用，也不进 MCP 参数面。

`config list` / `get` / `set` / `reset` 的后继命令与 `INVALID_PARAM` 恢复提示保留本次 `--data-dir` 与平台：未知配置项、非法取值与写入成功后的 `config get` / `config list` / `config set` 示例都携带经过 shell 参数转义的绝对目录，照抄即读写同一份 `config.json`，不会在默认目录另建配置。TTY 的「下一步」列表按字面渲染命令文本，目录含 `[bold]` 等 Rich 标签时不会被改写或中断输出。

`config get` / `config list` 的 `value` 对结构化键（`automation` / `crawl`）同样返回运行时生效值：与标量键同口径，展示「默认 + 覆盖」合并后的完整字典（如只配 `mode` 时也能看到正在生效的 `human_review_threshold` / `auto_execute_threshold`），`automation` 走 `agent run` / `train` 的同一解析器、`crawl` 与采集命令共用同一合并。config.json 里确有该键的覆盖时，原始覆盖片段另在 `override` 字段给出；无覆盖的键不带该字段，标量键输出结构不变。手工改坏的 `automation` 段无法合并出可信生效值时，`value` 退回原始覆盖并带 `override`，`config reset` 仍是修复入口。

`stats` / `interviews` / `cities` / `platforms` 的后继提示同样保留本次 `--data-dir`：漏斗统计的 `search` / `apply` / `pipeline` / `follow-up` 与 HTML 报表内的建议、面试列表后的 `search`、城市列表后的 `search --city`、平台清单逐个生成的 `--platform <名称> status`（以及兜底 `status` / `schema`）都携带经过 shell 参数转义的绝对目录，照提示执行时读写同一份缓存、登录态与索引。

`platforms` 提供的 `schema` 提示还会携带本次解析出的 `--role`，以免跟随提示时回到配置里的默认角色。

### 平台配置校验

`boss config set platform <名称>` 按当前平台注册表校验，内置可用值为 `zhipin`。已移除的平台、未知值和空值返回 `INVALID_PARAM`，不会创建或修改配置文件。

```bash
boss config set platform zhipin
```

若旧配置已经包含不支持的平台，仍需显式选择可用平台后修复，不会自动切换平台或读取其他平台的凭据：

```bash
boss --platform zhipin config set platform zhipin
```

结构化配置项 `automation`、`crawl` 必须以 JSON object 传值，例如 `boss config set automation '{"mode": "training"}'`；标量文本会被拒绝并返回 `INVALID_PARAM`，不会写入配置文件。`automation` 的内容还会按运行时解析器校验，非法枚举或数值（如 `mode` 拼错、阈值不是数字）同样返回 `INVALID_PARAM` 且不落盘。手工编辑 `config.json` 造成该键不是对象或 `automation` 内容非法时，`boss agent run` / `train` 返回 `CONFIG_INVALID` 并给出 `boss config reset automation` 修复入口，不再以 traceback 退出。`config.json` 本身读不出来（权限不足、路径被同名目录占用）时，任何命令都在启动阶段返回 `INVALID_PARAM` 并在消息里给出文件路径；写配置失败（目录只读、磁盘已满）返回 `LOCAL_IO_ERROR`，同样不落盘、不以 traceback 退出。文件内容不是合法 JSON 或不是对象时同样在启动阶段返回 `INVALID_PARAM`，消息给出文件路径与出错行列；这类损坏需要手动修正或删除该文件（删除后所有配置回到默认值），`config set/reset` 本身也依赖可读取的配置文件。

### 共享请求预算与冷却

同一 `data_dir` 的 CLI、Python 客户端、MCP 子进程与 crawl 共用本地执行锁和滑动 60 秒预算。一次主动操作持锁至响应分类结束；失败尝试与允许的只读重放也消耗预算。进程退出释放执行锁，但不重置预算、冷却或平台风险锁。

| 配置项 | 默认值 | 含义 |
| --- | --- | --- |
| `request_delay` | `[30.0, 60.0]` | 实例内间隔范围；高斯采样限制在该范围，额外停顿仍可能延长间隔 |
| `request_max_per_minute` | `20` | 共享滑动 60 秒窗口内的主动操作上限，必须为正整数 |
| `request_wait_timeout` | `120.0` | 每次申请执行锁、节流、预算和冷却的总等待上限（秒）；workflow 截止时间更早时优先停止。实际生效值不低于「`request_delay` 上限 + 15 秒」，显式调小也不会让刻意节流必然超时 |
| `request_budget_dir` | `null` | 默认使用当前 `data_dir`；绝对路径可将多个数据目录显式加入同一预算组 |
| `daily_greet_limit` | `0` | 本地每日打招呼上限；`0` 表示不限制，必须为非负整数。按本地时区日历日统计已成功招呼数，达到上限时 `greet` / `batch-greet` 返回 `LOCAL_GREET_LIMIT`，向导 `greet` goal 在发送前失败并保存检查点 |

如多个本地任务需要共用一组限制，可先配置组目录，再将成员指向它：

```bash
boss --data-dir /path/to/request-group config set request_max_per_minute 20
boss --data-dir /path/to/account-a config set request_budget_dir /path/to/request-group
boss --data-dir /path/to/account-b config set request_budget_dir /path/to/request-group
```

显式预算组采用组目录 `config.json` 中的上限和等待时限，发送间隔不低于组的 `request_delay` 下限。组内共享风险阻断，但登录态仍保存在各自目录。`status` / `doctor` 展示有效风险状态；确认目标业务页恢复后，由用户执行的 `clean --risk-lock` 清理当前目录及预算组的风险锁，`--dry-run` 不清锁，预算与冷却数据库保留。

HTTP `429` 或业务 code `9` 会保存共享冷却，支持 `Retry-After` 的整数秒数或 HTTP 日期；无效或缺失值使用有界退避。等待期间和实际发送前重新检查风险、停止与超时。申请失败返回七键错误信封 `REQUEST_BUDGET_EXHAUSTED`，`error.details.request_sent=false` 只表示本次主动操作未发出；可能附带 `retry_after_seconds`。保留 checkpoint，处理冷却或并发任务后显式恢复，不循环重试或清除风险锁。若写操作已经发出、确认回读才因预算或停止中断，结果保持 `ACTION_UNCONFIRMED`，通过 `confirmation_stop` 说明原因，先核对实际结果。

计量覆盖接入预算的 HTTP dispatch、浏览器 fetch / 首页导航 / 招聘者前端动作、附件下载，以及 crawl 的导航、分页动作、页面 fetch 和 CDP fallback；不同尝试分别计数。这是主动操作预算：一个页面动作可能产生多条网站请求，浏览器自主资源、轮询、自动重定向和认证启动内部请求未逐包计量，也不会按公网 IP 自动发现或合并其他进程。该机制限制本地负载，不保证平台接受访问，也不解除平台封禁。

`--delay`、`request_delay` 和 `batch_greet_delay` 必须是有限数值且满足 `0 <= 下限 <= 上限`；`daily_greet_limit` 必须是非负整数（拒绝负数、布尔值、小数或字符串）；非法配置返回 `INVALID_PARAM`，不会写入配置文件。`config set` 对 `request_delay` / `batch_greet_delay` 同时接受逗号写法（`boss config set request_delay 60,120`）与数组写法（`boss config set request_delay "[60, 120]"`，即 `config get` / `config list` 展示的形式），读到的值可以原样写回。已有非法配置仍可通过 `config set/reset` 修复。显式 `--delay ""` / `--cdp-url ""` 同样按参数错误拒绝，不会回落到配置文件；只有省略选项时才使用已保存的值。

## 搜索筛选参数详解

```bash
boss search "golang" \
  --city 广州 \             # 城市（44 个可选，含「全国」）
  --salary 20-50K \         # 薪资范围
  --experience 3-5年,5-10年 \ # 经验要求（支持逗号多选）
  --education 本科,硕士 \    # 学历要求（支持逗号多选）
  --scale 100-499人 \       # 公司规模
  --industry 互联网 \       # 行业
  --stage 已上市 \          # 融资阶段
  --welfare "双休,五险一金" \ # 福利筛选（AND 逻辑）
  --active 3d \             # HR 活跃度下限（也认 3day、3日）
  --exclude-company "外包,人才派遣" \ # 本地排除公司名包含关键词的职位
  --sort score              # 按本地 match_score 降序
```

`--salary` 使用平台薪资档位（如 `10-20K`、`20-50K`）。本地预筛与匹配评分解析职位薪资和期望区间时，`10k-20k`、`10K-20K` 等双侧带 K 的写法会按完整区间解析，也支持日薪 `200-300元/天`、`￥150-200/天`、`150元/天`、`日薪150-200` 等格式；日薪按每月 22 个工作日折算为月薪 K（日薪元 × 22 / 1000），例如 `200-300元/天` 折算为 `4.4-6.6K`。

`--experience` 支持逗号分隔多选，并识别常见别名：`应届生`、`应届毕业生`、`在校/应届` 与 `应届` 等价；`1年以下` 同 `1年以内`；`不限` 同 `经验不限`。`在校生` 解析为平台码 `108`（与平台筛选一致），本地经验阈值比较时按应届档位处理。未知标签仍返回参数错误并提示可选值。

`--exclude-company` 是本地结果过滤，不会拼进平台搜索请求：支持英文逗号、中文逗号或顿号分隔多个公司名，拆分后去除首尾空白、忽略空项并按不区分大小写去重。只检查结果的 `company` 字段（必须为字符串；缺失、`null` 或非字符串不匹配也不报错），使用 Unicode casefold 做子串匹配，任一排除词命中即剔除，不做拼音或别名匹配。过滤在排序、写索引快照、通知与分页计数之前完成，`pagination.total`、终端表格和索引快照都只包含过滤后的结果。显式传入选项但没有非空公司名（如空串、纯空白或只有分隔符）返回 `INVALID_PARAM`；不传该选项时行为与缓存键保持原样。

也可以先在 BOSS 直聘网页上手动选好筛选条件，再复制搜索页 URL 给 CLI：

```bash
boss search --url 'https://www.zhipin.com/web/geek/jobs?query=Golang&city=101280100&experience=104,105'
boss export --url 'https://www.zhipin.com/web/geek/jobs?query=Golang&city=101280100' --count 50 -o jobs.csv
```

`boss export` 的 JSON 信封带 `truncated` 与 `stop_reason`，用于区分「取满请求量」与「本地扫描到上限」：`count_reached`、`platform_has_more_false`、`empty_page` 都表示结果完整；`page_budget_exhausted`（内部页数预算耗尽）与 `active_target_reached`（活跃度筛选在可判定范围内提前停止、未取满 `--count`）时 `truncated=true`，结果可能不完整，并附带对应的 `operator_actions`，同时 `hints.operator_actions` 给出缩小筛选条件的指引。`--format html` 直出没有信封，截断提示写到 stderr。向导 `candidate_export` 步骤的 `stop_reason` 使用同一组词汇，取满 `count` 时统一为 `count_reached`（Issue #3119）。

`export` 的成功后继与参数错误恢复提示保留本次 `--data-dir` 与平台：写完文件后的 `search` / `recommend`、`--format html --json` 与 CSV/stdout 的重导出示例，以及空 query / 空 `--url` / URL 解析失败的恢复命令都携带按 shell 参数转义的绝对目录，照抄提示仍使用同一登录态与缓存。

**福利筛选工作原理**：

1. 先检查职位福利标签（`welfareList`）
2. 标签不匹配时自动获取职位描述全文搜索
3. 自动翻页（最多 5 页）
4. 每个结果带 `welfare_match` 说明匹配来源，并带 `match_score` 供 `--sort score` 本地排序

支持关键词：`双休` `五险一金` `年终奖` `餐补` `住房补贴` `定期体检` `股票期权` `加班补助` `带薪年假`

英文关键词按 ASCII 词边界匹配（如 `Go` 不命中 `Google`、`SQL` 不命中 `MySQL`、`C++` 不命中 `C++Builder`），中文及含非 ASCII 字符的关键词保持子串匹配；匹配区分大小写。

**HR 活跃度筛选（`--active`）**：

可选档位 `online` / `today` / `3d` / `week` / `2w` / `month` / `half-year`，也认 `3day`、`3日`、`本周`、`两周`、`半年` 这类写法。平台文案按以下顺序比较，只保留不低于所选档位的职位：

在线 / 刚刚活跃 > 今日活跃 > 3日内活跃 > 本周活跃 > 2周内活跃 > 本月活跃 > 近半年活跃 > 半年前活跃

除上面的固定文案外，平台返回的数值型相对时间文案也会折算成距今天数后套用同一档位：`N分钟前` / `N小时前`（可带 `活跃` 后缀）归为「刚刚活跃」；`N天前` / `N日内`（以及 `N周前` / `N周内` 按 N×7 天、`N个月前` / `N个月内` 按 N×30 天、`N年前` 按 N×365 天，均可带 `活跃` 后缀）按天数落档：0 天=今日活跃、1–3 天=3日内活跃、4–7 天=本周活跃、8–14 天=2周内活跃、15–30 天=本月活跃、31–180 天=近半年活跃、180 天以上=半年前活跃。另外也认 `昨天活跃` / `昨日活跃`（1 天）、`前天活跃`（2 天）、`上个月活跃` / `上月活跃`（30 天），以及 `现在活跃` / `当前活跃`（归「刚刚活跃」）。无法识别的文案仍按第 5 条排除。

1. HR 在线（列表 `bossOnline` 为 `true` / `1`）直接满足任何档位；列表带 `activeTimeDesc` 时直接按文案判断（含上述数值型文案），都不查详情
2. **`online` 只看列表**：不查详情、只翻 1 页，请求量和普通搜索一样，**低风险场景推荐用它**
3. 其余档位遇到列表看不出的离线职位，需要**逐个**查职位详情（串行，每次间隔 5–10 秒；CDP 模式只走浏览器通道），明显更慢、触发平台风控的风险也更高。实测 BOSS 列表通常不带 `activeTimeDesc`，所以离线职位基本都要查详情；和 `--welfare` 同时用时一次详情请求同时判断两项
4. 翻页更克制：先看 1 页，结果不足 10 条且本页还有职位查过详情才继续，最多 3 页（和 `--welfare` 同用时沿用福利筛选的 5 页）；不读写搜索缓存。实际查了多少个详情写在 `hints.active_filter.detail_lookups`
5. 文案无法识别或详情没返回活跃度的职位会被排除，数量和原文写在 `hints.active_filter`
6. 结果新增 `boss_active_desc`（如“本周活跃”）；原有 `boss_active`（在线/离线）保持不变

`boss preset add <name> <query> --active 3d` 可以把档位存进预设。
