# Roadmap

This document tracks the medium-term and long-term direction of `boss-agent-cli`. Issues and PRs are welcome for any of the areas below.

## Released

v3.9.67 (2026-11-29): interrupt recovery for `hr download-resume` and the local `agent stop` / `agent review` writes now points at local output files and local state instead of a nonexistent platform write (Issue #3386).

v3.9.66 (2026-11-29): AI config validates the effective provider/base_url before writing, schemeless base_url errors no longer echo credentials, HTTP 402 is reported as a non-recoverable billing failure, and model names are stripped of surrounding whitespace. MCP tools with local output arguments no longer claim replay safety, local-only writes point recovery at local lists, and explicit null matches an omitted key (Issue #3376 / #3377 / #3378 / #3379 / #3381 / #3382 / #3383).

v3.9.65 (2026-11-29): undecodable cache rows no longer escalate to delete-the-database guidance, reservation queues on the shared budget are preserved, wizard shortlist reports corrupt rows and active searches honor shared pacing, and login errors check local IO before risk text (Issue #3367 / #3368 / #3370 / #3371 / #3373).

v3.9.64 (2026-11-29): post-dispatch automation state-write failures are reported as local bookkeeping failures, and search/recommend securityId/lid no longer turn type drift into pseudo identities (Issue #3361 / #3363).

v3.9.63 (2026-11-29): job-card string labels and blank lid fallback are normalized, private directory creation folds lexical paths safely, and locked macOS output targets are rejected before platform requests (Issue #3355 / #3356 / #3357).

v3.9.62 (2026-11-29): approved interview-lead queue rows are no longer consumed without recording a CSV lead; they stay pending with scan-path guidance (Issue #3352).

v3.9.61 (2026-11-29): error panel sanitizes platform error text before literal rendering so lone surrogates cannot abort the TTY error path (Issue #3349).

v3.9.60 (2026-11-29): wizard fallback menu sanitizes lone surrogates so platform text cannot abort strict-UTF-8 terminals (Issue #3346).

v3.9.59 (2026-11-29): wizard AI-assist and crawl summaries strip control characters before literal rendering; base token-refresh check accepts string business codes (Issues #1426, #3340, #3342).

v3.9.58 (2026-11-29): single greet reports a retryable network error for provably-unsent responses; favorites sync and shortlist annotate normalize legacy BLOB keys; narrow-terminal list fallback strips external control characters (Issues #3331, #3333, #3335, #3337).

v3.9.57 (2026-11-29): MCP conditionally-required arguments are rejected before spawning the CLI; legacy BLOB shortlist keys are normalized to TEXT, corrupt-row hints are directly actionable, and favorite status rejects float and boolean drift (Issues #3326, #3328).

v3.9.56 (2026-11-29): Browser-card detail and show lookups use the card's stable job id for greeted state, so rotating security ids no longer report a greeted job as ungreeted (Issue #3323).

v3.9.55 (2026-11-29): Platform error details can no longer override an unconfirmed-write verdict, and write failures with unknown outcomes always carry non-retryable verification guidance (Issues #3319, #3320).

v3.9.54 (2026-11-29): Preserve the pre-write marker across wizard auto-retries so `--resume` cannot resend an unconfirmed write after timeout or stop; explicit platform rejections remain replayable (Issue #3315).

v3.9.53 (2026-11-29): Validate stored AI endpoints before config writes, treat non-text AI responses as deterministic failures, and refuse corrupt local model registries; stop doctor live probes on invalid proxy settings, migrate the legacy config key, and accept directory symlinks (Issues #3307–#3312).

v3.9.52 (2026-11-29): Treat crawler `stopped` outcomes as terminal so the runner cannot clear a user's stop, and render verification guidance in the wizard TTY even when an `ACTION_UNCONFIRMED` step lacks `replay_safe` (Issues #3303, #3304).

v3.9.51 (2026-11-29): Clear the local risk lock before privacy preflight and preserve partial-clean progress, delete shortlist rows with BLOB identifiers, point `preset list` at removal when only corrupt rows remain, and warn about login-state removal in privacy dry runs (Issues #3297, #3298, #3299, #3300).

v3.9.50 (2026-11-29): Normalize chat-summary contact and message uids with one helper, stop ghost added/removed rows when legacy snapshots mix with uid records, keep undelivered-but-possible recruiter resume exchanges out of the retry path, and release `hr greet` claims on explicit platform rejection (Issues #3287, #3288, #3289, #3290).

v3.9.49 (2026-11-29): Post-release narrow audits are closed out: batch greeting no longer retries or releases a claim on `INTERNAL_ERROR`; AI results reject boolean scores, config recovery keeps `--data-dir`, and `--clear-base-url` is no longer blocked by a bad stored value; wizard crawl timeouts keep their checkpoint and in-flight writes stopped for operator verification render guidance in the TTY; `hr location` keeps its claim when the platform gives no explicit failure code; shortlist hints stay consistent when the pool contains corrupt rows; `clean --dry-run` runs the read-only preflight and dangling login-state symlinks are removed (Issues #3272, #3273, #3274, #3275, #3276, #3277, #3279, #3280, #3281, #3283, #3284).

v3.9.48 (2026-11-29): `hr last-messages` now prefers `from` / `to` uids belonging to the requested conversation, and mapped messages use the key-derived friend ID as authoritative instead of a null inner `friendId` or an unverified top-level `uid` (#3255); `hr chatmsg` gives operator guidance when the platform reports more messages but the page has no usable `mid`, instead of silently treating history as complete (#3256); browser preflight honors patchright `revisionOverrides` and `chromium_<host>_special-<rev>` directories while keeping a missing `INSTALLATION_COMPLETE` marker a deterministic failure (#3257); `doctor` gates CDP on the `--browser-source` policy so `httpx-only` no longer reports CDP availability or login guidance (#3258); spoken minute parsing now requires a complete digit boundary so `3点100` is no longer truncated to `3:10` in interview leads (#3261); crawler label and welfare lists normalize each element with `safe_text` so a huge integer no longer leaves the run permanently `stopped` (#3262); URL userinfo passwords containing `@` or `/` are fully redacted so no credential tail reaches envelopes or terminals (#3265); `detail` normalizes explicit and cached job IDs so whitespace no longer misreports greeted state (#3266); `recommend` now puts the next-page command in both the envelope and TTY so humans and agents see the same hint (#3267).

v3.9.47 (2026-11-29): chat-snapshot completeness now matches cross-day diff identity so empty-uid observations no longer produce false "added" rows (#3230); `boss recommend` accepts top-level list payloads and duplicate friend-list pages mark truncation when `hasMore` is unknown (#3232, #3233); recruiter chat summaries skip empty values in last-message/status fallbacks, merge last messages per field, and the wizard chat-history container matches `hr chatmsg` (#3234–#3237); browser pre-dispatch local errors retain `request_sent=False` so writes known to be unsent no longer stay pending forever (#3240); explicit `search --page` now wins over a URL page and preset-invalid recovery guidance follows per-field provenance (#3242, #3243); browsing history rejects pseudo IDs for `securityId` / `lid` like `encryptJobId`, and `preset list` marks semantically corrupt presets (#3245, #3246); chat utilities decide integer limits by actually calling `str()`, and `NaN` / `Infinity` are no longer used as message-type labels (#3247, #3248); output normalization likewise keeps serializable 4300-digit integers (#3252).

v3.9.46 (2026-11-29): unjudgeable platform responses (boolean-code `INTERNAL_ERROR`) are treated as unknown outcomes, keeping claims pending and marking wizard write steps `replay_safe: false`; `httpx-only` no longer reads stored credentials and returns `BROWSER_DISABLED` as promised; `boss agent run` forwards the global `--browser-source` (Issues #3225, #3226, #3227).

v3.9.45 (2026-11-29): chat identity and raw identifiers are normalized (uid=0 treated as missing, message_id fallback skips unusable values, oversized type codes no longer raise), resume payload selection falls back on usable `geekDetailInfo` content and blank strings no longer shadow, and crawl shortlist dedupe shares the `usable_job_id` strip rule (Issues #3220, #3221, #3222).

v3.9.44 (2026-11-29): communication-list aggregation shares the `usable_job_id` identity rule, so numeric `encryptJobId` values no longer cause distinct jobs of one contact to be silently merged; `default_headers` keys are validated at import time instead of crashing on the first request (Issues #3216, #3217).

v3.9.43 (2026-11-29): `-o` rejects trailing directory syntax and overlong paths as parameter errors before any side effect; contact lookup reports "not found" only on an explicit `hasMore=false`; job detail and recommendation `job_id` / `job_url` no longer carry drifted pseudo-identities, numeric `encryptJobId` values participate in dedupe, and private-file directories created under a loose umask are tightened to 0700 (Issues #3208, #3210, #3211, #3213).

v3.9.42 (2026-11-29): wizard result menus and the job detail panel keep usable fallbacks when earlier fields drift to containers / booleans / blanks; watch runs show hit / seen counts and new jobs, which can be opened for detail or apply from the result menu (Issue #3205).

v3.9.41 (2026-11-29): chat export diff ordering is stable across processes and drifted `prev_date` no longer renders `None`; job-id normalization rejects type-drifted values (bool / 0 / float / blank) and `job_card` list booleans use JSON literals (Issues #3200, #3202).

v3.9.40 (2026-11-29): `crawl shortlist` imports reject type-drifted identifiers; `crawl status` / `resume` fail closed on non-object `hook_results` entries; the risk-lock fallback write and stale cleanup stay inside the data directory; the crawl request budget applies the list-pacing wait floor; automation decisions use only candidate-side text as evidence; interview-time extraction understands candidate negation and cancellation; recruiter last-message merging picks the newest by timestamp (Issues #3185, #3186, #3189, #3190, #3193, #3194, #3197).

v3.9.39 (2026-11-29): automation read failures are classified by platform code (login / rate limit / parameter each get the matching recovery guidance); state and audit-log writes tolerate lone surrogate characters; local-AI replies must be sendable visible text; the `--limit` budget only counts conversations actually dispatched, and dry-run reports reflect the breaker state a real run would hit (Issues #3176, #3177, #3178, #3182).

v3.9.38 (2026-11-28): the automation queue now fails closed when a record's `platform` key is missing or blank, and `CREATE_INTERVIEW_LEAD` shares the `allowed_actions` / `auto_execute_threshold` gates with other actions (Issues #3171, #3173).

v3.9.37 (2026-11-28): successor/recovery hints in the `crawl` and `ai` command families now protect dash-leading positional arguments and put options first, so run_ids and resume names starting with `-` can be replayed verbatim (Issues #3165, #3168).

v3.9.36 (2026-11-28): temp-file cleanup in atomic writers and salt creation is now best-effort, so a cleanup failure no longer masks the primary commit error or reports a successful write as failed (Issue #3163).

v3.9.35 (2026-11-28): automation `write_state()` now follows the same precedence as the read path: an open breaker in `state.json` survives a closed `stop.json` marker, so dry-run checkpoints cannot clear the stop latch; only an explicit resume can (Issue #3160).

v3.9.34 (2026-11-28): wizard recovery hints now protect leading-dash resume names and run ids with `--` and keep the active `--data-dir`; resume export `LOCAL_IO_ERROR.details` retains errno, strerror and the underlying cause (Issue #3155 #3156).

v3.9.33 (2026-11-28): `chatmsg` next-page hints for the lookup path place the uid after the options and protect leading dashes with `--`, so agents can replay them verbatim while keeping `--raw` (Issue #3151).

v3.9.32 (2026-11-28): output-path preflight errors for NUL-containing paths retain `EINVAL`, the underlying cause, and the filename instead of `[Errno None] None` (Issue #3149).

v3.9.31 (2026-11-28): stoken refresh with an explicit `--cdp-url` now honors the `browser-source` policy; sources that forbid new contexts fail closed instead of persisting a stoken from an anonymous session (Issue #3145).

v3.9.30 (2026-11-28): an explicit `browser-source=httpx-only` no longer gets its empty channel allowlist overridden by a simultaneous `--cdp-url`; read-only requests stay on httpx while page-only capabilities remain refused by policy (Issue #3143).

v3.9.29 (2026-11-28): a closed `stop.json` no longer overrides an open circuit breaker in `state.json`; `SafetyGuard` and the unified stop check now agree, preventing recruiting writes while tripped (Issue #3140).

v3.9.28 (2026-11-28): MCP `boss_config` `set` / `reset` write interruptions now point to `boss_config list` for local verification instead of asking the agent to inspect nonexistent checkpoints or platform writes (Issue #3137).

v3.9.27 (2026-11-28): the local AI reply channel now falls back to templates for provider / model type drift and whitespace-only API keys, instead of sending stringified bad values or non-credentials to the provider (Issue #3134).

v3.9.26 (2026-11-28): local configuration errors while reading `ai_base_url` in wizard `ai_assist` no longer escape as retryable network errors; type drift in `ai_model` / `ai_provider` is no longer stringified into plausible values sent to the provider; both the wizard and `ai local smoke` treat a whitespace-only API key as not configured. All now report non-retryable errors with recovery commands (Issue #3126 #3128 #3130 #3132).

v3.9.25 (2026-11-28): a non-string `ai_base_url` is no longer treated as unset and silently replaced by the provider default endpoint; reading it now raises a local configuration error with a recovery hint (Issue #3123).

v3.9.24 (2026-11-28): `search` and wizard `candidate_search` now trust the platform / last-scanned page so the envelope, next-page command, index snapshot and step data share one source, including cache hits; wizard `candidate_export` reports `count_reached` when the requested count is filled, matching the CLI (Issue #3118 #3119).

v3.9.23 (2026-11-28): `chat` pagination now trusts the platform's valid page number, so the envelope page and next-page hint no longer fall back to the requested page; `hasMore` stays boolean-only and `total` still matches the rendered row count (Issue #3115).

v3.9.22 (2026-11-28): recruiter greeting and work-location local-state boundaries now report the actual outcome; claim release / recording failures no longer masquerade as outcome-unknown or silently leave TTL-free pending rows, with targeted cleanup entries for the affected candidate or conversation (Issue #3110 #3111).

v3.9.21 (2026-11-28): export and batch-greet now reuse the same local prefilter as search and the wizard, so jobs failing city / salary / experience / education filters are neither exported nor greeted; recommend pagination, alternate list containers and the index snapshot follow the shared wizard implementation; wizard export rejects an explicitly empty output; falsy AI config type drift now reports a precise error and local configuration writes no longer leave a half-updated state; provably unsent writes release their claim instead of being reported as outcome-unknown; history pagination and favorites-sync read-stage errors follow the shared contract (Issue #3097 #3098 #3099 #3101 #3103 #3105 #3107).

v3.9.20 (2026-11-28): MCP host instructions now list the full seven-key runtime envelope, including `schema_version` and `command`, guarded by a contract test (Issue #3094).

v3.9.19 (2026-11-28): NO_PROXY domains map to Chromium bypass entries covering both root and subdomains, keeping API and browser egress consistent (Issue #3091).

v3.9.18 (2026-11-28): wizard crawl panel shows only real artifacts with usable run IDs (Issue #3081), proxy environment parsing follows urllib two-pass semantics for one egress (Issue #3084), and wizard inputs reject oversized integers at the boundary (Issue #3085).

v3.9.17 (2026-11-28): chat / mark field-drift normalization (Issues #3075, #3079), automation latches judged by the authoritative `stop.json` (Issue #3077), and risk-lock cleanup that no longer unlinks the freshly written lock through a symlink alias (Issue #3080).

v3.9.16 (2026-11-28): wizard stop display contract — when `error.code` has drifted in type, an already-persisted `wizard --stop` returns success with the minimal stopped record, while `--status` still rejects the record as corrupt (Issue #3072).

v3.9.15 (2026-11-28): local recovery contract consistency — recovery commands follow the candidate or recruiter command family, while shared wizard and automation entries retain their runtime role; an event-log failure preserves the successful stop-latch persistence status and reports the log error separately; cached search pagination totals are recomputed from the returned page (Issues #3065, #3067, #3069).

v3.9.14 (2026-11-27): recovery-hint role consistency — wizard / MCP recruiter write actions now include `--role recruiter` in `agent run --resume` when the stop latch is open, and the TTY failure panel uses the action's full recovery text instead of dropping the role under the default candidate profile (Issues #3061, #3063).

v3.9.13 (2026-11-27): wizard and recruiter display consistency — crawl panels no longer report running or risk-stopped tasks as completed, export truncation evidence and recovery guidance stay visible, `hr chatmsg` direction shows sender names, and `hr location` / `hr request-resume` breaker recovery commands carry `--role recruiter` (Issues #3053, #3054, #3057, #3058).

v3.9.12 (2026-11-27): terminal display reliability — seconds / implausibly small timestamps no longer render as 1970, numeric `activeTime` no longer prints raw milliseconds, narrow-terminal tables fall back to a vertical layout instead of dropping fields, and chat row indexes / type labels no longer show truncated numbers or Python reprs (Issues #3044, #3045, #3046, #3049, #3050).

v3.9.11 (2026-11-27): export completeness — the `export --welfare` / `--active` search pipeline no longer treats a missing `jobList` as a platform-confirmed empty page, later pages are not silently dropped, and budget exhaustion is reported as truncated (Issue #3042).

v3.9.10 (2026-11-27): pagination evidence parity — recruiter lists and chat history derive `pagination.total` from the same row extraction as the terminal renderer, so non-object elements, top-level lists, and alternate containers no longer disagree with what users see (Issue #3037, #3038).

v3.9.9 (2026-11-27): pagination evidence completed — `favorites list` clamps oversized pages to the trusted limit instead of reporting a local integer overflow as a retryable network error (Issue #3032); recruiter applications now derive `pagination.total` from the same containers as the rendered rows, so alternate payload containers no longer undercount (Issue #3034).

v3.9.8 (2026-11-27): test isolation completed — doctor tests now run against an isolated data directory, so the local gate no longer false-reds on machines that carry a risk lock from a previous platform risk hit (Issue #3027); the test session now isolates HOME to a temporary directory, so CLI tests without `--data-dir` no longer write the real `~/.boss-agent` (Issue #3028).

v3.9.7 (2026-11-27): attachment-resume commands classify deterministic pre-write read failures; an acceptance request that was provably never sent no longer reports an unknown outcome, and download parse failures or parameter 4xx responses no longer invite unbounded retries (Issue #3024).

v3.9.6 (2026-11-27): automation consumes explicit client evidence that a write was never sent and releases its in-flight marker; wizard clears a rejected attempt's write marker before checking the next retry deadline, preserving recovery while retaining platform-risk and unknown-result protections (Issues #3019, #3020).

v3.9.5 (2026-11-27): wizard's recruiter_resume / recruiter_reply now reject inputs that cannot be encoded as UTF-8 before the write marker is persisted, so an encoding failure no longer leaves an "outcome unknown" marker and a request that was provably never sent is reported as an invalid parameter (Issue #3017).

v3.9.4 (2026-11-27): wizard control actions now share the MCP host's timeout semantics — --status / --stop no longer accept a --timeout that was never executed, and boss_wizard declares its host timeout cap and rejects out-of-range values before launch (Issue #3013).

v3.9.3 (2026-11-27): MCP host timeouts for recruiter attachment-resume and chat-page actions now cover their fixed internal requests, so accept, download, reply, contact exchange and job-location sends are no longer cut off during pre-submit checks (Issue #3009, #3010).

v3.9.2 (2026-11-27): Recognize sender direction in recruiter message objects so incoming candidate messages do not show send status; include source-grouped summary batches in MCP timeout budgets and document the actual request limits in both languages (Issue #3003, #3006).

v3.9.1 (2026-11-27): Preserve completed platform-risk errors and manual recovery instructions during MCP interruption cleanup, and include contact lookup in host timeout budgets while direct history reads keep a single-request budget (Issue #3000, #3001).

v3.9.0 (2026-11-27): Add `annotations.readOnlyHint` to every tool exported by `boss schema --format mcp-tools`, sharing the same read-only policy as runtime `tools/list` (Issue #2997).

v3.8.0 (2026-11-27): Add `ToolAnnotations.readOnlyHint` to every MCP tool so hosts can auto-approve statically read-only calls while parameter-dependent writes stay false (Issue #2993).

v3.7.0 (2026-11-27): Expose resume export/import/edit as MCP tools so hosts that only speak MCP can complete local resume maintenance (Issue #2991).

v3.6.0 (2026-11-27): Expose resume clone/diff/link/applications as MCP tools so hosts that only speak MCP can manage resume versions (Issue #2988).

v3.5.0 (2026-11-27): Expose favorites sync plus resume init/delete as MCP tools, and skip whitespace-only identifiers when importing crawl checkpoints into the shortlist (Issues #2975, #2984).

v3.4.254 (2026-11-27): Report incomplete favorites syncs when repeated pages still advertise more results, and skip whitespace-only keys before batch imports to protect existing valid access identifiers (Issues #2979, #2981).

v3.4.253 (2026-11-27): Fix MCP tool schema and parameter contracts (resume name length, shortlist source, nonempty and unique array items), recovery scoped to a single failed reservation release, and the batch-greet failed-result shape (Issues #2968, #2969, #2970, #2971, #2972, #2976).

v3.4.252 (2026-11-27): Fix favorites/history pagination duplicate-page and last-page detection, incomplete friend-list aggregation markers, resume name length, shortlist source preservation, chat-history container parsing, and batch-greet release-failure semantics (Issues #2954, #2955, #2956, #2959, #2960, #2962, #2964).

v3.4.251 (2026-11-27): Fix crawl recovery hints, wizard exchange-type validation and reservation failures, cleanup path checks and privacy preflight, and export terminal stop reasons (Issues #2941, #2943, #2944, #2946, #2947, #2949).

v3.4.250 (2026-11-27): The `chatmsg` detail follow-up now uses `positional_hint()` so special security IDs replay verbatim (Issue #2938).

v3.4.249 (2026-11-26): `boss doctor` no longer suggests login / status follow-ups that a local risk lock will reject; manual unlock steps come first (Issue #2935).

v3.4.248 (2026-11-26): The `boss export` fast path no longer treats a fully drifted `jobList` as a complete empty page; later pages are still scanned and budget exhaustion is marked as truncated (Issue #2932).

v3.4.247 (2026-11-26): Chat-snapshot cross-day diff no longer treats explicit empty-uid baseline rows as stable identities via rotated `security_id`, so present contacts are not reported as removed (Issue #2929).

v3.4.246 (2026-11-26): A successful friend-list page without a list container is no longer treated as a complete empty page; aggregation keeps paging or reports truncation explicitly (Issue #2927).

v3.4.245 (2026-11-26): wizard status hints skip drifted container-shaped internal run identifiers instead of generating unusable `crawl resume` / `wizard --status` commands (Issue #2924).

v3.4.244 (2026-11-26): the `ACTION_UNCONFIRMED` registry entry is role-neutral and shared error exits inject the verification command by role, so candidates no longer receive the recruiter-only `hr chatmsg` guidance (Issue #2921).

v3.4.243 (2026-11-26): AI result rendering now uses the shared cell text rules instead of showing `None` / container reprs; repeated contact pages with more results report an incomplete traversal instead of a definitive not-found (Issues #2915, #2916).

v3.4.242 (2026-11-26): wizard authentication failures no longer clear the in-flight write marker and auto-redispatch a write; explicit rejections and failures carrying `request_sent=false` keep their existing retry contract (Issue #2913).

v3.4.241 (2026-11-26): post-write authentication failures in the wizard keep the persisted write marker, so `--resume` cannot replay a dispatched write; explicit platform rejections such as rate limiting remain replayable (Issue #2910).

v3.4.240 (2026-11-26): wizard chat-tab errors without explicit unsent evidence no longer bypass the persisted write marker, so `--resume` cannot replay an unknown write; `hr resume` now states when an explicit `--friend-id` was unused on the view path and offers the exchange follow-up (Issues #2904, #2905).

v3.4.239 (2026-11-26): recruiter composite actions distinguish unknown outcomes using write-boundary evidence, so pre-write failures no longer report `ACTION_UNCONFIRMED`; `hr resume --friend-id` hints now mention `--exchange`; `hr chat` / `hr last-messages` pagination totals and wizard pagination evidence count actually extracted rows through the shared implementation (Issues #2898, #2899, #2900).

v3.4.238 (2026-11-26): Both HTML export mapping paths now share text-field normalization, keeping drifted values out of table cells (Issue #2895).

v3.4.237 (2026-11-26): Private directory tightening no longer follows symlinks, new parents use 0700, and output paths reject non-UTF-8 names early (Issue #2892).

v3.4.236 (2026-11-26): Unread and identity rules aligned across chat export and snapshots; links in nested message bodies are now extracted (Issue #2886, #2887).

v3.4.235 (2026-11-26): Contact lookup now uses the same securityId rules as write requests and includes job IDs in page signatures (Issue #2883).

v3.4.234 (2026-11-26): Request budget records dispatch time after local preparation, so setup work no longer shortens request intervals (Issue #2880).

v3.4.233 (2026-11-26): Search next-page hints are replayable and identical on cache hits; stats counts share one read snapshot (Issue #2874 #2875 #2876).

v3.4.232 (2026-11-26): Friend-list page signatures now use the same uid + job identity as row deduplication, so valid rows for different jobs of one contact are no longer dropped (Issue #2872).

v3.4.231 (2026-11-26): CDP probing only accepts valid ws(s) endpoints, so diagnostics no longer report drifted values as an available channel (Issue #2869).

v3.4.230 (2026-11-26): AI commands validate declared top-level model output field types and return a retryable parse error on drift (Issue #2865).

v3.4.229 (2026-11-26): Blank local AI model names are rejected before any request and status now matches usability (Issues #2862, #2863).

v3.4.228 (2026-11-26): AI config display now shares endpoint syntax validation with execution, and malformed model output fields return a retryable parse error (Issues #2858, #2859).

v3.4.227 (2026-11-26): MCP timeout estimation now covers the four default `boss_me` sections and the conversation scan in `boss_agent_run` / `boss_agent_train`, so healthy calls are no longer cut off by the host's 120s default timeout (Issues #2852, #2854).

v3.4.226 (2026-11-26): MCP `batch-greet` read-only interrupt guidance now keeps the original preview mode or zero limit and retries with the same arguments; candidate-side `exchange` / `mark` `ACTION_UNCONFIRMED` now verifies via `boss chat` in the same data directory instead of the recruiter-only `boss hr chatmsg <friend_id>` (Issues #2847, #2849).

v3.4.225 (2026-11-26): interrupted MCP reads suggest only applicable options. Plain searches, online-only filters, and local watch lists no longer claim to fetch job details; preset searches and exports get recovery guidance based on their filters (Issues #2842 and #2844).

v3.4.224 (2026-11-26): wizard crawl browsing rows and result menus, plus `boss agent crawl` job mapping, now use safe scalars (containers, booleans, non-finite numbers and huge integers treated as missing), so Python repr no longer reaches the TTY or AI prompts; generic table cells render `NaN` / `Infinity` as `-`; MCP entry treats batch-greet `limit=0` as read-only, covers the remaining case-insensitive filter enums, and declares a `boss_show` index lower bound (Issues #2831, #2833, #2835, #2837, #2839).

v3.4.223 (2026-11-26): `escape_markup()` now follows the same contract as `safe_text()` for huge integers and deeply nested values, AI result object-list inline fields use safe text and cell normalization, and the panel titles of `render_message_panel()` / `render_sectioned_record()` / `render_ai_result()` are escaped as external values (Issues #2826, #2828).

v3.4.222 (2026-11-26): the wizard menu's corrupt-task notice now escapes run IDs read from the database before handing them to Rich, so markup, links or control characters in a run ID no longer break the whole TTY render (Issue #2823).

v3.4.221 (2026-11-26): the `boss ai local status` terminal output now renders through safe scalar normalization; local AI config and recommended-model fields that are objects, booleans, non-finite numbers or huge integers show `-` instead of raising `ValueError` or leaking Python reprs (Issue #2820).

v3.4.220 (2026-11-26): CLI job detail, `boss status` risk lock and generic key-value panels now render through safe scalar normalization, with wizard job detail, local crawl brief and chat direction aligned; objects, booleans, non-finite numbers and huge integers no longer leak Python reprs or break the panel (Issues #2812, #2815, #2817).

v3.4.219 (2026-11-26): wizard non-list panels now render through safe scalar normalization; objects, booleans, non-finite numbers and huge integers no longer leak Python reprs, nan / inf / True or break the panel (Issue #2809).

v3.4.218 (2026-11-26): wizard panels now match CLI / menu field precedence and render table text through safe scalar normalization; containers, booleans, non-finite numbers and huge integers no longer leak Python reprs or break the panel (Issue #2807).

v3.4.217 (2026-11-25): wizard `chat_history` TTY previews now prefer normalized `messages`; object-valued fields in raw `items` no longer crash rendering or leak dict reprs, while older checkpoints still render safely (Issue #2804).

v3.4.216 (2026-11-25): wizard `recruiter_last_messages` / `candidate_chat_history` now reuse the CLI message normalization so `messages` matches the top-level commands, while raw `items` / `result` stay intact (Issue #2801).

v3.4.215 (2026-11-25): the `boss_agent_run` MCP schema now encodes "resume requires an explicit `dry_run=false`", so the always-rejected `--dry-run --resume` combination is no longer schema-valid; legitimate resume calls are unaffected (Issue #2798).

v3.4.214 (2026-11-25): MCP schemas now encode exclusivity constraints and fix `not` semantics — `boss_watch_run` requires exactly one of name / all; primary valid usages such as name-only and selectors-only are no longer rejected for `boss_crawl_shortlist`; `boss_hr_jobs` / `boss_config` / `boss_wizard` encode the action-to-parameter matrix so schema-valid calls no longer fail in the command layer (Issues #2792 / #2794 / #2795).

v3.4.213 (2026-11-25): `hr greet` now accepts an empty `--lid` (an access-context value that the platform may leave blank) and only rejects blank `geek-id` / `job-id` / `expect-id` / `security-id`, aligning the MCP schema with the CLI dry-run behavior (Issue #2789).

v3.4.212 (2026-11-25): startup errors from `BossCliGroup.main` render error codes and recovery guidance in the terminal instead of a raw JSON envelope, while `--json` / piped envelopes and exit codes stay unchanged (Issue #2786).

v3.4.211 (2026-11-25): `config get/set/reset` error paths render error codes and recovery guidance in the terminal instead of printing a raw JSON envelope, and sectioned record panels consistently show an escaped command title while JSON envelopes stay unchanged (Issues #2781, #2783).

v3.4.210 (2026-11-25): job detail blanks render as `-`, long descriptions state how much was omitted, and follow-up commands are emitted on one line; login / logout / shortlist writes / favorites sync / digest render readable panels and login failures surface operator guidance; `hr` read and write commands render tables, record panels, and action confirmations, with the `hr resume` sectioned panel showing its command label, while JSON envelopes remain unchanged (Issues #2767, #2768, #2770, #2769, #2774, #2778).

v3.4.209 (2026-11-25): terminal tables wrap long unbroken text instead of truncating Chinese sentences and paths; panels expand lists and objects, keep `0` and `False`, and bound nested fields in sectioned records with a `--json` hint; `preset` / `watch` show only the filters that are set and format list timestamps in local time; `watch run --all` lists each watch's result and new jobs; successful terminal output is redacted with the same rules as the envelope (Issues #2761, #2762, #2763, #2764, #2765).

v3.4.208 (2026-11-25): multi-page aggregation of the chat list and favorites deduplicates per entry, so a list that shifts between pages no longer makes `pipeline` / `follow-up` / `digest` and `favorites sync` count the same entry twice; on the terminal side `boss status` no longer prints `logged in as None`, generic tables no longer show the Python repr of `None` / lists / objects, and an unknown time is no longer rendered as 1970; the `RATE_LIMITED` troubleshooting guide now slows requests down, and `config set request_delay` accepts the array form that `config get` displays (Issues #2753, #2754, #2755, #2756, #2757).

v3.4.207 (2026-11-25): contact display names go through one `contact_lookup.friend_display_name` helper, so the wizard `exchange` step no longer sends the Python repr of a drifted `name` in the write request and `mark` / `chat-summary` / `chatmsg` no longer pass containers into the envelope; `chatmsg` resolves the sender uid with `stable_uid`, and an unusable top-level `text` no longer shadows `body.text`; `hr resume` education entries pick the first non-empty string per field in priority order (Issues #2748, #2749, #2750).

v3.4.206 (2026-11-25): `interviews` text fields go through `field_text`, so explicit nulls, non-finite numbers and containers no longer reach the JSON envelope or TTY tables; `handle_auth_errors` gains a `NotImplementedError` → `NOT_SUPPORTED` branch, so digest / pipeline / follow-up no longer report capability gaps as retryable network errors (Issues #2744, #2745).

v3.4.205 (2026-11-25): `pipeline` / `follow-up` / `digest` text fields go through `field_text`, so non-finite numbers and containers no longer reach the output; `recommend --with-score` preference fallbacks try keys in priority order, so a container drifting in the primary key no longer shadows the valid fallback (Issues #2739, #2740).

v3.4.204 (2026-11-25): `hr chat` / wizard communication no longer write non-finite floats as pseudo-text last messages; raw ValueErrors from `-o` path expansion map to local IO errors; export integer normalization counts digits without the sign, so 4300-digit negatives are no longer silently nulled; `safe_text` no longer blanks convertible 4300-digit integers (Issues #2730, #2732, #2733, #2736).

v3.4.203 (2026-11-25): `friend_security_id` no longer drops a valid security_id fallback when securityId drifts; MCP `boss_export` estimates detail-page timeouts under welfare / activity filters instead of being killed at 290s; the `boss_wizard` schema now declares the 120s host default for run / resume (Issues #2723, #2725, #2726).

v3.4.202 (2026-11-25): the wizard / MCP `boss_wizard` `export` goal now matches top-level `boss export` under `welfare` / `active` detail filters — default count 50, `max_pages` clamped to the detail cap, and activity stats in `data.active_filter`; wizard search now returns `data.active_filter` stats under `active`, matching the CLI; `boss search --welfare` with only whitespace no longer counts as a detail filter (Issues #2716, #2717, #2720).

v3.4.201 (2026-11-25): the wizard / MCP `boss_wizard` `export` goal now shares the same stop-reason mapping and truncation decision as top-level `boss export`: when the `--active` filter stops early before reaching `count`, it reports `truncated=true` instead of presenting an incomplete prefix as complete (Issue #2712).

v3.4.200 (2026-11-25): `boss export --active` now reports `truncated=true` with a dedicated `operator_actions` note when the activity filter stops early before reaching `--count` (`stop_reason=active_target_reached`), instead of presenting an incomplete result as complete; reaching `--count` still reports `count_reached`, and the command docs list the new reason (Issue #2710).

v3.4.199 (2026-11-25): CLI `boss export` and the MCP `boss_export` tool gain `--welfare` / `--active` (`welfare` / `active`), matching `search`, `watch add`, and the wizard export goal: detail lookups, pacing, page caps, and risk-stop semantics are reused from `run_search_pipeline`, and jobs with unknown activity text are excluded and reported in `hints.active_filter`; `boss schema` and the command docs are updated (Issue #2706).

v3.4.198 (2026-11-25): CLI `boss watch add` and the MCP `boss_watch_add` tool gain an `active` (`--active`) activity floor, matching `search` / `preset add` and the wizard `watch` add action: aliases normalize to a level, invalid values fail with `INVALID_PARAM` before writing, and the key is omitted when unset; `boss schema` and the command docs are updated (Issue #2704).

v3.4.197 (2026-11-25): wizard enum inputs (`action` for `watch`, `format` for `export`, `hook_profile` for `crawl_start`) no longer treat non-string values such as `false` / `0` / `[]` as the default; they now fail with an input error naming the field before any local write or platform request, while omitted, `null`, and empty-string values keep the default (Issue #2701).

v3.4.196 (2026-11-25): the wizard `watch` goal's `run` action accepts `all=true`, batch-running saved watches with the same semantics as CLI `watch run --all` and MCP `boss_watch_run`: corrupt or concurrently removed records are listed per entry while the rest continue, and a platform risk response stops the remaining watches; `all` must be a JSON boolean and is mutually exclusive with `name` (Issue #2698).

v3.4.195 (2026-11-24): MCP tool `boss_watch_run` gains an `all` boolean, matching CLI `watch run --all` for batch-running saved watches (including the existing partial-corruption and risk-stop semantics); `name` is no longer required by MCP, and the CLI decides the mutual exclusion (Issue #2695).

v3.4.194 (2026-11-24): wizard / MCP fixes two behaviors that diverged from the CLI — `search_url` expansion now keeps explicit `raw_params` over same-named code params from the link (matching `search --url` where explicit options win), and `job_search` / `export` validate `page` / `max_pages` before constructing the platform instance (matching #2625; invalid values no longer start a browser or login probe first) (Issues #2690, #2692).

v3.4.193 (2026-11-24): wizard / MCP adds a recruiter `recommendations` goal (reads recommended geeks by `job_id` and reports `pagination`); `job_search` / `export` support `search_url` and `job_search` also supports `preset`, expanding copied links and saved presets with the same semantics as `search --url` / `--preset` / `export --url`, and `wizard_catalog` gains `either_inputs` ("query / search_url / preset, at least one"); `wizard --resume` now validates the storability of historical run inputs and reports `CACHE_RECORD_INVALID` with rebuild guidance for corrupt records (Issues #2682, #2685, #2687).

v3.4.192 (2026-11-24): wizard / MCP (recruiter) `last_messages` now supports `limit` (default 100, max 300) and direct `friend_ids` lookup, grouping requests by friendSource in batches of 50 and reporting `skipped` / `requests`; `communication` supports `summary_limit`, filling unread counts / last messages and reporting request stats in `summary_sources`. Summary and batch-query implementations moved to `services/recruiter_last_messages.py` and `services/recruiter_chat_summary.py`, shared with the command layer (Issues #2675, #2679).

v3.4.191 (2026-11-24): the remaining list-style wizard goals (`chat_history`, `candidates`, `applications`, `communication`, `last_messages`, `jobs_list`) now report pagination evidence with the same vocabulary as CLI envelopes; `jobs_list` also honors the `page` input (previously a requested page 2 still returned page 1). No extra platform requests are made (Issue #2672).

v3.4.190 (2026-11-24): the wizard / MCP `communication` goal now supports `from` / `days` filters with the same semantics as top-level `chat` (current page only) and echoes the applied filters; the `recommendations` and `communication` step `data` now include pagination evidence with the same vocabulary as CLI envelopes (`has_more` only trusts a platform boolean `hasMore`). Invalid values return a parameter error before any platform request, and the filter predicate is shared with the CLI (Issues #2667, #2670).

v3.4.189 (2026-11-24): the wizard / MCP `recommendations` and `job_search` goals now support `with_score`; recommendations read the job expectation like top-level `recommend` and search reuses the current query filters like top-level `search`, attaching match scores and reasons. The default keeps the previous output, non-boolean values return a parameter error before any platform request, and the scoring implementation is shared with the CLI (Issues #2662, #2665).

v3.4.188 (2026-11-24): the wizard / MCP `job_search` (`candidate_search`) goal now supports `sort`; the default keeps platform order, `score` sorts by local match score with type-drift values counted as 0, and invalid / explicit empty values return `INVALID_PARAM` before any platform request. The sorting implementation is shared with top-level `boss search --sort` (Issue #2660).

v3.4.187 (2026-11-24): the wizard / MCP `export` goal now keeps scanning when the platform omits `hasMore`, matching top-level export semantics, so a `count` request no longer stops at the first page; `data` gains the same `stop_reason` vocabulary as the CLI and `truncated` is only true when the page budget runs out (Issue #2657).

v3.4.186 (2026-11-24): the wizard / MCP `welfare` input now requires a string or an array of strings; numbers and nested arrays no longer become never-matching labels, and explicit `false` / `0` / objects are rejected as parameter errors instead of being treated as no filter (Issue #2654).

v3.4.185 (2026-11-24): wizard / MCP watch add now rejects unencodable search text (keywords, welfare and other filters) before writing, and search / export validate the keyword with the same entry-level rule as the CLI, so no permanently unrunnable watch record can be created (Issue #2651).

v3.4.184 (2026-11-24): the wizard / MCP `boss_wizard` export goal now honors `count`, scanning with the same page budget as top-level `boss export` and stopping once the requested number is reached; `data` gains `requested` and `truncated`, while omitting `count` keeps the previous export scope (Issue #2648).

v3.4.183 (2026-11-24): the wizard / MCP `boss_wizard` watch save action rejects a non-string or blank `active` as a parameter error before writing, instead of silently saving no filter (Issue #2645).

v3.4.182 (2026-11-24): the `crawl` detail cache no longer treats an explicit null job_id in the checkpoint as a shared key, a failed background resume preflight keeps its original error even if the state restore fails, and a queued run with a live executor lock no longer reports queue overdue (Issue #2642).

v3.4.181 (2026-11-24): `clean --risk-lock --privacy` reports the real cleared state of the local risk lock when the privacy step fails, and `clean --privacy --dry-run` no longer counts aged snapshots and exports twice, matching the real run (Issue #2639).

v3.4.180 (2026-11-24): the wizard / MCP `boss_wizard` apply action rejects a non-string lid as a parameter error before the local claim and any platform call (Issue #2636).

v3.4.179 (2026-11-24): the wizard / MCP `boss_wizard` pipeline and digest actions validate days_stale / now_ts_ms before any platform request, with digest sharing the top-level days_stale cap; the recruiter resume action rejects a non-string security_id (Issues #2631, #2633).

v3.4.178 (2026-11-24): the wizard / MCP `boss_wizard` detail action reuses a valid cached job_id for the httpx fast path and tightens job_id / lid type, blank and encoding checks, matching the top-level `boss detail` command (Issue #2628).

v3.4.177 (2026-11-24): the wizard / MCP `boss_wizard` chat-history action rejects explicit `max_msg_id: 0` / negative cursors, the greet action rejects explicit blank `message`, and candidate paging actions reject pages above `MAX_TRUSTED_PAGE`, all matching the top-level commands (Issue #2621 / #2623 / #2625).

v3.4.176 (2026-11-24): recruiter actions in the wizard / MCP `boss_wizard` path reject explicit blank filters with `INVALID_PARAM`, matching the top-level `hr ...` commands (Issue #2618).

v3.4.175 (2026-11-24): MCP argument mapping no longer drops explicit empty strings for write tools (`boss_greet` message, `boss_batch_greet` filters, `boss_hr_candidates` city / job); the CLI rejects them with `INVALID_PARAM` before any platform call (Issue #2615).

v3.4.174 (2026-11-24): every recruiter write entry point now reads the circuit breaker from both `stop.json` and `state.json`; a persisted breaker, unreadable state or a wizard / MCP write action returns `CIRCUIT_BREAKER_OPEN` before dispatch (Issue #2612).

v3.4.173 (2026-11-23): wizard checkpoints after a platform-risk failure no longer offer or execute `--resume`; write-result markers cover run-level errors, waiting-input steps and error-code drift (Issues #2608 / #2609).

v3.4.172 (2026-11-23): blank `batch-greet` filters and a blank `greet --message` are rejected before any platform call instead of greeting an unbounded result set or silently sending the default text; `agent crawl` reports a blank city accurately (Issues #2602 / #2603 / #2604).

v3.4.171 (2026-11-23): recruiter write requests that provably never left the machine release local reservations and retry as network errors, precheck failures on resume acceptance use the read-only error contract, and explicitly blank filters are rejected instead of silently widening results (Issues #2596 / #2597 / #2598).

v3.4.170 (2026-11-23): `chat --export` degrades individual unserializable contact fields with the same stack depth as the final write, so one malformed contact no longer fails the whole export with misleading disk guidance (Issue #2593).

v3.4.169 (2026-11-23): a failed response-body decode on read requests is reported as a deterministic `INTERNAL_ERROR` instead of a retryable network error (Issue #2590).

v3.4.168 (2026-11-23): when an in-flight action for a candidate has an unknown outcome, the append-only queue no longer dispatches another message for that candidate; pending actions stay unchanged for human verification (Issue #2586).

v3.4.167 (2026-11-23): recruiter automation reads conversations in the platform's real chat-history shape, and system messages no longer look like candidate replies. Unconfirmed candidate conversation identities are no longer sent to the platform as `friend_id=0`; pending actions stay unchanged (Issues #2580, #2582).

v3.4.166 (2026-11-23): recruiter automation checks existing local and shared-budget risk locks before marking actions as executing. A lock still stops the run and leaves pending actions unchanged; in-flight replay protection remains in place (Issue #2577).

v3.4.165 (2026-11-23): privacy cleanup previews report unreadable subdirectories, and recursive statistics count nested file symlinks by link size, not target size; crawls ignore malformed deduplication keys and fill in missing detail identifiers when a page is fetched again; date-named directories no longer hide earlier chat snapshots (Issues #2572, #2574, #2575).

v3.4.164 (2026-11-23): the risk-lock envelope's `persisted` flag now matches what actually reached disk (a successful main-lock or group-directory write reports true); deterministic 4xx responses on read requests are no longer reported as retryable `NETWORK_ERROR` (parameter-class 4xx report `INVALID_PARAM`, other 4xx report `INTERNAL_ERROR`, while 5xx and 408 stay retryable); exports and snapshots null only integers that truly exceed 4300 digits and cannot be stringified; `resume list` and the wizard's resume enumeration report `LOCAL_IO_ERROR` instead of an empty list when the resumes directory is unreadable (Issues #2566, #2567, #2568, #2569).

v3.4.163 (2026-11-23): `chat` clamps pagination to the trusted page limit and no longer fails whole commands on timestamp boundaries; contact-identity checks are unified between the CLI and wizard, `preset add` / `watch add` share the read path's validation, `detail` / `show` classify channel fallbacks and identifier rendering as deterministic failures, `recommend` / `chatmsg` / `chat-summary` clamp page and count to trusted limits; MCP provides wizard recovery guidance by action, validates argument boundaries plus CLI envelope/exit-code consistency, cleans up the CLI subprocess after cancellation and validates host-appended arguments before launch; `doctor`'s browser-cache probe distinguishes unreadable caches from missing installs while reading environment variables in the same order as the patchright driver; and automation rejects drifted review linkage, keeps the original `crawl resume` preflight error when restoration fails, and stops stale snapshots from reviving a cleared stop latch (Issues #2542, #2543, #2545, #2546, #2548, #2549, #2550, #2552, #2553, #2555, #2556, #2558, #2559, #2562).

v3.4.162 (2026-11-23): `agent` input-encoding and chat-snapshot lock timeouts are now reported for what they are. Unencodable `--reason` / `--run-id` values are no longer misreported as corrupt state files, and concurrent exports contending for the snapshot lock advise a retry instead of a disk fault (Issues #2537, #2538).

v3.4.161 (2026-11-23): request-parameter encoding failures are now reported as input errors. Lone surrogates are no longer misreported as disk problems, write actions no longer leave an uncleanable reservation, and `watch` / `preset` recovery hints for corrupt records are now executable (Issues #2528, #2529, #2533).

v3.4.160 (2026-11-23): the wizard's AI-assist, contact, and candidate-resume actions now reject blank inputs. A blank prompt no longer triggers a billed AI request, and blank contact or job identifiers no longer send doomed platform requests; both report `INVALID_PARAM` in the same way as the CLI (Issues #2523 and #2525).

v3.4.159 (2026-11-23): the cache layer binds unencodable platform identifiers reversibly, so greet/apply records and job-description caching no longer break search and greeting flows (Issue #2509). The wizard's watch/search actions and `search --preset` now validate input and stored records: blank names, keywords, or identifiers, unencodable names, and invalid saved parameters are rejected with `INVALID_PARAM` / `SAVED_SEARCH_INVALID` before any platform request, with actionable delete-and-recreate hints (Issues #2511, #2512, #2513, #2514, #2516, and #2519).

v3.4.158 (2026-11-23): shortlist imports skip unencodable job identifiers, and shortlist commands require UTF-8-encodable tag arguments (Issues #2502 and #2506). Resume commands can link, list, and remove job associations for existing resumes whose filenames contain non-UTF-8 bytes (Issue #2503).

v3.4.157 (2026-11-23): crawl and wizard run ids are checked for encodability at the command entry, so input containing lone surrogates reports INVALID_PARAM instead of a LOCAL_IO_ERROR with disk guidance (Issue #2499).

v3.4.156 (2026-11-23): unencodable inner run ids in checkpoints no longer break the wizard status / list / stop control paths, and chat export md / html results now sanitize lone surrogates the same way as the JSON branch (Issues #2495, #2496).

v3.4.155 (2026-11-23): crawl exports re-check that each target is still a regular file before replacing (links and FIFOs are rejected), backups are no longer pre-created so a vanished target is installed fresh instead of restored as an empty file, and oversized integers inside XLSX container fields degrade to missing (Issues #2490, #2491, #2492).

v3.4.154 (2026-11-23): crawl verifies browser ownership before attaching; the wizard and MCP `crawl_stop` / `crawl_status` steps settle and report by executor state, and a pending stop request is no longer cleared by resume guidance; empty optional checkpoint columns and wizard input keys now fail closed at the read and entry boundaries (Issues #2464, #2478, #2479, #2482, #2484, #2485).

v3.4.153 (2026-11-23): the crawl job-list listener matches responses by keyword, city, and page. `crawl status` uses the same run record for the status, cursor, and executor hints (Issues #2464, #2474).

v3.4.152 (2026-11-23): recruiter automation holds writes for conversations awaiting manual verification and guides operators through recording the outcome. Crawl status detects departed workers, setup failures preserve checkpoints, and concurrent stop requests preserve the latest cursor and terminal state. Deep checkpoint recovery checks the remaining request budget before starting the browser (Issues #2452, #2463, #2465, #2466, #2470).

v3.4.151 (2026-11-22): write requests no longer follow HTTP redirects and a first-hop 3xx is reported as an unknown outcome; the browser channel separates pre-dispatch from post-dispatch failures and strips internal transport markers from platform responses; wizard single-request writes recover safely from pre-dispatch failures, and checkpoint reads and stop signals are no longer swallowed by field drift; platform fallback error classification prioritises risk, recruiter numeric conversion, empty resume fallback and page-limit hints are tightened; API YAML shapes are validated at load time and response codes are normalised to integers, with risk and rate-limit codes driven by configuration; automation queue stage checks and dispatch prechecks share the same conversation evidence, and MCP dry-run tools are classified read-only; exported JSON escapes lone surrogates as literal text, the `-o` precheck rejects APFS-incompatible file names on macOS before any side effects, CSV formula detection skips leading control characters, and the request wait timeout now covers intentional pacing so consecutive requests are no longer killed by throttling itself; crawl falls back to in-page same-origin requests when the job-list listener fails to start (Issues #2424, #2425, #2427, #2428, #2430, #2431, #2433, #2434, #2437–#2439, #2441–#2443, #2446–#2448, #2450, #2451, #2454, #2457–#2459, #2461).
v3.4.150 (2026-11-22): fail-closed resume rejection for non-terminal wizard steps carrying completed results, entry-point validation for ID fields and non-JSON-serializable wizard inputs, and per-element type checking for watch welfare filters (Issues #2418–#2421).
v3.4.149 (2026-11-22): browser pre-send failure evidence and bounded scanning, crawl page-override and resume parameter validation, oversized-integer fallback in exports/snapshots, chat statistics sourced from the same visible sections, login risk-lock rechecks and write-request redirect classification, fail-closed handling for missing breaker/replay-marker fields, a capped MCP error envelope for array element constraints and dry-run read-only classification, normalized crawl export integers/non-object rows and shortlist identifiers, consistent crawl resume hints plus explicit-parameter handling while the execution lock is held, and fail-fast handling of drifted friend-list containers (Issues #2379–#2403, #2405–#2408, #2410–#2412, #2414–#2415).
v3.4.148 (2026-11-22): login error classification now uses explicit-status 401 contexts, risk checks precede all text heuristics, and echoes are redacted; MCP action defaults and shortlist exclusivity follow the schema, schema availability reads its input data, export boundaries plus wizard state consistency are tightened, crawl, request-budget and resume/local-model import boundaries are hardened, and automation decision evidence (reschedule time, prior timestamps, contact-exchange semantics), local AI draft encoding, wizard rendering and artifact probing, and NUL-path normalization are tightened (Issues #2335–#2376).
v3.4.147 (2026-11-21): fixes candidate write-action claim release and network-error handling so 5xx responses no longer trigger resends, plus job-field normalization (job_url / raw_job_type / wizard detail), doctor browser-kernel probing, chat-export boundaries, the crawl export vs clean --privacy race with crawl-channel cache-error classification, and interview-lead CSV / automation serialization error classification (Issues #2315–#2332).
v3.4.146 (2026-11-21): fixes login failure classification and cURL import boundaries: deterministic internal/local errors are no longer reported as retryable network failures, rate-limit, proxy and local-IO contracts are preserved, text heuristics use word boundaries, and cURL files are read with a size limit and BOM/case tolerance (Issues #2307–#2313).
v3.4.145 (2026-11-21): fixes candidate action reservations being held forever after pre-dispatch failures, outcome-unknown errors being reported as retryable, and wizard refusing `--resume` after such failures (Issues #2296–#2298).
v3.4.144 (2026-11-20): adds `boss chatmsg --friend-uid` for direct message reads; fixes egress probe, proxy, stoken and platform error-text boundaries, unknown-user output paths, and single-read index snapshots.
v3.4.143 (2026-11-20): adds `boss chat --raw` for raw contact objects; fixes error classification for request-budget database failures, session completeness detection, and export interrupt rollback.
v3.4.142 (2026-11-20): fixes for external eval scoring contracts, maintenance-script gate exit codes and diagnostics, response cookie merge write boundaries, and preset/watch name error classification.
v3.4.141 (2026-11-20): fixes for cross-field terminal markup escaping and wizard rendering boundaries, AI endpoint clearing and validation, and local model import directory collisions.
v3.4.140 (2026-11-20): fixes for login verification rate-limit and risk-control classification, crawl resume checkpoint races and handoff control, and TTY rendering control-character sanitization and shape drift.
v3.4.139 (2026-11-20): fixes for crawl checkpoint races, duplicate automation dispatch, shortlist and snapshot boundaries, non-UTF-8 terminal output, and API client error classification.
v3.4.138 (2026-11-20): fixes for crawl control paths, export path preflight, sanitizer boundaries, and empty wizard input guidance.
v3.4.137 (2026-11-20): fixes for automation queue rewrites, MCP input contracts, chat snapshot completeness, and wizard checkpoint recovery.
v3.4.136 (2026-11-20): audit batch — export function-boundary hardening, local cache BLOB storage-class drift and decorator error classification, crawl seed-cookie redaction, and symlink-loop handling in crawl path resolution (Issues #2162–#2169).
v3.4.135 (2026-11-20): HTTP and risk-boundary fixes — one token refresh per query, undecodable write responses stay outcome-unknown, symlink loops no longer replace risk errors or crash startup, read-status error text and text redaction no longer carry the stoken, group budget config errors are rejected as invalid parameters (Issues #2151–#2159).
- ✅ v3.4.134 (2026-11-20): audit batch — login error classification, wizard writes and recovery, cache record validation, digest and job exports, resume links, favorites, and job deduplication (Issues #2114–#2149).
- ✅ v3.4.133 (2026-11-20): audit batch — log-in salt creation waits for a concurrent winner, agent --limit caps dispatched conversations per round, wizard checkpoints validate error.code, doctor handles unreadable browser caches and salt symlinks, request leases classify local errors, crawl exports normalize non-finite floats, stats HTML escapes dangling surrogates, and chat export identities plus snapshot baselines fail closed (Issues #2099–#2111).
- ✅ v3.4.132 (2026-11-20): auth session integrity (stoken refresh rejects stale values, rate-limited probes no longer force a re-login, probe pages raise risk stops, scan polling propagates errors immediately) and crawl sequential pagination counts budget and leases per real request (Issues #2091–#2095).
- ✅ v3.4.131 (2026-11-19): the MCP server resolves its default boss entry point at module load, so embedded calls and tests no longer depend on boss being on PATH (Issue #2088).
- ✅ v3.4.130 (2026-11-19): path-state checks for resume downloads and crawl exports use lstat, so swallowed metadata errors no longer bypass overwrite protection or backups (Issues #2083–#2085).
- ✅ v3.4.129 (2026-11-19): local JSON serialization failures are classified as non-retryable local IO; private atomic writes and crawl exports truncate the target name in temporary files so legal names near NAME_MAX no longer raise ENAMETOOLONG (Issues #2078–#2080).
- ✅ v3.4.128 (2026-11-19): contact identities and job_card text fail closed on drifted values; recruiter pagination clamping, positional replay and missing-parameter hints; automation queue dispatch-time field checks and JSONL write integrity; background crawl resume validates --pages before launching a worker (Issues #2063–#2075).
- ✅ v3.4.127 (2026-11-19): export cells and chat snapshots, automation queue gating, MCP explicit empty filters and request estimates, and watch/history hints now share one contract; crawl checkpoint identity and page bounds plus wizard plan normalization and dispatch-time record checks close their failure paths (Issues #2011–#2035).
- ✅ v3.4.126 (2026-11-19): wizard checkpoints, AI config, recruiter records and watch/stats write-backs close type-drift and half-committed-transaction holes; chat/job exports, doctor/clean, batch-greet and history pagination align with the error-envelope contract; control signals keep write markers and search queries are type-checked (Issues #1963–#2009).
- ✅ v3.4.125 (2026-11-19): automation decisions defer to transcripts again, MCP forwards explicit empty values and reports oversized argv correctly, AI validates keys and masks echoed secrets, and wizard resume no longer replays unknown writes (Issues #1941–#1960).
- ✅ v3.4.124 (2026-11-19): cache reads, output redaction and risk-lock recording close type-drift holes; chat export completeness, job export cells and crawl export rollback share one normalization rule; request leases, proxy parsing, automation state/locks and crawler hook/JSON parsing keep deterministic errors and old artifacts on failure paths (Issues #1878–#1938).
- ✅ v3.4.123 (2026-11-19): `request-resume` gains a stop-switch check and unknown-outcome protection; exports, chat snapshots and crawl artifacts verify integrity so `crawl resume` no longer points at missing files; MCP timeout estimates, compliance mapping and parameter boundaries align with the CLI; automation queues reject drifted types and proxy/throttle follow https / NO_PROXY semantics to match httpx (Issues #1822–#1875).
- ✅ v3.4.122 (2026-11-19): `exchange` and `show` accept only string identifiers; `batch-greet` dry-run follow-ups and write requests no longer carry drifted fields, and a greet whose outcome is unknown keeps its reservation and stops the batch; `greet` / `detail` reject blank parameters (Issues #1812–#1818).
- ✅ v3.4.121 (2026-11-19): `resume` follow-up commands prefix `--` before names and IDs starting with `-`; `resume edit` rejects system-managed fields and no longer renames a resume reached through an alias; `resume delete` pre-checks directory paths and clears links stored under the real name; `favorites` and resume parsing no longer write Python reprs for drifted fields (Issues #1803–#1808).
- ✅ v3.4.120 (2026-11-19): `watch` / `shortlist` follow-up commands prefix `--` before names starting with `-`; stored watches with a blank query report an invalid parameter; a corrupt `tags` row no longer breaks the whole shortlist; `watch run` rejects whitespace-only names (Issues #1797–#1800).
- ✅ v3.4.119 (2026-11-19): a complete `chat --export` run replaces the day's snapshot so removed contacts are reported on a same-day rerun; Markdown export escapes cells that drift into lists or objects; CSV writes missing values as empty cells and keeps the `-` placeholder; the unread count no longer includes contacts with unknown status (Issues #1791–#1794).
- ✅ v3.4.118 (2026-11-19): the wizard `crawl_stop` goal rejects finished runs; `stats` / `digest` reject whitespace-only `-o` paths (Issues #1786 #1788).
- ✅ v3.4.117 (2026-11-19): `ai config --base-url` rejects unparseable hosts and ports; redaction covers passwords embedded in URLs; error objects returned by AI services with HTTP 200 surface their message and recovery advice; `hr greet` recognises quota pages whose flags drift in type; recruiter commands reject blank IDs; `hr jobs` follow-up commands quote job IDs (Issues #1778–#1783).
- ✅ v3.4.116 (2026-11-19): resuming a crawl run persists its status first, so stop requests during the resume window are accepted; wizard `crawl_start` rejects a `query` / `city` that differs from the checkpoint; corrupt result rows point follow-up commands at the real run id; `openai-tools` / `anthropic-tools` exports no longer carry top-level combinator or conditional keywords; `boss_wizard` declares the fields required to run (Issues #1771–#1775).
- ✅ v3.4.115 (2026-11-19): free-text redaction covers composite credential keys such as `access_token=` / `x-api-key=`; the `--exit-codes` prescan stops at `--`; open-file hints prefix leading-dash paths with `./`; resume names with Windows-illegal characters use portable filenames while legacy files stay reachable (Issues #1765–#1768).
- ✅ v3.4.114 (2026-11-19): default chat export paths are validated before authentication and snapshots; shared atomic writers check targets before and after staging, so FIFOs and other special files are never replaced silently (Issues #1760, #1762).
- ✅ v3.4.113 (2026-11-18): local write boundaries tightened — `agent resume`, the request lease, crawl artifacts and default resume/chat export paths now refuse symlinks, FIFOs and special files instead of silently replacing user files or writing outside the data directory (Issues #1751, #1753, #1755, #1757).
- ✅ v3.4.112 (2026-11-18): automation writes now refuse symlinks — queue appends no longer write through link targets, state and queue rewrites no longer silently replace links, and interview leads no longer land outside the data directory (Issues #1746, #1748).
- ✅ v3.4.111 (2026-11-18): SQLite connections now refuse symlinks before opening — the cache database, request-budget database, `stats` and automation lock databases no longer follow links or write outside the data directory, and automation queue appends fail closed on FIFOs and dangling links instead of hanging `agent run` after an action has executed (Issues #1739, #1741, #1743).
- ✅ v3.4.110 (2026-11-18): the local path-state fail-closed sweep now covers FIFOs and devices — automation queues, chat snapshots, the index cache, exclusive lock files and crawl hook directories no longer hang on special files, and `hr download-resume` validates `--output` before any platform request (Issues #1726, #1728, #1730, #1732, #1734, #1736).
- ✅ v3.4.109 (2026-11-18): local SQLite error classification and wider `-o` preflight coverage — `stats` no longer returns an all-zero report on cache locks or disk errors, `request-budget.sqlite3` read-only/disk-full failures are no longer misreported as corruption with delete-the-database advice, and `digest` validates `-o` before login and platform requests while `digest` / `stats` / `resume export` no longer atomically replace FIFO or device targets (Issues #1718, #1721, #1723).

- ✅ v3.4.108 (2026-11-18): non-privacy `clean`, `ai @file`, `resume import`, `stats` and `-o` preflight now fail closed on path state, so unreadable metadata and non-regular files are no longer skipped silently, reported as success, or read as blocking streams (Issues #1712, #1714, #1716).

- ✅ v3.4.107 (2026-11-18): model re-imports copy to a staging path and replace atomically, corrupt AI config is never overwritten by defaults, and unreadable session/key ciphertext is reported as a local IO error instead of a logged-out state (Issues #1705, #1706, #1709).

- ✅ v3.4.106 (2026-11-18): local state, config and registry reads are now fail-closed, so permission errors, non-regular files and empty salts are no longer treated as missing state and never overwrite existing history (Issues #1684, #1686, #1688, #1690, #1692, #1694, #1695, #1698, #1699, #1700).

- ✅ v3.4.105 (2026-11-18): stop-latch and state-file path metadata are now fail-closed, so permission errors, dangling links and non-regular files are no longer read as a missing latch or empty state (Issues #1680, #1682).

- ✅ v3.4.104 (2026-11-18): stop-latch reads and explicit recovery now fail closed on path type, so a directory or symlinked `stop.json` can no longer bypass the stop switch or crash mid-resume; CHANGELOG version ordering is covered by a structural test (Issues #1675–#1676, #1678).

- ✅ v3.4.103 (2026-11-18): `hr download-resume` validates `--output` emptiness and extension before credentials or platform requests, so an empty value is no longer read as the current directory (Issue #1672).

- ✅ v3.4.102 (2026-11-18): automation statistics and cached-search parsing now use validated state, so corrupt queues and column type drift no longer masquerade as normal results (Issues #1667–#1668).

- ✅ v3.4.101 (2026-11-18): free-text and TTY operator hints now share the same redaction rules; CJK-adjacent credential keys and all Authorization schemes no longer leak secrets (Issues #1662–#1664).

- ✅ v3.4.100 (2026-11-18): seventh export and rendering audit — non-finite numbers and invalid characters in artifacts, cross-page dedup, security-page host checks, stoken cookie domains, CDP endpoint reuse, inflight markers and external requests during resume PDF rendering are all closed (Issues #1653–#1659).
- ✅ v3.4.99 (2026-11-18): sixth subsystem audit — a missing `open` in `stop.json` and a platform `code=false` are no longer read as "not stopped / success", and automation integer budgets and wizard `pages` reject floats and booleans (Issues #1598–#1601).
- ✅ v3.4.91 (2026-11-18): fifth subsystem audit — `agent run --dry-run --resume` no longer clears the operator stop latch; drifted wizard error metadata is rejected fail-closed; MCP validates conditionally required strings, numeric bounds and array element lengths, and caps the host wait for wizard runs (Issues #1591–#1595).
- ✅ v3.4.90 (2026-11-18): fourth subsystem audit — automation scans only selected tabs with per-tab caps (Issue #1581); wizard rejects blank crawl queries like the CLI (Issue #1582); oversized lock PIDs and empty `securityId` no longer fake success or retryable states (Issue #1583, #1584); `wizard --stop` distinguishes completed runs from missing ones, and bad Hook directories are uniformly classified as local state errors (Issue #1585, #1586).
- ✅ v3.4.88 (2026-11-17): explicit parameters and schema descriptions tightened further — empty tags and no-op edits in shortlist `compare --tag ""` / `annotate` now return `INVALID_PARAM` before reading the cache (Issue #1565); the `watch run` / `crawl` / `agent crawl` schemas document mutual exclusion, required fields and empty-string rejection (Issue #1566); `agent train` takes `--dry-run` and `--live` as independent flags and rejects both at once (Issue #1568); an explicit search keyword is no longer overridden by a preset (Issue #1569); six descriptions — `clean`, `export`, `search`, `hr resume`, `resume init`, `crawl configure` — now match the implementation (Issue #1570).
- ✅ v3.4.87 (2026-11-17): explicitly provided parameters are no longer silently dropped — `agent crawl --run-id` rejects new-crawl-only `--city` / `--pages` / `--with-detail` and explicit empty values (Issue #1558); a `--hook-dir` without `screenshot-full` or with an empty value is rejected before a crawl run is created (Issue #1559); an empty `--chrome-path` is no longer normalized to the current directory and saved (Issue #1560); `watch run` now takes either a name or `--all`, never silently running everything (Issue #1561).
- ✅ v3.4.86 (2026-11-17): error classification for the crawl runtime and local concurrency — a crawl browser start failure is reported as the deterministic local `CRAWL_UNAVAILABLE` with a saved checkpoint (Issue #1553); the token refresh lock now uses an OS file lock, never deletes another holder's lock, and reports a retryable shared-wait timeout (Issue #1554); an exit that contradicts the declared locale/timezone returns `EGRESS_CONTRADICTION` (Issue #1555); a shared request-budget wait timeout is recorded as `throttle_stopped` instead of suggesting a new task (Issue #1556).
- ✅ v3.4.85 (2026-11-17): `stats` / `digest` no longer silently ignore `-o` under the default json format — they return `INVALID_PARAM` and the tool schemas state the format constraint (Issue #1546); `clean` now maps SQLite lock contention and read-only/disk errors to `CACHE_BUSY` / `LOCAL_IO_ERROR` instead of advising a database rebuild (Issue #1547); `clean --risk-lock` is no longer blocked by a corrupt cache database (Issue #1548); friend-list pagination limits are reported as non-retryable (Issue #1549); `detail` normalizes unrecognized responses to the retryable `NETWORK_ERROR` like other read-only commands (Issue #1550).
- ✅ v3.4.84 (2026-11-17): wizard crawl resume now preflights lazily — completed runs and mistyped `run_id`s are no longer asked to log in or install crawl extras first, matching CLI `crawl resume` (Issue #1540); `resume export` rejects an explicit empty `-o` with `INVALID_PARAM` and the default html/pdf output name shares the storage-layer filename sanitizer (Issues #1541 / #1542); `BROWSER_KERNEL_MISSING` and `CRAWL_UNAVAILABLE` no longer enter wizard auto-retry (Issue #1543).
- ✅ v3.4.83 (2026-11-17): config corruption now reports the dedicated `CONFIG_INVALID` code and is not auto-retried within the same run (Issue #1525); the tool contract now matches the native schema — MCP tools carry enum value domains, conditional requirements, `minLength` on required strings and CLI defaults, `ai cover-letter` / `resume-optimize` no longer silently override an explicit `--jd` when `--job-id` is also given, `agent` availability documents the adapter-key semantics, and a read-only `boss_schema` tool is added (Issues #1528–#1536).
- ✅ v3.4.82 (2026-11-17): the automation queue and scan path now share the `state.json` in-flight marker, persist state before advancing a queue row, and reopen an un-notified breaker (Issues #1514–#1517); error-contract audit — read-only commands map unrecognized responses to a retryable `NETWORK_ERROR`, `agent run` reports `CIRCUIT_BREAKER_OPEN` on a tripped breaker, and wizard no longer retries deterministic missing-contact failures (Issues #1519–#1521); risk hints split agent commands from operator guidance, the MCP read-only whitelist is completed, and agent recovery commands keep the current role (Issues #1522–#1524).
- ✅ v3.4.81 (2026-11-17): tighter filesystem boundaries for `clean` (directory symlinks skipped, partial results reported on failure) and `doctor` (exclusive temp-file write probe) (Issues #1497 #1498); AI, chat and export reject explicit empty values and unsafe filenames, with a new `--clear-api-key` (Issues #1499–#1507); SQLite writes and legacy migrations are concurrency-safe and `watch` hit writes are idempotent (Issues #1509 #1510); candidate greet/apply reserve actions before sending and automation persists in-flight markers so unknown outcomes are never resent (Issues #1508 #1511).
- ✅ v3.4.80 (2026-11-17): `batch-greet` rejects empty queries and enforces its count limit (Issues #1490 #1494); MCP subprocess timeouts are derived from argv and interrupted batches return partial results (Issues #1491 #1492); MCP action-conditional arguments are validated against an allow-list instead of being dropped (Issue #1493).
- ✅ v3.4.79 (2026-11-17): auth no longer disguises local-IO failures on token save as refresh or CDP failures (Issues #1479–#1480); wizard keeps unconfirmed write markers on interrupt and rejects empty-step checkpoints (Issues #1478 #1483); crawler cache-busy, output-dir, profile-path and hook-state validation (Issues #1477 #1481 #1482 #1484); risk-lock encoding and hostless proxy rejection (Issues #1487 #1486); recruiter chat preserves platform error codes (Issue #1485).
- ✅ v3.4.78 (2026-11-17): local-state error classification, delete ordering, shortlist batch primary-key conflicts and favorites payload drift (Issues #1464–#1468); automation restores pending rows on pre-dispatch errors and no longer masks platform-risk errors with control-lock failures (Issues #1469–#1470); empty MCP `--data-dir`, `friend_ids` lower bound, login hints and deep-envelope recursion (Issues #1471–#1474).
- ✅ v3.4.77 (2026-11-17): empty scan-login credentials, local login-state save failures, unreachable CDP, read-only navigation timeouts and chat code 37 now report their real outcome (Issues #1454–#1458); `--dry-run` no longer latches the circuit breaker (Issue #1459); `crawl resume` reports a broken hook directory as a local state failure (Issue #1460); fixture evals may run inside agent sessions and patch releases are batched.
- ✅ v3.4.76 (2026-11-17): dash-prefixed positional argv rewrite fixes (Issues #1447–#1449); invalid `operating_mode` startup crash and crawler browser UA injection (Issues #1450, #1413); contact pagination-limit message aligned with recovery guidance (Issue #1451).
- ✅ v3.4.75 (2026-11-17): CDP probe and connection-failure cleanup (Issues #1421, #1425); budget timestamp self-healing and proxy-port / chat-tab fallbacks (Issues #1422–#1424); AI config string fields and base_url validation (Issues #1428, #1431); resume template and export boundaries (Issues #1429, #1434, #1435); recruiter error-code fallback and match-field normalization (Issues #1430, #1432); model registry reserved name (Issue #1433); mark / wizard overlong digits, friendSource drift, resume init template and cross-platform open hints (Issues #1437–#1442).
- ✅ v3.4.74 (2026-11-17): crawl cookie-injection failures no longer write risk locks, resume hook/login prechecks and export-directory boundary (Issues #1405, #1408, #1409, #1412); automation queue and state fail-closed, agent crawl resume precheck and risk-lock precedence, TTY column keys (Issues #1406, #1407, #1410, #1411, #1419).
- ✅ v3.4.73 (2026-11-17): wizard status validation, platform error-code preservation, welfare-condition normalization and timeout/status-panel boundaries (Issues #1382–#1386); login risk-control envelope and doctor auth-state redaction (Issues #1390, #1393); strict JSON output, MCP numeric bounds and Rich title escaping (Issues #1391, #1392, #1399); local-write classification, CSV line endings, contact fallback and salary logging (Issues #1400–#1402, #1394).
- ✅ v3.4.72 (2026-11-17): wizard reports corrupt caches as `CACHE_DATABASE_INVALID` (Issue #1362); resume row drift and agent/ai error semantics (Issues #1366, #1369, #1370); recursion errors on deeply nested AI, platform and auth responses (Issues #1365, #1368, #1378); group budget config validation (Issue #1367); MCP response surrogates and empty tag/path boundaries (Issues #1375–#1377).
- ✅ v3.4.71 (2026-11-17): crawl pagination, export, profile-path and hook pre-check boundaries (Issues #1345–#1349); corrupted cache pages during cursor reads report `CACHE_DATABASE_INVALID` (Issue #1350); contact identity and lookup-limit semantics (Issues #1351–#1353); HTML export nulls, symlinked output paths and concurrent snapshots (Issues #1354–#1356).
- ✅ v3.4.70 (2026-11-17): search prefilter tolerates field type drift (Issue #1335); corrupt request-budget database reports a local IO error (Issue #1336); the automation queue no longer silently empties on bad statuses or non-UTF-8 bytes (Issue #1337); watch and wizard re-validate stored search parameters at run time (Issue #1338).
- ✅ v3.4.69 (2026-11-17): welfare filtering skips malformed `welfareList` elements (Issue #1329); wizard input, config and export-path boundaries are validated up front (Issue #1330); clearer wizard errors for corrupt resumes and friend-lookup limits (Issue #1331).
- ✅ v3.4.68 (2026-11-17): MCP forwards explicit empty strings verbatim (Issue #1324); crawl checkpoints gain range, enum and text validation (Issue #1325); auxiliary workflows no longer rely on `pull_request_target` (Issue #1322).
- ✅ v3.4.67 (2026-11-17): three chat-family field drifts fall back to missing (Issue #1317); search-cache element and browsers.json shape drifts fall back to unavailable (Issue #1318).
- ✅ v3.4.66 (2026-11-17): wizard `friendSource` type drift falls back to the default (Issue #1314); ROADMAP release entries are separate list items again (Issue #1312).
- ✅ v3.4.65 (2026-11-17): automation lock corruption reported as state errors and zero-dispatch conflict semantics (Issues #1304, #1307); empty stoken refresh failures (Issue #1305); strict ASCII digit parsing (Issue #1306).
- ✅ v3.4.64 (2026-11-17): lone surrogate handling (Issue #1294); out-of-range timestamps, mixed-type pipeline sorting and `--now-ts-ms 0` (Issues #1295, #1297, #1298); HTML export with non-string fields (Issue #1296).
- ✅ v3.4.63 (2026-11-16): wizard crawl actions report corrupt records, export failures and invalid profile paths as deterministic errors (Issues #1286, #1287, #1290); `OverflowError` boundaries closed (Issue #1288); `CRAWL_PROFILE_BUSY` hints include the `<run_id>` placeholder (Issue #1289).
- ✅ v3.4.62 (2026-11-16): `CRAWL_PROFILE_BUSY` no longer collapses to `stopped` in `agent crawl` and wizard paths (Issue #1274); security-page checks recognize DrissionPage `NoneElement` (Issue #1276); checkpoint restore validates `chrome_path` type (Issue #1278); risk-stopped crawl envelopes warn when the risk lock was not persisted (Issue #1281); crawl cleanup steps no longer block each other (Issue #1277); the risk lock gains a cache fallback so new processes still see the block when the primary file is unwritable (Issue #1270).
- ✅ v3.4.61 (2026-11-16): concurrent crawls sharing the profile directory now return `CRAWL_PROFILE_BUSY` without deleting a running Chrome's `SingletonLock` (Issue #1266); risk envelopes state that an unpersisted lock no longer blocks new processes (Issue #1270).
- ✅ v3.4.60 (2026-11-16): control-lock conflicts inside an `agent run` / `agent train` cycle now return `LOCAL_STATE_WRITE_FAILED` (action may have been sent; do not resend), while the dry-run and `--resume` entry points keep `AUTOMATION_BUSY` (Issue #1267).
- ✅ v3.4.59 (2026-11-16): `agent run` / `agent train` interrupted with Ctrl+C now return a `CIRCUIT_BREAKER_OPEN` envelope instead of an empty stdout, with verification-then-`--resume` guidance (Issue #1262).
- ✅ v3.4.58 (2026-11-16): `agent run --dry-run` reports that a live run would convert a leftover `executing` row to `verification-required` without opening the breaker or rewriting the queue (Issue #1257); `agent crawl` reports a corrupt local run record as `CACHE_RECORD_INVALID` and points at recreating the task (Issue #1259).
- ✅ v3.4.57 (2026-11-16): automation cycles hold a cross-process execution lock; a second executor returns `AUTOMATION_RUN_BUSY` before sending any request, and concurrent rewrites can no longer overwrite in-flight queue markers (Issue #1253).
- ✅ v3.4.56 (2026-11-16): automation control-lock contention now returns the new `AUTOMATION_BUSY` code naming the real lock file instead of misreporting `CACHE_BUSY` (Issue #1251).
- ✅ v3.4.55 (2026-11-16): review approval enqueues before marking the review item. Failed enqueues are retryable and interrupted two-step writes dedupe by `approved_review_id`, so approved actions are no longer lost (Issue #1248).
- ✅ v3.4.54 (2026-11-16): automation pending actions persist `executing` before dispatch. Interrupted actions are no longer replayed by `--resume`; the next cycle converts them to `verification-required` and opens the circuit breaker, while unsent budget stops (`request_sent=false`) still return to `pending` (Issue #1245).
- ✅ v3.4.53 (2026-11-16): the breaker `open` field only accepts booleans. Non-boolean values fail closed in `stop.json` and raise a state error in `state.json`, keeping `SafetyGuard` and `hr location` consistent (Issue #1242).
- ✅ v3.4.52 (2026-11-16): crawl stop and export state machine. Ambient control signals map to `workflow_stopped` / `timeout_stopped`, the final export happens before `completed` is persisted, export failures map to `LOCAL_IO_ERROR`, and stop / exhausted budgets only point at the read-only `crawl status` (Issue #1238).
- ✅ v3.4.51 (2026-11-16): wizard `requested_steps` empty-array semantics and MCP argv text boundary. An empty array no longer collapses to all steps, and NUL / lone surrogates are rejected with `INVALID_PARAM` before spawning the CLI (Issue #1236).
- ✅ v3.4.50 (2026-11-16): payload container drift. When `zpData` is a non-object truthy value, wizard `last_messages` continues with an empty page, `hr download-resume` no longer crashes after the file is saved, `hr jobs detail` normalizes to an empty object, and `favorites list` returns a retryable `NETWORK_ERROR` (Issue #1233).
- ✅ v3.4.49 (2026-11-16): numeric-overflow edges of local conversion. Legal large integers / `1e400` no longer turn search caches, startup config validation, automation / crawl / AI settings and local-model outputs into `INTERNAL_ERROR` or retryable `NETWORK_ERROR` (Issue #1230).
- ✅ v3.4.48 (2026-11-16): local JSON reads now handle overlong integers and deep nesting; an unreadable stop latch fails closed, and `agent stats` / `resume show` return contract error codes instead of tracebacks (Issue #1227).
- ✅ v3.4.47 (2026-11-16): parse, consistency and rendering edges of the index-cache read path. Overlong integers / deep nesting now report `INVALID_PARAM` as a missing cache, `count` always equals `len(jobs)`, a surrogate-bearing `source` becomes an empty string, and `page` / `saved_at` get sane bounds (Issue #1224).
- ✅ v3.4.46 (2026-11-16): drifted index-cache metadata no longer reaches the `index_snapshot` envelope as-is. A non-string `source` becomes an empty string, an invalid `page` becomes `None`, an invalid `count` falls back to `len(jobs)`, and a non-finite `saved_at` becomes 0; the cache is kept whenever `jobs` is usable (Issue #1221).
- ✅ v3.4.45 (2026-11-16): an explicit empty `friend_ids` array on `boss_hr_last_messages` no longer degrades into fetching the current page of candidates. The schema declares `minItems: 1`, the MCP entry point validates it and returns `INVALID_PARAM`; omitting the field still uses page mode and valid non-empty arrays are unchanged (Issue #1218).
- ✅ v3.4.44 (2026-11-16): tolerant reads for cache TTL, risk-lock timestamps and the login state before a token refresh. Bad `created_at` values in `search_cache` / `job_desc_cache` are treated as expired and deleted; oversized integers / `inf` in the risk lock's `locked_at` render as an unknown time while the lock stays effective and `raise_if_locked` keeps the risk contract; `cookies` structure is validated before refreshing the stoken (Issue #1214).
- ✅ v3.4.43 (2026-11-16): tolerant reads for local-record drift across the budget tables, `crawl_jobs`, wizard display and the risk lock. Scheduling timestamps degrade to "no history" / 0 and rows with drifted `typeof` are cleaned, so a bad cooldown no longer swallows server 429 feedback; `page_no` / `detail_done` are validated at the read boundary and return `CACHE_RECORD_INVALID` instead of an `ok:true` stopped envelope; drifted historical `jobs_seen` / `jobs` values render as missing / 0; drifted login-state `cookies` no longer mask the risk envelope (Issue #1212).
- ✅ v3.4.42 (2026-11-16): `boss ai` commands, `boss agent crawl` and the wizard AI step now validate `ai_temperature` / `ai_max_tokens` before constructing `AIService`. Bad values (strings, arrays, `bool`, negative numbers, `inf`/`nan`) used to reach the request payload verbatim and come back as a generic provider 400 / `AI_API_ERROR`; they now return `INVALID_PARAM` with a `boss ai config` repair command, the wizard step raises the same code, and `null` / missing keys still fall back to defaults (Issue #1209).
- ✅ v3.4.41 (2026-11-16): `crawl resume --background` no longer returns a retryable `NETWORK_ERROR` when the checkpoint's `updated_at` column holds non-numeric text. Timestamps share one tolerant read with status sorting and queue probing; drift degrades to 0, background resume still queues/launches, and a failed preflight restores the stop with the normalized 0.0 (Issue #1206).
- ✅ v3.4.40 (2026-11-16): MCP exposes two parameters the CLI already had. `boss_greet` gains an optional `message` (custom greeting; the platform default is used when omitted) and `boss_apply` gains an optional `lid` (the list-item access context paired with `security_id` from search results); both are not forwarded when omitted / `null`, and a free-text empty string means 'not provided' (same as `lid` in `boss_detail`).
- ✅ v3.4.39 (2026-11-16): two MCP argument-surface fixes. `boss_hr_chatmsg` no longer swallows an explicit `max_msg_id=0` (the key is forwarded and the CLI rejects it with `INVALID_PARAM`); `boss_exchange` now exposes `type` (`phone|wechat`), making WeChat exchange reachable, while the default / `phone` omits the option and an empty string reaches the CLI enum diagnostics.
- ✅ v3.4.38 (2026-11-16): numeric/type drift in local records and configuration keeps being tightened. When `crawl_runs` numeric columns hold text, `crawl status` no longer produces empty stdout with a traceback but a column-named `CACHE_RECORD_INVALID`, shares the `params` verdict with `crawl resume`, and echoes the effective budget; a string `unread` in the previous chat snapshot no longer breaks `chat --export` (compared as 0); a hand-edited array/string `ai_max_tokens` makes `ai local smoke` return `INVALID_PARAM` and recruiter auto-replies fall back to templates instead of aborting the whole automation run.
- ✅ v3.4.37 (2026-11-16): resume JSON field-type drift is now read consistently. Files where `name` is an object, `personal_info` is a string, or a `rows` element is a string no longer get contradictory verdicts (list treats them as valid, show returns the wrong types, export turns `'str' object has no attribute 'get'` into `EXPORT_FAILED`); the model read boundary validates field types, the list and by-name loading share one check, show/export return `RESUME_FILE_INVALID` naming the field, and import still returns a field-level `INVALID_PARAM`.
- ✅ v3.4.36 (2026-11-16): `wizard --stop` no longer reports a stop that already landed as `CACHE_RECORD_INVALID` when the checkpoint is corrupt (for example `params` is not valid JSON). The stop marker is written first, and when both display-read fallbacks fail the command returns a minimal record (`run_id` + `status: stopped`); `--status` still reports corruption as the display contract.
- ✅ v3.4.35 (2026-11-16): `wizard --status` and the interactive resume picker no longer mark recoverable tasks as having a corrupt checkpoint. Previously step reading + replay-marker validation and the live-crawl overlay shared one `try`, so a corrupt bound crawl record dropped the whole task into the corrupt list and suggested rebuilding; now overlay failures only affect the jobs / live_status display, while a corrupt checkpoint or replay marker is still skipped as corrupt.
- ✅ v3.4.34 (2026-11-16): MCP tools `boss_preset_add` / `boss_watch_add` / `boss_batch_greet` no longer treat an explicit empty filter string (`industry` / `scale` / `stage` / `job_type`) as 'not provided' and return `ok=true`; it is forwarded verbatim so the CLI reports the value error, while `None` and missing keys still mean 'not provided'.
- ✅ v3.4.33 (2026-11-16): when a task's checkpoint is intact but its bound inner crawl record is corrupt, `wizard --resume` is no longer rejected as `CACHE_RECORD_INVALID`; resume and the runner read control state from the checkpoint, execution results prefer the live-crawl overlay and fall back to the checkpoint when it is unreadable, and `--status` still reports corruption as the display contract.
- ✅ v3.4.32 (2026-11-16): when the cache schema drifts (a database created by an older version lacks added columns, or a migration was interrupted), commands going through `CacheStore` such as `shortlist list` / `shortlist add` no longer emit a traceback; they return a `CACHE_DATABASE_INVALID` envelope with backup-and-rebuild guidance. Lock contention remains the retryable `CACHE_BUSY`, and a `ProgrammingError` caused by our own SQL stays unwrapped.
- ✅ v3.4.31 (2026-11-16): `-o` exports of `digest`, `stats`, `chat` and `resume export` are written atomically; a failed or interrupted write keeps the previous complete export instead of leaving a truncated file, and still returns a `LOCAL_IO_ERROR` envelope.
- ✅ v3.4.30 (2026-11-16): bad `config.json` values for `role` / `platform` / `browser_source` / `cdp_url` (type) no longer block the repair entry point `boss config reset`; other commands still reject them as parameter errors, and explicit command-line overrides stay strictly validated.
- ✅ v3.4.29 (2026-11-15): `history` and the wizard candidate-detail step no longer crash on a non-object platform payload; `history` returns an empty page with unknown pagination, and the wizard detail step falls back to the job card, returning `JOB_NOT_FOUND` when neither channel yields a job.
- ✅ v3.4.28 (2026-11-15): when the checkpoint replay marker `error.replay_safe` drifts to a non-boolean type, `wizard --resume` no longer replays a write step whose outcome is unknown; `--resume` / `--status` and the run list reject it with `CACHE_RECORD_INVALID` without rewriting the checkpoint, boolean and absent markers behave as before, and `--stop` is unaffected.
- ✅ v3.4.27 (2026-11-15): `wizard --stop` supports idempotent retries, completing internal crawl stop propagation when the outer stop was already committed; repeated stops succeed without resuming or replaying business steps, while missing and completed runs remain rejected.
- ✅ v3.4.26 (2026-11-15): non-object containers in job cards, user info, recommendations and scoring preferences are handled consistently while valid field types are preserved; drifted recruiter resume expectations are treated as empty, and a confirmed contact-exchange success is no longer reported as failure because of response shape drift.
- ✅ v3.4.25 (2026-11-15): element and container drift in friend, interview and chat message lists is skipped or treated as empty, so `chat`, `pipeline`, `digest`, `chatmsg`, `chat-summary` and the matching wizard steps no longer fail with `INTERNAL_ERROR`; a drifted `zpData` in `friend_detail` refuses chat actions as a missing candidate.
- ✅ v3.4.24 (2026-11-15): `boss clean` returns a `CACHE_DATABASE_INVALID` envelope when the search cache table lacks columns (including `--dry-run`); resume parsing treats null and drifted sections as empty while still returning the rest; non-object elements in history, interview, recommendation, greet, export and contact-dedup lists are skipped instead of failing the whole command with `INTERNAL_ERROR`.
- ✅ v3.4.23 (2026-11-15): `export -o` writes a sibling temporary file and replaces atomically, so failures no longer truncate an existing export; crawl outputs update json / csv / xlsx together or not at all, XLSX strips control characters and labels tolerate non-string elements, and export failures report `LOCAL_IO_ERROR`; search cache entries with a non-object `pagination` are treated as misses.
- ✅ v3.4.22 (2026-11-15): `boss wizard --stop` persists the stop marker before forwarding it to the inner crawl run, so a corrupt workflow checkpoint or crawl result no longer blocks stopping; `--resume` settles a half-persisted write failure as `failed` with exit 1; recruiter automation queue `confidence` / `action` and nested `state.json` type drift return `AUTOMATION_STATE_INVALID`.
- ✅ v3.4.21 (2026-11-15): the background-resume parent validates checkpoint parameters after rereading under the execution lock; missing fields and type drift return `CACHE_RECORD_INVALID` before changing stop state, refreshing the handoff time or checking login state, preserving the original run and avoiding a worker launch.
- ✅ v3.4.20 (2026-11-15): crawl resume matches listener responses by request page while preserving risk and rate-limit signals from earlier pages; background preflight keeps stop requests and the queue handoff window; malformed checkpoint parameters return `CACHE_RECORD_INVALID`, cache write-lock conflicts return `CACHE_BUSY`, and a missing Hook directory is rejected before creating a run.
- ✅ v3.4.19 (2026-11-15): MCP explicit `null` arguments behave like omitted keys and required arguments report a missing parameter; release-verification failures keep a redacted stderr tail (redaction happens before truncation), so index propagation is distinguishable from a real dependency conflict.
- ✅ v3.4.18 (2026-11-15): MCP array arguments are checked element by element against `items.type`; wrong elements in tags, selectors, steps and `friend_ids` return an indexed `INVALID_PARAM` before the CLI instead of being stringified into local tags, while valid and empty arrays behave as before.
- ✅ v3.4.17 (2026-11-15): MCP positional arguments preserve queries, names, messages and identifiers that start with a hyphen; `--help` remains literal text, real options still apply, and regression coverage traverses every tool and action branch.
- ✅ v3.4.16 (2026-11-15): recovery commands in the error-code registry, `boss doctor` checks, error envelopes and crawl results retain a custom `--data-dir`; rewriting scans the original text once, so command words in directories and apostrophes within earlier words do not corrupt quoted paths; identity diagnostics without a context return generic commands, and static `boss schema` keeps generic examples.
- ✅ v3.4.15 (2026-11-15): every command in the wizard TTY recovery copy keeps a custom `--data-dir`, including `RESUME_NOT_FOUND`, the empty-resume panel and the AI-assist import hint; dynamic recovery sentences win over static labels, and a guard test catches newly added bare commands.
- ✅ v3.4.14 (2026-11-15): risk-recovery hints in `boss status` and the wizard failure panel keep a custom `--data-dir`, so the unlock command no longer targets the default directory.
- ✅ v3.4.13 (2026-11-15): the login command in the `boss status` not-logged-in hint is rendered literally, so a custom `--data-dir` containing bracketed directory names is no longer truncated.
- ✅ v3.4.12 (2026-11-15): wizard login tries Cookie / CDP first and shows kernel installation guidance only when the QR fallback reports a missing kernel; existing browser sessions are no longer blocked by the absence of the QR kernel, platform risk errors still stop immediately, and installation hints preserve bracketed interpreter paths literally.
- ✅ v3.4.11 (2026-11-15): Windows kernel-install guidance quotes interpreter paths for the target shell and uses the PowerShell call operator when needed; browser-kernel diagnostics honor `PLAYWRIGHT_BROWSERS_PATH`, including relative paths and the package-local cache, without mixing in default caches when configured explicitly.
- ✅ v3.4.10 (2026-11-14): `boss-mcp` defaults to the `boss` entry point from its own installation, so tool calls no longer all fail with `CLI_ERROR` when an MCP host launches it by absolute path without the shell `PATH`; install guidance for `CRAWL_UNAVAILABLE` and the missing-SDK `boss-mcp` message now lists the extras already present, so adding `crawl` or `mcp` with `uv tool install` no longer removes the other; the portable bundle installs the browser kernel with the interpreter that runs boss.
- ✅ v3.4.9 (2026-11-14): browser-kernel install guidance under `uv tool install` / `pipx install` now uses the same interpreter that runs boss, so envelope recovery commands, wizard copy and docs no longer print a bare command missing from PATH; `boss doctor` checks patchright by interpreter import, reports a missing kernel as `error`, and the wizard login gate blocks again when the kernel is absent.
- ✅ v3.4.8 (2026-11-14): when the default install lacks the optional MCP SDK, `boss-mcp` prints installation guidance and exits with code 1 while leaving stdout empty; when the SDK is available, the original server arguments and transports are preserved. Both entry points expose the same tool names, and bilingual troubleshooting docs cover the missing dependency.
- ✅ v3.4.7 (2026-11-14): crawl entry points check the optional `crawl` dependencies before creating a run, starting a background process or reading login state; missing dependencies return `CRAWL_UNAVAILABLE` with installation guidance instead of a success envelope and repeated resume instructions. Wizard and terminal messages follow the same contract, and saved crawl results remain available offline.
- ✅ v3.4.6 (2026-11-14): background crawls check the login state before creating a run or starting a process, returning `AUTH_REQUIRED` instead of leaving a permanently queued run; a background process that could not take over records the cause on the run, and a run queued beyond the startup window can be restarted with a background resume; `agent crawl --query` seeds the crawl browser with the login session like every other crawl entry point.
- ✅ v3.4.5 (2026-11-14): explicit background crawl resumes clear old stop requests and recover a `running` checkpoint left by an abruptly exited worker, retaining committed pages and cumulative budgets; generic HTML / JSON resume-export failures receive format-specific recovery guidance; the Agent quickstart covers crawl concurrency, and Node regression scripts use a consistent startup timeout.
- ✅ v3.4.4 (2026-11-14): workflows and crawls reject overlapping execution of the same run; write steps interrupted before result confirmation are never replayed, and blocked failures no longer suggest resume; crawl exit signals preserve resumable checkpoints; output paths validate every ancestor before platform requests; missing browser kernels, resume-export failures, and local file errors receive recovery guidance for the actual cause.
- ✅ v3.4.3 (2026-11-14): MCP cancellations during subprocess creation now retain the child checkpoint and `run_id`, and a creation failure that coincides with cancellation points at installation / `--boss-bin`; an invalid `boss_wizard` action returns `INVALID_PARAM` before the CLI instead of silently starting a new run; offline evals validate the current platform risk-stop contract; post-release install verification refreshes the target package index.
- ✅ v3.4.2 (2026-11-13): non-JSON browser write responses and unknown write outcomes in batch greetings and wizard steps no longer trigger automatic replay; envelopes consistently declare `replay_safe`. Result checks in single commands, batches and wizard steps retain the role and data directory, as do recovery hints for risk stops and exhausted browser sources. MCP enum arguments preserve explicit empty strings, and invalid subcommand selections point to help first.
- ✅ v3.4.1 (2026-11-13): MCP exports preserve explicit empty strings and the config tool respects required arguments; `CLI_ERROR` recovery distinguishes spawn failures, reads and writes; read-only tools with an action dimension and no registered write modes are treated as potential writes; `ai local status` renders configuration values literally; malformed crawl responses preserve checkpoints, and automatic wizard retries reuse the inner task and its request counters.
- ✅ v3.4.0 (2026-11-13): QR-login risk errors now carry a local redacted diagnostic (failure stage, event source, whitelisted paths — no URLs or page bodies); TTY rendering and Markdown exports escape platform-provided strings literally (markup injection plus link / image / raw-HTML syntax); crawl configuration and follow-up hints keep the data directory; the data directory and login-state / AI-key files are tightened to owner-only permissions; follow-up and recovery hints across the stats / interviews / cities / platforms / recruiter / AI / automation / resume / export / history / config / apply / favorites / recommend / search / chat / pipeline command families now keep the data directory (copying hints under a custom `--data-dir` no longer targets the wrong directory); MCP empty-note clearing and `boss_hr_jobs` write detection by argument; ~45 defect fixes covering crawl resume, pagination truncation, resume gender parsing, interview times, `--dry-run` state pollution and cached-hint reuse.
- ✅ v3.3.0 (2026-11-12): added recruiter `hr location` job-location cards (preview by default, `--yes` to confirm, local de-duplication); `hr chatmsg` / `chatmsg` / `chat-summary` / `me --section deliver` / the four recruiter list commands / `hr jobs list` / `chat --page` / `history` / `favorites list` now return pagination evidence; MCP tools cover the CLI parameters they were missing, validate input types and reject undeclared arguments; login recovery, crawl follow-ups and clean previews keep the data directory; the job-description cache is capped and `clean --all` covers the remaining tables; a batch of silent-truncation, redaction and fail-open bugs is fixed.
- ✅ v3.2.2 (2026-11-09): `ACTION_UNCONFIRMED` diagnostics now include WebSocket frames without readable text (`ws_send_without_text`) and history read-back funnel counts (`history_new_count` / `history_self_count` / `history_recipient_count`), making delivered-but-unconfirmed sends diagnosable; also added the public architecture doc, an ADR index and a command-reference table of contents, and reorganized maintainer docs and the roadmap.
- ✅ v3.2.1 (2026-11-06): recruiter replies now fill the editor before checking its state and preserve newlines in multi-line messages (community PR #728); send readiness polls with a bound and re-checks the target conversation; `ACTION_UNCONFIRMED` details now carry history read-back evidence; the release workflow verifies artifacts and the tag before publishing
- ✅ v3.2.0 (2026-11-01): `--industry` switched to platform industry codes and the `--experience` / `--salary` codes were aligned with the web filters; added the nationwide plus three city codes; fallback errors now report the non-recoverable `INTERNAL_ERROR`; `login --cookie-source` failures explain what to do next (breaking change: industry codes)
- ✅ v3.1.0 (2026-10-30): added `--browser-source httpx-only` (opens no browser by construction), a shared httpx / Chromium egress proxy, page token identity capture and egress-region probing, the `boss doctor` request-delay check, search `job_url`, and recruiter `hr whoami`
- ✅ v3.0.1 (2026-10-23): the recruiter online-resume endpoint going away now returns `ENDPOINT_DEPRECATED` with a tracking issue in `details.tracking_issue`; CDP read-back also scans Vue instances inside the popup and the `hr resume` request parameters follow the current endpoint
- ✅ v3.0.0 (2026-10-02): removed the Browser Bridge and the Zhilian platform, making BOSS Zhipin the only registered platform (the Platform abstraction stays); the browser channel order is now CDP → headless (breaking change)
- ✅ v2.0.1 (2026-09-29): `boss chat` exposes a cross-request stable `uid`; `chatmsg` / `chat-summary` / `mark` / `exchange` plus snapshots and exports key on `uid`, so rotating `securityId` values no longer break contact lookups
- ✅ v2.0.0 (2026-09-15): exposed the bounded `--browser-source` policy across CLI / config / schema / MCP / wizard; added `login --force`, read-only validation of reused CDP login state, and cURL credential import; added recruiter recommendations plus resume attachment acceptance/download; unified immediate-stop semantics for account and environment risk; removed the unfinished 51job (`qiancheng`) placeholder platform and Atlas promotion/provider integration (breaking change)
- ✅ v1.20.0 (2026-09-03): adapted to the mcp 2.x Server API (dependency now `mcp>=2.1.0,<3.0.0`; the MCP wire format is unchanged), fixed every httpx command failing when a SOCKS system proxy is set, collapsed browser-channel selection into a single policy-table-driven dispatch point (prerequisite for the #387 seam), made `boss ai config` echo the resolved endpoint, and wrote down the AI provider admission and removal rules
- ✅ v1.19.1 (2026-08-27): fixed fresh installs resolving to mcp 2.x, which made `boss-mcp` crash on import (dependency now capped at `<2.0.0`), and added a `fresh_install` CI gate that deliberately bypasses `uv.lock`
- ✅ v1.19.0 (2026-08-27): fixed the never-registered MCP `tools/list` (the MCP entry point was unusable for every host since v1.18.0) and added protocol-level plus CI gates, opened every implemented capability under assisted / research, unified the terminal-only `boss wizard` into a single interactive window, and split envelope `hints` into agent / operator channels
- ✅ v1.18.0 (2026-07-29): usable Docker / Compose image with CI build gate, MCP schema contract fixes and `mcp_server` split, offline evals in P0, pinned ruff rules, and dependency refresh (rich 15)
- ✅ v1.17.0 (2026-07-27): `boss favorites list/sync` for syncing saved jobs, the restricted Research Mode resumable crawl workflow, and internship job-type fields plus the internship filter mapping fix
- ✅ v1.16.0 (2026-07-17): explicit `operating_mode` two-mode contract (`assisted` / `research`) and the compliance guardrail rebuilt as an immutable capability policy registry, with CLI, schema, and MCP filtering all derived from one source of truth
- ✅ v1.15.0 (2026-07-14): `boss ai cover-letter` drafts, removal of dead config keys and dead code, and hardened Zhilian page host validation (exact hostname matching)
- ✅ v1.14.0 (2026-06-25): local shortlist tags / notes / offline comparison, `ai fit` / `ai suggest-keywords` / `ai resume-optimize`, the MCP-first repositioning, and search `match_score`
- ✅ v1.13.x (2026-06-11 – 06-16): platform capability-status semantics, complete login error codes, local caching for welfare job descriptions, and the bilingual README rebuilt as a navigation hub; the Agent Skill moved to the standalone boss-skill repo (breaking change)
- ✅ v1.12.0 (2026-06-09): MCP stdio / SSE / HTTP streaming transports, `boss_export`, and the 51job (`qiancheng`) placeholder adapter
- ✅ v1.11.0 (2026-04-23): recruiter mode (`--role recruiter`) with the full recruiter CLI command group, the dual-channel `BossRecruiterClient`, and the `RecruiterPlatform` abstraction
- ✅ v1.10.x (2026-04-21): the Platform abstraction landing — ABC plus registry plus the global `--platform` option, with all 20 commands migrated so nothing under `commands/` references `BossClient` directly
- ✅ v1.9.x (2026-04-20): full mypy strict-mode rollout (66/66 business modules), the Python embedding API, and `py.typed` type exports
- ✅ v1.8.x (2026-04-19 – 04-20): AI communication and interview expansion (`ai interview-prep` / `ai chat-coach`), Cursor / Windsurf integration, and the English contribution guide
- ✅ v1.7.0 (2026-04-17): draft chat replies and application funnel analytics

Full release history lives in [CHANGELOG.md](CHANGELOG.md).

## ✅ Near term (completed)

### Data visualization

- [x] `boss stats --format html` outputs an interactive funnel report (v1.7.1)
- [x] `boss digest --format md` can be pasted directly into email or Feishu workflows (v1.8.1)
- [x] codecov badge integrated into the README (v1.7.1)

### Agent integration

- [x] MCP server supports HTTP streaming, SSE, and stdio transports (2026-04-27, PR #160)
- [x] host-specific integration examples for Codex, Cursor, and Windsurf (v1.8.1, `docs/integrations/` now fully covered)
- [x] OpenAI Functions export via `boss schema --format openai-tools` (v1.7.1)

### AI capabilities

- [x] `boss ai chat-coach` - communication guidance derived from chat history (v1.8.0)
- [x] `boss ai interview-prep` - mock interview generation based on the JD (v1.8.0)
- [x] support for current Claude 4.7 / GPT-5 generation models (v1.8.2, providers extended to openrouter, qwen, zhipu, and siliconflow)

## 🔮 Mid term (v2.x–v3.x)

### Governance and compliance

- [x] default low-risk assistance mode (historical; superseded by the 2026-08 open-capability design): ADR 0001 once blocked sensitive commands by default and handed them back to the official platform; today `assisted` / `research` have identical access to implemented capabilities, and the real boundaries are platform risk control and bounded long-running workflows
- [x] explicit `operating_mode` two-mode contract (historical; v1.16.0 / ADR 0002, superseded by the 2026-08 open-capability design): the two mode names are kept only for configuration compatibility, with identical access and no mode-level `COMPLIANCE_BLOCKED` or schema / MCP mode filtering
- [x] restricted Research Mode collection: fixed request / detail / wall-clock / retry budgets, SQLite checkpointing, and a stop switch (v1.17.0)

### Architecture evolution

- [x] full mypy strict-mode rollout - **100% complete** (66/66 business modules now enforce `disallow_untyped_defs + disallow_any_generics + warn_return_any`, v1.9.1)
- [x] exported type signatures in `stubs/` for downstream IDE consumers (v1.8.6, including `py.typed`, canonical `__all__`, and 16 contract tests)
- [x] adapt to the mcp 2.x Server API (Issue #398): mcp 2.0 removed the `@server.list_tools()` and `@server.call_tool()` decorators in favour of `add_request_handler(method, params_type, handler)`, and changed handler signatures and return types along with it (`(ctx, params)` → `ListToolsResult` / `CallToolResult`). Migrated to 2.x with the dependency now at `mcp>=2.1.0,<3.0.0`; the SSE and streamable-HTTP transports are kept as-is (replacing them is a separate decision). The handler-registration guard was rewritten: on 1.x it reverse-derived the SDK's decorator factories, on 2.x it AST-scans `mcp_server` for `add_request_handler` method literals and asks the runtime registry. **The upper bound stays** — last time an unbounded declaration meant every fresh install resolved to the new major and crashed, while CI, pinned to the old one, never saw it.
- [x] remove the Browser Bridge daemon, Chrome extension, and optional dependency (v3.0.0); retain CDP / headless browser channels and discontinue Bridge protocol upgrade plans

### Ecosystem expansion

- [ ] Web UI (React + Tailwind) for non-agent users (not scheduled)
- [ ] Multi-platform support: the Platform abstraction shipped (Week 1a-1c); Lagou / Liepin API research is complete (Issue #90 closed, [docs/research/platforms/](docs/research/platforms/)) and neither is pursued; the Zhilian adapter (candidate side + recruiter agent automation) was removed in v3.0.0, so BOSS Zhipin is the only registered platform.
  - [x] Week 1a: Platform ABC skeleton + `BossPlatform` adapter (#129, zero behavior change)
  - [x] Week 1b: global `--platform` CLI option + `get_platform_instance` helper + schema exposure of `current_platform`
  - [x] Week 1c: command-layer migration to the Platform interface (**20 commands**: `greet`, `apply`, `batch-greet`, `interviews`, `detail`, `show`, `me`, `recommend`, `chat`, `chatmsg`, `mark`, `exchange`, `pipeline`, `digest`, `search`, `export`, `chat_summary`, `history`, `status`, `watch`)

### Community building

- [ ] richer Chinese and English demo assets and launch materials (the repo already ships `demo/demo-zh.gif` / `demo/demo-en.gif` plus the matching `demo/demo-zh.tape` / `demo/demo-en.tape` terminal demos)
- [x] listed in [awesome-mcp-servers](https://github.com/punkpeye/awesome-mcp-servers) (PR #4992, merged 2026-04-26)
- [x] [awesome-agents](https://github.com/kyrolabs/awesome-agents) PR #423 resolved — closed by a bot with no review, and the same section shows a pattern of silent closures, so the conclusion is to not resubmit for now (see `docs/marketing/awesome-submissions.md`)
- [ ] decide later whether to pursue [awesome-claude-code](https://github.com/hesreallyhim/awesome-claude-code) (that repo accepts Web UI issue forms only and forbids the gh CLI)
- [x] English contribution guide (`CONTRIBUTING.en.md`, v1.8.3)

## Long-term vision

**Make AI agents feel like real job-search copilots**, not just tool-call wrappers:

- agents should autonomously complete the full loop from search to screening to greeting to follow-up to interview prep
- users should only need to describe a target, such as "find remote Python roles above 30K", and let the agent execute the workflow
- all data should remain local-first, with privacy and compliance treated as primary constraints

## How to contribute

1. Pick up an item labeled `good first issue` or `help wanted`
2. Open an issue when you want to discuss a direction or design before implementation
3. Send a PR directly for bugs or documentation fixes
4. Non-code help is also useful: test reports, usage feedback, and translations

See [CONTRIBUTING.en.md](CONTRIBUTING.en.md).

---

> The roadmap is a living document and should be updated alongside each minor release.
