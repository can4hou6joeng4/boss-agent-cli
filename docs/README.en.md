# Documentation Index

Every public document for boss-agent-cli lives here. Start with "Getting started" on your first visit; read "Core reference" and "Agent integration" before wiring up an agent or changing code. `boss schema` remains the capability source of truth.

## Getting started

- [Getting started](getting-started.en.md) — install, log in, first command
- [Troubleshooting](troubleshooting.en.md) — common errors, CDP / patchright, error codes and recovery actions

## Core reference

- [Command reference](commands.en.md) — every command, option, and the JSON envelope
- [Capability matrix](capability-matrix.en.md) — capability parity across CLI / JSON / MCP / Python API
- [Architecture](architecture.en.md) — module layering, platform abstraction, workflows and state
- [Platform abstraction](platform-abstraction.en.md) — the Platform / RecruiterPlatform registries
- Release notes — per-version changes live in [CHANGELOG](../CHANGELOG.md) and [GitHub Releases](https://github.com/can4hou6joeng4/boss-agent-cli/releases), with 3.x and earlier history in the [CHANGELOG archive](changelog-archive.md); the full version index and migration milestones are in the [release notes index](release-notes.en.md)

## Agent integration

- [Agent quickstart](agent-quickstart.en.md) — envelope contract, error recovery, risk-stop rules
- [Agent host examples](agent-hosts.en.md) — Claude Code / Cursor / Codex and others

## Boundaries & security

- [Platform risk boundaries](platform-risk.en.md) — cookies / CDP / request rates / hard risk-control limits
- [Defensive patterns](defensive-patterns/README.md) — defect-class review rules distilled from postmortems

## Integrations

- [AI models](integrations/ai-models.en.md) — provider capability boundaries
- [Claude Code](integrations/claude-code.md)
- [Cursor](integrations/cursor.md)
- [Codex](integrations/codex.md)
- [Windsurf](integrations/windsurf.md)
- [Docker](integrations/docker.md)
- [Python SDK](integrations/python-sdk.md)
- [Shell / agent orchestration](integrations/shell-agent.md)

## Architecture decisions (ADRs)

- [ADR index](adr/README.md) — recorded architecture decisions
- [Decision notes](notes/README.md) — dated notes for implementation trade-offs outside the ADR scope

## Maintainers

- [Release checklist](maintainer/release-checklist.md)
- [Branch protection](maintainer/branch-protection.md)
- [Label conventions](maintainer/labels.md)
- [README badge policy](maintainer/readme-badge-policy.md)
- [Smoke testing](maintainer/smoke-testing.md)
- [Envelope command migration design](maintainer/envelope-command-migration.en.md)
- [Breaking changes and upgrade guide contract](maintainer/upgrade-guide.en.md)
- [ego-browser usage boundary](maintainer/ego-browser-usage.md) — when to use ego lite, how to call it, and not bypassing risk controls
- [Local state directory layout](maintainer/state-layout.md) — where each file under the data dir lives and who writes it

## Research notes

- [Platform research index](research/platforms/README.md) — early API research for Lagou / Liepin / BOSS Zhipin
- [ego lite browser provider evaluation (2026-12-18)](research/ego-lite-browser-provider-2026-12-18.en.md) — unchanged default chain and safety gates for a future explicit opt-in
- [Upstream anti-detection evaluation (2026-10-29)](research/upstream-antidetection-evaluation-2026-10-29.md)
- [BOSS Zhipin CDP read-only path (2026-10-29)](research/zhipin-cdp-free-read-path-2026-10-29.md)
- [BOSS Zhipin request identity (2026-10-29)](research/zhipin-request-identity-2026-10-29.md)
