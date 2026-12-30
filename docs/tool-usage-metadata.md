# 工具选择指引（usage 元数据）

简体中文 | [English](tool-usage-metadata.en.md)

本文说明 MCP 工具目录里的可选 `usage` 元数据：它在 name / description 之外，给宿主 Agent 提供「当前任务是否适用该工具」的判断依据。机制借鉴 open-vetta 的 `docs/agent/tool-routing-evaluation.md`（工具路由成对评估）。

## 为什么需要

`boss schema` 与 MCP `tools/list` 给出的是工具的**能力**（叫什么、收什么参数）；但宿主 Agent 选错工具，往往不是因为不了解能力，而是因为不知道**边界**——「这个只读查询要不要顺手发起写操作」「这个建议工具会不会改动我的简历」「风控停止后能不能换通道重试」。`usage` 元数据把这类选择边界随工具一起发布。

## 字段语义

`usage` 是一个可选字典，四个键全部可选、按固定顺序渲染（真源在 `src/boss_agent_cli/schema/usage_metadata.py`）：

| 键 | 标签 | 语义 |
|---|---|---|
| `target` | 适用范围 | 这个工具在任务里扮演什么角色（尤其要注明是否写操作） |
| `use_when` | 何时使用 | 什么条件下应该选择它 |
| `avoid_when` | 何时避免 | 什么条件下不应使用、应该改走别的路径 |
| `alternatives` | 替代方案 | 相邻的易混工具及各自分工 |

## 序列化契约

- **纯新增，不破坏既有结构**：`usage` 未登记的工具（当前 92 个工具里除 14 个外全部）导出的描述、参数 schema、工具计数、七键信封与 `schema_version` 全部不变。
- **追加位置**：登记了 `usage` 的工具，其描述末尾追加一行 `工具选择指引：【适用范围】…；【何时使用】…；【何时避免】…；【替代方案】…。`，位于可用性说明（`[可用性: ...]`）之后。
- **四种工具列表同源**：三种工具格式导出（`openai-tools` / `anthropic-tools` / `mcp-tools`）与运行时 MCP `tools/list` 共用同一目录；已登记工具在这四种工具列表表面呈现一致的指引文本，守卫测试逐格式核对该段完整且只出现一次。OpenAI / Anthropic 导出可能在其后追加参数约束说明。
- **native schema 不承载本批指引**：native schema 继续描述 CLI 命令目录，只内嵌 crawl 工具；本批已登记工具的指引不会出现在 native schema 中。三种工具格式导出与运行时 `tools/list` 只把选择指引追加在已登记工具的描述末尾，不增加顶层 `usage` 字段。

## 覆盖范围

只给「易混对」的高价值工具登记，不追求全覆盖。当前登记 14 个：

| 工具 | 易混对 |
|---|---|
| `boss_search` | 只读查询 vs 打招呼 / 投递写操作 |
| `boss_greet` | 写操作须先获批准 vs 先看详情 |
| `boss_apply` | 投递写操作 vs 只读查看；本地记录/预约防重，结果未知时先核对 |
| `boss_batch_greet` | 批量写 vs 预览（`dry_run`）与单个打招呼 |
| `boss_hr_collect` | 需批准的收藏写 vs 只读推荐列表 |
| `boss_hr_greet` | 需批准的首次招呼写 vs 只读推荐卡片 |
| `boss_wizard` | run / resume / stop 写状态 vs status 只读；风控停止后不自行 resume |
| `boss_ai_suggest` | record-only 建议 vs 真正改写简历 |
| `boss_hr_location` | 需批准的工作地点卡片写 vs 只读聊天核对；结果未知不重发 |
| `boss_clean` | 定向预约清理 vs `all=true` 删除防重记录的高风险 |
| `boss_agent_run` | 默认 dry_run 演练 vs 显式 live；`resume` 仅限人工确认恢复 |
| `boss_resume_delete` | 不可恢复的本地简历删除 vs 只读查看/列出 |
| `boss_hr_accept_resume` | 需批准的附件简历同意写 vs 只读消息核对与已收到附件下载 |
| `boss_hr_request_resume` | 平台写请求 vs 只读查看聊天，或查看已有在线简历（可能消耗查看额度）；结果未知不自动重试 |

新增登记时，`alternatives` 里引用的工具名必须真实存在（`tests/test_tool_usage_metadata.py` 会核对），且指引内容要与 `docs/capability-matrix.md` 和命令行为一致，不臆测。

## 与成对评估样例的关系

`usage` 是**发布给宿主的指引**；`evals/scenarios.json` 的场景 9–12 是**相邻工具选择边界的回归证据**：场景 9–10 覆盖只读统计/采集状态与写入/恢复的分离，11 覆盖收藏工具的只读推荐列表 vs 需批准的 `boss_hr_collect` 写操作（未批准的确认门见场景 8），12 直接对应 `boss_ai_suggest` 的不写盘边界。二者彼此独立——指引是建议，评估断言的是信封证据。

## 诚实声明

`usage` 元数据不是运行时关键词规则，CLI 不会据此拦截或改写任何调用；其中“操作者已授权”是宿主侧的选择指引，不是工具执行时验证的审批门禁。成对评估样例也不能证明真实 Agent 会遵循指引。宿主 Agent 的实际选择质量取决于其自身实现与运行配置，误调用结论须附运行配置与失败轨迹单独评估。
