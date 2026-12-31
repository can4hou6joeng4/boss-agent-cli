# Troubleshooting

> When something misbehaves, always start with `boss doctor` and `boss status` — most
> failures carry an actionable `error.recovery_action` in the JSON envelope.
> 中文版见 [troubleshooting.md](troubleshooting.md)。
> For Cookie, CDP, patchright, real-account, request-rate, or platform-drift issues,
> read [Platform Risk Boundaries](platform-risk.en.md) first.

```bash
boss doctor
boss status
# Optional: run an explicit low-frequency read-only live probe
boss status --live
boss doctor --live-probe
```

## Doctor checks

`hints.next_actions` contains executable follow-up commands that preserve the current data directory, platform, browser source, and explicitly configured CDP address. QR scans, official-page interactions, conditional login-state rebuilding, and risk-control stop instructions belong in `hints.operator_actions`. TTY renders those human instructions to stderr; agents should relay them rather than execute them automatically.

`quality_baseline` and `quality_tool_*` apply only when the CLI runs from this project's source checkout. Installed-package users do not need the source repository or ruff/pytest/mypy and are not advised to run repository-relative scripts. Maintainer instructions identify the repository root to use; other browser and authentication checks retain their existing behavior.

| Check | What it means |
|-------|---------------|
| `python` | Python ≥ 3.11 installed |
| `patchright` | Installed with the CLI |
| `patchright_chromium` | The Chromium and headless shell revisions required by patchright are installed (the directory must contain the `INSTALLATION_COMPLETE` marker); only the current platform's cache root is probed, following the driver's priority (Windows `%LOCALAPPDATA%\ms-playwright`, macOS `~/Library/Caches/ms-playwright`, Linux `$XDG_CACHE_HOME` or `~/.cache`) |
| `windows_uv_tool_path` | Whether the global `uv tool` command directory is on PATH on Windows |
| `quality_baseline` | Source checkout only: whether the local P0 quality script exists |
| `quality_tool_ruff` / `quality_tool_pytest` / `quality_tool_mypy` | Source checkout only: whether developer tools are available directly or through uv |
| `cookie_extract` | Local browser cookies accessible |
| `credential_file` | Encrypted credential file exists and is readable |
| `auth_session` | Encrypted session file readable |
| `cookie_presence` / `wt2_presence` | Cookies and the primary auth cookie are present |
| `stoken_presence` / `stoken_freshness` | `__zp_stoken__` exists and is likely fresh |
| `auth_token_quality` | Core tokens (wt2 / stoken) present |
| `cookie_completeness` | Auxiliary tokens (wbg / zp_at) |
| `cdp` | Chrome DevTools Protocol reachable |
| `cdp_risk_lock` | Whether a CDP code 37 lock is recorded (reads a local file only; no browser or network access) |
| `browser_channel` | CDP compatibility-channel status; not a risk-control bypass path |
| `candidate_search_health` / `candidate_detail_health` | Candidate read-only prerequisites |
| `recruiter_read_health` | Recruiter read-only prerequisites |
| `network` | zhipin.com reachable |

## Login issues

### Import from your everyday Chrome

Chrome's on-disk Cookie encryption on Windows can prevent extraction. Starting with Chrome 144, users already signed in to BOSS Zhipin can use the [browser approval flow](getting-started.en.md#reuse-the-session-in-your-everyday-chrome).

- `CONFIRMATION_REQUIRED` means the terminal did not receive your confirmation. To import, run the command in an interactive terminal and confirm in person.
- `INVALID_PARAM` with `details.reason=interactive_terminal_required` means the invocation used `--json` or lacked a TTY. Run it directly in an interactive terminal and confirm in person.
- `CDP_UNAVAILABLE` means the connection failed. Check Chrome's debugging setting and the local WebSocket address you supplied. If Chrome shows an authorization prompt for this connection, select **Allow**.
- `BROWSER_SESSION_NOT_FOUND` means the CLI could not identify a single target. Keep one BOSS Zhipin tab open in Chrome.
- `AUTH_REQUIRED` or `LOGIN_CREDENTIAL_EXTRACTION_FAILED` means the session could not be imported. Check the job list and sign-in status in the original tab. The CLI keeps its previous session until it can import complete credentials. `details.reason=risk_check_incomplete` means reading a business response body failed or did not finish before the deadline, so the risk check did not finish: nothing is imported and the command does not retry on its own.
- If you see `ACCOUNT_RISK`, leave the tab open and follow the official site's instructions. Pause online CLI operations while the risk lock is in effect.
- `LOCAL_IO_ERROR` means a file error occurred while checking local state or saving the session, including when the configuration file links outside the data directory. Restore access to the affected files before trying again; do not delete the risk lock to bypass it. If the risk-lock file itself cannot be read, the command fails closed as `ENVIRONMENT_RISK_LOCKED`; check the account state on the official site first.

### Cookie extraction fails

```bash
# Force re-login via QR scan
boss logout && boss login
```

### `__zp_stoken__` is still missing after CDP login

