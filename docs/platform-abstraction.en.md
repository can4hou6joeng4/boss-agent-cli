# Platform Abstraction Design and Migration SOP

> This document captures the reusable playbook distilled from Issue #129 Week 1. Use it when onboarding a new platform such as Lagou, Liepin, or any future recruitment source, or when repeating a similar refactor.

## Why the platform abstraction exists

**Core problem**: the original implementation had 30+ commands directly calling `with BossClient(...) as client:`. That implicit dependency made the cost of adding a second recruitment platform explode, because every new platform would have to re-implement request wiring across the full command surface.

**Chosen abstraction boundary**: promote the idea of a "platform" to a first-class abstraction, instead of abstracting by API endpoint or auth flow. That keeps protocol differences such as response envelopes, error codes, and encryption fully encapsulated inside each platform implementation.

## Platform ABC contract

### 1. Basic metadata

```python
name: str            # "zhipin" / ...
display_name: str    # "BOSS Zhipin" / ...
base_url: str
```

### 2. Response-envelope adapters

Every platform must implement:

```python
def is_success(self, response: dict) -> bool
def unwrap_data(self, response: dict) -> Any
def parse_error(self, response: dict) -> tuple[str, str]  # (normalized error code, raw message)
```

Examples of platform-specific differences:
- BOSS Zhipin: `code == 0` means success and the payload lives under `zpData`
- Other platforms may use a different success code and payload key (for example `code == 200` + `data`); keep such differences inside the platform implementation
- Raw platform errors are normalized into shared enums such as `AUTH_EXPIRED`, `RATE_LIMITED`, `ACCOUNT_RISK`, `TOKEN_REFRESH_FAILED`, `ENVIRONMENT_RISK`, and `UNKNOWN`

### 3. P0 read-only capabilities

These abstract methods are mandatory:

```python
@abstractmethod
def search_jobs(self, query: str, **filters: Any) -> dict
@abstractmethod
def job_detail(self, job_id: str) -> dict
@abstractmethod
def recommend_jobs(self, page: int = 1) -> dict
@abstractmethod
def user_info(self) -> dict
```

### 4. P0+ / P1 / P2 capability tiers

These default to `NotImplementedError` in the base class:

```python
# P0+: resume, application, history, interview, and chat read APIs
def resume_baseinfo(self) -> dict
def resume_expect(self) -> dict
def deliver_list(self, page: int = 1) -> dict
def job_card(self, security_id: str, lid: str = "") -> dict
def interview_data(self) -> dict
def job_history(self, page: int = 1) -> dict
def chat_history(self, gid: str, security_id: str, page: int = 1, count: int = 20) -> dict
def friend_label(self, friend_id: str, label_id: int, friend_source: int = 0, remove: bool = False) -> dict
def exchange_contact(self, security_id: str, uid: str, friend_name: str, exchange_type: int = 1) -> dict

# P1: write operations
def greet(self, security_id: str, job_id: str, message: str = "") -> dict
def apply(self, security_id: str, job_id: str, lid: str = "") -> dict

# P2: conversation workflows
def friend_list(self, page: int = 1) -> dict
```

### 5. Resource lifecycle

```python
def close(self) -> None                      # delegate to the underlying client.close()
def __enter__(self) -> "Platform": ...
def __exit__(self, ...) -> None: ...
```

## Command migration template

**Key idea**: move the command layer from "use BossClient directly" to "call through the Platform abstraction", so command code no longer needs to know which platform it is talking to.

### Before

```python
from boss_agent_cli.api.client import BossClient

def cmd(ctx):
    data_dir = ctx.obj["data_dir"]
    logger = ctx.obj["logger"]
    delay = ctx.obj["delay"]
    cdp_url = ctx.obj.get("cdp_url")

    auth = AuthManager(data_dir, logger=logger)
    with BossClient(auth, delay=delay, cdp_url=cdp_url) as client:
        result = client.search_jobs("Python", city="Guangzhou")
```

### After

```python
from boss_agent_cli.commands._platform import get_platform_instance

def cmd(ctx):
    data_dir = ctx.obj["data_dir"]
    logger = ctx.obj["logger"]

    auth = AuthManager(data_dir, logger=logger)
    with get_platform_instance(ctx, auth) as platform:
        result = platform.search_jobs("Python", city="Guangzhou")
```

**Net gain**: remove 3 lines of boilerplate (`delay`, `cdp_url`, and direct `BossClient` construction) while keeping the command call site stable.

## Test mocking rule

### Before

```python
@patch("boss_agent_cli.commands.X.BossClient")
def test_something(mock_client_cls):
    mock_client = _ctx_mock(mock_client_cls)
    mock_client.search_jobs.return_value = {...}
```

