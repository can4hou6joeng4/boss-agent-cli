# Agent Quickstart

Historical `assisted` and `research` settings both expose every implemented capability. Agents must call `boss schema` and route by role, platform, availability, and the workflow goal catalog; missing platform implementations return `NOT_SUPPORTED`.

The shortest path for an AI agent: discover capabilities first, then use fine-grained commands or `boss wizard --input-json` for candidate, recruiter, and long-running workflows.

## 1) Install and prepare the environment

Install with `uv`, or use `pipx install boss-agent-cli` or `pip install boss-agent-cli` in your preferred environment.

```bash
uv tool install boss-agent-cli
```

Discover capabilities offline before requesting an account or browser.

```bash
boss schema --format native
boss --json platforms
```

Check for `"ok": true`, a command catalog in `data.commands`, and the default platform `zhipin` in `data.default`. MCP clients can call `boss_schema` with `{"format":"native"}` for the same catalog.

For optional diagnostics, run `boss doctor` once. It checks site connectivity by default and prints a browser installation command if needed. Read `data.summary` and `data.checks`. A successful envelope only confirms that the diagnostic ran.

For authenticated platform access, have the operator sign in from their terminal. Check the saved session locally with `boss status`. Use `boss status --live` only when an online read-only check is needed.

```bash
boss login
boss status
```

If you plan to wire the CLI into an agent host instead of running commands manually in a terminal, start with [Agent Host Examples](agent-hosts.en.md).

## 2) Complete an agent workflow in three steps

```bash
# Step 1: fetch the self-described capability schema
boss schema

# Step 2: search and narrow down target jobs
boss search "Golang" --city 广州 --welfare "双休,五险一金"
# Complex filters can reuse a URL selected manually on the web UI
boss search --url 'https://www.zhipin.com/web/geek/jobs?query=Golang&city=101280100&experience=104,105'

# Step 3: inspect details and organize the local shortlist
boss detail <security_id>
boss shortlist add <security_id> <job_id>
```

Or submit a shared workflow and use its explicit `run_id` for status and recovery:

```bash
boss --json wizard --input-json '{"role":"candidate","platform":"zhipin","goal":"job_search","inputs":{"query":"Golang","welfare_conditions":["双休"]}}'
boss --json wizard --status <run_id>
boss --json wizard --resume <run_id>
```

Parsing contract:
- Read JSON envelopes from `stdout` only
- `ok=true` means success; when `ok=false`, inspect `error.code` and `error.recovery_action`
- `boss schema` also returns `supported_platforms`, `supported_recruiter_platforms`, and per-command `availability`, so agents can route tools by `role/platform`
- If you can only reach the project over MCP, call the read-only `boss_schema` tool (argument `format`) to read the same capability source of truth without opening a CLI
- A `boss show <#>` number is bound to the latest `search` / `recommend` snapshot; `data.index_snapshot` reports `source`, `page`, `count`, and `saved_at`, and `pagination.index_snapshot` on `search` / `recommend` reports the same identity for direct comparison. After a rerun or page change the old number points at new results, so locate it again

### Agent authorization boundary

Default to search, detail inspection, local shortlist management, local exports, and drafts based on confirmed facts. A general request to find work does not authorize `boss apply`, `boss greet`, `boss batch-greet`, or any other platform write.

An agent may perform one outreach or application only when the user names the specific job in the current conversation and confirms again immediately before the action. After each external action, read the explicit platform result and ask before the next one. Do not create outreach queues, run unattended batches, reuse identical greetings, or retry a write whose outcome is unknown. On `ACCOUNT_RISK`, `ENVIRONMENT_RISK`, a CAPTCHA/security page, or a rate limit, preserve the checkpoint and stop; never bypass the platform control.

### Candidate crawl orchestration

After `pip install "boss-agent-cli[crawl]"` (or `uv tool install "boss-agent-cli[crawl]"`; `uv sync --extra crawl` inside a source checkout), crawl uses only the isolated `<data-dir>/crawl/chrome-profile`. Fine-grained CLI commands can create a task and MCP can read/import it; `boss_wizard` can also advance the shared crawl workflow directly:

```text
boss crawl start <query> --city <city> --pages <n>
→ receive run_id
→ boss_crawl_status(run_id)
→ boss_crawl_results(run_id)
→ boss_crawl_shortlist(run_id, all=true)
→ boss_ai_fit(resume)
```

