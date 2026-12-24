# 破坏性变更与升级指南约定

> 适用范围：JSON 信封、command / schema 标识与本地持久状态（`~/.boss-agent/`）的破坏性变更。
> [发布清单](release-checklist.md) · [信封 command 迁移契约（3.x → 4.0）](envelope-command-migration.md) · [ADR0004](../adr/0004-envelope-and-error-contract.md) · [English](upgrade-guide.en.md)

## 何时必须写升级说明

外部可感知的破坏性变更，必须在**同一 PR** 附带升级说明与迁移映射，不攒到发版再补。命中下列任一条即算破坏性变更：

- 七键信封 `{ok, schema_version, command, data, pagination, error, hints}` 的结构、`schema_version` 取值（当前 `2.0`，真源为 `src/boss_agent_cli/services/operation_identity.py`）或 `command` / `error` / `hints` 的语义变化。
- `boss schema --format native` 描述的能力面、MCP 工具名或参数契约变化。
- 本地持久状态的布局或语义变化：`cache/boss_agent.db` 的表结构、`auth/` 加密登录态、`config.json`、`resumes/`、`cache/index_cache.json`。
- 退出码、错误码（`src/boss_agent_cli/schema/error_codes.py`）或 `recovery_action` 恢复指引口径的变化。

纯新增（新命令、新工具、信封加可选字段）不需要单独的升级说明，但必须记入 `CHANGELOG.md` 的 `[Unreleased]` 段。判定不清时按破坏性处理：多写一份说明的成本远低于用户拿着旧解析器读新数据。

## 写在哪

- 版本级升级说明统一写 `docs/releases/<version>.md`，它是 GitHub Release 正文的唯一来源；发版日一次性写成，批次累计期间不回改（见[发布清单](release-checklist.md)第 1 节）。
- 开发期间，破坏性变更先记入 `CHANGELOG.md` 的 `[Unreleased]` 段，写明影响面（信封 / schema / 本地状态）与受影响版本区间。
- 单个变更需要完整迁移映射表时（如 3.x → 4.0 的 command 标识迁移），按 `envelope-command-migration.md` 的模式办：契约与全量映射表放 `docs/maintainer/`，`docs/releases/<version>.md` 用钉住 `v<version>` 的绝对路径链接过去。
- 同一张表只维护一处：CHANGELOG 与发行说明引用它，不复制内容，避免三份记录漂移。

## 迁移映射的格式

映射表要回答三个问题：旧值是什么意思、新值是什么意思、两者如何判别。沿用 4.0.0 的列结构：

| 列 | 内容 |
|---|---|
| 操作 | 新标识或目标状态 |
| CLI 路径/判别 | 真实 CLI 路径或解析证据，用于区分新旧 |
| 历史静态值/边界 | 旧信封中的静态取值；一对多关系如实标注 |
| MCP tool/action/default | MCP 侧对应工具与 action 默认值 |

硬性要求：

- 一对多的旧值必须注明「仅凭旧信封无法还原动作」，请求侧 argv / tool / action 必须一起升级；MCP 工具与操作不保证一对一。
- 历史记录不原地重写：用调用 ID 与原始 argv 或 tool/action 关联历史结果，不从旧记录反推新语义。
- 动态解析不出静态值的，如实标注「dynamic helper (not statically resolved)」，不伪装成静态确值。
- 迁移说明不承诺权限、派发或可安全重试；操作标识不是重试许可。

## 本地状态的兼容原则

现状盘点（以代码为准，改动前先复核）：

