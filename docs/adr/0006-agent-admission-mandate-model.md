# Agent Admission and Mandate Model for Proactive Operations

## Status

Accepted (design document, December 2026). No code is implemented by this record; if the model is ever realized, the landing point is an admission layer inside `src/boss_agent_cli/automation/`.

## Context

The project already bounds *how* work runs: every long-running flow is constrained by timeout, retry, request/detail/wall-clock budgets, checkpoints and the stop switch, and platform risk control is a hard boundary ([architecture](../architecture.md), [platform risk boundaries](../platform-risk.md), [crawler](../../src/boss_agent_cli/crawler/) stop signals, [automation safety guard](../../src/boss_agent_cli/automation/safety.py)). This answers "once work has started, how far may it go?".

The other half is unanswered: *who, within what scope, at what strength may initiate work at all?* Today a scan run begins because a human ran a command; there is no recorded answer to whether an agent-triggered run — for example on a schedule, or after an inbox event — was admitted, and how wide its scope may be. The admission/mandate model of the upstream `deepseek-ai/dsh-superagent` design supplies that missing half, restated here in this repository's terms.

Without it, a future proactive capability has nothing to hang its authorization on, and the existing fivefold constraints would be asked to carry a question they were never designed to answer.

## Decision

Proactive capability is governed by an admission model with three records and three admission strengths. This ADR fixes the vocabulary and the defaults; implementation is out of scope.

### Vocabulary

- **Trigger** — an event source that can propose work: a user prompt, a schedule, a platform inbox event (for example a new candidate message), or a watcher. Triggers may propose; they never authorize.
- **Ticket** — a discrete unit of work created from one trigger. A ticket names its target scope (which account, which conversation set, which platform surface) and carries its own budget references; resuming a run keeps the `run_id` contract from [platform risk boundaries](../platform-risk.md), not a new ticket.
- **Mandate** — the immutable scope a ticket is admitted under: action classes, targets, and strength. A wider scope is a new ticket with a new mandate, never an in-place widening of an existing one. Mandates are recorded, inspectable, and revocable only by explicit user action.

### Admission strengths

- `explicit` — the user issued the instruction in this conversation or configuration. Write actions are permitted within the stated scope.
- `inferred` — a rule or policy derived the action from prior intent. Inferred mandates get conservative defaults: record-only, narrowest scope, and no expansion without a new explicit mandate.
- `not admitted` — the default. Anything without an explicit or inferred mandate is refused, and the refusal is recorded as an event like every other outcome.

### Record-only shadow mode as the default starting point

New proactive capabilities start in shadow mode: the admission layer evaluates triggers and writes proposed actions to the local event log with their would-be mandate, but performs no write action. This mirrors the existing `dry_run` behavior of the automation runner, where decisions are computed and dispatched events are recorded without real sends. Execution begins only after the user explicitly opens the mandate for that capability class; the opening is itself an explicit-strength mandate.

### Relationship to existing bounds

- Admission decides whether a ticket may exist at all; the fivefold constraints (timeout, retry, budget, checkpoint, stop) bound what it does while it runs. Both apply.
- Platform risk remains the hard boundary. A valid mandate is not a reason to continue through a risk code; on risk hit, checkpoint and stop exactly as today, and the open circuit breaker blocks new tickets independently of any mandate.
- `automation/safety.py` keeps its per-run quotas and circuit breaker; admission sits in front of it and decides whether the run starts, not how far inside it may go.

## Consequences

- Any future proactive capability (scheduled runs, inbox-driven automation, watchers) needs an admission decision record before its first proposed action; "the user seemed to want this" is not a mandate.
- Shadow mode gives every such capability a reviewable trace before its first write action, and the trace is local and redacted like existing event logs.
- Scope creep becomes visible: a ticket that wants more actions, targets or breadth must produce a new mandate, so widening always has a discoverable origin.
- The model adds design surface without runtime cost today; nothing in this record changes command behavior, envelopes or error codes.
- If implemented, the landing point is an admission layer inside `src/boss_agent_cli/automation/`, reusing the existing event log, storage and stop semantics; that implementation requires a new ADR of its own.
