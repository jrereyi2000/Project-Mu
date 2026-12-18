"""
LLM Provider Seam for OpenCode Go and Local Ollama Models.
(docs/done/PRE_PC_WORK.md §6, docs/done/PC_MIGRATION_PLAN.md §7.3, GLM_5_3_UNIFICATION_PLAN §2.1)

Provides a unified interface for short LLM tasks, allowing execution via OpenCode Go
(the google-genai SDK pointed at Go's Google-compatible endpoint,
`newsroom/tool_loop/go_transport.py`) or local Ollama (via HTTP API). The paid Gemini
Developer API is retired (JR, 2026-12-16): there is no Gemini provider, no Google
endpoint client, no paid API key and no automatic fallback between providers (JR,
2026-11-29). An Ollama connection error or timeout and a Go weekly/monthly allowance
answer (HTTP 429 `usage limit`) both raise to the caller, so nothing spends outside the
Go allowance and no price can name a model that did not run. Go uses OPENCODE_GO_API_KEY
only: without it a Go call raises. `allow_fallback`, `fallback_model` and `api_key` stay
accepted as no-ops for caller compatibility.

Usage:
  from engines.llm_provider import generate_text, ProviderText, resolve_provider

  # One-off text generation on the default provider (OpenCode Go):
  text = generate_text("Summarize season", source="agent_memory", label="summary @handle")

  # A Go model, by provider or by model prefix:
  text = generate_text("Grade this line", source="press", provider="go")
  text = generate_text("Grade this line", source="press", model="go:glm-5.3-flash")

  # Callable prompt -> text with .flush() for GM agents (Ollama is explicit):
  llm = ProviderText(label="gm_rationale", model="ollama:qwen2.5:14b")
  rationale = llm(prompt)
  llm.flush()
"""
import os
import socket
from typing import Any, Optional, Tuple, Union

import requests

from db.llm_usage import log_usage, normalize_model_name, UsageMeter
from engines.llm_config import (
    DEFAULT_MODEL,
    GO_MODEL_FALLBACK,
    is_retired_gemini_id,
    make_content_config,
    resolve_thinking_level,
)

DEFAULT_OLLAMA_MODEL = "qwen2.5:14b"
DEFAULT_OLLAMA_HOST = "localhost"
DEFAULT_OLLAMA_PORT = 11434
DEFAULT_OLLAMA_TIMEOUT = 60.0

# One model request's timeout for a client this module builds itself (P8-17). The knob belongs to the media
# step (`newsroom/media_guard.py`), and engines must not import newsroom, so the helper lives here and
# media_guard reads it for its Go clients.
CALL_TIMEOUT_ENV = "MU_MEDIA_CALL_TIMEOUT_S"
DEFAULT_CALL_TIMEOUT_S = 300.0


def call_timeout_seconds() -> float:
    """Seconds one model request may run before httpx raises. `MU_MEDIA_CALL_TIMEOUT_S`, default 300 s.

    P8-17: a client built with no `http_options` hands google-genai httpx `timeout=None` — no timeout at all —
    and a stalled response held the calling thread for ever with no log line and no `llm_usage` row. A malformed
    or too-small value is the default, never a crash.
    """
    raw = os.environ.get(CALL_TIMEOUT_ENV)
    try:
        value = float(raw) if raw not in (None, "") else float(DEFAULT_CALL_TIMEOUT_S)
    except (TypeError, ValueError):
        value = float(DEFAULT_CALL_TIMEOUT_S)
    if value != value or value < 1.0:                # NaN or too small
        return float(DEFAULT_CALL_TIMEOUT_S)
    return value


def call_timeout_ms() -> int:
    """`HttpOptions.timeout`, which google-genai takes in milliseconds."""
    return int(call_timeout_seconds() * 1000)


# ---- the media step's HTTP retry policy (NEWSROOM_PARALLELIZATION_PLAN U2; AUDIT NP-M2) -----------------------
# One definition for every Go/Google-compatible SDK client the media path builds: the newsroom's own clients
# (`newsroom/media_guard.py` re-exports these names) and the Go transport's client. Same reason as the timeout
# above: engines must not import newsroom.
RETRY_ATTEMPTS_ENV = "MU_MEDIA_RETRY_ATTEMPTS"
DEFAULT_RETRY_ATTEMPTS = 4          # 4 attempts (3 retries); 1 turns retries off
MAX_RETRY_ATTEMPTS = 8              # a mis-set env var must never hold a worker for hours

# The status codes a media-step client retries. A 429 is a rate limit and a 5xx a transient server error,
# so each is worth a bounded backoff; a 4xx like 400 is a malformed request and never retried.
RETRY_HTTP_STATUS_CODES = [429, 500, 502, 503, 504]


