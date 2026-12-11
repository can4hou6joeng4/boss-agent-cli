# Capability Matrix

用于统一 CLI / Skill / MCP 的能力对照，方便 Agent 在不同接入面保持同一语义。

兼容配置 `assisted` 与 `research` 均可调用全部已实现能力，不再产生模式级 `COMPLIANCE_BLOCKED`。平台尚未实现的分支返回 `NOT_SUPPORTED`；长流程继续要求有限、脱敏、可 checkpoint、可停止，并以 `boss schema` 的 availability 与风险元数据为准。

## 认证与环境

| 能力 | CLI 命令 | 需要登录 | 通道 |
|---|---|---|---|
| 共享 workflow | `boss` / `boss wizard` | 视 goal | TTY / JSON / MCP + SQLite checkpoint |
| 协议发现 | `boss schema` | 否 | 本地 |
| 登录 | `boss login` | 否 | 用户主动登录 |
| 导入常用 Chrome 登录态 | `boss login --existing-chrome` | 否 | 显式指定本机 Chrome 地址并在交互终端确认，按提示操作已登录的 BOSS 标签页 |
| 退出登录 | `boss logout` | 否 | 本地 |
| 登录态检查 | `boss status` | 是 | httpx |
| 环境诊断 | `boss doctor` | 否 | 混合 |
| 配置管理 | `boss config` | 否 | 本地 |
| 缓存清理 | `boss clean` | 否 | 本地 |
| 可恢复采集 | `boss crawl run/start/resume`，以及 `configure/status/results/stop` | 是 | 独立 DrissionPage profile；固定预算、checkpoint、stop |

## 职位发现

| 能力 | CLI 命令 | 需要登录 | 通道 |
|---|---|---|---|
| 职位搜索 | `boss search` | 是 | 浏览器；支持 `--url` 复用网页筛选和逗号多选 |
| 个性化推荐 | `boss recommend` | 是 | 平台适配器 |
| 职位详情 | `boss detail` | 是 | httpx 优先，降级浏览器 |
| 按编号查看 | `boss show` | 否 | 本地缓存 |
| 城市列表 | `boss cities` | 否 | 本地 |
| 浏览历史 | `boss history` | 是 | httpx |

## 求职动作

| 能力 | CLI 命令 | 需要登录 | 通道 |
|---|---|---|---|
| 打招呼 | `boss greet` | 是 | 浏览器 / 平台适配器 |
| 批量打招呼 | `boss batch-greet` | 是 | 有界搜索 + 平台适配器 |
| 投递沟通 | `boss apply` | 是 | 浏览器 / 平台适配器 |
| 导出结果 | `boss export` | 是 | 浏览器；支持 `--url` 复用网页筛选 |

## 沟通管理

| 能力 | CLI 命令 | 需要登录 | 通道 |
|---|---|---|---|
| 沟通列表 | `boss chat [--raw]` | 是 | `auto` 使用本地凭据的 httpx；显式 `existing-browser` 通过 CDP 复用已有页面；`--raw` 附加原始联系人对象，保留原始键名与编码 |
| 聊天消息 | `boss chatmsg [--raw]` | 是 | 优先接受 `boss chat` 输出的稳定 `uid`；`auto` 使用本地凭据的 httpx，显式 `existing-browser` 通过 CDP 复用已有页面；`--raw` 保留结构化 body/链接/职位卡片字段 |
| 聊天摘要 | `boss chat-summary` | 是 | 优先接受稳定 `uid`；平台适配器 + 本地处理 |
| 联系人标签 | `boss mark` | 是 | 平台适配器 |
| 交换联系方式 | `boss exchange` | 是 | 平台适配器 |
| 面试邀请 | `boss interviews` | 是 | httpx |

## 流程管理

| 能力 | CLI 命令 | 需要登录 | 通道 |
|---|---|---|---|
| 候选进度 | `boss pipeline` | 是 | 平台读取 + 本地聚合 |
| 跟进筛选 | `boss follow-up` | 是 | 平台读取 + 本地聚合 |
| 日报汇总 | `boss digest` | 是 | 平台读取 + 本地聚合 |
| 增量监控 | `boss watch run` | 是 | 平台读取 + 本地状态；add/list/remove 为本地 |
| 搜索预设 | `boss preset` | 否 | 本地 |
| 候选池 | `boss shortlist` | 否 | 本地 |
| 求职者职位收藏（list 预览有效状态，sync 仅将有效职位写入本地职位池） | `boss favorites list/sync` | 是 | 平台只读；sync 写本地 shortlist，不修改平台收藏 |

## 用户信息

| 能力 | CLI 命令 | 需要登录 | 通道 |
|---|---|---|---|
| 我的信息 | `boss me` | 是 | httpx |

## 简历管理

| 能力 | CLI 命令 | 需要登录 | 通道 |
|---|---|---|---|
| 本地简历管理 | `boss resume` | 视情况 | 本地（init 支持在线拉取） |

## 智能能力

| 能力 | CLI 命令 | 需要登录 | 通道 |
|---|---|---|---|
| AI 配置 | `boss ai config` | 否 | 本地 |
| JD 匹配分析 | `boss ai analyze-jd` | 否 | AI 服务 |
| 简历润色 | `boss ai polish` | 否 | AI 服务 |
| 简历定向优化 | `boss ai optimize` | 否 | AI 服务 |
| 简历改进建议 | `boss ai suggest` | 否 | AI 服务 |
| 聊天回复草稿 | `boss ai reply` | 否 | AI 服务 |
| 模拟面试题 | `boss ai interview-prep` | 否 | AI 服务 |
| 沟通教练 | `boss ai chat-coach` | 否 | AI 服务 |

