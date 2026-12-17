"""Google-compatible transport for OpenCode Go.

OpenCode Go serves every text model through a Google-shaped endpoint
(`/inference/go/google/v1beta/models/<model>:generateContent`), translated to and from the
model's native API. That lets the newsroom's existing `google-genai` AFC writer path run a
Go model — `muse-spark-1.3-contributor`, `glm-5.3-flash`, … — by changing the client and the
model id, with no rewrite of the tool loop.

This is the only `google-genai` transport in the newsroom: it points the SDK at OpenCode Go
with `OPENCODE_GO_API_KEY` and never constructs a Google-endpoint client. Gemini-family model
ids are rejected rather than routed.

Facts this module encodes (spike 2026-11-12, docs/reference/MODEL_ROUTING_EVALUATION.md §7.3):

- The base URL is `https://opencode.ai/inference/go/google`.
- `x-opencode-session` is **required**; without it Go answers `400 MissingSessionID`.
- Tool schemas survive the translation: twelve models probed all returned a `functionCall`
  with intact arguments.
- Responses carry `usageMetadata.opencode.{allowance, billing_source, list_cost, tokens}`.

`opencode` is not a field in the SDK's response schema, so google-genai 2.34.0 drops it while
parsing the response (its models forbid extra fields). Accounting therefore reads the **raw**
JSON body at `client._api_client.request`, before the SDK parses it, and takes the model id
from the request path (`models/<id>:generateContent`).

Only the client construction and its per-call accounting live here. Nothing in this module calls
a model, imports the SDK at module load, or knows about articles.
"""
from __future__ import annotations

import json
import os
import sys
import time
from datetime import datetime, timezone
from urllib.parse import unquote

from engines.llm_config import is_retired_gemini_id

GO_GOOGLE_BASE_URL = "https://opencode.ai/inference/go/google"
GO_KEY_ENV = "OPENCODE_GO_API_KEY"
SESSION_ENV = "MU_GO_SESSION"

# Rejection guard: Gemini-family ids are never Go ids and must never reach Go's endpoint or a
# Google endpoint (the Gemini Developer API is retired, 2026-12-16). The shared predicate in
# engines.llm_config also catches provider-tagged forms (`go:gemini-*`, `models/gemini-*`,
# `google/gemini-*`). Every other non-empty id is served by OpenCode Go.


def _env(name: str) -> str | None:
    """Read an environment variable, then the repo's .env (pipeline.notify.env does both)."""
    value = os.environ.get(name)
    if value:
        return value
    try:
        from pipeline.notify import env
        return env(name) or None
    except Exception:
        return None


def go_api_key() -> str | None:
    """The Go subscription key, or None. It is the `oc_sk_…` key from Console > Account."""
    return _env(GO_KEY_ENV)


def go_session_id(prefix: str = "mu-compare") -> str:
    """A stable-per-process session id: Go uses it for routing and prompt caching."""
    return f"{prefix}-{os.getpid()}-{int(time.time())}"


def is_go_model(model: str) -> bool:
    """True when `model` is an OpenCode Go model id.

    Empty ids and every retired Gemini id (bare `gemini-*`/`gemini/`/`gemini:`/`gemini-*`,
    `models/gemini-*`, `google/gemini-*`, and `go:`/`ollama:`-tagged forms) are rejected by
    the shared predicate, so no Gemini id can be sent to Go or to Google's endpoint.
    """
    if not (model or "").strip():
        return False
    return not is_retired_gemini_id(model)


def go_client(api_key: str | None = None, session: str | None = None, label: str = ""):
    """A `google-genai` Client pointed at Go's Google-compatible endpoint.

    Every sync HTTP request the client makes is metered into the Go allowance ledger (see
    `record_go_call`): a real call records the allowance, list cost, billing source and tokens Go
    reported for it, and a call whose response reports no allowance records nothing at all.
    Metering reads the raw response body, because the SDK drops `usageMetadata.opencode` while
    parsing. `label` is the ledger line's label (a caller passes its own, e.g. `"social_writer"`),
    so a run's spend is attributable without reading llm_usage.

    Raises ValueError when no Go key is configured, so a caller fails loudly instead of
    sending an unauthenticated request.
    """
    key = api_key or go_api_key()
    if not key:
        raise ValueError(f"{GO_KEY_ENV} is not set")

    from google import genai
    from google.genai import types

    from newsroom import media_guard

    client = genai.Client(
        api_key=key,
        http_options=types.HttpOptions(
            base_url=GO_GOOGLE_BASE_URL,
            headers={"x-opencode-session": session or _env(SESSION_ENV) or go_session_id()},
            # A per-request timeout (P8-17): with none, google-genai hands httpx `timeout=None`, so a stalled
            # response holds the calling writer thread for ever with no log line and no usage row. The value is
            # newsroom.media_guard's, so one env var (MU_MEDIA_CALL_TIMEOUT_S) covers every media call.
            timeout=media_guard.call_timeout_ms(),
            # The same HTTP retry policy as every other media-step client (U2): retry_options() carries
            # MU_MEDIA_RETRY_ATTEMPTS (default 4) on 429/5xx with exponential-jitter backoff. The timeout above
            # still applies per attempt.
            retry_options=media_guard.retry_options(),
        ),
    )
    _account_calls(client, label)
    return client