def retry_attempts() -> int:
    """`MU_MEDIA_RETRY_ATTEMPTS` clamped to `[1, MAX_RETRY_ATTEMPTS]`; unset or malformed is the default 4.

    AUDIT (newsroom LOW): the raw int used to pass straight through, so `0` or `-3` silently meant one attempt
    (the SDK maps 0 to 1 and `stop_after_attempt(-3)` stops after the first) and `50` allowed fifty 300 s
    requests in one call, with nothing logged. One attempt is the floor, eight the ceiling.
    """
    raw = os.environ.get(RETRY_ATTEMPTS_ENV)
    try:
        value = int(raw) if raw not in (None, "") else DEFAULT_RETRY_ATTEMPTS
    except (TypeError, ValueError):
        value = DEFAULT_RETRY_ATTEMPTS
    return max(1, min(value, MAX_RETRY_ATTEMPTS))


def retry_options():
    """`types.HttpRetryOptions` for a media-step client: 4 attempts on 429/5xx, exponential-jitter backoff.

    The wait is the SDK's `wait_exponential_jitter` only (Spike S1): `Retry-After` is ignored, and the
    SDK also retries `httpx.TimeoutException` and `ConnectError` whatever the status list says, so a stalled
    call costs up to `attempts` x the per-request timeout before it raises.
    """
    from google.genai import types
    return types.HttpRetryOptions(
        attempts=retry_attempts(),
        initial_delay=2.0,
        max_delay=60.0,
        exp_base=2.0,
        jitter=1.0,
        http_status_codes=RETRY_HTTP_STATUS_CODES,
    )


def client_http_options(timeout_ms: int | None = None, **extra) -> dict:
    """`http_options=` for a google-genai Go-transport client: the per-request timeout plus the retry policy.

    A caller with its own timeout passes it in; anything else in `extra` is added as given.
    """
    return {"timeout": call_timeout_ms() if timeout_ms is None else timeout_ms,
            "retry_options": retry_options(), **extra}


# The text model an OpenCode Go call uses when nobody names one. The shared constant lives in
# engines.llm_config (GO_MODEL_FALLBACK); MU_GO_TEXT_MODEL overrides it at call time too, so a run or a test
# can set it after import.
def default_go_model() -> str:
    """The Go text model to use when no model is named."""
    return os.environ.get("MU_GO_TEXT_MODEL") or GO_MODEL_FALLBACK


DEFAULT_GO_MODEL = default_go_model()

OLLAMA_FALLBACK_EXCEPTIONS = (
    requests.exceptions.ConnectionError,
    requests.exceptions.Timeout,
    requests.exceptions.ConnectTimeout,
    requests.exceptions.ReadTimeout,
    ConnectionRefusedError,
    socket.timeout,
    TimeoutError,
)

# OpenCode Go's allowance answers (JR 2026-11-13, D3). When the weekly or monthly Go limit is spent, the
# provider's message says so ("You have reached your weekly usage limit"). That class — never a malformed
# request, a bad key, an unknown model or a transient throttle — is recognised here so `media_guard` can stop
# retrying a call that cannot succeed until the window resets. The allowance error raises to the caller like
# any other provider error (JR, 2026-11-29); there is no paid API fallback.
#
# AUDIT glm-c8545f2 F4: an HTTP 429 alone is NOT this class. Per-minute rate limits answer 429 too, so the
# allowance has to be SAID: a weekly/monthly/usage-limit/quota marker in the exception or its response body.
GO_LIMIT_MARKERS = ("usage limit", "usage_limit", "quota", "weekly", "monthly")

# AUDIT glm-c8545f2 F4 residual: `quota` on its own is a marker, so per-minute wording ("quota per minute
# exceeded") would still count as the allowance. Rate-limit wording in the same text means a transient throttle, so
# `quota` stops counting there; the allowance-only markers (weekly, monthly, usage limit) still do.
# AUDIT NP-H1: the camel-case quota ids API bodies carry (`GenerateContentPaidTierInputTokensPerModelPerMinute`)
# lower-case to `perminute`, which none of the spaced words matched, and the generic "Resource has been exhausted
# (e.g. check quota)" body names no limit at all. Both are transient, so both now count as throttle wording.
RATE_LIMIT_WORDS = ("per minute", "per-minute", "perminute", "per second", "per-second", "persecond",
                    "per day", "per-day", "perday", "requests per", "rpm", "tpm",
                    "resource_exhausted", "resource has been exhausted")


