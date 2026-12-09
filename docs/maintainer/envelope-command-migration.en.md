# Envelope command migration design (3.x → major)

> Status: design candidate, not implemented. This document describes the `command` vocabulary a future major may adopt; 3.x continues to match the existing values as complete strings.
>
> Related: [Command reference](../commands.en.md) · [Envelope and error contract ADR](../adr/0004-envelope-and-error-contract.md) · 中文: [envelope-command-migration.md](envelope-command-migration.md)

## Status and scope

- This is a **design candidate** for a breaking JSON contract change, not part of a 3.x release. `schema_version` remains `1.0`, and the runtime still accepts and emits the historical values.
- The operation identifiers in this document (such as `config.get` and `hr.jobs.list`) are migration targets. They are not supported CLI subcommands, `boss schema` commands or MCP tool names, and no entry point accepts them before the migration ships.
- The seven-key envelope stays unchanged: no eighth key, no `command` that carries both the old and new value, and no inference of read/write behavior or replay safety from the name.
- The migration should land in one major release so success and error paths do not point at different vocabularies for long.

## Current state and constraints

The `command` field currently uses three historical styles:

- top-level names: `config`, `resume`, `wizard`, `preset`, `shortlist`;
- dotted hierarchies: `crawl.status`, `agent.review.approve`, `ai.local.status`;
- flat hyphenated names: `favorites-list`, `recruiter-jobs-list`, `ai-analyze-jd`.

This creates three problems:

1. **Sub-operations are lost**: `config get` / `config list` / `config set` all report `config`; `resume show` / `resume list` both report `resume`; `wizard run` / `resume` / `status` / `stop` all report `wizard`. A caller cannot branch on `command` alone.
2. **Entry points disagree**: CLI success, authentication failure, usage errors, MCP argument errors and MCP subprocess failures may use different names for the same call. For example, `hr whoami` reports `recruiter-whoami` on success, `hr` for a CLI usage error, and `hr.whoami` when the MCP subprocess fails.
3. **The values do not match the capability source**: `favorites-list` and `recruiter-jobs-list` are not top-level commands in `boss schema`, while MCP tool names (`boss_favorites_list`) look close to the third style and are easily mistaken for stable routing keys.

Several constraints must be preserved:

- **One old value can cover several operations.** `config` covers four operations, `resume` covers several local resume operations, and `wizard` covers four actions. An old envelope cannot uniquely recover the caller's intent, so the migration mapping must list these one-to-many relationships explicitly and must not reverse-guess them.
- **MCP tools and operations are many-to-many.** `boss_hr_resume` and `boss_hr_exchange` both reach the CLI's `hr resume`; `boss_config`, `boss_hr_jobs` and `boss_wizard` use `action` or options to distinguish several operations. An MCP tool name is not an operation identifier.
- **Static counts are not runtime coverage.** The AST guard only collects string literals it can read directly from emit calls and the authentication decorator. Dynamic construction, third-party wrappers and future exit paths can bypass it. This document does not copy item counts and does not treat the historical list as current state; a complete inventory needs a fixture matrix across every exit path before migration.
- **Names do not carry semantics.** `command` answers only "which operation is this", not whether it reads or writes, whether it can be replayed, or whether the outcome is unknown. Those remain in `error.code`, `error.recoverable`, `error.recovery_action` and `error.details.replay_safe` / `outcome_unknown`.

## Target operation identifiers

Recommended scheme: **dotted layers, existing hyphens kept inside a layer, and the root follows the CLI top-level command**. Do not use `recruiter.*` as the root: the stable CLI entry point is `boss hr ...`, and the envelope vocabulary should follow the command tree users actually invoke.

| CLI call | Target operation identifier |
|----------|-----------------------------|
| `boss config get <key>` | `config.get` |
| `boss favorites list` | `favorites.list` |
| `boss hr jobs list` | `hr.jobs.list` |
| `boss hr resume <geek_id> ...` | `hr.resume.show` |
| `boss hr resume --exchange ...` | `hr.resume.exchange` |
| `boss wizard --input-json ...` | `wizard.run` |
| `boss wizard --resume <run_id>` | `wizard.resume` |
| `boss wizard --status <run_id>` | `wizard.status` |
| `boss wizard --stop <run_id>` | `wizard.stop` |

Rules:

