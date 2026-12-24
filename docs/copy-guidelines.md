# 面向用户文案原则

<!-- copy-guidelines:v1 -->

面向用户的文案包括信封里的 `error.message`、`error.recovery_action`、`hints.next_actions`、`hints.operator_actions`，以及命令帮助与用户文档。它们是宿主 Agent 与真人读到本工具的第一体验。本文只约定这些文案该怎么措辞，不改变任何命令的运行时行为。

<!-- copy-guidelines:section principle -->
## 1) 原则：结果优先，实现下沉

一句话：用户懂名词，不等于用户懂实现。

- 结果优先：先说用户能得到什么、现在该做什么，再说原因。用户读到第一句就应当知道下一步。
- 实现下沉：实现级名词（库名、文件格式、内部机制）只出现在 changelog、ADR 与 `docs/maintainer/` 里；用户层用结果或产品级名词替代。
- 名词分级：产品级名词是用户已知、指向能力的词，保留；实现级名词是用户不需要、指向内部机制的词，替换成结果或下沉。

判断标准：一个词若换成它的「结果」或「产品级替代」后，用户照样能照着做，就该换；若它承载了用户必须知道的约束（如「结果可能已生效，禁止自动重试」），保留约束、去掉机制细节。

<!-- copy-guidelines:section vocabulary -->
## 2) 词汇分层

下表从本仓库真实文案归纳。左列是实现级词，只应在 changelog / ADR / `docs/maintainer/` 出现；中列是它在用户可见层（信封 message / recovery_action / hints）的替代表述；右列是说明。

| 实现级词（下沉） | 用户可见层替代表述 | 说明 |
| --- | --- | --- |
| `patchright` | 浏览器内核 | 用户只需知道内核缺失，安装命令放 recovery_action |
| `DrissionPage` | 采集环境 | 采集依赖是否就绪，不暴露库名 |
| `CDP` / `Chrome 调试端口` | 已登录的浏览器会话 | 需要说明通道时降级为「浏览器会话」，机制放细节 |
| `SQLite` / `cache/boss_agent.db` | 本地缓存 | 文件路径放 hints.operator_actions 或 error.details |
| `.control-lock.sqlite3` / `SingletonLock` | 本地锁 | 锁文件内部名对 Agent 无意义 |
| `headless` / `stdio` / 子进程 | （下沉，用户层不出现） | 属实现细节，只在维护者文档说明 |
| `Fernet` / `WAL` | （下沉，用户层不出现） | 同类实现级词，用户层无需出现 |

需要保留的产品级名词（示例，非穷举）：`MCP`、`AI`、`BOSS 直聘`、候选池、简历、投递、招呼、`workflow`、`run_id`、`checkpoint`、`shortlist`。这些词用户已知或指向能力，替换反而增加理解成本。

<!-- copy-guidelines:section envelope -->
## 3) 信封措辞规范

- `error.message`：一句话结果，不堆实现细节。结果未知的写操作先说「动作可能已生效」，再给核对动作，最后说「不要自动重试」。
- `error.recovery_action`：浅层动作加结果导向。能给可执行命令就给命令（指向刷新结果或核对记录的入口），能给核对入口就给核对入口；不写内部机制，不引导无界重试。
- `hints.next_actions`：只放可直接执行的命令，一次一条，是宿主 Agent 的执行通道。不要把自然语言或实现解释塞进来。
- `hints.operator_actions`：给真人的自然语言说明，TTY 下只渲染这一条。需要解释机制、给出路径细节时放这里，不放 next_actions。
- 实现级词降级：message / recovery_action 里避免实现级词，降级为结果或产品级名词；确需保留时放 operator_actions 或 error.details。

<!-- copy-guidelines:section examples -->
## 4) 正例与反例

以下均取自本仓库真实文案改写，用于对照，不改变登记表实际取值。

正例：

```text
ACTION_UNCONFIRMED.message
动作可能已生效：先用 boss chat 核对平台记录，不要自动重试
→ 结果优先、给浅层核对动作、无实现级词。

CONTACT_NOT_FOUND.recovery_action
boss chat
→ 单条可执行命令，指向刷新结果的入口，不解释内部通道。

ALREADY_GREETED.recovery_action
该招聘者已打过招呼：用 boss chat 查看会话，或用 boss search <关键词> 换一批职位
→ 确定性结果给出跟进路径，而非死胡同。

ENVIRONMENT_RISK.message
访问环境存在异常
→ 用结果级词，不写实现级的通道或反检测细节。
```

反例（以及应如何改写）：

```text
CRAWL_UNAVAILABLE.message（原文）
DrissionPage crawl 运行环境或 Hook 注入不可用
→ 问题：向用户甩 DrissionPage、Hook 等实现级词。
→ 改写：采集环境尚未就绪，请先安装采集组件后重新执行。

BROWSER_KERNEL_MISSING.message（原文）
patchright 浏览器内核缺失或与所需修订版不匹配
→ 问题：patchright 是实现级库名。
→ 改写：浏览器内核缺失或版本不匹配（安装命令见恢复动作）。

CACHE_DATABASE_INVALID.message（原文）
本地缓存数据库损坏或不是 SQLite 文件
→ 问题：SQLite 是实现级词，文件路径对 Agent 无意义。
→ 改写：本地缓存已损坏，需要重建；路径细节放 hints.operator_actions。

（合规反例）
遇到风控时提示「换通道重试」并给出绕过手段
→ 问题：既甩实现级词，又引导绕过平台风控。
→ 改写：停止自动化访问，回到平台官网手动处理；由用户显式恢复。
```

<!-- copy-guidelines:section related -->
## 5) 延伸阅读

- [Agent 输出约定（注意力预算）](agent-quickstart.md)：约定信封里放多少内容；本文接着约定这些内容怎么写。
- [错误码登记表](../src/boss_agent_cli/schema/error_codes.py)：`message` 与 `recovery_action` 的唯一真源，改文案时同步改这里。
- [平台风险边界](platform-risk.md)：风控相关文案必须遵守停止与显式恢复语义，不得引导绕过平台控制。
