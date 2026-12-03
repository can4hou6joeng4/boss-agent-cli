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
- `recruiter-resume` 同时覆盖只读查看与 `--exchange` 写操作，旧值不能用于判断是否可重放。
- `wizard` 同时覆盖 run / resume / status / stop；仅凭旧值无法知道调用方是新建、恢复、查询还是停止。
- MCP 子进程失败路径当前只取 argv 前两段（例如 `hr jobs list` → `hr.jobs`、`ai local status` → `ai.local`），这是迁移要修的出口差异，不是目标操作标识。

## 各出口的统一规则

- **CLI 成功**：`command` 使用完整操作标识。单层命令保持一级命令名。
- **CLI 认证失败**：`@handle_auth_errors(...)` 必须与同一命令的成功信封使用同一个操作标识。当前部分命令已经对齐（如 `hr whoami` → `recruiter-whoami`），迁移时逐项核对。
- **CLI 用法错误**：从已解析的 Click 路径取最深确定操作。能确定子命令时用全名（`config.get`、`resume.show`），只能确定命令组时用命名空间（`config`、`hr.jobs`），全局选项错误保留 `boss`。不允许把子命令错误一律归到最外层。
- **MCP 参数错误**：先按工具、action 与参数解析操作；能唯一确定时用全名，action 缺失或非法时用最深命名空间。工具名、action、参数名放 `error.details`，不放进 `command`。未知工具使用 `mcp` 诊断根，并在 `error.details.tool` 保留原始工具名。
- **MCP 子进程失败**：从完整 CLI argv 解析操作，而不是只取前两段；无法解析时退回最深确定命名空间。MCP 已解析到工具但 CLI argv 不可判定时，仍以 argv 为准确认操作。
- **`schema_version` 与消费者迁移**：迁移落地时把 `schema_version` 提升到新的 major 值（建议 `2.0`），并在 CHANGELOG、命令参考与本文的映射表中列出全部变更。不提供 `command` 双值并行：消费者按 `schema_version` 分支，用映射表完成一次性迁移。旧值一对多的条目（`config`、`resume`、`wizard`、`recruiter-resume`）无法从旧信封反推操作，消费方需要同时升级请求侧记录或接受迁移后的新值。
- **错误详情与重放**：`command` 的命名变化不得影响 `error.recoverable`、`error.recovery_action`、`error.details.replay_safe` 与 `error.details.outcome_unknown`。确定性参数错误、用法错误、MCP 参数校验失败不得凭空产生「结果未知」；写操作的结果未知仍由原有错误码与详情字段表达。

## 迁移步骤

1. 冻结本文的词汇表与映射表，补齐完整只读库存和 fixture 矩阵；确认所有一对多与多对多条目。
2. 把路径解析与操作标识生成下沉到一个共享服务，CLI 成功、认证、用法错误与 MCP 参数 / 子进程失败共用同一判定，避免 commands 与 wizard / MCP 两份实现漂移。
3. 按命令族逐个切换 emit 路径；每切换一个旧值，就从 `tests/test_cli_invariants.py` 的遗留清单删除对应条目，并补一条该族的成功 / 错误出口契约测试。
4. 切换 MCP 参数错误与子进程失败路径：`command` 使用操作标识，`error.details` 保留工具名 / action；移除按 argv 前两段拼接的临时规则。
5. 提升 `schema_version`，更新命令参考、Agent 文档与 CHANGELOG 的迁移说明；确认 3.x 分支不再接收新词汇。
6. 发布前用 fixture 矩阵逐项比对成功、认证失败、用法错误、MCP 参数错误、MCP 子进程失败的 `command`，并确认七键信封、退出码与重放字段未变。

## 验收与守卫

- 每个 emit / 解析出口都返回已登记的操作标识或命名空间；出现第四种风格时本地门禁失败。
- 同一次调用在成功、认证失败、用法错误、MCP 参数错误、MCP 子进程失败下解析到同一操作；无法确定时落到同一最深命名空间。
- 旧值一对多与 MCP 多对多条目在映射表中有显式记录，测试不得把旧值反推成唯一操作。
- 错误路径不得改动 `replay_safe` / `outcome_unknown` 的含义；确定性失败不带「结果未知」标记。
- 静态 AST 守卫之外，至少保留一组离线 fixture 契约测试，覆盖本轮已确认的出口差异；完整运行时覆盖仍需单独矩阵。

## 非目标

- 本轮不修改 `command`、`schema_version`、CLI 或 MCP 的运行时行为，不新增 schema 字段或生产注册表。
- 不一次性改名全库，不把候选操作标识暴露为可调用命令，不提交 major 切换。
- 不根据 `command` 命名推断读写、权限或重放语义。
- 不把历史清单或静态统计当作运行时全覆盖，也不在公开文档复制会随代码变化的条目数量。
