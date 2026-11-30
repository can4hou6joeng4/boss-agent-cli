# Roadmap

This document tracks the medium-term and long-term direction and completed milestones of `boss-agent-cli`; it is not a per-release changelog. See [CHANGELOG.md](CHANGELOG.md) for version-by-version changes and [GitHub Releases](https://github.com/can4hou6joeng4/boss-agent-cli/releases) for downloadable artifacts and generated release notes. Issues and PRs are welcome for any area below.

## 📦 Releases and changes

- Versions follow SemVer: batched fixes ship as patches, feature batches as minors, and breaking changes as majors.
- `[Unreleased]` in `CHANGELOG.md` accumulates pending changes and is archived into the matching version section at release time.
- Pushing a `v*` tag runs `release.yml`, which tests, builds, verifies, and publishes to PyPI and GitHub Releases.
- This file no longer duplicates the per-version fix list, so CHANGELOG and Releases remain the only records to keep in sync.

## ✅ Completed milestones

- **Platform abstraction**: `Platform` / `RecruiterPlatform` registries behind the global `--platform` option; command modules never construct clients directly.
- **Types and contracts**: business modules run under mypy strict mode and `py.typed` ships with the package; the seven-key JSON envelope and recovery fields are guarded by parameterized tests.
- **Agent integration**: the MCP server, OpenAI / Anthropic tool-format export, Python embedding API, and resumable wizard share one capability surface.
- **Local-first and boundaries**: encrypted credentials, local SQLite state, explicit platform-risk stops, and timeout / retry / budget / checkpoint / stop limits for long-running workflows.
- **Browser channels**: v3.0.0 removed the Browser Bridge daemon and Chrome extension while keeping the CDP → headless fallback chain.

## 🔮 Mid term (v2.x–v3.x)

### Governance and compliance

- [x] default low-risk assistance mode (historical; superseded by the 2026-08 open-capability design): ADR 0001 once blocked sensitive commands by default and handed them back to the official platform; today `assisted` / `research` have identical access to implemented capabilities, and the real boundaries are platform risk control and bounded long-running workflows
- [x] explicit `operating_mode` two-mode contract (historical; v1.16.0 / ADR 0002, superseded by the 2026-08 open-capability design): the two mode names are kept only for configuration compatibility, with identical access and no mode-level `COMPLIANCE_BLOCKED` or schema / MCP mode filtering
- [x] restricted Research Mode collection: fixed request / detail / wall-clock / retry budgets, SQLite checkpointing, and a stop switch (v1.17.0)

### Architecture evolution

- [x] full mypy strict-mode rollout — 66/66 business modules enforce `disallow_untyped_defs + disallow_any_generics + warn_return_any` (v1.9.1)
- [x] exported type signatures in `stubs/`, with `py.typed`, canonical `__all__`, and contract tests (v1.8.6)
- [x] adopt the mcp 2.x `add_request_handler` API and keep `mcp>=2.1.0,<3.0.0`; the handler-registration guard checks `tools/list` against the runtime registry
- [x] remove the Browser Bridge daemon, Chrome extension, and optional dependency (v3.0.0); keep CDP / headless browser channels

### Ecosystem expansion

- [ ] Web UI (React + Tailwind) for non-agent users (not scheduled)
- [ ] Multi-platform support: the Platform abstraction shipped (Week 1a–1c); Lagou / Liepin API research is complete (Issue #90 closed, [docs/research/platforms/](docs/research/platforms/)) and neither is pursued; the Zhilian adapter was removed in v3.0.0, so BOSS Zhipin is the only registered platform
  - [x] Week 1a: Platform ABC skeleton + `BossPlatform` adapter (#129, zero behavior change)
  - [x] Week 1b: global `--platform` CLI option + `get_platform_instance` helper + schema exposure of `current_platform`
  - [x] Week 1c: command-layer migration to the Platform interface (20 commands)

### Community building

- [ ] richer Chinese and English demo assets and launch materials (the repo already ships `demo/demo-zh.gif` / `demo/demo-en.gif` plus matching tape scripts)
- [x] listed in [awesome-mcp-servers](https://github.com/punkpeye/awesome-mcp-servers) (PR #4992, merged 2026-04-26)
- [x] [awesome-agents](https://github.com/kyrolabs/awesome-agents) PR #423 resolved — closed by a bot with no review, and the same section shows a pattern of silent closures, so the conclusion is to not resubmit for now (see `docs/marketing/awesome-submissions.md`)
- [ ] decide later whether to pursue [awesome-claude-code](https://github.com/hesreallyhim/awesome-claude-code) (that repo accepts Web UI issue forms only and forbids the gh CLI)
- [x] English contribution guide (`CONTRIBUTING.en.md`, v1.8.3)

## Long-term vision

**Make AI agents feel like real job-search copilots**, not just tool-call wrappers:

- agents should autonomously complete the full loop from search to screening to greeting to follow-up to interview prep
- users should only need to describe a target, such as "find remote Python roles above 30K", and let the agent execute the workflow
- all data should remain local-first, with privacy and compliance treated as primary constraints

## How to contribute

1. Pick up an item labeled `good first issue` or `help wanted`
2. Open an issue when you want to discuss a direction or design before implementation
3. Send a PR directly for bugs or documentation fixes
4. Non-code help is also useful: test reports, usage feedback, and translations

See [CONTRIBUTING.en.md](CONTRIBUTING.en.md).

---

> The roadmap changes only when direction changes; version-by-version records live in [CHANGELOG.md](CHANGELOG.md) and [GitHub Releases](https://github.com/can4hou6joeng4/boss-agent-cli/releases).
