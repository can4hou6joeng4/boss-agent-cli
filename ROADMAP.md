# Roadmap

本文档记录 boss-agent-cli 的中长期方向与已完成里程碑，不按版本追加发布记录。逐版本变更见 [CHANGELOG.md](CHANGELOG.md)，可下载产物与自动生成的发布说明见 [GitHub Releases](https://github.com/can4hou6joeng4/boss-agent-cli/releases)。欢迎对任何方向提 Issue 或 PR。

## 📦 发布与变更

- 版本号遵循 SemVer：修复按批次发 patch，功能批次发 minor，破坏性变更发 major。
- `CHANGELOG.md` 的 `[Unreleased]` 累积待发布变更，发版时归档到对应版本段。
- 推送 `v*` tag 后，`release.yml` 运行测试、构建、校验并发布到 PyPI 与 GitHub Releases。
- 本文件不再复制逐版本修复清单，避免与 CHANGELOG、Releases 产生第三份需要同步的记录。

## ✅ 已完成里程碑

- **平台抽象**：`Platform` / `RecruiterPlatform` 双注册表与全局 `--platform`，命令层不直接构造客户端。
- **类型与契约**：业务模块接入 mypy 严格模式，`py.typed` 随包发布；七键 JSON 信封与错误恢复字段由参数化测试守卫。
- **Agent 接入**：MCP server、OpenAI / Anthropic 工具格式导出、Python 嵌入 API 与可恢复 wizard 共用同一能力面。
- **本地优先与边界**：加密登录态、SQLite 本地状态、显式平台风控停止，以及 timeout / retry / 预算 / checkpoint / stop 对长流程的约束。
- **浏览器通道收敛**：v3.0.0 移除 Browser Bridge daemon 与 Chrome 扩展，保留 CDP → headless 默认降级链。

## 🔮 中期（v2.x–v3.x）

### 治理与合规

- [x] 默认低风险辅助模式（历史项，已被 2026-08 开放能力设计取代）：ADR 0001 曾把敏感命令默认阻断并交接回平台官网；当前 `assisted` / `research` 对已实现能力权限一致，真正的边界是平台风控硬边界与有界长流程
- [x] 显式 `operating_mode` 双模式契约（历史项，v1.16.0 / ADR 0002，已被 2026-08 开放能力设计取代）：两个模式名仅作配置兼容保留，权限一致，不再产生模式级 `COMPLIANCE_BLOCKED` 或 schema / MCP 模式过滤
- [x] 受限 Research Mode 采集：固定请求 / 详情 / 墙钟 / 重试预算 + SQLite checkpoint + 停止开关（v1.17.0）

### 架构演进

- [x] mypy 严格模式全量接入 —— 66/66 业务模块要求 `disallow_untyped_defs + disallow_any_generics + warn_return_any`（v1.9.1）
- [x] 类型签名导出到 `stubs/`，`py.typed` + canonical `__all__` + 契约测试（v1.8.6）
- [x] 适配 mcp 2.x 的 `add_request_handler` API，依赖保持 `mcp>=2.1.0,<3.0.0`；handler 注册守卫从运行时注册表核对 `tools/list`
- [x] 移除 Browser Bridge daemon、Chrome 扩展及可选依赖（v3.0.0）；保留 CDP / headless 浏览器通道

### 生态扩展

- [ ] Web UI（React + Tailwind），适合非 Agent 用户（未排期）
- [ ] 多平台支持：Platform 抽象已落地（Week 1a–1c）；拉勾 / 猎聘 API 调研已完成（Issue #90 已闭环 · [docs/research/platforms/](docs/research/platforms/)），经评估不建议接入；智联适配器已在 v3.0.0 移除，BOSS 直聘为当前唯一注册平台
  - [x] Week 1a：Platform ABC 骨架 + BossPlatform adapter（#129，零行为变化）
  - [x] Week 1b：`--platform` 全局 CLI 选项 + `get_platform_instance` helper + schema 暴露 current_platform
  - [x] Week 1c：命令层全量迁移到 Platform 接口（20 个命令）

### 社区建设

- [ ] 更完整的中文 + 英文视频 demo / 发布素材（已有 `demo/demo-zh.gif` / `demo/demo-en.gif` + 对应 tape 脚本）
- [x] [awesome-mcp-servers](https://github.com/punkpeye/awesome-mcp-servers) 收录（PR #4992，2026-04-26 合并）
- [x] [awesome-agents](https://github.com/kyrolabs/awesome-agents) PR #423 已闭环 —— 由 bot 无 review 直接关闭，结论为暂不重投（详见 `docs/marketing/awesome-submissions.md`）
- [ ] 视时机决定是否进入 [awesome-claude-code](https://github.com/hesreallyhim/awesome-claude-code)（该仓库只接受 Web UI issue 表单，禁止 gh CLI）
- [x] 贡献者指南英文版（`CONTRIBUTING.en.md`，v1.8.3）

## 💡 长期愿景

**让 AI Agent 真正成为求职助理**，而不是工具调用生成器：

- Agent 自主完成「搜索 → 筛选 → 打招呼 → 跟进 → 面试准备」全链路
- 用户只需描述期望（例如「我想找 30K 以上的远程 Python 岗位」），Agent 自动执行
- 数据完全本地化，隐私与合规优先

## 🤝 如何参与

1. 在 Issue 标 `good first issue` / `help wanted` 的任务里认领
2. 对某个方向有兴趣 → 发 Issue 讨论设计
3. 发现 bug / 文档错误 → 直接发 PR
4. 不写代码也能贡献：测试报告、使用场景、翻译

参见 [CONTRIBUTING.md](CONTRIBUTING.md)。

---

> 路线图只随方向变化更新；逐版本记录以 [CHANGELOG.md](CHANGELOG.md) 与 [GitHub Releases](https://github.com/can4hou6joeng4/boss-agent-cli/releases) 为准。
