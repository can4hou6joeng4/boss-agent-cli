# Capability Matrix

Use this matrix to keep CLI, skills, and MCP integrations aligned across different agent entry points.

Compatibility modes `assisted` and `research` can both call every implemented capability and no longer produce mode-level `COMPLIANCE_BLOCKED`. Missing platform implementations return `NOT_SUPPORTED`; long workflows remain bounded, redacted, checkpointed, and stoppable. Use `boss schema` availability and risk metadata as the source of truth.

## Auth and environment

| Capability | CLI command | Login required | Transport | What it means |
|---|---|---|---|---|
| Shared workflow | `boss` / `boss wizard` | Depends on goal | TTY / JSON / MCP + SQLite checkpoint | Drive the same workflow from a pure-terminal wizard; resumable via JSON input or run ID. |
| Protocol discovery | `boss schema` | No | Local | Act as the source of truth for capabilities and parameters, enabling CLI orchestration and agent discovery. |
| Log in | `boss login` | No | User-triggered login | Start a user-triggered login to obtain platform credentials. |
| Import a session from Chrome | `boss login --existing-chrome` | No | User supplies the local Chrome address, confirms in a terminal, and uses the signed-in BOSS tab | Import a session from a signed-in local Chrome, skipping redundant login. |
| Log out | `boss logout` | No | Local | Log out and clear the local session. |
| Session status | `boss status` | Yes | httpx | Check whether the session is still valid and decide if re-login is needed. |
| Environment diagnostics | `boss doctor` | No | Hybrid | Run environment diagnostics to verify dependencies, config, and connectivity. |
| Config management | `boss config` | No | Local | Read and write CLI configuration, managing runtime parameters and defaults. |
| Cache cleanup | `boss clean` | No | Local | Clear local cache, freeing disk space and avoiding stale data. |
| Resumable crawl | `boss crawl run/start/resume`, plus `configure/status/results/stop` | Yes | Isolated DrissionPage profile with fixed budgets, checkpoints, and stop control | Collect with an isolated Chrome profile under fixed budgets, checkpoints, and stop control. |

## Job discovery

| Capability | CLI command | Login required | Transport | What it means |
|---|---|---|---|---|
| Job search | `boss search` | Yes | Browser; supports `--url` web-filter reuse and comma-separated multi-select filters | Search jobs by keyword and multi-dimensional filters; supports reusing web filters. |
| Personalized recommendations | `boss recommend` | Yes | Platform adapter | Fetch personalized job recommendations from the platform. |
| Job detail | `boss detail` | Yes | httpx first, browser fallback | View full details of a single job posting. |
| Show by index | `boss show` | No | Local cache | Recall a cached job result by its index number. |
| City catalog | `boss cities` | No | Local | List the available city catalog. |
| Browsing history | `boss history` | Yes | httpx | Review browsing history of visited jobs. |

## Candidate actions

| Capability | CLI command | Login required | Transport | What it means |
|---|---|---|---|---|
| Greet a recruiter | `boss greet` | Yes | Browser / platform adapter | Greet a target recruiter to start the first conversation. |
| Batch greet after search | `boss batch-greet` | Yes | Bounded search + platform adapter | Batch-greet candidates over a bounded search result. |
| Apply or start the conversation | `boss apply` | Yes | Browser / platform adapter | Apply to a position or start the conversation. |
| Export results | `boss export` | Yes | Browser; supports `--url` web-filter reuse | Export current results; supports reusing web filters. |

## Conversation management

| Capability | CLI command | Login required | Transport | What it means |
|---|---|---|---|---|
| Conversation list | `boss chat [--raw]` | Yes | `auto` uses httpx with stored credentials; explicit `existing-browser` reuses an existing page through CDP; `--raw` adds the original contact object with keys and codes preserved | Pull the conversation list; optionally attach the raw contact object. |
| Message history | `boss chatmsg [--raw]` | Yes | Prefer the stable `uid` returned by `boss chat`; `auto` uses httpx with stored credentials, while explicit `existing-browser` reuses an existing page through CDP; `--raw` preserves structured body/link/job-card fields | View message history for a conversation, preserving structured fields. |
| Conversation summary | `boss chat-summary` | Yes | Prefer the stable `uid`; platform adapter + local processing | Summarize a conversation for a quick review. |
| Contact labels | `boss mark` | Yes | Platform adapter | Label a contact for later review. |
| Contact exchange | `boss exchange` | Yes | Platform adapter | Exchange contact details with the counterpart. |
| Interview invites | `boss interviews` | Yes | httpx | View interview invites. |

