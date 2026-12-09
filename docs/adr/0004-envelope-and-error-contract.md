# The Seven-Key Envelope and Registry-Driven Error Contract

## Status

Accepted (recorded retrospectively on 2026-11-06). Updated for the unreleased package 4.0.0 / envelope 2.0 source integration; no release is claimed.

## Context

boss-agent-cli has four entry points — the terminal wizard, the JSON envelope, the MCP server and the Python API. Agents need a single machine-readable shape that does not change per command, and they need to decide whether a failure is retryable without parsing prose. Early versions leaked raw Click text, English OS errors and generic `NETWORK_ERROR` retries for deterministic failures, which caused agents to retry the same invalid input or the same local I/O problem indefinitely.

## Decision

Every command writes exactly one JSON object to stdout with exactly seven keys:

```json
{"ok": ..., "schema_version": "2.0", "command": ..., "data": ..., "pagination": ..., "error": ..., "hints": ...}
```

- `exit 0` ⇔ `ok=true`; `exit 1` ⇔ `ok=false`. `--exit-codes sysexits` maps error classes to semantic exit codes without changing the envelope.
- Every error envelope carries `code`, `recoverable` and `recovery_action`. Metadata lives in `schema/error_codes.py`, is published through `boss schema`, and is the single source used by display/output helpers.
- Usage errors raised by Click — including localized custom validators — are translated into `INVALID_PARAM` envelopes; they never escape as raw English text or as retryable network errors.
- Deterministic failures (`TypeError`, `AttributeError`, `KeyError`, `IndexError`, `OverflowError`) map to `INTERNAL_ERROR` (`recoverable=false`); local filesystem failures map to `LOCAL_IO_ERROR`; platform risk maps to terminal stop codes. Only genuine transport problems remain retryable.
- `hints` has two audiences: `next_actions` (commands an agent can execute, shell-quoted where they embed user input) and `operator_actions` (natural-language instructions for a human). A TTY renders only the latter, to stderr.
- Logging and terminal rendering never write to stdout. The output layer redacts sensitive keys before serializing.
- Envelope 2.0 uses validated identities derived from registered Click paths, not old internal policy keys. Dotted layers preserve hyphens; recruiter paths start with `hr`. Wizard and recruiter resume have explicit action branches. Names carry no safety semantics.
- Identity is frozen before redaction/serialization. Explicit validated identity wins over invocation scope. Direct output helpers cannot infer identity from their historical `command` argument: success without an operation becomes `INTERNAL_ERROR`; errors without identity keep their original classification and safety evidence under diagnostic `boss` (or request-level `mcp`).
- MCP accepts normal children only at 2.0 with a registered identity; unsupported versions fail conservatively without replay. Risk children take precedence over version/identity rejection and always stop. If identity or version does not match, only the recognized risk code survives; the server supplies recovery guidance instead of attributing another operation’s checkpoint, hints or replay evidence to this request.
- Package 4.0.0 and envelope 2.0 change together. See the [migration contract](../maintainer/envelope-command-migration.en.md); historical one-to-many records cannot be rewritten without request-side evidence.

## Consequences

- All four entry points share one contract; the MCP server parses the same stdout envelope.
- New error codes must be registered with message, `recoverable` and non-empty recovery text; tests enforce this and reject unregistered codes.
- Every command is testable against the same invariants (single stdout object, exit-code mapping, error keys, redaction).
- Changing the envelope shape or error semantics is a breaking change and requires a release note and ADR update.
