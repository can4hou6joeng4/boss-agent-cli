# scripts/

仓库辅助脚本目录。

## quality_baseline.py

本地 P0 门禁：一次跑完 `ruff check`、全量离线测试、`mypy`、离线冒烟干跑、fixture eval 与空白检查（`check_diff_whitespace.py`，覆盖未暂存、已暂存与相对 `origin/master` 的已提交改动），给 Agent、真人和 CI 同一份确定性结果。提交前先跑这个，再按需单步定位。

```bash
uv run python scripts/quality_baseline.py
uv run python scripts/quality_baseline.py --json        # 结构化结果
uv run python scripts/quality_baseline.py --skip-mypy   # 只做快速本地迭代，不用于合并前
uv run python scripts/quality_baseline.py --timeout 1200 --deadline 2700
```

- `--timeout` 限制单步时长（默认 1200 秒），`--deadline` 限制整次运行（默认 2700 秒）；对应环境变量为 `BOSS_QUALITY_BASELINE_TIMEOUT` 与 `BOSS_QUALITY_BASELINE_DEADLINE`。总预算优先，剩余预算会裁剪后续步骤。
- 冒烟步骤固定传入 `BOSS_SMOKE_DRY_RUN=1`，完全离线、不访问真实平台；fixture eval 的 `--results-dir` 指向系统临时目录下的 `boss-eval-results`，报告不会写进工作树的 `evals/results/`。
- 超时会终止整个进程组（POSIX 进程组 `SIGKILL`，Windows `taskkill /T /F` 尽力清理），并通过可中断的读取线程与有限宽限关闭管道，避免脱离进程组的后代持管道阻塞调用方；已知父进程先退出时可能残留孤立后代。超时返回 `status: "timeout"`；总预算耗尽但尚未启动的步骤记为 `deadline_exceeded`，均使退出码为 1。
- stdout/stderr 每个流只保留末尾 1 MiB，避免异常输出耗尽内存。

## check_diff_whitespace.py

空白门禁：不带修订的 `git diff --check` 只比较工作区与暂存区，干净 checkout 上永远是绿的；本脚本固定检查未暂存改动（`git diff --check`）、已暂存改动（`git diff --cached --check`），并在给 `--base` 时额外检查相对基线的已提交改动（经 `merge-base` 比较，落后分支不会因 “no merge base” 崩溃；空 base、全零 `before`（首推）或取不到的 base 会回退到 `HEAD^` 并在 stderr 说明，根提交则与空树比较）。

```bash
uv run python scripts/check_diff_whitespace.py                        # 未暂存 + 已暂存
uv run python scripts/check_diff_whitespace.py --base origin/master  # 追加相对基线的已提交改动
```

CI 的 lint job（PR 用 `pull_request.base.sha`，push 用 `event.before`）与 release preflight（上一版本 tag，没有则父提交）都调用它；`quality_baseline.py` 的 `diff-check` 步骤默认带 `--base origin/master`。

## check_changed.py

增量检查器：按改动面选择并执行最小相关检查，是 CONTRIBUTING「分层检查矩阵」的本地实现。用 `git diff --name-only` 取相对基线（默认 `origin/master`）的改动面并纳入未跟踪新增文件，把命中矩阵某一行的文件映射成对应检查集合（契约/输出层、命令面、文档、发布/CI、依赖）后逐条执行，每条都打印选中原因；任一检查失败即非零退出。一次改动只覆盖命中的行，跨多面取并集，其余全量与多版本仍由 CI 兜底——它替代的是「本地手动挑测试」，不替代发布前的完整门禁。

```bash
uv run python scripts/check_changed.py                 # 相对 origin/master 的改动面
uv run python scripts/check_changed.py --list-only     # 只列出将执行的检查与原因，不真跑
uv run python scripts/check_changed.py --base ""       # 只看工作区 / 暂存区改动
uv run python scripts/check_changed.py --base <ref>    # 指定基线 ref
uv run python scripts/check_changed.py --timeout 300   # 单项检查超时秒数（默认 900）
```

