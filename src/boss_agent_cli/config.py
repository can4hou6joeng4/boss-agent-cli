import json
import math
import stat
from pathlib import Path
from typing import Any

from boss_agent_cli.automation.config import AutomationConfig
from boss_agent_cli.api.browser_urls import is_valid_cdp_http_url
from boss_agent_cli.services.json_files import path_mode, read_bytes_if_regular

#: 请求间隔默认值。来源：实测评测显示 15 秒间隔连续 3 次 search 会在第 3 次命中
#: code 37（「您的环境存在异常」），90 秒间隔 3/3 通过
#: （docs/research/zhipin-cdp-free-read-path-2026-10-29.md 第七节）。
#: 单条只读命令只发 1 次请求，因此不受影响；受影响的是分页、批量详情这类多请求流程。
DEFAULT_REQUEST_DELAY: tuple[float, float] = (30.0, 60.0)

#: 角色取值域：``--role`` 的 ``Choice``、启动期校验与 ``config set role`` 共用。
#: 三处必须一致，否则 ``config set`` 能写进一个让之后每条命令都启动失败的值。
ROLES: tuple[str, str] = ("candidate", "recruiter")


def _automation_defaults() -> dict[str, Any]:
	"""把 ``AutomationConfig`` 的运行时默认值转成 config.json 形态。

	``boss config list`` 展示的 ``automation.default`` 与解析器的真实默认值必须一致。
	原先这里手写了一份五字段副本，字段删除后副本不会跟着变——``platforms`` 就这样
	留了下来，用户看到却无法生效；新增的七个字段反而看不到。
	"""
	config = AutomationConfig()
	return {
		"mode": config.mode.value,
		"allowed_actions": [action.value for action in config.allowed_actions],
		"human_review_threshold": config.human_review_threshold,
		"auto_execute_threshold": config.auto_execute_threshold,
		"max_actions_per_run": config.max_actions_per_run,
		"max_consecutive_errors": config.max_consecutive_errors,
		"tabs": list(config.tabs),
		"max_per_tab": config.max_per_tab,
		"questionnaire_message": config.questionnaire_message,
		"follow_up_message": config.follow_up_message,
		"reply_strategy": config.reply_strategy.value,
	}


DEFAULTS: dict[str, Any] = {
	"request_delay": list(DEFAULT_REQUEST_DELAY),
	"request_budget_dir": None,
	"request_max_per_minute": 20,
	"request_wait_timeout": 120.0,
	"batch_greet_delay": [2.0, 5.0],
	"daily_greet_limit": 0,
	"log_level": "error",
	"cdp_url": None,
	"browser_source": "auto",
	"export_dir": None,
	"platform": "zhipin",
	"role": "candidate",
	"operating_mode": "assisted",
	"low_risk_mode": True,
	"automation": _automation_defaults(),
	"crawl": {
		"chrome_path": None,
		"cdp_port": None,
		"max_requests": 20,
		"max_details": 50,
		"max_seconds": 600,
		"max_retries": 1,
		"saturation_pages": 3,
	},
}


def merge_crawl_defaults(raw: Any) -> dict[str, Any]:
	"""按运行时口径把用户覆盖合并到 crawl 默认值上（Issue #3606）。

	``crawl`` 命令构造采集设置与 ``config get`` / ``config list`` 的生效值
	展示共用这一入口，避免双实现漂移：只有字典参与合并，其余形状原样返回，
	由调用方按「无法给出可信生效值」处理。
	"""
	merged = dict(DEFAULTS["crawl"])
	if isinstance(raw, dict):
		merged.update(raw)
	return merged


#: ``--cdp-url`` / ``config set cdp_url`` 的取值要求，启动期校验与写配置共用同一句文案。
CDP_URL_REQUIREMENT = "必须是本机回环的 http(s) 调试地址，形如 http://127.0.0.1:9222"


def is_valid_cdp_url(value: str) -> bool:
	"""``cdp_url`` 必须是本机回环的 http(s) 地址。

	``probe_cdp`` 只是把值拼成 ``{base}/json/version`` 交给 httpx：``:::``、
	``http://``、``localhost:9222`` 这类值会让探测稳定失败，doctor 却仍把它原样
	写进 next_actions，Agent 照着再执行一次还是同一个错误。
	"""
	return is_valid_cdp_http_url(value)


def expand_budget_directory(value: str) -> Path:
	"""把 ``request_budget_dir`` 展开成绝对路径，未知用户的 ``~user`` 按配置错误处理。

	``Path.expanduser`` 在系统里查不到该用户时抛 ``RuntimeError``：启动期它会让整条
	命令冲出 traceback（连信封都没有），运行期则会把配置问题报成可重试的网络错误。
	"""
	try:
		path = Path(value).expanduser()
	except RuntimeError as exc:
		raise ValueError(
			f"request_budget_dir 的家目录写法无法展开（{exc}）：{value!r}；请改用绝对路径或 ~/ 开头的当前用户路径"
		) from exc
	if not path.is_absolute():
		raise ValueError("request_budget_dir 必须是非空绝对路径或 null")
	return path


