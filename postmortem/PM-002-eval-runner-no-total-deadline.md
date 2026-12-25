# PM-002：external eval 无总 deadline，13 场景最坏挂起 3+ 小时

- 严重级别：高
- 关联 PR：#3712（提交 889b7b92）
- 影响版本：4.2.15 引入 external runner 后首次暴露，4.2.16 修复

## 现象

external 模式只有单场景 `--timeout`（上限 900 秒），整次评估没有外层预算：
13 个场景全部挂满超时的最坏情况是 13 × 900 秒 ≈ 3.25 小时，期间调用方
（CI 或人工）看不到任何总约束，只能干等。

## 根因

单场景超时是「每次尝试」的上界，不是「整次运行」的上界。逐场景累加的
最坏时长从未被任何常量或参数约束，场景数与超时上限相乘后超出所有现实
使用场景的可接受等待。

## 修复

`evals/run_eval.py` 增加总预算：

- `DEFAULT_EXTERNAL_EVAL_DEADLINE_SECONDS = 3600`，
  `MAX_EXTERNAL_EVAL_DEADLINE_SECONDS = 13 * MAX_EXTERNAL_RUNNER_TIMEOUT_SECONDS`
  （11700 秒，即 13 场景 × 900 秒的诚实上限）。
- 每轮循环用 `time.monotonic()` 计算剩余预算；耗尽后未运行的场景直接记为
  `deadline_exceeded` 并计入失败，不再启动 runner。
- 总预算优先于单场景 `--timeout`：最后一个场景也只使用剩余预算
  （`min(timeout, max(1, remaining))`）。
- CLI 增加 `--deadline` 参数；`deadline_seconds=None` 表示显式不限总预算。

## 预防

`tests/test_eval_harness.py` 固化守卫：

- `test_external_runner_deadline_is_bounded`（参数化）验证总预算生效；
- `test_external_runner_cli_rejects_invalid_deadline` 验证非法入参被拒；
- `test_external_eval_deadline_marks_remaining_scenarios_and_clamps_timeout`
  验证预算耗尽后剩余场景标记 `deadline_exceeded` 且末场景 timeout 被裁剪；
- `test_external_eval_without_deadline_keeps_full_scenario_timeout` 验证
  显式关闭总预算时不误伤单场景超时。