A `wt2` cookie alone proves only that the primary cookie was extracted; `auth_state: partial` in `status` means the stored session still lacks `stoken`. Ordinary CDP login (explicit `login --cdp` or automatically selected CDP) rereads cookies after the existing page-identity capture, including tokens generated during its wait or temporary home-page startup. A valid final `__zp_stoken__` cookie takes precedence; only when that is unavailable can a value extracted from the ready page during this call be used, and only if `wt2` is unchanged. Neither the `zp_token` header nor the `bst` cookie is used as a substitute for `stoken`.

If no usable `stoken` is available at the end, login returns `LOGIN_CREDENTIAL_EXTRACTION_FAILED`, reports no login success, preserves any previous session, and does not fall back to QR scanning. Manually check the official BOSS page in the original Chrome window; after confirming it is normal, follow the error's recovery command with the original `--data-dir`, `--role`, and `--cdp-url`. Keep the old credentials and avoid repeated attempts. Stop automation if the page shows security verification, access restrictions, or an account warning.

This fixes extraction timing omissions reproduced offline; it does not establish that every recruiter recommendation page generates this cookie. Windows or live pages that never expose `__zp_stoken__` still need separate verification. The presence of `zp_token` / `bst` alone does not establish equivalence with `stoken`.

### BOSS detects automation (code 36 / `ACCOUNT_RISK`)

Stop the current workflow and retain its run ID or checkpoint. Resolve the login or security-page state before an explicit resume; do not retry through multiple transports.

If the platform reports the account as abnormal, restricted, or banned, that is a platform-side account action the tool cannot fix: stop every automated command (including repeated `boss login`) and use BOSS Zhipin's official support / appeal process. Until the account is restored, do not try to bypass it through CDP, patchright, cookie extraction, or a different network; this tool does not offer unban or bypass capabilities.

Risk errors in the QR login paths may include local context in `error.details.login_diagnostic`:

- `origin` / `stage`: a page check, session probe or response event, and the login stage at observation time.
- `top_path` / `open_pages`: an allowlisted top-level path and the current context's page count when available. Unknown paths use a placeholder; queries and fragments are never included.
- Response events may also include `status`, `resource_type`, `is_navigation_request`, and `frame_scope` (`main_frame` / `child_frame` / `other_page` / `unknown`).

Only existing page/response object properties are read: no extra requests, bodies, cookies, or tokens. Unavailable metadata is omitted or marked unknown. These fields do not establish that a response is harmless, login succeeded, or risk was resolved; stopping and lock persistence remain unchanged. This does not add a failure-window hold or automatic recovery mode.

### Migrating from Browser Bridge in v3.0.0

The Browser Bridge daemon, Chrome extension, and `[bridge]` installation extra have been removed. `boss doctor` no longer probes the old daemon or reports extension checks.

**Upgrading the CLI does not stop an old daemon or uninstall the browser extension.** Stop the old daemon manually, including any copy running in another Python environment, and disable or remove the old extension in `chrome://extensions`. Drop `[bridge]` from installation commands. Do not restart the removed service; migration does not require deleting credentials or your daily browser profile.

For credential-free reads, open and log in to BOSS Zhipin manually in an already-running local CDP browser, keep that tab open, and explicitly select:

```bash
boss --browser-source existing-browser --cdp-url http://localhost:9222 chat
```

This source only reuses an existing target-site tab; it does not read stored credentials, create contexts/pages, navigate, or launch a browser. If unavailable, it returns `BROWSER_SESSION_NOT_FOUND` rather than falling back. `chat` and `chatmsg` keep their httpx path under `auto`; other explicit browser sources follow their declared policy. Keep CDP debugging ports within a trusted local environment, never exposed publicly. A platform risk block stops the workflow and preserves its checkpoint; do not switch channels to retry it.

### Token expired mid-session

```bash
# stoken (core session token) expires after ~24h
# Re-login or use Chrome CDP hydration; auth_token_quality will report the issue
boss logout && boss login
```

## Browser / patchright issues

### Browser kernel install fails (`BROWSER_KERNEL_MISSING`)