映射规则与 `CONTRIBUTING.md` 的分层检查矩阵一一对应；命令面改动命中 `mcp_server.py` 或 `mcp-server/server.py` 时也会追加 MCP 协议测试。改动文件未命中任何面时不执行检查（本地无需重复已由 CI 覆盖的全量）。
每项外部命令都有执行时长、输出字节与进程树回收上限：超时默认 900 秒，可用 `--timeout` 或
`BOSS_CHECK_CHANGED_TIMEOUT` 调整（非正数或非有限值会以退出码 2 报错）；stdout / stderr
各只保留末尾最多 16 MiB。超时或超限时停止子进程及其后代并返回非零诊断，不会无限阻塞
本地门禁。POSIX 用独立会话回收整个进程组；Windows 用 `taskkill /T /F` 尽力清理，父进程
先退出时可能残留孤立后代。

## release_receipt.py

在发布前及接收制品后，按标签读取独立签收清单，逐个校验 wheel 和 sdist 的文件名与 SHA-256。缺少清单、文件集合不同或摘要不符均以非零状态退出；不会生成或更新清单。

## check_receipt_tags.py

`rehearse-receipt` 门禁的守卫：从本次变更的 `release-receipts/*.toml` 或 `release-receipts/*.constraints` 文件名推导发布 tag，并断言它与 pyproject 版本推导的 tag 一致。同一版本同时修改两种回执文件时只保留一个 tag；不一致（例如新增回执却没有 bump 版本）时以非零状态退出并给出修法，避免演练重建旧版本、让新回执逃过校验。

```bash
git diff --name-only --diff-filter=ACMR "$BASE_SHA"...HEAD > /tmp/changed.txt
uv run python scripts/check_receipt_tags.py --changed-files /tmp/changed.txt --print-only
```

## verify_release.py

维护者发布验证：默认只读检查项目版本、已构建 wheel/sdist 的元数据与文件清单、SHA-256 和 Git 状态，不访问包索引、不执行发布或招聘平台请求。产物目录必须恰好包含目标版本的一份 wheel 和一份源码包；混入旧包会失败，不按修改时间猜测。产物里每个文件还必须对应一个被 git 跟踪的路径——构建后端只读取项目根的 `.gitignore`，不读 `.git/info/exclude`，本地草稿、素材或测试会被静默打进源码包；`PKG-INFO` 是构建生成项，不受此限制。因此本地构建请用干净 worktree，或在构建后先跑本脚本确认。每个普通成员都会扫描高置信 ASCII 凭据签名，并解码 UTF-8 / 带 NUL 的 UTF-16 内容；Python 成员还检查可静态折叠的字符串与 bytes 常量。命中只报告成员路径和规则名，不回显内容，超过 8 MiB 的成员在读取前拒绝。

```bash
uv build --out-dir dist/release-check
uv run python scripts/verify_release.py --artifacts dist/release-check --json

# 显式允许联网解析依赖：临时 venv 安装本次 wheel[mcp]，不使用 uv.lock
uv run python scripts/verify_release.py --artifacts dist/release-check --fresh-install --python 3.11.15 --json

# 发布后从 PyPI 精确安装并复验；与 --artifacts 互斥
uv run python scripts/verify_release.py --pypi-version X.Y.Z --python 3.11.15 --json
```

