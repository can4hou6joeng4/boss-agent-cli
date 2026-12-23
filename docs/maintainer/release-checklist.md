# Release Checklist

Use this checklist before publishing a release tag.

## 0. Release cadence

Patch releases are batched. Accumulate fixes under `[Unreleased]` and publish
when a batch is ready or at a daily cadence; do not publish a patch for every
merged PR. Security, data-loss, or platform-risk-classification fixes may ship
immediately. Patch numbers have no cap (`3.4.679` is valid); use minor versions
for feature batches and major versions for breaking changes.

## 1. Confirm scope

- Release-note writing discipline: `docs/releases/<version>.md` is written once on release day and is never edited while the batch is still accumulating; during development, changes land in the `CHANGELOG.md` `[Unreleased]` section and only move into a dated version section (with its release note) when the batch ships. This keeps CHANGELOG, release notes and GitHub Releases from drifting into three competing records.
- The release has a single coherent theme.
- Breaking changes are called out in `CHANGELOG.md`.
- `docs/releases/<version>.md` exists and is Release-page ready: repository links are absolute and pinned to `v<version>`; `release.yml` validates the file before building.
- `pyproject.toml` `[project.urls]` keeps `Changelog` and `Releases` entries pointing at `CHANGELOG.md` and GitHub Releases.
- CLI JSON envelope changes are documented.
- `boss schema --format native` still describes the released capability surface.
- `llms.txt` 的 `Current version` 与能力计数（顶层命令 / 一级招聘者子命令 / MCP 工具）已随本次发版更新；`tests/test_agent_docs.py` 会对照代码校验，漏改会直接失败。
- `SECURITY.md` 的支持版本表已更新到当前 minor（< 当前 minor 标为不再支持）；`tests/test_open_source_docs.py` 会校验。
- GitHub Pages 站点（`demo/index.html` 的版本链接与指标、`demo/llms.txt` 的版本与计数）已同步；`tests/test_agent_docs.py` 会校验（`demo/keynote-animation` 等发布素材是历史版本，不随发版修改）。
- `ROADMAP.md` / `ROADMAP.en.md` 只记录方向与里程碑，发版时无需改动；`tests/test_agent_docs.py` 会断言它们链接到 `CHANGELOG.md` 与 GitHub Releases，且不重新长出逐版本列表。
- `server.json` 的 `version` 与 OCI package identifier 已更新到本次版本；`tests/test_mcp_registry_manifest.py` 会对照 `__version__` 校验，漏改会失败。
- 发版后确认 GHCR 镜像可匿名拉取（`v3.9.69` 实测公开；若某次推送后变为私有，在 GitHub Packages 的包设置里设为 public，再重跑失败的 `registry` job）；PyPI 项目侧注册 `release.yml` 的 trusted publisher 后，新版本应显示 Attestations，届时可移除 `PYPI_API_TOKEN` secret。

### Independent artifact acceptance

Freeze the tracked source first. With uv 0.13.12 and Python 3.11.15, build from `git archive HEAD` using the version's build constraints and a fixed `SOURCE_DATE_EPOCH`. Hand off the wheel and sdist privately for independent acceptance. Only after acceptance add `release-receipts/v<version>.toml` with the integer `source_date_epoch` and a `[sha256]` table mapping both exact, quoted filenames to their accepted digests. Do not generate the receipt during publication. The receipt directory is excluded from both distributions. Rebuild and compare again after recording it; changed bytes require new acceptance, not a checksum refresh.

The tag workflow rejects missing or extra files and mismatches before any release channel runs. Each publishing job downloads the preflight artifact by ID and verifies it against the receipt again. The release image installs that wheel, not a source rebuild.

## 2. Local verification

```bash
uv sync --all-extras --locked
uv run pytest tests/ -q
uv run ruff check src/ tests/ scripts/ mcp-server/
uv run mypy src/boss_agent_cli
uv run pre-commit run --all-files --show-diff-on-failure
uv run boss --help
uv run boss schema --format native
BOSS_SMOKE_DRY_RUN=1 uv run python scripts/smoke_p0.py
uv run python evals/run_eval.py --mode fixture
git diff --check
```

## 3. Sensitive data check

- No cookies, tokens, phone numbers, WeChat IDs, real names, company-private data, or live `security_id` values appear in commits.
- Issue and smoke-test examples use redacted placeholders.
- Release notes do not include raw live command output.
- Demo files do not expose private account information.

## 4. Package check

```bash
uv build --out-dir dist/release-check
uv run python scripts/verify_release.py --artifacts dist/release-check --json
uv run python scripts/verify_release.py --artifacts dist/release-check --fresh-install --python 3.11.15 --require-clean --json
```

Use a dedicated output directory containing exactly one wheel and one sdist for the
current version. The default verification reads archives without extracting them,
checks versions/metadata/file paths, and reports SHA-256 hashes. It does not install
packages or contact a package index. `--fresh-install` explicitly enables dependency
resolution in a temporary environment without `uv.lock`, then checks installed CLI
and MCP behavior without calling the recruitment platform.

Every archive member must also correspond to a git-tracked path (`PKG-INFO` is the
build-generated exception). The build backend reads only the project-root
`.gitignore`, not `.git/info/exclude`, so locally excluded drafts, assets or tests
silently land in the sdist — a local v3.3.0 build grew the source archive from
6.5 MB to 78 MB this way while `--require-clean` still passed. Build release
artifacts from a clean worktree (or verify before publishing) so the local result
matches CI.