In the CLI, `boss agent crawl --run-id <run_id> --resume <resume-name>` consumes only a completed run and then performs shortlist + ai fit. Use `--query` and `--city` to start a new crawl:

```bash
boss agent crawl --query "AI engineer" --city 杭州 --pages 3 --with-detail --resume <resume-name>
```

Hooks are disabled by default. Only when you have authorization may you explicitly pass `--hook-profile screenshot-full --hook-dir <directory containing SHA256SUMS>`; this project does not redistribute third-party scripts. To halt a task, run `boss crawl stop <run_id>`. Once the stop takes effect, verify with the read-only `boss crawl status <run_id>`; `crawl resume` clears the stop marker first, so only an operator may decide to run it, and the recovery hints from foreground `run` / `resume` and `agent crawl` never list it as a machine step. On `risk_stopped`, the shared lock in the same `data_dir` blocks new crawls and resumes before browser construction. Keep the `run_id`; the user must confirm recovery on the intended official business page, run `boss clean --risk-lock`, and explicitly run `boss crawl resume <run_id>`. Recovery belongs in `operator_actions`; agents must not clear the lock. Handle the budget before resuming `budget_stopped`; neither state permits recreating tasks or retrying in a loop. `throttle_stopped` means a shared local request-budget wait timed out (the run budget is not exhausted): wait, then continue from the checkpoint with `crawl resume`. Local status/results/imports remain available.

A crawl `run_id` has at most one executor at a time: while another `crawl start` / `crawl resume` / wizard crawl step is still executing it, the later call returns `CRAWL_BUSY` without sending a request, advancing the checkpoint or clearing a stop request. Follow `hints.next_actions` to check progress with `boss crawl status <run_id>` and resume once it has ended; never resume the same `run_id` concurrently, and do not `--stop` a healthy execution just to take its place. `status` / `results` / `stop` are unaffected, different `run_id` values never block each other, and the execution right is released by the operating system when the executing process exits abnormally, with no lock file to clean up.

### Recruiter workflow

Recruiter commands cover candidate search, applications, resumes, chats, contact exchange, replies, and job management:

```bash
# Step 1: discover capabilities
boss schema

# Step 2: search candidates, inspect chats, and manage jobs
boss hr candidates "Python" --city 101010100
boss hr chat --page 1
boss hr jobs list
```

Recommended usage:
- Treat the `hr` command group returned by `boss schema` as the source of truth for recruiter capabilities
- `boss hr <subcommand>` switches to recruiter mode automatically, so you do not need to infer `--role` yourself
- Candidate-side and recruiter-side commands share the same `stdout JSON / stderr logs` contract
- `hr` and recruiter-side `agent` automation currently support `zhipin-recruiter` only
- When platform responses map to `ACCOUNT_RISK`, `RATE_LIMITED`, or `ENVIRONMENT_RISK`, stop automated access instead of retrying a batch

## 3) Recovery flow and troubleshooting

Recommended sequence:

```bash
boss doctor
boss logout
boss login
boss status
```

