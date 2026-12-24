# Platform 抽象设计与迁移 SOP

> 本文档沉淀 Issue #129 Week 1 的全量经验。未来接入新平台（Lagou / Liepin / 其他）或做类似重构时的可复用 playbook。

## 为什么需要 Platform 抽象

**底层逻辑**：原始代码 30+ 个命令都直接 `with BossClient(...) as client:`。这条隐式依赖让后续接入第二个招聘平台的成本失控——每增加一家平台需要把 30+ 命令的请求构造重新来一遍。

**抽象的颗粒度选择**：把"平台"作为第一公民抽象（不是"API endpoint"或"认证流程"），让平台内部的协议差异（响应包络、错误码、加密等）可以完全封闭在平台实现里。

## Platform ABC 契约（核心四类方法）

### 1. 基础元信息
```python
name: str            # "zhipin" / ...
display_name: str    # "BOSS 直聘" / ...
base_url: str
```

### 2. 响应包络适配（每平台必须实现）
```python
def is_success(self, response: dict) -> bool
def unwrap_data(self, response: dict) -> Any
def parse_error(self, response: dict) -> tuple[str, str]  # (统一错误码, 原始消息)
```

不同平台的差异举例：
- BOSS 直聘：`code == 0` 表示成功，数据在 `zpData` key
- 其他平台可能使用不同的成功码与数据键（例如 `code == 200` + `data`），这类差异必须封闭在平台实现内
- 错误码映射到统一枚举：`AUTH_EXPIRED / RATE_LIMITED / ACCOUNT_RISK / TOKEN_REFRESH_FAILED / ENVIRONMENT_RISK / UNKNOWN`

### 3. P0 只读能力（抽象方法，强制实现）
```python
@abstractmethod
def search_jobs(self, query: str, **filters: Any) -> dict
@abstractmethod
def job_detail(self, job_id: str) -> dict
@abstractmethod
def recommend_jobs(self, page: int = 1) -> dict
@abstractmethod
def user_info(self) -> dict
```

### 4. P0+ / P1 / P2 能力（默认 NotImplementedError）
```python
# P0+：简历 / 投递 / 历史 / 面试 / 聊天（基类默认 NotImplementedError）
def resume_baseinfo(self) -> dict
def resume_expect(self) -> dict
def deliver_list(self, page: int = 1) -> dict
def job_card(self, security_id: str, lid: str = "") -> dict
def interview_data(self) -> dict
def job_history(self, page: int = 1) -> dict
def chat_history(self, gid: str, security_id: str, page: int = 1, count: int = 20) -> dict
def friend_label(self, friend_id: str, label_id: int, friend_source: int = 0, remove: bool = False) -> dict
def exchange_contact(self, security_id: str, uid: str, friend_name: str, exchange_type: int = 1) -> dict

# P1：写操作
def greet(self, security_id: str, job_id: str, message: str = "") -> dict
def apply(self, security_id: str, job_id: str, lid: str = "") -> dict

# P2：沟通
def friend_list(self, page: int = 1) -> dict
```

### 5. 资源生命周期
```python
def close(self) -> None                      # 委托给底层 client.close()
def __enter__(self) -> "Platform": ...       # with 上下文管理器支持
def __exit__(self, ...) -> None: ...
```

## 命令迁移模板

**底层逻辑**：命令层从"直用 BossClient"升级到"经 Platform 抽象调用"，让命令代码对平台无感。

### 迁移前
```python
from boss_agent_cli.api.client import BossClient

def cmd(ctx):
    data_dir = ctx.obj["data_dir"]
    logger = ctx.obj["logger"]
    delay = ctx.obj["delay"]
    cdp_url = ctx.obj.get("cdp_url")

    auth = AuthManager(data_dir, logger=logger)
    with BossClient(auth, delay=delay, cdp_url=cdp_url) as client:
        result = client.search_jobs("Python", city="广州")
```

### 迁移后
```python
from boss_agent_cli.commands._platform import get_platform_instance

def cmd(ctx):
    data_dir = ctx.obj["data_dir"]
    logger = ctx.obj["logger"]

    auth = AuthManager(data_dir, logger=logger)
    with get_platform_instance(ctx, auth) as platform:
        result = platform.search_jobs("Python", city="广州")
```

**净收益**：减少 3 行样板代码（delay / cdp_url / BossClient 构造），调用面不变。

## 测试 Mock 位点规则

### 迁移前
```python
@patch("boss_agent_cli.commands.X.BossClient")
def test_something(mock_client_cls):
    mock_client = _ctx_mock(mock_client_cls)
    mock_client.search_jobs.return_value = {...}
```