def _allowance_text(exc: BaseException) -> str:
    """Everything an exception says about itself, lower-cased: its message, `message`, and any response body."""
    parts = [str(exc)]
    message = getattr(exc, "message", None)
    if isinstance(message, str):
        parts.append(message)
    response = getattr(exc, "response", None)
    body = getattr(response, "text", None) if response is not None else None
    if isinstance(body, str):
        parts.append(body)
    return " ".join(parts).lower()


def go_allowance_error(exc: BaseException) -> bool:
    """True when a Go exception is the provider's weekly/monthly usage limit, and only that class.

    The status alone never answers this: a bare 429, "Too many requests" or a per-minute "rate limit" is a
    transient throttle (AUDIT glm-c8545f2 F4). The allowance must be named — `usage limit`, `weekly`, `monthly` or
    `quota` — in the exception's text or in the response body the SDK attached to it. A 400 (a malformed
    request), a 401/403 (a key) or an unknown model is never this class either. `quota` alone does not count when
    the same text also says "per minute"/"per second": that is a rate limit, not the allowance (F4 residual).
    This only tells `media_guard` not to retry; `generate_text` raises the allowance like any other provider
    error (no paid API fallback).
    """
    text = _allowance_text(exc)
    markers = tuple(m for m in GO_LIMIT_MARKERS if m != "quota") \
        if any(word in text for word in RATE_LIMIT_WORDS) else GO_LIMIT_MARKERS
    return any(marker in text for marker in markers)


# A tuning ingest must never spend API budget (CLOSE_OUT_CHECKLIST P2-07). watch_save sets this for a
# madden_tune_* destination; an operator can also set it by hand for any local run.
NO_LLM_ENV = "MU_NO_LLM"


class LLMDisabled(RuntimeError):
    """MU_NO_LLM is on: the run must not reach any model, local or remote."""


def llm_disabled() -> bool:
    """True when MU_NO_LLM asks every LLM path to fall back to templates / refuse the call."""
    return os.environ.get(NO_LLM_ENV, "").strip().lower() in ("1", "true", "yes", "on")


def get_ollama_base_url() -> str:
    """Return the normalized base URL for the Ollama HTTP API (e.g. 'http://localhost:11434')."""
    raw = os.environ.get("OLLAMA_HOST")
    if not raw:
        try:
            from pipeline.notify import env
            raw = env("OLLAMA_HOST")
        except Exception:
            raw = None
    if not raw:
        return f"http://{DEFAULT_OLLAMA_HOST}:{DEFAULT_OLLAMA_PORT}"

    raw = raw.strip()
    if raw.startswith(("http://", "https://")):
        scheme, rest = raw.split("://", 1)
        if ":" not in rest:
            return f"{scheme}://{rest}:{DEFAULT_OLLAMA_PORT}"
        return raw

    if ":" in raw:
        return f"http://{raw}"
    return f"http://{raw}:{DEFAULT_OLLAMA_PORT}"


GO_PROVIDER = "go"
OLLAMA_PROVIDER = "ollama"
SUPPORTED_PROVIDERS = (GO_PROVIDER, OLLAMA_PROVIDER)


def _reject_gemini_retired(what: str, value: str) -> None:
    """Raise a clear ValueError for a retired Gemini provider name, env value, prefix or model id."""
    raise ValueError(
        f"Gemini API is retired ({what}={value!r}); use 'go' (OpenCode Go, default) or 'ollama' (local)"
    )


def _model_looks_gemini(model: Optional[str]) -> bool:
    """True for a retired Gemini id, including `models/gemini-*` and provider-tagged forms."""
    return is_retired_gemini_id(model)