## 数据洞察

| 能力 | CLI 命令 | 需要登录 | 通道 |
|---|---|---|---|
| 投递转化漏斗 | `boss stats` | 否 | 本地 |

## 招聘者工作流

原生「收藏牛人」仅支持加入收藏；取消收藏和独立列表查询尚未支持。求职者职位收藏 `favorites`、本地职位池 `shortlist` 和联系人「收藏」标签均不是该能力的替代。

| 能力 | CLI 命令 | 需要登录 | 通道 |
|---|---|---|---|
| 自动化历史 | `boss --role recruiter agent history` | 否 | 本地 `automation/action-log.jsonl`；按追加顺序倒序有限读取，支持状态筛选，分页报告额外匹配与跳过的超限行 |
| 招聘者身份 | `boss hr whoami` | 是 | httpx；`identity` 为 1 才就绪，不切换身份 |
| 投递申请列表 | `boss hr applications` | 是 | 招聘者平台适配器 |
| 候选人搜索 | `boss hr candidates` | 是 | 招聘者平台适配器 |
| 沟通列表 | `boss hr chat` | 是 | 招聘者平台适配器 |
| 聊天消息历史 | `boss hr chatmsg <friend_id>` | 是 | 招聘者平台适配器 |
| 最近消息摘要 | `boss hr last-messages [--friend-id <id>]` | 是 | 招聘者平台适配器 |
| 在线简历查看 | `boss hr resume <geek_id> --job-id <id> --security-id <id>` | 是 | 招聘者平台适配器 |
| 联系方式交换 | `boss hr resume --exchange --friend-id <friend_id> [--type wechat]` | 是 | 招聘者平台适配器 |
| 消息回复 | `boss hr reply <friend_id> <message>` | 是 | 招聘者平台适配器 |
| 附件简历请求 | `boss hr request-resume <friend_id>` | 是 | 招聘者平台适配器 |
| 同意附件简历 | `boss hr accept-resume <friend_id> --message-id <mid> --yes` | 是 | 单次 HTTP；需明确授权，业务状态为零才确认同意；离线回归覆盖 |
| 下载已收附件 | `boss hr download-resume <friend_id> --message-id <mid> --output <path>` | 是 | 权限检查、固定官方域名、限大小、不覆盖；离线回归覆盖 |
| 职位列表与上下线 | `boss hr jobs list [--page N]` | 是 | httpx；职位管理 `data/list` |
| 推荐牛人 | `boss hr recommendations --job-id <id>` | 是 | httpx |
| 首次招呼 | `boss hr greet ... --yes` | 是 | 单次 httpx POST；不修改已读状态 |
| 收藏推荐牛人 | `boss hr collect --geek-id <id> --security-id <id> --yes` | 是 | 单次 httpx POST；只加入收藏，不含取消和列表 |
| 工作地点卡片 | `boss hr location <friend_id> --yes` | 是 | 单次 httpx POST；会话级 securityId 来自 friend_detail；需明确批准且不重复发送 |

说明：
- **通道**：httpx 为直接 API 请求。命中风控时停止；browser/hook adapter 禁止无界重试，并要求 checkpoint 与脱敏。AI 服务为第三方大模型 API，不应输入未获授权的聊天记录、简历或联系方式。
- **现有浏览器会话**：需显式选择 `--browser-source existing-browser`，只通过 CDP 复用已打开的目标页，不读取本地凭据、不新建 context/页面、不导航或启动浏览器。候选耗尽返回 `BROWSER_SESSION_NOT_FOUND` + `boss doctor`；`auto` 下本地无凭据仍返回 `AUTH_REQUIRED` + `boss login`。通道可连接不等于已验证页面登录，平台未登录响应仍按平台错误解析；浏览器路径不继承 httpx 的 stoken 刷新和限流重试。`stored-cookie` 仍只连接显式 CDP 端点，失败时不自动探测或降级。
- 若以 CLI 直连为主，优先通过 `boss schema` 进行能力发现与参数校验；当前 schema 会同时暴露 `supported_platforms` 与 `supported_recruiter_platforms`。
- 当前平台状态：`boss platforms` 返回本地平台注册与能力状态，也可通过 `boss platforms --platform zhipin` 查看单个平台；`zhipin` 是当前唯一注册平台，已覆盖求职者与招聘者（`zhipin-recruiter`）实现。
- `crawl` 使用独立 Chrome profile、跨进程速率预算、SQLite 断点和 `crawl stop` kill switch。细粒度 MCP crawl tools 提供已有 run 的 `crawl_status/results/shortlist` 本地操作，`boss_wizard` 可启动、恢复和停止共享 workflow。默认 Hook 为 `none`；本地 Hook 目录必须提供 `SHA256SUMS`。风险码、安全页或预算耗尽会停止并返回恢复命令。
- 以 `boss schema` 为准：当前暴露 39 个顶层命令；其中 `hr` 下还有 16 个一级招聘者子命令，`ai` / `resume` 为命令组入口。
