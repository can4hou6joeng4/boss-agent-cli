# hr collect 写派发后限流按结果未知收口

Status: implemented

- 来源：Issue #3573、PR #3580（2026-12-23）；上游口径来自 PR #3541（4.2.2）
- 相关代码：`src/boss_agent_cli/commands/recruiter/collect.py` 的 `_emit_collect_unconfirmed`
- 相关测试：`tests/test_hr_collect.py`、`tests/test_write_dispatch_rate_limit_unconfirmed.py`

## 决策

`hr collect` 在写请求已派发后拿到 `RATE_LIMITED`（HTTP 429 / 业务码 9）时，不再交给统一
错误出口，改走 `_emit_collect_unconfirmed`：返回 `ACTION_UNCONFIRMED`，details 里
`collected=None`、`outcome_unknown=true`、`replay_safe=false`，指引先到官方页核对收藏星标。

## 理由与权衡

`RATE_LIMITED` 语义上可重试，但收藏请求已经发出去了。把它交给统一错误出口，Agent 拿到的
就是「等待后重试」，照语义重放即重复写入（Issue #3573）。传输层在 PR #3541 已按同一口径
收口（`api/_base_client.py` 给写派发响应挂 `__cli_error_code__=ACTION_UNCONFIRMED`），
本次是把命令层漏掉的一个分支补齐。

考虑过在命令层直接把 `RATE_LIMITED` 映射成不可重试，但 `RATE_LIMITED` 在读路径（预检、
只读读取）确实可重试，全局改语义会连只读一起收死。按「请求是否可能已生效」分流，而不是
按错误码分流，是这次选定的口径。

被放弃的收益：无法证明收藏是否生效时不给确定答案。调用方拿到的是 `collected=null` 而不是
`false`，需要人工去官方页核对；这是「不谎报状态」换来的代价。

## 影响与推翻条件

- 该分支只覆盖 `parse_error` 明确返回 `RATE_LIMITED` 的情形。`ACCOUNT_RISK` /
  `ENVIRONMENT_RISK` / `UNKNOWN` 走同一段的 details 补标路径，语义同为结果未知。
- 新增写命令时按同一判据分流：请求可能已生效 → 结果未知；能证明未发出
  （`candidate_action_provably_unsent`）→ 按原错误码。
- 若平台后续在限流响应里给出确定性的「未执行」标记，可改为按标记判定，而不是按错误码。
