# Shell Agent Integration Example

Applies to the current `boss-agent-cli` open-capability CLI contract as of August 10, 2026.

## Good fit when

- your agent framework only needs a shell or subprocess tool
- you want to expose `boss` as a reusable external command inside an existing orchestrator
- you want the most universal, lowest-dependency integration path

## Minimal integration

Core rule: let the host do only two things, "run the command" and "parse JSON". Do not reimplement the BOSS Zhipin protocol inside the host.

Recommended wrapper flow:

```text
1. Run `boss schema`
2. Run `boss status`
3. If not logged in, run `boss login`
4. Run `boss search`
5. Run `boss detail`
6. When the result is promising, run `boss shortlist add` for local organization; draft job-specific materials from verified user facts
```

Minimal command chain:

```bash
boss schema
boss status
boss search "Golang" --city 广州 --welfare "双休,五险一金"
boss detail <security_id>
boss shortlist add <security_id> <job_id>
```

If the host supports a single wrapper function, use something like:

```python
def run_boss(*args: str) -> tuple[int, dict | None, str]:
	result = subprocess.run(
		["boss", "--json", *args],
		check=False, capture_output=True, text=True, encoding="utf-8",
	)
	try:
		payload = json.loads(result.stdout)
	except (ValueError, RecursionError):
		payload = None
	if not isinstance(payload, dict) or type(payload.get("ok")) is not bool:
		payload = None
	return result.returncode, payload, result.stderr
```

Treat the call as successful only when the exit status is zero and the envelope has `ok=true`. Preserve a valid error envelope even on nonzero exit; inspect its error code, recovery action, and unknown-outcome details. If the status and envelope disagree or stdout has no valid envelope, treat this as a subprocess/protocol failure rather than assuming a write was not sent. Use stderr only as diagnostics, not as a result; redact it before logging or sharing. Handle launch or output-decoding exceptions in the host as subprocess failures.

For schema version `1.0`, dispatch using the command and arguments the host originally supplied, not by splitting the envelope's `command` identifier. It can use a top-level name (`config`), a dotted name (`ai.local.status`), or a hyphenated legacy name (`favorites-list`). More than one operation can return the same identifier. Treat missing or invalid JSON as a host/subprocess failure, not evidence that a platform write did not occur. See [the command contract](../commands.en.md) and [Issue #809](https://github.com/can4hou6joeng4/boss-agent-cli/issues/809).

## Authorization boundary

Keep the default workflow read-only: search, inspect details, organize the local shortlist, export local reports, and draft materials from confirmed facts. Do not run `boss apply`, `boss greet`, `boss batch-greet`, or any platform write unless the user names the specific job in the current conversation and confirms immediately before the action.

Perform one external action at a time, read the explicit platform result, then ask before the next job. Do not create outreach queues, run unattended bulk actions, reuse identical greetings, or retry an action with an unknown result. On `ACCOUNT_RISK`, `ENVIRONMENT_RISK`, a verification page, or a rate limit, stop and retain the checkpoint; do not bypass platform controls.

## Recovery flow

Standard order:

```bash
boss doctor
boss status
boss login
boss search "Golang" --city 广州
```

General advice:

- do not continue follow-up actions when `ok=false`
- on `AUTH_REQUIRED`, restore login first and only then retry `boss search`
- on `RATE_LIMITED`, stop external actions, keep the checkpoint, and wait for an explicit user decision before any retry
