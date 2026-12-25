# DP-001：外部进程必须有界——时长、输出、进程树三维收口

- 状态：Accepted（来源 [PM-001](../../postmortem/PM-001-external-runner-unbounded-output.md)、[PM-004](../../postmortem/PM-004-ollama-pull-unbounded.md)）
- 适用范围：仓库内所有 `subprocess` 调用点，尤其是命令执行时间不受本进程控制的路径（外部 CLI、模型下载、runner）。

## 规则

每个外部进程调用点必须同时回答三个问题，缺一不可：

1. **时长上界**：最长跑多久？必须有显式 `timeout`（或等价的 `wait(timeout=...)`），
   且常量命名、有注释说明取值依据。
2. **输出上界**：stdout/stderr 最多缓冲多少字节？要么显式丢弃
   （`subprocess.DEVNULL`），要么有独立排空路径且缓冲有上限（全量或尾部裁剪）。
3. **后代存活上界**：超时/取消后，继承了输出管道的后代如何被回收？POSIX 用
   `start_new_session` + 进程组 `SIGKILL`；Windows 用 `taskkill /T /F` 尽力清理，
   且必须在 docstring 记录「父进程先退出时可能残留孤立后代」的已知限制。

超时后的失败必须以结构化错误收口（错误码 + 诊断 details），不允许裸异常
或无限等待。

## 评审者如何判定

在 diff 里对每个新增/改动的 `subprocess` 调用点检查：

- `subprocess.run(...)` 没有 `timeout=`，且没有注释说明为什么该命令不可能长时运行
  → 打回。
- `capture_output=True`（或 `stderr=PIPE`）但没有任何读取上限/丢弃策略 → 打回。
- 有 `timeout` 但超时路径只 `process.kill()` 直接子进程、没有进程组或 taskkill
  清理 → 打回（这正是 PM-001 的原始缺陷形态）。
- 新增调用点与既有调用点重复实现有界逻辑且口径不一致 → 要求复用或抽公共函数。

## 不覆盖什么

- 不规定 timeout 的具体数值：30 分钟对模型下载合理，对端口探测过长，数值按
  场景定，但必须写出来。
- 不覆盖交互式长会话（浏览器通道等）：那些路径有自己的停止/检查点契约
  （见 ADR 0003 与 `docs/platform-risk.md`），不走本规则的进程组模型。
- 不要求 Windows 达到与 POSIX 相同的回收强度：taskkill 的已知残留限制如实
  记录即可，不因此阻塞合并。

## 例外与批准人

确需无限期等待的调用（不存在）或确实无法给出输出上界的流，须在调用点注释
写明理由，并由维护者在 PR 评审中显式批准；例外不允许只存在于评审对话里。

## 正误示例

正例一（双维度收口 + 结构化错误）：
[`src/boss_agent_cli/commands/ai_local.py`](../../src/boss_agent_cli/commands/ai_local.py)
`_run_ollama_pull` —— `_OLLAMA_PULL_TIMEOUT_SECONDS = 1800`、stderr 尾部裁剪
`_OLLAMA_PULL_STDERR_LIMIT_BYTES = 4096`、独立排空线程带
`_OLLAMA_DRAIN_GRACE_SECONDS` 宽限、超时后 POSIX `os.killpg(process.pid, signal.SIGKILL)`
回收进程组、Windows `taskkill /T /F` 尽力清理，docstring 如实记录已知残留限制。

正例二（同规则的第二调用点，含成功路径不截断约定）：
[`evals/run_eval.py`](../../evals/run_eval.py) `_bounded_run` —— 每流
`MAX_EXTERNAL_RUNNER_OUTPUT_BYTES`（1 MiB）上限、超限抛 `RunnerOutputLimitError`
收口为 `contract_error` 而不是静默截断；`_terminate_process_tree` 统一进程树清理。

反例（PM-001/PM-004 修复前的形态，评审见到即打回）：

```python
# 错误：无 timeout、输出全量缓冲、无进程树清理
completed = subprocess.run(cmd, capture_output=True, text=True)
```