def _finite_number(value: Any) -> bool:
	"""数值且可安全转成 float。

	合法 JSON 的大整数（4300 位以内，``json.loads`` 正常解析）在 ``math.isfinite``
	里转 float 会抛 ``OverflowError``；与 ``inf`` 同等按「无效」处理，不能落成
	``INTERNAL_ERROR``（Issue #1230）。
	"""
	if isinstance(value, bool) or not isinstance(value, (int, float)):
		return False
	try:
		return math.isfinite(value)
	except OverflowError:
		return False


def validate_request_config(cfg: dict[str, Any]) -> None:
	"""Validate local pacing limits before they reach a transport or persistence."""
	for key in ("request_delay", "batch_greet_delay"):
		value = cfg.get(key, DEFAULTS[key])
		if (
			not isinstance(value, (list, tuple))
			or len(value) != 2
			or not all(_finite_number(item) for item in value)
			or not 0 <= value[0] <= value[1]
		):
			raise ValueError(f"{key} 必须包含两个有限数值，且满足 0 <= 下限 <= 上限")
	limit = cfg.get("request_max_per_minute", DEFAULTS["request_max_per_minute"])
	if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
		raise ValueError("request_max_per_minute 必须是正整数")
	daily_limit = cfg.get("daily_greet_limit", DEFAULTS["daily_greet_limit"])
	if isinstance(daily_limit, bool) or not isinstance(daily_limit, int) or daily_limit < 0:
		raise ValueError("daily_greet_limit 必须是非负整数")
	seconds = cfg.get("request_wait_timeout", DEFAULTS["request_wait_timeout"])
	if not _finite_number(seconds) or seconds <= 0:
		raise ValueError("request_wait_timeout 必须是有限正数")
	directory = cfg.get("request_budget_dir")
	if directory is not None:
		if not isinstance(directory, str) or not directory.strip():
			raise ValueError("request_budget_dir 必须是非空绝对路径或 null")
		path = expand_budget_directory(directory)
		# 已存在的路径必须是目录：指向普通文件时之后每条命令都会在启动期
		# 失败，连恢复都要求用户先手工修文件（Issue #1822）。path_mode 跟随
		# 指向目录的符号链接，只拒绝解析后仍是普通文件 / 特殊文件的路径（Issue #3312）。
		try:
			mode = path_mode(path)
		except OSError as exc:
			raise ValueError(f"request_budget_dir 的路径状态无法读取（{exc}）：{path}") from exc
		if mode is not None and not stat.S_ISDIR(mode):
			raise ValueError(f"request_budget_dir 指向的路径已存在但不是目录：{path}；请换成目录路径，或用 null 清空该设置")


def load_config(config_path: Path | None) -> dict[str, Any]:
	cfg = dict(DEFAULTS)
	user_cfg: dict[str, Any] = {}
	if config_path:
		raw = read_bytes_if_regular(config_path)
		if raw is not None:
			try:
				user_cfg = json.loads(raw)
			except ValueError as exc:
				# ValueError 覆盖 JSONDecodeError / UnicodeDecodeError，以及 Python
				# 3.11+ 对超长整数字面量的位数上限；只有 JSONDecodeError 带行列。
				# 这份文件坏掉时所有命令都在启动阶段退出，连 config reset 也跑不了：
				# 消息必须给出文件路径和行列，让用户知道要改哪份文件、怎么恢复。
				position = (
					f"第 {exc.lineno} 行第 {exc.colno} 列：" if isinstance(exc, json.JSONDecodeError) else ""
				)
				raise ValueError(
					f"{config_path} 不是合法 JSON（{position}{exc}）："
					"修正该文件或删除它后重试；删除后所有配置回到默认值"
				) from exc
			except RecursionError as exc:
				raise ValueError(
					f"{config_path} 不是合法 JSON（嵌套层级过深）："
					"修正该文件或删除它后重试；删除后所有配置回到默认值"
				) from exc
			if not isinstance(user_cfg, dict):
				raise ValueError(f"{config_path} 必须是 JSON 对象")
			cfg.update(user_cfg)
	mode = user_cfg.get("operating_mode")
	# 非字符串容器（[] / {} / ["assisted"]）不可哈希，直接 `not in` 会抛
	# TypeError：启动期所有命令（含 config reset）都失败，而 "bogus" / 123
	# 却安静回退默认值。与既有口径对齐，非字符串一律走回退分支（Issue #1450）。
	if not isinstance(mode, str) or mode not in {"assisted", "research"}:
		if "low_risk_mode" in user_cfg:
			mode = "research" if user_cfg["low_risk_mode"] is False else "assisted"
		else:
			mode = DEFAULTS.get("operating_mode", "assisted")
	if not isinstance(mode, str) or mode not in {"assisted", "research"}:
		mode = "assisted"
	cfg["operating_mode"] = mode
	return cfg