def resolve_provider(
    label: str = "",
    source: str = "",
    model: Optional[str] = None,
    provider: Optional[str] = None,
) -> str:
    """Resolve whether to use 'go' (default) or 'ollama'.

    Priority:
    1. Explicit provider parameter ('go' or 'ollama')
    2. Model prefix ('go:<model>' / 'go/<model>', 'ollama:<model>' / 'ollama/<model>')
    3. Per-source env var: LLM_PROVIDER_<SOURCE> (e.g. LLM_PROVIDER_AGENT_MEMORY=ollama)
    4. Per-label env var: LLM_PROVIDER_<LABEL> (e.g. LLM_PROVIDER_AGENT_WIRE=ollama)
    5. Global env var: LLM_PROVIDER (e.g. LLM_PROVIDER=ollama)
    6. Default: 'go' (OpenCode Go allowance)

    The retired Gemini API is refused with a clear ValueError: provider='gemini', a 'gemini:'/'gemini/' prefix or
    a 'gemini-*' model id, and LLM_PROVIDER*=gemini never silently map to Go or Google. An unknown provider name
    or env value is ignored, as it always was.
    """
    if provider:
        p = provider.strip().lower()
        if p == "gemini":
            _reject_gemini_retired("provider", provider)
        if p in SUPPORTED_PROVIDERS:
            # Explicit provider wins, but a Gemini model id is still refused rather than routed anywhere.
            if _model_looks_gemini(model):
                _reject_gemini_retired("model", model)
            return p

    if model:
        if _model_looks_gemini(model):
            _reject_gemini_retired("model", model)
        m = model.strip().lower()
        if m.startswith(("ollama:", "ollama/")):
            return OLLAMA_PROVIDER
        if m.startswith(("go:", "go/")):
            return GO_PROVIDER

    for candidate in (source, label):
        if candidate:
            cand_clean = candidate.strip().lower().replace(" ", "_")
            key = f"LLM_PROVIDER_{cand_clean.upper()}"
            if key in os.environ:
                val = os.environ[key].strip().lower()
                if val == "gemini":
                    _reject_gemini_retired(key, os.environ[key])
                if val in SUPPORTED_PROVIDERS:
                    return val

    if "LLM_PROVIDER" in os.environ:
        val = os.environ["LLM_PROVIDER"].strip().lower()
        if val == "gemini":
            _reject_gemini_retired("LLM_PROVIDER", os.environ["LLM_PROVIDER"])
        if val in SUPPORTED_PROVIDERS:
            return val

    return GO_PROVIDER


def resolve_model(
    provider: str,
    label: str = "",
    source: str = "",
    model: Optional[str] = None,
) -> str:
    """Resolve the clean model name for 'go' or 'ollama'.

    A site's own default (`engines.gm_llm.DEFAULT_MODEL`, `GO_MODEL_FALLBACK` = `glm-5.3-flash`) is not a
    name the caller chose: when no `provider:` prefix says so, it resolves to *this provider's* default, so
    `LLM_PROVIDER_<LABEL>=ollama` still reads `OLLAMA_MODEL_<LABEL>` and `MU_GO_TEXT_MODEL` still wins at every
    site (audit-c1 F2). A prefixed id is explicit and is kept. Gemini provider names and `gemini-*` ids are
    rejected with a clear ValueError; any provider other than 'go'/'ollama' is rejected too.
    """
    prov = (provider or "").strip().lower()
    if prov == "gemini":
        _reject_gemini_retired("provider", provider or "")
    if prov not in SUPPORTED_PROVIDERS:
        raise ValueError(f"unsupported LLM provider {provider!r}; use 'go' or 'ollama'")

    clean = model
    explicit = False
    if clean:
        clean = clean.strip()
        if clean.startswith(("ollama:", "ollama/")):
            clean = clean[7:]
            explicit = True
        elif clean.startswith(("go:", "go/")):
            clean = clean[3:]
            explicit = True
    if clean and _model_looks_gemini(clean):
        _reject_gemini_retired("model", model)

    # The unmade choice: the id a site carries because it is the module default, not because a caller named it.
    unnamed = bool(clean) and not explicit and clean.strip().lower() == GO_MODEL_FALLBACK.lower()

    if prov == OLLAMA_PROVIDER:
        if clean and not unnamed:
            return clean
        for candidate in (source, label):
            if candidate:
                cand_clean = candidate.strip().lower().replace(" ", "_")
                key = f"OLLAMA_MODEL_{cand_clean.upper()}"
                if key in os.environ:
                    return os.environ[key].strip()
        return os.environ.get("OLLAMA_MODEL") or DEFAULT_OLLAMA_MODEL

    # go: the Go site default itself is unnamed so MU_GO_TEXT_MODEL wins over it (audit-c1 F2).
    if clean and not unnamed:
        return clean
    return default_go_model()


def resolve_fallback_model(
    label: str = "",
    source: str = "",
    fallback_model: Optional[str] = None,
) -> Optional[str]:
    """No-op kept for caller compatibility: there is no fallback provider/model.

    The Gemini Developer API is retired (JR, 2026-12-16) and `generate_text` has no automatic fallback between
    Go and Ollama (JR, 2026-11-29). Always returns None; any LLM_FALLBACK_MODEL* env value is ignored.
    """
    return None


