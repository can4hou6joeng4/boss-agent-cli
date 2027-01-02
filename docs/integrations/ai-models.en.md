# Recommended AI Models and Providers

The `boss ai` command group speaks an OpenAI-compatible protocol. This guide summarizes the recommended provider entry points and configuration examples for popular model families, so you can pick the latest or most practical option for your workflow. Updated on 2026-12-24.

## Supported providers

| Provider | Default `base_url` | Model coverage |
|----------|--------------------|----------------|
| `openai` | `https://api.openai.com/v1` | GPT-5, GPT-4.1, GPT-4o, and the o4 family |
| `deepseek` | `https://api.deepseek.com/v1` | DeepSeek-V3 and DeepSeek-R1 |
| `moonshot` | `https://api.moonshot.cn/v1` | Kimi K2 |
| `openrouter` | `https://openrouter.ai/api/v1` | Aggregated access to Anthropic Claude, OpenAI, Google, Meta, and more |
| `qwen` | `https://dashscope.aliyuncs.com/compatible-mode/v1` | Tongyi Qwen3 models |
| `zhipu` | `https://open.bigmodel.cn/api/paas/v4` | GLM-4.6 and GLM-Z1 |
| `siliconflow` | `https://api.siliconflow.cn/v1` | SiliconFlow aggregated inference |
| `opendesign-go` | `https://amr-link.open-design.ai/v1` | OpenAI-compatible aggregated endpoint (e.g. `deepseek-v4.1-flash`; authoritative model list comes from `/v1/models`) |
| `worldrouter` | `https://inference-api.worldrouter.ai/v1` | OpenAI-compatible multi-model gateway (authoritative model list comes from `/v1/models`) |
| `ollama` | `http://localhost:11434/v1` | Local runtime with built-in recommendations qwen3:14b / qwen3:8b / qwen3:32b; see "Local model channel" below |
| `vllm` | `http://localhost:8000/v1` | vLLM OpenAI-compatible server; model names come from your local server |
| `custom` | set manually with `--base-url` | LiteLLM, OneAPI, self-hosted proxies, and other compatible gateways |

## Claude 4.7 / GPT-5 configuration examples

### Claude 4.7 via OpenRouter

OpenRouter wraps the Anthropic Messages API behind an OpenAI-compatible surface, which makes it the easiest way to plug Claude 4.7 into `boss ai` today:

```bash
boss ai config \
  --provider openrouter \
  --model anthropic/claude-opus-4.7 \
  --api-key <OPENROUTER_KEY>
```

Other Claude variants include `anthropic/claude-sonnet-4.6` and `anthropic/claude-haiku-4.5`.

### GPT-5 via OpenAI

```bash
boss ai config \
  --provider openai \
  --model gpt-5 \
  --api-key <OPENAI_KEY>
```

The o series and gpt-5 or later are reasoning models: they accept only the default `temperature` and require `max_completion_tokens` instead of `max_tokens`. The CLI switches by model name. It sends no `temperature` for these models (`--temperature` has no effect) and sends the `--max-tokens` value as `max_completion_tokens`. Reasoning tokens count toward this limit; when an error says the model used up `max_completion_tokens` before writing its answer, raise it with `boss ai config --max-tokens`. Calls through OpenRouter (such as `openai/gpt-5`) still send `max_tokens`, which OpenRouter translates.

### Request timeout

The client-side wait limit for a single AI request is controlled by `ai_timeout_seconds`, which defaults to 60 seconds and can be changed with `boss ai config --timeout-seconds <seconds>` (a positive integer). Fast cloud models rarely need the default; for local large models or large `--max-tokens`, raise it to 120–300 seconds as needed. A timeout returns `AI_TIMEOUT`: the request did not complete and this is not a connectivity failure — retrying unchanged will hit the same limit again.

Newer Kimi models (such as `kimi-k2.6`, `kimi-k2.7-code`, and `kimi-k3`) have a platform-fixed temperature and reject other values. The CLI sends no `temperature` for Kimi K2.5 or later.

### DeepSeek-V3

```bash
boss ai config \
  --provider deepseek \
  --model deepseek-chat \
  --api-key <DEEPSEEK_KEY>
```

### Qwen3

```bash
boss ai config \
  --provider qwen \
  --model qwen3-max \
  --api-key <DASHSCOPE_KEY>
```

### Zhipu GLM-4.6

```bash
boss ai config \
  --provider zhipu \
  --model glm-4.6 \
  --api-key <ZHIPU_KEY>
```

### OpenDesign Go

> This project participates in the OpenDesign Go Affiliate Program. If you sign up through the OpenDesign Go or dashboard link below and make a qualifying purchase, the maintainer may earn a commission to support the project's development and maintenance.