- `cache/boss_agent.db`：SQLite 缓存库（`CacheStore`，见 `src/boss_agent_cli/cache/store.py`）。表结构演进走 `PRAGMA table_info` 幂等检查加 `ALTER TABLE ADD COLUMN`，检查与变更在同一 `BEGIN IMMEDIATE` 写事务（`_migration_write_transaction`）里执行，并发进程不会重复迁移。
- `auth/session.enc` 与 `auth/salt`：Fernet 加密登录态（`TokenStore`）。密文损坏按未登录处理并引导重新登录，`salt` 保留供下次登录复用。
- `config.json`：启动时与内置默认值合并；未知键容忍、非法值回退默认，旧文件不会卡死启动。
- `resumes/*.json` 与 `cache/index_cache.json`：文件级状态；`resumes/` 保留旧文件名回退，旧盘文件仍可读。

演进规则：

1. **只增不改旧数据语义。** 加列必须带对旧行安全的默认值；不改写既有列的含义，不重排既有字段语义。
2. **单调演进，旧代际不删不覆。** 迁移不 DROP 旧表、旧列或旧文件。确需重建（如 `_migrate_dedupe_keys` 的主键重建）时，在同一写事务里「建新表 → 拷贝可读旧行 → RENAME」，全部保留；不确定的旧行保留为空归属，不静默丢弃。
3. **迁移必须并发安全。** 检查与变更同事务串行化；等锁超时按忙上报，约束冲突如实上抛，不把冲突吞成「无需迁移」，也不误报成库损坏引导用户删库。
4. **旧数据自身不兼容时报告，不静默清理。** 迁移期约束冲突按 `CacheDatabaseInvalid` 处理，给出备份与重建指引，由用户决定，不由代码替用户删数据。
5. **破坏性迁移必须给出路。** 二选一并写进升级说明：提供降级或迁移路径（旧版本仍可读，或有导出步骤），或给出明确的重新初始化指引（备份哪些文件、删除后哪些命令会自动重建、需要重新执行什么）。恢复指引不依赖用户猜测。
6. **升级不清登录态、不清配置。** 若密钥派生、存储格式或文件布局变化，保留旧代际文件并提供迁移或并存方案；「删了重登录」只能作为最后手段，且必须显式告知代价。

涉及 SQLite 结构变更的 PR，附带「旧库升级」与「全新库初始化」两条路径的回归测试；涉及登录态或配置格式的，附带旧文件可读性测试。

## 表结构快照与漂移守卫

`cache/boss_agent.db` 的完整表结构快照登记在 `docs/maintainer/state-schema.snapshot.json`（含 `sqlite_master` 全部对象 DDL 与关键 PRAGMA，键排序、无时间戳、不含本机路径）。守卫测试 `tests/test_state_schema_snapshot.py` 在临时目录按当前代码建库导出结构，与该快照逐键比对：表结构变了而快照没更新即失败。

开发者动作：

- 改动 `CacheStore._init_tables` 或任一 `_migrate_*` 迁移后，重新生成快照：`uv run python scripts/generate_state_schema_snapshot.py`，并把再生成结果与本 PR 的 schema 变更一起提交。
- 快照更新与 schema 变更必须在**同一 PR**；若变更对外可感知（旧库升级路径、数据语义、需用户动作），同时按本文件上文写升级说明与迁移映射。
- 兼容性判定沿用「本地状态的兼容原则」：只增不改旧语义的加列属非破坏性，但快照仍须更新；重建主键、删列、改语义属破坏性，必须给出降级/迁移路径或明确的重新初始化指引。
- 守卫失败且变更并非有意时，先怀疑迁移代码本身出错，不要为了绿灯顺手更新快照。

## 与 release-checklist 的挂接点

- [发布清单](release-checklist.md)第 1 节（Confirm scope）在合入前核对：本 PR 若含破坏性变更，`docs/releases/<version>.md` 与迁移映射已就位并被链接。
- 本约定是发版门禁的上游：升级说明随变更 PR 落地，发版日只做汇总与成稿，不在发版日补写迁移表。
- 文档守卫（`tests/test_agent_docs.py`、`tests/test_open_source_docs.py`）校验文档结构与链接；新增维护者文档时同步登记到 `docs/README.md` 与 `docs/README.en.md` 的维护者索引。