def call_ollama(
    model: str,
    prompt: Optional[str] = None,
    system: Optional[str] = None,
    messages: Optional[list] = None,
    temperature: Optional[float] = None,
    response_schema: Any = None,
    response_mime_type: Optional[str] = None,
    timeout: Optional[float] = None,
    base_url: Optional[str] = None,
    think: Optional[bool] = None,
    num_ctx: Optional[int] = None,
) -> Tuple[str, dict]:
    """Call Ollama API (/api/generate or /api/chat) without streaming.

    think: True/False turns a thinking model's reasoning on or off (Ollama's `think` field);
    None leaves the model's default (gemma4 thinks by default). num_ctx overrides Ollama's
    4,096-token default context, which silently truncates longer prompts.

    Returns (text, usage_dict) where usage_dict contains:
      input_tokens (prompt_eval_count), output_tokens (eval_count minus thinking),
      cached_tokens (0), thinking_tokens (estimated: Ollama counts reasoning inside
      eval_count and returns it as text only, so eval_count is split by character share).
    Raises requests connection/timeout exceptions on network failure.
    """
    url_base = base_url or get_ollama_base_url()
    t_out = timeout if timeout is not None else float(os.environ.get("OLLAMA_TIMEOUT", DEFAULT_OLLAMA_TIMEOUT))

    options: dict[str, Any] = {}
    if temperature is not None:
        options["temperature"] = temperature
    if num_ctx:
        options["num_ctx"] = int(num_ctx)

    fmt = None
    if response_schema is not None:
        if isinstance(response_schema, dict):
            fmt = response_schema
        elif hasattr(response_schema, "model_json_schema"):
            fmt = response_schema.model_json_schema()
        elif hasattr(response_schema, "schema"):
            fmt = response_schema.schema()
    elif response_mime_type == "application/json":
        fmt = "json"

    if messages is not None:
        endpoint = f"{url_base}/api/chat"
        payload = {
            "model": model,
            "messages": messages,
            "stream": False,
        }
        if options:
            payload["options"] = options
        if fmt is not None:
            payload["format"] = fmt
        if think is not None:
            payload["think"] = bool(think)
        resp = requests.post(endpoint, json=payload, timeout=t_out)
        resp.raise_for_status()
        data = resp.json()
        text = data.get("message", {}).get("content", "")
        thinking_text = data.get("message", {}).get("thinking") or ""
    else:
        endpoint = f"{url_base}/api/generate"
        payload = {
            "model": model,
            "prompt": prompt or "",
            "stream": False,
        }
        if system:
            payload["system"] = system
        if options:
            payload["options"] = options
        if fmt is not None:
            payload["format"] = fmt
        if think is not None:
            payload["think"] = bool(think)
        resp = requests.post(endpoint, json=payload, timeout=t_out)
        resp.raise_for_status()
        data = resp.json()
        text = data.get("response", "")
        thinking_text = data.get("thinking") or ""

    input_tokens = int(data.get("prompt_eval_count") or 0)
    eval_count = int(data.get("eval_count") or 0)
    thinking_tokens = int(data.get("thinking_tokens") or 0)
    if not thinking_tokens and thinking_text:
        # Split eval_count between reasoning and answer by their share of the generated characters
        thinking_tokens = round(eval_count * len(thinking_text) / (len(thinking_text) + len(text or "")))
    output_tokens = max(0, eval_count - thinking_tokens)

    usage = {
        "input_tokens": input_tokens,
        "cached_tokens": 0,
        "output_tokens": output_tokens,
        "thinking_tokens": thinking_tokens,
    }
    return (text or "").strip(), usage


# One Go client per process: the transport is keyed by OPENCODE_GO_API_KEY, so every GoText and
# every generate_text(provider="go") can share it and its prompt-cache routing.
_GO_CLIENT: Any = None


def get_go_client() -> Any:
    """The process's OpenCode Go client, built once by `go_transport.go_client()`.

    The client is authenticated by `OPENCODE_GO_API_KEY` alone (AUDIT R6 F1): a caller's `api_key` is never
    forwarded here, so a caller's foreign key can neither authenticate a Go call nor be cached as the Go
    client's credential for the rest of the process. Raises the transport's `ValueError`
    (`OPENCODE_GO_API_KEY is not set`) before any client is built or any network call is made: a Go call never
    falls back to another provider.
    """
    global _GO_CLIENT
    if _GO_CLIENT is None:
        from newsroom.tool_loop.go_transport import go_client
        _GO_CLIENT = go_client(label="llm_provider")
    return _GO_CLIENT


def call_go(
    prompt: Union[str, list],
    model: str,
    label: str = "",
    system: Optional[str] = None,
    temperature: Optional[float] = None,
    thinking_level: Optional[str] = None,
    response_schema: Any = None,
    response_mime_type: Optional[str] = None,
    client: Any = None,
    api_key: Optional[str] = None,
) -> Tuple[str, dict, Any]:
    """Call an OpenCode Go model through the Google-compatible transport.

    Returns (text, usage_dict, resp). The client is the one `go_transport.go_client()` builds, unless a caller
    injects one (tests, comparisons). `api_key` is accepted for signature compatibility and ignored: a Go call
    is authenticated by `OPENCODE_GO_API_KEY` only (AUDIT R6 F1).
    """
    from db.llm_usage import _usage

    resolved_thinking = resolve_thinking_level(
        label=label,
        model=model,
        thinking_level=thinking_level,
        default="low",
    )
    config, clean_model = make_content_config(
        model=model,
        thinking_level=resolved_thinking,
        temperature=temperature,
        system_instruction=system,
        response_schema=response_schema,
        response_mime_type=response_mime_type,
    )

    c = client if client is not None else get_go_client()
    resp = c.models.generate_content(model=clean_model, contents=prompt, config=config)
    usage = _usage(resp)
    return (resp.text or "").strip(), usage, resp


