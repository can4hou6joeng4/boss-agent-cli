"""Local AI model management commands."""

from __future__ import annotations

import math
import os
import signal
import subprocess
import threading
from dataclasses import asdict
from typing import Any
from pathlib import Path

import click

from boss_agent_cli.ai.config import (
	AIConfigInvalidError,
	AIConfigValueError,
	AIConfigStore,
	DEFAULT_AI_TIMEOUT_SECONDS,
	ai_int_setting,
	ai_text_setting,
	normalize_base_url,
	validate_ai_settings,
)
from boss_agent_cli.ai.local_models import (
	RUNTIME_BASE_URLS,
	LocalModelManifestError,
	import_local_model,
	read_imported_models,
	recommended_model_rows,
)
from boss_agent_cli.ai.service import AIService, AIServiceError, recovery_action_for
from rich.table import Table

from boss_agent_cli import display
from boss_agent_cli.api.models import safe_text
from boss_agent_cli.display import (
	boss_command_for_ctx,
	error_contract_for_code,
	handle_error_output,
	handle_output,
	render_action_result,
	render_next_steps,
	shell_argument,
)

# `ollama pull` 下载大模型权重，可能长时间运行；30 分钟上限防止无限挂起，
# stderr 只保留尾部用于诊断，避免进度输出撑爆内存（进度条通常写在 stdout）。
_OLLAMA_PULL_TIMEOUT_SECONDS = 1800
_OLLAMA_PULL_STDERR_LIMIT_BYTES = 4096
# stderr 排空线程在进程树终止后的等待上限；管道已关闭时正常情况立即返回。
_OLLAMA_DRAIN_GRACE_SECONDS = 5.0


def _terminate_ollama_pull_process(process: subprocess.Popen[bytes]) -> None:
	"""终止 `ollama pull` 进程树，并忽略已退出进程的清理竞态。"""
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
	try:
		os.killpg(process.pid, signal.SIGKILL)
	except OSError:
		pass