Common recovery actions:
- `AUTH_REQUIRED` / `AUTH_EXPIRED` / `TOKEN_REFRESH_FAILED`: run `boss login` again
- `ACCOUNT_RISK` / `ENVIRONMENT_RISK`: stop automated access and latch local state; codes `31` (IP/environment restriction) / `32` (account restriction) / `35` / `36`, environmental or ambiguous code `37`, HTTP 403 and official `403.html` access-restriction and `verify.html` / `security.html` pages all stop the workflow. `error.details.risk_lock` retains the original reason, available platform code and `explicit_resume_required`
- `ENVIRONMENT_RISK_LOCKED`: the historical environment lock has not been explicitly cleared, so nothing was sent. Token changes, switching httpx / headless / CDP channels and `login --ignore-risk-lock` cannot bypass it. The user must confirm the intended official business page has recovered in the original session, run `boss clean --risk-lock`, and explicitly resume the task. A working homepage does not prove the target page has recovered; local cleanup does not prove server recovery; another risk immediately relatches the lock. Agents must not clear it on their own
- The restriction page's recovery time is a platform hint; do not refresh or unlock automatically. Mobile availability cannot replace acceptance on the intended web page
- Code `37` permits bounded refresh only when credential semantics and explicit expiry or session-expiration semantics appear together. A bare token name, invalid-token wording or a security-verification requirement stops the workflow; security and environmental-risk wording takes precedence over expiry wording
- `wt2` present but `stoken` missing: treat it as partial auth; start Chrome with a CDP debugging port and run `boss login --cdp`, or run `boss login` again
- `RATE_LIMITED`: declared replay-safe reads can use bounded cooldowns; verify write outcomes first
- `REQUEST_BUDGET_EXHAUSTED`: the shared lease, rolling 60-second budget or cooldown exceeded this acquisition's wait limit; the current operation was not sent. Keep the checkpoint, inspect concurrency and `retry_after_seconds`, then explicitly resume without automatic retries or unlocking. A common `data_dir` shares limits by default; `request_budget_dir` explicitly groups directories. See [shared budget settings](commands.en.md#shared-request-budget-and-cooldown). Interrupted confirmation after a write remains `ACTION_UNCONFIRMED`; verify the outcome first
- `NOT_SUPPORTED`: switch to a platform or workflow goal reported as available by schema
- `BROWSER_KERNEL_MISSING`: the Chromium revision required by patchright is not installed (returned by every command that launches a browser: `search` / `detail` / `greet` / `chat` / `me` / `wizard`, and by `resume export --format pdf`). This is a deterministic failure — neither retrying nor `--resume` will help. Run the kernel install command in `recovery_action` — the envelope gives the interpreter that runs boss plus `-m patchright install chromium`, which works under `uv tool install` too — then use the `boss doctor` command in `hints.next_actions` (scoped to this data directory) to verify the installed revision
- `BROWSER_START_FAILED`: local browser or system dependency startup failed (not a missing kernel: e.g. missing shared libraries, no execute permission, or the launcher exiting immediately), and no request was sent. Do not retry automatically: run `boss doctor` to check the browser kernel and system dependencies, fix the cause in `error.details.cause`, then rerun manually
- Writes with an unknown outcome: both CLI and MCP envelopes carry `error.details.replay_safe`; when it is `false` (or `outcome_unknown=true`), the action may already have taken effect — verify the platform state and never retry automatically. Interrupted reads report `replay_safe=true` and may be retried under the channel rules. `ACTION_UNCONFIRMED`, `GREET_RESULT_UNKNOWN`, `LOCATION_RESULT_UNKNOWN` and `RESUME_ACCEPT_RESULT_UNKNOWN` gain `replay_safe: false` and `outcome_unknown: true` from the error-code registry; `LOCAL_STATE_WRITE_FAILED` covers three cases — confirmed platform success, a provably unsent or explicitly rejected request, and an unknown outcome: the registry only supplies `replay_safe: false`, while each path provides precise `outcome_unknown`, `request_sent`, `sent` / `applied` / `greeted` evidence in `error.details`. Never resend a confirmed success; for a provably unsent or explicitly rejected request, follow the targeted cleanup command in `recovery_action`; when `outcome_unknown=true`, verify on the official page first. `UNKNOWN` means the platform response could not be recognized and is likewise never retried automatically (the browser channel reports a non-JSON write response as `ACTION_UNCONFIRMED`). These two fields take precedence even when the command reports bare `sent: null` or `accepted: null`
- `ACTION_UNCONFIRMED`: verify the dispatched write first. Candidates check greetings with `boss chat` and applications with `boss me --section deliver`; recruiters check `boss hr chatmsg <friend_id>`. Use the envelope's `hints.next_actions` to retain the current data directory; never resend automatically. A wizard write step records this marker before dispatching, so if the executor is terminated before the result is confirmed, `--resume` does not replay the step but returns the same error code with the verification command in `recovery_action` (that failure is delivered as an `error` envelope and carries no `hints`)
- `UNKNOWN`: the platform returned an unrecognized error. A write response cannot prove the action did not happen, so treat it as the unknown-outcome write above; do not retry it as a transient network error just because the code is not `ACTION_UNCONFIRMED`. `batch-greet` and `boss wizard` stop in place instead of resending
- `WORKFLOW_TIMEOUT`: a normal wizard timeout retains its `run_id`; adjust the deadline and explicitly run `boss wizard --resume <run_id>`. If MCP reports `outcome_unknown=true`, verify unconfirmed actions before retrying
- `WORKFLOW_BUSY`: a `run_id` has at most one executor at a time. While another invocation (another terminal, agent, or MCP call) is still executing it, this call runs no steps and leaves the checkpoint untouched. Follow `hints.next_actions` to check progress with `boss wizard --status <run_id>` and resume once it has ended; never resume the same `run_id` concurrently, and do not `--stop` a healthy execution just to take its place. `--status` and `--stop` are unaffected, different `run_id` values never block each other, and the execution right is returned automatically when the executing process exits abnormally, with nothing to clean up
- `CRAWL_BUSY`: a crawl `run_id` has at most one executor at a time. While another `crawl start` / `crawl resume` / wizard crawl step is still executing it, this call sends no request, does not advance the checkpoint and does not clear a stop request. Follow `hints.next_actions` to check progress with `boss crawl status <run_id>` and resume once it has ended; never resume the same `run_id` concurrently, and do not `--stop` a healthy execution just to take its place. `status` / `results` / `stop` are unaffected, different `run_id` values never block each other, and the execution right is released by the operating system when the executing process exits abnormally, with no lock file to clean up
- `CRAWL_UNAVAILABLE`: the crawl runtime is unavailable, most commonly because the default install does not include the optional `crawl` dependencies. Entry points return it before creating a run or starting a background process, and retrying or resuming does not change the outcome; install `boss-agent-cli[crawl]` as `error.recovery_action` says, then run the original command again.
- `INVALID_PARAM`: correct the input parameters, such as city, welfare filters, or page number; on the MCP side this also covers unknown tool names, argument types that do not match the declared `inputSchema` (for example passing `dry_run` as the string `"true"`; array arguments are checked element by element against `items.type`, and the error names the index, such as `add_tags[1]`), and argument names outside `inputSchema.properties` (every tool schema declares top-level `additionalProperties: false`). Enum arguments (`format` / `sort` / `from_who` / `section` / `detail_status` / `status` / `tone` / `lang` / `type`) passed as an explicit empty string reach the CLI verbatim and return its value diagnostic with the allowed choices instead of silently falling back to a default; `null` means the same as an omitted key for every declared argument (the entry point drops `null` values before type checks and argument mapping), and `null` for a required argument is reported as missing. An invalid `boss_wizard.action` (such as `resum`, `STOP`, or an empty string) is likewise rejected before the CLI with the allowed `run / resume / status / stop` values instead of silently starting a new workflow run; only an omitted value or `null` falls back to the default `run`
- The MCP entry point also checks the conditional JSON Schema constraints published by `tools/list` before starting the `boss` subprocess, including `anyOf`, `oneOf`, `not`, `if` / `then` / `else`, and `allOf`. For example, a search without `query`, `url`, or `preset`, or an `agent run` request that sets `dry_run=true` with `resume=true`, returns `INVALID_PARAM` without starting the CLI.
- `CONFIG_INVALID`: a local config file (`config.json` / AI settings) is corrupt or holds an invalid type or enum value, so the command stops before any platform request. Fix it with `boss config reset <key>` / `boss ai config` / `boss ai local configure` as named in `recovery_action`, then run the command again; rerunning unchanged reproduces the failure, and `boss wizard` does not auto-retry the same step

