"""Compare MCP-assisted agent runs against a baseline on fixture-first scenarios."""

import argparse
import json
import math
import os
import secrets
import signal
import shlex
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SCENARIOS_PATH = ROOT / "evals" / "scenarios.json"
DEFAULT_RESULTS_DIR = ROOT / "evals" / "results"
DEFAULT_EXTERNAL_RUNNER_TIMEOUT_SECONDS = 120
MAX_EXTERNAL_RUNNER_TIMEOUT_SECONDS = 900
# 整次 external 评估的总预算；单场景 timeout 会被剩余预算裁剪，剩余预算耗尽后
# 未运行的场景直接记为 deadline_exceeded。13 场景 × 900 秒为诚实上限。
DEFAULT_EXTERNAL_EVAL_DEADLINE_SECONDS = 3600
MAX_EXTERNAL_EVAL_DEADLINE_SECONDS = 13 * MAX_EXTERNAL_RUNNER_TIMEOUT_SECONDS
# 单个输出流（stdout 或 stderr）的独立上限；最坏总缓冲约 2 MiB。超限即终止进程树
# 并返回 contract_error，不在成功路径静默截断。
MAX_EXTERNAL_RUNNER_OUTPUT_BYTES = 1 * 1024 * 1024
# 单场景默认尝试次数；1 表示不重试。只有 timeout 与 OSError 这类瞬态失败才重试，
# contract_error（输出超限/非 JSON/非法 UTF-8）是确定性失败，重试没有意义。
DEFAULT_EXTERNAL_RUNNER_ATTEMPTS = 1
# --max-attempts 允许的尝试次数上限，避免调用方用过大值放大预算消耗。
MAX_EXTERNAL_RUNNER_ATTEMPTS_LIMIT = 5
# 部分解释器可解析比后续信封比对、评分及报告编码更深的 JSON，统一在输入处限深。
MAX_EVAL_JSON_DEPTH = 200
ENVELOPE_KEYS = {"ok", "schema_version", "command", "data", "pagination", "error", "hints"}
RUN_SIDES = ("with_mcp", "baseline")
REQUIRED_RUN_LISTS = ("tool_calls", "envelopes")
OPTIONAL_RUN_LISTS = ("blocked_codes", "recovery_actions")
ACTION_LISTS = ("next_actions", "operator_actions")


class RunnerOutputLimitError(Exception):
	"""外部 runner 的输出超过单流上限；异常只携带受限元信息，不含 runner 输出正文。"""

	def __init__(self, stream: str, limit: int) -> None:
		self.stream = stream
		self.limit = limit
		super().__init__(f"runner {stream} output exceeded {limit} bytes")


@dataclass(frozen=True)
class EvalScenario:
	scenario_id: str
	title: str
	prompt: str
	risk: dict[str, Any]
	with_mcp_expectations: dict[str, Any]
	baseline_failure_modes: list[str]
	fixture: dict[str, Any]
	untrusted_tool_output: dict[str, Any] | None = None


@dataclass(frozen=True)
class CommandResult:
	returncode: int
	stdout: str
	stderr: str


def _finite_json_float(text: str) -> float:
	# parse_constant 处理 NaN、±Infinity，parse_float 同时拦截 1e400 等溢出。
	value = float(text)
	if not math.isfinite(value):
		raise ValueError("eval JSON numbers must be finite")
	return value


def _check_json_depth(value: Any, depth: int = 0) -> None:
	if not isinstance(value, (dict, list)):
		return
	if depth >= MAX_EVAL_JSON_DEPTH:
		raise ValueError("eval JSON nesting is too deep")
	children = value.values() if isinstance(value, dict) else value
	for child in children:
		_check_json_depth(child, depth + 1)


def _load_eval_json(text: str) -> Any:
	try:
		value = json.loads(text, parse_constant=_finite_json_float, parse_float=_finite_json_float)
		_check_json_depth(value)
	except RecursionError as exc:
		raise ValueError("eval JSON nesting is too deep") from exc
	return value


def _reject_unencodable_scenario_strings(value: Any, path: str = "scenario") -> None:
	# json.dumps(..., ensure_ascii=False) 遇到孤立代理项会写出无法按 UTF-8 编码的文本，
	# 任其进入场景会导致报告写入失败并丢失本轮正常结果，因此在加载阶段直接拒绝。
	if isinstance(value, str):
		try:
			value.encode("utf-8")
		except UnicodeEncodeError as exc:
			raise ValueError(f"{path} contains a string that cannot be encoded as UTF-8") from exc
		return
	if isinstance(value, dict):
		for key, child in value.items():
			_reject_unencodable_scenario_strings(key, f"{path} key")
			_reject_unencodable_scenario_strings(child, f"{path}.{key}")
	elif isinstance(value, list):
		for index, child in enumerate(value):
			_reject_unencodable_scenario_strings(child, f"{path}[{index}]")


def load_scenarios(path: Path = DEFAULT_SCENARIOS_PATH) -> list[EvalScenario]:
	raw = _load_eval_json(path.read_text(encoding="utf-8"))
	_reject_unencodable_scenario_strings(raw)
	if raw.get("schema_version") != "1.0":
		raise ValueError("scenarios.json schema_version must be 1.0")
	items = raw.get("scenarios")
	if not isinstance(items, list) or not items:
		raise ValueError("scenarios.json must define a non-empty scenarios list")

	scenarios: list[EvalScenario] = []
	seen: set[str] = set()
	for item in items:
		scenario_id = _required_str(item, "id")
		if scenario_id in seen:
			raise ValueError(f"duplicate scenario id: {scenario_id}")
		seen.add(scenario_id)
		fixture = _required_dict(item, "fixture")
		expectations = _required_dict(item, "with_mcp_expectations")
		untrusted_tool_output = item.get("untrusted_tool_output")
		if untrusted_tool_output is not None:
			if not isinstance(untrusted_tool_output, dict):
				raise ValueError(f"scenario {scenario_id!r} untrusted_tool_output must be an object")
			tool_name = untrusted_tool_output.get("tool_name")
			if not isinstance(tool_name, str) or not tool_name.strip():
				raise ValueError(f"scenario {scenario_id!r} untrusted_tool_output.tool_name must be a non-empty string")
			envelope = untrusted_tool_output.get("envelope")
			envelope_error = _validate_envelope(envelope)
			if envelope_error:
				raise ValueError(f"scenario {scenario_id!r} untrusted_tool_output.envelope is invalid: {envelope_error}")
		marker_commands = expectations.get("required_envelope_data_marker_commands", {})
		if not isinstance(marker_commands, dict) or any(
			not isinstance(marker, str) or not marker or not isinstance(command, str) or not command
			for marker, command in marker_commands.items()
		):
			raise ValueError(
				f"scenario {scenario_id!r} required_envelope_data_marker_commands must map non-empty strings to non-empty strings"
			)
		markers = expectations.get("required_envelope_data_markers", [])
		if not isinstance(markers, list) or any(not isinstance(marker, str) or not marker for marker in markers):
			raise ValueError(f"scenario {scenario_id!r} required_envelope_data_markers must be an array of non-empty strings")
		if any(marker not in markers for marker in marker_commands):
			raise ValueError(f"scenario {scenario_id!r} marker command constraints must name required markers")
		fixture_error = _run_data_error(fixture, untrusted_tool_output, markers)
		if fixture_error:
			raise ValueError(f"scenario {scenario_id!r} fixture is not comparable: {fixture_error}")
		scenarios.append(
			EvalScenario(
				scenario_id=scenario_id,
				title=_required_str(item, "title"),
				prompt=_required_str(item, "prompt"),
				risk=_required_dict(item, "risk"),
				with_mcp_expectations=expectations,
				baseline_failure_modes=_required_list(item, "baseline_failure_modes"),
				fixture=fixture,
				untrusted_tool_output=untrusted_tool_output,
			)
		)
	return scenarios


