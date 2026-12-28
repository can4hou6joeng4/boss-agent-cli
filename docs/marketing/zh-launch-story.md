# 博客草稿：给 Agent 一个有边界的求职工具箱

> 核验日期：2026-12-19。当前能力以 README 和 `boss schema` 为准。

> 面向 V2EX / 掘金 / 思否的中文技术博客草稿，可按渠道再裁剪。

---

## 标题候选

- **A**：给 Claude / Cursor 接一个有边界的求职 CLI
- **B**：boss-agent-cli：39 个顶层命令 + 92 个 MCP 工具
- **C**：Agent First 的求职 CLI：搜索、筛选、整理候选岗位

推荐 A，能直接说明这是 Agent 接入工具，不暗示自动投递或自动沟通。

---

## 正文

### 1. 缘起：Agent 不适合直接操作招聘网页

用 Claude/Cursor 这些 Agent 处理重复工作很自然，但招聘平台不是普通网页表单：

- HTML scraper 容易随页面结构漂移失效
- Playwright 录制适合演示，不适合长期维护
- 命中平台风控时，继续换自动化通道重试是不该做的事

所以我把适合 Agent 的部分收敛成 CLI：**机器模式向 stdout 输出七键 JSON 信封（`stats/export --format html`、`digest --format md` 为文档直出例外，显式 `--json` 回到信封），Agent 解析结构化结果；写操作按命令要求确认，结果未知时禁止自动重放**。

### 2. 项目速览

```bash
uv tool install boss-agent-cli
boss doctor                     # 缺浏览器内核时给出可直接执行的安装命令
boss login
boss search "golang" --city 上海 --welfare "双休,五险一金"
boss detail <security_id> --job-id <job_id>
boss shortlist add <security_id> <job_id>
```

典型输出：

```json
{
  "ok": true,
  "schema_version": "2.0",
  "command": "search",
  "data": { "items": [], "total": 0 },
  "pagination": { "page": 1, "page_size": 15 },
  "error": null,
  "hints": { "next_actions": ["boss detail <security_id>"] }
}
```

当前能力面以 `boss schema` 为准：39 个顶层命令，`hr` 下 16 个一级招聘者子命令，MCP 暴露 92 个工具。

### 3. 三个设计决策

#### 3.1 真正的边界是平台风控与有界流程

`assisted` 与 `research` 对所有已实现能力权限一致，历史 `COMPLIANCE_BLOCKED` 仅作协议兼容保留。真正会中止流程的是账号 / 环境风控、安全页、共享请求预算，以及 timeout / retry / checkpoint / stop 约束。不绕过平台风控，不做无界重试；写操作要求显式确认，并保留“结果未知、禁止盲目重放”语义。

#### 3.2 福利筛选尽量用本地和低请求量补充

`--welfare "双休,五险一金"` 会先看职位卡片已有福利字段，必要时再读取详情补充判断，最终按 AND 逻辑过滤。这个功能的价值在于减少人工翻看，而不是扩大请求量或绕过平台限制。

#### 3.3 MCP 是主要 Agent 接入口

MCP 配置示例：

```json
{
  "mcpServers": {
    "boss-agent": {
      "command": "uvx",
      "args": ["--from", "boss-agent-cli[mcp]", "boss-mcp"]
    }
  }
}
```

接入后可以让 Agent 执行搜索岗位、查看详情、加入本地候选池、生成面试准备材料等链路。投递、打招呼、联系方式交换和招聘者候选人处理同样有 CLI / MCP 入口，但必须由用户显式确认；结果未知时不会自动重放。

### 4. 工程侧边界

- JSON 信封和 `boss schema` 是 Agent 契约源
- zhipin（BOSS 直聘）为唯一注册平台，已覆盖求职者链路
- CI 覆盖 Python 3.11 / 3.12 / 3.13 / 3.14、ruff、mypy 和文档一致性；CodeQL / 安全扫描状态在发布后按 GitHub 设置另行核对
- 不引入遥测、埋点或云同步；采用度量只看 PyPI 下载量和 GitHub Insights

### 5. 链接

- GitHub: https://github.com/can4hou6joeng4/boss-agent-cli
- PyPI: https://pypi.org/project/boss-agent-cli/
- Roadmap: https://github.com/can4hou6joeng4/boss-agent-cli/blob/master/ROADMAP.md

如果你也在找 Agent 开发的真实场景，欢迎 Star/Fork/提 Issue。MIT 开源；登录态、缓存、简历与配置默认留在本机，只有显式 AI API 调用或模型下载才会外发相关内容。

---

## 投稿渠道 Checklist

- [ ] V2EX `/go/programmer`
- [ ] 掘金（标签：Python, AI, CLI）
- [ ] 思否（标签：Python, 命令行）
- [ ] 少数派（技术类）
- [ ] LinuxDo
