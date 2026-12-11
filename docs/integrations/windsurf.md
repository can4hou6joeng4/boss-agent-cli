# Windsurf Integration Example

Applies to the current `boss-agent-cli` open-capability CLI contract as of August 10, 2026.

Windsurf is Codeium's agentic IDE. Cascade is the primary agent surface and supports both MCP servers and project-level `.windsurfrules`. This guide covers two options: native MCP integration (recommended) and rules-file integration (fallback).

## Good fit when

- you want Cascade to run candidate or recruiter workflows through one structured interface
- you want `boss` registered as MCP tools instead of pasting terminal commands
- you already have project rules in `.windsurfrules` and want to add BOSS Zhipin constraints

## Minimal integration

Windsurf supports two approaches. Choose the one that fits your setup.

### Option 1: MCP server integration (recommended)

In Windsurf Settings → Cascade → MCP Servers, add:

```json
{
  "mcpServers": {
    "boss-agent-cli": {
      "command": "uv",
      "args": [
        "--directory",
        "/absolute/path/to/boss-agent-cli",
        "run",
        "python",
        "mcp-server/server.py"
      ]
    }
  }
}
```

Once enabled, Cascade will enumerate all 92 implemented MCP tools, including `boss_wizard`, `boss_agent_history`, candidate search/apply/chat workflows, recruiter candidate workflows, local resume tools, and AI helpers.

### Option 2: `.windsurfrules` integration

Append guidance like this to the project root `.windsurfrules`:

```markdown
## BOSS Zhipin job-hunt capability

When the task involves job discovery, job-detail inspection, or local job organization:
1. Run `boss schema` first to learn the capability surface and argument shapes
2. Then run `boss status` to verify authentication
3. If not logged in, run `boss login` and ask the user to scan if needed
4. Use `boss search`, preferably with `--welfare` for precise filtering
5. Use `boss detail <security_id>` once a hit looks promising
6. Use `boss shortlist add` for local organization; draft job-specific materials from verified user facts
7. Consume stdout JSON only; when `ok=false`, read `error.recovery_action` before retrying
```

Minimal command chain:

```bash
boss schema
boss status
boss search "Golang" --city 广州 --welfare "双休,五险一金"
boss detail <security_id>
boss shortlist add <security_id> <job_id>
```

## Fields to parse

- `ok`: whether the command succeeded
- `data`: jobs, details, or action results
- `hints.next_actions`: suggested next command
- `error.code`: recovery routing
- `error.recovery_action`: how Cascade should recover

## Authorization boundary

Keep the default workflow read-only: search, inspect details, organize the local shortlist, export local reports, and draft materials from confirmed facts. Do not run `boss apply`, `boss greet`, `boss batch-greet`, or any platform write unless the user names the specific job in the current conversation and confirms immediately before the action.

Perform one external action at a time, read the explicit platform result, then ask before the next job. Do not create outreach queues, run unattended bulk actions, reuse identical greetings, or retry an action with an unknown result. On `ACCOUNT_RISK`, `ENVIRONMENT_RISK`, a verification page, or a rate limit, stop and retain the checkpoint; do not bypass platform controls.

## Recovery flow

Recommended order:

```bash
boss doctor
boss status
boss login
```

Common branches:

- `AUTH_REQUIRED` / `AUTH_EXPIRED`: run `boss login` again
- `INVALID_PARAM`: return to `boss schema` and validate parameter names
- `RATE_LIMITED`: stop external actions, keep the checkpoint, and wait for an explicit user decision before any retry
- `ACCOUNT_RISK`: stop the workflow, preserve its checkpoint, and resume only after the account-risk condition is resolved
- `ENVIRONMENT_RISK`: stop the workflow the same way; do not refresh tokens, re-login, or retry, and resume only after the user has confirmed the page state in the same dedicated browser profile

## Advanced ideas

- Hook `boss ai reply <message>` and `boss ai chat-coach <chat>` into Cascade so it can help with communication quality
- Use `boss stats` and `boss shortlist_list` for local-state summaries; use `boss_digest` or `boss_wizard` for platform conversation workflows