When a subcommand is missing or unknown, `hints.next_actions` lists help commands for the available subcommands, such as `boss resume init --help`. Read the help first, then choose an action and supply its required parameters.

MCP queries, preset names and messages are passed literally, so `-draft`, `--help` and `--` can all be text values. When using the CLI directly, put options before `--` and positional arguments after it, for example `boss preset add --city 北京 -- -draft -synthetic`.

## 4) Export tool protocols

Ordinary `agent run` never clears recruiter automation stop state. After official verification in the original browser and checks of the blocked page and any unconfirmed actions, the operator can explicitly run `boss --role recruiter agent run --resume`. The MCP parameter `boss_agent_run.resume=true` requires the same explicit recovery instruction. Confirmed action deduplication records are retained.

```bash
boss schema --format openai-tools
boss schema --format anthropic-tools
boss schema --format mcp-tools
```

All three tool formats use the shared runtime catalog of 92 MCP tools, with matching names and input parameters. Native schema continues to describe the CLI's 39 top-level commands.

Every MCP tool declares the same seven-key envelope `outputSchema`; `tools/call` returns both the backward-compatible `content[0].text` and a directly consumable `structuredContent`. `boss schema --format mcp-tools` and runtime `tools/list` use the same `outputSchema`.

High-value "confusable pair" tools (read-only query vs write, writes requiring confirmation, record-only suggestions, and so on) carry optional `usage` selection guidance appended to their descriptions ([target]/[when to use]/[when to avoid]/[alternatives]). The three tool-format exports and runtime `tools/list` share this guidance source; native schema does not carry this batch of guidance. Other tool descriptions are unchanged; see [Tool Usage Metadata](tool-usage-metadata.en.md) for semantics and coverage.

