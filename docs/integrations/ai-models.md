# 推荐 AI 模型与入口

`boss ai` 命令组基于 OpenAI 兼容协议。下表汇总主流模型的推荐入口和配置示例，供你挑选最新或最合适的模型接入。更新时间：2026-12-24。

## 支持的 Provider

| Provider | 默认 base_url | 覆盖模型 |
|----------|---------------|---------|
| `openai` | `https://api.openai.com/v1` | GPT-5、GPT-4.1、GPT-4o、o4 系列 |
| `deepseek` | `https://api.deepseek.com/v1` | DeepSeek-V3、DeepSeek-R1 |
| `moonshot` | `https://api.moonshot.cn/v1` | Kimi K2 |
| `openrouter` | `https://openrouter.ai/api/v1` | **聚合入口**，支持 Anthropic Claude、OpenAI、Google、Meta 等全家桶 |
| `qwen` | `https://dashscope.aliyuncs.com/compatible-mode/v1` | 通义千问 Qwen3 系列 |
| `zhipu` | `https://open.bigmodel.cn/api/paas/v4` | 智谱 GLM-4.6 / GLM-Z1 |
| `siliconflow` | `https://api.siliconflow.cn/v1` | 硅基流动聚合推理 |
| `opendesign-go` | `https://amr-link.open-design.ai/v1` | OpenAI 兼容聚合入口（示例模型 `deepseek-v4.1-flash`，可用模型以服务端 `/v1/models` 为准） |
| `worldrouter` | `https://inference-api.worldrouter.ai/v1` | OpenAI 兼容多模型网关（可用模型以服务端 `/v1/models` 为准） |
| `ollama` | `http://localhost:11434/v1` | 本地运行时，内置推荐 qwen3:14b / qwen3:8b / qwen3:32b，见「本地模型通道」一节 |
| `vllm` | `http://localhost:8000/v1` | vLLM OpenAI 兼容服务，模型名以本地服务为准 |
| `custom` | 需手动指定 `--base-url` | 自建代理、LiteLLM、OneAPI 等 |

## Claude 4.7 / GPT-5 配置示例

### Claude 4.7（通过 OpenRouter）

OpenRouter 把 Anthropic Messages API 包装成 OpenAI 协议，是目前最省事的 Claude 4.7 接入方式：

```bash
boss ai config \
  --provider openrouter \
  --model anthropic/claude-opus-4.7 \
  --api-key <OPENROUTER_KEY>
```

其他 Claude 变体：`anthropic/claude-sonnet-4.6`、`anthropic/claude-haiku-4.5`。

### GPT-5（通过 OpenAI 直连）

```bash
boss ai config \
  --provider openai \
  --model gpt-5 \
  --api-key <OPENAI_KEY>
```

o 系列与 gpt-5 及之后的型号是推理模型，只接受默认的 `temperature`，并要求用 `max_completion_tokens` 代替 `max_tokens`。CLI 按模型名自动切换：对这些模型不发送 `temperature`（`--temperature` 不生效），`--max-tokens` 的值改用 `max_completion_tokens` 发送。推理过程的 token 也计入这个上限，报错提示「模型在输出正文前用完了 max_completion_tokens」时，用 `boss ai config --max-tokens` 调大。经 OpenRouter 调用（如 `openai/gpt-5`）时仍发送 `max_tokens`，由 OpenRouter 转换。

### 请求超时

单次 AI 请求的客户端等待上限由 `ai_timeout_seconds` 控制，默认 60 秒，可用 `boss ai config --timeout-seconds <秒数>` 调整（正整数）。云端快模型通常用不到默认值；本地大模型或大 `--max-tokens` 场景下建议按需调到 120–300 秒。超时返回 `AI_TIMEOUT`：请求未完成，不是网络不通，原样重试会再次等到同一上限。

