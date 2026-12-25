# DP-004：打开不可信路径前先做文件类型预检

- 状态：Accepted（来源 [PM-006](../../postmortem/PM-006-redirect-redaction-symlink-batch.md)、[PM-006 DevToolsActivePort 部分](../../postmortem/PM-006-redirect-redaction-symlink-batch.md)）
- 适用范围：所有「路径来自环境变量、用户目录扫描、配置或平台数据」的读取点；发布脚本对回执/约束文件的读取。

## 规则

1. **读取前用 `lstat` 判类型**：目标必须是普通文件（`stat.S_ISREG`）才允许
   `open`/`read_text`。FIFO、设备文件、目录、悬空链接一律跳过或拒绝，绝不尝试打开。
2. **用 `lstat` 而不是 `stat`**：符号链接本身不是普通文件时应拒绝（发布回执
   场景），或按链接目标再判（探测候选场景）——选哪种口径要在函数 docstring
   写明，且与同目录既有实现一致。
3. **`exists()` 不能替代预检**：`Path.exists()` 会把权限等元数据错误吞成
   「不存在」；预检失败与读取失败要能区分，读取失败记录到诊断通道而不是
   被 `except Exception: continue` 静默吞掉。
4. **探测型读取允许降级，但要留痕**：自动探测链上的单个候选失败可以跳过
   （不打断整条通道），但必须 `logger.debug` 留痕；门禁型读取（发布回执）
   必须硬拒绝。

## 评审者如何判定

- 新增 `read_text()` / `open()` / `json.load(open(...))` 的路径未经
  `lstat` + `S_ISREG` 预检 → 打回。
- 用 `Path.exists()` 作为「可以打开」的判据 → 打回。
- 探测循环里 `except Exception: continue` 吞掉权限错误且无日志 → 打回。
- 发布/门禁路径允许符号链接指向仓库外文件 → 直接拒绝合并（安全边界）。

## 不覆盖什么

- 不覆盖本进程自己写入、路径完全受控的临时文件。
- 不规定目录型状态文件（SQLite 等）的打开策略：那些走各自 store 层的
  既有契约（`cache/store.py`、`resume/store.py` 已有 `S_ISREG` 口径）。
- 不要求对 Windows 特殊文件类型做额外处理：`path_mode` 的统一口径已覆盖。

## 例外与批准人

确需读取命名管道/设备（当前不存在）的路径需要维护者批准并写明阻塞风险
与打断机制；例外不得进入探测链。

## 正误示例

正例一（探测型，降级 + 留痕）：
[`src/boss_agent_cli/api/browser_client.py`](../../src/boss_agent_cli/api/browser_client.py)
`_read_devtools_active_port` —— 用
[`src/boss_agent_cli/services/json_files.py`](../../src/boss_agent_cli/services/json_files.py)
的 `path_mode`（内部 `lstat`，NUL 路径 ValueError 归一为 OSError）预检，
`mode is None or not stat.S_ISREG(mode)` 跳过候选；权限/读取错误
`logger.debug` 留痕后跳过，不再表现为无声的「没有端口文件」。

正例二（门禁型，硬拒绝符号链接）：
[`scripts/release_receipt.py`](../../scripts/release_receipt.py) ——
`stat.S_ISREG(receipt_path.lstat().st_mode)` 不满足即拒绝；
[`scripts/build_accepted_dist.sh`](../../scripts/build_accepted_dist.sh)
对构建约束文件做同款检查后才调用 `uv build`。

反例（修复前形态）：

```python
# 错误：FIFO/设备直接 open 会永久阻塞，且不在 stop 检查点内
if port_file.exists():
    lines = port_file.read_text().splitlines()
```
