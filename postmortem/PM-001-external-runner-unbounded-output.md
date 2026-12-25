# PM-001：external eval runner 无界输出与孙进程管道残留

- 严重级别：高
- 关联 PR：#3710（提交 dc32b529）
- 影响版本：4.2.15 引入 external runner 后首次暴露，4.2.16 修复

## 现象

`evals/run_eval.py` 的 external 模式用 `subprocess.run(capture_output=True)`
同步等待 runner：

- runner 派生的孙进程继承 stdout/stderr 管道后，即使直接父进程已退出，
  `subprocess.run` 仍会一直等管道关闭，单场景等待可超界挂起。
- stdout/stderr 全量缓冲进内存，没有上限；runner 输出异常膨胀时内存无界增长。
- 默认实现改用自管读取后，`text=False` 调用方拿到的返回类型与 `subprocess`
  原生 bytes 契约发生漂移的风险出现（解码口径不一致）。

## 根因

`subprocess.run` 的超时只约束父进程，不约束继承了管道句柄的后代；
同步 `communicate()` 在管道未关闭时不受 `timeout` 保护地阻塞在 read 上。
原实现既没有独立读取线程，也没有进程组级的清理，输出体量与后代存活时间
共同构成两个无界维度。

## 修复

`evals/run_eval.py` 落地有界执行（`_bounded_run`）：

- stdout/stderr 各限 `MAX_EXTERNAL_RUNNER_OUTPUT_BYTES = 1 MiB`，超限抛
  `RunnerOutputLimitError`，收口为 `contract_error`，不在成功路径静默截断。
- 独立读取线程排空管道，避免父子互等死锁；读取线程带 `_DRAIN_GRACE_SECONDS`
  宽限上限。
- POSIX 以 `start_new_session` 运行并对进程组 `SIGKILL`（`os.killpg`）回收
  仍持有管道的后代；Windows 退回 `taskkill /T /F` 尽力清理，并在
  docstring 记录父进程先退出时可能残留孤立后代的已知限制。
- `_default_run_command` 保持 `subprocess` 契约：`text=True` 按 UTF-8 解码
  （与场景 JSON 的 `ensure_ascii=False` 一致），`text=False` 原样返回 bytes，
  不跟随系统区域编码。

## 预防

`tests/test_eval_harness.py` 固化守卫：

- `test_default_runner_enforces_stdout_limit` / `test_default_runner_enforces_stderr_limit`
  验证单流超限收口；
- `test_default_runner_limit_does_not_truncate_success` 验证成功路径不静默截断；
- `test_default_runner_timeout_terminates_and_raises` 验证超时终止；
- `test_default_runner_passes_input_to_stdin`、
  `test_default_runner_reclaims_descendant_holding_pipe_after_parent_exit`
  验证输入透传与「父进程退出后孙进程仍持管道」的回收路径；
- `test_default_runner_text_false_returns_bytes` /
  `test_default_runner_decodes_utf8_bytes_to_text` 锁住 bytes/text 契约。

Windows 清理路径另有 #3711（提交 793de63f）补 mock 测试，验证
`taskkill /PID /T /F` 调用参数与失败竞态下 `process.kill()` 兜底。
