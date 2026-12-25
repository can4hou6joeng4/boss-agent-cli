# PM-003：external eval 单场景重试缺失与盲目重试的分界

- 严重级别：中
- 关联 PR：#3714（提交 cb386163）
- 影响版本：4.2.15 引入 external runner 后首次暴露，4.2.16 修复

## 现象

单个场景一旦遇到瞬态失败（进程启动抖动、偶发超时）即整场景记失败，
重跑整场评估的代价高；而若简单地「失败就重试」，
`contract_error`（输出超限、非 JSON、非法 UTF-8）这类确定性失败会白白
重烧 deadline 预算，把最坏时长放大 M 倍。

## 根因

失败分类缺失：runner 的所有失败都走同一条路，没有区分「再试一次可能
成功」的瞬态失败与「再试也不会变」的确定性失败；同时重试次数没有上界，
盲目重试会与 PM-002 的总预算约束相互放大。

## 修复

`evals/run_eval.py` 引入 `_run_scenario_with_attempts`：

- `--max-attempts` 控制单场景尝试次数：`DEFAULT_EXTERNAL_RUNNER_ATTEMPTS = 1`
  （默认不重试），`MAX_EXTERNAL_RUNNER_ATTEMPTS_LIMIT = 5` 防止调用方用
  过大值放大预算消耗。
- 只重试 `timeout` 与执行层 `OSError` 这类瞬态失败；`contract_error`
  （输出超限 / 非 JSON / 非法 UTF-8）是确定性失败，只运行一次。
- 每次重试前重新检查剩余预算，耗尽即停（与 PM-002 的 deadline 联动）。
- 耗尽尝试后的诊断标注 `attempt N of M`，避免报告读起来像只跑了一次。

## 预防

`tests/test_eval_harness.py` 固化守卫：

- `test_external_runner_max_attempts_is_bounded` /
  `test_external_runner_cli_rejects_invalid_max_attempts` 验证次数上界；
- `test_external_runner_default_max_attempts_does_not_retry` 锁默认不重试；
- `test_external_eval_retries_timeout_then_succeeds` /
  `test_external_eval_reports_attempt_count_when_retries_exhausted` 验证
  瞬态重试与尝试计数标注；
- `test_external_eval_does_not_retry_contract_error` /
  `test_external_eval_does_not_retry_oserror_contract_boundary` 验证
  确定性失败不重试；
- `test_external_eval_stops_retrying_when_deadline_exhausted` 验证重试
  受总预算约束。