## Workflow management

| Capability | CLI command | Login required | Transport | What it means |
|---|---|---|---|---|
| Pipeline view | `boss pipeline` | Yes | Platform reads + local aggregation | View candidate pipeline progress; aggregate stage states. |
| Follow-up filtering | `boss follow-up` | Yes | Platform reads + local aggregation | Filter conversations that need follow-up. |
| Daily digest | `boss digest` | Yes | Platform reads + local aggregation | Generate a daily digest summarizing the day's actions. |
| Incremental watch | `boss watch run` | Yes | Platform read + local state; add/list/remove are local | Incrementally monitor new jobs and maintain local state. |
| Search presets | `boss preset` | No | Local | Save search presets to reuse common filters. |
| Shortlist management | `boss shortlist` | No | Local | Manage the local shortlist for offline comparison and review. |
| Candidate-side job favorites (list previews validity; sync writes only active jobs to the local job shortlist) | `boss favorites list/sync` | Yes | Platform read-only; sync writes to the local shortlist without changing platform favorites | Read web job favorites; sync only active jobs to the local job shortlist. |

## User profile

| Capability | CLI command | Login required | Transport | What it means |
|---|---|---|---|---|
| My profile | `boss me` | Yes | httpx | View my account profile. |

## Resume management

| Capability | CLI command | Login required | Transport | What it means |
|---|---|---|---|---|
| Local resume management | `boss resume` | Depends | Local (`init` can bootstrap from the online profile) | Manage the resume locally; can bootstrap from the online profile. |

## AI capabilities

| Capability | CLI command | Login required | Transport | What it means |
|---|---|---|---|---|
| AI configuration | `boss ai config` | No | Local | Configure the AI service and model access. |
| JD match analysis | `boss ai analyze-jd` | No | AI service | Analyze the match between a JD and a resume. |
| Resume polishing | `boss ai polish` | No | AI service | Polish resume wording. |
| Role-targeted optimization | `boss ai optimize` | No | AI service | Optimize the resume for a target role. |
| Resume improvement suggestions | `boss ai suggest` | No | AI service | Get resume improvement suggestions. |
| Draft chat replies | `boss ai reply` | No | AI service | Draft a chat reply. |
| Mock interview prep | `boss ai interview-prep` | No | AI service | Prepare mock interview questions. |
| Chat coaching | `boss ai chat-coach` | No | AI service | Get coaching and guidance for conversations. |

## Data insights

| Capability | CLI command | Login required | Transport | What it means |
|---|---|---|---|---|
| Application funnel stats | `boss stats` | No | Local | View the application conversion funnel. |

## Recruiter workflow

Recruiter-side native candidate favorites support adding only. Removing a candidate and querying the separate list are not yet supported. Candidate-side job favorites (`favorites`), the local job shortlist, and the contact label named “收藏” do not replace this capability.