### After

```python
@patch("boss_agent_cli.commands.X.get_platform_instance")
def test_something(mock_get_platform):
    mock_platform = _ctx_mock(mock_get_platform)
    mock_platform.search_jobs.return_value = {...}
```

**Why**: patch the imported alias inside the command module, not the original source module. The patch target follows the command module's import path.

### Batch replacement helper

```bash
for cmd in greet apply detail me recommend ...; do
  sed -i '' "s/boss_agent_cli.commands.$cmd.BossClient/boss_agent_cli.commands.$cmd.get_platform_instance/g" tests/*.py
done
```

## SOP for onboarding a new platform

### Step 1: research note

Start with the [platform adapter research template](research/platforms/README.md).
Each `docs/research/platforms/<name>.md` note must cover platform scope,
authentication, read-only capabilities, restricted capabilities, forbidden
capabilities, endpoint and field evidence, risk rating, test samples, and
acceptance commands. Older seven-part research notes, such as
[lagou.md](research/platforms/lagou.md), may keep their original structure, but
they must include a "统一适配器评估" section before the platform can enter the
implementation queue.

Third-party scraper, stealth, response-interception, auto-scroll collection, and
bulk-outreach examples are risk signals only. Do not copy them into the main
`Platform` implementation path. If the research cannot prove P0 read-only
capabilities, field mapping, redacted samples, and a low-risk boundary, keep the
platform as a risk placeholder instead of registering a stub.

### Step 2: register a stub

```python
# src/boss_agent_cli/platforms/<name>.py
class MyPlatform(Platform):
    name = "myname"
    display_name = "My Platform"
    base_url = "https://..."

    def is_success(self, r): ...
    def unwrap_data(self, r): ...
    def parse_error(self, r): ...

    # P0 / P1 / P2 methods all raise NotImplementedError("Planned for Week 2")
```

### Step 3: add it to `platforms/__init__.py`

```python
_REGISTRY: dict[str, type[Platform]] = {
    "zhipin": BossPlatform,
    "myname": MyPlatform,
}
```

### Step 3.5: wire up client construction in `platforms/factory.py`

`_REGISTRY` only decides the *platform class*; the internal client is constructed
in `platforms/factory.py`, and the two are **independent gates**. The factory
only returns a matching client for platforms whose construction is already wired
up (`_CANDIDATE_CLIENT_PLATFORMS` / `_RECRUITER_CLIENT_PLATFORMS`); a platform
that is registered in `_REGISTRY` but not wired up raises an explicit
`NotImplementedError` when instantiated, instead of silently receiving zhipin's
`BossClient` (Issue #3631). When onboarding a new platform:

1. Add a client-construction branch for the platform name in
   `factory._build_client` / `build_recruiter_platform_instance` (or fold the
   client factories into the registry — pick one and keep both sides aligned);
2. Add the platform name to `_CANDIDATE_CLIENT_PLATFORMS` (and to
   `_RECRUITER_CLIENT_PLATFORMS` on the recruiter side as well);
3. Platforms without a browser channel need no extra handling: non-auto sources
   already raise `BrowserSourceUnsupported` (→ `NOT_SUPPORTED`) via the existing
   guard.

### Step 4: contract tests in `tests/test_<name>_stub.py`

Cover:
- platform registry validation
- basic metadata
- response-envelope adaptation
- stub behavior for each abstract method
- CLI integration, such as `boss --platform <name> schema`

### Step 5: real implementation rollout

- Start with P0: `search`, `detail`, `recommend`, `user_info`
- Then P1: `greet`, `apply`, if the platform needs them
- Finally P2: conversation workflows as an optional later stage

## Contract invariants

These are breaking-change red lines for the platform abstraction:

1. Keep the base-class signature `__init__(client: Any)` unchanged. Subclasses may narrow types but cannot add required parameters.
2. Keep abstract-method signatures stable. Add new methods if needed, but do not mutate existing signatures.
3. Error-code normalization must stay aligned with the shared error enums documented in `CLAUDE.md`.
4. Preserve `with`-context semantics: `__exit__` must call `close()`.
5. Python embedding exports must remain available through `from boss_agent_cli import ...` for `Platform`, `BossPlatform`, `get_platform`, and `list_platforms`.

## References

- [Issue #129 - Week 1 design and implementation](https://github.com/can4hou6joeng4/boss-agent-cli/issues/129)
- [Issue #90 - Multi-platform API research](https://github.com/can4hou6joeng4/boss-agent-cli/issues/90)
- PR #131 / #132 / #133 / #134 / #135 / #136 / #137 / #138 / #139 / #141 - the full Week 1 PR set
