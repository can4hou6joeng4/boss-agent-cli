# 信封 command 迁移设计（3.x → major）

> 状态：设计候选，尚未实现。本文描述下一个 major 可能采用的 `command` 词汇表；3.x 继续按完整字符串匹配现有取值。
>
> 相关：[命令参考](../commands.md) · [信封与错误契约 ADR](../adr/0004-envelope-and-error-contract.md) · English: [envelope-command-migration.en.md](envelope-command-migration.en.md)

## 状态与范围

- 这是破坏性 JSON 契约变更的**设计候选**，不随 3.x 发布。当前 `schema_version` 仍是 `1.0`，运行时接受与产出的仍是历史取值。
- 本文中的操作标识（如 `config.get`、`hr.jobs.list`）是迁移目标，不是已支持的 CLI 子命令、`boss schema` 命令或 MCP 工具名。迁移落地前，任何入口都不接受它们。
- 七键信封保持不变：不增加第八个键，不让 `command` 同时携带新旧两个值，也不根据命名推断读写属性或可重放性。
- 迁移应在一次 major 中完成，避免成功路径与错误路径长期指向不同词汇表。

## 现状与约束

`command` 目前同时存在三种历史风格：

- 一级命令名：`config`、`resume`、`wizard`、`preset`、`shortlist`；
- 点号层级：`crawl.status`、`agent.review.approve`、`ai.local.status`；
- 连字符扁平：`favorites-list`、`recruiter-jobs-list`、`ai-analyze-jd`。

由此带来三类问题：

1. **子操作丢失**：`config get` / `config list` / `config set` 都报 `config`；`resume show` / `resume list` 都报 `resume`；`wizard run` / `resume` / `status` / `stop` 都报 `wizard`。调用方无法只按 `command` 分支。
2. **出口不一致**：CLI 成功、认证失败、用法错误、MCP 参数错误与 MCP 子进程失败可能对同一次调用给出不同名字。例如 `hr whoami` 成功时是 `recruiter-whoami`，CLI 用法错误时是 `hr`，MCP 子进程失败时是 `hr.whoami`。
3. **与能力真源对不上**：`favorites-list`、`recruiter-jobs-list` 不在 `boss schema` 的一级命令表里，MCP 工具名（`boss_favorites_list`）又接近第三种风格，容易被误当成稳定路由键。

几个必须保留的约束：

- **旧值到操作是一对多**。`config` 覆盖四个操作，`resume` 覆盖多个本地简历操作，`wizard` 覆盖四个动作。仅凭旧信封无法唯一还原调用方意图，迁移映射必须显式列出这种一对多关系，不能反向猜测。
- **MCP 工具与操作是多对多**。`boss_hr_resume` 与 `boss_hr_exchange` 都落到 CLI 的 `hr resume`；`boss_config`、`boss_hr_jobs`、`boss_wizard` 用 `action` 或选项区分多个操作。MCP 工具名不能直接当作操作标识。
- **静态统计不是运行时覆盖**。AST 守卫只收集 emit 调用与认证装饰器里能直接读出的字符串字面量，动态拼接、第三方 wrapper 与未来新增出口都可能绕过。本文不复制条目数量，也不把历史清单当作现状；完整库存需要在迁移前按出口做 fixture 矩阵。
- **命名不承载语义**。`command` 只回答「这是哪个操作」，不回答读写、是否可重放、是否结果未知。这些仍由 `error.code`、`error.recoverable`、`error.recovery_action` 与 `error.details.replay_safe` / `outcome_unknown` 表达。

## 目标操作标识

推荐方案：**点号分层，层内保留现有连字符，根沿 CLI 顶层命令**。不采用 `recruiter.*` 作为根：CLI 的稳定入口是 `boss hr ...`，信封词汇应跟随用户实际调用的命令树。

| CLI 调用 | 目标操作标识 |
|----------|--------------|
| `boss config get <key>` | `config.get` |
| `boss favorites list` | `favorites.list` |
| `boss hr jobs list` | `hr.jobs.list` |
| `boss hr resume <geek_id> ...` | `hr.resume.show` |
| `boss hr resume --exchange ...` | `hr.resume.exchange` |
| `boss wizard --input-json ...` | `wizard.run` |
| `boss wizard --resume <run_id>` | `wizard.resume` |
| `boss wizard --status <run_id>` | `wizard.status` |
| `boss wizard --stop <run_id>` | `wizard.stop` |

规则：

