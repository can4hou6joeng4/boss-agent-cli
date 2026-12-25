# DP-005：脱敏与凭据遮蔽必须覆盖全部主机形态

- 状态：Accepted（来源 [PM-006](../../postmortem/PM-006-redirect-redaction-symlink-batch.md) userinfo 脱敏部分）
- 适用范围：所有把 URL、连接串或含 userinfo 的字符串写入日志、终端输出、
  错误信封或测试快照的路径。

## 规则

1. **凭据遮蔽按「主机形态全集」设计，不是按常见形态**：userinfo 规则必须
   同时覆盖 ASCII 主机、带端口的端口段、bracketed IPv6（含 `%25` zone-id、
   IPv4 映射形态）与 Unicode/IDNA 域名。新增主机形态支持时，脱敏正则与
   校验函数同步扩展。
2. **先判 authority 边界，再决定遮蔽策略**：`scheme://` 之后到首个
   `/`、`?`、`#` 之前才是 authority；不能先截断再找 `@`（否则
   `https://alice:p/ss@proxy.example/v1` 这类含 `/` 的密码会漏出），也不能
   对整串取最后一个 `@`（否则路径里的 `@` 被误判）。
3. **遮蔽凭据不等于抹掉路径语义**：URL 路径中的 `@` 必须原样保留
   （Issue #3265 口径），不允许用全局替换 `@` 的方式做脱敏。
4. **authority 合法性与遮蔽解耦**：合法 authority（含合法 IPv6/IDNA 主机与
   端口）原样保留；非法 authority 才走「最后一个 `@` + 遮蔽密码」的宽松路径。
   严格性校验收敛在单一函数（`_loose_host_after_userinfo_matches` 一类），
   不允许调用方各自实现。
5. **新形态必须有守卫测试**：每种主机形态的脱敏用例进
   `tests/test_output.py` / `tests/test_url_userinfo_redaction_3265.py`，
   扩展正则而不加用例视为未完成。

## 评审者如何判定

- 新增 URL 输出路径（日志、错误 details、诊断）未过脱敏函数 → 打回。
- 脱敏相关正则改动没有对应新增主机形态用例 → 打回。
- 用「截断到路径分隔符后找 `@`」或「整串 rsplit('@')」实现遮蔽 → 打回
  （两种都是 PM-006 修复前的缺陷形态）。
- 遮蔽实现把路径中的 `@` 一并替换 → 打回（#3265 回退）。

## 不覆盖什么

- 不覆盖非 URL 的凭据来源（header、cookie、配置文件）：那些走各自的
  持久化与展示契约。
- 不规定脱敏后的展示格式（保留哪些字符、如何打码）：沿用
  `src/boss_agent_cli/output.py` 既有口径。
- 不覆盖测试内构造的合成 URL 断言：测试数据不是泄漏面。

## 例外与批准人

内部诊断通道如需展示完整 URL（当前不允许），需要维护者批准并确认不落盘、
不进错误信封；例外不得成为默认。

## 正误示例

正例：
[`src/boss_agent_cli/output.py`](../../src/boss_agent_cli/output.py) 的
`_redact_url_userinfo` 及其配套 `_HOST_AFTER_USERINFO` /
`_LOOSE_HOST_AFTER_USERINFO` 主机形态表与 `_loose_host_after_userinfo_matches`
校验 —— bracketed IPv6（含 zone-id 与 IPv4 映射）、IDNA authority 判定、
路径 `@` 保留都在同一处收口；守卫用例见
[`tests/test_output.py`](../../tests/test_output.py) 与
[`tests/test_url_userinfo_redaction_3265.py`](../../tests/test_url_userinfo_redaction_3265.py)。

反例（PM-006 修复前形态）：

```python
# 错误一：先截断再找 @ —— https://alice:p/ss@proxy.example/v1 的密码漏出
prefix, _, rest = url.partition("://")
authority = rest.split("/", 1)[0]
if "@" in authority:
    ...
# 错误二：整串取最后一个 @ —— 把路径里的 @ 误判成凭据分隔符
head, sep, tail = url.rpartition("@")
```