class GoText:
    """prompt -> text through one OpenCode Go client, every call counted by a UsageMeter.

    Has the same `.model`, `.label`, callable, `.flush()` and `.meter` interface as the provider-neutral seam
    uses, so `make_llm`, press and the inbox need no signature change.
    The client is the shared per-process one from `newsroom/tool_loop/go_transport.go_client()`, authenticated by
    `OPENCODE_GO_API_KEY` only (AUDIT R6 F1: the `key` argument is kept for signature compatibility and ignored,
    so a caller's foreign key never becomes the Go client's credential); a missing key raises its `ValueError`
    instead of falling back to another provider.
    """

    def __init__(self, key=None, label="", model=None, temperature=0.7, thinking_level=None, client=None):
        self.label = label
        self.model = model or default_go_model()
        self.temperature = temperature
        self.thinking_level = resolve_thinking_level(
            label=label,
            model=self.model,
            thinking_level=thinking_level,
            default="low",
        )
        self.config, self.model_name = make_content_config(
            model=self.model,
            thinking_level=self.thinking_level,
            temperature=temperature,
        )
        self.client = client if client is not None else get_go_client()
        self.meter = UsageMeter(self.client)

    def __call__(self, prompt):
        with self.meter.labelled(self.label):
            resp = self.client.models.generate_content(
                model=self.model_name, contents=prompt,
                config=self.config)
        return (resp.text or "").strip()

    def flush(self):
        try:
            return self.meter.record(self.label, label=self.label, model=self.model_name)
        except Exception as e:                                   # logging never breaks a run
            print(f"[llm_provider] usage not recorded: {e}", flush=True)
            return None


def generate_text(
    prompt: Union[str, list],
    source: str = "llm_call",
    label: str = "",
    model: Optional[str] = None,
    provider: Optional[str] = None,
    fallback_model: Optional[str] = None,
    thinking_level: Optional[str] = None,
    temperature: Optional[float] = None,
    system: Optional[str] = None,
    response_schema: Any = None,
    response_mime_type: Optional[str] = None,
    client: Any = None,
    api_key: Optional[str] = None,
    return_usage: bool = False,
    allow_fallback: bool = True,
    log_tokens: bool = True,
    ollama_options: Optional[dict] = None,
) -> Union[str, Tuple[str, dict]]:
    """Provider-switching text generator.

    Routes to OpenCode Go (default) or local Ollama and logs token usage for every call to llm_usage.
    If return_usage=True, returns (text, usage_dict).
    A provider error is raised to the caller: there is no automatic fallback between providers (JR,
    2026-11-29) and no paid API fallback (JR, 2026-12-16). A Go weekly/monthly allowance answer, an Ollama
    connection error and an Ollama timeout all propagate. Gemini provider names/ids are refused by
    `resolve_provider`. `allow_fallback`, `fallback_model` and `api_key` stay accepted for caller compatibility
    and are no-ops.
    log_tokens=False skips the llm_usage write (tools/llm_compare.py needs it: the archive DB is read-only).
    ollama_options passes think / num_ctx / timeout through to call_ollama.
    """
    if llm_disabled():
        raise LLMDisabled(f"model calls are disabled by {NO_LLM_ENV}")
    effective_label = label or source
    prov = resolve_provider(label=effective_label, source=source, model=model, provider=provider)
    # `allow_fallback`, `fallback_model` and `api_key` are accepted for caller compatibility and are
    # deliberately unused: no path here answers one provider's error with another provider's model, and a Go
    # call is authenticated by OPENCODE_GO_API_KEY only.

    if prov == "go":
        go_model = resolve_model("go", label=effective_label, source=source, model=model)
        text, usage, _resp = call_go(
            prompt=prompt,
            model=go_model,
            label=effective_label,
            system=system,
            temperature=temperature,
            thinking_level=thinking_level,
            response_schema=response_schema,
            response_mime_type=response_mime_type,
            client=client,
            api_key=api_key,
        )
        if log_tokens:
            log_usage(
                source=source,
                label=effective_label,
                model=go_model,
                input_tokens=usage["input_tokens"],
                cached_tokens=usage["cached_tokens"],
                output_tokens=usage["output_tokens"],
                thinking_tokens=usage["thinking_tokens"],
            )
        if return_usage:
            return text, usage
        return text

    elif prov == "ollama":
        ollama_model = resolve_model("ollama", label=effective_label, source=source, model=model)
        if isinstance(prompt, list):
            messages = []
            if system:
                messages.append({"role": "system", "content": system})
            for item in prompt:
                if isinstance(item, dict):
                    messages.append(item)
                elif hasattr(item, "role") and hasattr(item, "parts"):
                    # SDK Content turn (Go transport shape)
                    text_part = "".join(getattr(p, "text", "") for p in item.parts)
                    role = "assistant" if item.role in ("model", "assistant") else "user"
                    messages.append({"role": role, "content": text_part})
                else:
                    messages.append({"role": "user", "content": str(item)})
        # A connection error or a timeout raises to the caller (JR, 2026-11-29): no fallback.
        text, usage = call_ollama(
            model=ollama_model,
            messages=messages if isinstance(prompt, list) else None,
            prompt=prompt if not isinstance(prompt, list) else None,
            system=system if not isinstance(prompt, list) else None,
            temperature=temperature,
            response_schema=response_schema,
            response_mime_type=response_mime_type,
            **(ollama_options or {}),
        )
        # Log Ollama usage
        if log_tokens:
            log_usage(
                source=source,
                label=effective_label,
                model=f"ollama/{ollama_model}",
                input_tokens=usage["input_tokens"],
                cached_tokens=0,
                output_tokens=usage["output_tokens"],
                thinking_tokens=usage["thinking_tokens"],
            )
        if return_usage:
            return text, usage
        return text
    raise ValueError(f"unsupported LLM provider {prov!r}; use 'go' or 'ollama'")