1. **能唯一确定操作时用全名**。即使参数缺失，只要 CLI 路径已确定，也用完整操作标识。例如 `boss config get` 缺 KEY，仍是 `config.get`。
2. **不能唯一确定时用最深确定命名空间**。例如 `boss hr jobs --bogus` 只能确定到 `hr.jobs`；`boss hr --bogus` 只能确定到 `hr`；MCP `boss_config` 缺少 `action` 时只能确定到 `config`。命名空间不是操作，只用于表达「操作未能确定」。
3. **诊断工具名放 `error.details`**，不放进 `command`。MCP 参数错误应在 `error.details.tool` 保留 `boss_config` 等工具名，必要时在 `error.details.action` 保留调用方给的 action；`command` 仍使用操作标识或最深命名空间。
4. **只有单层能力的命令保持单段**。`search`、`schema`、`cities` 这类没有子操作歧义的顶层命令不强行加点，仍使用完整一级命令名。
5. **保留两个诊断根**：`boss` 用于命令尚未解析的全局选项 / 入口错误，`mcp` 用于 MCP 请求尚未解析到任何 CLI 操作的错误（例如未知工具）。两者不是 CLI 命令，也不应出现在成功信封里。
6. **不据命名推断读写或重放**。`hr.resume.show` 与 `hr.resume.exchange` 共享父命名空间但语义不同；`favorites.list` 与 `favorites.sync` 同理。重放判定继续只读错误详情字段。

## 映射表结构

迁移前需要一张可审核的表，至少包含四列：

| 列 | 含义 |
|----|------|
| 操作标识 | 目标词汇表中的完整操作名或命名空间 |
| CLI 路径 / 判别 | 顶层命令、子命令、选项开关或位置参数，说明如何唯一确定该操作 |
| 旧 `command` 值 | 当前可能产出的一个或多个值；一对多必须逐项列出 |
| MCP 工具 / action / 默认 | 对应工具名、action 取值与默认值；没有 MCP 暴露时写 `—` |

库存应从现有只读来源生成并人工核对，而不是手写全表：

- AST 扫描 `emit_success` / `emit_error` / `handle_output` / `handle_error_output` / `handle_not_supported` / `handle_platform_error_output` 与 `@handle_auth_errors(...)`，得到当前出口取值；
- `boss schema` 的命令树与 `docs/commands.md` 的命令路径，得到 CLI 路径；
- `schema/tool_catalog.py` 与 `mcp_args._build_args`，得到 MCP 工具、action、默认值与 CLI argv；
- 再用 fixture 矩阵验证每个出口在成功、认证失败、用法错误、MCP 参数错误、MCP 子进程失败下的实际 `command`。

本轮不新增 production schema 字段或运行时注册表；上述库存先以设计表、只读脚本或测试材料表达，待词汇表拍板后再决定是否下沉为共享解析器。

库存的覆盖证据分三层记录，不能互相替代：

- **静态对照**：遍历实际注册的 Click 命令树，再对照 emit 调用、共享帮助函数、工具目录与参数映射。动态 `command` 实参应保留来源与调用分支，不能从旧 wire 字符串反推唯一操作。
- **仅参数解析**：用合成参数覆盖 MCP 的 action 变体，经 `_build_args` 和 Click 参数解析确认路径；不执行命令回调，因此不能证明成功、认证或业务错误出口已验证。
- **运行时 fixture**：使用隔离数据目录、CliRunner 和 mock，记录实际调用、`command`、错误码与退出码。`tests/test_envelope_command_migration_809.py` 锁住代表性的现状差异；未跑到的出口仍须标为未验证，不能因测试通过宣称命名已经统一。

### 代表性条目

下表只覆盖已逐项核对过的代表能力，不是完整映射，也不代表未列出的能力已经设计完成。

