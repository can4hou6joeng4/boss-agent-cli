# DP-002：总预算优先于单步预算，重试不放大等待

- 状态：Accepted（来源 [PM-002](../../postmortem/PM-002-eval-runner-no-total-deadline.md)、[PM-003](../../postmortem/PM-003-eval-single-scenario-retry.md)）
- 适用范围：所有「循环执行 N 个单元、每个单元有独立超时」的执行器（eval runner、批处理、向导多步流程）。

## 规则

1. **必须有整次运行的总预算**（deadline）。单步 timeout 是「每次尝试」的上界，
   不是「整次运行」的上界；N 个单元 × 单步上界的乘积不允许超过总预算。
2. **总预算优先于单步预算**：最后一个单元也按剩余预算裁剪
   （`min(step_timeout, max(1, remaining))`），按秒粒度保留至少 1 秒的最小执行窗口。
3. **预算耗尽即收口**：未运行的单元直接记为结构化的 `deadline_exceeded` 类
   结果并计入失败，不再启动新工作；不允许静默跳过。
4. **重试受总预算约束且不重烧确定性失败**：只重试瞬态失败（timeout、执行层
   OSError）；契约类确定性失败（输出超限、非 JSON、非法编码）只运行一次；
   每次重试前重新检查剩余预算。重试次数必须有默认关闭的保守默认值与硬上限。
5. 显式关闭总预算（如 `deadline=None`）必须是参数级的显式选择，并在文档写明，
   不允许「忘记传导致无界」的隐式状态。

## 评审者如何判定

- 新增循环执行器没有总预算常量/参数 → 打回，要求按 PM-002 模式补齐。
- 有总预算但单元 timeout 未做 `min(timeout, remaining)` 裁剪 → 打回。
- 预算耗尽路径返回 None/静默 continue/抛裸异常而非结构化结果 → 打回。
- 重试逻辑对 `contract_error` 类确定性失败也重试 → 打回（白烧预算，PM-003 根因）。
- 重试次数默认值 > 1 或无硬上限 → 打回；默认不重试是安全默认。

## 不覆盖什么

- 不规定总预算数值：3600 秒默认与「场景数 × 单步上限」的诚实上限按执行器定。
- 不覆盖单步内部的等待模型（DP-001 负责）。
- 不强制所有执行器暴露 CLI 参数：内部 API 可以有参数默认值而不进 CLI，
  但默认值必须是保守值。

## 例外与批准人

确实需要不限总预算的入口（如 API 参数显式传 `deadline_seconds=None`）保留显式关闭通道；
新增此类通道需要维护者批准，并在参数帮助/文档中写明「显式关闭，自担时长」。

## 正误示例

正例：[`evals/run_eval.py`](../../evals/run_eval.py) ——
`DEFAULT_EXTERNAL_EVAL_DEADLINE_SECONDS = 3600`、
`MAX_EXTERNAL_EVAL_DEADLINE_SECONDS = 13 * MAX_EXTERNAL_RUNNER_TIMEOUT_SECONDS`
（诚实上限）；`_run_scenario_with_attempts` 每轮用 `time.monotonic()` 计算
remaining，耗尽记 `deadline_exceeded`；单元 timeout 取
`min(timeout_seconds, max(1, int(remaining)))`；`_run_scenario_with_attempts`
只重试 `subprocess.TimeoutExpired` 与 `OSError`，`RunnerOutputLimitError` /
`UnicodeDecodeError` 直接收口 `contract_error`；
`DEFAULT_EXTERNAL_RUNNER_ATTEMPTS = 1`（默认不重试）、
`MAX_EXTERNAL_RUNNER_ATTEMPTS_LIMIT = 5`（硬上限）；耗尽尝试的诊断标注
`attempt N of M`。

反例（PM-002 修复前形态）：

```python
# 错误：只有单场景 timeout，13 场景最坏挂起 3+ 小时，无总约束
for scenario in scenarios:
    run_command(cmd, timeout=900)
```
