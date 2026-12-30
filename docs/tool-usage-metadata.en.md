# Tool Usage Metadata

English | [简体中文](tool-usage-metadata.md)

This document describes the optional `usage` metadata in the MCP tool catalog: guidance that helps a host agent decide "does this tool fit the current task" beyond name and description. The mechanism follows open-vetta's `docs/agent/tool-routing-evaluation.md` (paired tool-routing evaluation).

## Why

`boss schema` and MCP `tools/list` describe a tool's **capability** (what it is called, what it accepts). Agents pick the wrong tool not because they lack capability knowledge, but because they lack **boundaries** — "should this read-only query also trigger a write?", "does this suggestion tool modify my resume?", "may I switch channels after a risk stop?". `usage` publishes those boundaries together with the tool.

## Fields

`usage` is an optional dictionary; all four keys are optional and rendered in a fixed order (source of truth: `src/boss_agent_cli/schema/usage_metadata.py`):

| Key | Label | Meaning |
|---|---|---|
| `target` | 适用范围 | The tool's role in the task (especially whether it is a write) |
| `use_when` | 何时使用 | When this tool should be chosen |
| `avoid_when` | 何时避免 | When it should not be used, and which path to take instead |
| `alternatives` | 替代方案 | Neighboring confusable tools and their division of labor |

## Serialization contract

- **Purely additive**: tools without registered `usage` (all but 14 of the current 92 tools) keep byte-identical descriptions, parameter schemas, tool counts, seven-key envelopes, and `schema_version`.
- **Append position**: for registered tools, one line `工具选择指引：【适用范围】…；【何时使用】…；【何时避免】…；【替代方案】…。` is appended to the end of the description, after the availability note (`[可用性: ...]`).
- **One source for four tool-list surfaces**: the three tool-format exports (`openai-tools` / `anthropic-tools` / `mcp-tools`) and runtime MCP `tools/list` share one catalog; registered tools carry identical guidance on these four tool-list surfaces, with the guard test checking the exact guidance section appears once per format. OpenAI / Anthropic exports may append parameter-constraint notes after it.
- **Native schema does not carry this batch of guidance**: native schema continues to describe the CLI command catalog and only embeds crawl tools; this batch of registered guidance is absent from native schema. The three tool-format exports and runtime `tools/list` append guidance to registered tool descriptions without adding a top-level `usage` field.

## Coverage

Only high-value "confusable pairs" are registered; full coverage is not a goal. Currently 14 tools:

| Tool | Confusable pair |
|---|---|
| `boss_search` | read-only query vs greet / apply writes |
| `boss_greet` | approved write vs inspecting details first |
| `boss_apply` | apply write vs read-only inspection; local records/reservations prevent repeats, and unknown outcomes must be checked first |
| `boss_batch_greet` | batch writes vs preview (`dry_run`) and single greet |
| `boss_hr_collect` | approval-required collect write vs read-only recommendation list |
| `boss_hr_greet` | approval-required first-contact write vs read-only recommendation cards |
| `boss_wizard` | run / resume / stop write state vs read-only status; no self-resume after a risk stop |
| `boss_ai_suggest` | record-only suggestions vs actually rewriting the resume |
| `boss_hr_location` | approval-required location-card write vs read-only chat verification; no resend when unknown |
| `boss_clean` | targeted pending-claims cleanup vs high-risk `all=true` deletion of deduplication records |
| `boss_agent_run` | default dry_run preview vs explicit live; `resume` only for operator-confirmed recovery |
| `boss_resume_delete` | irreversible local resume deletion vs read-only list/show |
| `boss_hr_accept_resume` | approval-required accept-resume write vs read-only message verification and received-attachment download |
| `boss_hr_request_resume` | platform write request vs read-only chat or viewing an existing online resume (may consume view quota); no automatic retry when unknown |

When adding entries, tool names referenced in `alternatives` must exist (`tests/test_tool_usage_metadata.py` verifies this), and guidance must match `docs/capability-matrix.en.md` and actual command behavior — no guessing.

## Relationship to paired eval scenarios

`usage` is the **guidance published to hosts**; scenarios 9–12 of `evals/scenarios.json` are **regression evidence for adjacent tool-selection boundaries**: scenarios 9–10 separate read-only stats/crawl status from writes/resume, 11 covers the collect tool's read-only recommendation list vs the approval-gated `boss_hr_collect` write (the unapproved confirmation gate is scenario 8), and 12 directly covers `boss_ai_suggest` without disk writes. They remain independent — guidance is advice; the eval asserts envelope evidence.

## Honesty statement

The `usage` metadata is not a runtime keyword rule; the CLI never intercepts or rewrites calls based on it. Its “operator has authorized” text is host-side selection guidance; the tool does not verify approval at runtime. Paired eval scenarios cannot prove a live agent follows the guidance. Actual host-agent selection quality depends on the host implementation and run configuration; conclusions about misinvocation require the run configuration and failure traces, evaluated separately.