| 操作标识 | CLI 路径 / 判别 | 旧 `command` 值（可一对多） | MCP 工具 / action / 默认 |
|----------|-----------------|------------------------------|---------------------------|
| `config.get` | `boss config get <key>` | `config`（也覆盖 `list` / `set` / `reset`） | `boss_config` / `action=get` / 无默认（`action` 必填） |
| `favorites.list` | `boss favorites list [--page]` | `favorites-list` | `boss_favorites_list` / 无 action / `page=1` |
| `hr.jobs.list` | `boss hr jobs list [--page]` | `recruiter-jobs-list`；MCP 子进程失败时可能是 `hr.jobs` | `boss_hr_jobs` / `action=list` / 默认 `list` |
| `hr.resume.show` | `boss hr resume <geek_id> --job-id ... --security-id ...` | `recruiter-resume`（与 exchange 共用） | `boss_hr_resume` / 无 action |
| `hr.resume.exchange` | `boss hr resume --exchange --friend-id ... [--type phone\|wechat]` | `recruiter-resume`（与 show 共用） | `boss_hr_exchange` / 无 action / `type=phone` |
| `wizard.run` | `boss wizard --input-json <json>` | `wizard`（四种动作共用） | `boss_wizard` / `action=run` / 默认 `run` |
| `wizard.resume` | `boss wizard --resume <run_id>` | `wizard`（四种动作共用） | `boss_wizard` / `action=resume` / `run_id` 必填 |
| `wizard.status` | `boss wizard --status <run_id>` | `wizard`（四种动作共用） | `boss_wizard` / `action=status` / `run_id` 必填 |
| `wizard.stop` | `boss wizard --stop <run_id>` | `wizard`（四种动作共用） | `boss_wizard` / `action=stop` / `run_id` 必填 |
| `ai.local.status` | `boss ai local status` | `ai.local.status`；MCP 子进程失败时可能是 `ai.local` | —（未暴露 MCP 工具） |
| `hr.whoami` | `boss hr whoami` | `recruiter-whoami`（成功 / 认证失败）；`hr`（CLI 用法错误）；`hr.whoami`（MCP 子进程失败） | `boss_hr_whoami` / 无 action |

说明：

- `config` 与 `resume` 的旧值都只能定位到命令组，不能区分具体操作；迁移后必须按 action / 子命令拆开。
- `recruiter-resume` 同时覆盖查看与 `--exchange`；查看分支也可能消耗额度，平台端点的 effect 为 unknown。候选后缀 `show` 不代表只读或可以安全重放，旧值同样不能用于这种判定。
- `wizard` 同时覆盖 run / resume / status / stop；仅凭旧值无法知道调用方是新建、恢复、查询还是停止。
- MCP 子进程失败路径当前只取 argv 前两段（例如 `hr jobs list` → `hr.jobs`、`ai local status` → `ai.local`），这是迁移要修的出口差异，不是目标操作标识。

### 其余操作族与默认值

以下是静态对照后的补充范围，不能当作各出口均已运行验证的证明。尖括号内为现有子命令或 action 的占位，不是新增的可调用语法；完整迁移仍需逐操作审定。

| 操作族 / 候选 | CLI 路径 / 判别 | 旧 `command` 与映射边界 | MCP 工具 / action / 默认 |
|---------------|----------------|-------------------------|---------------------------|
| `config.list` / `set` / `reset` | `config list\|set\|reset`；裸 `config` 隐式调用 list | 均为 `config`；不能从旧值区分 get 与其余操作 | `boss_config`，action 必填且无默认；裸 CLI 的 list 默认不能套到 MCP |
| `resume.<子命令>` | `resume init\|list\|show\|edit\|delete\|export\|import\|clone\|diff\|link\|applications` | 均为 `resume` | 对应 `boss_resume_*`；按工具目录保留参数默认，如 init 的 template=default |
| `shortlist.<子命令>` / `watch.<子命令>` / `preset.<子命令>` | 沿各自已注册子命令路径 | 旧值分别只有 `shortlist` / `watch` / `preset` | 对应 `boss_shortlist_*` / `boss_watch_*` / `boss_preset_*`，不能把工具名本身当 wire 标识 |
| `favorites.sync` | `favorites sync` | `favorites-sync`；与 list 分开 | `boss_favorites_sync`，无 action；远端读取并写本地职位池 |
| `ai.<子命令>` | 如 `ai analyze-jd` / `ai cover-letter` | 成功值为 `ai-*`，共享文本 / 参数校验等错误可能只报 `ai` | 对应已暴露的 `boss_ai_*`；config / polish 无 MCP 工具 |
| `ai.local.<子命令>` | `ai local status\|configure\|pull\|import\|smoke` | 已有点号值，但入口错误仍可能只报 `ai` | 未暴露 MCP 工具；调用私有 fallback helper 不等于存在对应工具 |
| `agent.review.<子命令>` / `agent.pending.list` | `agent review list\|approve\|reject`；`agent pending list` | `agent.review.*` / `agent.pending.list`；fallback 可能只有两段 | `boss_agent_review` / `boss_agent_pending` 的名字省略 list；approve / reject 有独立工具 |
| `crawl.<子命令>` | 沿已注册子命令；run 为前台，start 为后台创建 | run 使用 `crawl`，resume 的不同分支可能为 `crawl` / `crawl.resume`；run / start 不是别名 | 只暴露 `boss_crawl_status` / `boss_crawl_results` / `boss_crawl_shortlist`，不能补造其余工具 |
| `hr.jobs.online` / `offline` / `detail` | `hr jobs online\|offline\|detail` | `recruiter-jobs-*`；与 list 不同操作 | online / offline 由 `boss_hr_jobs.action` 选择，job_id 条件必填；detail 用独立 `boss_hr_jobs_detail` |
| `wizard.<action>` | 由已解析 selector 或有效交互选择确定 | `wizard` 折叠四种动作；run_id 本身不意味着 resume | `boss_wizard` 默认 run；仅 run / resume 可带 timeout（宿主默认 120 秒），status / stop 不接受 timeout |
| 单层能力 | 如 `search` / `stats` / `chat-summary` / `batch-greet` | 保持现有完整顶层名字；段内连字符不拆成层级 | 工具参数默认仍沿用各自契约，不为 wire 命名改默认或读写注解 |