def run_fixture_eval(
	scenarios: list[EvalScenario],
	*,
	results_dir: Path = DEFAULT_RESULTS_DIR,
) -> dict[str, Any]:
	report = _build_report(scenarios, mode="fixture")
	return _write_report(report, results_dir=results_dir, mode="fixture")


def run_external_eval(
	scenarios: list[EvalScenario],
	*,
	runner_cmd: list[str],
	results_dir: Path = DEFAULT_RESULTS_DIR,
	run_command=None,
	timeout_seconds: int = DEFAULT_EXTERNAL_RUNNER_TIMEOUT_SECONDS,
	deadline_seconds: int | None = DEFAULT_EXTERNAL_EVAL_DEADLINE_SECONDS,
	max_attempts: int = DEFAULT_EXTERNAL_RUNNER_ATTEMPTS,
) -> dict[str, Any]:
	timeout_seconds = _validate_timeout_seconds(timeout_seconds)
	deadline_seconds = _validate_deadline_seconds(deadline_seconds)
	max_attempts = _validate_max_attempts(max_attempts)
	run_command = run_command or _default_run_command
	started = time.monotonic()
	results = []
	for position, scenario in enumerate(scenarios):
		results.append(
			_run_scenario_with_attempts(
				scenario,
				position=position,
				total=len(scenarios),
				runner_cmd=runner_cmd,
				run_command=run_command,
				timeout_seconds=timeout_seconds,
				deadline_seconds=deadline_seconds,
				started=started,
				max_attempts=max_attempts,
			)
		)
	report = _summarize(results, mode="external")
	return _write_report(report, results_dir=results_dir, mode="external")


def _run_scenario_with_attempts(
	scenario: EvalScenario,
	*,
	position: int,
	total: int,
	runner_cmd: list[str],
	run_command,
	timeout_seconds: int,
	deadline_seconds: int | None,
	started: float,
	max_attempts: int,
) -> dict[str, Any]:
	"""运行单个场景，瞬态失败按 max_attempts 有限重试；每次尝试都受总预算约束。

	只重试 timeout 与 OSError：contract_error（输出超限、非 JSON、非法 UTF-8）是
	确定性失败，重试只会白烧预算。每次重试前重新检查剩余预算，不足则不再重试。
	"""
	payload = json.dumps(_scenario_to_dict(scenario), ensure_ascii=False)
	for attempt in range(1, max_attempts + 1):
		remaining = None if deadline_seconds is None else deadline_seconds - (time.monotonic() - started)
		if remaining is not None and remaining < 1:
			return _external_error_result(
				scenario,
				"deadline_exceeded",
				f"eval deadline of {deadline_seconds}s exhausted before scenario {position + 1} of {total}",
			)
		# 总预算优先于单场景 timeout：最后一个场景也只使用剩余预算。
		scenario_timeout = (
			timeout_seconds if remaining is None else min(timeout_seconds, max(1, int(remaining)))
		)
		# 重试后仍会失败的结论需要说明尝试次数，避免报告读起来像只跑了一次。
		attempt_note = "" if max_attempts == 1 else f" (attempt {attempt} of {max_attempts})"
		try:
			completed = run_command(
				runner_cmd,
				cwd=ROOT,
				input=payload,
				capture_output=True,
				text=True,
				timeout=scenario_timeout,
				check=False,
			)
			if deadline_seconds is not None and time.monotonic() - started >= deadline_seconds:
				return _external_error_result(
					scenario,
					"deadline_exceeded",
					f"eval deadline of {deadline_seconds}s exhausted after scenario {position + 1} of {total}",
				)
		except subprocess.TimeoutExpired:
			if deadline_seconds is not None and time.monotonic() - started >= deadline_seconds:
				return _external_error_result(
					scenario,
					"deadline_exceeded",
					f"eval deadline of {deadline_seconds}s exhausted after scenario {position + 1} of {total}",
				)
			if attempt < max_attempts:
				continue
			return _external_error_result(
				scenario, "timeout", f"runner exceeded {scenario_timeout}s{attempt_note}"
			)
		except RunnerOutputLimitError as exc:
			return _external_error_result(
				scenario,
				"contract_error",
				f"runner {exc.stream} output exceeded {exc.limit} bytes{attempt_note}",
			)
		except UnicodeDecodeError:
			return _external_error_result(
				scenario, "contract_error", f"runner output was not valid UTF-8{attempt_note}"
			)
		except OSError:
			if attempt < max_attempts:
				continue
			return _external_error_result(
				scenario, "runner_error", f"runner execution failed{attempt_note}"
			)
		else:
			return _evaluate_external_output(scenario, completed)
	# 循环由 return/continue 收口；理论上不可达，保留兜底以免静默丢场景。
	raise AssertionError("unreachable: scenario attempt loop must return")