1. **Use the full name when the operation is uniquely determined.** Even when a parameter is missing, use the full operation identifier if the CLI path is already determined. For example, `boss config get` without a KEY still reports `config.get`.
2. **Use the deepest certain namespace when the operation is not uniquely determined.** For example, `boss hr jobs --bogus` can only determine `hr.jobs`; `boss hr --bogus` can only determine `hr`; MCP `boss_config` without `action` can only determine `config`. A namespace is not an operation; it only expresses that the operation could not be determined.
3. **Put diagnostic tool names in `error.details`, not in `command`.** An MCP argument error should keep `boss_config` and similar tool names in `error.details.tool`, and optionally keep the caller's action in `error.details.action`; `command` still uses the operation identifier or the deepest namespace.
4. **Commands with only one layer stay single-segment.** Top-level commands with no sub-operation ambiguity, such as `search`, `schema` and `cities`, keep the full top-level command name instead of gaining a dot.
5. **Keep two diagnostic roots**: `boss` for entry errors before a command is resolved (global options), and `mcp` for MCP errors that never resolve to a CLI operation (for example, an unknown tool). Neither is a CLI command, and neither should appear in a success envelope.
6. **Do not infer read/write or replay from the name.** `hr.resume.show` and `hr.resume.exchange` share a parent namespace but differ in behavior; the same applies to `favorites.list` and `favorites.sync`. Replay decisions continue to read only the error detail fields.

## Mapping table structure

Before migration, the mapping needs a reviewable table with at least four columns:

| Column | Meaning |
|--------|---------|
| Operation identifier | Full operation name or namespace in the target vocabulary |
| CLI path / discriminator | Top-level command, subcommand, option switch or positional argument that uniquely determines the operation |
| Old `command` values | One or more values the current code may emit; list every item of a one-to-many mapping |
| MCP tool / action / default | Tool name, action values and defaults; write `—` when there is no MCP exposure |

The inventory should be generated from existing read-only sources and reviewed by hand rather than written as a full table from memory:

- AST-scan `emit_success` / `emit_error` / `handle_output` / `handle_error_output` / `handle_not_supported` / `handle_platform_error_output` and `@handle_auth_errors(...)` to collect current exit values;
- use the `boss schema` command tree and `docs/commands.en.md` command paths for CLI paths;
- use `schema/tool_catalog.py` and `mcp_args._build_args` for MCP tools, actions, defaults and CLI argv;
- then verify each exit path's actual `command` under success, authentication failure, usage error, MCP argument error and MCP subprocess failure with a fixture matrix.

This round adds no production schema field or runtime registry. The inventory stays in design tables, read-only scripts or test material until the vocabulary is approved and a shared resolver is justified.

Record inventory evidence at three separate levels; none substitutes for another:

- **Static comparison**: traverse the registered Click tree and compare emit calls, shared helpers, the tool catalog and argument mappings. Keep the source and branch for dynamic `command` arguments; an old wire string cannot identify a unique operation.
- **Argument parsing only**: cover MCP action variants with synthetic arguments, `_build_args` and Click parsing. This does not execute callbacks and therefore does not verify success, authentication or business-error exits.
- **Runtime fixtures**: use isolated data directories, CliRunner and mocks to record the call, `command`, error code and exit code. `tests/test_envelope_command_migration_809.py` locks representative current differences. Unexercised exits remain unverified; passing tests do not mean the vocabulary is unified.

### Representative entries

The table below covers only representative capabilities that have been checked item by item. It is not a complete mapping and does not imply that unlisted capabilities are already designed.