Further reading:
- [Agent Host Examples](agent-hosts.en.md)
- [Capability Matrix](capability-matrix.en.md)

## 5) Agent output conventions (attention budget)

This section is a documentation convention; it does not change any command's runtime behavior. It has one goal: make each output consume as little host-agent and operator attention as possible — the envelope should carry only what genuinely needs to be read or executed, and leave the rest to humans. The four rules below map one-to-one to the hints generation logic in `src/boss_agent_cli/display.py` and can be checked against the implementation.

This section only agrees on how much goes into an output; for the wording itself — which words may appear in front of a user, and how to write `error.message` and `recovery_action` — see [User-Facing Copy Guidelines](copy-guidelines.en.md).

### 5.1 Give one next step, and only when action is required

`hints.next_actions` is the channel for the host agent to run directly; it appears only when "the agent must act, or can put this result to use". Give one most-direct next step at a time, never a pile of candidates. Human-facing natural-language guidance goes to `hints.operator_actions`; a TTY renders only the latter, so command output does not gain noise.

Example: `CONTACT_NOT_FOUND` is a deterministic result, and the envelope's `next_actions` gives a single command to refresh the chat list (candidates use `boss chat`, recruiters `boss hr chatmsg <friend_id>`) rather than replaying the original command or listing multiple alternatives — see `platform_error_contract`; `executable_next_actions` also strips natural-language text from `next_actions`, keeping only directly runnable commands.

### 5.2 Errors state "what to do now" first, then the reason

An `ok=false` envelope puts the "next action" first and the reason after it; do not let the agent retry a `recoverable=false` error.

Example: a write with an unknown outcome returns `ACTION_UNCONFIRMED`, whose envelope message opens with "the action may already have taken effect: verify the platform record with `boss chat` / `boss hr chatmsg <friend_id>` first, do not retry automatically" — the verification action first, the reason implied after; the error-code registry unifies it with `recoverable=false` and `replay_safe=false`, so the agent must not resend it automatically. See `unconfirmed_write_contract_for_ctx`.

### 5.3 Long workflows stop by impact, not by effort

For long-running flows such as `crawl` and recruiter automation, the stop semantics are "halt and save the checkpoint on risk", not "keep trying until success". On a risk code, stop the current workflow and save the checkpoint; do not retry without bounds, and let a human decide recovery explicitly.

Example: when the `crawl` executor hits a risk, it lands the task in `risk_stopped`, saving a checkpoint with `next_page` and `resume_command` (`src/boss_agent_cli/crawler/service.py`); a shared `data_dir` risk lock blocks new crawls and resumes before browser construction. Clearing the lock and resuming belong to `operator_actions`; agents must not clear it themselves. Handle the budget before resuming `budget_stopped`, and after waiting, continue `throttle_stopped` from the checkpoint with `boss crawl resume <run_id>` — none of the three recreates a task or retries in a loop.

### 5.4 Suggestion outputs default to record-only, never auto-run writes

Record-only: AI suggestions, matches, and diagnostics default to producing an envelope and recording it, without automatically triggering any platform write; whether to act is confirmed by a human.

Example: `boss ai suggest` and `boss ai polish` are scoped to "suggestion only, does not modify the resume" (the command docstrings in `src/boss_agent_cli/commands/ai_cmd.py`), and their returned `next_actions` point at local commands (such as `boss ai optimize` / `boss resume show`) rather than `boss apply` / `boss greet`; combined with the [Agent authorization boundary](#agent-authorization-boundary) above, a general "I want to find work" never triggers a platform write.

### 5.5 Label the evidence level when reporting conclusions

When reporting a capability or a fix to the user, state which evidence level the conclusion rests on: source inspection, offline unit tests / fixtures, CLI envelope assertions, TTY rendering observations, live read-only checks on a real account, or a write operation confirmed by the user. Evidence at a lower level must not be presented as a higher-level conclusion; for example, passing mocked offline tests shows the contract path works, not that the live platform has been verified. For writes, also state whether the outcome is certain using `replay_safe` / `outcome_unknown`; say plainly when a capability is unverified.