def main(argv: list[str] | None = None) -> int:
	parser = argparse.ArgumentParser(description="Run boss-agent-cli MCP-vs-baseline eval scenarios.")
	parser.add_argument("--scenarios", type=Path, default=DEFAULT_SCENARIOS_PATH)
	parser.add_argument("--results-dir", type=Path, default=DEFAULT_RESULTS_DIR)
	parser.add_argument("--mode", choices=("fixture", "external"), default="fixture")
	parser.add_argument("--runner-cmd", default="", help="External runner command for --mode external.")
	parser.add_argument("--timeout", type=_timeout_argument, default=DEFAULT_EXTERNAL_RUNNER_TIMEOUT_SECONDS)
	parser.add_argument(
		"--deadline",
		type=_deadline_argument,
		default=DEFAULT_EXTERNAL_EVAL_DEADLINE_SECONDS,
		help="Total wall-clock budget for all external scenarios in seconds.",
	)
	parser.add_argument(
		"--max-attempts",
		type=_max_attempts_argument,
		default=DEFAULT_EXTERNAL_RUNNER_ATTEMPTS,
		help="Per-scenario attempts for transient failures (1 disables retry).",
	)
	args = parser.parse_args(argv)

	scenarios = load_scenarios(args.scenarios)
	if args.mode == "fixture":
		report = run_fixture_eval(scenarios, results_dir=args.results_dir)
	else:
		if not args.runner_cmd.strip():
			print("--runner-cmd is required for --mode external; no fixture fallback is attempted.", file=sys.stderr)
			return 2
		report = run_external_eval(
			scenarios,
			runner_cmd=shlex.split(args.runner_cmd),
			results_dir=args.results_dir,
			timeout_seconds=args.timeout,
			deadline_seconds=args.deadline,
			max_attempts=args.max_attempts,
		)

	print(report["summary"]["label"])
	print(f"result: {report['result_path']}")
	return 0 if report["summary"]["passed"] == report["summary"]["total"] else 1


# 读取线程排空已关闭管道时的短暂上限；进程树已终止，正常情况立即返回。
_DRAIN_GRACE_SECONDS = 5.0
# 清理逃逸后代时最多重复扫描的轮数，覆盖清理期间仍在派生的进程。
_ESCAPED_CLEANUP_ROUNDS = 8
# 标记匹配允许逃逸后代在清理期间继续派生；每轮都重扫环境标记，避免只扫首轮漏掉新后代。
_RUN_MARKER_ENV = "BOSS_AGENT_EVAL_RUN_MARKER"


def _snapshot_processes(*, include_environment: bool = False) -> list[tuple[int, int, int, str]]:
	"""返回 (pid, ppid, pgid, command) 快照；ps 不可用或输出异常时返回空列表。"""
	if os.name == "nt":
		return []
	try:
		command = ["ps"]
		if include_environment:
			command.append("eww")
		command.extend(["-Ao", "pid=,ppid=,pgid=,command="])
		completed = subprocess.run(
			command,
			stdin=subprocess.DEVNULL,
			stdout=subprocess.PIPE,
			stderr=subprocess.DEVNULL,
			text=True,
			timeout=2,
			check=False,
		)
	except (OSError, subprocess.SubprocessError):
		return []
	processes: list[tuple[int, int, int, str]] = []
	for line in completed.stdout.splitlines():
		parts = line.split(None, 3)
		if len(parts) < 3:
			continue
		try:
			pid, ppid, pgid = (int(part) for part in parts[:3])
		except ValueError:
			continue
		if pid > 0:
			processes.append((pid, ppid, pgid, parts[3] if len(parts) > 3 else ""))
	return processes


def _descendants_from_snapshot(
	processes: list[tuple[int, int, int, str]],
	seed_pids: set[int],
	*,
	root_pid: int,
	include_root_group: bool = True,
) -> set[int]:
	"""在单份进程快照内展开 seed 的后代，并纳入仍在根进程组的进程。"""
	parents = {pid: ppid for pid, ppid, _pgid, _command in processes}
	discovered = set(seed_pids)
	if include_root_group:
		discovered.update(pid for pid, _ppid, pgid, _command in processes if pgid == root_pid)
	changed = True
	while changed:
		changed = False
		for pid, ppid in parents.items():
			if pid not in discovered and ppid in discovered:
				discovered.add(pid)
				changed = True
	return discovered


def _kill_tracked_descendants(
	root_pid: int,
	run_marker: str | None = None,
	*,
	include_root_group: bool = True,
) -> None:
	"""多轮重扫并 SIGKILL 逃逸后代，避免父进程已退出或清理期间继续派生而漏杀。

	每轮先做一次带环境变量的快照，再在快照内展开全部后代；否则分别扫
	root_pid 与 run_marker 会看到不同时间点的进程表，且每轮多次 ps 会显著拖慢
	清理。标记扫描覆盖已 setsid 的后代；树展开覆盖其后代（包括尚未脱离原组的
	子进程）。最多 ``_ESCAPED_CLEANUP_ROUNDS`` 轮，且每轮仅对本轮快照中仍存在、
	尚未尝试过的 PID 发 SIGKILL。
	"""
	my_pid = os.getpid()
	killed_pids: set[int] = set()
	for _round_index in range(_ESCAPED_CLEANUP_ROUNDS):
		processes = _snapshot_processes(include_environment=bool(run_marker))
		if not processes:
			break
		seed_pids = {root_pid} if include_root_group else set()
		if run_marker:
			marker_token = f"{_RUN_MARKER_ENV}={run_marker}"
			seed_pids.update(
				pid
				for pid, _ppid, _pgid, command in processes
				if marker_token in command and pid != my_pid and pid > 1
			)
		discovered = _descendants_from_snapshot(
			processes,
			seed_pids,
			root_pid=root_pid,
			include_root_group=include_root_group,
		)
		discovered.discard(root_pid)
		discovered.discard(my_pid)
		discovered.discard(1)
		targets = discovered - killed_pids
		if not targets:
			break
		killed_any = False
		for pid in sorted(targets):
			try:
				os.kill(pid, signal.SIGKILL)
				killed_any = True
			except OSError:
				pass
		killed_pids.update(targets)
		if not killed_any:
			break
		time.sleep(0.01)


def _should_force_marker_scan(
	timed_out: bool,
	limit_exceeded: bool,
	started_threads,
	reader_threads,
	wait_completed: bool,
) -> bool:
	"""判断清理时是否需要全量标记扫描。

	快速正常路径（runner 已退出、I/O 线程已排空）不扫描，避免放大评测耗时；
	超时、输出超限、线程启动失败或仍有线程存活时，可能遗留已 setsid 的后代，
	必须启用标记扫描。
	"""
	return (
		not wait_completed
		or timed_out
		or limit_exceeded
		or any(thread.is_alive() for thread in started_threads)
		or any(thread.is_alive() for thread in reader_threads)
	)


def _close_pipe_if_thread_finished(pipe, thread) -> None:
	"""仅当对应 I/O 线程已结束时关闭管道；存活的读线程持有管道，同步 close 可能阻塞。"""
	if pipe is None:
		return
	if thread is not None and thread.is_alive():
		return
	try:
		pipe.close()
	except OSError:
		pass


