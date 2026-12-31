# 本地状态目录布局

> 适用范围：`~/.boss-agent/`（或 `--data-dir` 指定的替代目录）。
> 贡献者与 Agent 宿主可据此理解各子目录/文件的用途、写入方与权限口径。

## 目录树

```text
~/.boss-agent/                        # 数据根目录（0700）
├── config.json                       # 用户配置
├── cdp_risk_lock.json                # 平台风险本地锁存
│
├── auth/                             # 登录态（0700）
│   ├── session.enc                   #   Fernet 加密登录态（0600）
│   ├── salt                          #   密钥派生 salt（0600，16 字节）
│   └── refresh.lock                  #   跨进程刷新互斥锁
│
├── ai/                               # AI 服务商配置（0700）
│   ├── config.json                   #   provider / model / endpoint
│   └── api_key.enc                   #   Fernet 加密 API 密钥（0600）
│
├── cache/                            # SQLite 与锁文件（0700）
│   ├── boss_agent.db                 #   主缓存库（搜索历史、候选池、预设、watch、crawl 断点）
│   ├── boss_agent.db-wal             #   WAL 日志（SQLite 自动管理）
│   ├── boss_agent.db-shm             #   共享内存（SQLite 自动管理）
│   ├── index_cache.json              #   搜索结果索引缓存（boss show 快速导航）
│   ├── crawl-locks/                  #   采集任务互斥锁
│   └── workflow-locks/               #   wizard workflow 互斥锁
│
├── resumes/                          # 本地简历 JSON（0700）
│
├── chat-export/                      # 聊天快照与导出文件
│
├── crawl/                            # 采集运行时数据
│   ├── chrome-profile/               #   隔离的 Chrome user-data-dir
│   └── runs/<run_id>/                #   单次采集产物（截图、CSV 等）
│
├── automation/                       # 招聘自动化状态
│   ├── state.json                    #   自动化状态（熔断、checkpoint、inflight 标记）
│   ├── stop.json                     #   停止标记（agent stop 写入）
│   ├── pending-actions.jsonl         #   待执行动作队列
│   ├── human-review-queue.jsonl      #   人工审核队列
│   ├── action-log.jsonl              #   动作执行日志
│   ├── .control-lock.sqlite3         #   自动化控制锁
│   └── archive/                      #   归档记录
│
└── models/                           # 本地模型登记（权重外置）
    └── <name>/                       #   各模型的 manifest 与配置
```

## 各目录详情

### config.json

- **写入方**：`boss config set`、wizard、启动期初始化
- **内容**：请求间隔、CDP URL、平台选择、角色、自动化参数、采集参数等
- **权限**：普通 JSON 文件，由 `write_json_atomic` 写入

### cdp_risk_lock.json

- **写入方**：`api/cdp_risk_lock.py`（命中平台风控码时落盘）
- **内容**：风险原因、业务码、锁定时间、stoken SHA-256 摘要
- **安全**：只保存摘要，绝不保存凭据原值
- **清除**：用户在官方页面确认恢复后执行 `boss clean --risk-lock`
- **后备位置**：`cache/cdp_risk_lock.json`（主位置写盘失败时使用，Issue #1270）

### auth/

- **写入方**：`auth/token_store.py`（TokenStore）、`auth/manager.py`（AuthManager）
- **权限**：目录 0700；`salt` 与 `session.enc` 均以 0600 原子写入
- **加密机制**：Fernet 对称加密，密钥由 PBKDF2HMAC-SHA256（480 000 次迭代）从机器 ID + `salt` 派生
- **机器绑定**：密钥与当前机器绑定；复制 `session.enc` 到另一台机器无法解密
- **敏感数据**：`session.enc` 包含 cookie、stoken 等登录凭据
- **跨进程互斥**：`refresh.lock` 使用内核文件锁（flock / msvcrt），持有者退出即释放

### ai/

