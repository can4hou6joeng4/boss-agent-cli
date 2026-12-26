# ego lite browser provider evaluation

> Date: 2026-12-18; rechecked against the v4.2.19 baseline on 2026-12-26. This document
> records the evaluation and a future explicit opt-in design. It does not claim that
> ego lite is integrated at runtime. The subject of this evaluation is the `boss`
> CLI runtime browser channels; the day-to-day boundary for maintainers / agents
> using ego lite interactively is documented in
> [ego-browser usage boundary](../maintainer/ego-browser-usage.md), and the two do
> not conflict.

## Conclusion

This version does not change the browser runtime. `auto` remains
`CDP → headless`, and the public `--browser-source` values remain `auto`,
`existing-browser`, `stored-cookie`, and `httpx-only`. This round adds no
command, option, error code, or MCP parameter.

ego lite TaskSpace is not Playwright CDP, and the CLI does not expose a verified
Python transport contract equivalent to the existing
`BrowserSession.request()`. Inserting ego lite into the default chain, or
shipping a detect-only provider that is always unavailable, would change the
public default without verified account identity, write-outcome boundaries, or
risk-stop guarantees. It is therefore not implemented.

## Capabilities checked

The local `ego-browser skill` output reports ego lite `v2.3.1` with (rechecked on
2026-12-26: local ego-browser `0.6.5.39`, usage guide still `v2.3.1`, capability
description not stale):

- TaskSpace and Page APIs through `ego-browser nodejs`;
- `page.goto()`, `page.evaluate()`, `page.fetch()`, and `page.cdp()`;
- page labels, user control, waits, and `task.finish()` lifecycle;
- an explicit warning that this is not Playwright, so locator, context, or
  Playwright CDP semantics must not be assumed.

These capabilities are enough to describe a future transport. They do not prove
the following runtime contracts:

- stable, versioned API and error-shape detection;
- proof that the ego browser and local login state belong to the same account
  before any business request;
- proof of whether a write was sent if the Node process or TaskSpace exits
  during the request;
- one-to-one mapping from security pages, verification challenges, account
  risk, and rate limits to the existing error classification;
- consistent concurrency, checkpoint, and stop behavior across the TaskSpace
  lifecycle.

## Rejected options

### Insert into `auto`

Rejected. `auto = CDP → headless` is a public contract. Existing schema, help,
policy gates, and caller recovery actions depend on it. An unverified ego
transport would change the default runtime path.

### Treat TaskSpace as CDP

Rejected. The ego lite TaskSpace and Page APIs are not Playwright CDP. They
cannot satisfy the `existing-browser` contract of reusing only an already-open
CDP target page.

### Ship a detect-only provider

Rejected. A provider that is tried first but always returns unavailable adds no
real capability while changing channel-attempt order, diagnostics, and test
expectations. That is an unearned public behavior change.

## Future explicit opt-in design

If a repeatably verified interface becomes available, ego lite should be an
independent transport enabled explicitly, rather than replacing `auto` or
overloading `existing-browser`.

A separate transport option such as `--browser-transport ego-lite` is
recommended; login-state source remains expressed by the existing
`--browser-source`. Without that explicit choice, the runtime keeps
`CDP → headless`. Any such option must update schema, CLI and MCP help,
bilingual documentation, and tests together.

### Startup and account identity

1. Invoke ego lite only through a local subprocess with explicit time and output
   bounds. First read `ego-browser skill` or an equivalent capability
   declaration; do not guess version differences.
2. Create one uniquely named TaskSpace per CLI session and operate only on Pages
   owned by the CLI. Never take over or close user Pages.
3. Before any business request, read `wt2` from the ego browser, compute its
   SHA-256 in memory only, and compare it with the local credential digest.
   Unreadable, mismatched, or unknown identity must fail closed; never silently
   use another account's session.
4. Pass request payloads through stdin, not process arguments. Logs, errors, and
   test evidence must not contain cookies, tokens, `security_id`, or raw page
   bodies.

### Requests and risk

1. The transport returns only structured page `fetch` results. Request budgets,
   throttling, local risk locks, platform-code classification, security-page
   detection, and redaction remain in the existing client layer.
2. Business responses retain the existing marker semantics: HTTP 403, non-JSON
   security pages, and platform risk codes stop the workflow. `ACCOUNT_RISK`,
   `ENVIRONMENT_RISK`, and `ENVIRONMENT_RISK_LOCKED` must never be retried
   because the transport changed. `RATE_LIMITED` is a separate response: only
   declared replay-safe reads may resume after cooldown. A dispatched write with
   an unconfirmed outcome closes as `ACTION_UNCONFIRMED` and must not be replayed
   or resent through another transport automatically.
3. Dispatch at most once per request. If the transport or subprocess fails after
   dispatch, writes close as `ACTION_UNCONFIRMED`; reads may retain the existing
   replay-safe decision. Never switch back to CDP or headless and send again
   automatically.
4. Verification challenges, security checks, and account restrictions are left
   to the user on the official page. The adapter does not simulate challenges,
   refresh risk pages, or treat a transport switch as recovery.
5. On a risk stop, preserve the current workflow or checkpoint and the page the
   user needs to inspect. Do not call `task.finish()` on the error path and hide
   the evidence.

### Bounded runtime and lifecycle

- The subprocess, each request, TaskSpace startup, and page waits all need
  explicit timeouts. Failures do not trigger automatic restarts or unbounded
  retries.
- `stop` must cover Python waits, the Node subprocess, and TaskSpace cleanup.
- On clean success without risk, finish only TaskSpaces and Pages created by the
  CLI.
- For a write with unknown outcome, the user must verify the platform record
  before any retry. The adapter must not guess by cleaning up and running again.

## Acceptance before enablement

Before publishing a new transport, at minimum:

- pin and record the verified ego lite version and capability probe;
- use a fake ego runtime to cover success, unavailable, account mismatch,
  security page, 403 / 429, non-JSON, subprocess timeout, and post-dispatch
  exit;
- prove `existing-browser` still uses CDP only and existing `auto` tests remain
  unchanged;
- run one controlled smoke test on a real account with explicit authorization,
  recording date, version, command class, and redacted outcome;
- update schema, CLI and MCP help, Chinese and English docs, error codes, and
  recovery actions together.

## Current status

- Runtime integration: not implemented.
- Default chain: remains `auto = CDP → headless`.
- `existing-browser`: remains CDP-only, with no stored-credential read, browser
  launch, or fallback.
- Schema, help, and MCP value domain: unchanged.
- Real BOSS account verification: not performed.
- Recheck on 2026-12-26 (v4.2.19): all of the above still hold; `POLICIES` still
  has no `ego-lite` value, and `--browser-source` choices remain `auto`,
  `existing-browser`, `stored-cookie`, and `httpx-only`.