def _field(obj, name: str):
    """One field of a usage object or dict, including the extras a model may keep off the schema.

    A raw body is a plain dict. A *parsed* `GenerateContentResponse` never carries Go's
    `opencode` block on google-genai 2.34.0 (its models forbid extra fields and the response
    converter drops unknown keys), but the OpenAI-shaped path and older SDKs can keep one in
    `model_extra` or only in `model_dump()`, and those spellings still read here.
    """
    if obj is None:
        return None
    if isinstance(obj, dict):
        return obj.get(name)
    value = getattr(obj, name, None)
    if value is not None:
        return value
    extra = getattr(obj, "model_extra", None)
    if isinstance(extra, dict) and name in extra:
        return extra[name]
    dump = getattr(obj, "model_dump", None)
    if callable(dump):
        try:
            data = dump()
        except Exception:
            data = None
        if isinstance(data, dict):
            return data.get(name)
    return None


def _number(value):
    """A float, or None when the field was absent or is not a number (`billing_source` is a string)."""
    if value is None or isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _count(value) -> int:
    """A token count; 0 when the response did not report it."""
    number = _number(value)
    return int(number) if number is not None else 0


def _first(obj, names):
    """The first of `names` `obj` carries, so a snake_case and a camelCase spelling both read."""
    for name in names:
        value = _field(obj, name)
        if value is not None:
            return value
    return None


def response_usage(resp) -> dict:
    """What one `generateContent` response reported: its tokens and Go's allowance block.

    `resp` is a parsed SDK response or the raw JSON body (a dict). Keys: `input`, `cached`,
    `output` (token counts, 0 when unreported; thinking tokens are part of the output), `cache_write`
    (a cache-creation/write token count, or None when the response does not report one — the current
    Go Google-shaped body reports `cachedContentTokenCount` only) and `allowance_usd`,
    `list_cost_usd`, `billing_source` (None when the body carries no `opencode` block). Both the
    SDK's snake_case and Go's camelCase token keys are read.
    """
    if isinstance(resp, dict):
        meta = resp.get("usage_metadata") or resp.get("usageMetadata")
    else:
        meta = None if resp is None else getattr(resp, "usage_metadata", None)
    block = _field(meta, "opencode")
    billing = _field(block, "billing_source")
    output = (_count(_first(meta, ("candidates_token_count", "candidatesTokenCount")))
              + _count(_first(meta, ("thoughts_token_count", "thoughtsTokenCount"))))
    cache_write_raw = _first(meta, (
        "cache_write_token_count", "cacheWriteTokenCount",
        "cache_creation_token_count", "cacheCreationTokenCount",
        "cache_write_tokens", "cacheWriteTokens",
    ))
    cache_write = _number(cache_write_raw)
    return {
        "input": _count(_first(meta, ("prompt_token_count", "promptTokenCount"))),
        "cached": _count(_first(meta, ("cached_content_token_count",
                                       "cachedContentTokenCount"))),
        "output": output,
        "cache_write": int(cache_write) if cache_write is not None else None,
        "allowance_usd": _number(_field(block, "allowance")),
        "list_cost_usd": _number(_field(block, "list_cost")),
        "billing_source": billing if isinstance(billing, str) else None,
    }


