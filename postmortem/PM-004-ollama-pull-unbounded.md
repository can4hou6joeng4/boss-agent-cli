# PM-004：`ollama pull` 无超时、stderr 无限增长

- 严重级别：中
- 关联 PR：#3713（提交 2e1148dc）
- 影响版本：4.2.16 修复；此前 `ai local pull` 长期无界

## 现象

`ai local pull` 直接用 `subprocess.run(["ollama", "pull", model],
capture_output=True, text=True)` 同步等待：

- 没有 `timeout`：网络缓慢或代理挂起时命令可无限期等待，用户只能强杀。
- stderr 全量缓冲进内存：大模型下载伴随的进度 / 错误输出没有上限，
  内存占用无界。
- 超时场景下同样存在 PM-001 的管道残留问题：`ollama` 派生的后代若持有
  stderr 管道，等待方无法收口。

## 根因

长时外部进程被当成普通短命令处理：既没有时长上界，也没有输出体量上界，
更没有进程树清理。与 PM-001 是同一类「外部进程三重无界」（时长 / 输出 /
后代存活）在第二个调用点的复现。

## 修复

`src/boss_agent_cli/commands/ai_local.py` 新增 `_run_ollama_pull`：

- `_OLLAMA_PULL_TIMEOUT_SECONDS = 1800`（30 分钟）：超时后终止整棵进程树，
  返回结构化 `LOCAL_MODEL_PULL_FAILED`（`recoverable=True`，附
  `timeout_seconds` 与 `process_terminated` 诊断）。
- stderr 仅保留尾部 `_OLLAMA_PULL_STDERR_LIMIT_BYTES = 4096` 字节用于诊断
  （独立排空线程，超限即裁掉头部）。
- POSIX 用 `start_new_session` + 进程组 `SIGKILL` 回收后代；Windows 用
  `taskkill /T /F` 尽力清理，docstring 记录与 `evals/run_eval.py` 相同的
  已知残留限制；排空线程带 `_OLLAMA_DRAIN_GRACE_SECONDS = 5.0` 宽限。

## 预防

`tests/test_ai_local.py` 固化守卫：

- `test_ai_local_pull_bounds_stderr_and_sets_timeout` 验证超时参数与
  stderr 尾部裁剪；
- `test_ai_local_pull_timeout_kills_process_and_returns_structured_error`
  验证超时终止与结构化错误码；
- `test_ai_local_pull_timeout_terminates_descendant_holding_stderr`
  验证持有 stderr 管道的后代被回收。