The report distinguishes `passed`, `failed`, and `not_run`. A successful default
check with `git.clean=false` is development evidence, not release readiness. Before
publishing, use `--require-clean`. Before pushing the tag, rerun this check with
`--tag vX.Y.Z` from the synced `master` worktree; a green check in a release
worktree is not evidence that the tag targets `master`. The script never creates or pushes
Git tags and does not replace the local quality baseline or fixture eval. `uv run python evals/run_eval.py --mode
fixture` is a pure local scoring pass and may be run inside an active agent
session; only `--mode external`, which launches an external runner, needs a
standalone terminal.

`--require-master` checks that `HEAD` is an ancestor of `origin/master` (i.e. the
tag points at a commit reachable from the master tip). It does **not** require
`HEAD` to equal the `origin/master` tip. Before tagging, confirm yourself that
`master` is the expected commit (see the tag-target check in section 5).

The tag-triggered `release.yml` fetches full history, reruns ruff, mypy,
pre-commit, the CLI/schema smoke tests, and the full offline test suite before
building the accepted distributions. It then verifies the artifacts with
`--artifacts dist --tag "$GITHUB_REF_NAME" --require-clean --require-master`
and checks the release receipt. A tag that does not match `pyproject.toml`, a
commit that is not an ancestor of `origin/master`, or an incomplete sdist fails
before anything reaches PyPI.
The release build installs dependencies without restoring any cache; the
reasons are in `docs/maintainer/branch-protection.md` under "Workflow rules".

## 5. Publish

Tag immediately after the release PR is squash-merged to `master`, in the same
session; do not defer tagging to a later batch. Never tag from a release worktree
or a local pre-merge commit: it can have the same tree (and therefore the same
version) as the squash merge commit, so artifact checks cannot tell them apart.

Re-sync and confirm the tag target on `master` first:

```bash
git fetch origin
git switch master
git pull --ff-only
git log -1 --format='%H %s'   # must be "chore: 发布 X.Y.Z (#<PR>)"
```

Create the tag with an explicit ref so the current worktree cannot decide the
target, then verify and push it:

```bash
git tag -a vX.Y.Z -m "vX.Y.Z" origin/master
test "$(git rev-parse 'vX.Y.Z^{commit}')" = "$(git rev-parse origin/master)"
uv run python scripts/verify_release.py --artifacts dist/release-check --tag vX.Y.Z --require-clean --require-master --json
git push origin vX.Y.Z
```

The tag workflow runs the preflight gates and builds the accepted artifacts first.
Stable tags then publish to PyPI and push the versioned GHCR image in parallel;
only after both channels succeed does the workflow create the public GitHub Release.
A failed PyPI or GHCR run leaves no Release page advertising an unavailable install
path. The Release is first created as a draft, both accepted distribution assets are
uploaded, and a final explicit step publishes the draft; a rerun never exposes a
prerelease with only one asset. The preflight handoff artifact uses
`overwrite: true`, so retrying a run cannot fail on the fixed artifact name.

PyPI publishing is idempotent across reruns:

```bash
uv publish --trusted-publishing automatic --check-url https://pypi.org/simple dist/*.whl dist/*.tar.gz
```

`--check-url` asks the simple index which files already exist and skips
byte-identical uploads before publishing; after an upload error uv checks the index
again. That makes a rerun after a partial upload continue with the missing files.
A same-name file with different bytes is not silently replaced.
While the `PYPI_API_TOKEN` secret is configured, `UV_PUBLISH_TOKEN` makes `uv` use
token authentication and no OIDC attestations are produced. After the PyPI trusted
publisher is configured, remove that secret to switch to OIDC; until then keep it,
because deleting the only publication credential would break stable releases.

Prerelease tags (`vX.Y.ZrcN` / `vX.Y.ZbN`) still run the full preflight and artifact
checks, but do not publish to PyPI, do not push GHCR `latest`, and do not publish to
the MCP Registry. Their GitHub Release is marked `prerelease` with
`make_latest: false`. They still upload the accepted wheel/sdist for testing through
the same draft-then-publish flow.

The workflow verifies the `mcp-publisher` Linux amd64 archive against the pinned
SHA-256 for v1.8.21 before installation and derives the OCI image address from
`${GITHUB_REPOSITORY,,}` rather than a hard-coded owner. Registry publication remains
non-blocking because it is a discovery channel; if it fails, the job writes a
recovery notice to the workflow summary. Confirm the GHCR package is public, then
rerun the failed `registry` job without republishing the other channels.

The GitHub Release body comes from `docs/releases/<version>.md` via `body_path`
while `generate_release_notes: true` keeps GitHub's generated PR list. The action
prepends the tracked body to the generated list, and reruns regenerate both from
the same tag. Release-note links that point inside this repository must use
`https://github.com/can4hou6joeng4/boss-agent-cli/blob/v<version>/...`, not relative
paths that break on the Release page.

## 6. Post-release

- Confirm the GitHub Release exists.
- Confirm the release body contains `docs/releases/<version>.md` followed by the generated PR list.
- Confirm repository links in the release body use the `blob/v<version>/` prefix and resolve.
- Confirm PyPI shows the new version.
- Confirm the GitHub Release and PyPI badges only advance after the stable channels finish; a prerelease must not update the PyPI version/download badges or GHCR `latest`.
- Confirm `uv tool install --upgrade boss-agent-cli` can install the release.
- Verify the published version in a fresh temporary environment (replace `X.Y.Z`):

  ```bash
  uv run python scripts/verify_release.py --pypi-version X.Y.Z --python 3.11.15 --json
  ```

  This explicitly downloads packages from PyPI, checks CLI/MCP contracts, and
  leaves the user's installed tools and credentials unchanged. A failure right
  after publishing can come from index propagation rather than a real conflict;
  the report keeps the tail of the failing command's stderr (credentials are
  redacted before the per-line truncation), so uv's own diagnostic distinguishes
  the two before you decide whether to retry.
- Create follow-up issues for known limitations instead of hiding them in release notes.
