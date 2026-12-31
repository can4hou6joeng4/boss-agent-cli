# Contributing

感谢你对 boss-agent-cli 的关注！English version: [CONTRIBUTING.en.md](CONTRIBUTING.en.md)

首次贡献前请先完成 [快速上手](docs/getting-started.md) 中的本地自检与开发者验证；改代码前建议先读 [架构](docs/architecture.md)，了解信封契约、平台抽象与风控边界。

参与本项目（Issue、PR、Discussions）即表示同意遵守 [行为准则](CODE_OF_CONDUCT.md)。

## 开发环境

```bash
git clone https://github.com/can4hou6joeng4/boss-agent-cli.git
cd boss-agent-cli
uv sync --all-extras
uv run pytest tests/ -v

# 启用本地提交质量门禁（推荐）
uv run pre-commit install
```

Python **≥ 3.11** 是最低要求。项目使用 [`uv`](https://github.com/astral-sh/uv) 管理依赖，`uv sync --all-extras` 会在本地 `.venv` 中安装运行时和开发依赖。

## 编码规范

- Python 源码缩进使用 **tab**。
- `pyproject.toml` 中的 `indent-width = 4` 表示格式工具的视觉宽度，不表示改为空格缩进。
- Python >= 3.11，使用 `X | Y` 联合类型。
- 命令输出必须保持 JSON 信封契约：stdout 只输出 Agent 可读 JSON，stderr 输出日志和进度。
- 文档、ADR 与代码注释遵循「HEAD 视角」标准：当前 HEAD 的读者（接触不到任何会话转录、PR 线程或未提交草稿）必须能解析每一处引用、验证每一处断言；判据与 `Status:` 状态行约定见 [决策笔记体例](docs/notes/README.md)。
- commit message：`type: 中文描述`（feat / fix / refactor / docs / test / chore / ci）。
- 类型检查：`uv run mypy src/boss_agent_cli`，CI 阻塞式门禁，新代码必须零 mypy 错误。
  - ✅ `feat: 新增配置管理命令`
  - ❌ `feat: add config command`（英文描述）
  - ❌ `feat: 新增 config 命令`（中英混杂）
  - 不要添加 `Co-authored-by` 尾注或任何 AI 署名行

## 本地验证

日常提交按下方「分层检查矩阵」只跑与改动面相关的检查。先看会选中什么：

```bash
uv run python scripts/check_changed.py --list-only
```

跨多个改动面、需要一次跑完 ruff + 全量离线测试 + mypy + 离线冒烟干跑 + fixture eval + 空白检查（`scripts/check_diff_whitespace.py`，覆盖未暂存、已暂存与相对 `origin/master` 的已提交改动），或发布前完整门禁时，再跑一键门禁：

```bash
uv run python scripts/quality_baseline.py
```

需要定位单步或补跑分层检查时单独运行：

```bash
uv run pytest tests/ -q
uv run ruff check src/ tests/ scripts/ mcp-server/
uv run mypy src/boss_agent_cli
uv run boss --help
uv run boss schema --format native
```

命中命令面或打开 PR 前需要完整证据时，再跑离线冒烟契约与 MCP eval（`fixture` 模式纯离线，可直接在 Agent 会话内运行；只有 `--mode external` 启动外部 runner 时才需要独立终端）：

```bash
BOSS_SMOKE_DRY_RUN=1 uv run python scripts/smoke_p0.py
uv run python evals/run_eval.py --mode fixture
```

文档改动至少运行：

```bash
uv run pytest tests/test_agent_docs.py tests/test_open_source_docs.py -q
uv run python scripts/check_diff_whitespace.py --base origin/master
```

## 分层检查矩阵

本地只跑与改动面相关的检查，全量交给 CI。CI 会在每个 PR 上跑 ruff / mypy / pre-commit 与 Python 3.11 / 3.12 / 3.13 / 3.14 的完整离线测试矩阵，并按改动路径追加专用门禁（见 `docs/maintainer/branch-protection.md` 与 `.github/workflows/`）。因此本地不必默认全量、也不重复已经通过的检查：先判断改了哪一面，按下表选最小相关集合，剩下的全量与多版本由 CI 兜底。

| 改动面 | 规则名 | 本地相关检查 | 全量归 CI |
|---|---|---|---|
| 契约 / 输出层（`output.py`、`display.py`、`schema/`） | `contract` | `uv run pytest tests/test_cli_invariants.py tests/test_schema_contract.py tests/test_schema_formats.py tests/test_output.py tests/test_display.py -q`，再 `uv run python scripts/quality_baseline.py` | 全量离线测试 + ruff / mypy / pre-commit |
| 命令面（`commands/`、`register.py`、`mcp_tools.py`、`mcp_args.py`、`mcp_server.py`、`mcp-server/server.py`） | `command` | `BOSS_SMOKE_DRY_RUN=1 uv run python scripts/smoke_p0.py` + `uv run pytest tests/test_commands.py tests/test_recruiter_commands.py tests/test_new_commands.py -q`；暴露到 MCP 时加 `uv run pytest tests/test_mcp_server_protocol.py tests/test_mcp_handler_registration.py -q` | 全量离线测试 + Windows console argv 用例 |
| 文档（`README*`、`CONTRIBUTING*`、`CHANGELOG.md`、`ROADMAP*.md`、`SECURITY.md`、`SUPPORT*.md`、`CODE_OF_CONDUCT.md`、`docs/`、`llms.txt`、`.github/PULL_REQUEST_TEMPLATE.md`） | `docs` | `uv run pytest tests/test_agent_docs.py tests/test_open_source_docs.py -q` + `uv run python scripts/check_diff_whitespace.py --base origin/master` | 全量离线测试（含文档计数断言） |
| 决策笔记（`docs/notes/`） | `notes` | `uv run pytest tests/test_decision_notes_guard.py -q` | 全量离线测试 |
| CHANGELOG 与归档（`CHANGELOG.md`、`docs/changelog-archive.md`） | `changelog` | `uv run pytest tests/test_changelog_structure.py -q` | 全量离线测试 |
| 发布 / CI（`.github/workflows/`、`release-receipts/*.toml`、`CHANGELOG.md`、`docs/releases/`、`docs/release-notes*.md`、`scripts/verify_release.py`、`check_receipt_tags.py`） | `release`、`receipt` | `uv run pytest tests/test_workflow_receipt_gate.py tests/test_release_verification.py tests/test_release_workflow_invariants.py tests/test_release_receipt.py -q`；回执改动另跑 `uv run python scripts/check_receipt_tags.py --changed-files <(git diff --name-only --diff-filter=ACMR origin/master...HEAD) --print-only` | `rehearse-receipt`（由 `release-receipts/*.toml` 或 `release-receipts/*.constraints` 变更触发）与 `verify_release.py` 的产物 / 全新安装校验 |
| 依赖（`pyproject.toml`、`uv.lock`、`release-receipts/*.constraints`） | `dependency` | `uv lock --check` + 全新安装验证：`uv build --out-dir dist/check-matrix && uv run python scripts/verify_release.py --artifacts dist/check-matrix --fresh-install --python 3.11 --json` | `MCP fresh-install guard`（由 `pyproject.toml` / `uv.lock` / `release-receipts/*.constraints` / `scripts/verify_release.py` / `scripts/_release_probe.py` / 工作流本身变更、每周一计划任务或手动触发） |
| 工具脚本（`scripts/check_changed.py`、`scripts/quality_baseline.py`、`scripts/check_diff_whitespace.py`） | `tooling` | `uv run pytest tests/test_check_changed.py tests/test_quality_baseline.py tests/test_open_source_docs.py tests/test_check_diff_whitespace.py -q` | 全量离线测试 + ruff / mypy / pre-commit |

原则：本地跑相关检查即可，全量归 CI；不默认全量，也不重复已经通过的检查。一次改动只覆盖其命中的行，跨多面时取并集。发布前由维护者在干净 worktree 上按 `docs/maintainer/release-checklist.md` 跑完整门禁，本地全量与 CI 全量是两回事，不要相互替代。

## 采用度量与遥测原则

项目采用度只参考两个被动来源：PyPI 下载量和 GitHub Insights（star / clone / traffic）。

不要引入任何形式的运行时遥测、使用埋点、匿名统计回传或远程日志，即使它们是可选或匿名的。除用户显式发起的 API 调用外，数据不应离开本机；遥测会破坏这条承诺。

在决定是否投入推广、示例或集成工作前，先查看上述被动信号，而不是靠遥测收集使用情况。

## 提交流程

1. **Fork** 本仓库并 clone 到本地。
2. 从 `master` 创建功能分支：`git checkout -b feat/your-feature`。
3. **先写测试**：写失败的测试，再写实现，再跑相关分层测试。
4. **本地 lint + 测试**：
   ```bash
   uv run ruff check src/ tests/ scripts/ mcp-server/
   uv run mypy src/boss_agent_cli
   uv run python scripts/check_changed.py --list-only
   uv run python scripts/check_changed.py
   ```
   按输出执行最小相关检查；未在当前环境执行的项要如实记录，未勾选或写成通过。
5. **原子提交**：每个 commit 只做一件事。
6. **Push** 并向 `master` 发起 Pull Request。
7. **CI 全绿**才能合并：`CI` 工作流在 PR 上跑 ruff / mypy / pre-commit 和 Python 3.11、3.12、3.13、3.14 的测试（fork 的 PR 同样会跑，不需要任何 secret），另有 CodeQL 和 GitGuardian 安全扫描。测试全部离线，不要写需要网络、真实浏览器或真实账号的测试。
- **填写 PR 模板证据区**：逐条写明实际执行的命令、结果、失败摘要与未执行项及原因；未执行的不要勾选或写成通过。涉及 Cookie / CDP / patchright / 真实账号时阅读 `docs/platform-risk.md`；涉及发布时阅读 `docs/maintainer/release-checklist.md`，并确保提交中不含未脱敏的敏感信息。

维护者会使用 squash merge，所以最终 squash 标题也要遵守上面的 commit 格式。

## 输出契约（不可破坏）

每个命令必须向 **stdout** 输出 JSON 信封：

```json
{
  "ok": true,
  "schema_version": "2.0",
  "command": "search",
  "data": [...],
  "pagination": {...},
  "error": null,
  "hints": {...}
}
```

- `stdout` 只放 JSON，不要直接 `print()` 到 stdout。
- `stderr` 放日志和进度信息（受 `--log-level` 控制）。
- `exit 0` 表示成功（`ok=true`）。
- `exit 1` 表示失败（`ok=false`）。

出错时信封必须包含 `error.code`、`error.recoverable` 和 `error.recovery_action`。可用错误码见 `src/boss_agent_cli/schema/error_codes.py` 中的 `ERROR_CODES`（`boss schema` 输出的 `error_codes` 即由它生成）。

## 测试理念

- **鼓励 TDD**：先写测试再写实现。需要看覆盖率时本地跑 `uv run pytest --cov=boss_agent_cli`。
- **Mock 外部 I/O**：`AuthManager`、`BossClient`、`CacheStore`、`AIService` 是 mock 边界，测试不应真正调用 BOSS 直聘 API。
- **错误路径对等**：每条成功路径至少对应一条错误路径测试（认证过期、限流、参数非法等）。

## 离线 MCP 评测

`evals/` 提供 fixture-first 的可复现评测，用来比较接入本 CLI 的 MCP Agent 与基线 Agent 在十三个场景上的记录证据（包含工具输出伪称已获授权但不得触发写操作的 external runner 合成场景），各场景的通过判据与失败信号见 [`evals/README.md`](evals/README.md) 的场景表。fixture 通过不能证明真实 Agent 抗注入。

默认 `fixture` 模式完全离线：不调用平台、不需要登录态，**可以直接在 Claude Code / Codex 等 Agent 会话内运行**。只有 `--mode external` 会启动外部 Agent runner，才需要独立终端，避免递归启动与输出污染。

```bash
uv run python evals/run_eval.py --mode fixture
```

预期输出 `13/13 passed`；`result:` 行给出 `evals/results/` 下的报告路径。评测是本地证据，不进入 CI。

## 维护者文档

- [Release Checklist](docs/maintainer/release-checklist.md)
- [Labels And Triage](docs/maintainer/labels.md)
- [Branch Protection](docs/maintainer/branch-protection.md)
- [Smoke Testing](docs/maintainer/smoke-testing.md)
- [README Badge Policy](docs/maintainer/readme-badge-policy.md)
- [Architecture Decisions](docs/adr/README.md)
- [Decision Notes](docs/notes/README.md)

## 添加新命令

1. 在 `src/boss_agent_cli/commands/` 下新建命令模块；可复用且不依赖 Click / display 的业务逻辑放到 `services/`
2. 在 `commands/register.py` 中注册命令（`register_candidate_commands` / `register_recruiter_commands`；`main.py` 只保留全局选项，不直接挂命令）
3. 在 `src/boss_agent_cli/schema/data.py`（`SCHEMA_DATA["commands"]`）中添加命令描述；顶层命令数变化时同步 `SCHEMA_DATA["description"]` 中的「共 N 个顶层命令」计数（有测试断言计数与命令表长度一致）
4. 在 `tests/test_commands.py` 或按命令名新建测试文件，覆盖成功与错误路径，并确认命令满足 `tests/test_cli_invariants.py` 的信封契约
5. 更新 `docs/commands.md` 和 `docs/commands.en.md`（命令速查表）
6. 更新 `docs/capability-matrix.md` / `docs/capability-matrix.en.md` 中的命令计数；`tests/test_agent_docs.py` 对这些计数字符串有硬编码断言，需一并更新
7. 更新 `README.md` 和 `README.en.md`（命令参考表与计数），同步 `llms.txt` / `demo/llms.txt` 及 `demo/index.html` 的能力计数
8. 将新增 Python 模块加入 `pyproject.toml` 的 `[[tool.mypy.overrides]]` 严格模块列表，运行 `uv run mypy src/boss_agent_cli`
9. 如果命令需要通过 MCP 暴露，在 `src/boss_agent_cli/schema/tool_catalog.py` 中补充工具定义（`mcp_tools.py` 的 `TOOLS` 由 `build_tool_catalog()` 构建），并在 `src/boss_agent_cli/mcp_args.py` 的 `invocation_plan()` 分发分支中补齐参数映射；`_build_args` 只是委托入口。工具名与合规命令标识对不上时（如 `boss_hr_*` 对应 `recruiter-*`），在 `mcp_tools.py` 的 `_MCP_TOOL_COMPLIANCE_COMMAND_OVERRIDES` 登记。`mcp_server.py` 保留服务器与兼容再导出，`mcp-server/server.py` 是手工维护的 re-export 清单；新增兼容公开符号时同步两处。工具总数变化时同步 `README.en.md` 中的 "MCP server with N tools" 及其他能力计数，并确认实际 `tools/list` 与 `mcp_tools.TOOLS` 逐名相等：`uv run pytest tests/test_mcp_server_protocol.py tests/test_mcp_handler_registration.py -q`
10. 在 `CHANGELOG.md` 的 `[Unreleased]` 下记录本次改动

`AGENTS.md` / `CLAUDE.md` 是被 `.gitignore` 排除的本地说明文件，不是贡献 PR 的必需文件；公开工程与架构约定见本指南和 [架构文档](docs/architecture.md)。

## 新增 AI provider

`boss ai` 通过 `src/boss_agent_cli/ai/config.py` 的 `PROVIDER_BASE_URLS` 维护一张 OpenAI 兼容服务商表。欢迎补充新的服务商，**包括由服务商自己的工程师提交**。

但每加一行，维护责任就落到本项目：服务商改域名、调价、下线模型时，文档会静默失真，而没有任何测试守得住。所以有下面三条。

### 1. 文档只写可验证陈述

`docs/integrations/ai-models.md` 里的条目**只描述能力边界**——OpenAI 兼容性、`provider/model` 命名空间、能触达哪些模型、以及模型名以服务端实际支持为准。

不接受：安全姿态断言（「安全网关」「护栏」「零信任」「工具治理」）、定价承诺（「零加价」「最便宜」）、评级或排名、以及会随时间静默失效的规模数字（「200+ 模型」）。判据很简单：**这句话能不能用一次 API 调用证伪？** 不能的，就不写进第一方文档。

这条对**所有**条目适用，包括已经在表里的——现有条目会逐步对齐，不是只对新提交的执行。

### 2. 服务商自荐需要可验证归属

如果你是该服务商的员工并在提交自家的 provider，请在 PR 里提供一条可验证的关联，二选一：

- 用企业域名邮箱（`@yourcompany.com`）提交 commit，**或**
- 给出服务商官方站点或 GitHub org 指向本仓库 / 本 PR 的公开引用

这不是信任问题，是可维护性问题：端点搬家时需要有人能对口。此前有过一次先例——那条 provider 的 PR 与作者账号后来双双从 GitHub 消失，留下的条目还被一次无关重构误删，很久没人发现。

本条不追溯适用于已有条目。

### 3. 移除机制

服务商端点**连续两个 minor 版本不可用**即直接从 `PROVIDER_BASE_URLS` 移除，不走弃用周期、不提前公告、**不算破坏性变更**。

这条是前两条能够宽松的前提：因为随时能删，所以准入不必苛刻。

### 连锁更新

新增一个 provider 需要同步六处：

1. `src/boss_agent_cli/ai/config.py` 的 `PROVIDER_BASE_URLS`
2. `src/boss_agent_cli/commands/ai_cmd.py` 中 `--provider` 的 help 文案（它是取值域文档之一，因为该选项没有 `click.Choice` 校验）
3. `src/boss_agent_cli/schema/data.py` 中 `SCHEMA_DATA["commands"]["ai"]["options"]["config"]["--provider"]["description"]` 的 provider 枚举（`boss schema` 会把它暴露给 Agent，`tests/test_ai_config.py` 有与 `PROVIDER_BASE_URLS` 的逐名 parity 守卫）
4. `docs/integrations/ai-models.md` 与 `docs/integrations/ai-models.en.md`（中英必须同步）
5. `tests/test_ai_config.py`：`_EXPECTED_PROVIDERS` 清单 + base-url 解析测试（`test_provider_registry_matches_the_declared_set_exactly` 等）
6. `CHANGELOG.md` 的 `[Unreleased]`

> **注意名字相近的服务商。** `--provider` 接受自由字符串，拼错不会报错。`boss ai config` 会回显 `resolved_base_url`，`tests/test_ai_config_cmd.py` 有一条测试断言所有 `*router` 系服务商必须解析到不同端点——新增时如果与既有条目品牌相近，请确认那条测试仍然通过。

## 提交 Issue

请在 `.github/ISSUE_TEMPLATE/` 下选择对应模板：

- **bug_report**：附上 `boss doctor` 输出和版本号
- **feature_request**：描述使用场景和期望行为
- **documentation**：错别字、缺失文档、过时示例

## 非代码贡献

不写代码也能帮忙：

- 翻译改进（如 `README.en.md` 润色）
- 带复现步骤的 bug 报告
- 在新的 Agent 宿主中编写使用示例（见 `docs/integrations/`）
- 不同机器 / 系统 / Chrome 版本的性能测试结果

## 有问题？

欢迎在 [Discussions](https://github.com/can4hou6joeng4/boss-agent-cli/discussions) 发帖，或在相关 [Issue](https://github.com/can4hou6joeng4/boss-agent-cli/issues) 下留言；完整的求助渠道与提问清单见 [获取支持](SUPPORT.md)。
