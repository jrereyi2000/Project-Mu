# Newsroom Tool Loop: OpenAI-Compatible Loop and OpenCode Go Transport

**Reference:** `docs/done/PC_MIGRATION_PLAN.md` §7.3, §7.4; `docs/done/PRE_PC_WORK_2.md` Item A6.

---

## 1. Overview

The `newsroom.tool_loop` package provides:

1. **OpenAI-Compatible Endpoints**: a multi-turn ReAct execution loop for open-weights and hosted
   models (e.g. DeepSeek V4.1 Flash, GLM-5.3-Flash, vLLM, Ollama `qwen2.5:14b`, OpenAI) using
   standard `chat.completions.create(..., tools=...)`, plus OpenCode Go's OpenAI-compatible path.
2. **OpenCode Go Google-Compatible Transport**: `go_transport.py` builds the `google-genai`
   client used by the live writer's Automatic Function Calling loop in
   `newsroom/swarm_dispatcher._execute_agent`. It points the SDK at OpenCode Go's
   Google-shaped endpoint with `OPENCODE_GO_API_KEY` only, sends the required
   `x-opencode-session` header, and meters every sync request into the Go allowance ledger.
   There is no Google Gemini Developer API endpoint or API-key path: Gemini-family model ids
   are rejected by `is_go_model`, and `client_for_model` is Go-only.

The retired Gemini AFC loop and multi-provider router modules were removed under D5
(JR, 2026-12-16); callers use `run_openai_tool_loop` directly.

---

## 2. Package Architecture

```
newsroom/tool_loop/
├── __init__.py           # Package exports (ToolLoopResult, run_openai_tool_loop, schema converter)
├── models.py             # ToolLoopResult dataclass (text, usage, tool_calls_count, iterations, error)
├── schema.py             # python_func_to_openai_tool: schema inspection and converter
├── openai_loop.py        # run_openai_tool_loop: multi-turn loop with JSON parsing & error recovery
├── go_allowance.py       # Per-call OpenCode Go allowance ledger (data/usage/go_allowance.jsonl)
├── go_transport.py       # Go Google-compatible SDK transport: go_client, client_for_model, is_go_model
└── README.md             # This documentation
```

---

## 3. Key Components

### 3.1 Tool Schema Converter (`schema.py`)
`python_func_to_openai_tool(fn)` inspects callables and generates standard OpenAI tool definitions:
- **Type Annotations**: Maps Python primitives (`int`, `float`, `str`, `bool`), collections (`list[str]`, `dict`), `Literal`, and `Optional` / `Union` types to JSON Schema.
- **Docstrings**: Parses Google-style (`Args:`) and Sphinx-style (`:param name:`) docstrings to populate tool descriptions and individual parameter descriptions.
- **LangChain & Pydantic**: Directly extracts schemas from LangChain `@tool` decorators, `BaseTool.args_schema`, or standalone Pydantic `BaseModel` classes.
- **Parameter Requirements**: Correctly marks parameters without defaults as required, while omitting `*args` and `**kwargs`.

### 3.2 OpenAI Tool Loop (`openai_loop.py`)
`run_openai_tool_loop(client, model, system_instruction, prompt, tools, max_steps=50, temperature=0.7)`:
- Formats messages with `system` and `user` roles.
- Invokes `client.chat.completions.create(model=..., messages=..., tools=..., tool_choice="auto")`.
- When tool calls are returned:
  - Appends assistant message carrying tool calls.
  - Safely parses JSON arguments (returning helpful parse error messages to model if malformed).
  - Executes target Python callable with formatted invocation logging.
  - Appends tool output messages (`role: "tool"`).
  - Repeats until model returns final text or `max_steps` is reached.
- **Fallback Synthesis**: If tools were invoked but the model completed the turn without synthesized markdown, prompts model for a final synthesis pass.
- **Token Usage**: Extracts prompt, completion, cached, and reasoning/thinking tokens across all turns.

With `client=None`, it builds a default client for `provider` from `PROVIDER_ENDPOINTS`
(`opencode-go`, `openai`, `deepseek`, `glm`, `vllm`, `ollama`). `opencode-go` is OpenCode Go's
OpenAI-compatible endpoint; `deepseek` is a deprecated alias that resolves to it unless
`DEEPSEEK_BASE_URL` is set by hand. Model prefixes (`ollama:`, `deepseek:`, `opencode:`,
`opencode-go:`, `glm:`, etc.) are not routed here — callers pass the provider and bare model
id directly. Every request that reports a Go allowance appends one line to the Go allowance
ledger.

### 3.3 Go Google-Compatible Transport (`go_transport.py`)
`go_client(api_key=None, session=None, label="")` returns a `google-genai` `Client` pointed at
`GO_GOOGLE_BASE_URL = "https://opencode.ai/inference/go/google"` with the mandatory
`x-opencode-session` header, authenticated by `OPENCODE_GO_API_KEY` only. It wraps the
client's `_api_client.request` so every sync HTTP request records one line in the Go allowance
ledger from the raw response body, reading `usageMetadata.opencode` before the SDK parses it.
A response with no allowance writes nothing; metering never fails a call.

`is_go_model(model)` returns True for Go model ids and rejects empty ids and every retired
Gemini id (bare `gemini-*`/`gemini/`/`gemini:`/`gemini-*`, `models/gemini-*`,
`google/gemini-*`, and `go:`/`ollama:`-tagged forms) through the shared predicate
`engines.llm_config.is_retired_gemini_id`, so no Gemini id can be sent to Go or to Google's
endpoint. `client_for_model(model, api_key=None,
go_key=None, session=None, label="")` is Go-only: a Go id returns `go_client(...)`; a Gemini id
or any other unsupported id raises `ValueError` without constructing a Google-endpoint client.
`api_key` is accepted only as an ignored compatibility keyword; `go_key` is the Go credential.
The SDK is imported lazily, so importing the module never needs `google-genai`.

---

## 4. Usage Example

```python
from newsroom.tool_loop import run_openai_tool_loop

def get_player_stats(name: str, season: int = 2026) -> str:
    """Fetch season passing/rushing stats for a player.

    Args:
        name: Player's full name.
        season: NFL season year.
    """
    return f"{name} ({season}): 4,120 Pass Yds, 34 TD, 8 INT"

result = run_openai_tool_loop(
    client=openai_client,
    model="deepseek-v4.1-flash",
    provider="opencode-go",
    system_instruction="You are an award-winning beat writer.",
    prompt="Write an assessment of the starting QB.",
    tools=[get_player_stats],
    temperature=0.7,
    max_steps=20,
)

print(result.text)
print("Tool calls:", result.tool_calls_count)
print("Token usage:", result.usage)
```