未来新增收藏能力时，应按最终获批的 CLI 路径、角色与工具参数另列操作和出口，而不是从 `favorites-*` 猜协议或重放属性。当前 `favorites list/sync` 是职位收藏；本迁移候选不增加收藏命令，也不授权向 3.x 遗留允许集随意追加新值。

### 隐式入口与尚未确定操作的出口

| 调用 / 场景 | 现有出口 | 候选判定 |
|-------------|----------|----------|
| 裸 `config` | 成功信封 `config` | 已明确隐式 list，候选为 `config.list` |
| 裸 `boss --json`，没有 workflow 输入 | `wizard` / `WIZARD_INPUT_REQUIRED` | 已进入向导但动作未确定，只能为 `wizard` 命名空间；不能硬猜 `wizard.run` |
| wizard 同时给 `--status` 与 `--stop` | `wizard` / `INVALID_PARAM` | selector 冲突，只能确定 `wizard` 命名空间 |
| `hr jobs list --page` 缺值 | `hr` / `INVALID_PARAM` | argv 已能确定叶子时用 `hr.jobs.list`；不能依赖异常始终携带完整 Click context |
| `hr jobs --bogus` | `hr` / `INVALID_PARAM` | 只能到 `hr.jobs`，不能补默认 list |
| MCP `boss_config` 缺 action / 未知工具 | 当前参数错误的 command 是工具名 | 缺 action 用已确定命名空间；未知工具用 `mcp`，工具诊断放 `error.details` |

隐式 TTY 入口必须等实际交互选择后才能确定操作。`hr resume` 的默认 show 也须依据已解析的 `--exchange=false`；参数解析未完成时不能从旧 `recruiter-resume` 猜分支。序列化兜底当前保留已有字符串 command，缺失时使用 `unknown`，这类非直接 emit 出口也须纳入诊断映射，不能当作某个成功操作。

### 内部判定键与 wire 标识

未来共享解析器只能在明确的输出边界生成 wire 标识。现有内部 `recruiter-*`、合规兼容键和读写判定不能机械替换成 `hr.*`：当前角色恢复判别能把 `recruiter-reply` 识别为招聘者侧，却会把直接代入的 `hr.reply` 判为非招聘者侧，即使 context 的 role 是 recruiter。这是未来替换可能导致恢复命令错侧的风险，不是已上线的 `hr.reply` 行为。

应先按内部操作证据生成错误恢复与安全判定，再转换最终 wire 值；或显式分离内部 policy key 与输出 operation。不得因此恢复 operating_mode 的历史模式限制。`_READ_ONLY_COMMANDS`、MCP 的动作 / 写模式判定、`outcome_unknown` / `replay_safe` 继续按既有证据工作，不能从新后缀推断。角色与重放回归复用 `tests/test_action_unconfirmed_role_contract_2921.py` 和 `tests/test_resume_view_replay_contract_3443.py` 等既有覆盖，不增加仅复述内部函数实现的测试。

## 各出口的统一规则

