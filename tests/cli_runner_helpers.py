"""为明确检查独立输出流的测试创建真实 Click 捕获器。"""

from importlib.metadata import version
from inspect import signature

from click.testing import CliRunner


def separated_cli_runner() -> CliRunner:
	"""旧版显式关闭混流；新版使用已经分流的默认行为。"""
	if "mix_stderr" in signature(CliRunner).parameters:
		return CliRunner(mix_stderr=False)
	return CliRunner()


def click_80() -> bool:
	"""Click 8.0 的 CliRunner 把 visible_input 的输入回显固定写到 stdout；新版跟随 err 流。"""
	return version("click") == "8.0.0"