- 安装验证只执行 CLI schema/平台列表、MCP 握手和工具清单比对，以及不发送的预览和未确认操作拒绝；使用隔离 PATH、临时工作目录与数据目录，不使用真实账户。
- `--require-clean` 把脏工作树视为失败；默认允许验证未提交改动，但报告中的 `git.clean=false` **不能作为发布就绪证据**。`--tag vX.Y.Z` 额外检查已有本地标签的版本及目标提交，不创建或移动标签；正式门禁需同时加 `--require-clean`。
- `--timeout` 指定每个外部步骤的超时秒数，默认 180；`--python` 默认 3.11。Windows 使用临时环境的 `Scripts`，POSIX 使用 `bin`。
- stdout 始终输出一个 JSON 报告（`--json` 可显式传入），stderr 输出步骤进度。`steps` 区分 `passed`、`failed`、`not_run`；没有请求的联网步骤不算通过。检查失败返回非零退出码。
- 子进程失败时 `steps[].error` 带上 stderr 的有界尾部（末尾 12 行、单行 300 字符）；凭据先抹成 `[REDACTED]` 再截断（URL userinfo、无 scheme 的 `user:pass@host`、`token=` / `password=` 等键值与 Bearer 令牌）：刚发布后 PyPI 索引尚未传播与真实依赖冲突都表现为安装失败，只有 uv 自己的诊断能区分两者（Issue #1107）。
- `_release_probe.py` 是安装验证使用的子进程探针，不是 `boss` 顶层命令。工具不代替 `quality_baseline.py`、smoke dry-run 或 fixture eval，也不会修改 GitHub/PyPI。

## wheel_validation.py

`verify_release.py` 与 `package_portable.py` 共用的 wheel 归档校验模块：按 PEP 427 检查文件名 tags、`WHEEL`/`RECORD` 控制文件、成员路径、CRC、大小和强哈希；仅作为内部库调用，不单独执行发布或联网操作。

## build_accepted_dist.sh

从当前 `HEAD` 的 `git archive` 内容按目标 tag 的构建约束和 `SOURCE_DATE_EPOCH` 构建 wheel 与 sdist，再用 `release_receipt.py` 核对回执中的 SHA-256；不发布、不调用 GitHub/PyPI。发布 tag 前在新目录运行，与验收回执配套使用。

```bash
bash scripts/build_accepted_dist.sh vX.Y.Z dist/release-check
```

首个参数必须是带 `v` 的 tag，第二个参数是输出目录。回执或约束缺失、构建版本与 tag 不一致、或任一产物摘要不匹配都会以非零状态退出。

## smoke_p0.py
P0 冒烟测试：以子进程依次运行 `boss doctor/status/search/detail` 四步，并校验 stdout JSON 信封契约（恰好含 `ok/schema_version/command/data/pagination/error/hints` 七键、exit code 与 `ok` 一致、错误信封含 `code`/`recoverable`/`recovery_action`）。已登录时 search/detail 步骤会真实触网。CI 与本地排障复用。

```bash
uv run python scripts/smoke_p0.py
BOSS_SMOKE_DRY_RUN=1 uv run python scripts/smoke_p0.py   # 只打印步骤不执行，完全离线
```

支持 `BOSS_SMOKE_PLATFORM` / `BOSS_SMOKE_QUERY` / `BOSS_SMOKE_SECURITY_ID` / `BOSS_SMOKE_TIMEOUT` 环境变量定制步骤。

## probe_recruiter_chat_frontend.py
issue #217 — 探测 BOSS 招聘者 chat 页前端 sendMessage JS 入口。脚本注入 WebSocket
spy + Vuex 探测，需在 CDP Chrome 中手动配合操作。

宿主运行时是 Python + Patchright + Chrome CDP；脚本中的 JavaScript 只在已连接的
网页上下文中执行，不依赖 Node.js 或 Electron。Windows 请从 PowerShell 启动，
不要交给 Codex++ 脚本沙箱执行：

```bash
# 1. 启动 CDP Chrome 并登录招聘者账号
boss-chrome

# 2. 跑脚本（friend_id 来自已沟通候选人，可在 boss hr chat 输出中拿到）
uv run python scripts/probe_recruiter_chat_frontend.py --friend-id 12345 --output report.json

# 3. 按脚本提示在 Chrome 中手动发一条「探测消息」
# 4. 把 report.json 内容粘贴到 issue #217 评论
```

Windows PowerShell 等价入口：

```powershell
.\scripts\probe_recruiter_chat_frontend.ps1 --friend-id 12345 --output report.json
```