| Capability | CLI command | Login required | Transport | What it means |
|---|---|---|---|---|
| Automation history | `boss --role recruiter agent history` | No | Local `automation/action-log.jsonl`; bounded reads in reverse append order, status filtering, and pagination that reports extra matches and skipped oversized lines | View recruiter automation action history. |
| Recruiter identity | `boss hr whoami` | Yes | httpx; ready only when `identity` is 1; does not switch identity | Confirm whether the recruiter identity is ready. |
| Application inbox | `boss hr applications` | Yes | Recruiter platform adapter | View the application inbox. |
| Candidate search | `boss hr candidates` | Yes | Recruiter platform adapter | Search candidates. |
| Recruiter chat list | `boss hr chat` | Yes | Recruiter platform adapter | View the recruiter-side conversation list. |
| Chat message history | `boss hr chatmsg <friend_id>` | Yes | Recruiter platform adapter | View message history with a candidate. |
| Recent-message summaries | `boss hr last-messages [--friend-id <id>]` | Yes | Recruiter platform adapter | Summarize recent messages to catch up on unread. |
| Online resume view | `boss hr resume <geek_id> --job-id <id> --security-id <id>` | Yes | Recruiter platform adapter | View a candidate's online resume. |
| Contact exchange | `boss hr resume --exchange --friend-id <friend_id> [--type wechat]` | Yes | Recruiter platform adapter | Exchange contact details with the candidate. |
| Reply to candidate | `boss hr reply <friend_id> <message>` | Yes | Recruiter platform adapter | Reply to a candidate's message. |
| Request attached resume | `boss hr request-resume <friend_id>` | Yes | Recruiter platform adapter | Request an attached resume from a candidate. |
| Accept attached resume | `boss hr accept-resume <friend_id> --message-id <mid> --yes` | Yes | One-shot HTTP with explicit approval; requires business status zero; offline regression coverage | Accept an attached resume sent by a candidate. |
| Download received attachment | `boss hr download-resume <friend_id> --message-id <mid> --output <path>` | Yes | Access check, fixed official host, size limit, no overwrite; offline regression coverage | Download a received attached resume. |
| Job listing and online/offline operations | `boss hr jobs list [--page N]` | Yes | httpx; job-management `data/list` | View the job listing and manage online/offline status. |
| Recommended candidates | `boss hr recommendations --job-id <id>` | Yes | httpx | Fetch recommended candidates. |
| First contact | `boss hr greet ... --yes` | Yes | One-shot httpx POST; does not change read status | Send the first contact to a candidate. |
| Collect a recommended candidate | `boss hr collect --geek-id <id> --security-id <id> --yes` | Yes | One-shot httpx POST; add only, without removal or listing | Collect a recommended candidate (add to favorites only). |
| Work-location card | `boss hr location <friend_id> --yes` | Yes | One-shot httpx POST; conversation securityId comes from friend_detail; explicit approval, no duplicate send | Send a work-location card. |

Notes:
- **Transport**: `httpx` means a direct API call. Risk-control blocks stop the workflow. Browser/hook adapters may not retry without bounds and must preserve checkpoints and redaction. `AI service` means a third-party model API; do not send chat records, resumes, or contact details without authorization.
- **Existing-browser sessions**: explicitly select `--browser-source existing-browser` to reuse an already-open target-site page through CDP only, without reading stored credentials, creating contexts/pages, navigating, or launching a browser. Exhausted candidates return `BROWSER_SESSION_NOT_FOUND` plus `boss doctor`; missing credentials under `auto` still return `AUTH_REQUIRED` plus `boss login`. A reachable channel does not prove that the page is logged in, so platform unauthenticated responses remain platform errors. The browser path does not inherit httpx stoken-refresh or rate-limit retries. `stored-cookie` still connects only to an explicit CDP endpoint, with no auto-probing or fallback on failure.
- For CLI-first integrations, prefer `boss schema` for capability discovery and parameter validation; the schema exposes both `supported_platforms` and `supported_recruiter_platforms`.
- Current platform coverage: `boss platforms` reports the registered local adapters, and `boss platforms --platform zhipin` shows a single platform; `zhipin` is the only registered platform and has both candidate and recruiter (`zhipin-recruiter`) implementations.
- `crawl` uses an isolated Chrome profile, cross-process rate budgets, SQLite checkpoints, and the `crawl stop` kill switch. Fine-grained MCP crawl tools provide local `crawl_status/results/shortlist` operations for existing runs, while `boss_wizard` can start, resume, and stop the shared workflow. The default Hook is `none`; local Hook directories must provide `SHA256SUMS`. Risk codes, a security page, or an exhausted budget stop it and return a resume command.
- Use `boss schema` as the source of truth: it currently exposes 39 top-level commands, with 16 first-level recruiter subcommands under `hr`, while `ai` and `resume` remain command-group entries.
