# Release Checklist

Use this checklist before publishing a release tag.

## 判定原则（先读这一节）

### 1. 一律问脚本，不凭记忆或 git 历史推断

将 `X.Y.Z` 换成目标版本，分别核对回执、远端标签和 PyPI 安装结果。第一条读取本地回执，
后两条要访问远端。查询失败时先排查原因，不能据此认定版本尚未发布。

```bash
# 回执格式有效时打印 SOURCE_DATE_EPOCH。回执缺失、无效或标签语法有误时退出码为 1。
uv run python scripts/release_receipt.py vX.Y.Z --epoch

# 只有退出码为 0 时才能判断标签是否存在。有输出表示存在，无输出表示不存在。
git ls-remote --tags --refs origin 'refs/tags/vX.Y.Z'

# 报告 JSON 的 ok 为 true 才能证明可安装。安装或探针失败也可能发生在已发布的版本上。
uv run python scripts/verify_release.py --pypi-version X.Y.Z --json
```

`release-receipts/<tag>.toml` 只由人工在独立验收通过后追加。`release_receipt.py` 不生成回执，
也不执行发布。新增或变更回执或构建约束（`.constraints`）时，文件名中的 tag 必须与
`pyproject.toml` 推导的 tag 一致。可在发布分支本地自测。

```bash
git diff --name-only --diff-filter=ACMR origin/master...HEAD > /tmp/changed.txt
uv run python scripts/check_receipt_tags.py --changed-files /tmp/changed.txt --pyproject pyproject.toml --print-only
```

该脚本失败时会在退出信息里写明修法（一次 PR 只能校验一个回执；回执与版本 bump 必须同 PR）。

### 2. 双通道：对话确认 vs 无人值守

发版有两条通道，先分清自己处在哪一条：

- **人在场（对话里说「发版」「发个版本」）**：按检查点逐段确认后再动手，不要一路跑到底。至少
  在这些位置停下等回复：确认范围（第 1 节）→ 本地验证结果（第 2、3 节）→ 产物验收与回执
  （第 4 节）→ 推 tag 前（第 5 节）。每次停下时报清当前小节、已通过的检查和下一步。
- **明确指令的无人值守发版**：自行完成可判断的步骤，遇到硬情形时停下。推 tag 前仍须确认授权明确覆盖本次版本和操作。

无人值守通道只在下列**硬情形**停下，其余情况自行决策并继续：

| 硬情形 | 为什么必须停 |
| --- | --- |
| 发布前未在干净的 `master` 工作树上，或 `HEAD`、`origin/master` 与发布 PR 合并提交不一致 | 发布提交的来源不明，产物证据不成立 |
| 远端已有 `v<version>` tag、PyPI 已有该版本，或查询失败导致状态不明 | 先核对各渠道的实际状态，避免重复发布 |
| 跳号（本次版本号与 `pyproject.toml`、回执、既有版本序列不衔接） | 版本号选择是产品决策，不是脚本能推断的 |
| 合并冲突（发布 PR squash 合并、`git pull --ff-only` 或 rebase 冲突） | 冲突解决会改变发布提交的内容 |
| 产物已外发后才失败（PyPI、GHCR 或 GitHub Release 已发布后任一步失败） | 对外可见的部分已经产生，只能人工决定补救口径 |
| 同一个问题修了两轮仍失败 | 继续尝试只是掩盖问题，需要人重新判断根因 |

停下的时候必须写清三件事，缺一不可：

1. **停在哪一步**：对应本清单的小节与具体命令（例：第 5 节 `git push origin vX.Y.Z` 之前）。
2. **现场什么样**：实际执行的命令与关键输出，或 `verify_release.py` 报告里失败的 `steps` 名称与
   `error` 字段；不写「失败了」这类没有现场信息的结论。
3. **回来后怎么接**：恢复入口与前置条件（例：先 `git fetch origin` 确认 master 已同步，再重跑
   `--tag vX.Y.Z --require-clean --require-master`，绿了才推 tag）。

