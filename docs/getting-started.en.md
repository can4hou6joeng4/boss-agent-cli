# Getting Started

This page keeps only the shortest verifiable path. See [README.en.md](../README.en.md) for the full feature overview and [agent-quickstart.en.md](agent-quickstart.en.md) for agent integration.

## 1. Install

```bash
uv tool install boss-agent-cli
# Install the browser core only when needed: boss doctor prints a runnable
# install command when the kernel is missing
boss doctor
```

Source checkout:

```bash
git clone https://github.com/can4hou6joeng4/boss-agent-cli.git
cd boss-agent-cli
uv sync --all-extras
uv run patchright install chromium
```

## 2. Environment preflight (includes one site probe by default)

```bash
boss doctor
boss status
boss schema --format native
```

Expected behavior:

- `boss doctor` returns `ok:true` or an `ok:false` envelope with a clear `recovery_action`.
- `boss status` reports whether the current login state is usable.
- `boss schema --format native` returns the JSON envelope that describes CLI capabilities.

People can run `boss` or `boss wizard` for the role/platform/goal wizard. Non-TTY and agent calls use structured input and never wait for prompts:

```bash
boss --json wizard --input-json '{"role":"candidate","platform":"zhipin","goal":"shortlist","inputs":{}}'
boss --json wizard --status <run_id>
```

### Reuse the session in your everyday Chrome

If you are signed in to BOSS Zhipin in your regular Chrome browser, you can import that session from an interactive terminal. Running the import with `--json` or without a TTY returns `INVALID_PARAM` before connecting.

1. In your own Chrome (144 or later), open `chrome://inspect/#remote-debugging` and enable remote debugging. Keep one signed-in BOSS Zhipin job list tab open.
2. Run `boss login --existing-chrome --chrome-cdp-url "<WebSocket address>"` with that browser's local WebSocket address. Use `ws://127.0.0.1:<port>/devtools/browser`, optionally with a browser ID after the path, the IPv6 loopback address `[::1]`, or the literal `localhost` (normalized to `127.0.0.1`). You can look up the port and path in `DevToolsActivePort` in that browser's user data directory. The CLI requires an explicit loopback address and stops if the handshake redirects. From the repository, use the `uv run --locked boss` entry point.
3. Confirm the connection in the terminal. If Chrome shows a debugging connection prompt, select **Allow** for this connection. When the terminal asks, refresh the original BOSS tab or open your own résumé in that tab.
4. Run `boss status` to check the saved session. The CLI waits for the tab's own authentication response and encrypts the verified credentials locally.

The import stops on a platform risk signal and leaves your original Chrome window and tab open. The `--keep-open-on-risk` option applies only to QR login windows opened by the CLI. See [login troubleshooting](troubleshooting.en.md#login-issues).

## 3. First platform command

After login, verify the platform path with search and detail before continuing to application, messaging, or recruiter workflows.

```bash
boss search "Golang" --city 广州 --welfare "双休"
boss detail <security_id>
```

`security_id` comes from the `search` JSON response. Redact it in issues. Never paste real `security_id`, cookies, tokens, phone numbers, WeChat IDs, names, or company-private information.

## 4. JSON envelope contract

Agent-readable stdout should be one JSON envelope:

```json
{
	"ok": true,
	"schema_version": "2.0",
	"command": "schema",
	"data": {},
	"pagination": null,
	"error": null,
	"hints": null
}
```

Failure output:

```json
{
	"ok": false,
	"schema_version": "2.0",
	"command": "status",
	"data": null,
	"pagination": null,
	"error": {
		"code": "AUTH_REQUIRED",
		"message": "Not logged in",
		"recoverable": true,
		"recovery_action": "boss login"
	},
	"hints": null
}
```

## 5. Developer verification

Run the same verification matrix before and after code changes:

```bash
uv run pytest tests/ -q
uv run ruff check src/ tests/
uv run mypy src/boss_agent_cli
uv run boss --help
uv run boss schema --format native
```

For documentation-only changes, run at least:

```bash
uv run pytest tests/test_agent_docs.py tests/test_open_source_docs.py -q
git diff --check
```

## 6. Before filing an issue

Bug reports should include:

- `boss --version`
- Python version
- Operating system
- Platform: `zhipin`
- Role: `candidate` or `recruiter`
- Full redacted JSON envelope
- Redacted `boss doctor` output

For upstream platform drift, login failures, risk control, Cookie/CDP, or browser automation issues, read [platform-risk.en.md](platform-risk.en.md).
