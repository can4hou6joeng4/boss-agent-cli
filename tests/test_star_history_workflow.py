from __future__ import annotations

import importlib.util
from pathlib import Path
from unittest.mock import Mock

import pytest
import yaml


ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github/workflows/star-history.yml"
VALIDATOR = ROOT / "scripts/validate_star_history_svg.py"


def _workflow() -> dict:
	return yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))


def _module(path: Path = VALIDATOR, name: str = "validate_star_history_svg"):
	spec = importlib.util.spec_from_file_location(name, path)
	assert spec is not None and spec.loader is not None
	module = importlib.util.module_from_spec(spec)
	spec.loader.exec_module(module)
	return module


def test_star_history_splits_read_and_write_tokens_across_jobs():
	workflow = _workflow()
	assert workflow["permissions"] == {}
	generation = workflow["jobs"]["generate"]
	publish = workflow["jobs"]["publish"]
	assert generation["permissions"] == {"contents": "read"}
	assert publish["permissions"] == {"actions": "read", "contents": "read"}
	assert "mystarhistory.py" in str(generation)
	fetch = next(step for step in generation["steps"] if step.get("name") == "Fetch stargazer timestamps")
	assert fetch["env"]["GH_TOKEN"] == "${{ secrets.STAR_HISTORY_TOKEN }}"
	generate = next(step for step in generation["steps"] if step.get("name") == "Generate light and dark SVGs without credentials")
	assert "env" not in generate
	checkout = next(step for step in publish["steps"] if str(step.get("uses", "")).startswith("actions/checkout@"))
	assert checkout["with"]["persist-credentials"] is False
	assert "token" not in checkout["with"]
	assert "STAR_HISTORY_TOKEN" not in str(checkout)
	commit = next(step for step in publish["steps"] if step.get("name") == "Commit changed SVGs")
	assert commit["env"]["GH_TOKEN"] == "${{ secrets.STAR_HISTORY_TOKEN }}"
	assert "gh auth setup-git" in commit["run"]
	assert "mystarhistory.py" not in str(publish)
	assert publish["needs"] == "generate"


def test_star_history_artifact_contains_only_expected_svg_paths():
	workflow = _workflow()
	steps = workflow["jobs"]["generate"]["steps"]
	upload = next(step for step in steps if str(step.get("uses", "")).startswith("actions/upload-artifact@"))
	assert upload["with"]["path"].splitlines() == [
		"docs/assets/star-history.svg",
		"docs/assets/star-history-dark.svg",
	]


def test_generated_checked_in_svgs_pass_security_validation():
	module = _module()
	for name in ("star-history.svg", "star-history-dark.svg"):
		module.validate_svg(ROOT / "docs/assets" / name)


def test_generator_adapter_uses_preloaded_dates_without_network(tmp_path, monkeypatch):
	module = _module(ROOT / "scripts/generate_star_history.py", "generate_star_history")
	date_file = tmp_path / "dates.txt"
	date_file.write_text("2026-02-01T00:00:00Z\n2026-01-01T00:00:00Z\n", encoding="utf-8")
	script = tmp_path / "mystarhistory.py"
	script.write_text("generate_svg = None\n", encoding="utf-8")
	output = tmp_path / "star-history.svg"
	generate = Mock()
	monkeypatch.setattr(
		module.runpy,
		"run_path",
		Mock(return_value={"generate_svg": generate, "normalize_color": lambda value: value}),
	)

	result = module.main([
		"--script", str(script),
		"--dates", str(date_file),
		"--repo", "owner/repo",
		"--output", str(output),
	])

	assert result == 0
	assert generate.call_args.args[1] == ["2026-01-01T00:00:00Z", "2026-02-01T00:00:00Z"]
	assert generate.call_args.kwargs == {"dark": False}


def test_generator_adapter_rejects_invalid_timestamp_without_loading_script(tmp_path, monkeypatch):
	module = _module(ROOT / "scripts/generate_star_history.py", "generate_star_history")
	date_file = tmp_path / "dates.txt"
	date_file.write_text("not-a-timestamp\n", encoding="utf-8")
	script = tmp_path / "mystarhistory.py"
	script.write_text("pass\n", encoding="utf-8")
	load_script = Mock()
	monkeypatch.setattr(module.runpy, "run_path", load_script)

	result = module.main([
		"--script", str(script),
		"--dates", str(date_file),
		"--repo", "owner/repo",
		"--output", str(tmp_path / "star-history.svg"),
	])

	assert result == 1
	load_script.assert_not_called()


@pytest.mark.parametrize(
	"payload",
	[
		'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>',
		'<svg xmlns="http://www.w3.org/2000/svg"><rect onclick="alert(1)" /></svg>',
		'<svg xmlns="http://www.w3.org/2000/svg"><image href="https://evil.example/x.svg" /></svg>',
		'<svg xmlns="http://www.w3.org/2000/svg"><animate attributeName="href" to="javascript:alert(1)" /></svg>',
		'<svg xmlns="http://www.w3.org/2000/svg"><rect fill="url(https://evil.example/a.svg#paint)" /></svg>',
		'<svg xmlns="http://www.w3.org/2000/svg"><style>.x { fill: url(data:image/svg+xml,evil) }</style></svg>',
	],
)
def test_svg_validator_rejects_active_or_external_content(tmp_path, payload):
	module = _module()
	path = tmp_path / "star-history.svg"
	path.write_text(payload, encoding="utf-8")
	with pytest.raises(ValueError):
		module.validate_svg(path)