# List prices in $ per 1M tokens: (input, cached read, output+thinking). One table for every model
# Mu prices, so a Go model is never silently priced at another provider's rate (AUDIT R6 F4 Deferral 2).
# The Go ids and their rates are the same values tools/article_model_compare.py's PRICES carries; that
# tool holds the full list, this one the models Mu itself calls. A model missing from here is UNPRICED —
# estimate_cost returns None rather than a guess. Only Go allowance rows live here; the retired Gemini
# API's paid rows are gone (JR, 2026-12-16).
MODEL_PRICES: dict[str, tuple[float, float, float]] = {
    "muse-ember-1.1": (0.07, 0.002, 0.35),
    "glm-5.3-flash": (0.15, 0.03, 0.50),
    "muse-spark-1.3-contributor": (0.10, 0.002, 0.20),
    "deepseek-v4.1-flash": (0.15, 0.003, 0.60),
    # D56 primary-auditor tier (Go catalogue 2026-12-17): Kimi K3.1 Pro, Qwen4 Max, MiniMax M4,
    # and GLM-5.3. Longest-match pricing keeps GLM-5.3-Flash on its own row above.
    "kimi-k3.1-pro": (2.00, 0.20, 10.00),
    "qwen4-max": (1.50, 0.075, 4.50),
    "minimax-m4": (0.80, 0.05, 3.10),
    "glm-5.3": (1.40, 0.26, 4.40),
}

# The way a call can be "not a card charge", and the one way it can be unknown.
ALLOWANCE_NOTE = "Go allowance (not $0 free): the list price of these tokens, not cash"
UNPRICED_NOTE = "unpriced model (no per-token price known)"


def _price_for(norm: str):
    """The (model id, (input, cached, output)) a normalized model id is priced at, longest key first.

    Longest-match, so a longer id is never priced by a shorter key inside it
    (`glm-5.3-flash-preview` is priced as `glm-5.3-flash`, never as something else).
    """
    best = None
    for key, price in MODEL_PRICES.items():
        if key in norm and (best is None or len(key) > len(best[0])):
            best = (key, price)
    return best