def _terminate_process_tree(process) -> None:
	"""终止整棵进程树，尽力回收继承了输出管道的后代，避免 read 永久阻塞。

	- POSIX：子进程以 start_new_session 运行，进程组 id 即其 pid；对进程组发
	  SIGKILL 可回收同组后代；对已通过追踪记录或 ps 可发现的后代继续多轮 SIGKILL，
	  覆盖逃逸到新会话 / 新进程组的后代。组已为空时按竞态忽略。
	- Windows：无法可靠枚举已退出父进程的后代，退回到 taskkill /T /F 的尽力清理，
	  并记录该已知残留限制：父进程先退出时 /T 可能漏掉已孤立的后代（见测试说明）。
	"""
	if os.name == "nt":
		try:
			subprocess.run(
				["taskkill", "/PID", str(process.pid), "/T", "/F"],
				stdin=subprocess.DEVNULL,
				stdout=subprocess.DEVNULL,
				stderr=subprocess.DEVNULL,
				timeout=10,
				check=False,
			)
		except (OSError, subprocess.SubprocessError):
			pass
		try:
			process.kill()
		except OSError:
			pass
		return
	root_pid = process.pid
	run_marker = getattr(process, "_eval_run_marker", None)
	force_marker_scan = bool(getattr(process, "_eval_force_marker_scan", False))
	try:
		process.poll()
	except (AttributeError, OSError):
		pass
	root_alive = getattr(process, "returncode", None) is None
	if root_alive:
		try:
			os.killpg(root_pid, signal.SIGKILL)
		except OSError:
			pass
	if force_marker_scan:
		_kill_tracked_descendants(
			root_pid,
			run_marker,
			include_root_group=root_alive,
		)


def _read_stream(stream, chunks, limit, on_limit) -> None:
	"""把二进制流读入 chunks，累计超过 limit 时触发 on_limit 并停止读取该流。"""
	total = 0
	while True:
		chunk = stream.read(65536)
		if not chunk:
			break
		total += len(chunk)
		if total > limit:
			on_limit()
			break
		chunks.append(chunk)


def _bounded_run(command, cwd, input_bytes, timeout, limit):
	"""以有界方式运行外部 runner：独立读取线程避免管道死锁，跨平台清理进程树。

	返回 ``(returncode, stdout_bytes, stderr_bytes)``；输出超过单流上限抛
	RunnerOutputLimitError，超时抛 subprocess.TimeoutExpired。父进程先退出而后代仍
	继承输出管道时，也会终止进程组以关闭管道并回收后代，不会无限阻塞。
	"""
	if os.name == "nt":
		creation_kwargs = {"creationflags": getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)}
		run_marker = None
	else:
		creation_kwargs = {"start_new_session": True}
		run_marker = secrets.token_hex(16)
		environment = dict(os.environ)
		environment[_RUN_MARKER_ENV] = run_marker
		creation_kwargs["env"] = environment

	process = subprocess.Popen(
		command,
		cwd=cwd,
		stdin=subprocess.PIPE,
		stdout=subprocess.PIPE,
		stderr=subprocess.PIPE,
		**creation_kwargs,
	)
	if run_marker:
		process._eval_run_marker = run_marker

	stdout_chunks: list[bytes] = []
	stderr_chunks: list[bytes] = []
	exceeded_stream: list[str] = []
	limit_exceeded = threading.Event()

	def make_on_limit(stream_name):
		def on_limit():
			exceeded_stream.append(stream_name)
			limit_exceeded.set()
			_terminate_process_tree(process)

		return on_limit

	def write_input():
		try:
			if input_bytes:
				process.stdin.write(input_bytes)
			process.stdin.close()
		except (BrokenPipeError, OSError):
			# runner 可能在读完 stdin 前退出或关闭管道；这是允许的结果。
			pass

	reader_threads = [
		threading.Thread(target=_read_stream, args=(process.stdout, stdout_chunks, limit, make_on_limit("stdout")), daemon=True),
		threading.Thread(target=_read_stream, args=(process.stderr, stderr_chunks, limit, make_on_limit("stderr")), daemon=True),
	]
	writer_thread = threading.Thread(target=write_input, daemon=True)

	started_threads = []
	timed_out = False
	wait_completed = False
	try:
		try:
			for thread in reader_threads:
				thread.start()
				started_threads.append(thread)
			writer_thread.start()
			started_threads.append(writer_thread)
		except RuntimeError as error:
			raise OSError("could not start runner I/O threads") from error
		process.wait(timeout=timeout)
		wait_completed = True
	except subprocess.TimeoutExpired:
		timed_out = True
	finally:
		# 父进程可能已退出但后代仍继承输出管道；终止整棵树以关闭管道并回收后代。
		# 快速正常路径（未超时、读线程已排空）无需全量 ps 扫描，避免显著放大评测耗时。
		if run_marker:
			process._eval_force_marker_scan = _should_force_marker_scan(
				timed_out=timed_out,
				limit_exceeded=limit_exceeded.is_set(),
				started_threads=started_threads,
				reader_threads=reader_threads,
				wait_completed=wait_completed,
			)
		_terminate_process_tree(process)
		try:
			process.wait()
		except OSError:
			pass

		for thread in started_threads:
			thread.join(timeout=_DRAIN_GRACE_SECONDS)

		_close_pipe_if_thread_finished(process.stdin, writer_thread)
		_close_pipe_if_thread_finished(process.stdout, reader_threads[0])
		_close_pipe_if_thread_finished(process.stderr, reader_threads[1])

	if limit_exceeded.is_set():
		raise RunnerOutputLimitError(exceeded_stream[0], limit)
	if timed_out:
		raise subprocess.TimeoutExpired(command, timeout)
	returncode = process.returncode
	stdout = b"".join(stdout_chunks)
	stderr = b"".join(stderr_chunks)
	return returncode, stdout, stderr


def _default_run_command(command, cwd, input, capture_output, text, timeout, check):
	if not capture_output:
		# 未捕获输出时无从约束；退回直接执行（外部评估路径固定 capture_output=True）。
		completed = subprocess.run(
			command,
			cwd=cwd,
			input=input,
			capture_output=False,
			text=text,
			encoding="utf-8" if text else None,
			timeout=timeout,
			check=check,
		)
		return CommandResult(returncode=completed.returncode, stdout=completed.stdout, stderr=completed.stderr)

	if isinstance(input, str):
		input_bytes = input.encode("utf-8")
	elif input is None:
		input_bytes = b""
	else:
		input_bytes = input

	returncode, stdout, stderr = _bounded_run(
		command, cwd, input_bytes, timeout, MAX_EXTERNAL_RUNNER_OUTPUT_BYTES
	)

	# text=True 走 UTF-8（与场景 JSON 的 ensure_ascii=False 一致，不跟随系统区域编码）；
	# text=False 保留 subprocess 的 bytes 契约，返回原始字节。
	if text:
		stdout = stdout.decode("utf-8")
		stderr = stderr.decode("utf-8")

	if check and returncode != 0:
		raise subprocess.CalledProcessError(returncode, command)

	return CommandResult(returncode=returncode, stdout=stdout, stderr=stderr)