- **写入方**：`ai/config.py`（AIConfig）、`boss ai config` 命令
- **权限**：目录 0700；`api_key.enc` 以 0600 写入
- **加密机制**：复用 `auth/salt` 派生 Fernet 密钥（与登录态共享 salt）
- **config.json**：明文存储 provider、model、base_url 等非敏感配置
- **敏感数据**：`api_key.enc` 包含 AI 服务商 API 密钥

### cache/

- **写入方**：`cache/store.py`（CacheStore）、`index_cache.py`、`wizard/store.py`、`crawler/service.py`
- **boss_agent.db**：SQLite 主缓存库，WAL 模式；存储搜索历史、候选池（shortlist）、预设搜索、watch 历史、crawl 断点、workflow 断点、打招呼/投递记录等
- **index_cache.json**：最近一次搜索/推荐结果的索引，供 `boss show <编号>` 快速导航
- **crawl-locks/**：采集任务执行锁，每个 run_id 一把
- **workflow-locks/**：wizard workflow 执行锁
- **权限**：目录 0700；库文件由 `ensure_private_directory` 创建并收紧

### boss_agent.db 表结构快照

- **快照位置**：`docs/maintainer/state-schema.snapshot.json`，记录 `sqlite_master` 全部对象 DDL 与关键 PRAGMA（键排序、无时间戳、不含本机路径）。
- **守卫**：`tests/test_state_schema_snapshot.py` 在临时目录按当前代码建库导出结构并与快照比对，schema 漂移未同步更新快照时测试失败。
- **重新生成**：`uv run python scripts/generate_state_schema_snapshot.py`。
- **破坏性变更动作**：同 PR 重新生成快照，并按 [upgrade-guide.md](upgrade-guide.md) 写升级说明；兼容性判定（是否只增不改、是否需迁移路径或重建指引）见该文件「本地状态的兼容原则」与「表结构快照与漂移守卫」两节。

### resumes/

- **写入方**：`resume/store.py`（ResumeStore）、`boss resume import` 命令
- **内容**：每个简历一个 `<name>.json` 文件
- **敏感数据**：简历内容包含候选人个人信息（姓名、联系方式、教育经历等）
- **权限**：目录 0700

### chat-export/

- **写入方**：`boss chat --export` 命令
- **内容**：聊天记录导出文件（CSV / JSON / Markdown），按日期命名
- **敏感数据**：包含聊天内容

### crawl/

- **写入方**：`crawler/service.py`、`commands/crawl.py`
- **chrome-profile/**：隔离的 Chrome user-data-dir，采集用独立浏览器实例
- **runs/<run_id>/**：单次采集的输出目录（截图、CSV 等产物）
- **权限**：由 `ensure_private_directory` 创建

### automation/

- **写入方**：`automation/storage.py`（AutomationStore）、`automation/execution.py`
- **state.json**：自动化运行状态——熔断计数、checkpoint、inflight 标记、去重记录
- **stop.json**：`boss agent stop` 写入的停止标记；读取失败时 fail-closed（按熔断处理）
- **pending-actions.jsonl**：JSONL 追加队列，待执行的动作
- **human-review-queue.jsonl**：需人工审核的动作队列
- **action-log.jsonl**：已完成动作的执行日志
- **interview-leads.csv**：面试线索表（candidate_key 为候选人平台昵称）
- **.control-lock.sqlite3**：自动化控制锁（SQLite 锁，Issue #1251）
- **archive/**：历史归档
- **权限**：目录由 `ensure_private_directory` 创建并收紧（0700）；队列 JSONL 首建收紧到 0600（已存在的旧文件不追溯，Issue #3610）

### models/

- **写入方**：`ai/local_models.py`（本地模型导入）
- **内容**：每个模型一个子目录，含 manifest 与配置；模型权重通常外置
- **权限**：目录由 `ensure_private_directory` 创建并收紧（0700，Issue #3610）

## 安全说明

### 权限口径

| 类型 | 权限 | 适用路径 |
|------|------|----------|
| 目录 | 0700 | 数据根目录、`auth/`、`ai/`、`cache/`、`resumes/`、`automation/`、`models/` |
| 文件 | 0600 | `session.enc`、`salt`、`api_key.enc`、`automation/` 队列 JSONL 首建 |

实现位于 `services/private_files.py`：

- `ensure_private_directory`：创建目录（含父链），新建的每一级收紧到 0700
- `tighten_private_directory`：已存在目录尽力收紧（跳过共享目录与只读目录）
- `write_private_bytes`：`mkstemp`（0600）+ 同目录 `os.replace` 原子写入
- `tighten_private_file`：已存在普通文件尽力收紧到 0600

### 含敏感数据的路径

| 路径 | 敏感内容 |
|------|----------|
| `auth/session.enc` | 登录 cookie、stoken（Fernet 加密） |
| `auth/salt` | 密钥派生 salt（与机器 ID 一起解密） |
| `ai/api_key.enc` | AI 服务商 API 密钥（Fernet 加密） |
| `resumes/*.json` | 候选人个人信息（明文） |
| `chat-export/*` | 聊天记录（明文） |
| `cache/boss_agent.db` | 搜索历史、候选池、投递记录（明文） |

### 加密登录态

`auth/session.enc` 使用 Fernet 对称加密。密钥派生流程：

1. 读取 `auth/salt`（16 字节随机值，首次登录时生成，不覆盖已有值）
2. 获取机器 ID（macOS `IOPlatformUUID` / Linux `/etc/machine-id` / Windows `MachineGuid`；不可用时回退到主机名指纹）
3. PBKDF2HMAC-SHA256，480 000 次迭代，输入为机器 ID
4. 输出经 URL-safe Base64 编码后作为 Fernet 密钥

`ai/api_key.enc` 复用同一份 `auth/salt` 与同一派生流程。

## clean 命令清理范围

`boss clean` 按选项清理以下内容：

| 选项 | 清理范围 |
|------|----------|
| （默认） | 过期搜索缓存（按 `--days`，默认 30 天） |
| `--all` | 全部缓存：搜索缓存、打招呼/投递记录、职位描述缓存 |
| `--privacy` | 登录会话（`auth/`）、简历（`resumes/`）、聊天快照与导出、AI API 密钥（`ai/api_key.enc`） |
| `--risk-lock` | 平台风险本地锁存（`cdp_risk_lock.json`） |
| `--dry-run` | 仅预览，不实际删除 |

`clean --risk-lock` 只解除本地阻断标记，不解除或证明解除服务器风险。

## 与 --data-dir / BOSS_DATA_DIR 的关系

`--data-dir` 选项可替代默认的 `~/.boss-agent/`；Docker 等容器化场景通过 `BOSS_DATA_DIR` 环境变量设置（见 [Docker 集成](../integrations/docker.md)）。本文件描述的布局对任何数据目录均适用。

## 排障视角

### checkpoint 与断点

- **crawl 断点**：存在 `cache/boss_agent.db` 的 `crawl_runs` 表中（`next_page`、`status`、`requests_attempted` 等列）；`boss crawl status <run_id>` 可读取
- **workflow 断点**：存在同一库的 `workflow_runs` / `workflow_steps` 表中；`boss wizard --status <run_id>` 可读取
- **自动化状态**：`automation/state.json` 记录熔断计数与 inflight 标记
- **采集产物**：`crawl/runs/<run_id>/` 下的截图与 CSV

### 日志不落盘

CLI 的日志（`log_level` 配置）只写 stderr，不写文件。排障时通过 `boss <命令> --log-level debug` 在终端观察，或重定向 stderr：

```text
boss search "python" 2>debug.log
```

### 登录态损坏

```bash
# 诊断
boss doctor

# 修复：删除 auth/ 后重新登录
rm -rf ~/.boss-agent/auth/
boss login
```

### 缓存库损坏

`cache/boss_agent.db` 损坏时 `boss doctor` 会报告；删除该文件后搜索历史、候选池、预设与断点全部重置，但登录态不受影响。