def cost_estimate(model: str, usage: dict | None) -> dict:
    """The full answer for one call: the dollars, whether they are cash, and why.

    `estimate_cost` returns only the number, which a caller then prints. That number is a **list
    price**: for a Go model the allowance pays and no card is charged, so this dict also carries
    `cash_usd`, `basis` and a plain-language `note` (AUDIT R6 F4):

    - `basis: "allowance"` — a Go model: `usd` is what the tokens would list at, `cash_usd` is 0.0.
    - `basis: "local"`     — ollama; no API cost and no listing.
    - `basis: "unpriced"`  — no known rate (including any retired Gemini id): `usd` is None and
                             `note` says so, never another provider's numbers.
    """
    usage = usage or {}
    if not model:
        return {"usd": 0.0, "cash_usd": 0.0, "basis": "unknown", "note": "no model id"}
    norm = normalize_model_name(model).lower()
    if norm.startswith("ollama/") or norm.startswith("ollama:"):
        return {"usd": 0.0, "cash_usd": 0.0, "basis": "local", "note": ""}
    priced = _price_for(norm)
    if priced is None:
        return {"usd": None, "cash_usd": None, "basis": "unpriced", "note": UNPRICED_NOTE}
    _, (pin, pcached, pout) = priced
    inp = int(usage.get("input_tokens") or usage.get("input") or 0)
    cached = min(int(usage.get("cached_tokens") or usage.get("cached") or 0), inp)
    out = int(usage.get("output_tokens") or usage.get("output") or 0)
    think = int(usage.get("thinking_tokens") or usage.get("thinking") or 0)
    usd = ((inp - cached) * pin + cached * pcached + (out + think) * pout) / 1_000_000.0
    return {"usd": usd, "cash_usd": 0.0, "basis": "allowance", "note": ALLOWANCE_NOTE}


def estimate_cost(model: str, usage: dict) -> float | None:
    """The list price in USD of one call's tokens, or None when no rate is known for the model.

    Local models (ollama) are $0.00. A Go model is priced at its own published rate; because the Go
    allowance pays for it, that number is a list-price reference and `cash_usd` in `cost_estimate` is the
    0.0 a card is actually charged. A model missing from `MODEL_PRICES` (including any retired Gemini id)
    is None / basis 'unpriced' — never a guessed cash price. A caller that must tell allowance from
    unpriced uses `cost_estimate`; one that prints a cost may print None as "unpriced".
    """
    return cost_estimate(model, usage)["usd"]


class ProviderText:
    """Callable prompt -> text that supports 'go' and 'ollama', and .flush().

    Drop-in provider-neutral counterpart for GM agents and short tasks. A Go call goes through `GoText`
    (OpenCode Go's Google-compatible transport); the Ollama path is the keyless local HTTP API. There is no
    automatic fallback: an Ollama connection error or timeout raises, exactly as `generate_text` does (JR,
    2026-11-29), and `fallback_model`/`api_key` stay accepted as no-ops. Gemini provider names and ids are
    refused by `resolve_provider`/`resolve_model`.
    """

    def __init__(
        self,
        label: str,
        source: Optional[str] = None,
        model: Optional[str] = None,
        provider: Optional[str] = None,
        fallback_model: Optional[str] = None,
        temperature: float = 0.7,
        thinking_level: Optional[str] = None,
        client: Any = None,
        api_key: Optional[str] = None,
    ):
        self.label = label
        self.source = source or label
        self.provider = resolve_provider(label=label, source=self.source, model=model, provider=provider)
        self.model = resolve_model(self.provider, label=label, source=self.source, model=model)
        self.fallback_model = resolve_fallback_model(label=label, source=self.source, fallback_model=fallback_model)
        self.temperature = temperature
        self.thinking_level = thinking_level
        self.client = client
        self.api_key = api_key  # accepted for compatibility; never forwarded to a client
        self.calls: list[dict] = []

        # A Go call is a GoText, with the same meter/flush contract (and never a paid fallback)
        self._go_text = None
        if self.provider == "go":
            self._go_text = GoText(
                key=api_key,
                label=label,
                model=self.model,
                temperature=temperature,
                thinking_level=thinking_level,
                client=client,
            )

    def __call__(self, prompt: str) -> str:
        if self._go_text is not None:
            return self._go_text(prompt)

        # Ollama execution. A connection error or a timeout raises to the caller: no automatic fallback
        # (JR, 2026-11-29).
        text, usage = call_ollama(
            model=self.model,
            prompt=prompt,
            temperature=self.temperature,
        )
        call_row = {
            "source": self.source,
            "label": self.label,
            "model": f"ollama/{self.model}",
            "input_tokens": usage["input_tokens"],
            "cached_tokens": 0,
            "output_tokens": usage["output_tokens"],
            "thinking_tokens": usage["thinking_tokens"],
        }
        self.calls.append(call_row)
        log_usage(
            source=self.source,
            label=self.label,
            model=f"ollama/{self.model}",
            input_tokens=usage["input_tokens"],
            cached_tokens=0,
            output_tokens=usage["output_tokens"],
            thinking_tokens=usage["thinking_tokens"],
        )
        return text

    def flush(self):
        if self._go_text is not None:
            return self._go_text.flush()
        calls = list(self.calls)
        self.calls.clear()
        keys = ("input_tokens", "cached_tokens", "output_tokens", "thinking_tokens")
        return {k: sum(c.get(k, 0) for c in calls) for k in keys} | {"calls": len(calls)}