The kernel install command must use **the same interpreter that runs boss**.
`uv tool install` / `pipx install` only put `boss` and `boss-mcp` on PATH and keep
patchright inside the tool environment, so a bare `patchright install chromium`
fails with `command not found` (Issue #1060). Both the envelope's
`error.recovery_action` and `boss doctor` print a runnable command that includes the
interpreter path — copy it as is:

```bash
boss doctor                     # prints the runnable install command and the required revision
# e.g. /path/to/python -m patchright install chromium

# Extra troubleshooting when the install itself fails
# macOS / Linux: ensure write access to ~/Library/Caches (macOS) or ~/.cache (Linux)
# Windows: run as admin once
<same interpreter> -m pip install --upgrade patchright
<same interpreter> -m patchright install chromium --with-deps
# If it reports a missing headless shell:
<same interpreter> -m patchright install chromium-headless-shell
```

On Windows, install guidance targets PowerShell. If the interpreter path contains spaces or special characters, the full command looks like `& 'C:\Program Files\Python\python.exe' -m patchright install chromium`; keep the leading `&`, which invokes the quoted path. If you are using cmd.exe, open PowerShell before running this form of command.

When `PLAYWRIGHT_BROWSERS_PATH` is set, use the same environment setting for the kernel install, the CLI, `boss doctor`, and the wizard preflight; the preflight checks only that directory. Relative paths resolve against `INIT_CWD` (or the current directory when unset), and `0` selects `.local-browsers` inside the patchright driver package.

The wizard's “Log in now” option uses the same authentication chain as `boss login`: it first tries to reuse an existing browser login and opens a QR browser only when needed. A missing patchright kernel does not block valid Cookie or existing CDP login; the wizard shows kernel installation guidance only after the QR fallback reports that the kernel is missing.

### `AUTH_REQUIRED` before live tests

`AUTH_REQUIRED` means the selected data directory has no usable login session. It is
not a CLI failure. Validate local commands, schema, MCP, and doctor first; run
`boss login` before live `search`, `detail`, or `status --live` checks.

### `boss-mcp` reports a missing MCP SDK

The default `boss-agent-cli` install does not include the optional MCP SDK. When the SDK is missing, `boss-mcp` writes installation guidance to stderr and exits with code 1, leaving stdout empty; a host may only report that the connection closed. Add the dependency using your original installation method, then restart MCP:

```bash
pip install "boss-agent-cli[mcp]"
# For a uv tool installation
uv tool install "boss-agent-cli[mcp]"
# Inside a source checkout
uv sync --extra mcp
```

`uv tool install` rebuilds the tool environment from the extras you name and does not keep earlier ones: when `crawl` is already installed, list both (`uv tool install "boss-agent-cli[crawl,mcp]"`), otherwise adding MCP removes the crawl dependencies. The `boss-mcp` startup message and the `CRAWL_UNAVAILABLE` recovery guidance spell out the full requirement for the current environment; `pip install` is incremental and unaffected.

You can also use the README's `uvx --from "boss-agent-cli[mcp]" boss-mcp` configuration directly. Missing dependencies inside the SDK and other server failures keep their original errors so you can diagnose the actual cause.

### MCP tools return `CLI_ERROR`

`CLI_ERROR` is a process-level failure between the MCP server and the underlying
`boss` CLI, not a platform response:

- **The CLI could not start** (`error.message` begins with `无法启动底层 boss CLI`):
  `boss-mcp` defaults to the `boss` entry point from its own installation (next to
  the interpreter running the server) and does not depend on the MCP host's `PATH`;
  it falls back to a `PATH` lookup only when that entry point is missing. This error
  means the sibling entry point is absent and `boss` is not on the MCP server
  process's `PATH`, or the `--boss-bin` path is wrong or not executable. No platform operation happened
  (`error.details.outcome_unknown=false`). Install `boss` into the MCP server's
  environment or pass `boss-mcp --boss-bin /path/to/boss`; the README's
  `uvx --from boss-agent-cli[mcp] boss-mcp` puts that environment's `boss` on `PATH`.
- **The child ran but printed no JSON envelope**: read-only tools made no platform
  write (`outcome_unknown=false`) — inspect `error.message`, upgrade to the latest
  release, and retry; write tools have an unknown outcome (`outcome_unknown=true`) —
  verify the actual platform state before retrying.

Common `boss-mcp` startup flags: `--data-dir`, `--platform`, `--role`,
`--browser-source`, `--boss-bin`, `--transport stdio|sse|http`; see
`boss-mcp --help` for every default.

### Windows PATH and UTF-8

If `uv tool update-shell` times out, temporarily expose global tools in PowerShell:

```powershell
$env:PATH = "$env:USERPROFILE\.local\bin;$env:PATH"
```

Permanently fixing it still means re-running `uv tool update-shell` on a stable network, or adding `C:\Users\<you>\.local\bin` to the user PATH by hand.

For Chinese Windows test runs, force UTF-8:

```powershell
$env:PYTHONUTF8='1'
uv run python scripts/quality_baseline.py
```

### Chromium launches but stays blank

- Check `auth_session` via `boss doctor` — if "corrupted", delete `~/.boss-agent/auth/` and re-login
- Check `network` — some regions need a proxy: `HTTPS_PROXY=http://...:port boss login`

### CDP connection refused

```bash
# Verify CDP is actually listening
curl http://localhost:9222/json/version

# If empty, Chrome wasn't started with --remote-debugging-port
# macOS users: make sure Chrome is fully quit first (⌘Q, not just close window)
```

With CDP configured, `boss --cdp-url http://localhost:9222 doctor` checks the channel against that endpoint.

`--cdp-url` accepts only a local loopback endpoint (`127.0.0.1`, `::1`, or the literal host `localhost`), and the returned WebSocket must use the same host and port as the HTTP base URL. Run the CLI and local Chrome on the same machine; remote CDP endpoints are rejected.

### CDP launch examples

macOS:

```bash
/Applications/Google\ Chrome.app/Contents/MacOS/Google\ Chrome \
  --remote-debugging-port=9222 \
  --user-data-dir=/tmp/boss-chrome
```

Linux:

```bash
google-chrome \
  --remote-debugging-port=9222 \
  --user-data-dir=/tmp/boss-chrome
```

Windows PowerShell:

```powershell
$chromeCandidates = @(
  "$env:ProgramFiles\Google\Chrome\Application\chrome.exe",
  "${env:ProgramFiles(x86)}\Google\Chrome\Application\chrome.exe",
  "$env:LOCALAPPDATA\Google\Chrome\Application\chrome.exe"
)

$chrome = $chromeCandidates | Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $chrome) { throw "Google Chrome executable was not found" }

& $chrome `
  --remote-debugging-port=9222 `
  --remote-allow-origins=* `
  --user-data-dir="$env:LOCALAPPDATA\boss-agent-cdp-profile"
```

Then log in via CDP from another terminal:

```bash
boss --cdp-url http://localhost:9222 login --cdp
```

`login --cdp` first scans every browser context in the CDP Chrome: if a context already
holds a BOSS login session (`wt2`), it reuses that context and its existing zhipin tab
directly — no login-page navigation, no polling. It only opens the login page for QR
scanning when no existing login is found. Tab cleanup applies only to pages created by
this call; tabs you already have open are never closed.

When reusing a session, the terminal prints the chosen context index and an "account
fingerprint" (an irreversible hash prefix of the login cookie value — the cookie itself
is never shown), e.g. `context 2/2, account fingerprint c26a7f01`. With multiple browser
windows / incognito pages, or several profiles each logged into a different BOSS account,
the reused context is the first one holding a login session. If the fingerprint is not the
account you want, close the extra windows or keep only the target account logged in, then retry.

After a reuse hit, the CLI runs **one** read-only probe (the user-info endpoint) from the same
page with the browser's own session, never reading stored credentials: a pass is reported as
"verified", but persistence still requires complete `wt2` + `stoken` credentials; a session that
has expired server-side is not persisted and the CLI falls through to the forced re-login path
below; a probe that hits `ACCOUNT_RISK` / `ENVIRONMENT_RISK` stops immediately with no retry and
no channel switch. If the page is not ready or the probe itself fails (network / timeout),
credential checks continue as "unverified" with a stderr hint; a missing final `stoken` still prevents saving.

To skip reuse (switching accounts, or when commands still return `AUTH_REQUIRED` after an
unverified reuse), run `boss login --cdp --force`. It scans and reuses nothing, clears the target
platform's cookies **in the current context only** (other sites and other contexts are untouched,
but the platform account in that Chrome is signed out), then opens the login page for a fresh QR
scan.

## Locking the browser channel: `--browser-source`

`--browser-source stored-cookie --cdp-url <addr>` is a fail-closed strict mode: it locks the browser channel to the exact CDP endpoint you specify and forbids falling back to headless, returning `CDP_UNAVAILABLE` immediately when unavailable. The endpoint can be your daily Chrome's debug port or a long-lived dedicated debug profile — **it only guarantees "locked channel", not reuse of your daily browser's login session**. For the latter, use `--browser-source existing-browser`.

> Note: the `recovery_action` for `CDP_UNAVAILABLE` depends on context; the envelope value is authoritative, and the value declared in `boss schema` is the default suggestion.

Comparison of the three sources:

| Source | Channels | Reads stored credentials | Auto-probes :9222 | Launches browser | Failure code |
|---|---|---|---|---|---|
| `auto` (default) | CDP→headless | yes | yes | allowed | NETWORK_ERROR |
| `existing-browser` | existing CDP only | no | yes | forbidden | BROWSER_SESSION_NOT_FOUND |
| `stored-cookie` | specified CDP only | yes | no | forbidden | CDP_UNAVAILABLE |

## Search / API errors

### `code 36` / `ACCOUNT_RISK`

Risk control stopped the workflow. Keep its run ID/checkpoint, resolve the account or security-page state, and resume explicitly instead of looping retries. If the platform reports the account as abnormal, restricted, or banned, use the official appeal process; this tool does not offer unban or bypass capabilities.

### `RATE_LIMITED`

Too many requests in a window. Stop and wait before retrying instead of re-running right away. The default interval is already 30–60 seconds, and `boss doctor` warns when the lower bound is below 30 seconds; if you are still rate limited, raise the interval above the default:

```bash
boss --delay 60-120 search "python"
# Or set globally (the array form "[60, 120]" is equivalent)
boss config set request_delay 60,120
```

Do not go below 30 seconds: in the measured run a 15-second interval hit code 37 on the third consecutive `search`; see "Measured request-rate boundary" in [Platform Risk Boundaries](platform-risk.en.md).

### `JOB_NOT_FOUND`

- Check if job was taken down on BOSS website manually
- Pass `--job-id` directly if you have `encrypt_job_id`, skips broken detail cache

### Empty search results despite valid query

- Always check `boss doctor` first — often an auth problem surfacing as zero results
- Add `--log-level debug` to see the actual request going out on stderr

### Persistent code 37 in CDP mode (`ENVIRONMENT_RISK` / `ENVIRONMENT_RISK_LOCKED`)

Symptom: with `--cdp-url` (or `--browser-source existing-browser` / `stored-cookie`), every CLI browser request returns
code 37 ("access environment is abnormal"), while browsing BOSS manually in the same Chrome works fine.

Cause: the `__zp_stoken__` cookie in Chrome is maintained by the BOSS frontend's security script. Older versions, in CDP
mode, sent reads such as `job_card` through httpx first, using cookies copied out of Chrome and `__zp_stoken__` as a query
parameter, concurrently with the browser channel. The same stoken showing up from two different client environments gets
flagged, and every later request carrying it receives code 37. Manual browsing recovers because the page reruns its
security check and mints a new stoken; the CLI has no such step.

Current behavior:

- In CDP / explicit browser-source mode, every platform read and write goes through the browser channel only (in-page
  `fetch` with Chrome's own cookies). httpx is never used with the browser's credentials; operations with no browser
  implementation (e.g. recruiter attachment download) return `NOT_SUPPORTED`.
- Detail requests are never concurrent in CDP mode (welfare / activity detail lookups run sequentially) and are spaced
  by `CrawlBudget`.
- When a browser request hits environment-risk code 37, the CLI writes `cdp_risk_lock.json` in the data directory with
  only the SHA-256 hash of the current `__zp_stoken__` and a timestamp — never the value. That hash is diagnostic only
  and never unlocks the lock; before each later CDP browser request the CLI checks only the local lock (without connecting
  to the browser or comparing hashes):
  - while the local lock still exists (whether the hash changed or cannot be read): the request is refused locally with
    `ENVIRONMENT_RISK_LOCKED` (`recoverable=false`) and nothing is sent;
  - only after the user explicitly clears the local lock with `boss clean --risk-lock` may later requests proceed.
- The lock also covers recruiter chat-page actions (`hr reply`, `hr request-resume`, `hr resume --exchange`, where the
  page itself sends the platform requests): only the local lock is checked read-only before the action (without opening a
  CDP connection or reading cookies), and if any `/wapi/` request the page sends during the action returns code 37, the
  lock is recorded and the command returns `ENVIRONMENT_RISK` (code 36 returns `ACCOUNT_RISK`); `error.details.page_risk`
  names the endpoint. Reading the already-loaded list in the chat page for `hr chat` only reads page memory and sends
  nothing, so it is not gated (the list endpoint itself still is).
- `boss login` (whether `--cdp`, common Chrome import, cURL import, or an auto-detected login path) stops immediately while
  the local lock exists: it does not open the login page or run the online probe, and returns `ENVIRONMENT_RISK_LOCKED`.
  Account or environment risk during login also records the lock. `--ignore-risk-lock` is retained only for historical
  compatibility and cannot bypass the local lock.

To recover:

1. In that CDP Chrome, open a BOSS job list page manually (e.g. `https://www.zhipin.com/web/geek/jobs`) and confirm it loads.
2. Confirm the intended official business page has recovered (a working homepage does not prove the target page has
   recovered); `boss doctor` / `boss status` show the local lock state (`cdp_risk_lock`) offline.
3. After confirming recovery, have the user explicitly run `boss clean --risk-lock` to remove the local block, then
   explicitly resume the task. Token or hash changes never clear the lock automatically; local cleanup does not remove
   server-side risk, and another risk immediately relatches the lock. Agents must not clear it on their own.

## Error codes & agent-friendly recovery

Every error response contains `code`, `recoverable`, and `recovery_action`, so agents can react programmatically.

> **Breaking change (code 37 classified by context):** previously every code 37 emitted `TOKEN_REFRESH_FAILED`
> (`recoverable=true`, recovery `boss login`). Now only code 37 whose message explicitly indicates token/stoken expiry keeps
> that behavior; environment-risk wording and ambiguous code 37 responses emit `ENVIRONMENT_RISK` (`recoverable=false`) and are
> never refreshed, retried, or answered with a re-login hint. Agents that branch on error codes should add a terminal
> `ENVIRONMENT_RISK` branch: never auto-login, refresh, or retry it — stop automation, keep the current dedicated profile, and
> let the user verify on the official site before resuming manually.

| Error Code | Meaning | Agent Recovery |
|------------|---------|----------------|
| `AUTH_REQUIRED` | Not logged in | `boss login` |
| `AUTH_EXPIRED` | Session expired | `boss login` |
| `BROWSER_SESSION_NOT_FOUND` | An existing-browser source was selected, but its CDP session or already-open target page is unavailable | Run `boss doctor`; manually open and log in to BOSS Zhipin in the intended local CDP browser, confirm the endpoint is reachable, then retry |
| `RATE_LIMITED` | Too many requests | Wait and retry |
| `TOKEN_REFRESH_FAILED` | stoken refresh failed | `boss login` |
| `ENVIRONMENT_RISK` | The access environment was rejected | Stop automation; keep the current dedicated profile, verify it on the official site, and lower the request frequency |
| `ENVIRONMENT_RISK_LOCKED` | The local environment risk lock has not been explicitly cleared by the user; the request was not sent | Stop automation; have the user confirm the intended official business page has recovered, run `boss clean --risk-lock`, then explicitly resume the task; token changes never unlock it automatically (see above) |
| `EGRESS_CONTRADICTION` | With `BOSS_EGRESS_PROBE_URL` configured, the probe found the exit region contradicts the client's declared language/timezone; the crawl stops before any platform request | Do not rerun unchanged: keep the declared language/timezone and switch back to a matching egress, or unset `BOSS_EGRESS_PROBE_URL` when the check is not needed. The CLI never rewrites language or timezone; `error.details.egress` lists the contradictions |
| `ACCOUNT_RISK` | Risk-control block (code 36) | Stop the workflow, retain its run ID/checkpoint, and resume only after resolving the account or security page |
| `COMPLIANCE_BLOCKED` | Historical mode-policy block | Upgrade to the current version and retry; current execution paths do not emit it |
| `WIZARD_INPUT_REQUIRED` | A headless workflow lacks role/platform/goal/inputs | Complete `--input-json` from the `boss schema` catalog |
| `WORKFLOW_TIMEOUT` | The workflow exceeded its explicit timeout | Retain `run_id`, adjust timeout, and run `boss wizard --resume <run_id>` |
| `WORKFLOW_PLAN_MISMATCH` | An existing `run_id` is bound to a different plan | Resume with the original plan or omit `run_id` to create a new run |
| `WORKFLOW_BUSY` | The same `run_id` is already being executed by another invocation (another terminal, agent, or MCP call); this call ran no steps and left the checkpoint untouched | Check progress with `boss wizard --status <run_id>` and `--resume` once the current execution has ended; never resume the same `run_id` concurrently |
| `WORKFLOW_NOT_FOUND` | The local workflow run does not exist or the `run_id` is wrong (`boss wizard --status` / `--stop` / `--resume`) | Run `boss wizard` to create a new run, or check the ID with `boss wizard --status <run_id>` |
| `WORKFLOW_ALREADY_FINISHED` | A stop was requested for a completed workflow; the run exists and its state was not modified | Use `boss wizard --status <run_id>` to inspect its result and final state, or create a new workflow if needed |
| `CRAWL_BUSY` | Another invocation is executing the same crawl run; this call sent no requests and left its checkpoint untouched | Use the returned `boss crawl status <run_id>` command for the same data directory, then resume once the current execution ends; never resume the same run concurrently; `status` / `results` / `stop` remain available |
| `CRAWL_PROFILE_BUSY` | The crawl profile directory for this data directory is in use by another running crawl Chrome (the pid in `SingletonLock` is still alive); this call sent no requests and did not delete the lock file | Use `boss crawl status <run_id>` to find the running crawl and wait for it to finish before starting or resuming; never run the same data directory's crawl browser concurrently, and do not delete `SingletonLock` |
| `CRAWL_RUN_NOT_FOUND` | The local crawl run does not exist or the `run_id` is wrong (`boss crawl status` / `resume` / `results`, etc.) | Run `boss crawl start <query>` to create a new run, or check with `boss crawl status <run_id>` using the real ID |
| `CRAWL_RUN_FINISHED` | A stop was requested for a crawl run that already finished (completed / failed / stopped / risk_stopped); the run state was not modified | Check the final state with `boss crawl status <run_id>` and read collected results with `boss crawl results <run_id>`; start a new run to crawl again |
| `CONTACT_NOT_FOUND` | The contact is not in the chat list: the `security_id` may have rotated, or they are no longer listed | Run `boss chat` to inspect conversations; retry with the uid if you have it |
| `SAVED_SEARCH_NOT_FOUND` | A local preset / watch does not exist: `boss search --preset` / `boss watch run` referenced a name that was never saved | List existing entries with `boss preset list` / `boss watch list`, then recreate with `boss preset add` / `boss watch add` if needed |
| `SHORTLIST_ENTRY_NOT_FOUND` | The job is not in the shortlist (that `security_id` / `job_id` combination), so `boss shortlist annotate` has nothing to annotate | Add it first with `boss shortlist add <security_id> <job_id>`, or check existing entries with `boss shortlist list` |
| `RESUME_FILE_INVALID` | A local resume file is corrupt or has wrong field types, so `boss resume show` / `edit` / `export` / `clone` / `diff` cannot read it (`boss resume list` reports these files in `hints.corrupt`) | Fix the matching `.json` under `resumes/` and retry, or run `boss resume delete <name>` and recreate it; the file exists only on this machine |
| `JOB_NOT_FOUND` | Job removed or invalid | Re-search with `boss search <keywords>`, or check `boss recommend` |
| `ALREADY_GREETED` | Already messaged recruiter | Skip |
| `CONFIRMATION_REQUIRED` | Operation target and content not approved | Preview with `hr greet --dry-run`, `hr accept-resume <friend_id> --message-id <mid> --dry-run`, `hr collect --geek-id <id> --security-id <id> --dry-run`, or `hr location <friend_id> --dry-run`; set `--yes` only after explicit operator approval. Agents must not infer approval. |
| `RESUME_ACCEPT_RESULT_UNKNOWN` | Resume acceptance result is unconfirmed | Keep `accepted=null` and check the request on the official page; never automatically retry acceptance. |
| `ACTION_UNCONFIRMED` | A write was dispatched, but its response was interrupted, was not JSON, or the page action could not be confirmed; it may already have taken effect (also raised by `--resume` when the executor was terminated before confirming the result) | Never resend automatically: candidates check greetings with `boss chat` and applications with `boss me --section deliver`; recruiters check `boss hr chatmsg <friend_id>`. The envelope carries `replay_safe: false` and `outcome_unknown: true`, and follow-up commands retain the current data directory. Recruiter page actions may also include page logs, WebSocket counts (`ws_evidence`, including `ws_send_without_text`: frames with no readable text) and history read-back evidence (`history_checked` / `history_matched_count` / `history_attempts` / `history_new_count` / `history_self_count` / `history_recipient_count`). |
| `MESSAGE_NOT_SENT` | The chat page proved before calling `sendText()` that a precondition failed, such as a conversation switch or an editor that is still loading; no message was sent | Fix the chat page state and retry safely. The envelope carries `send_attempted: false`, `request_sent: false`, `outcome_unknown: false`, and `replay_safe: true`; no platform verification is needed first |
| `EXCHANGE_NOT_AVAILABLE` | The phone/WeChat exchange button is still locked (you have not sent a message in this conversation yet); nothing was sent | Reply to the candidate first (`boss hr reply <friend_id> <message>` or `boss hr request-resume <friend_id>`), then retry the exchange. `error.details` lists the disabled signals that were hit. |
| `GREET_RESULT_UNKNOWN` | Send reserved, outcome unconfirmed | Check `boss hr chat --job-id <id>`; never automatically resend. Keep the local reservation and use the official page if needed. |
| `LOCATION_ALREADY_SENT` | A work-location card was already sent in this conversation, and the local record blocks a duplicate | Check the card with `boss hr chatmsg <friend_id>`; do not delete the local record to resend |
| `LOCATION_RESULT_UNKNOWN` | Work-location send outcome is unconfirmed | Keep the local reservation and check `boss hr chatmsg <friend_id>` for the card; never resend automatically |
| `LOCAL_STATE_WRITE_FAILED` | Local state could not be saved; the platform outcome must be determined from `error.details`: it may be a confirmed success, a provably unsent or explicitly rejected request, or an unknown result | Use `error.details` to pick the recovery path: when `sent` / `applied` / `greeted` is `true`, the platform confirmed success — do not resend; confirm disk space and cache-directory permissions, then follow up. When `request_sent` is `false`, the request was not sent or was explicitly rejected — release the local reservation with the targeted `clean` command in `recovery_action` before deciding. When `outcome_unknown=true` or the outcome cannot be proven, verify on the official page first and never resend automatically. `replay_safe` is always `false` |
| `LOCAL_IO_ERROR` | A local file could not be read or written (export path, `config.json`, cache) | Do not retry automatically: make sure the target path is a writable directory (not an existing file of the same name) with enough disk space, then run the command again |
| `MODEL_REGISTRY_INVALID` | The local model registry `models/registry.json` is unreadable (interrupted write, broken manual edit) | Fix or delete the file and retry; deleting it only drops the registry entries — the model files stay on disk, and re-running `boss ai local import` rebuilds them |
| `AUTOMATION_BUSY` | The recruiter automation control lock `automation/.control-lock.sqlite3` is held by another boss command (a `database is locked` while opening the circuit breaker, resuming, or writing state), so this control update did not take effect | Wait for the boss command holding the lock to finish and retry; the lock file itself is intact and does not need to be deleted. `agent stats` shows the current state. This is not about the cache database `cache/boss_agent.db` |
| `AUTOMATION_RUN_BUSY` | Recruiter automation is already running against the same data directory in another process (the `automation/.run-lock.sqlite3` lock is held for the whole cycle), so this call sent no requests | Wait for the other `boss agent run` to finish and retry; `agent stats` shows the current state. Do not run the same data directory concurrently |
| `AUTOMATION_STATE_INVALID` | The recruiter automation state `automation/state.json` is unreadable or has fields of the wrong type, or a record in the queue files `pending-actions.jsonl` / `human-review-queue.jsonl` has an unreadable `confidence` or `action`, so `boss agent run` / `stats` / `pending` / `review` cannot continue (a broken `stop.json` is treated as an open circuit breaker) | Fix the file and field named in `error.message` and retry; deleting `state.json` loses automation deduplication and progress history, so back it up first |
| `SAVED_SEARCH_INVALID` | A local preset / watch has unreadable params (`saved_searches.params` is not a JSON object), so `boss search --preset` / `boss watch run` cannot continue | Run `boss preset remove <name>` (or `boss watch remove`) and add it again; the params live only in the local cache, so deleting them does not touch platform data |
| `CACHE_RECORD_INVALID` | A local crawl / workflow record is unreadable (`crawl_runs`, `crawl_jobs`, `workflow_runs` or `workflow_steps` JSON columns cannot be parsed), so the checkpoint cannot be resumed | Re-create the task (`boss crawl start` for crawl, `boss wizard --input-json` for workflows); the record lives only in the local cache, already-exported files are left untouched, and the `boss wizard` task list skips broken records and names them |
| `CACHE_DATABASE_INVALID` | The local cache database `cache/boss_agent.db` is corrupted or occupied by another file (`file is not a database`), so nearly every command that reads or writes local state fails | Back up the file, delete it and retry; a fresh empty database is created automatically. The shortlist, presets, watch history and task checkpoints in it are lost, while platform data is untouched. Retryable failures such as a concurrent lock never report this code |
| `CACHE_BUSY` | The local cache database `cache/boss_agent.db` is being written by another connection (`database is locked`), so the SQLite write lock cannot be acquired within the busy timeout | Wait for the other boss command or program holding the cache to finish writing, then retry. The file itself is intact — do not delete it, and platform data is untouched. If it keeps happening, check for leftover background boss tasks |
| `ALREADY_APPLIED` | Already applied | Skip; review applications with `boss me --section deliver`, or follow up with `boss chat` |
| `GREET_LIMIT` | Daily greet quota hit | Pause until tomorrow |
| `LOCAL_GREET_LIMIT` | Local daily greeting limit reached (local `daily_greet_limit`, counting today's successful greetings in the local calendar day); no request was sent | Retry tomorrow (local calendar day), or raise `daily_greet_limit` (e.g. `boss config set daily_greet_limit 20`; 0 means unlimited). `error.details` carries `limit` / `used` / `outcome_unknown: false` / `request_sent: false`; in `batch-greet`, over-limit candidates appear in `skipped`; the wizard `greet` goal stops before sending and persists a failed checkpoint |
| `NETWORK_ERROR` | Connection failed | Retry with backoff |
| `UNKNOWN` | The platform returned an unrecognized error (it does not match expired session, rate limit or risk control), and a write response cannot prove the action did not happen | Do not retry automatically: check the official page for the actual result, run `boss doctor` to verify session and network, then run the command once more; if it still fails, open an issue with the command and `error.message`. The envelope always carries `replay_safe: false`; the browser channel reports a non-JSON write response as `ACTION_UNCONFIRMED` |
| `INTERNAL_ERROR` | CLI bug or unexpected platform data shape | Do not retry; upgrade, and if it persists open an issue with the command and error.message |
| `INVALID_PARAM` | Bad argument | Fix parameter |
| `CONFIG_INVALID` | A local config file (`config.json` / AI settings) is corrupt or holds an invalid type or enum value: the command stops before any platform request, and rerunning it reproduces the failure | Fix it with `boss config reset <key>` / `boss ai config` / `boss ai local configure` as named in the envelope's `recovery_action`, then retry; do not rerun the same command unchanged |
| `AI_NOT_CONFIGURED` | AI service not set up | `boss ai config` |
| `AI_API_ERROR` | AI provider call failed | Retry / check key |
| `AI_TIMEOUT` | The AI service did not respond within the local timeout (60 seconds by default) and the request did not complete; this is not a connectivity failure, and retrying unchanged will hit the same limit again | Raise the wait limit with `boss ai config --timeout-seconds <larger-value>`, or lower `--max-tokens` / switch to a faster model and retry |
| `AI_PARSE_ERROR` | AI response not JSON | Retry |
| `PLATFORM_NOT_SUPPORTED` | The current platform does not support this role or subcommand | Switch to a supported platform (e.g. `boss --platform zhipin hr ...`) |
| `BROWSER_KERNEL_MISSING` | patchright browser kernel missing or mismatched (including non-login commands that launch a browser: `search` / `detail` / `greet` / `chat` / `me` / `wizard`, and `resume export --format pdf`) | `<interpreter running boss> -m patchright install chromium` (the envelope's `recovery_action` gives the full command); if the headless shell is missing, run `-m patchright install chromium-headless-shell` with the same interpreter. This is a deterministic failure; retrying will not help |
| `BROWSER_START_FAILED` | Local browser or system dependency startup failed (not a missing kernel: for example a missing shared library such as `libnss3.so`, no execute permission, or the launcher exiting immediately); the command fails before sending any platform request | Do not retry automatically: run `boss doctor` to check the browser kernel and system dependencies, fix the cause shown in `error.details.cause` (install the missing shared library, correct permissions), then rerun the original command manually |

## Windows smoke checklist

```powershell
boss --version
boss doctor
boss status
boss login
boss status --live
boss search "Python" --page 1
boss detail <security_id>
```

Before login, `boss status` returning `AUTH_REQUIRED` is expected and should not be counted as a live-platform failure.

## Glossary (Chinese terms kept in code)

| Term | Meaning |
|------|---------|
| `stoken` | Session token — core auth credential for BOSS API |
| `wt2` | Long-lived bearer token, paired with stoken |
| `wbg` / `zp_at` | Auxiliary cookies used by wapi endpoints |
| `security_id` | Per-job opaque ID returned by search; used by detail and local organization commands |
| `encrypt_job_id` | Alternative job ID for the httpx fast path (skips browser) |
| `CDP` | Chrome DevTools Protocol — compatibility login mechanism, not a risk-control bypass |
| `wapi` | BOSS Zhipin internal JSON API (behind `www.zhipin.com/wapi/...`) |

These terms appear in JSON responses and error messages as-is — we deliberately don't translate them to keep parity with BOSS's own naming.
