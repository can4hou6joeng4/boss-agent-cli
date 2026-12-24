# User-Facing Copy Guidelines

<!-- copy-guidelines:v1 -->

User-facing copy covers `error.message`, `error.recovery_action`, `hints.next_actions`, and `hints.operator_actions` in the envelope, plus command help and user documentation. These are the first thing a host agent or a human reads about this tool. This document only agrees on how such copy is worded; it does not change any command's runtime behavior.

<!-- copy-guidelines:section principle -->
## 1) Principle: results first, implementation underneath

In one sentence: a user knowing a noun does not mean the user knows the implementation.

- Results first: say what the user gets or what to do now before the reason. The first sentence should tell the user the next step.
- Implementation underneath: implementation-level nouns (library names, file formats, internal mechanics) belong only in the changelog, ADRs, and `docs/maintainer/`; the user layer replaces them with a result or a product-level noun.
- Noun tiers: product-level nouns are known to users and point at a capability — keep them; implementation-level nouns are unnecessary for users and point at internal mechanics — replace them with a result or move them down.

Test: if replacing a word with its "result" or a "product-level substitute" still leaves the user able to act, replace it; if it carries a constraint the user must know (such as "the action may already have taken effect, do not retry automatically"), keep the constraint and drop the mechanics.

<!-- copy-guidelines:section vocabulary -->
## 2) Vocabulary tiers

The table below is distilled from this repository's real copy. The left column lists implementation-level words that should only appear in the changelog, ADRs, and `docs/maintainer/`; the middle column is how the user-visible layer (envelope message / recovery_action / hints) words them instead; the right column explains.

| Implementation-level word (move down) | User-visible wording | Notes |
| --- | --- | --- |
| `patchright` | browser kernel | The user only needs to know the kernel is missing; the install command belongs in recovery_action |
| `DrissionPage` | crawl environment | Whether the crawl dependency is ready, without exposing the library name |
| `CDP` / Chrome debug port | signed-in browser session | When the channel must be mentioned, degrade to "browser session" and keep the mechanics in details |
| `SQLite` / `cache/boss_agent.db` | local cache | File paths belong in hints.operator_actions or error.details |
| `.control-lock.sqlite3` / `SingletonLock` | local lock | Internal lock-file names are meaningless to an agent |
| `headless` / `stdio` / subprocess | (move down, never in the user layer) | Implementation detail, documented only for maintainers |
| `Fernet` / `WAL` | (move down, never in the user layer) | Same class of implementation-level word; the user layer never needs it |

Product-level nouns to keep (examples, not exhaustive): `MCP`, `AI`, `BOSS Zhipin`, shortlist, resume, application, greeting, `workflow`, `run_id`, `checkpoint`. Users already know these words or they point at a capability; replacing them only raises comprehension cost.

<!-- copy-guidelines:section envelope -->
## 3) Envelope wording rules

- `error.message`: one sentence about the result, no pile of implementation detail. For a write with an unknown outcome, say "the action may already have taken effect", then the verification action, then "do not retry automatically".
- `error.recovery_action`: shallow action plus result orientation. Give an executable command when you can (pointing at refreshing the result or checking the record), or a verification entry point; never internal mechanics, never guidance toward unbounded retry.
- `hints.next_actions`: directly executable commands only, one at a time; this is the host agent's execution channel. Do not stuff natural language or implementation explanations in here.
- `hints.operator_actions`: natural-language guidance for humans; a TTY renders only this one. Put mechanism explanations and path details here, not in next_actions.
- Degrade implementation-level words: avoid implementation-level words in message / recovery_action, degrade them to a result or a product-level noun; when one must stay, put it in operator_actions or error.details.

<!-- copy-guidelines:section examples -->
## 4) Positive and negative examples

All of the following are rewritten from this repository's real copy, for contrast, and do not change the registry's actual values.

Positive examples:

```text
ACTION_UNCONFIRMED.message
The action may already have taken effect: check the platform record with boss chat first, do not retry automatically
→ Results first, a shallow verification action, no implementation-level word.

CONTACT_NOT_FOUND.recovery_action
boss chat
→ A single executable command pointing at the entry that refreshes the result, without explaining the internal channel.

ALREADY_GREETED.recovery_action
This recruiter has already been greeted: check the conversation with boss chat, or search for another batch with boss search <keyword>
→ A deterministic result gives a follow-up path rather than a dead end.

ENVIRONMENT_RISK.message
The access environment looks abnormal
→ Result-level wording, without implementation-level channel or anti-detection detail.
```

Negative examples (and how to rewrite them):

```text
CRAWL_UNAVAILABLE.message (original)
The DrissionPage crawl runtime or Hook injection is unavailable
→ Problem: it pushes implementation-level words (DrissionPage, Hook) at the user.
→ Rewrite: the crawl environment is not ready yet; install the crawl component and run the command again.

BROWSER_KERNEL_MISSING.message (original)
The patchright browser kernel is missing or does not match the required revision
→ Problem: patchright is an implementation-level library name.
→ Rewrite: the browser kernel is missing or the version does not match (see the recovery action for the install command).

CACHE_DATABASE_INVALID.message (original)
The local cache database is corrupt or is not a SQLite file
→ Problem: SQLite is implementation-level, and the file path is meaningless to an agent.
→ Rewrite: the local cache is corrupt and needs rebuilding; put the path detail in hints.operator_actions.

(Compliance counter-example)
On a risk hit, suggest "switch channel and retry" with a bypass
→ Problem: it both pushes implementation-level words and guides a platform risk-control bypass.
→ Rewrite: stop automated access and handle it manually on the official site; let the user resume explicitly.
```

<!-- copy-guidelines:section related -->
## 5) Further reading

- [Agent output conventions (attention budget)](agent-quickstart.en.md): the quickstart section agrees on how much content an envelope carries; this document then agrees on how to word it.
- [Error code registry](../src/boss_agent_cli/schema/error_codes.py): the single source of truth for `message` and `recovery_action`; change the copy and this together.
- [Platform risk boundary](platform-risk.en.md): risk-related copy must follow the stop-and-explicitly-resume semantics, and must never guide a bypass of platform controls.