- **CLI 成功**：`command` 使用完整操作标识。单层命令保持一级命令名。
- **CLI 认证失败**：`@handle_auth_errors(...)` 必须与同一命令的成功信封使用同一个操作标识。当前部分命令已经对齐（如 `hr whoami` → `recruiter-whoami`），迁移时逐项核对。
- **CLI 用法错误**：从已解析的 Click 路径取最深确定操作。能确定子命令时用全名（`config.get`、`resume.show`），只能确定命令组时用命名空间（`config`、`hr.jobs`），全局选项错误保留 `boss`。不允许把子命令错误一律归到最外层。
- **MCP 参数错误**：先按工具、action 与参数解析操作；能唯一确定时用全名，action 缺失或非法时用最深命名空间。工具名、action、参数名放 `error.details`，不放进 `command`。未知工具使用 `mcp` 诊断根，并在 `error.details.tool` 保留原始工具名。
- **MCP 子进程失败**：从完整 CLI argv 解析操作，而不是只取前两段；无法解析时退回最深确定命名空间。MCP 已解析到工具但 CLI argv 不可判定时，仍以 argv 为准确认操作。
- **`schema_version` 与消费者迁移**：迁移落地时把 `schema_version` 提升到新的 major 值（建议 `2.0`），并在 GitHub Releases、命令参考与本文的映射表中列出全部变更。不提供 `command` 双值并行：消费者按 `schema_version` 分支，用映射表完成一次性迁移。旧值一对多的条目（`config`、`resume`、`wizard`、`recruiter-resume`）无法从旧信封反推操作，消费方需要同时升级请求侧记录或接受迁移后的新值。
- **错误详情与重放**：`command` 的命名变化不得影响 `error.recoverable`、`error.recovery_action`、`error.details.replay_safe` 与 `error.details.outcome_unknown`。确定性参数错误、用法错误、MCP 参数校验失败不得凭空产生「结果未知」；写操作的结果未知仍由原有错误码与详情字段表达。

## 迁移步骤

1. 冻结本文的词汇表与映射表，补齐完整只读库存和 fixture 矩阵；确认所有一对多与多对多条目。
2. 把路径解析与操作标识生成下沉到一个共享服务，CLI 成功、认证、用法错误与 MCP 参数 / 子进程失败共用同一判定，避免 commands 与 wizard / MCP 两份实现漂移。
3. 按命令族逐个切换 emit 路径；每切换一个旧值，就从 `tests/test_cli_invariants.py` 的遗留清单删除对应条目，并补一条该族的成功 / 错误出口契约测试。
4. 切换 MCP 参数错误与子进程失败路径：`command` 使用操作标识，`error.details` 保留工具名 / action；移除按 argv 前两段拼接的临时规则。
5. 提升 `schema_version`，更新命令参考、Agent 文档与 GitHub Releases 的迁移说明；确认 3.x 分支不再接收新词汇。
6. 发布前用 fixture 矩阵逐项比对成功、认证失败、用法错误、MCP 参数错误、MCP 子进程失败的 `command`，并确认七键信封、退出码与重放字段未变。

## 验收与守卫

- 每个 emit / 解析出口都返回已登记的操作标识或命名空间；出现第四种风格时本地门禁失败。
- 同一次调用在成功、认证失败、用法错误、MCP 参数错误、MCP 子进程失败下解析到同一操作；无法确定时落到同一最深命名空间。
- 旧值一对多与 MCP 多对多条目在映射表中有显式记录，测试不得把旧值反推成唯一操作。
- 错误路径不得改动 `replay_safe` / `outcome_unknown` 的含义；确定性失败不带「结果未知」标记。
- 静态 AST 守卫之外，至少保留一组离线 fixture 契约测试，覆盖本轮已确认的出口差异；完整运行时覆盖仍需单独矩阵。

### 桌面宿主发布验收（boss-cli）

后端通过自己的 fixture 不代表桌面工作台已兼容。发布新 major 前，在 boss-cli 的真实 CLI 适配器和结果处理入口注入离线进程 fixture（固定退出码、stdout、stderr；不登录、不访问平台），在两个仓库的发布验证记录中保留各自的版本或提交和执行结果。

| 用例 | 通过条件 |
| --- | --- |
| 同一命令组的两次不同操作都返回 3.x 的 `config`（`schema_version=1.0`） | 两次结果仍关联各自的原始调用，不能靠共享的旧标识分派。 |
| 新 major 的成功、MCP 参数拒绝、深层子进程失败 | 先按信封版本选解析器；同一可判定操作使用同一标识；不兼容版本不能继续执行后续写操作。 |
| 写操作返回结果未知（以及非零退出且 stdout 无法解析） | 能保留后端核对提示时保留；工作台不自动重放，也不把结果显示为确定失败或未发送。 |

## 非目标

- 本轮不修改 `command`、`schema_version`、CLI 或 MCP 的运行时行为，不新增 schema 字段或生产注册表。
- 不一次性改名全库，不把候选操作标识暴露为可调用命令，不提交 major 切换。
- 不根据 `command` 命名推断读写、权限或重放语义。
- 不把历史清单或静态统计当作运行时全覆盖，也不在公开文档复制会随代码变化的条目数量。
