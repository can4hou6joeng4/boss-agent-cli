# 自由文本脱敏按小写转大写补键边界

Status: implemented

- 来源：Issue #2231、Issue #2232、PR #2233（2026-11-20）
- 相关代码：`src/boss_agent_cli/output.py` 的 `_ASCII_KEY_BOUNDARY` 与 `_SENSITIVE_KEY_PARTS`
- 相关测试：`tests/test_audit_batch79_2231_2232.py`

## 决策

自由文本脱敏的凭据键边界从「键前必须是非 ASCII 字母数字」放宽为「非字母数字，**或**
一处小写→大写转折」：`(?:(?<![A-Za-z0-9])|(?-i:(?<=[a-z])(?=[A-Z])))`。同时把 `passwd`
补进凭据关键字集合。结构化 dict 路径按小写键名匹配，本来就覆盖 camelCase，本次只补文本路径。

## 理由与权衡

camelCase 键（`accessToken` / `refreshToken` / `clientSecret`）里关键字前是小写字母，
旧边界不成立，整段凭据明文进入 `error.message`、`recovery_action` 以及 MCP 子进程失败
信息（Issue #2231）。`passwd` 则根本不在关键字集合里，文本与结构化两条路径一起漏（#2232）。

只加转折边界、不改成「关键字出现在文本里就脱敏」，是因为后者会把 `token_expires_in=3600`、
`max_tokens=512` 这类普通配置名一起抹成 `[REDACTED]`，排障信息跟着丢失。转折边界能精确
落在 camelCase 的关键字起点上。

`(?-i:)` 是必须的内联限定：整条模式带 `re.IGNORECASE`，不关掉的比较会把任意两个字母都
当成转折，等于取消边界。

被放弃的收益：只认小写→大写一种转折，`Access_Token` 这类混合大小写加下划线的写法仍会漏。
这类键名在平台响应里没有观察到，用已知的边界换更少的误伤。

## 影响与推翻条件

- 键名原样回填，脱敏后仍是可读的 `accessToken=[REDACTED]`，不做整段抹除。
- 若后续要覆盖混合大小写键名，先补测试证明不会误伤配置名，再放宽边界；不要直接删边界。
- 新增关键字（如再来一个密码类同义词）同时改文本正则与 `_SENSITIVE_KEY_PARTS`，两条路径
  的口径必须一致。
