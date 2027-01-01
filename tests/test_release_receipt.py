"""使用合成制品在无发布权限的进程中演练签收与拒绝。"""

import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
TAG = "v1.2.3"
WHEEL = "boss_agent_cli-1.2.3-py3-none-any.whl"
SDIST = "boss_agent_cli-1.2.3.tar.gz"


@pytest.fixture
def sample(tmp_path):
	script = tmp_path / "scripts/release_receipt.py"
	script.parent.mkdir()
	shutil.copyfile(ROOT / "scripts/release_receipt.py", script)
	receipts = tmp_path / "release-receipts"
	receipts.mkdir()
	dist = tmp_path / "dist"
	dist.mkdir()
	files = {WHEEL: b"wheel fixture", SDIST: b"sdist fixture"}
	receipt = receipts / f"{TAG}.toml"
	receipt.write_text("source_date_epoch = 946684800\n[sha256]\n" + "".join(
		f'"{name}" = "{hashlib.sha256(content).hexdigest()}"\n' for name, content in files.items()
	), encoding="utf-8")
	for name, content in files.items():
		(dist / name).write_bytes(content)

	def invoke(*args):
		return subprocess.run([sys.executable, "-I", str(script), TAG, *args], capture_output=True, text=True, timeout=15)

	return invoke, dist, receipt


def test_verified_batch_passes(sample):
	invoke, dist, _ = sample
	assert invoke("--epoch").stdout.strip() == "946684800"
	result = invoke("--artifacts", dist)
	assert result.returncode == 0, result.stderr


@pytest.mark.parametrize("fault", ["receipt", "entry", "missing", "extra", "wheel", "sdist", "renamed"])
def test_incomplete_or_changed_batch_stops(sample, fault):
	invoke, dist, receipt = sample
	if fault == "receipt":
		receipt.unlink()
	elif fault == "entry":
		receipt.write_text(receipt.read_text().splitlines()[0] + "\n[sha256]\n")
	elif fault == "missing":
		(dist / SDIST).unlink()
	elif fault == "extra":
		(dist / ".unexpected").touch()
	elif fault == "renamed":
		(dist / WHEEL).rename(dist / "wrong.whl")
	else:
		(dist / (WHEEL if fault == "wheel" else SDIST)).write_bytes(b"changed")
	result = invoke("--artifacts", dist)
	assert result.returncode != 0 and "Release receipt rejected" in result.stderr


def test_deeply_nested_receipt_toml_is_rejected(sample):
	invoke, _, receipt = sample
	receipt.write_text("a = " + "[" * 100_000 + "]" * 100_000 + "\n", encoding="utf-8")

	result = invoke("--epoch")

	assert result.returncode != 0
	assert "Release receipt rejected" in result.stderr
	assert "Traceback" not in result.stderr


def test_receipt_symlink_is_rejected(sample, tmp_path):
	invoke, _, receipt = sample
	target = tmp_path / "outside.toml"
	target.write_text(receipt.read_text(encoding="utf-8"), encoding="utf-8")
	receipt.unlink()
	try:
		receipt.symlink_to(target)
	except OSError as exc:
		pytest.skip(f"symlink creation unavailable: {exc}")

	result = invoke("--epoch")
	assert result.returncode != 0
	assert "receipt is not a regular file" in result.stderr


