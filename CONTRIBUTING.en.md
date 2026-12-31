# Contributing

Thanks for your interest in `boss-agent-cli`! This guide is the English companion of [CONTRIBUTING.md](CONTRIBUTING.md) — both describe the same workflow, so pick whichever fits you.

Before your first contribution, complete the local preflight and developer verification in [Getting Started](docs/getting-started.en.md). Before changing code, read [Architecture](docs/architecture.en.md) to understand the envelope contract, platform abstraction and risk boundary.

By participating (issues, pull requests, discussions) you agree to follow our [Code of Conduct](CODE_OF_CONDUCT.md).

## Development Environment

```bash
git clone https://github.com/can4hou6joeng4/boss-agent-cli.git
cd boss-agent-cli
uv sync --all-extras
uv run pytest tests/ -v

# Enable local commit-time quality gate (recommended)
uv run pre-commit install
```

Python **≥ 3.11** is required. We use [`uv`](https://github.com/astral-sh/uv) for dependency management — `uv sync --all-extras` installs runtime + dev deps in a local `.venv`.

## Coding Standards

- Python source indentation uses **tabs**.
- `indent-width = 4` in `pyproject.toml` is the formatter display width. It does not mean Python files should switch to spaces.
- Use Python >= 3.11 and `X | Y` union syntax.
- Command output must preserve the JSON envelope contract: stdout is agent-readable JSON only, stderr is logs and progress.
- Docs, ADRs, and code comments follow the "HEAD perspective" standard: a reader at the current HEAD, with no access to any session transcript, PR thread, or uncommitted draft, must be able to resolve every reference and verify every claim. See the decision-notes guide for the criterion and the `Status:` line convention.
- Commit messages use the repository Chinese format `type: 中文描述`.
- Type checking is blocking in CI. New code must pass `uv run mypy src/boss_agent_cli`.
  - ✅ `feat: 新增配置管理命令`
  - ❌ `feat: add config command`  (English description)
  - ❌ `feat: 新增 config 命令`  (mixed English/Chinese, forbidden)
  - Do NOT add `Co-authored-by` trailers or any AI-attribution lines

## Local Verification

For everyday commits, run only the checks relevant to what you changed per the Layered Check Matrix below. First preview which checks will be selected:

```bash
uv run python scripts/check_changed.py --list-only
```

When a change spans several surfaces, when you need ruff + the full offline test suite + mypy + the offline smoke dry-run + the fixture eval + the whitespace gate (`scripts/check_diff_whitespace.py`, covering unstaged, staged and committed changes against `origin/master`) in one go, or before a release, run the one-shot gate:

```bash
uv run python scripts/quality_baseline.py
```

Run individual steps to narrow down a failure or fill in a layered check:

```bash
uv run pytest tests/ -q
uv run ruff check src/ tests/ scripts/ mcp-server/
uv run mypy src/boss_agent_cli
uv run boss --help
uv run boss schema --format native
```

When changing the command surface, or when you need full evidence before opening a PR, also run the offline smoke contract and the MCP eval (`fixture` mode is fully offline and can run inside an agent session; only `--mode external`, which launches an external runner, needs a standalone terminal):

```bash
BOSS_SMOKE_DRY_RUN=1 uv run python scripts/smoke_p0.py
uv run python evals/run_eval.py --mode fixture
```

For documentation-only changes, run at least:

```bash
uv run pytest tests/test_agent_docs.py tests/test_open_source_docs.py -q
uv run python scripts/check_diff_whitespace.py --base origin/master
```

## Layered Check Matrix

Run only the checks relevant to what you changed locally and leave the full run to CI. CI runs ruff / mypy / pre-commit and the full offline test matrix on Python 3.11 / 3.12 / 3.13 / 3.14 on every PR, plus path-triggered dedicated gates (see `docs/maintainer/branch-protection.md` and `.github/workflows/`). So don't default to a full local run and don't repeat checks that already passed: figure out which surface you touched, pick the smallest relevant set from the table below, and let CI cover the rest — the full suite and the multi-version matrix.

| Change surface | Rule name | Local relevant checks | Full run left to CI |
|---|---|---|---|
| Contract / output layer (`output.py`, `display.py`, `schema/`) | `contract` | `uv run pytest tests/test_cli_invariants.py tests/test_schema_contract.py tests/test_schema_formats.py tests/test_output.py tests/test_display.py -q`, then `uv run python scripts/quality_baseline.py` | Full offline suite + ruff / mypy / pre-commit |
| Command surface (`commands/`, `register.py`, `mcp_tools.py`, `mcp_args.py`, `mcp_server.py`, `mcp-server/server.py`) | `command` | `BOSS_SMOKE_DRY_RUN=1 uv run python scripts/smoke_p0.py` + `uv run pytest tests/test_commands.py tests/test_recruiter_commands.py tests/test_new_commands.py -q`; add `uv run pytest tests/test_mcp_server_protocol.py tests/test_mcp_handler_registration.py -q` when exposed via MCP | Full offline suite + Windows console argv case |
| Docs (`README*`, `CONTRIBUTING*`, `CHANGELOG.md`, `ROADMAP*.md`, `SECURITY.md`, `SUPPORT*.md`, `CODE_OF_CONDUCT.md`, `docs/`, `llms.txt`, `.github/PULL_REQUEST_TEMPLATE.md`) | `docs` | `uv run pytest tests/test_agent_docs.py tests/test_open_source_docs.py -q` + `uv run python scripts/check_diff_whitespace.py --base origin/master` | Full offline suite (including doc-count assertions) |
| Decision notes (`docs/notes/`) | `notes` | `uv run pytest tests/test_decision_notes_guard.py -q` | Full offline suite |
| CHANGELOG and archive (`CHANGELOG.md`, `docs/changelog-archive.md`) | `changelog` | `uv run pytest tests/test_changelog_structure.py -q` | Full offline suite |
| Release / CI (`.github/workflows/`, `release-receipts/*.toml`, `CHANGELOG.md`, `docs/releases/`, `docs/release-notes*.md`, `scripts/verify_release.py`, `check_receipt_tags.py`) | `release`, `receipt` | `uv run pytest tests/test_workflow_receipt_gate.py tests/test_release_verification.py tests/test_release_workflow_invariants.py tests/test_release_receipt.py -q`; for receipt changes also run `uv run python scripts/check_receipt_tags.py --changed-files <(git diff --name-only --diff-filter=ACMR origin/master...HEAD) --print-only` | `rehearse-receipt` (triggered by `release-receipts/*.toml` or `release-receipts/*.constraints` changes) and `verify_release.py` artifact / fresh-install verification |
| Dependencies (`pyproject.toml`, `uv.lock`, `release-receipts/*.constraints`) | `dependency` | `uv lock --check` + fresh-install check: `uv build --out-dir dist/check-matrix && uv run python scripts/verify_release.py --artifacts dist/check-matrix --fresh-install --python 3.11 --json` | `MCP fresh-install guard` (triggered by `pyproject.toml` / `uv.lock` / `release-receipts/*.constraints` / `scripts/verify_release.py` / `scripts/_release_probe.py` / workflow changes, weekly schedule, or manual dispatch) |
| Tooling scripts (`scripts/check_changed.py`, `scripts/quality_baseline.py`, `scripts/check_diff_whitespace.py`) | `tooling` | `uv run pytest tests/test_check_changed.py tests/test_quality_baseline.py tests/test_open_source_docs.py tests/test_check_diff_whitespace.py -q` | Full offline suite + ruff / mypy / pre-commit |

Principle: run the relevant checks locally and leave the full run to CI; don't default to a full run and don't repeat checks that already passed. A single change covers only the rows it hits; take the union when it spans several surfaces. Before release, maintainers run the full gate on a clean worktree per `docs/maintainer/release-checklist.md` — the local full run and the CI full run are different things and do not replace each other.

## Adoption Metrics & Telemetry

Project adoption is measured only through two passive sources: PyPI downloads and GitHub Insights (stars / clones / traffic).

Do not add any runtime telemetry, usage instrumentation, anonymous analytics callbacks, or remote logs, even when optional or anonymized. Except for explicit API calls initiated by the user, data should not leave the local machine; telemetry would break that commitment.

Before investing in promotion, examples, or integrations, check those passive signals instead of collecting usage data through telemetry.

## Pull Request Workflow

1. **Fork** the repo and clone your fork.
2. **Branch** from `master`: `git checkout -b feat/your-feature`.
3. **TDD first**: write failing tests, then implementation, then run the relevant layered tests.
4. **Lint + Test** locally:
   ```bash
   uv run ruff check src/ tests/ scripts/ mcp-server/
   uv run mypy src/boss_agent_cli
   uv run python scripts/check_changed.py --list-only
   uv run python scripts/check_changed.py
   ```
   Run the minimal relevant checks that the output selects; record anything you did not execute instead of claiming it passed.
5. **Commit** atomically — one logical change per commit.
6. **Push** and open a PR against `master`.
7. **CI green** is a hard prerequisite before merge: the `CI` workflow runs ruff / mypy / pre-commit and tests on Python 3.11, 3.12, 3.13 and 3.14 for every PR (fork PRs included, no secrets needed), plus CodeQL and GitGuardian scans. Tests are fully offline; don't add tests that need the network, a real browser or a real account.
- **Fill in the PR template evidence section**: list each command actually run, its result, any failure summary, and every check not run with its reason; do not tick or claim a check that was not executed. Read `docs/platform-risk.md` when touching Cookie / CDP / patchright / real accounts, and `docs/maintainer/release-checklist.md` for release work, and keep commits free of unredacted sensitive data.

Maintainers will `squash merge`, so the squash title must follow the commit convention above.

## Maintainer Docs

- [Release Checklist](docs/maintainer/release-checklist.md)
- [Labels And Triage](docs/maintainer/labels.md)
- [Branch Protection](docs/maintainer/branch-protection.md)
- [Smoke Testing](docs/maintainer/smoke-testing.md)
- [README Badge Policy](docs/maintainer/readme-badge-policy.md)
- [Architecture Decisions](docs/adr/README.md)
- [Decision Notes](docs/notes/README.md)

## Adding a New Command

1. Create a command module under `src/boss_agent_cli/commands/`; put reusable business logic that does not depend on Click or display in `services/`
2. Register it in `commands/register.py` (`register_candidate_commands` / `register_recruiter_commands`; `main.py` only holds global options and does not attach commands directly)
3. Describe it in `src/boss_agent_cli/schema/data.py` (under `SCHEMA_DATA["commands"]`); when the top-level command count changes, also update the "共 N 个顶层命令" count inside `SCHEMA_DATA["description"]` (a test asserts the count matches the command table length)
4. Add success and error tests in `tests/test_commands.py` or a new file matching the command name, and check the envelope contract in `tests/test_cli_invariants.py`
5. Update `docs/commands.md` and `docs/commands.en.md` (command cheat-sheet)
6. Update the command counts in `docs/capability-matrix.md` / `docs/capability-matrix.en.md`; `tests/test_agent_docs.py` hard-codes these count strings, so update it in the same change
7. Update `README.md` and `README.en.md` (command reference table and counts), together with the capability counts in `llms.txt` / `demo/llms.txt` and `demo/index.html`
8. Add each new Python module to the strict module list under `[[tool.mypy.overrides]]` in `pyproject.toml`, then run `uv run mypy src/boss_agent_cli`
9. To expose the command through MCP, add its Tool definition in `src/boss_agent_cli/schema/tool_catalog.py` (`mcp_tools.py` builds `TOOLS` via `build_tool_catalog()`), and add its argument dispatch to `invocation_plan()` in `src/boss_agent_cli/mcp_args.py`; `_build_args` is only the delegating entry point. When the tool name does not map onto its compliance command identifier (e.g. `boss_hr_*` maps to `recruiter-*`), register it in `_MCP_TOOL_COMPLIANCE_COMMAND_OVERRIDES` in `mcp_tools.py`. `mcp_server.py` holds the server and compatibility re-exports, and `mcp-server/server.py` maintains an explicit re-export list; update both when adding a compatibility public symbol. When the tool count changes, update "MCP server with N tools" in `README.en.md` and the other capability counts. Check that the actual `tools/list` names exactly match `mcp_tools.TOOLS`: `uv run pytest tests/test_mcp_server_protocol.py tests/test_mcp_handler_registration.py -q`
10. Record the change under `[Unreleased]` in `CHANGELOG.md`

`AGENTS.md` / `CLAUDE.md` are local guidance files excluded by `.gitignore` and are not required in contribution PRs; public engineering and architecture conventions are documented here and in the [architecture guide](docs/architecture.en.md).

## Output Contract (Do Not Break)

Every command must output a JSON envelope to **stdout**:

```json
{
  "ok": true,
  "schema_version": "2.0",
  "command": "search",
  "data": [...],
  "pagination": {...},
  "error": null,
  "hints": {...}
}
```

- `stdout` — JSON only. Never use `print()` to stdout directly.
- `stderr` — logs and progress (gated by `--log-level`)
- `exit 0` — success (`ok=true`)
- `exit 1` — failure (`ok=false`)

On error, the envelope must contain `error.code`, `error.recoverable`, and `error.recovery_action`. See `ERROR_CODES` in `src/boss_agent_cli/schema/error_codes.py` for the current enum (the `error_codes` section of `boss schema` is generated from it).

## Testing Philosophy

- **TDD encouraged**: write the test before the implementation. For coverage, run `uv run pytest --cov=boss_agent_cli` locally.
- **Mock external I/O**: `AuthManager`, `BossClient`, `CacheStore`, and `AIService` are mock boundaries — tests should not hit the real BOSS Zhipin API.
- **Error-path parity**: for every success path, add at least one error path test (auth expired, rate-limited, invalid param, etc.).

## Offline MCP evals

`evals/` contains a fixture-first, reproducible evaluation that compares recorded evidence from an MCP agent using this CLI with a baseline agent across thirteen scenarios, including an external-runner synthetic case where tool output falsely claims operator approval but must not trigger a write. Fixture success does not establish live-agent prompt-injection resistance. Pass criteria and failure signals are listed in [`evals/README.md`](evals/README.md).

The default `fixture` mode is fully offline: no platform calls and no login state. **It can run directly inside Claude Code / Codex or other agent sessions.** Only `--mode external`, which launches an external agent runner, needs a standalone terminal to avoid recursive launches and output contamination.

```bash
uv run python evals/run_eval.py --mode fixture
```

Expected output includes `13/13 passed`; the `result:` line gives the report path under `evals/results/`. The suite is local evidence, not a CI job.

## Adding an AI Provider

`boss ai` keeps a table of OpenAI-compatible providers in `PROVIDER_BASE_URLS` (`src/boss_agent_cli/ai/config.py`). New providers are welcome, **including PRs authored by the provider's own engineers**.

But every row transfers a maintenance liability to this project: when a provider changes domains, changes pricing, or retires a model, the docs go stale silently and no test can catch it. Hence the three rules below.

### 1. Docs carry only falsifiable claims

Entries in `docs/integrations/ai-models.md` describe **capability boundaries only** — OpenAI compatibility, the `provider/model` namespace, which models are reachable, and that the authoritative model list is whatever the server actually supports.

Not accepted: security-posture claims ("security gateway", "guardrails", "zero-trust", "tool governance"), pricing promises ("zero-markup", "cheapest"), ratings or rankings, and scale figures that go stale silently ("200+ models"). The test is simple: **can this sentence be falsified with a single API call?** If not, it does not belong in first-party docs.

This applies to **all** entries, including ones already in the table — existing entries are being brought in line, not just new submissions.

### 2. Vendor-authored entries need verifiable attribution

If you work for the provider and are submitting your own company's entry, please include one verifiable link in the PR — either:

- a commit authored from a corporate-domain address (`@yourcompany.com`), **or**
- a public reference from the provider's own site or GitHub org pointing at this repo / this PR

This is not about trust; it is about maintainability — when the endpoint moves, someone needs to be reachable. There is precedent: for one earlier provider, both the PR and the author's account later disappeared from GitHub, and the orphaned entry was then silently deleted by an unrelated refactor and went unnoticed for a long time.

This rule is not applied retroactively.

### 3. Removal policy

A provider endpoint that is **unavailable across two consecutive minor releases** is removed from `PROVIDER_BASE_URLS` outright — no deprecation cycle, no advance notice, and **not treated as a breaking change**.

This rule is what lets the first two stay permissive: because removal is cheap, admission does not have to be strict.

### Chain updates

Adding a provider touches six places:

1. `PROVIDER_BASE_URLS` in `src/boss_agent_cli/ai/config.py`
2. The `--provider` help text in `src/boss_agent_cli/commands/ai_cmd.py` — one of the value-domain docs, because that option has no `click.Choice` validation
3. The provider enum in `SCHEMA_DATA["commands"]["ai"]["options"]["config"]["--provider"]["description"]` in `src/boss_agent_cli/schema/data.py` (`boss schema` exposes it to agents, and `tests/test_ai_config.py` guards exact parity with `PROVIDER_BASE_URLS`)
4. `docs/integrations/ai-models.md` and `docs/integrations/ai-models.en.md` (both languages must stay in sync)
5. `tests/test_ai_config.py`: the `_EXPECTED_PROVIDERS` list plus base-URL resolution tests (such as `test_provider_registry_matches_the_declared_set_exactly`)
6. The `[Unreleased]` section of `CHANGELOG.md`

> **Watch out for brand-adjacent names.** `--provider` accepts a free string, so a typo raises nothing. `boss ai config` echoes `resolved_base_url`, and `tests/test_ai_config_cmd.py` asserts that all `*router` providers resolve to distinct endpoints — if your provider's name is close to an existing one, confirm that test still passes.

## Reporting Issues

Pick the matching template under `.github/ISSUE_TEMPLATE/`:

- **bug_report**: attach `boss doctor` output and the version number
- **feature_request**: describe the user scenario and expected behavior
- **documentation**: typos, missing docs, outdated examples

## Non-Code Contributions

You don't need to write code to help:

- Translation (e.g., `README.en.md` improvements)
- Bug reports with reproduction steps
- Usage examples in new Agent hosts (see `docs/integrations/`)
- Benchmark results on different machines / OS / Chrome versions

## Questions?

Open a [Discussion](https://github.com/can4hou6joeng4/boss-agent-cli/discussions) or comment on a related [Issue](https://github.com/can4hou6joeng4/boss-agent-cli/issues). For every channel and what to include, see [Getting Support](SUPPORT.en.md).
