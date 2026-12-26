# Agent Host Examples

面向不同 Agent 宿主的最小接入索引，目标是把 `boss-agent-cli` 变成“复制就能接”的工具，而不是需要二次猜测的协议。

当前示例覆盖的 CLI 基线：
- 通过 `boss schema` 做能力发现
- 通过 `boss status` 确认登录态
- 通过 `boss_wizard` 或 `boss wizard --input-json` 推进与真人向导共享的 workflow
- 通过 `boss search` / `boss detail` / `boss apply` 与 `boss hr ...` 使用细粒度能力
- 通过 JSON 信封读取 `ok`、`data`、`error.code`、`error.recovery_action`

## 示例列表

| 宿主 | 适合场景 | 示例 |
|---|---|---|
| Codex | 在终端内直接做 Bash 编排和 JSON 解析 | [Codex](integrations/codex.md) |
| Claude Code | 通过 skill / 规则文件接入求职动作 | [Claude Code](integrations/claude-code.md) |
| Cursor | Composer Agent + MCP 或 `.cursor/rules` | [Cursor](integrations/cursor.md) |
| Windsurf | Cascade Agent + MCP 或 `.windsurfrules` | [Windsurf](integrations/windsurf.md) |
| Shell Agent | 任意支持 shell tool 的 Agent 框架或自建编排器 | [Shell Agent](integrations/shell-agent.md) |
| Python SDK 直调 | 自建 Agent / LangGraph / 业务代码直接驱动 OpenAI 或 Claude SDK | [Python SDK](integrations/python-sdk.md) |
| Docker 容器 | 不想在本机配 Python 工具链（如 Apple Silicon 环境折腾）；登录仍在宿主机完成 | [Docker](integrations/docker.md) |

## 选型建议

- 如果 Agent 原生支持终端和多步工具调用，优先看 `Codex`
- 如果你已经在用 skill 分发和规则驱动，优先看 `Claude Code`
- 在 Cursor / Windsurf IDE 里工作，优先把 MCP 服务挂上（见各自文档的「方式一」）
- 如果你有自己的 Agent 宿主或调度器，优先看 `Shell Agent`
- 如果要在 Python 代码里直接驱动大模型做工具调用，优先看 `Python SDK 直调`

## 共同接入原则

1. 首次接入先跑 `boss schema`，不要硬编码命令表。
2. 所有成功/失败都以 stdout JSON 信封为准，不要解析 stderr。
3. 把 `boss doctor`、`boss login`、`boss status` 当成统一恢复入口。
4. 用户提到福利要求时，优先把条件落到 `--welfare`。
5. 长流程始终保存显式 `run_id`，用 status/resume/stop 管理，不扫描“最新任务”。

## 宿主独立核对网页

需要单独查看网页时，已安装 `ego-browser` 的宿主默认优先用 ego lite。先读 `ego-browser skill`，再按 [Codex 只读示例](integrations/codex.md#independent-browser-checks) 核对公开仓库。CLI 的 `--browser-source auto` 仍按 CDP → headless 选择浏览器通道。ego lite 登录不会自动同步 CLI 凭据。适用场景与硬边界见 [ego-browser 使用边界](maintainer/ego-browser-usage.md)。

- 一个目标只用一个 TaskSpace。需要人工登录或验证时，调用 `task.handOff()` 后停止。用户主动接管时立即停止。仅在用户明确交还控制权后回到原空间。
- 遇到风控或安全页，停止并保留断点，禁止切换浏览器重试或自行清锁。限制解除后由用户显式恢复。`RATE_LIMITED` 不是风控码：只读请求按可重放声明等待冷却后显式恢复，写操作先核对结果；结果不明时按 `ACTION_UNCONFIRMED` 处理并禁止重放。
- 仅在成功后另起一轮调用 `task.finish({ keep: [] })`，保留用户的页面。不要把页面内容或凭据写入日志。

## 相关文档

- [推荐 AI 模型与入口](integrations/ai-models.md) — Claude 4.7 / GPT-5 / DeepSeek-V3 / Qwen3 等最新模型配置示例