def _run_ollama_pull(model: str) -> tuple[int, str, bool]:
	"""有界运行 `ollama pull`：超时或线程启动失败时清理进程树，stderr 仅保留尾部。

	返回 ``(returncode, stderr_tail, timed_out)``。POSIX 用独立 session 加
	进程组 SIGKILL 回收后代；Windows 无法可靠枚举已退出父进程的后代，退回
	taskkill /T /F 尽力清理（已知残留限制与 evals/run_eval.py 相同）。
	"""
	popen_kwargs: dict[str, Any] = {
		"stdin": subprocess.DEVNULL,
		"stdout": subprocess.DEVNULL,
		"stderr": subprocess.PIPE,
	}
	if os.name == "nt":
		popen_kwargs["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
	else:
		popen_kwargs["start_new_session"] = True
	process = subprocess.Popen(["ollama", "pull", model], **popen_kwargs)
	stderr_tail = bytearray()

	def drain_stderr() -> None:
		assert process.stderr is not None
		while chunk := process.stderr.read(4096):
			stderr_tail.extend(chunk)
			if len(stderr_tail) > _OLLAMA_PULL_STDERR_LIMIT_BYTES:
				del stderr_tail[:-_OLLAMA_PULL_STDERR_LIMIT_BYTES]

	reader = threading.Thread(target=drain_stderr, daemon=True)
	reader_started = False
	timed_out = False
	returncode: int = -1
	cleanup_process = True
	try:
		try:
			reader.start()
		except RuntimeError as error:
			raise OSError("could not start ollama stderr reader thread") from error
		reader_started = True
		returncode = process.wait(timeout=_OLLAMA_PULL_TIMEOUT_SECONDS)
		cleanup_process = False
	except subprocess.TimeoutExpired:
		timed_out = True
	finally:
		# 超时、等待异常或排空线程启动失败时都要回收进程树，避免残留 ollama 进程。
		if cleanup_process:
			_terminate_ollama_pull_process(process)
			try:
				process.wait()
			except OSError:
				pass
		if reader_started:
			reader.join(timeout=_OLLAMA_DRAIN_GRACE_SECONDS)
		if process.stderr is not None and (not reader_started or not reader.is_alive()):
			try:
				process.stderr.close()
			except OSError:
				pass

	return returncode, stderr_tail.decode("utf-8", errors="replace"), timed_out


def _hint_command(ctx: click.Context, command: str) -> str:
	"""本地模型命令的后继与恢复提示沿用 AI 配置和模型文件所在的数据目录。"""
	return boss_command_for_ctx(ctx, command, include_data_dir=True)


def _config_scalar(value: Any) -> str:
	"""本地 AI 配置的展示标量：配置可手改，容器 / 布尔 / 非有限数 / 超大整数按缺失处理。

	``escape_markup`` 只负责 markup 与转义字节，不挡对象 repr，也不挡 ``str()``
	对超大整数抛 ``ValueError``（Issue #2820）。
	"""
	if isinstance(value, bool) or value is None:
		return "-"
	if isinstance(value, str):
		text = value.strip()
	elif isinstance(value, (int, float)):
		if isinstance(value, float) and not math.isfinite(value):
			return "-"
		text = safe_text(value)
	else:
		return "-"
	return display.escape_markup(text) if text else "-"


def _render_local_status(ctx: click.Context, data: dict[str, Any]) -> None:
	"""本地模型配置 + 推荐清单（TTY 路径）。"""
	state = "[green]已配置[/green]" if data.get("configured") else "[yellow]未配置[/yellow]"
	display.console.print(f"本地模型：{state}")
	# provider / model / base_url 是自由文本配置（`ai local configure --model` 不限
	# 格式，配置文件也可手改）：展示前统一走安全标量，对象 / 超大整数不再显示
	# repr 或让整条 TTY 输出崩掉（Issue #964 / #2820）。
	if data.get("configured"):
		display.console.print(
			f"  runtime: {_config_scalar(data.get('provider'))}    model: {_config_scalar(data.get('model'))}"
		)
		display.console.print(f"  base_url: {_config_scalar(data.get('base_url'))}")

	rows = data.get("recommended_models") or []
	if rows:
		table = Table(title="推荐模型")
		table.add_column("模型", style="bold cyan")
		table.add_column("runtime", style="green")
		table.add_column("最低内存", justify="right", style="yellow")
		# 说明是不含空格的中文长句：默认的 ellipsis 会把后半句截掉（Issue #2761）。
		table.add_column("说明", style="dim", max_width=40, overflow="fold")
		for row in rows:
			mark = " ★" if row.get("recommended") else ""
			table.add_row(
				f"{_config_scalar(row.get('name', '-'))}{mark}",
				_config_scalar(row.get("runtime", "-")),
				f"{_config_scalar(row.get('min_memory_gb', '-'))} GB",
				_config_scalar(row.get("description", "")),
			)
		display.console.print(table)

	imported = data.get("imported_models") or []
	if imported:
		display.console.print(f"  已导入 {len(imported)} 个本地模型")

	render_next_steps(
		[_hint_command(ctx, "ai local smoke")]
		if data.get("configured")
		else [_hint_command(ctx, "ai local configure --runtime ollama --model qwen3:14b")]
	)


@click.group("local")
def ai_local_group() -> None:
	"""本地模型管理。"""


@ai_local_group.command("status")
@click.pass_context
def local_status_cmd(ctx: click.Context) -> None:
	"""查看本地模型配置与推荐清单。"""
	store = AIConfigStore(ctx.obj["data_dir"])
	config = store.load_config()
	# status 是诊断入口：类型漂移时报 CONFIG_INVALID，而不是 configured=true
	# 让调用方以为可以直接使用（Issue #3390）。
	try:
		validate_ai_settings(config)
	except AIConfigValueError as exc:
		recovery_command = _hint_command(ctx, exc.recovery_hint or "ai config")
		handle_error_output(
			ctx,
			"ai.local.status",
			code="CONFIG_INVALID",
			message=str(exc),
			recoverable=True,
			recovery_action=f"{recovery_command} 修正后重试",
			hints={"next_actions": [recovery_command]},
		)
		ctx.exit(1)
		return
	handle_output(
		ctx,
		"ai.local.status",
		{
			"configured": store.is_configured(),
			"provider": config.get("ai_provider"),
			"model": config.get("ai_model"),
			"base_url": store.get_base_url(),
			"api_key_set": store.api_key_is_set(),
			"recommended_models": recommended_model_rows(),
			"imported_models": [asdict(item) for item in read_imported_models(ctx.obj["data_dir"])],
		},
		render=lambda d: _render_local_status(ctx, d),
		hints={"next_actions": [_hint_command(ctx, "ai local configure --runtime ollama --model qwen3:14b")]},
	)


@ai_local_group.command("configure")
@click.option("--runtime", required=True, type=click.Choice(["ollama", "vllm"]), help="本地运行时")
@click.option("--model", required=True, help="本地模型名称")
@click.option("--base-url", default=None, help="本地服务基础地址；省略时按 runtime 取默认值")
@click.pass_context
def local_configure_cmd(ctx: click.Context, runtime: str, model: str, base_url: str | None) -> None:
	"""配置本地 OpenAI-compatible 模型服务。"""
	# 显式空值不是「没传」：`--model ""` 会写入空模型名，`ai local status` 随即
	# 变成 configured=false；`--base-url ""` 被 `or` 静默替换成运行时默认端点，
	# 调用方以为指定了地址。两者都在任何写盘之前拒绝（Issue #1500）。
	if not model.strip():
		handle_error_output(
			ctx,
			"ai.local.configure",
			code="INVALID_PARAM",
			message="--model 不能为空或只包含空白字符",
			recovery_action="传入真实的本地模型名后重试",
			hints={"next_actions": [
				_hint_command(ctx, "ai local configure --runtime ollama --model qwen3:14b"),
				_hint_command(ctx, "ai local status"),
			]},
		)
		ctx.exit(1)
		return
	if base_url is not None:
		if not base_url.strip():
			handle_error_output(
				ctx,
				"ai.local.configure",
				code="INVALID_PARAM",
				message="--base-url 不能为空或只包含空白字符；省略该选项才会使用 runtime 默认地址",
				recoverable=False,
				recovery_action="去掉 --base-url 使用 runtime 默认地址，或传入完整的 http(s) 地址",
				hints={"next_actions": [
					_hint_command(ctx, f"ai local configure --runtime {runtime} --model {shell_argument(model)}"),
					_hint_command(ctx, "ai local status"),
				]},
			)
			ctx.exit(1)
			return
		try:
			base_url = normalize_base_url(base_url)
		except AIConfigValueError as exc:
			handle_error_output(
				ctx,
				"ai.local.configure",
				code="INVALID_PARAM",
				message=str(exc),
				recoverable=False,
				recovery_action=exc.recovery_hint,
				hints={"next_actions": [
					_hint_command(ctx, f"ai local configure --runtime {runtime} --model {shell_argument(model)}"),
					_hint_command(ctx, "ai local status"),
				]},
			)
			ctx.exit(1)
			return
	store = AIConfigStore(ctx.obj["data_dir"])
	try:
		# 先确认旧配置可读、再写密钥、最后写配置（Issue #3103）：密钥路径不可写
		# 时不能先把 provider / base_url 切到 localhost，否则「不要自动重试」的
		# 错误信封与磁盘上的半截更新自相矛盾；与 ai config --api-key 同顺序。
		store.load_config()
		store.save_api_key("local")
		store.save_config(
			ai_provider=runtime,
			ai_model=model,
			ai_base_url=base_url if base_url is not None else RUNTIME_BASE_URLS[runtime],
			ai_temperature=0.3,
			ai_max_tokens=512,
		)
	except AIConfigInvalidError as exc:
		# 坏文件时不能用默认值整文件覆盖，否则其他 AI 设置全部丢失（Issue #1706）。
		handle_error_output(
			ctx,
			"ai.local.configure",
			code="CONFIG_INVALID",
			message=str(exc),
			recoverable=True,
			recovery_action=f"备份并修正或删除 {exc.path} 后重试",
		)
		ctx.exit(1)
		return
	handle_output(
		ctx,
		"ai.local.configure",
		{"runtime": runtime, "model": model, "base_url": store.get_base_url()},
		render=lambda d: render_action_result(
			d, title="ai local configure", next_steps=[
				_hint_command(ctx, "ai local status"),
				_hint_command(ctx, "ai local smoke"),
			]
		),
		hints={"next_actions": [
			_hint_command(ctx, "ai local smoke"),
			_hint_command(ctx, "ai local status"),
		]},
	)


@ai_local_group.command("pull")
@click.option("--model", required=True, help="要下载的模型名称")
@click.option("--confirm-download", is_flag=True, default=False, help="确认下载并接受模型体积与来源")
@click.pass_context
def local_pull_cmd(ctx: click.Context, model: str, confirm_download: bool) -> None:
	"""通过 Ollama 下载模型权重。"""
	if not model.strip():
		handle_error_output(
			ctx,
			"ai.local.pull",
			code="INVALID_PARAM",
			message="--model 不能为空或只包含空白字符",
			recoverable=False,
			recovery_action="传入真实的本地模型名后重试，本次未启动下载子进程",
		)
		ctx.exit(1)
		return
	if not confirm_download:
		handle_error_output(
			ctx,
			"ai.local.pull",
			code="CONFIRM_DOWNLOAD_REQUIRED",
			message="下载模型权重需要显式传 --confirm-download",
			recoverable=True,
			recovery_action=_hint_command(ctx, f"ai local pull --model {shell_argument(model)} --confirm-download"),
		)
	try:
		returncode, stderr_tail, timed_out = _run_ollama_pull(model)
	except OSError as exc:
		# 没装 ollama 时 subprocess 抛 FileNotFoundError，顶层 OSError 网兜会把它归成
		# LOCAL_IO_ERROR（不可恢复、指引去检查目标路径是否可写），而这里已有专门的拉取
		# 失败契约：按 LOCAL_MODEL_PULL_FAILED 返回，指引装好 Ollama 后再试。
		handle_error_output(
			ctx,
			"ai.local.pull",
			code="LOCAL_MODEL_PULL_FAILED",
			message=f"无法启动 ollama：{exc}",
			recoverable=True,
			recovery_action="确认已安装 Ollama 且 ollama 在 PATH 中，然后重新执行",
		)
		return
	if timed_out:
		handle_error_output(
			ctx,
			"ai.local.pull",
			code="LOCAL_MODEL_PULL_FAILED",
			message=(
				f"ollama pull 超过 {_OLLAMA_PULL_TIMEOUT_SECONDS} 秒，已终止下载进程；"
				"模型状态可能不完整，请检查后再重试"
			),
			recoverable=True,
			recovery_action="确认磁盘空间与网络正常后重新执行 ai local pull",
			details={"timeout_seconds": _OLLAMA_PULL_TIMEOUT_SECONDS, "process_terminated": True},
		)
		return
	if returncode != 0:
		handle_error_output(
			ctx,
			"ai.local.pull",
			code="LOCAL_MODEL_PULL_FAILED",
			message=stderr_tail.strip() or "ollama pull 未返回错误输出，退出码非零",
			recoverable=True,
			recovery_action="确认 Ollama 已安装并可访问网络后重试",
		)
	handle_output(
		ctx,
		"ai.local.pull",
		{"status": "installed", "model": model},
		render=lambda d: render_action_result(
			d, title="ai local pull", next_steps=[_hint_command(ctx, "ai local smoke")]
		),
		hints={"next_actions": [_hint_command(ctx, "ai local smoke")]},
	)


@ai_local_group.command("import")
@click.option("--path", "source_path", required=True, type=click.Path(exists=True, path_type=Path), help="本地模型文件或目录路径")
@click.option("--model", required=True, help="导入后登记的模型名称")
@click.pass_context
def local_import_cmd(ctx: click.Context, source_path: Path, model: str) -> None:
	"""导入离线模型文件或目录到本地数据目录。"""
	try:
		imported = import_local_model(ctx.obj["data_dir"], source_path, model)
	except LocalModelManifestError as exc:
		recoverable, recovery_action = error_contract_for_code(exc.code)
		handle_error_output(
			ctx,
			"ai.local.import",
			code=exc.code,
			message=exc.message,
			recoverable=recoverable,
			recovery_action=recovery_action,
		)
	# 只登记模型文件，不改 AI 配置：这里原先会写 ai_provider=custom / ai_base_url=None /
	# ai_model=<导入名> 并覆盖 api_key，把已经配好的 ollama / vLLM 端点清空，下一条
	# AI 命令就直接报「AI 服务未配置」。导入也不该切换当前模型——把一个正在服务的
	# 模型名换成只有权重文件、没有服务在跑的导入名，请求同样必然失败。
	handle_output(
		ctx,
		"ai.local.import",
		asdict(imported),
		render=lambda d: render_action_result(
			d, title="ai local import",
			next_steps=[_hint_command(ctx, f"ai local configure --runtime vllm --model {shell_argument(model)}")],
		),
		hints={
			"next_actions": [
				_hint_command(ctx, f"ai local configure --runtime vllm --model {shell_argument(model)}"),
				_hint_command(ctx, "ai local status"),
			],
			"operator_actions": [
				"用 vLLM / llama.cpp 等 OpenAI 兼容服务加载该模型后，执行上面的 configure 命令把端点写入配置",
			],
		},
	)


@ai_local_group.command("smoke")
@click.pass_context
def local_smoke_cmd(ctx: click.Context) -> None:
	"""调用一次本地 OpenAI-compatible 服务做健康检查。"""
	store = AIConfigStore(ctx.obj["data_dir"])
	config = store.load_config()
	api_key = store.get_api_key()
	base_url = store.get_base_url()
	model = config.get("ai_model")
	# 与 ai chat 的 is_configured() / api_key_is_set() 同口径：纯空白 key 不是
	# 可用凭据，不能带着它调用服务商（Issue #3132）。
	if not api_key or not api_key.strip() or not base_url or model is None:
		provider = store.unresolved_provider()
		message = (
			"本地 AI 服务未配置"
			if provider is None
			else f"本地 AI 服务没有可用端点：provider {provider!r} 未登记或未设置 --base-url"
		)
		handle_error_output(
			ctx,
			"ai.local.smoke",
			code="AI_NOT_CONFIGURED",
			message=message,
			recoverable=True,
			recovery_action=(
				_hint_command(ctx, "ai local configure --runtime ollama --model qwen3:14b")
				+ "，或 "
				+ _hint_command(ctx, "ai config --provider <provider> --base-url <url>")
			),
		)
		return
	# 输出上限用配置值而不是写死的小数：思考模型在几十个 token 内写不完思考，
	# 健康检查应和自动化用同一个上限，「调大 max_tokens」的建议才对它生效。
	# 配置值被手改成数组 / 字符串时按配置损坏给信封，而不是 INTERNAL_ERROR
	# 加「不要重试」（Issue #1196、#1525）。
	try:
		max_tokens = ai_int_setting(config, "ai_max_tokens", 512)
		timeout_seconds = ai_int_setting(config, "ai_timeout_seconds", DEFAULT_AI_TIMEOUT_SECONDS)
		model_value = ai_text_setting(config, "ai_model")
		if not model_value or not model_value.strip():
			# 空 / 纯空白模型名是确定性的本地配置错误（Issue #2862）：status 已按
			# is_configured() 报 configured=false，这里再发请求只会拿到服务商 400
			# 并被归成可重试的 AI_API_ERROR。与主命令 _create_ai_service 同口径拦截。
			raise AIConfigValueError(
				"AI 配置项 ai_model 未设置或为空",
				recovery_hint="ai local configure --runtime ollama --model qwen3:14b",
			)
		model = model_value
		base_url = normalize_base_url(base_url)
	except (AIConfigValueError, ValueError) as exc:
		# 字符串项带 recovery_hint 时给精确修复命令，数值项沿用通用提示。
		hint = getattr(exc, "recovery_hint", None)
		recovery_action = (
			_hint_command(ctx, hint)
			if hint
			else _hint_command(ctx, "ai config --max-tokens 512")
			+ " 或 " + _hint_command(ctx, "ai local configure --runtime ollama --model qwen3:14b")
		)
		handle_error_output(
			ctx,
			"ai.local.smoke",
			code="CONFIG_INVALID",
			message=str(exc),
			recoverable=True,
			recovery_action=recovery_action,
		)
		return
	service = AIService(
		base_url=base_url,
		api_key=api_key,
		model=model,
		temperature=0.1,
		max_tokens=max_tokens,
		timeout_seconds=timeout_seconds,
	)
	try:
		reply = service.chat([
			{"role": "system", "content": "Return a short plain-text health response."},
			{"role": "user", "content": "ping"},
		])
	except AIServiceError as exc:
		handle_error_output(
			ctx,
			"ai.local.smoke",
			code=exc.code,
			message=f"本地 AI 服务调用失败: {exc}",
			recoverable=exc.recoverable,
			recovery_action=recovery_action_for(
				exc,
				"确认本地模型服务已启动后重试",
				config_command=_hint_command(ctx, "ai config"),
			),
		)
		return
	handle_output(
		ctx,
		"ai.local.smoke",
		{"status": "ok", "model": str(model), "reply": reply[:200]},
		render=lambda d: render_action_result(
			d, title="ai local smoke", next_steps=[_hint_command(ctx, "ai analyze-jd --job-id <job_id> --resume <name>")]
		),
		hints={"next_actions": [_hint_command(ctx, "ai analyze-jd --job-id <job_id> --resume <name>")]},
	)