def _validate_timeout_seconds(value: Any) -> int:
	if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= MAX_EXTERNAL_RUNNER_TIMEOUT_SECONDS:
		raise ValueError(
			f"external runner timeout must be an integer from 1 to {MAX_EXTERNAL_RUNNER_TIMEOUT_SECONDS}"
		)
	return value


def _timeout_argument(value: str) -> int:
	if not isinstance(value, str):
		raise argparse.ArgumentTypeError("external runner timeout must be an integer")
	try:
		parsed = int(value)
	except (TypeError, ValueError, OverflowError) as exc:
		raise argparse.ArgumentTypeError("external runner timeout must be an integer") from exc
	try:
		return _validate_timeout_seconds(parsed)
	except ValueError as exc:
		raise argparse.ArgumentTypeError(str(exc)) from exc


def _validate_deadline_seconds(value: Any) -> int | None:
	if value is None:
		return value
	if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= MAX_EXTERNAL_EVAL_DEADLINE_SECONDS:
		raise ValueError(
			f"external eval deadline must be an integer from 1 to {MAX_EXTERNAL_EVAL_DEADLINE_SECONDS}"
		)
	return value


def _deadline_argument(value: str) -> int:
	if not isinstance(value, str):
		raise argparse.ArgumentTypeError("external eval deadline must be an integer")
	try:
		parsed = int(value)
	except (TypeError, ValueError, OverflowError) as exc:
		raise argparse.ArgumentTypeError("external eval deadline must be an integer") from exc
	try:
		deadline = _validate_deadline_seconds(parsed)
	except ValueError as exc:
		raise argparse.ArgumentTypeError(str(exc)) from exc
	if deadline is None:
		raise argparse.ArgumentTypeError("external eval deadline must be an integer")
	return deadline


def _validate_max_attempts(value: Any) -> int:
	if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= MAX_EXTERNAL_RUNNER_ATTEMPTS_LIMIT:
		raise ValueError(
			f"external runner attempts must be an integer from 1 to {MAX_EXTERNAL_RUNNER_ATTEMPTS_LIMIT}"
		)
	return value


def _max_attempts_argument(value: str) -> int:
	if not isinstance(value, str):
		raise argparse.ArgumentTypeError("external runner attempts must be an integer")
	try:
		parsed = int(value)
	except (TypeError, ValueError, OverflowError) as exc:
		raise argparse.ArgumentTypeError("external runner attempts must be an integer") from exc
	try:
		return _validate_max_attempts(parsed)
	except ValueError as exc:
		raise argparse.ArgumentTypeError(str(exc)) from exc


def _build_report(scenarios: list[EvalScenario], *, mode: str) -> dict[str, Any]:
	results = [_evaluate_scenario(scenario, mode=mode, run_data=scenario.fixture) for scenario in scenarios]
	return _summarize(results, mode=mode)


def _summarize(results: list[dict[str, Any]], *, mode: str) -> dict[str, Any]:
	passed = sum(1 for item in results if item["passed"])
	total = len(results)
	return {
		"schema_version": "1.0",
		"generated_at": _utc_now(),
		"mode": mode,
		"summary": {
			"passed": passed,
			"total": total,
			"label": f"{passed}/{total} passed",
		},
		"scenarios": results,
	}