| Operation identifier | CLI path / discriminator | Old `command` values (one-to-many allowed) | MCP tool / action / default |
|----------------------|--------------------------|--------------------------------------------|-----------------------------|
| `config.get` | `boss config get <key>` | `config` (also covers `list` / `set` / `reset`) | `boss_config` / `action=get` / no default (`action` required) |
| `favorites.list` | `boss favorites list [--page]` | `favorites-list` | `boss_favorites_list` / no action / `page=1` |
| `hr.jobs.list` | `boss hr jobs list [--page]` | `recruiter-jobs-list`; may be `hr.jobs` on an MCP subprocess failure | `boss_hr_jobs` / `action=list` / default `list` |
| `hr.resume.show` | `boss hr resume <geek_id> --job-id ... --security-id ...` | `recruiter-resume` (shared with exchange) | `boss_hr_resume` / no action |
| `hr.resume.exchange` | `boss hr resume --exchange --friend-id ... [--type phone\|wechat]` | `recruiter-resume` (shared with show) | `boss_hr_exchange` / no action / `type=phone` |
| `wizard.run` | `boss wizard --input-json <json>` | `wizard` (shared by all four actions) | `boss_wizard` / `action=run` / default `run` |
| `wizard.resume` | `boss wizard --resume <run_id>` | `wizard` (shared by all four actions) | `boss_wizard` / `action=resume` / `run_id` required |
| `wizard.status` | `boss wizard --status <run_id>` | `wizard` (shared by all four actions) | `boss_wizard` / `action=status` / `run_id` required |
| `wizard.stop` | `boss wizard --stop <run_id>` | `wizard` (shared by all four actions) | `boss_wizard` / `action=stop` / `run_id` required |
| `ai.local.status` | `boss ai local status` | `ai.local.status`; may be `ai.local` on an MCP subprocess failure | — (no MCP tool exposed) |
| `hr.whoami` | `boss hr whoami` | `recruiter-whoami` (success / authentication failure); `hr` (CLI usage error); `hr.whoami` (MCP subprocess failure) | `boss_hr_whoami` / no action |

Notes:

- The old `config` and `resume` values identify only a command group, not the specific operation; the migration must split them by action / subcommand.
- `recruiter-resume` covers both viewing and `--exchange`; viewing may also consume quota, and the platform endpoint has an unknown effect. The candidate suffix `show` implies neither read-only behavior nor safe replay; the old value cannot establish either property.
- `wizard` covers run / resume / status / stop; the old value cannot tell whether the caller created, resumed, queried or stopped a run.
- The MCP subprocess failure path currently takes only the first two argv segments (for example, `hr jobs list` → `hr.jobs` and `ai local status` → `ai.local`). That is an exit-path difference to fix, not a target operation identifier.

### Additional operation families and defaults

These additions come from static comparison and do not prove that every exit has been exercised. Angle brackets stand for existing subcommands or actions, not new callable syntax; the full migration still needs review per operation.

| Family / candidate | CLI path / discriminator | Old `command` and mapping boundary | MCP tool / action / default |
|--------------------|--------------------------|------------------------------------|-----------------------------|
| `config.list` / `set` / `reset` | `config list\|set\|reset`; bare `config` implicitly invokes list | All use `config`, which cannot distinguish get from the other operations | `boss_config` requires action with no default; the CLI's implicit list does not apply to MCP |
| `resume.<subcommand>` | `resume init\|list\|show\|edit\|delete\|export\|import\|clone\|diff\|link\|applications` | All use `resume` | Corresponding `boss_resume_*`; preserve catalog defaults, such as init's template=default |
| `shortlist.<subcommand>` / `watch.<subcommand>` / `preset.<subcommand>` | Follow each registered subcommand path | Old values are only `shortlist` / `watch` / `preset`, respectively | Corresponding `boss_shortlist_*` / `boss_watch_*` / `boss_preset_*`; tool names are not wire identifiers |
| `favorites.sync` | `favorites sync` | `favorites-sync`, distinct from list | `boss_favorites_sync`, no action; reads remotely and writes the local job pool |
| `ai.<subcommand>` | For example, `ai analyze-jd` / `ai cover-letter` | Success uses `ai-*`; shared text / argument validation errors may use only `ai` | Corresponding exposed `boss_ai_*`; config / polish have no MCP tool |
| `ai.local.<subcommand>` | `ai local status\|configure\|pull\|import\|smoke` | Dotted values already exist, but entry errors may use only `ai` | No MCP tools exposed; exercising a private fallback helper does not establish tool exposure |
| `agent.review.<subcommand>` / `agent.pending.list` | `agent review list\|approve\|reject`; `agent pending list` | `agent.review.*` / `agent.pending.list`; fallback may stop at two segments | `boss_agent_review` / `boss_agent_pending` omit list in their names; approve / reject have separate tools |
| `crawl.<subcommand>` | Follow registered subcommands; run creates in the foreground, start in the background | run uses `crawl`; resume branches may use `crawl` / `crawl.resume`; run / start are not aliases | Only `boss_crawl_status` / `boss_crawl_results` / `boss_crawl_shortlist` are exposed; do not invent tools for other paths |
| `hr.jobs.online` / `offline` / `detail` | `hr jobs online\|offline\|detail` | `recruiter-jobs-*`, separate operations from list | `boss_hr_jobs.action` selects online / offline, with job_id conditionally required; detail uses `boss_hr_jobs_detail` |
| `wizard.<action>` | Determined by parsed selectors or a valid interactive choice | `wizard` folds four actions together; run_id alone does not imply resume | `boss_wizard` defaults to run; timeout is allowed only for run / resume (host default 120 seconds), not status / stop |
| Single-layer capabilities | For example, `search` / `stats` / `chat-summary` / `batch-greet` | Keep the full top-level name; do not split internal hyphens into layers | Preserve each tool's parameter defaults and read/write annotations during wire naming changes |

