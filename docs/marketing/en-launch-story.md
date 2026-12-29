# Blog Draft: A Risk-Aware Job-Search Toolkit for AI Agents

> Verified on 2026-12-29 against the 4.2.25 release candidate. Re-check the release channels and run `boss schema` immediately before posting.

> English blog draft for Hacker News (Show HN) / Reddit r/ClaudeAI / Dev.to / LinkedIn. Trim per channel before posting.

---

## Title Candidates

- **A**: Show HN: I built a risk-aware job-search CLI for Claude and Cursor
- **B**: boss-agent-cli — 39 top-level commands + 92 MCP tools
- **C**: An agent-first CLI for searching, filtering, and organizing job leads

Recommended: **A**. It frames the project as an agent integration without implying unconfirmed or automated applications and outreach.

---

## Body

### TL;DR

`boss-agent-cli` is an open-source CLI for AI agents to handle job discovery, local organization, and command-gated recruiter workflows on [BOSS Zhipin](https://www.zhipin.com/). Machine modes output a structured JSON envelope, `boss schema` is the capability source of truth, and MCP exposes 92 tools for Claude Desktop, Cursor, and other MCP-compatible hosts.

```bash
uv tool install boss-agent-cli
boss doctor                     # prints a runnable browser-kernel install command when missing
boss login
boss search "golang" --city Shanghai --welfare "two-day weekends,5 insurances 1 fund"
boss detail <security_id> --job-id <job_id>
boss shortlist add <security_id> <job_id>
```

### Why build this

I've been letting agents handle repetitive engineering workflows for a while, but recruiting platforms are not ordinary forms:

- HTML scrapers drift when the site changes markup
- Playwright recordings are fine for demos, not long-term maintenance
- When platform risk controls trigger, switching automation channels is the wrong response

So I built a CLI around a bounded contract: **parse JSON from stdout, search and inspect jobs, organize local shortlists, and stop when platform risk controls appear**. Write actions use command-specific triggers or confirmations and never auto-replay an unknown result.

### Three design decisions

#### 1. Platform risk is the real boundary

`assisted` and `research` modes have the same permissions for every implemented capability. The historical `COMPLIANCE_BLOCKED` code is kept only for protocol compatibility. What actually stops a workflow is platform account or environment risk, a security page, the shared request budget, and the timeout / retry / checkpoint / stop limits. There is no risk-control bypass and no unbounded retry. Write actions use command-specific triggers or confirmations and carry outcome-unknown / replay-safe semantics.

#### 2. Welfare filtering without turning it into a request storm

`--welfare "双休,五险一金"` first uses fields already present on job cards, then reads details only when needed to avoid missing jobs whose benefits appear in the description instead of the list response. The point is better local filtering, not higher request volume.

#### 3. MCP-first agent integration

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

After connecting MCP, an agent can run a chain such as search -> detail -> local shortlist -> interview prep. Greetings, applications, contact exchange, and recruiter candidate handling are also exposed; write actions use command-specific triggers or confirmations (for example `--yes` / `yes=true` where the command requires them) and are never retried automatically when the outcome is unknown.

### Current boundaries

- `boss schema` currently exposes 39 top-level commands; `hr` has 16 first-level recruiter subcommands; MCP exposes 92 tools
- `zhipin` (BOSS Zhipin) is the only registered platform and covers the main candidate workflow
- CI covers Python 3.11 / 3.12 / 3.13 / 3.14, ruff, mypy, docs consistency, and CodeQL
- No telemetry, product analytics, or cloud sync is built in. Public PyPI download counts and GitHub Insights can offer limited, aggregate signals; they do not measure adoption precisely.

### Links

- GitHub: https://github.com/can4hou6joeng4/boss-agent-cli
- PyPI: https://pypi.org/project/boss-agent-cli/
- Roadmap: https://github.com/can4hou6joeng4/boss-agent-cli/blob/master/ROADMAP.md
- Open issues labeled `good first issue`: https://github.com/can4hou6joeng4/boss-agent-cli/labels/good%20first%20issue

MIT licensed. Data stays local by default; it leaves the machine only for platform or AI API requests you explicitly initiate, or for model downloads. Questions, PRs, and bug reports are welcome.

---

## Submission checklist

- [ ] Show HN
- [ ] Reddit r/ClaudeAI
- [ ] Reddit r/LocalLLaMA
- [ ] Dev.to (tags: python, ai, cli, opensource)
- [ ] LinkedIn
- [ ] Twitter/X thread with gif demo
