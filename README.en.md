<!-- mcp-name: io.github.can4hou6joeng4/boss-agent-cli -->
<div align="center">

<img src="docs/assets/logo.png" width="112" alt="boss-agent-cli logo">

# boss-agent-cli

*🤖 A schema-driven CLI and MCP harness for BOSS Zhipin — human terminal wizard · agent capability discovery · dual-role workflows · resumable execution.*

[![Python](https://img.shields.io/badge/Python-≥3.11-3776AB?logo=python&logoColor=white&style=flat-square)](https://python.org)
[![License](https://img.shields.io/badge/License-MIT-green.svg?style=flat-square)](LICENSE)
[![CI](https://github.com/can4hou6joeng4/boss-agent-cli/actions/workflows/ci.yml/badge.svg?branch=master)](https://github.com/can4hou6joeng4/boss-agent-cli/actions/workflows/ci.yml)
[![GitHub Release](https://img.shields.io/github/v/release/can4hou6joeng4/boss-agent-cli?style=flat-square)](https://github.com/can4hou6joeng4/boss-agent-cli/releases)
[![PyPI](https://img.shields.io/pypi/v/boss-agent-cli?style=flat-square)](https://pypi.org/project/boss-agent-cli/)
[![PyPI Downloads](https://img.shields.io/pypi/dm/boss-agent-cli?style=flat-square)](https://pypi.org/project/boss-agent-cli/)
[![PRs Welcome](https://img.shields.io/badge/PRs-welcome-brightgreen.svg?style=flat-square)](https://github.com/can4hou6joeng4/boss-agent-cli/pulls)

[Getting Started](docs/getting-started.en.md) · [All Docs](docs/README.en.md) · [Architecture](docs/architecture.en.md) · [Agent Integration](#-agent-integration) · [Commands](#-commands) · [Troubleshooting](docs/troubleshooting.en.md) · [Changelog (Chinese)](CHANGELOG.md) · [Changelog archive](docs/changelog-archive.md) · [Roadmap](ROADMAP.en.md) · [中文](README.md) | **English**

<a href="demo/showcase/boss-agent-cli-showcase.mp4" title="Watch the 48-second product keynote">
  <img src="demo/showcase/boss-agent-cli-showcase.gif?v=keynote-20261008" alt="boss-agent-cli Aurora Keynote: welfare filtering, dual-role workflows and agent integration" width="100%">
</a>

**[Watch the 48-second keynote](demo/showcase/boss-agent-cli-showcase.mp4)** · [interactive edition](https://can4hou6joeng4.github.io/boss-agent-cli/keynote-animation/) · [terminal demo](demo/demo-en.gif) · welfare filtering · dual-role workflows · agent integration

<sub>Visuals are a historical v3 demo; version and capability figures shown there are not current. Use <code>boss schema</code> as the capability source of truth.</sub>

</div>

## 🧭 Why

boss-agent-cli unifies job discovery, welfare filtering, local resumes and AI, application and messaging, recruiter candidate workflows, and resumable crawling in one CLI. People run `boss` for a terminal wizard; agents use JSON, schema, MCP, or the Python API against the same workflow state. `boss schema` remains the capability source of truth.

For agents, it is a discoverable, bounded, resumable recruiting harness: `boss schema` exposes capabilities, the seven-key envelope standardizes results, MCP and the Python API reuse the same workflows, and long-running flows stay inside platform-risk boundaries and budgets.
It is not a general-purpose agent runtime: the host plans and selects tools; this project executes recruiting commands and stateful workflows.

## 🚀 Quickstart

Install the CLI with [uv](https://docs.astral.sh/uv/getting-started/installation/). The package requires Python 3.11 or later.

```bash
uv tool install boss-agent-cli
```

After installation, view the list of supported cities offline. No sign-in or browser is required.

```bash
boss cities
boss --json cities
```

In an interactive terminal, the first command shows a table. The second returns JSON. Look for 杭州 (Hangzhou) in `data.cities`. An MCP host can call `boss_cities` with `{}` to get the same list.

Before connecting an agent, you can also check the command catalog and default platform offline.

```bash
boss schema --format native
boss --json platforms
```

Both return JSON with `"ok": true`. The first lists available commands in `data.commands`. The second reports `zhipin` in `data.default`.

- **Job seekers and recruiters** can run `boss` for the terminal wizard. [Sign in](docs/getting-started.en.md) when you need platform access.
- **Agent developers** can follow the [Agent Quickstart](docs/agent-quickstart.en.md) or copy the [MCP configuration](#-agent-integration).
- **Contributors** can run the [offline fixture eval](evals/README.en.md) to check prerecorded traces and scoring rules. See the [contribution guide](CONTRIBUTING.en.md).

**Upgrading** — Check that your host supports [envelope 2.0](docs/agent-quickstart.en.md) before upgrading the CLI. `--cdp-url` accepts only loopback endpoints. See [GitHub Releases](https://github.com/can4hou6joeng4/boss-agent-cli/releases) for release notes.

## ⚠️ Runtime Boundary

Historical `operating_mode=assisted|research` configuration remains compatible, but both modes can call every implemented capability and no longer produce mode-level `COMPLIANCE_BLOCKED` errors. Missing platform implementations still return `NOT_SUPPORTED`; authentication, account-risk, and network failures keep structured recovery metadata. Long-running workflows remain bounded by timeout, retry, budget, checkpoint, and stop controls.

## ✨ Features

- **Job discovery**: keyword search + layered filters, with cached `show` navigation — `search` `show` `detail`
- **Welfare filtering (the differentiator)**: `--welfare "双休,五险一金"` pages, fetches details, runs **real AND matching**, and can `--sort score` by local match score — `search --welfare`
- **HR activity filter**: `--active 3d` keeps only jobs whose recruiter was active recently, so you don't spend applications on recruiters who never log in; `online` is list-only with the same request volume as a plain search, while other levels may fetch per-job details and are slower and riskier — prefer `--active online` for low-risk use — `search --active`
- **Terminal wizard**: run `boss` or `boss wizard`, select a role, platform, and goal, then resume the same workflow through JSON, run IDs, or MCP
- **Local shortlist & stats**: inspect details, read web favorited jobs with validity status and sync only active entries, organize candidates with local tags and notes, compare jobs offline, and see funnel stats — `shortlist` `stats` `watch` `preset` `favorites`
- **AI job-hunting assist + local models**: JD analysis, resume polish, role-targeted optimization, keyword suggestions, shortlist fit reports, interview prep, chat coaching, reply suggestions; local weights stay outside the Python package via Ollama/vLLM OpenAI-compatible endpoints — `ai config` `ai analyze-jd` `ai polish` `ai optimize` `ai suggest` `ai fit` `ai reply` `ai interview-prep` `ai chat-coach` `ai suggest-keywords` `ai resume-optimize` `ai cover-letter` `ai local`
- **Schema-first + JSON envelope**: machine mode emits a `{ok, schema_version, command, data, pagination, error, hints}` seven-key envelope; the default human-readable output of `stats` / `export` HTML and `digest` Markdown is a documented exception (explicit `--json` still returns an envelope). `boss schema` is the capability source of truth, and an **MCP server with 92 tools** exposes the implemented tool capabilities
- **Recruiter workflow**: confirm recruiter identity, then candidate search, recommendations, collecting a recommended candidate, first contact (without changing read status), resumes, chats, replies, and job management — `hr whoami/candidates/recommendations/collect/greet/location/applications/resume/chat/chatmsg/last-messages/reply/request-resume/accept-resume/download-resume/jobs`
- **Platform layer**: live `Platform` / `RecruiterPlatform` registries behind the global `--platform` option; `zhipin` (BOSS Zhipin) is the only registered platform

## 🔗 Affiliate partnership: OpenDesign Go

<a href="https://go.open-design.ai/?utm_source=affiliate&amp;utm_medium=creator&amp;utm_campaign=affiliate_evergreen&amp;utm_content=aff_037&amp;ref=a24f0c25ad944a34a92ab8e8c995b9fb">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/opendesign-go-logo-dark.png">
    <img src="docs/assets/opendesign-go-logo-light.png" alt="OpenDesign Go" width="360">
  </picture>
</a>

OpenDesign Go offers an OpenAI-compatible API and can be configured as an optional third-party model service in `boss-agent-cli`. See the [OpenDesign Go website](https://go.open-design.ai/?utm_source=affiliate&utm_medium=creator&utm_campaign=affiliate_evergreen&utm_content=aff_037&ref=a24f0c25ad944a34a92ab8e8c995b9fb) for current models, pricing, and benefits.

This project participates in the OpenDesign Go Affiliate Program. If you sign up through the affiliate links in this section and make a qualifying purchase, the maintainer may earn a commission to support the project's development and maintenance. Use your own API key. See the [AI integration guide](docs/integrations/ai-models.en.md) for full setup and model details.

```bash
boss ai config \
  --provider opendesign-go \
  --model deepseek-v4.1-flash \
  --api-key <OPENDESIGN_GO_KEY>
```

## 🎭 Roles & Platforms

| Platform | Candidate | Recruiter | Status |
|----------|:--:|:--:|--------|
| BOSS Zhipin (`zhipin`) | ✅ | ✅ | default |

```bash
boss platforms                             # list registered platforms and capability status (currently zhipin only)
boss --platform zhipin search "Python"     # zhipin is the default, so --platform can be omitted
```

`boss hr ...` and recruiter-side `agent` automation currently support only `zhipin-recruiter`. Architecture notes: [docs/platform-abstraction.en.md](docs/platform-abstraction.en.md).

## 🤖 Agent Integration

Start here: [Agent Quickstart](docs/agent-quickstart.en.md) · [Capability Matrix](docs/capability-matrix.en.md) · [Host Examples](docs/agent-hosts.en.md)

**Option 1: MCP (recommended).** Copy this into a host that supports `mcpServers`:

```json
{
  "mcpServers": {
    "boss-agent": {
      "command": "uvx",
      "args": ["--from", "boss-agent-cli[mcp]", "boss-mcp"]
    }
  }
}
```

It is listed in the [official MCP Registry](https://registry.modelcontextprotocol.io/v0/servers?search=boss-agent-cli) as `io.github.can4hou6joeng4/boss-agent-cli`, so Registry-aware hosts can discover it directly.

The `uvx` example installs the optional MCP dependencies in an isolated environment. To run `boss-mcp` directly, use `uv tool install "boss-agent-cli[mcp]"`. If you also use crawl, install `boss-agent-cli[mcp,crawl]` to keep both extras.

To try MCP with Docker, start the stdio server without mounting any host data. Connect your MCP client and call `boss_schema`.

```bash
docker run -i --rm ghcr.io/can4hou6joeng4/boss-agent-cli:latest
```

The image has no browser. Use the host CLI for login and authenticated work. A container may see a different machine identifier and fail to decrypt a mounted session. See [Docker integration](docs/integrations/docker.md) for local checks and optional mounts.

OpenCode can use the checked-in example directly:

```bash
cp examples/opencode/opencode.json ./opencode.json
uv sync --all-extras
uv run boss-mcp --data-dir ./.boss-agent --help
```

The portable bundle includes `examples/opencode.json`. Copy it to your OpenCode project to run `boss-mcp --data-dir ./.boss-agent` with project-local reviews, pending items, and logs.

**Option 2. Subprocess** — Run `boss schema` and parse the JSON envelope from stdout.

**Option 3. Python** — Add the package to the calling project with `uv add boss-agent-cli`. The CLI installed by `uv tool` lives in a separate environment. Try this offline in the project environment to see `['zhipin']`.

```python
from boss_agent_cli import list_platforms

print(list_platforms())
```

## 📚 Commands

`boss schema` exposes 39 top-level commands + 16 first-level recruiter subcommands, grouped by workflow:

- **Auth**: `login` · `logout` · `status` · `doctor`
- **Discover**: `search` · `recommend` · `detail` · `show` · `cities` · `history`
- **Organize**: `watch` · `preset add/list/remove` · `shortlist add/list/annotate/compare/remove` · `favorites list/sync` · `stats`
- **Resumable crawl**: `crawl configure/run/start/status/results/resume/stop/shortlist`
- **Resume / AI**: `resume` · `me` · `ai config` · `ai analyze-jd` · `ai polish` · `ai optimize` · `ai suggest` · `ai fit` · `ai reply` · `ai suggest-keywords` · `ai resume-optimize` · `ai cover-letter` · `ai interview-prep` · `ai chat-coach` · `ai local`
- **Utility / workflow**: `wizard` · `schema` · `platforms` · `export` · `config` · `clean`
- **Candidate actions**: `greet` · `batch-greet` · `apply` · `exchange` · `chat` · `chatmsg` · `chat-summary` · `mark` · `interviews` · `pipeline` · `digest` · `follow-up`
- **Recruiter automation**: `agent run` · `agent train` · `agent review list/approve/reject` · `agent pending list` · `agent stats` · `agent history` · `agent control` · `agent stop` · `agent crawl`
- **Recruiter**: `hr whoami/applications/candidates/recommendations/collect/greet/location/resume/chat/chatmsg/last-messages/reply/request-resume/accept-resume/download-resume/jobs`

Full command tables, parameters, and welfare-matching internals: **[Command Reference](docs/commands.en.md)**. The capability source of truth is `boss schema` (with `--format openai-tools` / `anthropic-tools` / `mcp-tools` exports).

Bulk crawl requires `pip install "boss-agent-cli[crawl]"` (or `uv tool install "boss-agent-cli[crawl]"`; `uv sync --extra crawl` inside a source checkout). It uses its own `<data-dir>/crawl/chrome-profile` and never attaches to a daily Chrome profile. Hooks are disabled by default; local scripts require both an explicit profile and a directory containing `SHA256SUMS`:

```powershell
boss crawl configure --max-requests 20 --max-details 50 --max-seconds 600 --max-retries 1
boss crawl run "AI" --city 杭州 --pages 3 --with-detail `
  --hook-profile screenshot-full --hook-dir E:\boss-agent-cli-local-hooks\AntiDebug_Breaker
boss crawl resume <run_id>
boss crawl stop <run_id>
boss agent crawl --run-id <run_id> --resume <resume-name>
```

`crawl run` is sequential, checkpoints SQLite state, and incrementally writes JSON / CSV / XLSX artifacts. Request, detail, wall-clock, and retry budgets are fixed; by default, three consecutive list pages that persist no new jobs trigger a saturation guard, retain a resumable checkpoint, and can continue with `boss crawl resume <run_id>`. The guard does not mark the run as an explicit platform completion; `boss crawl stop` stops at the next safe point. Exports and `crawl results` redact `security_id`, selectors, and recruiter fields; `boss clean --privacy` removes crawl state, budgets, exports, and the local AI API key file `ai/api_key.enc`. Fine-grained MCP crawl tools read or import an existing `run_id`; `boss_wizard` can start, resume, and stop the shared workflow. A platform risk code or security page stops the task and returns a resume command.

## 🩺 Troubleshooting

```bash
boss doctor             # includes a site connectivity check
boss status --live      # optional low-frequency read-only probe
boss doctor --live-probe
```

Every error envelope carries `code` + `recoverable` + `recovery_action`, so agents can react programmatically. `boss doctor` checks CDP reachability and reports the `browser_channel` summary. With the default `auto` source, `chat` and `chatmsg` use httpx with stored credentials; explicitly selecting `--browser-source existing-browser` reuses an existing target-site tab through CDP without reading CLI-stored cookies. Exhausted existing-browser candidates return `BROWSER_SESSION_NOT_FOUND` plus `boss doctor`, while the ordinary unauthenticated path still returns `AUTH_REQUIRED` plus `boss login`. Every source stops on platform risk-control blocks and checkpoints the workflow; declared adapters must remain bounded, redacted, stoppable, and explicitly resumed only after the risk condition is resolved.

**Upgrading from v3.0.0**: the Browser Bridge daemon, Chrome extension, and `[bridge]` extra have been removed; manually clean up the old daemon and extension, see [Troubleshooting](docs/troubleshooting.en.md#migrating-from-browser-bridge-in-v300).

Full migration steps, CDP launch examples, error codes, and checks: **[Troubleshooting](docs/troubleshooting.en.md)**. For Cookie / CDP / patchright / request-rate / drift issues, read [Platform Risk Boundaries](docs/platform-risk.en.md) first.

## ⚙️ Configuration

```bash
boss config list                      # view all settings
boss config set log_level debug       # set the log level
boss config reset log_level           # restore one setting to its default
```

Settings live in `~/.boss-agent/config.json`: `operating_mode=assisted|research` (historical compatibility; both modes have identical access), request delays, batch-greet delay, log level, CDP URL, export dir, platform / role.

## 🏗️ Architecture

```
CLI (Click)
  └─ Wizard / WorkflowRunner (TTY + headless JSON + persisted run state)
       ├─ Compatibility metadata (assisted / research compatibility; no mode gate)
       ├─ AuthManager ── user-triggered login state (Fernet + PBKDF2 machine-bound encryption)
       ├─ Platform registries ── zhipin / zhipin-recruiter
       ├─ BossClient ── httpx + throttle; CDP / patchright compatible for login & export
       └─ CacheStore (SQLite WAL) · AIService (OpenAI-compatible / Ollama / vLLM)
            └─ output.py → JSON envelope → stdout
```

**Invariants**: stdout is JSON-only · stderr holds logs · `exit 0/1` (optional `--exit-codes sysexits` for semantic codes) · errors carry `code/recoverable/recovery_action` · `boss schema` is the authoritative capability source.
**Two audiences, one envelope**: `hints.next_actions` holds follow-up commands for the Agent to run; `hints.operator_actions` holds natural-language guidance for the human operator (scan a QR code, adjust filters in the browser — anything done away from the terminal). TTY renders only the latter, to stderr; an Agent should relay it to the operator.
**Command or wizard**: single-shot, stateless capability calls go through top-level commands; anything needing cross-step state, resumability, or handing guidance to a human goes through `boss wizard` (goals listed under `wizard_catalog` in `boss schema`).
**Stack**: Python ≥ 3.11 · Click · httpx · patchright / CDP (login, export, and declared browser adapters) · cryptography · sqlite3 (WAL) · pytest (14,000+ offline cases).

## 🔌 Local Storage

All state lives under `~/.boss-agent/` — encrypted tokens, cached searches, shortlist, local resumes, AI config, and external model registry. Model weights are not bundled into the Python package; nothing leaves your machine except explicit API calls or user-confirmed model downloads.

## 🤝 Contributing

See [CONTRIBUTING.en.md](CONTRIBUTING.en.md). TL;DR: fork → `feat/xxx` branch → write tests → `uv run python scripts/quality_baseline.py` (on Chinese Windows, set `$env:PYTHONUTF8='1'` first) → PR. By participating you agree to follow the [Code of Conduct](CODE_OF_CONDUCT.md).

Thanks to everyone who has made boss-agent-cli better — go follow them! ❤️

<a href="https://github.com/can4hou6joeng4/boss-agent-cli/graphs/contributors">
  <img src="./CONTRIBUTORS.svg" alt="contributors" width="1000" />
</a>

## ❤️ Support

- If this project helps you, the most direct support is a [Star ⭐](https://github.com/can4hou6joeng4/boss-agent-cli), or sharing it with someone who is job hunting.
- Hit a problem or have an idea? Open an [Issue](https://github.com/can4hou6joeng4/boss-agent-cli/issues) — or go straight to a PR. For security vulnerabilities, report privately via [SECURITY.md](SECURITY.md) — do not open a public issue.
- Need help? Start with [Getting Support](SUPPORT.en.md): docs entry points, Discussions, Issues, and private security reporting.
- Curious about the rest of the fleet? Drop anchor at the home port [bobochang.cn](https://bobochang.cn) 🧭 and read the voyage log in the [Juejin column (Chinese)](https://juejin.cn/user/1187904004821262).

This project benefits from [geekgeekrun](https://github.com/geekgeekrun/geekgeekrun) · [boss-cli](https://github.com/jackwener/boss-cli) · [opencli](https://github.com/jackwener/opencli) — thanks to all of them.

## ⭐ Star History

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/star-history-dark.svg">
  <img alt="Star History" src="docs/assets/star-history.svg" width="100%">
</picture>

A static SVG generated locally with [mystarhistory](https://github.com/carsteneu/mystarhistory) — served from this repo, with no third-party dependency.

## ⚠️ Disclaimer

Follow applicable law, platform terms, and privacy requirements. Set explicit input, volume, timeout, and stop limits for bulk outreach, candidate data, and browser-adaptation workflows, and protect local credentials and exported artifacts.

## 📑 License & Communities

[MIT](LICENSE) © [can4hou6joeng4](https://github.com/can4hou6joeng4) · [LINUX DO](https://linux.do/)
