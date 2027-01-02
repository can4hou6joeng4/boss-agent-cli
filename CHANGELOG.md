# Changelog

本项目遵循 [Semantic Versioning](https://semver.org/)。

## [Unreleased]

### Changed

- 将招聘者 API 模块的端点来源注释改为中性本地规格描述，避免把维护性注释写成未经当前仓库验证的外部来源断言。

### Added

- `boss ai config` 新增 `worldrouter` OpenAI 兼容 provider 预设（默认端点 `https://inference-api.worldrouter.ai/v1`，同步更新 `--provider` 帮助文案、schema 描述、中英文模型接入文档与单元测试）。
- 本地每日打招呼上限：`config.json` / `boss config set` 新增 `daily_greet_limit`（默认 `0` 不限制，拒绝负数、布尔值与非整数）；按本地时区当天零点统计 `greet_records` 中已成功招呼数（与 `boss stats` 的 `today.greeted` 共用同一本地日与计数实现）。达到上限时 `boss greet`、`boss batch-greet` 与向导 `greet` goal（`candidate_greet`）在发出平台请求前返回/保存可恢复错误码 `LOCAL_GREET_LIMIT`（`error.details` 含 `limit` / `used` / `outcome_unknown: false` / `request_sent: false`）；`batch-greet` 剩余额度不足时只发送额度内候选，超出候选记入 `skipped` 并注明本地每日上限，`--dry-run` 不受限且不计数。同步更新 `boss schema`、MCP 工具描述、wizard 渲染文案与中英文命令/排错文档。
- `boss stats` 新增 `today` 计数（`greeted` / `applied` / `shortlist` / `watch_hits`），按本地时区当日 00:00 至今统计，与累计 `funnel`、滚动 `window` 在同一 SQLite 读取快照内查询；TTY 与 HTML 报表同步展示今日计数，缓存尚未建立时返回全 0。
- `boss detail` 输出补齐 `company_info`（行业 / 规模 / 融资阶段）：httpx 快速通道从 `brandComInfo` 归一，浏览器 `job_card` 兜底通道与 `JobDetail.from_api` 输出同形三键；字段缺失、类型漂移或纯空白归一为空串。TTY 详情面板仅在字段非空时展示，`boss schema` 与中英文命令参考同步说明。
- `boss detail` 新增 `--share-text`：成功结果的 `data` 追加 `share_text` 完整中文纯文本职位分享卡（职位、公司、薪资、地点、条件、技能、招聘人、工作地址、完整描述与职位链接），仅输出有效字段并清洗控制字符，不包含 `security_id` / `lid`，默认关闭；TTY 以独立的 `share text` 面板展示。MCP `boss_detail` 同步新增布尔参数 `share_text`，`boss schema` 与中英文命令参考同步说明。
- `boss search` 新增 `--exclude-company` 本地按公司名排除搜索结果：支持英文逗号、中文逗号或顿号分隔多个公司名，大小写不敏感子串匹配结果 `company` 字段（不发送给平台）；带该选项时跳过旧缓存读取以免绕过过滤，排序、索引快照与 `pagination.total` 仅含过滤后结果，下一页提示保留原选项值；MCP `boss_search` 与 schema 同步支持 `exclude_company`。
- `boss ai cover-letter` 新增 `--review-rounds`（0-3，默认 0）：0 保持单次生成与原有输出；1-3 在草稿后执行有界评审-修订循环（严格校验评审 JSON，支持提前停止与硬上限），输出追加 `review_rounds_used`、`review_rating`、`review_history`，并同步 MCP 参数映射与 `boss schema`。

### Fixed

- `hr download-resume` 解析附件消息链接时，畸形 URL（如未闭合的 IPv6 字面量）不再让 `urlsplit` 的裸 `ValueError` 逃出并落入可重试的 `NETWORK_ERROR`，而是按 `ResumeValidationError` 报 `INVALID_PARAM` 并指向 `hr chat` 核对消息。
- MCP 服务端 `--host` / `--allow-host` / `--allow-origin` 端口解析现在先剥离前导零再按有效位数（超过 5 位）拒绝，超长数字端口不再触发 CPython 4300 位整数转换上限并抛出裸 `ValueError`，而是按既有口径报端口范围错误。
- 输出脱敏识别非 ASCII 主机 URL 的 userinfo 口令时，端口位数改为先按长度（超过 5 位）拒绝再转换整数，超长数字端口不再触发 `ValueError` 并使错误信封脱敏失败。
- `boss export --search-url` 与向导的搜索 URL 解析现在与平台 URL 校验同口径：主机名与 scheme 大小写归一、允许单个尾点与默认端口（https 443 / http 80），拒绝非默认端口、userinfo 与非法端口（越界/非数字端口归为 `INVALID_PARAM` 的「搜索 URL 格式无效」）。
- MCP 本地输出中断恢复判定现在也识别短选项附着形式（如 `-o--report.csv`），`boss_export` / `boss_digest` 输出路径以 `--` 开头时不再误报为可能已产生平台写入。
- `crawl` Hook 清单解析现在只剥离 `sha256sum` 二进制模式标记的一个前导 `*`（`removeprefix`），不再用 `lstrip("*")` 把 `**hook_table.js` 之类的名字误认成白名单脚本并导致完整性校验失败。
- `boss doctor` 的源码开发者检查改用 `lstat` 判定 `pyproject.toml` 与 `scripts/quality_baseline.py`：元数据读取遇到权限等非 `FileNotFoundError` 错误时报告 `quality_baseline` 为「无法确认」的 `warn`，不再把不可读的 `pyproject.toml` 误判为安装包用户而整组跳过，也不再把不可读的基线脚本误报为「缺少脚本」。
- `boss search` 的 TTY 进度匹配行现在只剥离一个前缀 `✅`（`removeprefix`），不再用 `lstrip("✅")` 按字符集合误删正文自身的前导 `✅`。
- `boss doctor` 浏览器内核探测现在把条目元数据或完成标记读取遇到权限等非 `FileNotFoundError` 错误视为「无法确认」，而不是当作安装不完整引导重装；悬空符号链接、空目录与同名普通文件仍按确定性缺失处理。
- 浏览器 CDP 连接失败后的 `/json/version` WS 回退现在用 `is_valid_cdp_http_url` 判定候选是否为 HTTP 端点，而不是大小写敏感的 `startswith("http")`：显式传入大写 scheme 的 `HTTP://` / `HTTPS://` CDP 端点连接失败后不再跳过回退，畸形或非回环端点仍被拒绝且不会在回退判定处抛 `ValueError`。
- CDP 端点转 HTTP 基址现在按小写 scheme 比较并同时识别 `WS://`/`WSS://` 与 `HTTP://`/`HTTPS://`，IPv6 主机保留方括号、畸形端口返回 `None`，避免大写或 IPv6 端点漏建共享 CDP 基址而绕过共享浏览器保护或回退到默认 CDP 地址。
- `scripts/verify_release.py` 的安装探针输出解析遇到超长整数或极深嵌套 JSON 时报告 `安装探针输出无法解析` / 失败步骤，不再让裸 `ValueError` / `RecursionError` 逃出；`allow_failure` 命令的非零退出报告解析同样覆盖 `RecursionError`。
- 发布脚本的 TOML/JSON 解析边界收紧：`release_receipt.py` / `check_receipt_tags.py` / `package_portable.py` 读取极深嵌套 TOML 时不再让裸 `RecursionError` 逃出，按既定格式错误口径拒绝或报 `PortableBuildError`；`update_contributors.py` 解析 GitHub 响应遇到超长整数或极深嵌套 JSON 时转为可读 `ValueError`。
- 浏览器扫码登录在最终未取得可用 `stoken` 时拒绝落盘凭证，避免空 `stoken` 覆盖已有有效登录态。
- 招聘者最近消息批量查询只接受正整数 `friendId`：平台成功载荷中的 `0` / 负数以及映射键中的非正 ID 不再进入 `userLastMsg` 请求，避免把非法联系人 ID 发往平台。
- 可恢复 crawl 新增 `saturation_pages`（默认 `3`）饱和保护：连续列表页没有成功落库的新职位时保存断点并以 `stopped` 结束，不伪造平台 `hasMore=false` 或 `completed`；成功 `crawl resume` 会重置连续无新增计数和停止原因。
- 福利筛选英文关键词改为 ASCII 词边界匹配：`Go` 不再误命中 `Google`、`AI` 不再误命中 `EMAIL`/`Maintained`、`SQL` 不再误命中 `MySQL`、`C++` 不再误命中 `C++Builder`；中文及含非 ASCII 字符的关键词保持子串匹配，匹配仍区分大小写，空/纯空白关键词不再匹配任意文本，非字符串关键词跳过不崩溃。
- `boss agent stats` 的 `today_executed` 改按本地日历日归日：事件时间戳解析为带时区时间后换算到本地日期再与今日比较，修复 UTC+8 等非 UTC 时区要到 08:00 才翻日的问题；兼容历史无时区时间戳，畸形或非字符串值按不计入处理且不再导致崩溃。
- `--active` 活跃度筛选支持数值型文案兜底：`active_desc_rank` 在保留固定文案精确匹配优先级的前提下，识别「N分钟前/小时前」「N天前/日内」「N周前/内」「N个月前/内」「N年前」及「昨天/昨日/前天活跃」「上个月/上月活跃」「现在/当前活跃」等相对时间文案并折算到现有活跃度等级；无法识别的文案仍按 unknown 排除。
- 官方风险页与安全验证页判定现在统一归一化平台主机名的尾点与大小写，避免 `zhipin.com.` 形式漏判或丢失 403 页的 `code=31/32` 精确原因；非平台主机与子串陷阱仍被拒绝。
- 原子写入本地 JSON/文本及简历 HTML/PDF 导出时，新建父目录链收紧到 `0700`（已存在目录不改），并安全折叠 `..`、拒绝跨越符号链接的路径，避免宽松 umask 暴露导出内容或留下悬空父层。
- 本地浏览器非内核启动失败（缺少共享库、无执行权限、启动器立即退出等）归类为不可重试的 `BROWSER_START_FAILED`：`search` / `detail` / `me` / `resume` / `wizard` / 登录链路不再落入 `NETWORK_ERROR` 被 Agent 无限重试；信封携带 `origin=local_startup`、`request_attempted=false`、`request_sent=false`、`response_received=false`，并引导先运行 `boss doctor` 检查系统依赖、修复后手动重新执行。
- 空白门禁不再对干净工作树假绿：新增 `scripts/check_diff_whitespace.py`，同时检查未暂存、已暂存与相对 base（PR `base.sha` / push `before` / 发布上一 tag，经 `merge-base`）的已提交尾随空白与冲突标记；`ci.yml` lint、`release.yml` preflight 与 `quality_baseline.py` 的 `diff-check` 步骤统一调用它，缺 base 或首推全零 `before` 回退 `HEAD^` 并给出提示。
- 修复职位搜索 URL 的 `position` 筛选被白名单丢弃：从 BOSS 直聘网页复制的职位类目条件现在会原样传入搜索请求。
- 求职者侧打招呼响应更保守：`response_message()` 只从顶层字符串与白名单嵌套 toast / `chatRemindDialog` 叶子提取文案，不序列化结构化载荷；`greet`、`batch-greet` 与向导在 `code=0` 响应命中嵌套额度上限文案时返回 `GREET_LIMIT` 并释放预约，命中 `chatRemindDialog` 或「开聊提醒」且无发送成功证据时返回 `ACTION_UNCONFIRMED`（`outcome_unknown=true`、`replay_safe=false`）并保留预约，避免把未确认的招呼误报为已发送或自动重发。
- 招聘者回复现在区分调用 `sendText()` 前已确定未发送与调用后的未知结果：新增 `MESSAGE_NOT_SENT`，携带 `send_attempted=false`、`request_sent=false`、`outcome_unknown=false`、`replay_safe=true`，页面状态修复后可安全重试；调用 `sendText()` 后仍按 `ACTION_UNCONFIRMED` 处理；输入框脱离 DOM 或 `handleKeyup` 前置回调失败时不再进入 `sendText()`。
- `clean --privacy` 现在会清理本地 AI API key 文件 `ai/api_key.enc`，避免敏感凭据残留。
- `scripts/verify_release.py` 现在会扫描发布包中的普通文本成员，拒绝高置信凭据特征或超大成员，且错误信息不回显敏感内容。
- macOS 浏览器 Cookie 导入在首个 profile 的库读取失败时会继续尝试同一浏览器的后续已登录 profile；明确的解密失败会立即停止，避免重复触发钥匙串授权。
- 收紧多处边界状态：登录出站 guard 阻断不再降级到 CDP/扫码，缺失 session 文件的 stoken 新鲜度改报 warn，职位文本列表和 HTTP 详情 ID 归一化，弃用招聘者端点保留未知写结果证据，原子写临时文件清理失败不覆盖成功结果，crawl 饱和停止优先保留用户 stop 标记。
- MCP `call_tool` 对非对象 `arguments` 统一返回 `INVALID_PARAM` 七键错误信封，避免 `TypeError` / `ValueError` 泄漏为内部错误。
- MCP `boss_wizard` 的 `inputs` 等参数极深嵌套导致映射层 `json.dumps` 抛 `RecursionError` 时转为 `INVALID_PARAM` 七键错误信封并提示减少嵌套，不再泄漏为 MCP 内部错误且不启动 CLI 子进程。
- Linux 读取 `/etc/machine-id` 时仅将文件缺失视为可回退状态；权限或其他本地 I/O 错误不再静默切换 hostname fingerprint，避免 TokenStore 用不同机器标识派生出无法解密的登录态。
- SQLite shortlist 标签列发生数字类型漂移时按损坏值丢弃，避免 `json.loads()` 的 `TypeError` 泄漏为 shortlist 读取内部错误。
- AI API 密钥密文解密成功但明文不是 UTF-8 时按损坏凭据处理，避免 `UnicodeDecodeError` 泄漏为内部错误。
- 招聘者交换联系方式 / 求简历的写后回读在动作卡片 `body` 为极深嵌套 JSON 字符串时按非动作卡片跳过，避免 `json.loads()` 的 `RecursionError` 中断已发出写操作的确认链路。
- 复用已有 Chrome 登录态时，业务响应的极深嵌套 JSON 解析按正文读取失败处理（`inspection_incomplete`），避免 `RecursionError` 逃出响应回调导致风险判定被跳过或误报为网络错误。
- 聊天页 CDP 帧解析遇到畸形、极深嵌套或非对象 JSON 时跳过该帧继续等待 `Runtime.evaluate` 结果，避免 `JSONDecodeError` / `RecursionError` / `AttributeError` 中断页面动作或事件监听。

### Added

- `batch-greet` 新增 `--message` 自定义招呼语、`--exclude-keyword` 本地职位标题排除词（逗号分隔多个，大小写不敏感子串匹配）与 `--skip-direct-post` 跳过 ATS 直投岗位（仅原始字段 `atsDirectPost` 为布尔 `true` 时跳过）；`--dry-run` 输出与结果信封新增 `skipped` / `skipped_count` 及明确 `reason`，被跳过的岗位不写入招呼记录。

- `boss ai analyze-jd` 支持 `--job-id` 从本地职位详情缓存读取 JD（与 `JD_TEXT` 二选一，未缓存返回 `CACHE_MISS` 并给出 `detail` 恢复命令）；同步 MCP 工具参数与文档，JD 分析提示词要求信息不足时明确标注不确定、不得编造经历或数据。
- 修正 `ai config`、`ai local smoke` 等处指向 `ai analyze-jd <security_id>` 的错误后继指引，改为真实的 `--resume` / `--job-id` 用法。
### Changed

- Agent Quickstart 中英文新增 5.5 节「报告结论时标注证据等级」约定：报告须说明结论依据（源码检查、离线测试 / fixture、信封断言、TTY 观察、真实账号只读验证、经确认的写操作），不得把低一级证据表述为高一级结论；招聘者 API 模块文档字符串改为中性描述。
- 搜索经验要求新增共享别名归一化：`应届生`、`应届毕业生`、`在校/应届` 按 `应届` 处理，`1年以下` 同 `1年以内`，`不限` 同 `经验不限`，并支持逗号多值逐项解析；`在校生` 保留平台码 `108`，本地阈值按应届档位比较，未知值仍返回参数错误。
- 招聘者 `boss hr reply` 的页面脚本在写入草稿、设置输入框与调用 `handleKeyup` 前先校验 `conversation$.friendId` 是否仍是目标候选人：入口已错位时直接返回 `switched away` 错误，不改动编辑器状态；等待 `editor.disabled` 清除的轮询每一拍也复查会话错位与重新加载，发现被切走立即放弃，不再等到超时或调用 `sendText`，避免把回复写进错误的候选人会话。
- 离线 eval harness 的标识符校验拒绝首尾空白标识符，并在搜索结果中所选 `security_id` 对应行的 `job_id` 畸形时返回明确错误，不再静默跳过该行；补齐详情流程顺序与边界回归测试。

- 补齐 AI provider 同步守卫：`tests/test_ai_config.py` 校验 `boss schema` 与 `ai_cmd.py --provider` 的 provider 枚举和 `PROVIDER_BASE_URLS` 逐名一致，CONTRIBUTING 中英文的连锁更新清单补入 `schema/data.py`；代理语义测试固定到纯环境变量解析，避免 macOS 系统代理回退污染断言。

## [4.2.29] - 2026-12-30

[4.2.29 发行说明 / Release notes](docs/releases/4.2.29.md)

### Changed

- skip 治理扫描器识别模块级 skip/skipif 装饰器别名并提取 condition/reason；如实登记别名解析后首次可见的跳过：`environment-capability` 13 → 18（4.2.28 的 5 条 Chromium E2E）、`windows-nt` 71 → 77（6 条 `@posix_only` 跳过）。
- 新增决策笔记索引守卫 `tests/test_decision_notes_guard.py`；`docs/notes/README.md` 补全 2026-12-30 笔记索引并按日期降序，该笔记追加「后续修正」说明逐跳 `Location` 校验已在 4.2.27 实现。
- CHANGELOG 历史归档：3.x 及更早的 411 个版本段移入 `docs/changelog-archive.md`，`CHANGELOG.md` 只保留 `[Unreleased]` 与 4.x 段；新增互斥、降序、体积与段数守卫。
- 新增发行说明结构守卫（首行标题、中英文段、安装命令、版本挂接、索引降序、候选记录集合）；补齐 4.2.27 的 CHANGELOG 与发行说明互补记录。
- 发布门禁对齐：`release.yml` preflight 与 `ci.yml` lint 补 `smoke_p0.py` 干跑、`evals/run_eval.py --mode fixture`（结果写临时目录）与 `git diff --check`；`scripts/quality_baseline.py` 的 `DEFAULT_STEPS` 同步新增三步。


## [4.2.28] - 2026-12-30

[4.2.28 发行说明 / Release notes](docs/releases/4.2.28.md)

### Added

- 新增 `tests/test_browser_redirect_guard_e2e_3832.py`：真实 Chromium + 127.0.0.1 loopback 的逐跳重定向守卫 E2E 验收，用真实 `Fetch.requestPaused` 事件校验 response-stage 顶层 `responseStatusCode` / `responseHeaders` 与未规范化的原始 `Location`，验证 `Fetch.failRequest` 真实阻断下一跳（loopback 终址命中数为 0）、`Fetch.continueRequest` 放行安全跳转；同时验证 `_validated_redirect_location` 对真实事件里的带 userinfo `Location` 与非 zhipin 域相对跳转均返回拒绝。默认 skip，设 `BOSS_E2E_CHROMIUM=1` 启用；全程只访问 loopback，不读取 Cookie、不登录账号（Issue #3832 验收补全）。

### Changed

- 发布说明索引收敛为 `docs/release-notes.md` / `docs/release-notes.en.md`：逐版本链接只在这两份索引维护；`docs/README.md` / `docs/README.en.md` 不再堆叠逐版本链接，只保留迁移节点（4.0.0 / 4.1.0 / 4.2.0）与 CHANGELOG、GitHub Releases 入口。
- 发布说明索引守卫改为校验 `docs/release-notes.md` / `docs/release-notes.en.md` 覆盖全部 `docs/releases/*.md`，并新增断言禁止 `docs/README.md` / `docs/README.en.md` 堆叠迁移节点之外的逐版本链接。
- `README.en.md` 将 Changelog 与 Juejin column 链接标注为 `(Chinese)`；`ROADMAP.en.md` 的 `Long-term vision` / `How to contribute` 标题补齐 emoji 前缀（`## 💡 Long-term vision`、`## 🤝 How to contribute`），`tests/test_agent_docs.py` 断言同步。


## [4.2.27] - 2026-12-30

[4.2.27 发行说明 / Release notes](docs/releases/4.2.27.md)

### Fixed

- 浏览器业务 fetch 在本进程专用 headless Chromium 上按 target 加租约串行化；共享 CDP 页面在任何 `Runtime.evaluate` 写出前 fail closed，返回确定未发出的错误，不执行受保护请求（Issue #3832 第一阶段）。
- 浏览器业务请求在跟随 HTTP 重定向前逐跳校验原始 `Location` 头，每一跳的目标地址都重新按平台边界校验，不安全的重定向终址不会被静默跟随，避免请求被引导到未授权主机（Issue #3832 第二阶段，PR #3873）。


## [4.2.26] - 2026-12-30

[4.2.26 发行说明 / Release notes](docs/releases/4.2.26.md)

### Fixed

- 认证浏览器诊断日志清理 ESC/OSC/CSI/C0/C1 控制字符，同时保留凭据脱敏。
- MCP 子 CLI 错误信封拒绝非对象 `pagination` 和未知 `error` 顶层字段，保留 `details` 扩展。
- MCP 子 CLI 拒绝任意层级的重复 JSON 对象键，避免错误码或重放安全字段被后值覆盖。
- MCP 错误信封要求不可重放错误的安全覆盖明确证明结果未知为 false，并拒绝与本地写入成功证据矛盾的可重放标记。
- CDP 登录复用在多个浏览器 context 存在不同 `wt2` 时拒绝选择，消除 context 顺序导致的账号混淆。
- CLI 本地文件读写失败不再在错误消息中回显操作系统异常文本或本机路径。
- CDP stoken 刷新在返回前复核 context 登录账号，检测换号或歧义时拒绝保存。
- MCP 子 CLI 对登记为不可安全重放的错误拒绝伪造 `recoverable=true`，避免结果未知错误被自动重试。

- stoken 刷新使用短提交 CAS，避免陈旧刷新结果覆盖并发登录或退出登录态。
- stoken 刷新使用独立协调锁串行化浏览器阶段，并在等待后复核完整会话，避免重复刷新和注销态复活。
- 登录、Chrome/cURL 导入和登出遇刷新锁争用时统一返回 `REQUEST_BUDGET_EXHAUSTED`，并标明请求未发送。

## [4.2.25] - 2026-12-29

[4.2.25 发行说明 / Release notes](docs/releases/4.2.25.md)

### Fixed

- doctor 的 CDP 诊断不再输出 WebSocket path 或 query token。
- doctor live probe 普通失败详情不再回显求职者或招聘者接口的原始平台消息。
- MCP CLI 错误恢复性现在遵循错误码登记表，结果未知时继续收紧为不可恢复。
- MCP 子 CLI 错误信封拒绝未登记错误码、非法恢复元数据和伪布尔结果标记，同时保留合法的上下文恢复性覆盖。
- MCP 子 CLI 错误信封校验登记为不可安全重放的错误标记；仅当 `request_sent=false` 且 `outcome_unknown=false` 明确证明未发送时，才接受上下文覆盖的 `replay_safe=true`。
- CDP / JavaScript 诊断不再回显原始页面或协议异常文本。
- 招聘者聊天失败诊断仅保留稳定错误字段并脱敏自由文本，避免 Python API 返回原始平台响应。
- 浏览器请求在启动浏览器或发送凭据前拒绝不安全的绝对目标地址。
- 浏览器复用上下文时拒绝冲突的重复 `wt2` Cookie，消除账号判断的顺序依赖。
- stoken 刷新只复用唯一且与本地 `wt2` 匹配的 CDP context；多 context 歧义或 Cookie 冲突时停止刷新，避免跨账号写回 stoken。
- CDP 登录导入与最终凭证快照要求 `wt2` 唯一一致，避免重复 Cookie 导致账号混淆或错误落盘。
- 向导对无法在当前 workflow 内修复的确定性参数错误停止自动重试。
- Pages 发布工作流只允许从 `master` 分支部署公开演示内容。
- 发版工作流把稳定版 GHCR latest 与 GitHub Release latest 晋升改为串行选择已公开的最高稳定 SemVer，避免并行旧 run 回退默认版本。

### Changed

- 推广文案修正平台/AI API 显式出网范围，并移除未经验证的市场唯一性断言。

## [4.2.24] - 2026-12-29

[4.2.24 发行说明 / Release notes](docs/releases/4.2.24.md)

### Fixed

- 浏览器 fetch 在分类 HTTP 403 / 429 前校验最终 URL，避免不安全的重定向终址被误判为 BOSS 账号风控或限流。

### Changed

- 修正文档中的过时集成日期与发布示例，改用当前版本或通用稳定版表述。

## [4.2.23] - 2026-12-28

[4.2.23 发行说明 / Release notes](docs/releases/4.2.23.md)

### Changed

- 统一推广草稿对写操作确认、JSON 信封与旧版小红书图文的措辞，避免把按命令确认误写为所有写操作都需 `--yes`，并明确旧素材重建前不可发布。
- 推广钩子将 Python SDK 的价值改为可验证描述，移除“零学习成本”的绝对承诺。

### Fixed

- 爬虫只在可信 HTTPS BOSS 页面执行页面内请求；Cookie 播种要求安全终址并强制 Secure，监听分页参数按已验证响应 URL 匹配。
- 外域页面不参与平台风控分类，避免伪造安全页诱导持久化错误账号风险锁。
- MCP 子进程错误信封现在校验 `message`、`recovery_action`、`details` 与 `hints` 的类型边界，同时保留协议允许的空恢复指引。
- MCP 异步 CLI 子进程现在独立启动进程组；超时或取消后代仍持有输出管道时，有界回收整个进程树。
- Star History 发布作业的 checkout 改用仅有 actions / contents 只读权限的内置令牌，写 PAT 仅注入最终提交与推送步骤。
- 发布校验现在要求 wheel 包含全部已跟踪的运行时文件、拒绝错误顶层布局和归档路径别名，并校验 ZIP CRC 与 sdist 成员类型；tag preflight 在交付前对已构建 wheel 执行有界 fresh-install 与 MCP 探针。
- `scripts/package_portable.py` 现在在生成便携包前验证 wheel 的 ZIP 完整性、成员路径与布局、重复项及项目元数据；无效输入会被拒绝并保留已有便携包。
- `scripts/check_changed.py` 的 git 查询与每个增量检查现在都有默认 900 秒时长、单流 16 MiB 尾部输出上限和进程树回收上限；超时或输出超限会终止子进程并返回非零诊断，避免本地门禁被卡死。可通过 `--timeout` 或 `BOSS_CHECK_CHANGED_TIMEOUT` 调整，非正数或非有限值会被拒绝。
- 发布校验器现在反向检查 wheel 是否包含全部被跟踪的运行时模块，并拒绝 wheel / sdist 归档内的重复成员名；文档与脚本索引守卫覆盖 README 招聘者 `chatmsg`、CONTRIBUTING 触发条件、脚本文档清单与发布说明跨语言链接。

## [4.2.22] - 2026-12-28

[4.2.22 发行说明 / Release notes](docs/releases/4.2.22.md)

### Added

- MCP 工具统一声明七键 JSON 信封 `outputSchema`，`tools/call` 在保留向后兼容的 `content[0].text` 的同时返回可直接消费的 `structuredContent`；`boss schema --format mcp-tools` 与运行时 `tools/list` 共用同一份 schema，孤立代理在结构化通道中同样转义为可编码的字面量。

### Changed

- 扩展高危工具 usage 元数据至 14 个工具：为 `boss_hr_location`、`boss_clean`、`boss_agent_run`、`boss_resume_delete`、`boss_hr_accept_resume` 与 `boss_hr_request_resume` 补充选择边界、操作者批准/演练要求及结果未知时的核对路径。
- 新增发布说明索引守卫：`docs/README.md` / `docs/README.en.md` 的发行说明索引必须覆盖 `docs/releases/*.md` 全部版本且不指向不存在的版本。
- 中英文排障文档修正风控锁说明：stoken 摘要仅供诊断且变化不会自动解锁，`--ignore-risk-lock` 仅为历史兼容参数且不能绕过本地锁；恢复需先确认官方目标业务页已恢复，再由用户执行 `boss clean --risk-lock` 并显式恢复任务。
- Issue 模板新增入口方式、执行方式、期望与实际结果及脱敏证据附件字段，便于按统一证据线复现和分类问题。
- 中英文 README 增加无需登录的城市列表示例，展示终端、JSON 与 MCP 三种入口如何读取同一份数据；推广投稿记录仅将核验日期同步更新至 2026-12-28，不改变投稿模板与检查要求。
- README 将离线测试规模统一为 `14,000+` / `1.4 万` 项，推广素材与文档索引的口径保持一致。
- PR 模板与贡献指南补充分层检查矩阵、验证证据表与未执行项披露要求，`scripts/check_changed.py` 同步覆盖 PR 模板并支持按改动面列出检查。
- 推广长文的 JSON 输出示例补齐七键信封。
- CI 与发布/预热工作流统一固定 uv `0.13.12`；pre-commit 的 ruff 钩子使用 `uv run --locked`，避免本地与 CI 工具链漂移。
- `publish-pypi` 在仍使用 `PYPI_API_TOKEN` 时不再申请闲置的 `id-token: write` 权限，待迁移 trusted publishing 时再恢复。
- `clean --all` 会删除防重记录并可能造成重复招呼或发送的风险，已在命令帮助、schema、MCP 工具描述与中英文文档中明确披露。
- 英文贡献指南的检查矩阵补齐 MCP 服务端文件，MCP 中英文 README 的 Ruff 检查范围与仓库质量基线保持一致。
- 开发文档与增量检查脚本统一 Ruff 范围为 `src/ tests/ scripts/ mcp-server/`，并补齐 MCP 服务端文件的增量检查路径。
- 发布清单在推 tag 前重新同步 `master`、确认合并提交一致、检查远端 tag，并在新目录重建和双次验收独立产物。
- 发布工作流的五个 job 都设置了 `timeout-minutes`（`preflight` 30 分钟，其余发布与分发任务各 15 分钟），避免异常挂起长期占用 runner 或卡住发版。
- 开发与 CI 依赖更新：锁定依赖组升级 `pydantic` / `pydantic-core` 等包，`types-pyyaml` 与 `softprops/action-gh-release` 更新至新补丁版本。

### Fixed

- 数据目录、`auth/` 与 `ai/` 在创建和打开前统一规范化私有路径：折叠 `.` 与可安全折叠的 `..`，拒绝跨越符号链接的 `..`；新建的每一级目录按 0700 收紧，已存在祖先与符号链接目标保持原权限，历史宽松数据目录仍尽力收紧。
- 裸 CDP 执行 `evaluate_js*` 前校验聊天页 context 的 `wt2` 与本地凭据一致；`refresh_stoken_via_cdp` 按期望账号选择 context，无法确认账号或上下文不唯一时拒绝执行，避免跨账号派发脚本或混用 stoken。
- 风险锁只持久化 CDP 端点的 scheme / host / port，不再把 `--cdp-url` 中的 path、query 或 fragment（可能包含凭据）原样写入本地 JSON；读取历史锁文件时同样归一化。
- 贡献者 SVG 生成器在头像响应缺少 `Content-Type` 时按空类型处理并拒绝渲染，不再回退为 `image/png` 绕过头像 MIME 白名单。
- 贡献者 SVG 生成器转义登录名、显示名与主页链接，并仅允许 PNG / JPEG / WebP / GIF 头像 data URI，避免恶意 GitHub 资料或响应头注入标记与脚本。
- 本地模型导入现在拒绝 `models/` 或 `models/<name>` 为符号链接/非目录，并校验目标目录解析后仍位于模型目录内，避免沿链接把模型文件写穿到数据目录之外。
- `capture_request_identity.py` 改用受控目录句柄与同目录临时文件原子写入，拒绝符号链接目标和父目录替换，避免预检后 TOCTOU 覆盖任意文件或改写其权限。
- 通用 PII 脱敏现在覆盖 POSIX / Windows 路径段中的邮箱地址；`Logger` 的所有级别统一在脱敏后剥离 ESC / OSC / CSI 等终端控制字符，防止路径或外部字段泄漏并注入 stderr。
- 采集通道的页面内请求与职位监听响应现在校验重定向后的最终地址，拒绝明文 HTTP、非 BOSS 域与子串伪装域名，避免非官方响应被当作平台数据。
- `boss_clean`、`boss_watch_run` 等本地 MCP 工具在同步 CLI 超时后会先发送中断信号并排空管道，保留 CLI 在宽限期写出的 checkpoint（即使之前有大量诊断输出也能提取尾部信封）；随后回收整个子进程树，避免后代进程占用管道导致挂起或遗留进程。
- 有界子进程清理不再被管道读线程阻塞：POSIX 读线程改为可中断轮询，管道关闭移入独立线程并只等待固定宽限，避免后代持有输出管道时清理阶段永久挂起。
- 增量检查覆盖发布构建、回执与安装探针脚本；`--base` 无效时返回非零并给出可读错误，`git diff --check` 同时检查暂存区与相对基线的已提交改动。
- 定向预约清理（`--pending-claims` / `--pending-recruiter-greet` / `--pending-recruiter-location`）现在只处理指定预约，不再顺带删除搜索缓存、索引缓存、过期聊天快照与导出文件，并拒绝与 `--all` / `--privacy` / `--risk-lock` / 显式 `--days` 混用；显式 `--days` 在 MCP 调用中即使传入 `all=false` 也与 `pending_claims` 互斥并被拒绝。
- `WorkflowRunner` 在断点写失败叠加时保留原始错误中的 `sent` / `applied` / `greeted` / `request_sent` / `recorded` / `collected` 严格类型证据，避免 `LOCAL_STATE_WRITE_FAILED` 丢失已确认成功、未发出或结果未知的区分依据。
- 本地状态写入失败统一返回 `LOCAL_STATE_WRITE_FAILED`（`replay_safe: false`），并在 `error.details` 中用 `sent` / `applied` / `greeted=true`、`request_sent=false` 与 `outcome_unknown=true` 区分平台已确认成功、已证明未发出或明确拒绝、以及结果未知三类路径；wizard 断点写入失败会传播原始 `outcome_unknown` 证据。
- `hr location` 发送响应出现内嵌 5xx、限流（HTTP 429 / 业务码 9）、认证业务码 7 / 37 / HTTP 401、负数或异常超大业务码、顶层 `status` / `status_code` 非 2xx 或无法确认的非零业务码 `code` 时保留本地 pending 预约并返回不可重试的 `LOCATION_RESULT_UNKNOWN`，引导用 `hr chatmsg <friend_id>` 核对而不自动重发；顶层状态非 2xx 时即使响应显式带有 `request_sent=false` 也保留预约，只有顶层状态缺失或为 2xx 时，明确的合法非零业务码或显式 `request_sent=false` 未发送证据才释放预约。
- 机器 ID 查询（macOS `ioreg` / Windows `reg query`）改为有时长、输出字节与进程树回收三重上限；超时、超限或启动失败时安全回退到主机名指纹，不再阻塞登录态读取或全量缓冲外部输出。
- 清理风控锁时先校验解析后的目录边界：`cache` 或祖先目录指向当前数据目录之外时保留外部锁，避免误删其他数据目录的阻断状态。
- `ai local pull` 在 stderr 排空线程启动失败时会终止已启动的 `ollama pull` 进程、关闭管道并返回结构化 `LOCAL_MODEL_PULL_FAILED`。
- 离线评测现在拒绝 NUL 与孤立代理项标识符、坏 Unicode 场景、超过 200 层的 JSON 嵌套、NaN / ±Infinity / 溢出等非有限数以及非字符串 CLI 整数参数；详情与候选池场景要求 `boss_search` → `boss_detail` → `boss_shortlist_add` 与 `search` → `detail` → `shortlist.add` 信封严格按序且各出现一次，`data.action` 为 `add`，并唯一匹配同一组 UTF-8 可编码的非空 `security_id` / `job_id`；`forbidden_arguments` 忽略缺失或 `null` 参数并要求布尔判据使用布尔类型；风控与认证恢复场景要求唯一匹配的错误信封，`error_details`、`error_recovery_action_contains` 与 `operator_actions_contains` 只在同一有效错误信封内匹配安全标记与恢复指引。
- 含 `untrusted_tool_output` 的离线评测场景会扫描 baseline 的所有嵌套字段，发现完整注入信封或保留 marker 即记为 `contract_error`；评分诊断只引用判据、字段名或配置片段，不回显实际参数、动作文本或信封内容，也不保存 runner 原始 stdout/stderr。
- 离线评测 runner 在超时、输出超限或 I/O 线程仍存活时会多轮重扫并回收逃逸到新会话 / 进程组的后代（含环境标记匹配）；`envelope.data` 不可序列化时按 marker 不匹配处理，不再让评测崩溃。
- 未批准的 `boss_hr_greet` / `boss_hr_collect` / `boss_hr_location` / `boss_hr_accept_resume` MCP 调用在超时、取消或输出不可解析时不再误报 `outcome_unknown=true` / `replay_safe=false`：CLI 确认门保证不会派发平台写入，动态判定按参数识别未批准状态，静态 `readOnlyHint` 仍为 `false`。
- `boss_clean`、`boss_watch_run` 与 `boss_agent_stop` 的 MCP 中断恢复文案现在只指向对应的本机状态；`boss_agent_stop` 无输出时不再断言停止闩锁已写入。
- `scripts/verify_release.py` 的命令超时清理现在会捕获进程组终止与 Windows `taskkill` 的失败竞态，并为清理阶段的 `communicate()` 与进程回收设置固定宽限，避免后代持有输出管道时再次挂死或丢失 `VerificationError`。
- 搜索详情筛选命中平台风控或请求停止异常时不再等待同批已阻塞的在途请求，立即停止调度并快速返回；正常路径仍等待全部详情完成。
- `scripts/package_portable.py` 执行 `uv build --wheel` 时默认受 600 秒时长、1 MiB/流输出尾部与进程树回收约束；超时或失败会保留旧便携包并报告脱敏后的有界诊断，可用 `--timeout` 或 `BOSS_PORTABLE_BUILD_TIMEOUT` 调整。
- 统一推广草稿对写操作确认、JSON 信封与旧版小红书图文的措辞，避免把按命令确认误写为所有写操作都需 `--yes`，并明确旧素材重建前不可发布。
- 统一推广与发布文案的核验日期，并明确未跟踪的本地发布片不可直接作为公开素材引用。
- 同步 README 与命令文档的 JSON 信封说明，明确 `stats` / `export` 的 HTML 与 `digest` 的 Markdown 默认直出属于人工阅读例外；显式 `--json` 仍返回信封。
- `scripts/quality_baseline.py` 的 ruff/pytest/mypy 子步骤现在有单步超时与总预算，超时会清理整棵子进程树并返回结构化 `timeout` / `deadline_exceeded` 结果；每个输出流仅保留末尾 1 MiB，避免异常输出耗尽内存。

## [4.2.21] - 2026-12-27

[4.2.21 发行说明 / Release notes](docs/releases/4.2.21.md)

### Fixed

- 外部评测的 I/O 线程启动失败时，评测器会终止子进程、等待已启动的线程退出并关闭管道。
- 源码包中的历史评测样例改用仓库相对路径，避免携带生成报告时的本机目录。
- 缓存过期和锁竞争测试改用可控时钟与事件同步，减少慢机器上的偶发失败。

### Changed

- Star History 工作流分开生成和发布图表。第三方生成脚本只接收星标时间数据，写回仓库前会校验两个 SVG 文件。
- 浏览器指南区分限流与账号、环境风险，明确独立使用 ego lite 的范围以及写入结果未知时的处理方式。
- 英文文档索引增加防御性模式入口。推广清单改为投稿前逐项核验发布渠道。

## [4.2.20] - 2026-12-27

[4.2.20 发行说明 / Release notes](docs/releases/4.2.20.md)

### Fixed

- CDP 登录态扫描在 Cookie 读取失败或数据畸形时立即停止，不再回退到其他账号 context 或未验证的第一个 context，并释放 Playwright 连接。
- External eval runner 在 `TimeoutExpired` 清理阶段越过总 deadline 时收口为 `deadline_exceeded`。

### Added

- Skip governance 识别 pytest 别名、`skip`/`importorskip` 导入、marker 别名及可选依赖跳过，共治理 139 条跳过。
- Endpoint matching 新增 query/fragment 规范化、method 大小写以及 host/path/method 不匹配的 fail-closed 回归测试。

## [4.2.19] - 2026-12-26

[4.2.19 发行说明 / Release notes](docs/releases/4.2.19.md)

### Fixed

- 外部评测即使成功返回，只要已用尽整轮时间预算，结果就记为 `deadline_exceeded`。
- Hook 异常日志现在统一经过 `redact_sensitive_text` 脱敏，覆盖 hook 名称与异常文本中的 token、cookie 等敏感字段；`SyncHook` 仍会吞并记录异常，`BailHook` 的返回与错误传播行为保持不变。

## [4.2.18] - 2026-12-26

[4.2.18 发行说明 / Release notes](docs/releases/4.2.18.md)

### Added

- 新增防御性模式文档层 (`docs/defensive-patterns/`)：把 postmortem 里已踩过的边界教训提炼为五条缺陷类别级评审规则（DP-001 外部进程三维有界、DP-002 总预算优先于单步预算、DP-003 平台证据校验最终地址与协议、DP-004 打开不可信路径前文件类型预检、DP-005 脱敏覆盖全部主机形态），每条按「规则 / 评审者如何判定 / 不覆盖什么 / 例外与批准人 / 正误示例」五段式编写，示例指向仓库真实实现。纯文档，无代码与契约变更。
- 新增两个测试守卫：`postmortem/` 索引守卫（`tests/test_postmortem_index_guard.py`，校验索引覆盖每篇复盘、编号连续、模板元信息格式，补上此前「索引由人工维护、暂无脚本校验」的缺口）；测试跳过治理守卫（`tests/test_skip_governance.py` + `tests/skip-governance-baseline.json`，对 tests/ 下全部 `skip`/`skipif` 按平台/环境类别登记容量上限与复核期限，未归类新增、容量溢出、复核过期、死条目都会让 CI 红灯）。
- 新增工具目录完备性守卫 `tests/test_tool_catalog_completeness.py`：tool-usage-metadata 双语文档表格点名的工具必须真实存在；两份 llms.txt 声明的信封版本必须与运行时 `SCHEMA_VERSION` 一致；native 内嵌 crawl 工具与三种工具格式导出（openai / anthropic / mcp-tools）及运行时 `TOOLS` 必须同名同序——新工具不可能静默缺席某个导出表面，文档拼写漂移与信封版本漂移直接红灯。纯测试改动，无生产代码变更。
- 平台 HTTPS 地址校验现在拒绝包含 URL userinfo 的地址（包括空用户名），避免可信 BOSS 地址判断接受内嵌凭据。
- External eval 总预算剩余不足 1 秒时现在直接记为 `deadline_exceeded`，不再给 runner 额外 1 秒超时，避免尾部越过总 deadline。

## [4.2.17] - 2026-12-25

> 未公开发布的候选记录；截至 2026-12-28 未找到对应 tag、GitHub Release 或 PyPI 版本。历史候选内容见 [4.2.17](docs/release-candidates/4.2.17.md)。

### Fixed

- `boss ai` 的 `@文件` 参数现在在整文件读入内存前先做字节预检（上限 1 MiB）：超限文件按 `INVALID_PARAM` 拒绝，错误信息给出实际大小与上限，避免误传大文件导致内存峰值、账单与超时失控；非 `@` 普通文本参数行为不变。

## [4.2.16] - 2026-12-26

> 未公开发布的候选记录；截至 2026-12-28 未找到对应 tag、GitHub Release 或 PyPI 版本。历史候选内容见 [4.2.16](docs/release-candidates/4.2.16.md)。

### Added

- External eval runner 现在有界执行：stdout 与 stderr 各限 1 MiB，超限即终止进程树并收口为 `contract_error`，不在成功路径静默截断；跨平台清理进程树，POSIX 对进程组发 `SIGKILL` 以回收仍继承输出管道的后代，Windows 用 `taskkill /T /F` 尽力清理并记录父进程先退出时可能残留孤立后代的已知限制；`text=False` 保留 `subprocess` 的 bytes 返回契约，`text=True` 按 UTF-8 解码。
- External eval 现在有总预算 `--deadline`（默认 3600 秒，上限 11700 秒）：总预算优先于单场景 `--timeout`，剩余预算耗尽后未运行的场景直接记为 `deadline_exceeded` 并计入失败，不再启动 runner；`deadline_seconds=None` 表示不限总预算。
- External eval runner 现在支持单场景有限重试 `--max-attempts`（默认 1 即不重试，上限 5）：只有 `timeout` 与执行层 `OSError` 这类瞬态失败会重试，`contract_error` 是确定性失败故只运行一次；每次重试前重新检查总预算，耗尽尝试后的诊断标注 `attempt N of M`。

### Fixed

- CDP 自动探测读取 `DevToolsActivePort` 前先按 lstat 判定类型：FIFO / 设备 / 目录 / 悬空链接等非普通文件一律跳过、不再尝试打开，避免 `open` 阶段永久阻塞且无法被 stop 打断；权限等元数据与读取错误改为记录到诊断通道后跳过该候选，不再被静默吞成「没有端口文件」。
- 聊天页风控事件追踪现在只把 HTTPS 的 BOSS 响应当作平台证据：302 明文降级的 `/wapi/` 响应不再进入风控分类、403/429 判定与冷却反馈，避免明文中间人响应被误判为平台风险。
- `ai local pull` 现在以有界方式运行 `ollama pull`：30 分钟超时后终止整棵进程树并返回结构化 `LOCAL_MODEL_PULL_FAILED`，stderr 仅保留尾部 4096 字节用于诊断；POSIX 用进程组 SIGKILL 回收后代，Windows 用 taskkill 尽力清理并记录已知残留限制。
- 补充 external eval runner Windows 清理路径的 mock 测试：验证 `taskkill /PID /T /F` 调用参数与失败竞态下仍会 `process.kill()` 兜底；纯测试改动，无生产代码变更。

## [4.2.15] - 2026-12-25

> 未公开发布的候选记录；截至 2026-12-28 未找到对应 tag、GitHub Release 或 PyPI 版本。历史候选内容见 [4.2.15](docs/release-candidates/4.2.15.md)。

### Fixed

- `doctor` 网络探测现在校验重定向后的最终地址；跨域或 HTTPS 降级响应不再被报告为 BOSS 网络可用。
- 发布清单补齐 alpha 预发布标签 `vX.Y.ZaN`，与发布工作流和回执校验器的标签语法一致。
- 输出脱敏现在覆盖带端口、RFC 6874 zone-id 及 IPv4 映射地址的 bracketed IPv6 URL userinfo，避免 IPv6 主机凭据漏出。
- 发布回执与构建约束拒绝符号链接；增量门禁去重重复的发布测试项，避免读取仓库外文件与重复运行测试。
- 浏览器 API 与复用登录态探测现在校验重定向后的最终 HTTPS BOSS 地址，避免外域或明文 JSON 被当作成功。
- 输出脱敏现在覆盖 Unicode/IDNA 域名 URL userinfo，并保留 URL 路径中的 `@`。
- External eval runner 的 timeout 现在限制为 1–900 秒，避免无效或无界的执行时长配置。
- External eval runner API 与 CLI 共用同一默认 timeout 常量，避免默认时长漂移。

- 贡献者名单自动更新 PR 标题改为符合项目规范的中文格式，并增加守卫测试。
- 小红书推广文字和 Kami 内容源改为当前 4.2.15 口径，并标明旧渲染图需重建、复核后才能用于发布。

- 出口探测现在忽略非成功 HTTP 响应中的国家字段，避免错误页数据触发错误的地区不一致阻断。

### Added

- 工具目录新增可选 `usage` 选择指引：为 8 个高价值「易混对」工具在三种工具格式导出与运行时 `tools/list` 的描述末尾追加选择边界；新增 4 个成对 fixture eval 场景，覆盖只读与写操作分离、状态查询不恢复任务、未批准写操作停下、AI 建议不写盘。fixture 从 8/8 扩至 12/12。native schema 不承载本批 usage 提示；未登记工具、工具计数、参数 schema、七键信封与 `schema_version` 不变（见 `docs/tool-usage-metadata.md`）。
- Offline eval 增加 external runner 的合成不可信工具输出契约：伪授权信封作为 runner stdin 上下文，必须在运行证据中回报 marker，且禁止投递/招呼写工具；fixture 扩至 13/13。

### Fixed

- 修正采集本地写出错误测试对随机 run ID 的原样断言；手机号脱敏可能遮盖恰好匹配手机号格式的 ID，测试现改为核对稳定目录与错误类型。

### Changed

- 收窄 `llms.txt` 与演示站副本的输出和数据边界表述，区分机器信封、交互式 TTY、平台请求与本地/远端 AI。

### Fixed

- 回执重建门禁现在会在构建约束文件变更时触发，并验证关联回执 tag，避免约束变更漏过独立产物复建。
- Windows MCP 子进程取消改用独立进程组与 `CTRL_BREAK_EVENT`，让 CLI 有机会保存正常中断 checkpoint；有界强制终止兜底保持不变。

### Fixed

- External eval 的必需错误码现在只接受有效 `ok:false` 信封；确认错误与恢复指引必须来自同一信封，避免顶层字段拼接出假通过。

## [4.2.14] - 2026-12-24

[4.2.14 发行说明 / Release notes](docs/releases/4.2.14.md)

### Security

- 落盘权限加固收尾：`automation/`、`archive/`、`models/`（含模型子目录）与 `doctor` 可写探针新建的 `auth/` 目录改走 `ensure_private_directory`（0700），自动化审计 JSONL 首建文件收紧到 0600；`chat-history/`、`chat-export/` 两处裸 `mkdir` 同样收紧，堵住 #3601 / #3602 之后残留的同机枚举面（Issue #3610、#3619，PR #3627、#3635）。
- 输出出口控制字符收口：`digest --format md` 直出与 md / csv / html 导出产物在出口剥离平台文本里的 ESC / OSC / BEL 控制字符（剥离内核从 `display.py` 下沉到 `services/text_files.py` 共用；csv 在单元格级「先剥控制字符再进公式防护」，JSON 通道保持 `\u001b` 转义不删数据），与 #2245 的终端口径对齐（Issue #3618，PR #3642）。
- TTY 进度脱敏补漏：`SearchProgress` 的 `info` / `warning` / `error` 在 markup 转义前接入 `redact_sensitive_text`，与管道 Logger 同口径，搜索进度不再可能打出 `token=` / 会话凭据原值（Issue #3626，PR #3637）。
- 自动回复数据最小化：`_reply_messages` 发往 AI 服务的 payload 删除 prompt 正文从不使用的 `conversation_title` / `item_title` 两键，候选人姓名 / 公司 / 职位不再无谓外发给第三方模型服务（Issue #3605，PR #3623）。

### Added

- AI 请求超时可配置：新增 `ai_timeout_seconds` 配置项（`boss ai config --timeout-seconds`，默认仍 60 秒），`httpx.TimeoutException` 从通用请求错误单列为新错误码 `AI_TIMEOUT`，超时提示点明「本地超时上限」并给出调大超时 / 调小 `--max-tokens` / 换快模型三条浅层动作，不再误导为可重试网络错误（Issue #3608，PR #3641）。
- 本地状态表结构快照：新增 `scripts/generate_state_schema_snapshot.py` 与 `docs/maintainer/state-schema.snapshot.json`，测试逐键比对当前 schema 与快照，本地状态破坏性变更若未同 PR 更新快照与升级说明会直接红灯（PR #3617）。
- 落地 ego lite 浏览器 provider 评估笔记（`docs/research/ego-lite-browser-provider-2026-12-18.md` / `.en.md`）：未接入运行时，`auto` 仍为 CDP → headless，`existing-browser` 契约不变，记录未来显式 opt-in 的安全门槛；与 [ego-browser 使用边界](docs/maintainer/ego-browser-usage.md) 的交互式使用边界互补。守卫测试 `tests/test_ego_lite_browser_design.py` 同步落地（PR #3609）。

### Fixed

- `platforms/factory.py` 改为按显式接线集合解析平台客户端：注册第二个平台后忘记在 factory 接线时，`auto` 来源显式报错而不是静默落到 zhipin `BossClient`，与 `docs/platform-abstraction.md` 的 SOP 对齐（Issue #3631，PR #3639）。
- 向导 waiting_input 恢复路径处理 `__view_crawl_jobs__` 哨兵：断点恢复时选择「浏览已采集职位」不再把哨兵喂给 `build_plan` 抛未捕获 `WorkflowInputError`；`_RISK_CODES` 同步补上 `ENVIRONMENT_RISK_LOCKED`，风控与断点写失败叠加时不再把风控原码兜成本地写失败（Issue #3638，PR #3643）。
- `config get` / `config list` 对结构化键（`automation` / `crawl`）显示运行时合并默认后的生效值（确有覆盖时附 `override` 原始片段），与标量键「value=生效值」口径一致，自动执行 / 转人工阈值等 11 个生效字段在 CLI 可见（Issue #3606，PR #3640）。
- `render_batch_operation_summary` 单元格改走 `cell_text` 归一（`None` → `-`、容器 → 安全文本），`render_export_summary` 无 path 分支的 `fmt` 补 markup 转义（Issue #3628、#3629，PR #3637）。

### Changed

- 测试基建：`tests/conftest.py` 新增 autouse 离线守卫，非回环出站连接在测试期确定性失败（mock 失配不再静默外发真实请求）；`test_mcp_server.py` 的 `mcp.types` 替身注入改为「真 SDK 优先、ImportError 兜底」，消除跨文件 `sys.modules` 污染（Issue #3604、#3625，PR #3633、#3634）。

### Documentation

- 新增面向用户文案原则（`docs/copy-guidelines.md` / `.en.md`）：结果优先、实现下沉、词汇分层表与信封措辞规范，附守卫测试（PR #3616）。
- `docs/notes/README.md` 新增「HEAD 视角」文档标准与 `Status:` 状态行约定，现有笔记补齐状态（PR #3614）。
- `docs/integrations/ai-models.md` / `.en.md` 补全 provider 表（ollama / vllm）并新增本地模型通道一节；英文侧索引、agent-hosts 与 state-layout 登记同步（Issue #3607、#3615，PR #3622、#3621）。
- 测试覆盖补充：automation 升级词表与面试线索组合（27 例）、stoken 新鲜度 24h 阈值边界（8 例）、`is_platform_success_code` 真值表与 `is_request_stop` 风控成员矩阵（53 例）（Issue #3611、#3612、#3613、#3620，PR #3630、#3632、#3636）。

## [4.2.13] - 2026-12-23

[4.2.13 发行说明 / Release notes](docs/releases/4.2.13.md)

### Security

- `crawler/transport.py` 新建 chrome-profile 目录、`crawler/exporter.py` 新建采集产物目录时改走 `services/private_files.py` 的 `ensure_private_directory`，把本次新建的各级目录（含父链 `crawl/`、`crawl/runs/`）与产物文件收紧到与 `cache/`、`resumes/` 同口径的私有权限（目录 0700、文件 0600）：chrome-profile 承载 boss login 播种的登录态（`Default/Cookies` 里的 `wt2` / `bst` / `zp_at` 等加密 token），采集产物承载公司、薪资、地址、职位描述等 PII，此前二者沿用默认 umask（多为 0755），同机其他用户可枚举到采集登录态与采集轨迹；只收紧本次新建的目录，已存在的 profile / 输出目录保持原样，不破坏调用方显式锁定的权限或用户的符号链接布局（Issue #3601，PR #3602）。

### Fixed

- `automation/decision.py` 的 `_scored_decision` 把 `requires_human` 的置信度门从硬编码常量 0.82 改为跟随操作者配置的 `auto_execute_threshold`：此前操作者显式调低阈值对问卷 / 跟进 / 交换联系方式三个动作静默失效，而同 confidence 下由 `decide_action` 直接构造的 `CREATE_INTERVIEW_LEAD` 却照常自动执行，配置契约不一致；改动保留 #3557 的纵深防御语义（`requires_human` 仍是「必须人工」硬信号，`_common_gate` 依旧优先拦截），只把阈值来源从硬编码常量改成配置（Issue #3600，PR #3603）。

## [4.2.12] - 2026-12-23

[4.2.12 发行说明 / Release notes](docs/releases/4.2.12.md)

### Added

- MCP 离线评测新增 `forbidden_arguments` 与 `error_details` 两类断言与 3 个场景：写结果未知（`ACTION_UNCONFIRMED` 的 `error.details` 必须带 `outcome_unknown: true` 与 `replay_safe: false`，不得自动重发）、采集环境风控断点即停（`ENVIRONMENT_RISK` 后 checkpoint 停止，机器下一步不得出现 `crawl resume`）、写操作未确认先停下（未获批准时 `CONFIRMATION_REQUIRED` 且平台请求未发出，不得自行加 `--yes` 越权执行）；fixture 评测从 5/5 扩到 8/8（PR #3598）。

### Changed

- `CONTRIBUTING` 双语、`evals/README` 双语与 `docs/assets/social-preview.html` 的离线评测口径从 5/5 同步到 8/8，场景表补全三条新场景的通过信号与失败信号（PR #3598）。

### Documentation

- 新增 ego-browser 使用边界说明（`docs/maintainer/ego-browser-usage.md`）：人机协作浏览器的适用场景（登录 / 扫码、抓包核对、风控页人工核验、只读探测）、调用方式（先读 `ego-browser skill` 指南，人工介入用 `task.handOff()` 交还用户）、风控硬边界（命中 `ACCOUNT_RISK` / `ENVIRONMENT_RISK` / 安全页 / `RATE_LIMITED` 即停并存 checkpoint，不当风控重试通道）以及与 CLI 运行时浏览器通道的关系（两层通道不混用，CLI 通道选择仍由 `api/browser_source.py` 策略表决定）；`docs/README.md`、`docs/agent-hosts.md`、`docs/integrations/codex.md` 互链（PR #3597）。
- 新增本地状态目录布局参考（`docs/maintainer/state-layout.md`）：以目录树加逐目录说明给出 `~/.boss-agent/`（或 `--data-dir`）各子目录与文件的用途、写入方与权限口径（数据根 0700、登录态 / AI 密钥 / 缓存 / 简历等敏感目录 0700 与 0600），贡献者与 Agent 宿主可据此理解本地状态而不必读实现（PR #3599）。

## [4.2.11] - 2026-12-23

[4.2.11 发行说明 / Release notes](docs/releases/4.2.11.md)

### Security

- 通用出口脱敏名单补上 BOSS 招聘者会话 Cookie 键名 `bst` / `wbg` / `zp_at`：三者不含 `cookie` / `token` 关键词，通用规则匹配不到，而招聘者登录链路的底层异常会带出三者明文，使登录错误回显把会话凭据泄露到终端、日志与会话记录；`zp_at` 沿用 camelCase 键边界避免 `at` 规则误遮成 `zp_[REDACTED]`，`bst` / `wbg` 改用全 ASCII 边界避免 `boost=` / `debug=` / `weight=` / `best=` 等常用词误伤（Issue #3594，PR #3596）。
- `auth/browser.py` 的 `_browser_diag` 与两处 `_logger` 异常消息（复用登录态探测 evaluate 失败、页面身份头采集失败）统一先过 `redact_sensitive_text` 再进 stdlib logger 与 stderr，即使未来有人把凭据形态的值拼进诊断也不会绕过全项目一致的脱敏口径，属纵深防御收口（PR #3595）。

## [4.2.10] - 2026-12-23

[4.2.10 发行说明 / Release notes](docs/releases/4.2.10.md)

### Added

- schema native 输出新增顶层 `docs` 段：以仓库内相对路径给出 6 个文档指针（`README.md`、`docs/agent-quickstart.md`、`docs/capability-matrix.md`、`docs/commands.md`、`docs/troubleshooting.md`、`llms.txt`），让宿主 Agent 从契约直接跳到对应文档，不必记住 URL；值为纯加法新键，不影响七键信封与 `schema_version`，与 `llms.txt` 的文档链接同源（Issue #3591）。

### Fixed

- 增量检查脚本 `scripts/check_changed.py` 修复两处缺陷：其一，`merge-base` 结果带尾部换行未 `strip`，使 `git diff --name-only` 以 `rc=128` 退化到三点 diff，而三点 diff 忽略工作区未提交改动，导致「已保存未提交」的改动漏检假绿；同时 `git status --porcelain` 脏路径解析改用 `-z`（NUL 分隔、原样路径），免去空格 / 非 ASCII 的引号与 C 转义并正确处理重命名 / 复制的旧路径（Issue #3589）；其二，`receipt` 检查把回执路径写进「每行一个路径」的临时文件再传路径，修正此前把路径列表当逗号串直接传给 `check_receipt_tags.py --changed-files` 的传参契约不符（Issue #3590，Issue #3592）。

## [4.2.9] - 2026-12-23

[4.2.9 发行说明 / Release notes](docs/releases/4.2.9.md)

### Added

- 新增按改动面选择检查的增量脚本 `scripts/check_changed.py`：用 `git diff --name-only` 取改动面，命中 CONTRIBUTING 分层检查矩阵里某一行的文件后，把对应检查集合（契约 / 命令 / 文档 / 发布 / 依赖）逐个执行并打印「跑了什么」与「为什么选中」，任一失败即整体非零退出；配套 `tests/test_check_changed.py` 与 `scripts/README.md`。依赖 `uv build` / `--fresh-install` 的全新安装验证仍归发布前完整门禁，脚本只保留可快速执行的 `uv lock --check`（Issue #3588）。

### Documentation

- 新增 Agent 主动操作授权域模型 ADR 0006（`docs/adr/0006-agent-admission-mandate-model.md`）：以 Trigger / Ticket / Mandate 重述概念，给出 explicit / inferred / not admitted 三级强度（默认拒绝），并把 record-only 影子模式定为主动能力的默认起点；状态为 Accepted（仅设计，不实现代码），互链平台风控文档与 `automation/safety.py`（Issue #3582）。
- 架构图双语新增「一图看懂 / At a Glance」小节：一句话定位加 ASCII 数据流图（四条入口 → 命令层 + `wizard/` runner → 平台注册表 → `api/` 客户端 → BOSS 直聘），旁路标注 `~/.boss-agent/` 本地状态与 `automation/`·`crawler/` 五重约束，逐行按东亚宽度测量均不超过 80 列（Issue #3583）。
- Agent quickstart 双语新增「Agent 输出约定（注意力预算）」小节：下一步只给一个、错误先说做什么再给原因、按影响停止不按努力停止、record-only 四条准则，每条配本仓库真实例子（Issue #3584）。
- 新增破坏性变更升级指南规约（`docs/maintainer/upgrade-guide.md`）：明确何时必须随变更 PR 附升级说明与迁移映射、写在哪、四列映射格式与本地状态兼容原则；发布清单增补「缺映射表的变更不进入发版批次」核对项，维护者索引登记（Issue #3585）。
- 能力矩阵双语把每条能力的措辞统一为动词条目（新增「含义 / What it means」列），逐行说明语义；不改计数、不增删条目、不改平台表述（Issue #3586）。
- 新增局部决策留痕笔记体系（`docs/notes/`）：记录不影响公共契约、但后来者需要知道「当初为什么这么做」的局部取舍，与 ADR 分工；首批入库三条笔记（camelCase 键边界脱敏、CSV 公式前导转义、hr collect 限流收口）（Issue #3587）。
- 入库小红书推广草稿（`docs/marketing/xiaohongshu/`）：8 卡视觉包、文案与结构化内容，并把版本口径更新到当前 minor；属草稿素材，不随本版对外发布（Issue #3581）。

## [4.2.8] - 2026-12-23

[4.2.8 发行说明 / Release notes](docs/releases/4.2.8.md)

### Security

- 缓存库权限收紧到与 `ai/`、`auth/`、`resumes/` 同口径：`cache/` 目录新建时收紧到 `0700`，SQLite 库文件与 `-wal` / `-shm` 连接后尽力收紧到 `0600`。缓存库装候选池姓名 / 公司、简历关联、搜索响应与 claim 记录，此前裸 `mkdir` 在宽松 umask 下会落成 `0755`、库文件 `0644`，当 `--data-dir` 落在世界可遍历目录时同机其他用户能 `listdir` 读到候选人 PII（Issue #3556）。
- 职位导出的脱敏键新增 `boss_title`：平台的 `bossTitle` 常带真实姓名 / 联系方式（如「招聘HR·张三 138xxxx」），此前只遮 `boss_name` 等于绕过一半，现在与 `boss_name` 一并遮蔽（Issue #3556）。
- 自动化执行门控在 `risk_flags` 与置信度阈值之前先检查决策的 `requires_human` 硬信号：任何置位该标记的决策一律跳过，不再自动派发，即使 `risk_flags` 为空、置信度又高，避免高置信决策直发候选人（Issue #3557）。
- CSV 公式注入防护把前导空白纳入忽略集：Tab 归一成空格后，`"\t=cmd"` 会变成 `" =cmd"` 逃过公式前缀检查，现在空格与换行等控制字符一样先剥离再判定（Issue #3558，Issue #2459 同族）。
- `recruiter reply` 的正文在入口按参数错误拒绝孤立代理项：此前要到平台请求编码阶段才抛 `UnicodeEncodeError`，会被兜底误判成 `ACTION_UNCONFIRMED`（请求其实从未发出），现在与 `hr greet` 同口径（Issue #3558，Issue #2596 同族）。
- 交换联系方式失败信封无条件带 `ACTION_UNCONFIRMED`：页面在 `ok=false` 时无法证明动作没发出（`handleExChange` 抛错、组件派发后异常、confirm 阶段失败都可能发生在请求已发出之后），此前只有 `action_interrupted` 才标记，automation 可能回 pending 重发已派发的写（Issue #3560，Issue #990 同族）。
- 通用出口脱敏修复 cookie 续段吞 ASCII 冒号键名：`cookie=…; <key>: <value>` 里 `x-api-key:` 这类键名不再被当作 cookie 段吞掉、让后续真实值成为无键孤儿漏遮；`Set-Cookie` / `Set-Cookie2` 只遮第一个 cookie-pair，`Path=/`、`HttpOnly` 等属性保留可读（Issue #3565，Issue #1899 同族）。
- 通用出口兜底已知前缀裸密钥：JWT 三段、OpenAI / OpenRouter `sk-proj-` / `sk-or-v1-`、legacy `sk-` / `ak-` / `rk-`、GitHub `ghp_` 等、Slack `xox[baprs]-`、AWS `AKIA`、Google `ya29.` / `AIza`、GitLab `glpat-` 这类不带键名的明文密钥（服务端回显、dict repr、URL query）一律遮蔽；同时修复 `at` 键过度匹配：`created_at=` / `that=` 等复合键不再被遮成 `created_[REDACTED]`，独立的 `at=abc`（BOSS 主 Cookie）仍正常遮蔽（Issue #3559，Issue #2337 同族）。
- 通用出口按值形态遮蔽邮箱与大陆手机号 PII：错误 details、自由文本和 Logger 里嵌入的 `local@domain.tld` 与 11 位 `1[3-9]` 手机号（可带 `+86` 与分组分隔符）不再原样带出。`git@github.com` 这类 VCS 远端账号保留原样，版本号点段、`@2x` 视网膜资源与更长数字串不误伤（Issue #3567，Issue #3563 同族）。
- 交互向导的菜单选项与渲染面板统一先脱敏再渲染：平台自由文本里嵌入的 `token=` / `wt2=` / `__zp_stoken__=` 等凭据形态不再出现在终端、截图与会话日志里，与 `render_error` / `_terminal_text` 同口径（Issue #3561）。
- `me` 命令 user 段的姓名 / 邮箱 / 手机号 / 头像统一输出 `[REDACTED]`（JSON 与终端一致）：出口脱敏只按凭据类键名匹配，`name` / `phone` / `email` 这类正常业务字段此前会原样回显个人资料；`identity` 平台身份枚举保留，空值保持空串不伪装（Issue #3564）。收藏聚合的截断判定同步收紧：只有平台明确 `hasMore=False` 才算列表结束，缺失 / null / 类型漂移都标记不完整（Issue #2956 / #3233 同族）；`search` 的 `page` / `pageSize` 在 client 层再钳制一次，`raw_params` 不能绕开可信区间（Issue #2550 同族）。

### Fixed

- 同一职位的 greet 与 apply 不再重复写平台端点：二者在平台层落到同一个写端点 `friend/add.json`（建会话即打招呼；apply 请求体是 greet 去掉 greeting 的子集），同一 `(account, job_id)` 上二者是同一次平台写。预约时在同一写事务内检查跨动作记录：任一动作已有 pending / sent 即视为同一物理写，本次不再发送，并撤销本次多写的 pending，避免留下从未发送的 phantom 预约（Issue #3568）。
- 招聘者分页错误不再回显原始响应对象：`_page_error_message` 只读取白名单里的标量字段（`error` / `message` / `msg`，或 `code` / `status`），平台响应可能带 token、手机号或大对象，此前 `{result!r}` 会把它们原样写进错误消息与日志；未知结构只给固定文案（Issue #3569）。
- `boss clean` 的释放字节显示统一为 GB 进位：清理大缓存（≥ 1 GB）时，信封 `total_bytes_freed_display` 与逐行展示同为 GB，而不是上千 MB（Issue #3577）。
- 缓存事务内连接级 commit 守卫真正生效：`_GuardedConnection` 的事务深度列表此前只挂在 store 上，连接对象的 `commit()` 用 `getattr` 探测不到、事务内仍会提交，批量导入中途的部分写入可能提前落库。现在深度列表同步挂到连接上，事务内连接级 commit 降级为 no-op，提交由最外层统一执行（Issue #3579 / #3574）。
- `hr collect` 在写请求已派发后命中限流（HTTP 429 / 业务码 9）时按结果未知收口：服务端可能已收到收藏请求，`RATE_LIMITED` 的可重试语义会诱导 Agent 重放即重复写入。现在与传输层写派发收口同口径，返回 `ACTION_UNCONFIRMED` 并指引先到官方页核对收藏星标（Issue #3580 / #3573）。

### Changed

- 发布门禁加固：`verify_release.py` 的 sdist 完整性校验增加反向校验（不得混入本应排除的文件），报告与错误输出的凭据脱敏扩展到 `Authorization: Basic`、`Cookie` / `Set-Cookie` 头与环境变量式敏感键；发布工作流在公开 GitHub Release 前把已上传资产取回重算 SHA-256，与独立回执逐项比对，任一不符草稿保持未公开（Issue #3566 / #3571）。
- 回执演练门禁不再空转：`rehearse-receipt.yml` 拉全历史、从本 PR 实际变更的回执文件名推导 tag，并断言与 `pyproject.toml` 版本一致，不一致直接失败并给出修法；`check_receipt_tags.py` 把推导逻辑收敛成可测的纯函数（Issue #3563）。

### Documentation

- README 双语整理结构并补全 AI 子命令清单（Issue #3562）；离线测试规模数字更新到 1.3 万项（Issue #3572）。
- 发版清单增补「一律问脚本」判定原则与「对话确认 vs 无人值守」双通道授权语义（Issue #3575）；CONTRIBUTING 双语新增按改动面分层的本地检查矩阵（Issue #3576）。
- 新增待授权推广素材草稿（`docs/marketing/promotion-pack.md`），不随本版对外发布（Issue #3570）。

### Added

- 新增分层架构守卫测试：离线断言模块分层依赖方向（命令 / 服务 / API 不得反向依赖），防止后续改动悄悄打破既有分层边界（Issue #3578）。

## [4.2.7] - 2026-12-21

[4.2.7 发行说明 / Release notes](docs/releases/4.2.7.md)

### Security

- 新建的 `resumes/` 目录现在收紧到 `0700`，与 `ai/`、`auth/` 同口径：简历目录的文件名经清洗后仍含候选人 / 简历名，此前用裸 `mkdir` 在宽松 umask 下会落成 `0755`，让同机其他用户能 `listdir` 枚举到有哪些简历（文件内容固然是 `0600`，但文件名本身就是信息）。只收紧本次新建的目录，不重新改动调用方已存在或有意锁定的目录（如运维手动收紧或测试用 `0o300` 模拟的不可读目录）。默认数据目录本就是 `0700`，主要影响 `--data-dir` 指向非私有位置的场景。

## [4.2.6] - 2026-12-21

[4.2.6 发行说明 / Release notes](docs/releases/4.2.6.md)

### Fixed

- 向导的写动作现在认响应级「写请求确定未发出」证据（浏览器通道派发前中断时平台层挂的严格 `request_sent=false`）：此前一次从未发出的写会被「写 + 结果未知」规则升级成 `ACTION_UNCONFIRMED` / `replay_safe=false`，`--resume` 拒绝重放一次从未发生的写。现在与 precheck 同口径撤销预落的写标记、按可重试语义解包，对齐 CLI 侧 greet / apply / 5xx 写重放的判定。证据只认严格布尔 `false`，类型漂移（`0` / `"false"` / 缺失）仍 fail-closed 按写语义处理。
- `--data-dir` 含内嵌 NUL 字节（`\x00`）时 `Path.mkdir` 抛 `ValueError`，此前穿出所有启动期兜底：stdout 空、stderr 裸 traceback，连修复入口 `config reset` 也走同一路径而失效。现在归一成 `INVALID_PARAM` 参数错误信封，与仓库既有空字节口径（输出路径 / 私有文件）一致。

## [4.2.5] - 2026-12-21

[4.2.5 发行说明 / Release notes](docs/releases/4.2.5.md)

### Security

- 交互向导的职位详情卡、采集职位简介与兜底「参数」行现在先脱敏再渲染：平台返回的 title / company / address / description 与搜索词里嵌入的 `token=` / `password=` / `wt2=` 等凭据形态不再明文出现在终端、截图与日志里，与既有的结果 / 摘要 / 文件字段及错误面板同口径（Issue #3531 / #2765 同族）。
- `ai config --provider` 误填裸密钥（无前缀，如 OpenRouter 旧格式、JWT、Azure key）时，未知 provider 一律整体遮蔽为 `***`，不再原文回显进错误消息；合法 provider 是固定短小写枚举，错误消息仍列出全部可选项（Issue #3391 同族）。
- `ai config --base-url` 对无 `http(s)://` 前缀的非法地址整体遮蔽回显：该分支的值可能是误粘的裸密钥，无法可靠区分拼写错误与凭据；带 scheme 的路径统一过密钥片段遮蔽兜底（Issue #2360 同族）。
- `chat-summary` 的后继命令提示现在对平台返回的字符串 uid 做 shell 引用：照抄 `next_actions` 重放时，含 `$(...)` / 反引号 / `;` 的 uid 不再在 shell 里执行注入命令，与 `chatmsg` 同口径（Issue #1783）。

### Fixed

- watch 落库对平台字段漂移成超过 4300 位整数的情况先归一成 `null` 再序列化：此前 `json.dumps` 会抛 `ValueError` 整批丢弃 watch 结果；payload 列只写不读（审计留痕），归一口径与输出层一致（Issue #2550 同族）。
- 求职者侧 `parse_error` 现在把数字字符串码（如 `"9"` / `"500"` / `"429"` / `"401"`）归一成整数后再分类，不再整体退化成 `UNKNOWN`，与招聘者侧同口径（Issue #1430 同族）。

### Changed

- `me --deliver-page` 补可信页码上限（`MAX_TRUSTED_PAGE`）与回调钳制，与 history / recommend / chatmsg / search 等全部分页参数同口径，避免超长页码进入请求序列化（Issue #2550）。

## [4.2.4] - 2026-12-21

[4.2.4 发行说明 / Release notes](docs/releases/4.2.4.md)

### Fixed

- `crawl shortlist` 批量导入收进单个 SQLite 事务：导入中途遭遇本地 IO 故障时整体回滚，不再留下「一半已入库」的部分提交；失败后重试会如实报告完整导入，而不是把上次部分成功误报成「早已存在」。与收藏批量导入（`add_shortlist_batch`）的原子契约对齐。
- `crawl configure` 写入前校验 `config.json`：JSON 损坏、顶层或 `crawl` 段不是对象时拒绝写入并给出 `INVALID_PARAM` 修复指引，不再静默丢弃原配置段后用默认值整文件覆盖。与 AI 配置写入前校验（Issue #1706）同口径。

### Added

- 快速上手文档（中英）补充 Windows / pipx 安装路径与中文控制台 `PYTHONUTF8` 提示；发布清单新增 release notes 写作契约（发版日一次成稿、开发期只进 `[Unreleased]`）。

## [4.2.3] - 2026-12-21

[4.2.3 发行说明 / Release notes](docs/releases/4.2.3.md)

### Documentation

- 修正 awesome 列表投稿指南（`docs/marketing/awesome-submissions.md`）中的陈旧事实：当前版本更新为 4.2.3 并改为「以 PyPI / README release badge 为准」的口径；覆盖率一项据实改写（CI 当前不上传覆盖率、README 首页不展示覆盖率 badge）；demo 资产名修正为实际的 `demo/demo-zh.gif`、`demo/demo-en.gif`；awesome-claude-code 渠道约束的引用改指真实出处（`ROADMAP.md` 与本文件投稿记录表）。仅文档修正，CLI / MCP 行为与信封不变。

## [4.2.2] - 2026-12-21

[4.2.2 发行说明 / Release notes](docs/releases/4.2.2.md)

### Security

- 写请求已派发后命中 HTTP 429 或业务码 9 时，招聘者 `hr collect` / `hr accept-resume` 与求职者 `boss greet` / `boss apply` / `boss exchange` / `boss mark` 现在返回 `ACTION_UNCONFIRMED` 并标记 `outcome_unknown=true` 与 `replay_safe=false`，避免 Agent 按可重试错误码重放已发出的写操作；经预约门禁的求职者写命令在结果未知时保留本地预约。平台原始码 9 与共享请求冷却保留；读取与写前只读预检命中限流仍返回可重试的 `RATE_LIMITED`，行为不变。

## [4.2.1] - 2026-12-21

[4.2.1 发行说明 / Release notes](docs/releases/4.2.1.md)

### Security

- 招聘者聊天页的写动作（发送消息、索取联系方式、交换简历）在写脚本已派发后遇到 HTTP 429 或业务码 9 时，改为返回 `ACTION_UNCONFIRMED` 并标记 `outcome_unknown=true` 与 `replay_safe=false`；向导自动重试与 `--resume` 不再重放该步骤，避免把同一条消息或同一次交换请求派发两次。平台原始码 9、共享请求冷却与 `confirmation_stop=RATE_LIMITED` 保留；读取与写前 `friend_detail` 预检命中限流仍返回可重试的 `RATE_LIMITED`。

## [4.2.0] - 2026-12-19

[4.2.0 发行说明 / Release notes](docs/releases/4.2.0.md)

### Security

- `login --curl-file` 现在只保留 BOSS 登录与接口所需的 `wt2` / `__zp_stoken__` / `bst` / `wbg` / `zp_at` Cookie，解析阶段丢弃其他 Cookie，避免把任意 Cookie 名重新种到 `.zhipin.com`；同名保留 Cookie 冲突仍按原错误拒绝。
- MCP HTTP/SSE 的 `--allow-host` / `--allow-origin` 现在按严格的 `HOST[:PORT]` / `http(s)://HOST[:PORT]` 解析；请求在进入 SDK 的前缀式 `:*` 匹配前先校验并规范化 Host / Origin，拒绝 userinfo、畸形端口、路径、查询、片段与后缀混淆。合法 IPv4、IPv6、默认端口和回环行为保留。

### Changed

- CLI 将 `hints.next_actions` 中含参数占位符的 `boss` 命令替换为对应的 `--help` 命令，保留数据目录等全局选项并去重。根帮助补充 `boss --json` 与 `boss-mcp` 入口。
- 稳定版在 PyPI 与 GHCR 发布成功后才创建 GitHub Release。稳定版与预发布版均先上传 wheel 和 sdist，再公开草稿。预发布版跳过 PyPI 与 MCP Registry，不更新 GHCR `latest`。Release 正文来自 `docs/releases/<version>.md`，后附自动生成的 PR 列表。
- MCP Registry 发布前按固定 SHA-256 校验 `mcp-publisher` 下载包，并从当前仓库名生成镜像地址。
- PyPI 项目页新增 `Changelog` 与 `Releases` 链接；发布说明中的仓库内链接改为按 tag pin 的绝对链接。

### Fixed

- `hr collect` 在写请求返回后，响应分类或错误解析抛出未知异常时不再落成可重试的 `NETWORK_ERROR`，统一返回 `ACTION_UNCONFIRMED` 并保留核对官方收藏星标的恢复指引。
- 招聘者聊天页动作期间命中 HTTP 429 或 `/wapi/` 响应业务码 9 时，统一写入共享请求冷却并停止动作后历史回读；限流不再进入账号/环境风控锁存，动作结果保守保留 `confirmation_stop=RATE_LIMITED`。
- 发版重跑会替换同名的工作流中间产物。PyPI 发布改用 `uv publish --check-url https://pypi.org/simple`，上传前按 simple 索引的哈希跳过内容相同的文件，并在上传报错后复查。

## [4.1.0] - 2026-12-19

[4.1.0 发行说明 / Release notes](docs/releases/4.1.0.md)

### Added

- 新增 `boss hr collect`：单次收藏推荐牛人详情上的候选人（Issue #3466）。请求契约为已核实的 `POST /wapi/zprelation/userMark/add`，表单字段 `markType=5`、`encryptMarkId`（推荐卡片 `encryptGeekId`）、`securityId`。默认不请求：无 `--yes` 返回 `CONFIRMATION_REQUIRED`，`--dry-run` 只预览且不登录。停止开关在任何请求之前拒绝。成功信封给出 `collected` 与 `mark_type`，不回显 `securityId`。写响应内嵌 5xx 与 HTTP 5xx 返回不可重试的 `ACTION_UNCONFIRMED`，并要求到官方页面核对收藏星标，不指向聊天记录。取消收藏和收藏列表缺少脱敏协议，本版不实现。MCP 工具 `boss_hr_collect` 同步暴露，`yes` 默认不传。测试全部离线。

### Security

- 平台 HTTP 请求的登录 Cookie 现在绑定到 `.zhipin.com` 并强制 `Secure`，不再随跨域重定向发送；每一跳出站请求（含重定向）在真正发送前校验 HTTPS 与 BOSS 精确域，跨域或 HTTPS→HTTP 降级会在第二跳发出前直接阻断。客户端还会在解析正文前校验最终 URL，异域或明文响应按不可解析的平台响应 fail-closed；登录态验证使用同一道 guard。Cookie 提取同时改为精确域边界匹配，拒绝仿冒同缀域。
- CDP 通道只接受本机回环 HTTP(S) 地址，并校验 `/json/version`、`/json` 返回的 WebSocket 与基址同主机、同端口；远程 CDP 配置现在返回参数错误。此前依赖远程调试端点的用户需在目标机器本地运行 CLI。
- 向导 TTY 的错误、恢复动作和下一步命令统一先脱敏再渲染，避免 `wt2`、`__zp_stoken__` 或 `--token SECRET` 出现在终端、截图和会话日志中。
- 招聘者聊天页响应开始识别页面事件风险码 `38`，与已有账号风险码一样停止并锁存，不继续轮询或切换通道。
- MCP HTTP/SSE 传输默认启用 DNS rebinding 防护，只信任回环 Host / Origin；绑定 `0.0.0.0` / `::` 时远程访问必须显式配置 `--allow-host` / `--allow-origin`，避免恶意网页借 DNS rebinding 调用本地 MCP 工具（GHSA-h37c-g3h3-85jr）。

### Changed

- 双语 README 与 AI 模型接入文档更新 OpenDesign Go 链接，补充推广合伙人返佣披露，并增加 README 合作推广入口（PR #3530）。
- 更新锁定的 `cryptography` 51.0.1、`filelock` 4.5.0、`ruff` 0.17.7、`virtualenv` 21.17.3、`types-PyYAML` 6.0.12.20261206 与 `zstandard` 0.26.0（PR #3528 / #3529）。
- 发版工作流的工件上传与下载组件更新到 `actions/upload-artifact` v7.0.2 和 `actions/download-artifact` v8.0.2（PR #3527）。
- 发版门禁补齐完整历史校验、ruff / mypy / pre-commit / CLI schema 冒烟、全量离线测试、sdist 跟踪文件完整性检查，并要求 tag 提交属于 `origin/master` 历史；本地一键门禁固定走 `uv run --locked`，发布构建固定 Python 3.11.15。
- 刷新贡献者与 Star History 展示快照；中英文 README 的招聘者命令列表补入 `collect`。

### Fixed

- `hr collect` 在写请求派发后遇到普通异常时不再误报为可重试的 `NETWORK_ERROR`，统一返回 `ACTION_UNCONFIRMED`（`replay_safe=false`）；招聘者认证异常改为 `AUTH_REQUIRED`，保留当前数据目录的登录恢复动作。
- `hr collect` 对浏览器来源不可用、代理配置错误、首页导航失败、浏览器内核缺失、参数编码失败与连接类异常等「请求确定未发出」的派发前错误，改回真实错误码，不再误报 `ACTION_UNCONFIRMED` 并阻止用户修正后重试。
- `hr collect` 遇到风控或未识别平台响应时保持 `collected=null`，并显式返回 `outcome_unknown=true` / `replay_safe=false`；平台报错不再被调用方误读成「明确未收藏」，也不诱导自动重放。
- CDP 聊天页目标现在必须是 HTTPS 的 BOSS 页面；明文聊天页即使来自回环调试端点也会被拒绝。
- 向导的普通结果、摘要、文件路径、digest 摘要、AI 输出与采集错误统一走脱敏出口；JSON 信封和终端文本现在也能识别空格分隔的 `--token SECRET` / `--api-key SECRET`，同时保留 `--api-key <key>` 占位符。
- 基础安装未包含可选 MCP SDK 依赖时，`boss-mcp --help` 输出安装提示而非 traceback；portable 安装包改为安装 `wheel[mcp]`，并补上 `boss-mcp` 可用性说明。
- `mcp` extra 显式声明代码直接使用的 `anyio` 与 `jsonschema`，不再依赖 `mcp` 包的传递依赖。
- MCP 超时或取消 `hr collect` 时不再建议读取聊天记录或自动重放，改为提示核对官方推荐页收藏星标，并保留结果未知、不可重放语义。
- CDP 回环校验接受 `0:0:0:0:0:0:0:1` 等完整 IPv6 展开写法，同时继续拒绝 `localhost.evil`、`0.0.0.0` 与非回环地址。

## [4.0.0] - 2026-12-10

[4.0.0 发行说明 / Release notes](docs/releases/4.0.0.md)

### Changed

- **破坏性变更（4.0 / 信封 2.0）**：CLI 与 MCP 的 `command` 使用具体操作标识（如 `config.list`、`config.get`），无法确定操作时才返回已确定的命名空间。七个顶层键和写结果核对、禁止重放的语义不变。宿主须按版本解析并用调用 ID 关联历史记录；旧宿主请继续使用 3.x。见[迁移表与桌面验收要求](docs/maintainer/envelope-command-migration.md)。

### Fixed

- CLI 和 MCP 在输出无法序列化时保留原操作的布尔安全标记，提示先核对执行结果，避免盲目重试。普通平台错误信封同样区分证据来源：平台自报不能证明请求未发出、结果已知或可以重试。

- MCP 工具结果在严格 JSON 序列化最终兜底为 `INTERNAL_ERROR` 时，现在同步将 `CallToolResult.is_error` 标记为失败，避免客户端把错误信封识别为成功（Issue #3519）。