### 迁移后
```python
@patch("boss_agent_cli.commands.X.get_platform_instance")
def test_something(mock_get_platform):
    mock_platform = _ctx_mock(mock_get_platform)
    mock_platform.search_jobs.return_value = {...}
```

**底层逻辑**：patch 的是命令模块里的 import 别名，不是源模块。所以只需跟随命令文件的 import 方式变化。

### 批量 sed 替换命令
```bash
for cmd in greet apply detail me recommend ...; do
  sed -i '' "s/boss_agent_cli.commands.$cmd.BossClient/boss_agent_cli.commands.$cmd.get_platform_instance/g" tests/*.py
done
```

## 新增平台接入 SOP

### Step 1：研究报告（docs/research/platforms/<name>.md）

先按 [多平台适配器研究模板](research/platforms/README.md) 完成平台准入研究。
研究文档必须覆盖平台范围、认证方式、只读能力、受限能力、禁止能力、
端点/字段证据、风险评级、测试样本和验收命令。已有历史调研可保留
7 项清单（样板见 [lagou.md](research/platforms/lagou.md)），但必须补齐
“统一适配器评估”章节。

第三方 scraper、stealth、response interception、自动滚动抓取和批量触达
示例只能作为风险观察材料，不能直接复制到 `Platform` 主线实现。若研究
结论不能证明 P0 只读能力、字段映射、脱敏样本和低风险边界都清晰，应停在
风险占位，不进入 stub。

### Step 2：注册 stub（自证抽象设计对齐）
```python
# src/boss_agent_cli/platforms/<name>.py
class MyPlatform(Platform):
    name = "myname"
    display_name = "平台中文名"
    base_url = "https://..."

    def is_success(self, r): ...  # 按研究报告的响应结构
    def unwrap_data(self, r): ...
    def parse_error(self, r): ...

    # P0/P1/P2 方法全部抛 NotImplementedError("Week 2 待实现")
```

### Step 3：注册到 `platforms/__init__.py`
```python
_REGISTRY: dict[str, type[Platform]] = {
    "zhipin": BossPlatform,
    "myname": MyPlatform,   # 新增
}
```

### Step 3.5：在 `platforms/factory.py` 接 client 构造

`_REGISTRY` 只决定「平台类」；内部 client 的构造在 `platforms/factory.py`，
两者是**独立的门槛**。factory 只为已接好构造的平台（`_CANDIDATE_CLIENT_PLATFORMS`
/ `_RECRUITER_CLIENT_PLATFORMS`）返回对应 client；未接线的平台即使登记进
`_REGISTRY`，构造实例时也会显式抛 `NotImplementedError`，而不是静默拿到
zhipin 的 `BossClient`（Issue #3631）。接入新平台时：

1. 在 `factory._build_client` / `build_recruiter_platform_instance` 为平台名补
   client 构造分支（或把 client 工厂收进注册表，二选一后保持同口径）；
2. 把平台名加进 `_CANDIDATE_CLIENT_PLATFORMS`（招聘者侧另加
   `_RECRUITER_CLIENT_PLATFORMS`）；
3. 无浏览器通道的平台不需要额外处理：非 auto 来源会按既有守卫抛
   `BrowserSourceUnsupported`（→ `NOT_SUPPORTED`）。

### Step 4：契约测试 `tests/test_<name>_stub.py`
- Platform 注册表验证（4 条）
- 基础元信息（3 条）
- 包络适配（10+ 条）
- Stub 行为（每个抽象方法抛 NotImplementedError）
- CLI 集成（`boss --platform <name> schema` 通）

### Step 5：真实现迭代
- 先 P0（search / detail / recommend / user_info）
- 再 P1（greet / apply，如需要）
- 最后 P2（友好度可选）

## 不变量契约

以下是 Platform 抽象的 breaking change 红线：

1. **基类 `__init__(client: Any)` 签名不变** — 子类可窄化但不能加必填参数
2. **抽象方法签名不变** — 只能添加新方法，不能改现有方法签名
3. **错误码映射枚举** — 对齐 CLAUDE.md 错误码枚举的范围
4. **`with` 上下文语义** — `__exit__` 必须调用 `close()`
5. **Python 嵌入 API 导出** — `Platform` / `BossPlatform` / `get_platform` / `list_platforms` 通过 `from boss_agent_cli import ...` 始终可达

## 参考

- [Issue #129 — Week 1 设计 + 实施](https://github.com/can4hou6joeng4/boss-agent-cli/issues/129)
- [Issue #90 — 多平台 API 调研](https://github.com/can4hou6joeng4/boss-agent-cli/issues/90)
- PR #131 / #132 / #133 / #134 / #135 / #136 / #137 / #138 / #139 / #141 — Week 1 全部 PR