def record_go_call(resp, model: str = "", label: str = "") -> dict | None:
    """Append one Go allowance line for one response, or record nothing. Returns the line or None.

    `resp` is the raw JSON response body (what `_account_calls` reads) or a parsed SDK response.
    A line is written **only** when the response reports an allowance: that number is the dollars
    the call took out of the Go subscription, priced over the rolling windows by
    `tools/go_usage.py --source ledger`. The tokens ride along (`input_tokens`, `cached_tokens`,
    `output_tokens`, and `cache_write_tokens` when the response reports a cache-write count) with
    the model id and a UTC timestamp. A response that reports tokens but no allowance writes
    **nothing**: a ledger line defaulting to `0` would read as "this call cost nothing", and an
    empty ledger makes `tools/go_usage.py` say it has nothing to price (AUDIT R6 F4 Deferral 1). A
    free Go model's own reported `0` is recorded as Go reported it.
    """
    usage = response_usage(resp)
    if usage["allowance_usd"] is None:
        return None
    from newsroom.tool_loop import go_allowance
    tokens = {key: usage[key] for key in ("input", "cached", "output")}
    if usage.get("cache_write") is not None:
        tokens["cache_write"] = usage["cache_write"]
    go_allowance.record(
        at=datetime.now(timezone.utc),
        model=model or "",
        label=label,
        allowance_usd=usage["allowance_usd"],
        list_cost_usd=usage["list_cost_usd"],
        billing_source=usage["billing_source"],
        tokens=tokens,
    )
    line = {"model": model or "", "label": label,
            "allowance_usd": usage["allowance_usd"],
            "list_cost_usd": usage["list_cost_usd"],
            "billing_source": usage["billing_source"], **tokens}
    if usage.get("cache_write") is not None:
        line["cache_write_tokens"] = usage["cache_write"]
    return line


def _response_body(resp) -> dict | None:
    """The JSON object one SDK `HttpResponse` carried, or None when there is none to read."""
    body = getattr(resp, "body", None)
    if isinstance(body, (bytes, bytearray)):
        body = body.decode("utf-8", "replace")
    if not isinstance(body, str) or not body.strip():
        return None
    try:
        data = json.loads(body)
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def _model_of_path(path) -> str:
    """The model id of one request path: `models/<id>:generateContent` -> `<id>`."""
    if not isinstance(path, str) or not path:
        return ""
    tail = path.split("models/", 1)[-1]
    tail = tail.split(":", 1)[0].split("?", 1)[0].strip("/")
    return unquote(tail)


def _account_calls(client, label: str = ""):
    """Meter every sync Go request on `client` into the Go allowance ledger.

    Hooks the client's `_api_client.request` — the single point every sync `generate_content`
    (the automatic-function-calling loop and `chats` included) passes through, exactly one HTTP
    request per call — and meters the **raw JSON body** there. `usageMetadata.opencode` is not a
    field of the base SDK response schema, so google-genai 2.34.0 drops it while parsing the
    response: hooking the parsed response (the previous `models._generate_content` hook) saw no
    allowance and wrote nothing.

    So a Go call is accounted wherever it is made (the newsroom writer, the AFC tool loop,
    `engines.llm_provider.call_go`/`GoText`, the comparisons) without changing any caller.
    Accounted once per client: a second call to this function, or a `UsageMeter` around the same
    client, wraps the existing hook and never double-records a line. Streaming (`request_streamed`)
    and `client.aio` are not metered; no production code uses them.

    Metering never breaks a call: a failure to read the body prints one line and the response is
    returned untouched. A request that raised records nothing.
    """
    api = getattr(client, "_api_client", None)
    if api is None or getattr(api, "_go_ledger_hook", False):
        return client
    inner = getattr(api, "request", None)
    if not callable(inner):
        return client

    def accounted(*args, **kwargs):
        resp = inner(*args, **kwargs)
        try:
            path = args[1] if len(args) > 1 else kwargs.get("path", "")
            record_go_call(_response_body(resp), _model_of_path(path), label)
        except Exception as exc:                     # metering never stops an inference
            print(f"  (go allowance not recorded: {exc})", file=sys.stderr)
        return resp

    setattr(api, "request", accounted)
    api._go_ledger_hook = True
    return client


def client_for_model(model: str, api_key: str | None = None, go_key: str | None = None,
                     session: str | None = None, label: str = ""):
    """The OpenCode Go client for a Go model id; refuses every other model.

    The shared factory for `google-genai` callers: a Go model id (`glm-5.3-flash`,
    `muse-spark-1.3-contributor`, …) returns `go_client()` pointed at Go's Google-compatible
    endpoint. A `gemini-*` id or any other unsupported/empty id raises `ValueError`; this
    factory never constructs a Google-endpoint `genai.Client` and never reads a Gemini or
    Google API key.

    `go_key` is an OpenCode Go key; without one, `go_client()` raises
    `ValueError("OPENCODE_GO_API_KEY is not set")`. `api_key` is accepted only for backward
    compatibility with callers that still pass a Gemini key argument and is ignored: a Go
    call is authenticated by the Go key alone. `label` names the Go allowance ledger line.
    """
    if not is_go_model(model):
        raise ValueError(
            f"Unsupported model for the OpenCode Go transport: {model!r}. "
            "Only OpenCode Go model ids are served (Gemini-family ids are retired)."
        )
    return go_client(api_key=go_key, session=session, label=label)