### 3. 推 tag = 对外发布，授权按次生效

`git push origin vX.Y.Z` 会触发工作流，推送 GHCR 版本镜像、创建公开 GitHub Release。
稳定版还会发布到 PyPI、更新 GHCR `latest` 和 MCP Registry。同名 PyPI 文件无法覆盖。
因此推 tag 的授权**只对当次生效**——与仓库 `AGENTS.md` 的一次性授权底线一致，以前说过「可以发版」
不算数，上一个版本批过也不算数，无人值守通道的通用授权同样不覆盖这一次。每次推 tag 前都要拿到
针对「这一个版本、这一次操作」的明确授权，并在回报中写明授权来自哪一次对话。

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
- `release.yml` checks that `docs/releases/<version>.md` exists and is non-empty. The preflight test suite rejects relative Markdown links and checks that repository file links point to `v<version>`. Confirm that the links resolve.
- 破坏性变更（信封 / schema / 本地持久状态）的升级说明与迁移映射已随变更 PR 落地，本节只做核对与汇总：见 `docs/maintainer/upgrade-guide.md`（[English](upgrade-guide.en.md)）。缺映射表的变更不进入发版批次。
- `pyproject.toml` `[project.urls]` keeps `Changelog` and `Releases` entries pointing at `CHANGELOG.md` and GitHub Releases.
- CLI JSON envelope changes are documented.
- `boss schema --format native` still describes the released capability surface.
- `llms.txt` 的 `Current version` 与能力计数（顶层命令 / 一级招聘者子命令 / MCP 工具）已随本次发版更新；`tests/test_agent_docs.py` 会对照代码校验，漏改会直接失败。
- `SECURITY.md` 的支持版本表已更新到当前 minor（< 当前 minor 标为不再支持）；`tests/test_open_source_docs.py` 会校验。
- GitHub Pages 站点（`demo/index.html` 的版本链接与指标、`demo/llms.txt` 的版本与计数）已同步；`tests/test_agent_docs.py` 会校验（`demo/keynote-animation` 等发布素材是历史版本，不随发版修改）。
- `ROADMAP.md` / `ROADMAP.en.md` 只记录方向与里程碑，发版时无需改动；`tests/test_agent_docs.py` 会断言它们链接到 `CHANGELOG.md` 与 GitHub Releases，且不重新长出逐版本列表。
- `server.json` 的 `version` 与 OCI package identifier 已更新到本次版本；`tests/test_mcp_registry_manifest.py` 会对照 `__version__` 校验，漏改会失败。
- 发版后确认本次版本的 GHCR 镜像可匿名拉取；若某次推送后变为私有，在 GitHub Packages 的包设置里设为 public，再重跑失败的 `registry` job。PyPI 项目侧注册 `release.yml` 的 trusted publisher 后，新版本应显示 Attestations，届时可移除 `PYPI_API_TOKEN` secret。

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
uv run python evals/run_eval.py --mode fixture --results-dir "${TMPDIR:-/tmp}/boss-eval-results"
uv run python scripts/check_diff_whitespace.py --base origin/master
```

The P0 smoke dry-run, fixture eval, and whitespace gate
(`scripts/check_diff_whitespace.py`, which covers unstaged/staged edits and
committed changes against the merge-base rather than only a clean worktree) are
also enforced by the `ci.yml` lint job and the `release.yml` preflight job.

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
pre-commit, the CLI/schema smoke tests, the full offline test suite, the P0
smoke dry-run, the fixture eval (report written to `$RUNNER_TEMP`), and
the whitespace gate (`scripts/check_diff_whitespace.py` against the previous
release tag, falling back to the parent commit) before building the accepted
distributions. It then verifies the artifacts with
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

Sync `master` and compare the printed commit SHA with the release PR's squash merge commit.

```bash
set -euo pipefail
git fetch origin
git switch master
git pull --ff-only
git log -1 --format='%H %s'
```

Run the following block only after confirming the merge commit and authorization
to push this specific version. Replace `X.Y.Z` with the release version. Stop if
the remote tag exists or the lookup fails. The build uses tracked files from
`HEAD`, the pinned constraints and the receipt's epoch. It verifies both SHA-256
digests in a new directory before creating the tag. If the push times out, check
the remote tag and workflow status before taking any further action.

```bash
set -euo pipefail
tag=vX.Y.Z
test "$(git branch --show-current)" = master
head=$(git rev-parse --verify HEAD)
test "$head" = "$(git rev-parse --verify refs/remotes/origin/master)"
remote_tag=$(git ls-remote --tags --refs origin "refs/tags/$tag")
test -z "$remote_tag"
mkdir -p "$PWD/dist"
accepted_dir="$PWD/dist/accepted-$tag"
test ! -e "$accepted_dir"
bash scripts/build_accepted_dist.sh "$tag" "$accepted_dir"
uv run python scripts/verify_release.py --artifacts "$accepted_dir" --require-clean --require-master --json
# Recheck the independently accepted SHA-256 receipt before consuming the tag.
uv run python scripts/release_receipt.py "$tag" --artifacts "$accepted_dir"
git tag -a "$tag" -m "$tag" "$head"
test "$(git rev-parse --verify "refs/tags/$tag^{commit}")" = "$head"
uv run python scripts/verify_release.py --artifacts "$accepted_dir" --tag "$tag" --require-clean --require-master --json
git push origin "refs/tags/$tag"
```

The tag workflow runs the preflight gates and builds the accepted artifacts first.
Stable tags then publish to PyPI and push the versioned GHCR image in parallel;
only after both channels succeed does the workflow create the public GitHub Release.
The separate promote-latest job serializes stable-pointer updates and scans all
published stable releases before selecting the greatest semantic version. This keeps
every tag run independent while preventing a slower older run from moving GHCR or
GitHub Release latest backwards; a surviving queued promotion can catch up to the
highest release already published.
A failed PyPI or GHCR run leaves no Release page advertising an unavailable install
path. The Release is first created as a draft, both accepted distribution assets are
uploaded, and a final explicit step publishes the draft; a rerun never exposes a
prerelease with only one asset. The preflight handoff artifact uses
`overwrite: true`, so retrying a run cannot fail on the fixed artifact name.

The `publish-pypi` job runs `uv publish` with `--check-url https://pypi.org/simple`
on the files downloaded from preflight and verified against the independent
receipt. Keep publication in that job. The index check skips byte-identical files
and repeats after an upload error, so a rerun can resume a partial upload.
PyPI rejects a file with the same name and different contents.
While the `PYPI_API_TOKEN` secret is configured, `UV_PUBLISH_TOKEN` makes `uv` use
token authentication and no OIDC attestations are produced. After the PyPI trusted
publisher is configured, remove that secret to switch to OIDC; until then keep it,
because deleting the only publication credential would break stable releases.

Prerelease tags (`vX.Y.ZaN` / `vX.Y.ZbN` / `vX.Y.ZrcN`) still run the full preflight and artifact
checks, but do not publish to PyPI, do not push GHCR `latest`, and do not publish to
the MCP Registry. Their GitHub Release is marked `prerelease` with
`make_latest: false`. They still upload the accepted wheel/sdist for testing through
the same draft-then-publish flow.

The workflow verifies the `mcp-publisher` Linux amd64 archive against the pinned
SHA-256 for v1.8.21 before installation and derives the OCI image address from
`${GITHUB_REPOSITORY,,}` rather than a hard-coded owner. Registry publication remains
non-blocking because it is a discovery channel; if it fails, the job writes a
recovery notice to the workflow summary. The other three channels have already
published the release. Confirm GHCR package visibility and obtain approval before
rerunning only the failed `registry` job.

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
- Confirm GHCR latest and GitHub Release latest point to the highest published stable version.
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
