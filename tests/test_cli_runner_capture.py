"""同一次调用真实写入两条流，防止测试捕获器掩盖 stdout 污染。"""

import json
from inspect import signature

import click
import pytest
from click.testing import CliRunner
from cli_runner_helpers import separated_cli_runner
from test_agent_error_contract import _assert_single_stdout_json_error


def test_separated_runner_preserves_both_streams_and_native_output():
	@click.command()
	def command():
		click.echo('{"synthetic": true}')
		click.echo("合成 stderr 警告", err=True)
		click.echo("合成 stdout 尾行")

	result = separated_cli_runner().invoke(command)
	assert type(result) is click.testing.Result
	assert result.exit_code == 0
	assert result.stdout == '{"synthetic": true}\n合成 stdout 尾行\n'
	assert result.stderr == "合成 stderr 警告\n"
	assert result.stdout_bytes == result.stdout.encode()
	assert result.stderr_bytes == result.stderr.encode()
	# output 的原生语义曾变化；两条独立流必须始终保留精确内容。
	if "mix_stderr" in signature(CliRunner).parameters:
		assert result.output == result.stdout
	else:
		assert result.output == '{"synthetic": true}\n合成 stderr 警告\n合成 stdout 尾行\n'


def test_stdout_only_contract_rejects_real_stderr_pollution():
	payload = {
		"ok": False, "schema_version": "2.0", "command": "boss", "data": None,
		"pagination": None, "hints": None,
		"error": {"code": "INVALID_PARAM", "message": "合成错误", "recoverable": False, "recovery_action": "合成恢复"},
	}

	@click.command()
	@click.option("--warn", is_flag=True)
	def command(warn):
		click.echo(json.dumps(payload))
		if warn:
			click.echo("合成意外 stderr", err=True)
		raise click.exceptions.Exit(1)

	runner = separated_cli_runner()
	clean = runner.invoke(command)
	assert _assert_single_stdout_json_error(clean, command="boss") == payload
	result = runner.invoke(command, ["--warn"])
	assert result.exit_code == 1
	assert result.stdout == clean.stdout
	assert json.loads(result.stdout) == payload
	assert result.stderr == "合成意外 stderr\n"
	with pytest.raises(AssertionError):
		_assert_single_stdout_json_error(result, command="boss")


def test_separated_runner_keeps_stderr_only_output_out_of_stdout():
	@click.command()
	def command():
		click.echo("仅合成 stderr", err=True)

	result = separated_cli_runner().invoke(command)
	assert result.exit_code == 0
	assert result.stdout == ""
	assert result.stderr == "仅合成 stderr\n"
