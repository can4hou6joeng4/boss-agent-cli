# Breaking changes and upgrade guide contract

> Scope: breaking changes to the JSON envelope, command / schema identifiers and local persistent state (`~/.boss-agent/`).
> [Release checklist](release-checklist.md) · [Envelope command migration contract (3.x → 4.0)](envelope-command-migration.en.md) · [ADR0004](../adr/0004-envelope-and-error-contract.md) · [中文](upgrade-guide.md)

## When an upgrade note is mandatory

An externally visible breaking change must ship, **in the same PR**, an upgrade note plus a migration mapping. Do not batch these notes until release day. A change is breaking when any of the following applies:

- The seven-key envelope `{ok, schema_version, command, data, pagination, error, hints}` changes shape, its `schema_version` value (currently `2.0`, source of truth in `src/boss_agent_cli/services/operation_identity.py`), or the semantics of `command` / `error` / `hints`.
- The capability surface described by `boss schema --format native`, MCP tool names, or the parameter contract change.
- The layout or semantics of local persistent state change: the tables of `cache/boss_agent.db`, the encrypted login state under `auth/`, `config.json`, `resumes/`, or `cache/index_cache.json`.
- Exit codes, error codes (`src/boss_agent_cli/schema/error_codes.py`) or the `recovery_action` guidance change.

Pure additions (new commands, new tools, optional envelope fields) do not need a dedicated upgrade note, but they must land in the `CHANGELOG.md` `[Unreleased]` section. When the judgment is unclear, treat the change as breaking: one extra note costs far less than users reading new data with an old parser.

## Where it goes

- Version-level upgrade notes live in `docs/releases/<version>.md`, the single source for the GitHub Release body; written once on release day and never edited while the batch accumulates (see section 1 of the [release checklist](release-checklist.md)).
- During development, breaking changes are first recorded in the `CHANGELOG.md` `[Unreleased]` section, stating the impact surface (envelope / schema / local state) and the affected version range.
- When a single change needs a full migration mapping table (like the command-identifier migration of 3.x → 4.0), follow the `envelope-command-migration.en.md` pattern: put the contract and the full mapping table under `docs/maintainer/`, and link to it from `docs/releases/<version>.md` with an absolute path pinned to `v<version>`.
- Each table is maintained in exactly one place: the CHANGELOG and the release note reference it instead of copying it, so the three records cannot drift apart.

## Migration mapping format

The mapping table must answer three questions: what the old value meant, what the new value means, and how to tell them apart. Reuse the column layout of 4.0.0:

| Column | Content |
|---|---|
| Operation | New identifier or target state |
| CLI path / discriminator | The real CLI path or parsing evidence that distinguishes old from new |
| Historical static value / boundary | Static values in the old envelope; one-to-many relations stated as they are |
| MCP tool/action/default | The matching MCP tool, action and default |

Hard requirements:

- One-to-many legacy values must state that "the old envelope alone cannot recover the action"; request-side argv / tool / action must be upgraded together, and MCP tools are not guaranteed to map one-to-one onto operations.
- Never rewrite historical records in place: correlate historical results by invocation ID plus the original argv or tool/action; do not infer new semantics from old records.
- Values that cannot be resolved statically are labelled "dynamic helper (not statically resolved)" honestly, never presented as statically certain values.
- Migration notes never promise permission, dispatch or safe replay; an operation identifier is not a retry permit.

## Compatibility principles for local state

Current inventory (code is the source of truth; re-check before changing it):

- `cache/boss_agent.db`: the SQLite cache (`CacheStore`, see `src/boss_agent_cli/cache/store.py`). Schema evolution goes through idempotent `PRAGMA table_info` checks plus `ALTER TABLE ADD COLUMN`, with check and change executed in one `BEGIN IMMEDIATE` write transaction (`_migration_write_transaction`) so concurrent processes never migrate twice.
- `auth/session.enc` and `auth/salt`: the Fernet-encrypted login state (`TokenStore`). A corrupt ciphertext is treated as logged out and the user is guided to log in again, while the `salt` is kept for the next login.
- `config.json`: merged onto built-in defaults at startup; unknown keys are tolerated and invalid values fall back to defaults, so an old file never blocks startup.
- `resumes/*.json` and `cache/index_cache.json`: file-level state; `resumes/` keeps a legacy-filename fallback so files written by older versions stay readable.

Evolution rules:

1. **Add only; never change the meaning of old data.** New columns must carry defaults that are safe for existing rows; the meaning of existing columns is never rewritten and existing field semantics are never reordered.
2. **Evolve monotonically; never delete or overwrite an old generation.** Migrations do not DROP old tables, columns or files. When a rebuild is unavoidable (such as the primary-key rebuild in `_migrate_dedupe_keys`), do "create new table → copy readable old rows → RENAME" inside one write transaction, keeping everything; uncertain legacy rows keep an empty attribution instead of being silently dropped.
3. **Migrations must be concurrency-safe.** Serialize the check and the change in one transaction; a lock-wait timeout is reported as busy, constraint conflicts are raised honestly, never swallowed as "no migration needed" and never misreported as database corruption that guides the user to delete the store.
4. **Report when legacy data itself is incompatible; never clean silently.** Constraint conflicts during migration surface as `CacheDatabaseInvalid` with backup-and-rebuild guidance; the user decides, the code never deletes user data on their behalf.
5. **Breaking migrations must offer a way out.** Pick one, in writing, in the upgrade note: provide a downgrade or migration path (old versions can still read the data, or an export step exists), or give explicit re-initialization guidance (which files to back up, which commands rebuild automatically after deletion, and what must be re-run). Recovery guidance never depends on user guesswork.
6. **Upgrades do not wipe login state or configuration.** If key derivation, storage format or file layout change, keep the old-generation files and provide a migration or coexistence plan; "delete and log in again" is a last resort and must state its cost explicitly.

A PR touching the SQLite schema ships regression tests for both paths: "upgrade an old store" and "initialize a fresh store". A PR touching the login state or config format ships a readability test for old files.

## Hooks into the release checklist

- Section 1 (Confirm scope) of the [release checklist](release-checklist.md) verifies before merge: if the PR contains breaking changes, `docs/releases/<version>.md` and the migration mapping are in place and linked.
- This contract is upstream of the release gate: upgrade notes land with the change PR, while release day only aggregates and finalizes — migration tables are not written on release day.
- The doc guards (`tests/test_agent_docs.py`, `tests/test_open_source_docs.py`) validate document structure and links; new maintainer documents are registered in the maintainer index of `docs/README.md` and `docs/README.en.md`.