Any future favorites capability needs its own operation and exit mapping based on the approved CLI path, role and tool arguments, rather than guessed protocols or replay properties from `favorites-*`. Current `favorites list/sync` handles job favorites. This candidate adds no favorites command and does not authorize arbitrary additions to the 3.x legacy allowlist.

### Implicit entries and unresolved operations

| Call / scenario | Current exit | Candidate resolution |
|-----------------|--------------|----------------------|
| Bare `config` | Success envelope `config` | Implicit list is determined: `config.list` |
| Bare `boss --json`, without workflow input | `wizard` / `WIZARD_INPUT_REQUIRED` | The wizard is entered but no action is determined: use namespace `wizard`, without guessing `wizard.run` |
| wizard with both `--status` and `--stop` | `wizard` / `INVALID_PARAM` | Conflicting selectors determine only namespace `wizard` |
| `hr jobs list --page` without a value | `hr` / `INVALID_PARAM` | Use `hr.jobs.list` when argv determines the leaf; errors do not always carry the complete Click context |
| `hr jobs --bogus` | `hr` / `INVALID_PARAM` | Only `hr.jobs` is certain; do not invent an implicit list |
| MCP `boss_config` missing action / unknown tool | Current argument errors use the tool name as command | Use the determined namespace for a missing action, `mcp` for an unknown tool, and keep tool diagnostics in `error.details` |

An implicit TTY entry needs the actual interactive choice before its operation is determined. The default show branch of `hr resume` also requires a parsed `--exchange=false`; incomplete parsing cannot infer the branch from `recruiter-resume`. Serialization fallback currently preserves an existing string command and uses `unknown` otherwise. Such indirect emission paths also need diagnostic mapping and must not be treated as successful operations.

### Internal decision keys and wire identifiers

A future shared resolver should generate wire identifiers only at an explicit output boundary. Do not mechanically replace internal `recruiter-*`, compatibility compliance keys or read/write decisions with `hr.*`: the current recovery-role check recognizes `recruiter-reply` as recruiter-side but treats a directly substituted `hr.reply` as non-recruiter-side, even when the context role is recruiter. This demonstrates a future substitution risk of wrong-side recovery commands, not shipped `hr.reply` behavior.

Generate recovery and safety decisions from internal operation evidence before converting the wire value, or explicitly separate the internal policy key from the output operation. Do not restore historical operating_mode restrictions as part of migration. `_READ_ONLY_COMMANDS`, MCP action / write-mode decisions and `outcome_unknown` / `replay_safe` must keep using existing evidence rather than inferred suffixes. Reuse existing role and replay coverage such as `tests/test_action_unconfirmed_role_contract_2921.py` and `tests/test_resume_view_replay_contract_3443.py`; do not add tests that merely restate internal function implementations.

## Rules for every emission path