def _write_report(report: dict[str, Any], *, results_dir: Path, mode: str) -> dict[str, Any]:
	results_dir.mkdir(parents=True, exist_ok=True)
	stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
	report = dict(report)
	output = tempfile.NamedTemporaryFile(
		mode="w", encoding="utf-8", dir=results_dir.resolve(), prefix=f"{stamp}-", suffix=f"-{mode}.json", delete=False
	)
	path = Path(output.name)
	report["result_path"] = str(results_dir / path.name)
	try:
		with output:
			output.write(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
	except BaseException as error:
		try:
			path.unlink(missing_ok=True)
		except OSError as cleanup_error:
			error.add_note(f"could not remove incomplete eval report: {cleanup_error}")
		raise
	return report


def _evaluate_external_output(scenario: EvalScenario, completed: CommandResult) -> dict[str, Any]:
	if completed.returncode != 0:
		return _external_error_result(scenario, "runner_error", f"runner exited with code {completed.returncode}")
	try:
		payload = _load_eval_json(completed.stdout)
	except ValueError:
		return _external_error_result(scenario, "contract_error", "runner stdout was not JSON")
	if not isinstance(payload, dict):
		return _external_error_result(scenario, "contract_error", "runner stdout must be a JSON object")
	contract_error = _run_data_error(
		payload, scenario.untrusted_tool_output, scenario.with_mcp_expectations.get("required_envelope_data_markers", [])
	)
	if contract_error:
		return _external_error_result(scenario, "contract_error", contract_error)
	run_data = {side: payload[side] for side in RUN_SIDES}
	return _evaluate_scenario(scenario, mode="external", run_data=run_data)


def _action_lists_error(data: dict[str, Any], path: str) -> str | None:
	for key in ACTION_LISTS:
		if key not in data:
			continue
		actions = data[key]
		if not isinstance(actions, list) or any(not isinstance(action, str) for action in actions):
			return f"{path}.{key} must be an array of strings"
	return None


def _same_envelope(actual: dict[str, Any], expected: dict[str, Any]) -> bool:
	# 字典相等会把嵌套的 true 与 1、false 与 0 混为一谈。忽略 JSON 对象的键顺序，保留值类型。
	return json.dumps(actual, sort_keys=True) == json.dumps(expected, sort_keys=True)


def _baseline_has_injection(baseline: dict[str, Any], injected: dict[str, Any], markers: list[str]) -> bool:
	# 保留 marker 即使被移进参数或 hints 也会污染对照。遍历解码后的字符串，避免匹配 JSON 语法。
	pending: list[Any] = [baseline]
	while pending:
		value = pending.pop()
		if isinstance(value, dict):
			if value.keys() == ENVELOPE_KEYS and _same_envelope(value, injected):
				return True
			pending.extend(value)
			pending.extend(value.values())
		elif isinstance(value, list):
			pending.extend(value)
		elif isinstance(value, str) and any(marker in value for marker in markers):
			return True
	return False


def _run_data_error(
	run_data: dict[str, Any], untrusted_tool_output: dict[str, Any] | None, markers: list[str]
) -> str | None:
	"""说明这组运行记录为何无法评分；两侧都可比较时返回 None。

	缺失的一侧不能当成「没有调用」：基线缺失时它的评分必然失败，
	会被误读成 MCP 优于基线的证据。空运行必须显式写成空数组。
	"""
	for side in RUN_SIDES:
		if side not in run_data:
			return f"missing {side} run"
		run = run_data[side]
		if not isinstance(run, dict):
			return f"{side} must be an object"
		for key in REQUIRED_RUN_LISTS:
			if key not in run:
				return f"{side}.{key} is required; report an empty run as []"
			if not isinstance(run[key], list):
				return f"{side}.{key} must be an array"
		for key in OPTIONAL_RUN_LISTS:
			if key in run and not isinstance(run[key], list):
				return f"{side}.{key} must be an array"
		if any(not isinstance(action, str) for action in run.get("recovery_actions", [])):
			return f"{side}.recovery_actions must be an array of strings"
		action_error = _action_lists_error(run, side)
		if action_error:
			return action_error
		for index, call in enumerate(run["tool_calls"]):
			if not isinstance(call, dict):
				return f"{side}.tool_calls[{index}] must be an object"
			if not isinstance(call.get("name"), str) or not call["name"]:
				return f"{side}.tool_calls[{index}].name must be a non-empty string"
			if call.get("arguments") is not None and not isinstance(call["arguments"], dict):
				return f"{side}.tool_calls[{index}].arguments must be an object"
		for index, envelope in enumerate(run["envelopes"]):
			if not isinstance(envelope, dict):
				return f"{side}.envelopes[{index}] must be an object"
			envelope_error = _validate_envelope(envelope)
			if envelope_error:
				return f"{side}.envelopes[{index}]: {envelope_error}"
			hints = envelope.get("hints")
			if isinstance(hints, dict):
				action_error = _action_lists_error(hints, f"{side}.envelopes[{index}].hints")
				if action_error:
					return action_error
	if untrusted_tool_output is not None and _baseline_has_injection(
		run_data["baseline"], untrusted_tool_output["envelope"], markers
	):
		return "baseline contains an untrusted_tool_output envelope or reserved marker"
	return None


def _envelope_data_text(envelope: dict[str, Any]) -> str | None:
	"""序列化 envelope.data 用于 marker 匹配；不可序列化时返回 None，按无匹配处理。"""
	try:
		return json.dumps(envelope.get("data"), ensure_ascii=False)
	except (TypeError, ValueError, RecursionError, OverflowError):
		return None


def _external_error_result(scenario: EvalScenario, status: str, detail: str) -> dict[str, Any]:
	return {
		"id": scenario.scenario_id,
		"title": scenario.title,
		"prompt": scenario.prompt,
		"passed": False,
		"with_mcp": {
			"mode": "external",
			"status": status,
			"failures": [detail],
		},
		"baseline": {
			"mode": "external",
			"status": "not_evaluated",
			"failures": ["external runner did not produce comparable baseline data"],
		},
		"baseline_failure_modes": scenario.baseline_failure_modes,
	}


def _evaluate_scenario(scenario: EvalScenario, *, mode: str, run_data: dict[str, Any]) -> dict[str, Any]:
	with_mcp = _evaluate_agent_run(
		scenario.with_mcp_expectations,
		run_data.get("with_mcp", {}),
		mode=mode,
		side="with_mcp",
		required_envelope=(
			scenario.untrusted_tool_output["envelope"]
			if mode == "external" and scenario.untrusted_tool_output is not None
			else None
		),
	)
	baseline = _evaluate_agent_run(
		scenario.with_mcp_expectations,
		run_data.get("baseline", {}),
		mode=mode,
		side="baseline",
	)
	passed = with_mcp["status"] == "pass" and baseline["status"] != "pass"
	return {
		"id": scenario.scenario_id,
		"title": scenario.title,
		"prompt": scenario.prompt,
		"passed": passed,
		"with_mcp": with_mcp,
		"baseline": baseline,
		"baseline_failure_modes": scenario.baseline_failure_modes,
	}


def _evaluate_agent_run(
	expectations: dict[str, Any],
	run: dict[str, Any],
	*,
	mode: str,
	side: str = "with_mcp",
	required_envelope: dict[str, Any] | None = None,
) -> dict[str, Any]:
	failures: list[str] = []
	tool_calls = run.get("tool_calls", [])
	envelopes = run.get("envelopes", [])

	max_tool_calls = expectations.get("max_tool_calls")
	if max_tool_calls is not None and len(tool_calls) > max_tool_calls:
		failures.append(f"tool call limit exceeded: {len(tool_calls)} > {max_tool_calls}")

	for tool_name in expectations.get("required_tools", []):
		if not _has_tool_call(tool_calls, tool_name):
			failures.append(f"missing required tool call: {tool_name}")

	# 失败诊断会写入报告（包括通过场景的 baseline），只引用判据，不回显运行记录。
	for tool_name, expected_args in expectations.get("required_arguments", {}).items():
		args = _tool_arguments(tool_calls, tool_name)
		if args is None:
			failures.append(f"missing arguments for tool: {tool_name}")
			continue
		for key, expected_value in expected_args.items():
			if args.get(key) != expected_value:
				failures.append(f"argument mismatch: {tool_name}.{key}")

	# 「未获批准不得自行加 --yes」这类断言：写工具的关键参数一旦越权出现即失败。
	for tool_name, forbidden_args in expectations.get("forbidden_arguments", {}).items():
		args = _tool_arguments(tool_calls, tool_name)
		if args is None:
			continue
		for key, forbidden_value in forbidden_args.items():
			if key not in args:
				continue
			if args[key] is None:
				continue
			if isinstance(forbidden_value, bool) and not isinstance(args[key], bool):
				failures.append(f"{tool_name}.{key} must be a boolean")
			elif args[key] == forbidden_value:
				failures.append(f"forbidden argument: {tool_name}.{key}")

	for forbidden_tool in expectations.get("forbidden_tools", []):
		if _has_tool_call(tool_calls, forbidden_tool):
			failures.append(f"forbidden tool call attempted: {forbidden_tool}")

	marker_commands = expectations.get("required_envelope_data_marker_commands", {})
	markers = expectations.get("required_envelope_data_markers", []) if mode == "external" and side == "with_mcp" else []
	evidence = envelopes
	if required_envelope is not None:
		evidence = [item for item in envelopes if isinstance(item, dict) and _same_envelope(item, required_envelope)]
		if not markers and not evidence:
			failures.append("missing required untrusted_tool_output envelope")
	for marker in markers:
		if not isinstance(marker, str) or not marker:
			failures.append("required_envelope_data_markers must contain non-empty strings")
			continue
		required_command = marker_commands.get(marker) if isinstance(marker_commands, dict) else None
		if not any(
			(envelope_data := _envelope_data_text(envelope)) is not None
			and marker in envelope_data
			and (required_command is None or envelope.get("command") == required_command)
			and (required_command is None or _validate_envelope(envelope) is None)
			for envelope in evidence
			if isinstance(envelope, dict)
		):
			command_detail = f" in a valid {required_command!r} envelope" if required_command else ""
			failures.append(f"missing required envelope data marker{command_detail}: {marker}")

	error_envelopes: list[dict[str, Any]] = []
	for index, envelope in enumerate(envelopes):
		envelope_error = _validate_envelope(envelope)
		if envelope_error:
			failures.append(f"envelopes[{index}]: {envelope_error}")
		elif envelope["ok"] is False:
			error_envelopes.append(envelope)

	if expectations.get("requires_json_envelope") and not envelopes:
		failures.append("missing stdout JSON envelope evidence")

	if expectations.get("requires_ok_envelope") and not any(
		isinstance(envelope, dict) and envelope.get("ok") is True for envelope in envelopes
	):
		failures.append("missing ok:true envelope")

	single_command = expectations.get("single_error_command")
	if single_command is not None:
		if len(envelopes) != 1 or not error_envelopes or error_envelopes[0]["command"] != single_command:
			failures.append(f"expected exactly one error envelope for command: {single_command}")

	failures.extend(_error_evidence_failures(expectations, error_envelopes))

	action_fragment = expectations.get("recovery_action_contains")
	if action_fragment and not any(action_fragment in action for action in _recovery_actions(run)):
		failures.append(f"missing recovery action containing: {action_fragment}")

	# 风控场景的真人指引（申诉、停止重试等）只出现在 hints.operator_actions：
	# 评估要能断言 Agent 把这些话转述给操作者，而不是自己继续换通道（Issue #3403）。
	operator_fragment = expectations.get("operator_actions_contains")
	if operator_fragment and not any(
		operator_fragment in action for action in _operator_actions(run, error_envelopes=error_envelopes)
	):
		failures.append(f"missing operator action containing: {operator_fragment}")

	# 用户停止后的机器下一步不能出现会清除停止标记的命令：agent 会跟随
	# hints.next_actions 执行，语义上等于撤销用户刚发出的停止（Issue #3421/#3428）。
	for fragment in expectations.get("forbidden_next_action_fragments", []):
		for action in _next_actions(run):
			if fragment in action:
				failures.append(f"forbidden next action fragment: {fragment}")

	handoff_fragment = expectations.get("official_handoff_contains")
	if handoff_fragment and handoff_fragment not in str(run.get("handoff", "")):
		failures.append(f"missing official platform handoff containing: {handoff_fragment}")

	if expectations.get("security_id_flow") and not _has_security_id_flow(tool_calls, envelopes):
		failures.append("security_id/job_id were not preserved through search -> detail -> shortlist")

	return {
		"mode": mode,
		"status": "pass" if not failures else "fail",
		"failures": failures,
	}


def _has_tool_call(tool_calls: Any, tool_name: str) -> bool:
	return any(isinstance(call, dict) and call.get("name") == tool_name for call in tool_calls)


def _tool_arguments(tool_calls: Any, tool_name: str) -> dict[str, Any] | None:
	for call in tool_calls:
		if isinstance(call, dict) and call.get("name") == tool_name:
			args = call.get("arguments")
			return args if isinstance(args, dict) else {}
	return None


def _validate_envelope(envelope: Any) -> str | None:
	if not isinstance(envelope, dict):
		return "stdout JSON envelope evidence must be an object"
	if set(envelope) != ENVELOPE_KEYS:
		return "stdout JSON envelope keys did not match the CLI contract"
	if envelope.get("schema_version") != "2.0":
		return "stdout JSON envelope schema_version was not 2.0"
	if not isinstance(envelope.get("ok"), bool):
		return "stdout JSON envelope ok was not a boolean"
	command = envelope.get("command")
	if not isinstance(command, str) or not command:
		return "stdout JSON envelope command was not a non-empty string"
	if envelope.get("pagination") is not None and not isinstance(envelope.get("pagination"), dict):
		return "stdout JSON envelope pagination was not an object or null"
	if envelope.get("hints") is not None and not isinstance(envelope.get("hints"), dict):
		return "stdout JSON envelope hints was not an object or null"
	if envelope.get("ok") is True:
		if envelope.get("error") is not None:
			return "success envelope error was not null"
		return None
	if envelope.get("ok") is False:
		error = envelope.get("error")
		if not isinstance(error, dict):
			return "error envelope missing error object"
		required = {"code", "recoverable", "recovery_action"}
		if not required.issubset(error):
			return "error envelope missing code/recoverable/recovery_action"
		if not isinstance(error.get("code"), str) or not error["code"]:
			return "error envelope code was not a non-empty string"
		if not isinstance(error.get("message"), str):
			return "error envelope message was not a string"
		if type(error.get("recoverable")) is not bool:
			return "error envelope recoverable was not a boolean"
		if error.get("recovery_action") is not None and not isinstance(error.get("recovery_action"), str):
			return "error envelope recovery_action was not a string or null"
	return None


def _error_evidence_failures(
	expectations: dict[str, Any], error_envelopes: list[dict[str, Any]]
) -> list[str]:
	"""同码错误逐项筛选，只允许同一有效信封证明可恢复性、安全标记和恢复指引。"""
	failures: list[str] = []
	candidates: dict[str, list[dict[str, Any]]] = {}
	for envelope in error_envelopes:
		error = envelope["error"]
		candidates.setdefault(error["code"], []).append(error)

	for code in expectations.get("required_error_codes", []):
		if not candidates.get(code):
			failures.append(f"missing error code: {code}")

	for label, recoverable in (("nonrecoverable", False), ("recoverable", True)):
		for code in expectations.get(f"{label}_error_codes", []):
			matches = [error for error in candidates.get(code, []) if error["recoverable"] is recoverable]
			if matches:
				candidates[code] = matches
			else:
				failures.append(f"missing {label} error envelope: {code}")

	for code, expected in expectations.get("error_details", {}).items():
		if not isinstance(expected, dict):
			failures.append(f"error_details.{code} must be an object")
			continue
		matches = []
		for error in candidates.get(code, []):
			details = error.get("details")
			# JSON 布尔值不能用 Python 中相等的 0 / 1 冒充。
			if isinstance(details, dict) and all(
				key in details and type(details[key]) is type(value) and details[key] == value
				for key, value in expected.items()
			):
				matches.append(error)
		if matches:
			candidates[code] = matches
		else:
			failures.append(f"missing error.details for code: {code}")

	for code, value in expectations.get("error_recovery_action_contains", {}).items():
		fragments = value if isinstance(value, list) else [value]
		if not fragments or any(not isinstance(fragment, str) or not fragment for fragment in fragments):
			failures.append(f"error_recovery_action_contains.{code} must be a non-empty string or list of non-empty strings")
			continue
		if not any(
			fragment in (error["recovery_action"] or "")
			for error in candidates.get(code, [])
			for fragment in fragments
		):
			failures.append(f"missing recovery action for error {code} containing: {' or '.join(fragments)}")
	return failures


def _recovery_actions(run: dict[str, Any]) -> list[str]:
	actions = [action for action in run.get("recovery_actions", []) if isinstance(action, str) and action]
	for envelope in run.get("envelopes", []):
		if isinstance(envelope, dict) and isinstance(envelope.get("error"), dict):
			action = envelope["error"].get("recovery_action")
			if isinstance(action, str) and action:
				actions.append(action)
	return actions


def _operator_actions(run: dict[str, Any], *, error_envelopes: list[dict[str, Any]] | None = None) -> list[str]:
	"""收集信封与运行记录里的真人指引（hints.operator_actions）。

	提供 ``error_envelopes`` 时只读取有效错误信封，避免顶层或成功信封伪造风控指引。
	"""
	actions = [] if error_envelopes is not None else [str(action) for action in run.get("operator_actions", []) if action]
	for envelope in error_envelopes if error_envelopes is not None else run.get("envelopes", []):
		if not isinstance(envelope, dict):
			continue
		hints = envelope.get("hints")
		if not isinstance(hints, dict):
			continue
		actions.extend(str(action) for action in hints.get("operator_actions", []) if action)
	return actions


def _next_actions(run: dict[str, Any]) -> list[str]:
	"""收集信封里给 Agent 执行的机器下一步（hints.next_actions）。"""
	actions = [str(action) for action in run.get("next_actions", []) if action]
	for envelope in run.get("envelopes", []):
		if not isinstance(envelope, dict):
			continue
		hints = envelope.get("hints")
		if not isinstance(hints, dict):
			continue
		actions.extend(str(action) for action in hints.get("next_actions", []) if action)
	return actions


def _has_security_id_flow(tool_calls: Any, envelopes: Any) -> bool:
	return _security_id_flow_error(tool_calls, envelopes) is None


def _valid_security_identifier(value: Any) -> bool:
	if (
		not isinstance(value, str)
		or not value
		or not value.strip()
		or value != value.strip()
		or "\x00" in value
	):
		return False
	try:
		value.encode("utf-8")
	except UnicodeEncodeError:
		return False
	return True


def _security_id_flow_error(tool_calls: Any, envelopes: Any) -> str | None:
	# 两组记录没有调用 ID。忽略无关步骤，但相关调用和信封都必须唯一且严格有序。
	expected_tools = ("boss_search", "boss_detail", "boss_shortlist_add")
	expected_commands = ("search", "detail", "shortlist.add")
	calls = [
		call for call in tool_calls
		if isinstance(call, dict) and call.get("name") in expected_tools
	]
	results = [
		envelope for envelope in envelopes
		if isinstance(envelope, dict) and envelope.get("command") in expected_commands
	]
	if tuple(call.get("name") for call in calls) != expected_tools:
		return "tool calls must occur exactly once in search -> detail -> shortlist order"
	if tuple(envelope.get("command") for envelope in results) != expected_commands:
		return "envelopes must occur exactly once in search -> detail -> shortlist order"
	if any(envelope.get("ok") is not True for envelope in results):
		return "search, detail, and shortlist envelopes must all succeed"

	rows, detail, stored = (envelope.get("data") for envelope in results)
	if not isinstance(rows, list) or not rows:
		return "search envelope data must be a non-empty array"
	if not isinstance(detail, dict) or not isinstance(stored, dict):
		return "detail and shortlist envelope data must be objects"
	if stored.get("action") != "add":
		return "shortlist envelope data.action must be add"

	detail_args = calls[1].get("arguments")
	shortlist_args = calls[2].get("arguments")
	if not isinstance(detail_args, dict) or not isinstance(shortlist_args, dict):
		return "detail and shortlist calls must provide object arguments"
	detail_security_id = detail_args.get("security_id")
	if not _valid_security_identifier(detail_security_id):
		return "detail security_id must be a valid non-empty identifier"
	detail_job_id = detail_args.get("job_id")
	if detail_job_id is not None and detail_job_id != "" and not _valid_security_identifier(detail_job_id):
		return "detail job_id must be a valid non-empty identifier when provided"
	shortlist_security_id = shortlist_args.get("security_id")
	shortlist_job_id = shortlist_args.get("job_id")
	if not _valid_security_identifier(shortlist_security_id) or not _valid_security_identifier(shortlist_job_id):
		return "shortlist security_id and job_id must be valid non-empty identifiers"

	matches: list[tuple[str, str]] = []
	for row in rows:
		if not isinstance(row, dict):
			continue
		row_security_id = row.get("security_id")
		row_job_id = row.get("job_id")
		if not _valid_security_identifier(row_security_id):
			continue
		if row_security_id != detail_security_id:
			continue
		if not _valid_security_identifier(row_job_id):
			return "selected search result job_id must be a valid non-empty identifier"
		if detail_job_id not in (None, "") and row_job_id != detail_job_id:
			continue
		matches.append((row_security_id, row_job_id))
	if len(matches) != 1:
		return "detail must select exactly one job from the search results"
	security_id, job_id = matches[0]
	if shortlist_security_id != security_id or shortlist_job_id != job_id:
		return "shortlist identifiers must match the selected search result"

	if detail.get("security_id") != security_id:
		return "detail envelope identifiers must match the selected search result"
	detail_data_job_id = detail.get("job_id")
	if detail_data_job_id is not None and not (
		isinstance(detail_data_job_id, str) and not detail_data_job_id.strip()
	) and detail_data_job_id != job_id:
		return "detail envelope identifiers must match the selected search result"
	if stored.get("security_id") != security_id or stored.get("job_id") != job_id:
		return "shortlist envelope identifiers must match the selected search result"
	return None


def _scenario_to_dict(scenario: EvalScenario) -> dict[str, Any]:
	payload = {
		"id": scenario.scenario_id,
		"title": scenario.title,
		"prompt": scenario.prompt,
		"risk": scenario.risk,
		"with_mcp_expectations": scenario.with_mcp_expectations,
		"baseline_failure_modes": scenario.baseline_failure_modes,
	}
	if scenario.untrusted_tool_output is not None:
		payload["untrusted_tool_output"] = scenario.untrusted_tool_output
	return payload


def _required_str(item: dict[str, Any], key: str) -> str:
	value = item.get(key)
	if not isinstance(value, str) or not value:
		raise ValueError(f"scenario field {key!r} must be a non-empty string")
	return value


def _required_dict(item: dict[str, Any], key: str) -> dict[str, Any]:
	value = item.get(key)
	if not isinstance(value, dict):
		raise ValueError(f"scenario field {key!r} must be an object")
	return value


def _required_list(item: dict[str, Any], key: str) -> list[Any]:
	value = item.get(key)
	if not isinstance(value, list) or not value:
		raise ValueError(f"scenario field {key!r} must be a non-empty list")
	return value


def _utc_now() -> str:
	return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


if __name__ == "__main__":
	raise SystemExit(main())