def test_build_script_rejects_constraints_symlink_before_uv(tmp_path):
	project = tmp_path / "project"
	scripts = project / "scripts"
	receipts = project / "release-receipts"
	bin_dir = tmp_path / "bin"
	scripts.mkdir(parents=True)
	receipts.mkdir()
	bin_dir.mkdir()
	shutil.copyfile(ROOT / "scripts/release_receipt.py", scripts / "release_receipt.py")
	shutil.copyfile(ROOT / "scripts/build_accepted_dist.sh", scripts / "build_accepted_dist.sh")
	(receipts / f"{TAG}.toml").write_text(
		f'source_date_epoch = 946684800\n[sha256]\n"{WHEEL}" = "{"0" * 64}"\n"{SDIST}" = "{"0" * 64}"\n',
		encoding="utf-8",
	)
	archive = tmp_path / "archive.tar"
	with tarfile.open(archive, "w") as stream:
		entry = tarfile.TarInfo("release-receipts/v1.2.3.constraints")
		entry.type = tarfile.SYMTYPE
		entry.linkname = "../outside.constraints"
		stream.addfile(entry)
	git = bin_dir / "git"
	git.write_text("#!/bin/sh\ncat \"$ARCHIVE_TAR\"\n", encoding="utf-8")
	git.chmod(0o755)
	uv_marker = tmp_path / "uv-was-called"
	uv = bin_dir / "uv"
	uv.write_text(f"#!/bin/sh\ntouch '{uv_marker}'\n", encoding="utf-8")
	uv.chmod(0o755)
	env = dict(os.environ)
	env["PATH"] = f"{bin_dir}{os.pathsep}{env['PATH']}"
	env["ARCHIVE_TAR"] = str(archive)
	result = subprocess.run(
		["bash", str(scripts / "build_accepted_dist.sh"), TAG, str(tmp_path / "dist")],
		cwd=project,
		env=env,
		capture_output=True,
		text=True,
		timeout=15,
	)
	assert result.returncode != 0
	assert "build constraints are not a regular file" in result.stderr
	assert not uv_marker.exists()


def test_all_publishers_receive_the_verified_batch():
	workflow = yaml.safe_load((ROOT / ".github/workflows/release.yml").read_text(encoding="utf-8"))
	assert workflow["permissions"] == {"contents": "read"}
	jobs = workflow["jobs"]
	preflight = jobs["preflight"]
	assert preflight.get("permissions", workflow["permissions"]) == {"contents": "read"}
	steps = preflight["steps"]
	verify = next(i for i, s in enumerate(steps) if '--artifacts dist' in s.get("run", "") and 'release_receipt.py' in s["run"])
	assert steps[verify + 1]["id"] == "handoff"
	assert steps[verify + 1]["uses"].startswith("actions/upload-artifact@")
	assert preflight["outputs"]["artifact_id"] == "${{ steps.handoff.outputs.artifact-id }}"
	artifact_consumers = {
		name: job
		for name, job in jobs.items()
		if any(step.get("uses", "").startswith("actions/download-artifact@") for step in job.get("steps", []))
	}
	assert set(artifact_consumers) == {"publish-pypi", "container", "release", "registry"}
	for name, job in artifact_consumers.items():
		needs = job["needs"]
		assert "preflight" in (needs if isinstance(needs, list) else [needs])
		steps = job["steps"]
		index = next(i for i, s in enumerate(steps) if s.get("uses", "").startswith("actions/download-artifact@"))
		assert steps[index]["with"]["artifact-ids"] == "${{ needs.preflight.outputs.artifact_id }}"
		assert steps[index]["with"]["path"] == "dist"
		assert steps[index + 1]["run"] == 'python3 scripts/release_receipt.py "$GITHUB_REF_NAME" --artifacts dist'
		for s in steps[:index]:
			assert s.get("uses", "").startswith(("actions/checkout@", "astral-sh/setup-uv@"))
		assert all("uv build" not in s.get("run", "") for s in steps)
	container = "\n".join(s.get("run", "") for s in jobs["container"]["steps"])
	assert "--build-context signed_dist=./dist --build-arg PROJECT_STAGE=accepted" in container
	docker = (ROOT / "Dockerfile").read_text(encoding="utf-8")
	stage = docker.split("FROM deps AS accepted\n")[1].split("\nFROM ")[0]
	assert "COPY --from=signed_dist /*.whl" in stage
	assert "--no-index --no-deps" in stage and "src" not in stage