`--dry-run` 仅打印将执行的 JS payload 用于审阅，不连 CDP。

## probe_recruiter_chat_frontend.ps1

`probe_recruiter_chat_frontend.py` 的 Windows PowerShell 启动器：把参数转发给同目录的 Python 脚本，需先启动带 CDP 的招聘者浏览器会话。不要把输出发布到公开日志；仅用于本地诊断。

## capture_request_identity.py

记录 BOSS 直聘页面实际发出的请求身份（完整请求头、请求体、状态码），用来核对 httpx 通道与浏览器通道是否一致——是证据采集，不是平台风控绕过。需要在本地可信环境启动带远程调试端口的 Chrome，并手动完成登录。

```bash
uv run python scripts/capture_request_identity.py --cdp-url http://localhost:9222 --output .capture/identity.json
# 或直接指定页面
uv run python scripts/capture_request_identity.py --cdp-url http://localhost:9222 --url "https://www.zhipin.com/web/geek/job?query=Python"
```

`--settle-seconds` 控制页面停留时长，`--max-body-bytes` 限制记录的响应体大小。
`--output` 必须位于 `.capture/`、系统临时目录，或被 `.gitignore` 覆盖；否则以 `INVALID_PARAM` 拒绝。

## package_portable.py

打包便携发行包（默认 macOS arm64，可用 `--platform` 指定后缀）：CLI、示例与 MCP 配置打进一个目录，不包含浏览器内核。发布脚本与文档演示共用。

```bash
uv run scripts/package_portable.py --platform macos-arm64 --output dist/portable
uv run scripts/package_portable.py --wheel dist/boss_agent_cli-*.whl   # 复用已构建的 wheel
uv run scripts/package_portable.py --timeout 900   # uv build 超时秒数（默认 600）
```

`uv build --wheel` 默认最多运行 600 秒，可用 `--timeout` 或
`BOSS_PORTABLE_BUILD_TIMEOUT` 调整；超时会终止整棵进程树。stdout / stderr
各保留末尾最多 1 MiB 用于诊断，敏感凭据在截断前先脱敏。

## update_contributors.py

生成 `CONTRIBUTORS.svg`（圆形头像 + 姓名，base64 内嵌，无外部依赖）。布局参数与仓库的 `update-contributors` workflow 一致；`GITHUB_TOKEN` 可选，仅用于提高 GitHub API 限额。

```bash
uv run python scripts/update_contributors.py
```

## generate_star_history.py

使用工作流预先保存的星标时间戳调用固定版本的 `mystarhistory` 绘图函数。该步骤不接收 GitHub token，也不再由第三方脚本自行请求 API。

```bash
uv run python scripts/generate_star_history.py --script /tmp/mystarhistory.py --dates /tmp/dates.txt --repo owner/name --output docs/assets/star-history.svg
```

## validate_star_history_svg.py

校验 Star History 工作流产物，只接受两张预期 SVG、固定元素/属性集合、内嵌字体和上游署名链接；拒绝脚本、事件属性和额外外部引用。

```bash
uv run python scripts/validate_star_history_svg.py docs/assets/star-history.svg docs/assets/star-history-dark.svg
```

## generate_state_schema_snapshot.py

生成 `cache/boss_agent.db` 的表结构快照，写入 `docs/maintainer/state-schema.snapshot.json`（`sqlite_master` 全部对象 DDL + 关键 PRAGMA，键排序、无时间戳、不含本机路径）。在临时目录用 `CacheStore` 走一遍全新库初始化路径导出，不触碰真实数据目录。

```bash
uv run python scripts/generate_state_schema_snapshot.py            # 写入快照文件
uv run python scripts/generate_state_schema_snapshot.py --stdout   # 只打印不落盘
```

表结构变更后必须同 PR 重新生成快照，并按 `docs/maintainer/upgrade-guide.md` 写升级说明；守卫测试 `tests/test_state_schema_snapshot.py` 在快照漂移时失败。