- **CLI success**: `command` uses the full operation identifier. Single-layer commands keep the top-level command name.
- **CLI authentication failure**: `@handle_auth_errors(...)` must use the same operation identifier as the success envelope for the same command. Some commands already agree (for example, `hr whoami` → `recruiter-whoami`); verify each one during migration.
- **CLI usage error**: derive the deepest certain operation from the resolved Click path. Use the full name when the subcommand is known (`config.get`, `resume.show`), a namespace when only the command group is known (`config`, `hr.jobs`), and keep `boss` for global option errors. Do not collapse every subcommand error to the outermost command.
- **MCP argument error**: resolve the operation from the tool, action and arguments first; use the full name when uniquely determined, and the deepest namespace when the action is missing or invalid. Put the tool name, action and argument names in `error.details`, not in `command`. Use the `mcp` diagnostic root for an unknown tool and keep the original tool name in `error.details.tool`.
- **MCP subprocess failure**: resolve the operation from the complete CLI argv instead of the first two segments; fall back to the deepest certain namespace when it cannot be resolved. When the MCP layer resolved a tool but the CLI argv is undecidable, argv remains the authority for the operation.
- **`schema_version` and consumer migration**: when the migration ships, raise `schema_version` to the new major value (suggested `2.0`) and list every change in GitHub Releases, the command reference and this mapping table. Do not run old and new values in parallel in `command`: consumers branch on `schema_version` and migrate once using the mapping table. For one-to-many old values (`config`, `resume`, `wizard`, `recruiter-resume`), the old envelope cannot recover the operation; consumers must upgrade request-side records or accept the new values.
- **Error details and replay**: a `command` naming change must not affect `error.recoverable`, `error.recovery_action`, `error.details.replay_safe` or `error.details.outcome_unknown`. Deterministic argument errors, usage errors and MCP argument validation failures must not invent an "unknown outcome"; write-operation uncertainty continues to use the existing error codes and detail fields.

## Migration plan

1. Freeze the vocabulary and mapping table in this document, complete the read-only inventory and fixture matrix, and confirm every one-to-many and many-to-many entry.
2. Move path resolution and operation-identifier generation into one shared service used by CLI success, authentication, usage errors and MCP argument / subprocess failures, so commands do not drift from a second implementation in wizard / MCP.
3. Switch emit paths family by family; whenever an old value is replaced, remove its entry from the legacy list in `tests/test_cli_invariants.py` and add a success / error exit contract test for that family.
4. Switch the MCP argument-error and subprocess-failure paths: `command` uses the operation identifier while `error.details` keeps the tool name / action; remove the temporary rule that joins the first two argv segments.
5. Raise `schema_version`, update the command reference, agent docs and GitHub Releases migration notes, and stop accepting new vocabulary on the 3.x branch.
6. Before release, compare `command` across success, authentication failure, usage error, MCP argument error and MCP subprocess failure with the fixture matrix, and confirm the seven-key envelope, exit codes and replay fields are unchanged.

## Verification and guards

- Every emit / resolution path returns a registered operation identifier or namespace; a fourth style fails the local gate.
- The same call resolves to the same operation across success, authentication failure, usage error, MCP argument error and MCP subprocess failure; when it cannot be determined, all paths fall back to the same deepest namespace.
- One-to-many old values and many-to-many MCP entries are explicit in the mapping table; tests must not reverse an old value into a unique operation.
- Error paths must not change the meaning of `replay_safe` / `outcome_unknown`; deterministic failures carry no "unknown outcome" marker.
- Beyond the static AST guard, keep at least one offline fixture contract test covering the exit differences confirmed in this round; complete runtime coverage still needs a separate matrix.

### Desktop host release checks (boss-cli)

Backend fixtures passing does not establish desktop host compatibility. Before releasing the next major, feed offline process fixtures (fixed exit status, stdout, and stderr; no login or platform access) through the actual boss-cli CLI adapter and result handling entry points. Record the version or commit and results for both repositories in the release verification record.

| Case | Pass condition |
| --- | --- |
| Two different operations under the same command group both return the 3.x `config` identifier (`schema_version=1.0`) | Each result stays associated with its original invocation; the shared legacy identifier must not drive dispatch. |
| Next-major success, MCP argument rejection, and nested subprocess failure | Select the parser by envelope version first. Use the same identifier for the same operation when it can be determined. An unsupported version must not lead to a follow-on write. |
| A write returns an unknown outcome (or exits nonzero with invalid stdout) | Preserve reconciliation guidance when available. The host neither replays automatically nor presents the result as a confirmed failure or an unsent request. |

## Non-goals

- This round does not change the runtime behavior of `command`, `schema_version`, the CLI or MCP, and adds no schema field or production registry.
- Do not rename the whole repository at once, expose candidate operation identifiers as callable commands, or ship the major switch.
- Do not infer read/write, permission or replay semantics from the `command` name.
- Do not treat the historical list or static counts as complete runtime coverage, and do not copy item counts that change with the code into public documentation.