[OpenDesign Go](https://go.open-design.ai/?utm_source=affiliate&utm_medium=creator&utm_campaign=affiliate_evergreen&utm_content=aff_037&ref=a24f0c25ad944a34a92ab8e8c995b9fb) exposes an OpenAI-compatible API (create an API key in the [dashboard](https://go.open-design.ai/?utm_source=affiliate&utm_medium=creator&utm_campaign=affiliate_evergreen&utm_content=aff_037&ref=a24f0c25ad944a34a92ab8e8c995b9fb); see the [API docs](https://open-design.ai/help/cloud-api/)). The authoritative model list is whatever the server returns from `/v1/models`:

```bash
boss ai config \
  --provider opendesign-go \
  --model deepseek-v4.1-flash \
  --api-key <OPENDESIGN_GO_KEY>
```

### WorldRouter

[WorldRouter](https://worldrouter.ai/) exposes an OpenAI-compatible API (create an API key in the console); the authoritative model list is whatever the server returns from `/v1/models`:

```bash
boss ai config \
  --provider worldrouter \
  --model <MODEL_ID> \
  --api-key <WORLDROUTER_KEY>
```

### Self-hosted proxy via LiteLLM / OneAPI

```bash
boss ai config \
  --provider custom \
  --base-url https://your-proxy.example.com/v1 \
  --model any-model-id \
  --api-key <YOUR_KEY>
```

## Local model channel

`ollama` and `vllm` are two built-in local runtimes: the model server runs on your machine, so the resumes and chat messages you feed the AI never leave it, and no API key is required (`boss ai local configure` writes a local placeholder key). `boss ai local configure` sets the AI provider to the runtime, so AI commands such as `boss ai polish`, `boss ai reply`, and `boss ai chat-coach` need no further provider setup. The built-in recommendation list (qwen3:14b as the default pick, qwen3:8b for low-memory machines, qwen3:32b for better quality on high-memory machines, each with its minimum memory and license) is listed by `boss ai local status` (manifest in `src/boss_agent_cli/ai/local_models.py`).

A typical Ollama flow:

```bash
# 1. Download model weights (requires the explicit --confirm-download flag)
boss ai local pull --model qwen3:14b --confirm-download

# 2. Write the local service into the AI configuration (defaults to http://localhost:11434/v1)
boss ai local configure --runtime ollama --model qwen3:14b

# 3. Run one health-check call against the local model
boss ai local smoke
```

For vLLM: start a local OpenAI-compatible server, then run `boss ai local configure --runtime vllm --model <model-name>` (defaults to `http://localhost:8000/v1`, overridable with `--base-url`). If you already have offline model files, register them first with `boss ai local import`, which records them under `models/` in the data directory — import only registers files and never changes the active AI configuration:

| Command | What it does |
|---------|--------------|
| `boss ai local status` | Show the local model configuration, recommendations, and import registry |
| `boss ai local configure --runtime ollama\|vllm --model <model-name>` | Configure a local OpenAI-compatible model service; `--base-url` falls back to the runtime default |
| `boss ai local pull --model <model-name> --confirm-download` | Download model weights through Ollama (refuses to run without `--confirm-download`); downloads running longer than 30 minutes are terminated and reported as a structured `LOCAL_MODEL_PULL_FAILED` error |
| `boss ai local import --path <file-or-dir> --model <registry-name>` | Import an offline model file and register it; does not change the active AI configuration |
| `boss ai local smoke` | Run one health-check call against the local model |

> Data exfiltration boundary: on the local channel, resumes and chat content never leave your machine; with remote providers (OpenAI, DeepSeek, OpenRouter, and the like), data goes into third-party APIs, so follow the baseline in the [capability matrix](../capability-matrix.en.md): never input chat records, resumes, or contact details you are not authorized to share.

## How to choose

| Scenario | Recommended setup |
|----------|-------------------|
| You want the strongest reasoning models | `openrouter` + `anthropic/claude-opus-4.7`, or `openai` + `gpt-5` |
| You are cost-sensitive | `deepseek` + `deepseek-chat` |
| You want mainland-China direct access without an extra proxy | `qwen`, `zhipu`, `deepseek`, or `moonshot` |
| You want one key that spans many vendors | `openrouter` |
| You already run your own compatible proxy | `custom` + `--base-url` |
| You want your data to stay on-device | the `ollama` / `vllm` local channel, see "Local model channel" above |

## Validate the configuration

```bash
# Inspect the current AI configuration
boss ai config

# Run a quick smoke test
boss ai polish my-resume
```

Error codes you may see:

- `AI_NOT_CONFIGURED`: provider, model, or API key is missing, or the provider has no usable endpoint (unregistered and no `--base-url`; `recovery_action` names it)
- `AI_API_ERROR`: the model API call failed, such as auth, network, rate-limit, unsupported-parameter, or output-limit issues. `error.message` includes the reason returned by the service (key-like strings are masked), and `recovery_action` suggests a next step for that kind of failure
- `AI_TIMEOUT`: the AI service did not respond within the local wait limit (`ai_timeout_seconds`, 60 seconds by default) and the request did not complete. This is not a connectivity failure: retrying unchanged will hit the same limit again. Raise the wait limit with `boss ai config --timeout-seconds <larger-value>`, or lower `--max-tokens` / switch to a faster model and retry; for local large models (e.g. qwen3:32b), 120–300 seconds is a reasonable range
- `AI_PARSE_ERROR`: the model returned JSON that does not match the expected schema, so retrying is usually enough

## Related commands

- `boss ai analyze-jd <jd> --resume <resume>` or `boss ai analyze-jd --job-id <job_id> --resume <resume>` - JD match analysis (JD text or cached job_id, one of the two)
- `boss ai polish <resume>` - general resume polishing
- `boss ai optimize <resume> --jd <jd>` - role-targeted resume optimization
- `boss ai suggest <resume> --jd <jd>` - job-search improvement suggestions
- `boss ai reply <message>` - draft replies for recruiter messages
- `boss ai interview-prep <jd>` - mock interview question generation
- `boss ai chat-coach <chat>` - chat coaching and guidance
- `boss ai cover-letter <resume> --jd <jd> [--review-rounds 0-3]` - cover letter draft (optional bounded review-revise loop, 0 reviews by default)
- `boss ai local status` - show local model configuration, recommendations, and import registry
- `boss ai local configure --runtime ollama --model <model-name>` - configure a local OpenAI-compatible model service
- `boss ai local pull --model <model-name> --confirm-download` - download local model weights
- `boss ai local import --path <path> --model <name>` - import an offline model file
- `boss ai local smoke` - local model health check