Kimi 新型号（如 `kimi-k2.6`、`kimi-k2.7-code`、`kimi-k3`）的 temperature 由平台固定，传入其他值会报错；CLI 对 Kimi K2.5 及之后的型号都不发送这个参数。

### DeepSeek-V3（国内直连）

```bash
boss ai config \
  --provider deepseek \
  --model deepseek-chat \
  --api-key <DEEPSEEK_KEY>
```

### Qwen3（通义千问）

```bash
boss ai config \
  --provider qwen \
  --model qwen3-max \
  --api-key <DASHSCOPE_KEY>
```

### 智谱 GLM-4.6

```bash
boss ai config \
  --provider zhipu \
  --model glm-4.6 \
  --api-key <ZHIPU_KEY>
```

### OpenDesign Go

> 本项目参与 OpenDesign Go 推广合伙人计划。如果你通过下方的 OpenDesign Go 或控制台链接注册并付费，项目维护者可能会获得佣金，用于支持项目的开发与维护。

[OpenDesign Go](https://go.open-design.ai/?utm_source=affiliate&utm_medium=creator&utm_campaign=affiliate_evergreen&utm_content=aff_037&ref=a24f0c25ad944a34a92ab8e8c995b9fb) 提供 OpenAI 兼容 API（可在[控制台](https://go.open-design.ai/?utm_source=affiliate&utm_medium=creator&utm_campaign=affiliate_evergreen&utm_content=aff_037&ref=a24f0c25ad944a34a92ab8e8c995b9fb)获取 API Key，接口说明见[文档](https://open-design.ai/help/cloud-api/)）；可用模型以服务端 `/v1/models` 实际返回为准：

```bash
boss ai config \
  --provider opendesign-go \
  --model deepseek-v4.1-flash \
  --api-key <OPENDESIGN_GO_KEY>
```

### WorldRouter

[WorldRouter](https://worldrouter.ai/) 提供 OpenAI 兼容 API（在控制台获取 API Key）；可用模型以服务端 `/v1/models` 实际返回为准：

```bash
boss ai config \
  --provider worldrouter \
  --model <MODEL_ID> \
  --api-key <WORLDROUTER_KEY>
```

### 自建代理（LiteLLM / OneAPI）

```bash
boss ai config \
  --provider custom \
  --base-url https://your-proxy.example.com/v1 \
  --model any-model-id \
  --api-key <YOUR_KEY>
```

## 本地模型通道

`ollama` 与 `vllm` 是两个内置本地运行时：模型服务跑在本机，发给 AI 的简历与聊天记录不出本机，也无需申请 API key（`boss ai local configure` 会写入一个本地占位密钥）。`boss ai local configure` 会把 AI provider 设为对应 runtime，`boss ai polish`、`boss ai reply`、`boss ai chat-coach` 等 AI 命令无需再单独指定。内置推荐清单（qwen3:14b 默认推荐、qwen3:8b 低配降级、qwen3:32b 高配更稳）及各自的最低内存与许可证由 `boss ai local status` 列出（清单见 `src/boss_agent_cli/ai/local_models.py`）。

以 Ollama 为例的典型流程：

```bash
# 1. 下载模型权重（必须显式传 --confirm-download）
boss ai local pull --model qwen3:14b --confirm-download

# 2. 把本地服务写入 AI 配置（base_url 缺省 http://localhost:11434/v1）
boss ai local configure --runtime ollama --model qwen3:14b

# 3. 调用一次本地模型做健康检查
boss ai local smoke
```

vLLM 场景：本地起 OpenAI 兼容服务后用 `boss ai local configure --runtime vllm --model <模型名>`（默认 `http://localhost:8000/v1`，可用 `--base-url` 覆盖）。已有离线模型文件时，先用 `boss ai local import` 登记进数据目录的 `models/`——import 只登记模型文件，不改当前 AI 配置：

| 命令 | 说明 |
|------|------|
| `boss ai local status` | 查看本地模型配置、推荐清单和导入登记 |
| `boss ai local configure --runtime ollama\|vllm --model <模型名>` | 配置本地 OpenAI 兼容模型服务；`--base-url` 省略时按 runtime 取默认地址 |
| `boss ai local pull --model <模型名> --confirm-download` | 通过 Ollama 下载模型权重（缺 `--confirm-download` 时拒绝执行）；下载超过 30 分钟会被自动终止，返回结构化 `LOCAL_MODEL_PULL_FAILED` 错误 |
| `boss ai local import --path <文件或目录> --model <登记名>` | 导入离线模型文件并登记，不改当前 AI 配置 |
| `boss ai local smoke` | 调用一次本地模型做健康检查 |

> 数据外发边界：本地通道下，简历与聊天内容不出本机；走远程 provider（OpenAI、DeepSeek、OpenRouter 等）时数据会进入第三方 API，按[能力矩阵](../capability-matrix.md)的总原则：不应输入未获授权的聊天记录、简历或联系方式。

## 如何选择

| 场景 | 建议 |
|------|------|
| 想用最强推理模型 | `openrouter` + `anthropic/claude-opus-4.7` 或 `openai` + `gpt-5` |
| 对成本敏感 | `deepseek` + `deepseek-chat`（性价比极高） |
| 国内直连不走代理 | `qwen` / `zhipu` / `deepseek` / `moonshot` |
| 需要混用多家模型 | `openrouter` 一个 key 全覆盖 |
| 已有自建代理 | `custom` + `--base-url` |
| 希望数据不出本机 | `ollama` / `vllm` 本地通道，见「本地模型通道」一节 |

## 配置校验

```bash
# 查看当前配置
boss ai config

# 快速测试
boss ai polish my-resume
```

配置错误会返回错误码：

- `AI_NOT_CONFIGURED`：未配置 provider / model / api_key，或 provider 没有可用端点（未登记且没有 `--base-url`；`recovery_action` 会点名）
- `AI_API_ERROR`：API 调用失败（鉴权、网络、限速、模型不支持的参数、输出上限不够写完正文等）。`error.message` 带上服务端返回的原因（疑似密钥会被遮掉），`recovery_action` 按失败类型给出下一步
- `AI_TIMEOUT`：AI 服务超过本地等待上限（`ai_timeout_seconds`，默认 60 秒）未响应，请求未完成。这不是网络不通：原样重试会再次等到同一上限。用 `boss ai config --timeout-seconds <更大的值>` 调大等待上限，或调小 `--max-tokens`、换更快的模型后重试；本地大模型（如 qwen3:32b）建议按需调到 120–300 秒
- `AI_PARSE_ERROR`：模型返回不符合预期 JSON 格式（重试即可）

## 相关命令

- `boss ai analyze-jd <jd> --resume <resume>` 或 `boss ai analyze-jd --job-id <job_id> --resume <resume>` — 职位匹配分析（JD 文本与缓存 job_id 二选一）
- `boss ai polish <resume>` — 简历通用润色
- `boss ai optimize <resume> --jd <jd>` — 针对岗位定向优化
- `boss ai suggest <resume> --jd <jd>` — 求职改进建议
- `boss ai reply <message>` — 招聘者消息回复草稿
- `boss ai interview-prep <jd>` — 模拟面试题生成
- `boss ai chat-coach <chat>` — 沟通教练
- `boss ai cover-letter <resume> --jd <jd> [--review-rounds 0-3]` — 求职信草稿（可选有界评审-修订，默认 0 次评审）
- `boss ai local status` — 查看本地模型配置、推荐清单和导入登记
- `boss ai local configure --runtime ollama --model <模型名>` — 配置本地 OpenAI 兼容模型服务
- `boss ai local pull --model <模型名> --confirm-download` — 下载本地模型权重
- `boss ai local import --path <路径> --model <名称>` — 导入离线模型文件
- `boss ai local smoke` — 本地模型健康检查
