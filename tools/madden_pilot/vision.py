"""Vision description for the Madden spike agent (MADDEN_SPIKE_AGENT_PLAN section 2.7).

Turns one screenshot into a small text description so a spike session with no image input of
its own can reason about the screen. Two backends are supported:

* ``ollama:<tag>`` - a local Ollama model, asked through ``/api/generate`` with one ``images``
  entry. This is the live default (small model, runs beside Madden).
* ``deepseek:<model>`` - DeepSeek's OpenAI-compatible chat endpoint, sent an ``image_url``
  data-URI part. It is the fallback, and S-A confirmed the API accepts images.

Choices and overrides, in order:

* ``MU_SPIKE_VISION`` picks the backend (``ollama:qwen3.5:4b``).
* otherwise the ``live`` pick in ``data/spikes/vision_choice.json`` (written by
  ``tools.madden_pilot.vision_bench``).
* if that file is missing or unreadable the module falls back to ``ollama:qwen3.5:4b``, the
  provisional S-A live pick; a machine without that model simply gets ``VisionUnavailable``.
* ``MU_SPIKE_VISION_HEAVY`` is read by ``heavy_backend()`` for ``spike-analyze`` (U2), which
  runs a bigger model after Madden closes.
* ``MU_SPIKE_VISION_FALLBACK`` defaults to ``deepseek:deepseek-flash`` when
  ``vision_choice.json`` records ``deepseek_images: true`` and to ``none`` otherwise. It is
  tried once when the primary raises ``VisionUnavailable`` or runs past its timeout.

S-A findings this file honours: the long JSON-key prompt (and Ollama's ``format: "json"``)
makes ``qwen3.5:4b`` answer with empty strings, so the prompt here is compact and tolerant
parsing is used instead of a JSON grammar. Vision never authorises a key: the guard's
``border_highlight`` reader remains the deciding reader.

``describe`` returns a ``ScreenDescription`` for any answer it can read; a malformed answer
becomes ``kind="other"`` with the raw text in ``summary`` and never raises. It raises
``VisionUnavailable`` only when the backend cannot be reached (or the image cannot be read).
"""
from __future__ import annotations

import base64
import io
import ipaddress
import json
import os
import re
import time
from urllib.parse import urlsplit
from dataclasses import dataclass
from pathlib import Path
from typing import Any

SCREEN_KINDS = ("menu", "dialog", "hub", "gameplay", "replay_or_cutscene", "loading",
                "pause_menu", "postgame", "other")

ENV_VISION = "MU_SPIKE_VISION"
ENV_VISION_HEAVY = "MU_SPIKE_VISION_HEAVY"
ENV_VISION_FALLBACK = "MU_SPIKE_VISION_FALLBACK"
ENV_VISION_CHOICE = "MU_SPIKE_VISION_CHOICE"       # test/ops override for the choice file

PROVIDERS = ("ollama", "deepseek")
MAX_WIDTH = 1280                                    # section 2.7: enough for menu text, fast
DEFAULT_LIVE = "ollama:qwen3.5:4b"                  # S-A provisional pick, used only if no file
DEFAULT_FALLBACK = "deepseek:deepseek-flash"

ROOT = Path(__file__).resolve().parents[2]
VISION_CHOICE = ROOT / "data" / "spikes" / "vision_choice.json"

# Compact on purpose: S-A found the long JSON-key prompt (and Ollama format:"json") made
# qwen3.5:4b return empty strings on many frames.
PROMPT = (
    "Describe this Madden NFL screen. Reply with one compact JSON object and no markdown:\n"
    '{"kind":"menu|dialog|hub|gameplay|replay_or_cutscene|loading|pause_menu|postgame|other",'
    '"title":string|null,"options":[string],"selected":string|null,'
    '"overlays":[string],"warning":string|null,"summary":string}'
)

class VisionUnavailable(RuntimeError):
    """The vision backend could not be reached, refused the image, or timed out."""


@dataclass(frozen=True)
class ScreenDescription:
    kind: str            # one of SCREEN_KINDS
    title: str | None    # the heading as the model reads it
    options: tuple[str, ...]   # selectable items, in on-screen order
    selected: str | None       # the item the model sees as highlighted
    overlays: tuple[str, ...]  # e.g. "scorebug bottom-center", "network watermark top-right"
    warning: str | None        # anything about delete/online/purchase/sign-in on screen
    summary: str               # one sentence
    model: str
    seconds: float


# --------------------------------------------------------------------------- configuration
def choice_path(path: str | Path | None = None) -> Path:
    """Where the model pick lives: the override env var, else ``data/spikes/vision_choice.json``."""
    return Path(path or os.environ.get(ENV_VISION_CHOICE) or VISION_CHOICE)


def read_vision_choice(path: str | Path | None = None) -> dict:
    """The parsed choice file (``{}`` when it is missing, unreadable or not an object)."""
    target = choice_path(path)
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def default_backend() -> str:
    """The live backend: ``MU_SPIKE_VISION``, else the choice file's ``live``, else qwen3.5:4b."""
    env = os.environ.get(ENV_VISION, "").strip()
    if env:
        return env
    live = str(read_vision_choice().get("live") or "").strip()
    return live or DEFAULT_LIVE


def heavy_backend() -> str:
    """The heavier backend ``spike-analyze`` uses after Madden closes."""
    env = os.environ.get(ENV_VISION_HEAVY, "").strip()
    if env:
        return env
    heavy = str(read_vision_choice().get("heavy") or "").strip()
    return heavy or default_backend()


def fallback_backend() -> str:
    """The one-shot fallback: env override, else DeepSeek only when the file says images work."""
    env = os.environ.get(ENV_VISION_FALLBACK, "").strip()
    if env:
        return env
    choice = read_vision_choice()
    if choice.get("deepseek_images") is True:
        return str(choice.get("fallback") or DEFAULT_FALLBACK).strip() or DEFAULT_FALLBACK
    return "none"


def parse_backend(spec: str | None) -> tuple[str, str]:
    """Split ``ollama:<tag>`` / ``deepseek:<model>`` into (provider, model).

    Ollama tags carry their own colon (``qwen3.5:4b``), so only the first colon separates
    the provider from the model.
    """
    text = (spec or "").strip()
    if ":" not in text:
        raise ValueError(f"vision backend must be 'ollama:<tag>' or 'deepseek:<model>', got {spec!r}")
    provider, model = text.split(":", 1)
    provider = provider.strip().lower()
    model = model.strip()
    if provider not in PROVIDERS:
        raise ValueError(f"unknown vision backend {provider!r} (expected one of {PROVIDERS})")
    if not model:
        raise ValueError(f"vision backend {spec!r} names no model")
    return provider, model


def resolve_backend(backend: str | None = None, model: str | None = None) -> str:
    """A full backend spec, applying a ``model`` override to the resolved provider."""
    spec = (backend or default_backend()).strip()
    if not spec:
        raise ValueError("no vision backend configured")
    if model:
        provider = spec.split(":", 1)[0].strip().lower()
        spec = f"{provider}:{model.strip()}"
    parse_backend(spec)                            # validate early
    return spec


# --------------------------------------------------------------------------- image input
def image_bytes(png: str | Path, width: int = MAX_WIDTH) -> bytes:
    """PNG bytes of the frame, downscaled to at most ``width`` px wide (section 2.7)."""
    from PIL import Image

    try:
        with Image.open(png) as opened:
            img = opened.convert("RGB")
    except (OSError, ValueError) as exc:
        raise VisionUnavailable(f"cannot read frame {png!s}: {exc}") from exc
    if img.width > width:
        height = max(1, round(img.height * width / img.width))
        resample = getattr(getattr(Image, "Resampling", Image), "LANCZOS")
        img = img.resize((width, height), resample)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def image_data_uri(png: str | Path, width: int = MAX_WIDTH) -> str:
    """The frame as a ``data:image/png;base64,...`` URI (used by the DeepSeek request)."""
    return "data:image/png;base64," + base64.b64encode(image_bytes(png, width)).decode("ascii")


# --------------------------------------------------------------------------- backend calls
def _ollama_text(client: Any, model: str, prompt: str, b64: str, timeout: float) -> str:
    if client is not None:
        generate = getattr(client, "generate", None)
        if generate is not None:
            return generate(model=model, prompt=prompt, images=[b64], timeout=timeout)
        if callable(client):
            return client(model, prompt, b64)
        raise TypeError("ollama client has no generate()")
    import requests

    from engines.llm_provider import get_ollama_base_url

    url = get_ollama_base_url().rstrip("/") + "/api/generate"
    # No format:"json": S-A showed it breaks qwen3.5:4b's answers.
    resp = requests.post(url, json={"model": model, "prompt": prompt, "images": [b64],
                                    "stream": False, "options": {"temperature": 0}},
                         timeout=timeout)
    resp.raise_for_status()
    return str(resp.json().get("response") or "")


def _deepseek_content(message: Any) -> str:
    content = message.get("content") if isinstance(message, dict) else getattr(message, "content", None)
    if isinstance(content, list):
        return " ".join(str(part.get("text", "") if isinstance(part, dict) else part)
                        for part in content).strip()
    return str(content or "")


def _deepseek_text(client: Any, model: str, prompt: str, b64: str, timeout: float) -> str:
    if client is None:
        from newsroom.tool_loop.openai_loop import build_default_client
        client = build_default_client("deepseek", max_retries=0)
    chat = getattr(client, "chat", None)
    if chat is None:
        raise TypeError("deepseek client has no chat.completions")
    response = chat.completions.create(
        model=model,
        messages=[{"role": "user", "content": [
            {"type": "text", "text": prompt},
            {"type": "image_url",
             "image_url": {"url": "data:image/png;base64," + b64}},
        ]}],
        temperature=0,
        timeout=timeout,
    )
    choices = response.get("choices") if isinstance(response, dict) else getattr(response, "choices", None)
    if not choices:
        return ""
    first = choices[0]
    message = first.get("message") if isinstance(first, dict) else getattr(first, "message", None)
    return _deepseek_content(message)


def _answer(spec: str, prompt: str, b64: str, timeout: float, client: Any) -> tuple[str, float]:
    """Call one backend once. Any transport/client failure becomes ``VisionUnavailable``."""
    provider, model = parse_backend(spec)
    start = time.monotonic()
    try:
        if provider == "ollama":
            text = _ollama_text(client, model, prompt, b64, timeout)
        else:
            text = _deepseek_text(client, model, prompt, b64, timeout)
    except VisionUnavailable:
        raise
    except Exception as exc:  # requests/httpx/openai/OS errors all mean "could not reach it"
        raise VisionUnavailable(f"{spec} unavailable: {type(exc).__name__}: {exc}") from exc
    seconds = time.monotonic() - start
    if seconds > timeout:
        raise VisionUnavailable(f"{spec} timed out after {seconds:.1f}s (limit {timeout:g}s)")
    return str(text or ""), seconds


def request_text(png: str | Path, *, backend: str | None = None, model: str | None = None,
                 prompt: str = PROMPT, timeout: float = 30.0,
                 client: Any = None) -> tuple[str, float, str]:
    """Ask one backend one prompt about a frame.

    Returns (answer, seconds, backend spec). Used by ``describe`` and by ``vision_bench``'s
    targeted scorebug-layout prompt. Raises ``VisionUnavailable`` when the backend fails.
    ``client`` is a test seam: an object with ``generate`` (Ollama) and/or ``chat.completions``
    (DeepSeek); production passes None and the module builds the real call.
    """
    spec = resolve_backend(backend, model)
    b64 = base64.b64encode(image_bytes(png)).decode("ascii")
    text, seconds = _answer(spec, prompt, b64, timeout, client)
    return text, seconds, spec


# --------------------------------------------------------------------------- answer parsing
def extract_json(text: str) -> Any:
    """The first JSON object/array in an answer, tolerating code fences and prose; else None."""
    raw = (text or "").strip()
    if not raw:
        return None
    fence = re.search(r"```(?:json)?\s*(.*?)```", raw, re.IGNORECASE | re.DOTALL)
    if fence:
        raw = fence.group(1).strip()
    try:
        return json.loads(raw)
    except ValueError:
        pass
    for opener, closer in (("{", "}"), ("[", "]")):
        start, end = raw.find(opener), raw.rfind(closer)
        if start != -1 and end > start:
            try:
                return json.loads(raw[start:end + 1])
            except ValueError:
                continue
    return None


def _string(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _strings(value: Any) -> tuple[str, ...]:
    if value is None:
        return ()
    if isinstance(value, str):
        return (value.strip(),) if value.strip() else ()
    if isinstance(value, (list, tuple)):
        return tuple(text for text in (str(item).strip() for item in value) if text)
    text = str(value).strip()
    return (text,) if text else ()


def _coerce_kind(value: Any) -> str:
    kind = _string(value)
    kind = kind.lower() if kind else ""
    return kind if kind in SCREEN_KINDS else "other"


def parse_answer(text: str, model: str, seconds: float) -> ScreenDescription:
    """Build a ``ScreenDescription``; a malformed answer goes to kind "other", never raises."""
    obj = extract_json(text)
    if not isinstance(obj, dict):
        raw = (text or "").strip() or "(empty answer)"
        return ScreenDescription("other", None, (), None, (), None, raw, model, seconds)
    return ScreenDescription(
        kind=_coerce_kind(obj.get("kind")),
        title=_string(obj.get("title")),
        options=_strings(obj.get("options")),
        selected=_string(obj.get("selected")),
        overlays=_strings(obj.get("overlays")),
        warning=_string(obj.get("warning")),
        summary=_string(obj.get("summary")) or "",
        model=model,
        seconds=seconds,
    )


# --------------------------------------------------------------------------- public entry
def describe(png: str | Path, *, backend: str | None = None, model: str | None = None,
             timeout: float = 30.0, client: Any = None) -> ScreenDescription:
    """Describe one frame with the live backend, falling back once as configured (section 2.7).

    ``model`` overrides the model part of the chosen backend. The returned ``model`` field
    names the backend that answered (for example ``deepseek:deepseek-flash``).
    """
    spec = resolve_backend(backend, model)
    b64 = base64.b64encode(image_bytes(png)).decode("ascii")
    try:
        text, seconds = _answer(spec, PROMPT, b64, timeout, client)
    except VisionUnavailable:
        fallback = fallback_backend()
        if not fallback or fallback.strip().lower() == "none" or fallback.strip() == spec:
            raise
        fb_spec = resolve_backend(fallback)
        text, seconds = _answer(fb_spec, PROMPT, b64, timeout, client)
        spec = fb_spec
    return parse_answer(text, spec, seconds)


# --------------------------------------------------------------------------- structured VLM
# PILOT_AGENTIC_PLAN §2.5: a typed, budgeted, JSON-only frame-query adapter. Existing
# describe()/request_text()/parse_answer() behaviour above is unchanged; this section adds the
# structured path for the agent/supervisor layers.
ENV_VLM = "MU_PILOT_VLM"
ENV_VLM_CLOUD = "MU_PILOT_VLM_CLOUD"
ENV_VLM_BUDGET_USD = "MU_PILOT_VLM_BUDGET_USD"
ENV_VLM_MAX_CALLS = "MU_PILOT_VLM_MAX_CALLS"
ENV_VLM_TIMEOUT_S = "MU_PILOT_VLM_TIMEOUT_S"
DEFAULT_VLM = "ollama:qwen3.5:4b"
STRUCTURED_PROVIDERS = ("ollama", "deepseek", "openai")
CLOUD_PROVIDERS = ("deepseek", "openai")
MAX_STRUCTURED_IMAGES = 2
MAX_OUTPUT_TOKENS = 220
DEFAULT_BUDGET_USD = 0.25
DEFAULT_MAX_CALLS = 20
DEFAULT_TIMEOUT_LOCAL_S = 20.0
DEFAULT_TIMEOUT_CLOUD_S = 15.0

STRUCTURED_PROMPT = (
    "You are the exception-frame reader for a Madden NFL 27 pilot. The deterministic OCR/catalog "
    "pipeline could not settle this frame. Reply with ONE compact JSON object and no markdown, "
    "using only these keys: "
    '{"screen": string|null, "novel": {"summary": string, "kind": string, "hazards": [string]}|null, '
    '"confidence": number 0..1, "options": [{"label": string, "box": [x,y,w,h]}], '
    '"selected": string|null, "recovery": string|null, "reason": string, "evidence": [string]}. '
    "screen must be one of the supplied known_screens or null; recovery must be one of the "
    "supplied allowed_recoveries or null. You propose only; the deterministic executor checks "
    "every action and may ignore your answer."
)


def _env_value(env: Any, name: str, default: str | None = None) -> str | None:
    source = os.environ if env is None else env
    value = source.get(name) if hasattr(source, "get") else None
    if value is None:
        return default
    text = str(value).strip()
    return text if text else default


def cloud_allowed(env: Any = None) -> bool:
    """Whether a non-local structured provider may be called (default False).

    ``MU_PILOT_VLM_CLOUD`` is opt-in: unset/0/false means exception frames stay local.
    """
    raw = (_env_value(env, ENV_VLM_CLOUD, "") or "").strip().lower()
    return raw in ("1", "true", "yes", "on")


def structured_backend(env: Any = None) -> str:
    """The structured VLM backend: ``MU_PILOT_VLM`` (default ``ollama:qwen3.5:4b``) or ``none``."""
    raw = _env_value(env, ENV_VLM, None)
    if raw is None:
        return DEFAULT_VLM
    raw = raw.strip()
    if not raw or raw.lower() == "none":
        return "none"
    if ":" not in raw:
        raise ValueError(f"structured VLM backend must be 'ollama:<tag>', 'deepseek:<model>', "
                         f"'openai:<model>' or 'none', got {raw!r}")
    provider, model = raw.split(":", 1)
    provider, model = provider.strip().lower(), model.strip()
    if provider not in STRUCTURED_PROVIDERS:
        raise ValueError(f"unknown structured VLM provider {provider!r} "
                         f"(expected one of {STRUCTURED_PROVIDERS} or none)")
    if not model:
        raise ValueError(f"structured VLM backend {raw!r} names no model")
    return f"{provider}:{model}"


def _parse_structured(spec: str) -> tuple[str, str]:
    text = (spec or "").strip()
    if not text or text.lower() == "none":
        raise VisionUnavailable("no structured VLM backend configured (none)")
    if ":" not in text:
        raise ValueError(f"structured VLM backend must carry a provider prefix, got {spec!r}")
    provider, model = text.split(":", 1)
    provider, model = provider.strip().lower(), model.strip()
    if provider not in STRUCTURED_PROVIDERS:
        raise ValueError(f"unknown structured VLM provider {provider!r}")
    if not model:
        raise ValueError(f"structured VLM backend {spec!r} names no model")
    return provider, model


def structured_timeout(spec: str, env: Any = None) -> float:
    """Configured timeout: ``MU_PILOT_VLM_TIMEOUT_S`` else 20 s local / 15 s cloud."""
    raw = _env_value(env, ENV_VLM_TIMEOUT_S, "")
    if raw:
        try:
            value = float(raw)
            if value > 0:
                return value
        except ValueError:
            pass
    provider = str(spec or "").split(":", 1)[0].strip().lower()
    return DEFAULT_TIMEOUT_CLOUD_S if provider in CLOUD_PROVIDERS else DEFAULT_TIMEOUT_LOCAL_S


def _recovery_ids() -> tuple[str, ...]:
    from tools.madden_pilot.recovery import IDS
    return IDS


def build_query_prompt(query: Any) -> str:
    """The JSON-only structured prompt for a ``vlm_schema.FrameQuery`` (or a dict)."""
    def field(name: str, default: Any) -> Any:
        if isinstance(query, dict):
            return query.get(name, default)
        return getattr(query, name, default)

    payload = {
        "task": field("task", ""),
        "known_screens": list(field("known_screens", ()) or ()),
        "expected_next": list(field("expected_next", ()) or ()),
        "ocr_lines": list(field("ocr_lines", ()) or ()),
        "context": dict(field("context", {}) or {}),
        "crops": [dict(item) if isinstance(item, dict) else str(item)
                  for item in (field("crops", ()) or ())],
        "allowed_recoveries": list(_recovery_ids()),
    }
    return STRUCTURED_PROMPT + "\n\nQUERY_JSON:\n" + json.dumps(payload, ensure_ascii=False)


def _image_b64_list(png: str | Path | None, crop_pngs: Any) -> list[str]:
    images: list[str] = []
    if png is not None:
        images.append(base64.b64encode(image_bytes(png)).decode("ascii"))
    for crop in crop_pngs or []:
        if len(images) >= MAX_STRUCTURED_IMAGES:
            break
        if crop is None:
            continue
        path = crop.get("png") if isinstance(crop, dict) else crop
        if not path:
            continue
        images.append(base64.b64encode(image_bytes(path)).decode("ascii"))
    return images[:MAX_STRUCTURED_IMAGES]


def _ollama_structured(client: Any, model: str, prompt: str, images: list[str],
                       timeout: float, max_tokens: int) -> tuple[str, float | None, float | None]:
    options = {"temperature": 0, "num_predict": int(max_tokens)}
    if client is not None:
        generate = getattr(client, "generate", None)
        if generate is None:
            raise TypeError("ollama client has no generate()")
        answer = generate(model=model, prompt=prompt, images=images, timeout=timeout,
                          options=options, think=False)
        if isinstance(answer, dict):
            return (str(answer.get("response") or ""), answer.get("prompt_eval_count"),
                    answer.get("eval_count"))
        return str(answer or ""), None, None
    import requests

    from engines.llm_provider import get_ollama_base_url

    url = get_ollama_base_url().rstrip("/") + "/api/generate"
    # Non-thinking: `think: false` (Ollama) and num_predict capped by the query.
    resp = requests.post(url, json={"model": model, "prompt": prompt, "images": images,
                                    "stream": False, "think": False, "options": options},
                         timeout=timeout)
    resp.raise_for_status()
    body = resp.json()
    return (str(body.get("response") or ""), body.get("prompt_eval_count"),
            body.get("eval_count"))


def _usage_from_response(response: Any) -> tuple[float | None, float | None]:
    usage = response.get("usage") if isinstance(response, dict) else getattr(response, "usage", None)
    if usage is None:
        return None, None
    def pick(*names: str) -> float | None:
        for name in names:
            if isinstance(usage, dict) and usage.get(name) is not None:
                return usage.get(name)
            value = getattr(usage, name, None) if not isinstance(usage, dict) else None
            if value is not None:
                return value
        return None
    return pick("prompt_tokens", "input_tokens"), pick("completion_tokens", "output_tokens")


def _is_ambiguous_numeric_host(host: str) -> bool:
    """True for inet_aton-style numeric spellings, canonical IPs already excluded."""
    name = host.rstrip(".")
    if not name:
        return False
    labels = name.split(".")
    if any(not label for label in labels):
        return True
    for label in labels:
        if label.isdigit():
            continue
        if label.startswith("0x"):
            body = label[2:]
            if body and all(ch in "0123456789abcdef" for ch in body):
                continue
        return False
    return True


def _is_local_endpoint(url: str) -> bool:
    """True only for an explicit loopback/private/local OpenAI-compatible endpoint."""
    try:
        host = (urlsplit(url).hostname or "").strip().lower()
    except ValueError:
        return False
    if not host:
        return False
    # Refuse any non-ASCII host before every local allowance, including ``.local``: the
    # HTTP client IDNA-normalises characters such as U+3002/U+FF0E/U+FF61 to '.', so a
    # string like ``evil\u3002example.local`` or ``8\u30028\u30028\u30028`` would pass
    # here while the wire request goes to another host. The host checked must be the
    # plain-ASCII host the client actually contacts.
    if not host.isascii():
        return False
    if host in ("localhost", "127.0.0.1", "::1") or host.endswith(".local"):
        return True
    try:
        return not ipaddress.ip_address(host).is_global
    except ValueError:
        pass
    # Noncanonical numeric hosts (single decimal/hex/octal, short or dotted forms) are
    # ambiguous network addresses, never a dotless local hostname.
    if _is_ambiguous_numeric_host(host):
        return False
    return "." not in host


def _normalised_endpoint(url: str) -> str:
    return str(url or "").strip().rstrip("/")


def _validate_go_endpoint(url: str) -> str:
    """Validate the resolved OpenCode Go endpoint (default or env override).

    The cloud structured route may only target the OpenCode Go origin (any path on
    ``opencode.ai`` for the documented balance-billed override) or an explicit
    local/private endpoint; arbitrary public hosts, credentials URLs and cleartext
    remote URLs are refused before any client is built.
    """
    text = str(url or "").strip()
    if not text:
        raise VisionUnavailable("OpenCode Go route resolved no base URL")
    try:
        parts = urlsplit(text)
        host = (parts.hostname or "").strip().lower()
    except ValueError as exc:
        raise VisionUnavailable(f"invalid OpenCode Go base URL {url!r}: {exc}") from exc
    if parts.scheme not in ("http", "https") or not host:
        raise VisionUnavailable(f"invalid OpenCode Go base URL {url!r}")
    if parts.username or parts.password:
        raise VisionUnavailable(f"OpenCode Go base URL must not carry credentials: {url!r}")
    if _is_local_endpoint(text):
        return text
    if parts.scheme != "https":
        raise VisionUnavailable(f"OpenCode Go base URL must use https: {url!r}")
    if not (host == "opencode.ai" or host.endswith(".opencode.ai")):
        raise VisionUnavailable(
            f"OpenCode Go base URL host {host!r} is not an approved opencode.ai endpoint")
    return text


def _structured_route(provider: str, model: str,
                      env: Any = None) -> tuple[str, str, dict[str, str | None] | None]:
    """Validate and resolve an approved structured route.

    Returns ``(provider, model, endpoint)`` where ``endpoint`` carries the
    explicitly validated ``base_url``/``api_key`` binding for an SDK route (``None``
    for local ``ollama``). Approved routes are local ``ollama``, OpenCode Go for
    ``deepseek:`` (its direct ``DEEPSEEK_BASE_URL`` paid override is rejected, its
    resolved ``OPENCODE_GO_BASE_URL`` override is validated and bound, and the Go
    route translates the deprecated ``deepseek-flash`` alias to
    ``deepseek-v4.1-flash``), and an explicitly configured local OpenAI-compatible
    ``openai:`` endpoint (never the paid OpenAI SDK default). Caller ``env`` is the
    authority when supplied; a disagreeing ambient process/dotenv override is
    refused rather than re-read by the client builder.
    """
    if provider == "deepseek":
        direct_env = _env_value(env, "DEEPSEEK_BASE_URL", "") or ""
        try:
            from newsroom.tool_loop import openai_loop
        except Exception:                     # noqa: BLE001
            openai_loop = None
        if not direct_env and openai_loop is not None:
            try:
                direct_env = str(openai_loop._env("DEEPSEEK_BASE_URL") or "")
            except Exception:                 # noqa: BLE001
                direct_env = ""
        if direct_env.strip():
            raise VisionUnavailable(
                "direct DeepSeek endpoint is not an approved structured VLM route; use the "
                "OpenCode Go route (unset DEEPSEEK_BASE_URL) or a local endpoint")
        try:
            if openai_loop is not None:
                from newsroom.tool_loop.openai_loop import apply_model_alias
                model = apply_model_alias(model, "opencode-go")
            elif model == "deepseek-flash":
                model = "deepseek-v4.1-flash"
        except Exception:                     # noqa: BLE001 - alias helper unavailable: unchanged
            if model == "deepseek-flash":
                model = "deepseek-v4.1-flash"
        default_go = "https://opencode.ai/inference/go/openai/v1"
        if openai_loop is not None:
            try:
                default_go = str(openai_loop.PROVIDER_ENDPOINTS["opencode-go"][1])
            except Exception:                 # noqa: BLE001
                pass
        ambient_go = ""
        if openai_loop is not None:
            try:
                ambient_go = str(openai_loop._env("OPENCODE_GO_BASE_URL") or "").strip()
            except Exception:                 # noqa: BLE001
                ambient_go = ""
        if env is not None:
            caller_go = (_env_value(env, "OPENCODE_GO_BASE_URL", "") or "").strip()
            go_url = caller_go or default_go
            if ambient_go and _normalised_endpoint(ambient_go) != _normalised_endpoint(go_url):
                raise VisionUnavailable(
                    f"OpenCode Go base URL {go_url!r} disagrees with OPENCODE_GO_BASE_URL "
                    f"{ambient_go!r} in the process environment")
        else:
            go_url = ambient_go or default_go
        go_url = _validate_go_endpoint(go_url)
        caller_key = ""
        if env is not None:
            caller_key = (_env_value(env, "OPENCODE_GO_API_KEY", "") or "").strip()
        return "opencode-go", model, {"base_url": go_url, "api_key": caller_key or None}
    if provider == "openai":
        base_url = (_env_value(env, "OPENAI_BASE_URL", "") or "").strip()
        try:
            from newsroom.tool_loop import openai_loop
        except Exception:                     # noqa: BLE001
            openai_loop = None
        ambient_url = ""
        if openai_loop is not None:
            try:
                ambient_url = str(openai_loop._env("OPENAI_BASE_URL") or "").strip()
            except Exception:                 # noqa: BLE001
                ambient_url = ""
        if not base_url and env is None:
            base_url = ambient_url
        if not base_url:
            raise VisionUnavailable(
                "openai structured route requires an explicit local OPENAI_BASE_URL; the paid "
                "OpenAI SDK default is refused")
        if not _is_local_endpoint(base_url):
            raise VisionUnavailable(
                f"openai structured route refuses non-local endpoint {base_url!r}; configure a "
                "local OpenAI-compatible server")
        if env is not None and ambient_url and \
                _normalised_endpoint(ambient_url) != _normalised_endpoint(base_url):
            raise VisionUnavailable(
                f"openai structured route base URL {base_url!r} disagrees with "
                f"OPENAI_BASE_URL {ambient_url!r} in the process environment; refusing")
        key = ""
        if env is not None:
            key = (_env_value(env, "OPENAI_API_KEY", "") or "").strip()
        elif openai_loop is not None:
            try:
                key = str(openai_loop._env("OPENAI_API_KEY") or "").strip()
            except Exception:                 # noqa: BLE001
                key = ""
        return provider, model, {"base_url": base_url, "api_key": key or "local"}
    return provider, model, None


def _openai_structured(client: Any, provider: str, model: str, prompt: str,
                       images: list[str], timeout: float,
                       max_tokens: int, endpoint: dict[str, Any] | None = None
                       ) -> tuple[str, float | None, float | None]:
    if client is None:
        from newsroom.tool_loop.openai_loop import build_default_client
        build_provider = "opencode-go" if provider == "deepseek" else provider
        base_url = (endpoint or {}).get("base_url")
        api_key = (endpoint or {}).get("api_key")
        if not base_url:
            raise VisionUnavailable(f"{provider} structured route has no validated base URL")
        client = build_default_client(build_provider, max_retries=0,
                                      base_url=base_url, api_key=api_key)
    chat = getattr(client, "chat", None)
    if chat is None:
        raise TypeError(f"{provider} client has no chat.completions")
    content: list[dict] = [{"type": "text", "text": prompt}]
    for b64 in images:
        content.append({"type": "image_url",
                        "image_url": {"url": "data:image/png;base64," + b64}})
    kwargs: dict[str, Any] = {
        "model": model,
        "messages": [{"role": "user", "content": content}],
        "temperature": 0,
        "max_tokens": int(max_tokens),
        "timeout": timeout,
    }
    if provider == "openai":
        # OpenAI-compatible local/vLLM servers: disable Qwen-style thinking via chat template
        # kwargs (DeepSeek's route has no such toggle; it runs at temperature 0 with a token cap).
        kwargs["extra_body"] = {"chat_template_kwargs": {"enable_thinking": False}}
    response = chat.completions.create(**kwargs)
    choices = response.get("choices") if isinstance(response, dict) else getattr(response, "choices", None)
    if not choices:
        return "", None, None
    first = choices[0]
    message = first.get("message") if isinstance(first, dict) else getattr(first, "message", None)
    input_tokens, output_tokens = _usage_from_response(response)
    return _deepseek_content(message), input_tokens, output_tokens


def structured_call_usage(query: Any, png: str | Path | None, crop_pngs: Any = None,
                          timeout: float | None = None, *, client: Any = None,
                          backend: str | None = None, env: Any = None,
                          prompt: str | None = None) -> tuple[str, float, str, dict]:
    """One structured frame-query call. Returns ``(text, seconds, backend, usage)``.

    Raises ``VisionUnavailable`` when the backend is ``none``, cloud is disabled
    (``MU_PILOT_VLM_CLOUD=0``), or the call fails/times out. ``usage`` carries
    ``input_tokens`` / ``output_tokens`` (nullable) and ``max_output_tokens``.
    """
    try:
        spec = structured_backend(env) if backend is None else backend
        provider, model = _parse_structured(spec)
    except VisionUnavailable:
        raise
    except ValueError as exc:
        raise VisionUnavailable(f"invalid structured VLM backend: {exc}") from exc
    if provider in CLOUD_PROVIDERS and not cloud_allowed(env):
        raise VisionUnavailable(
            f"cloud VLM disabled: {spec} is non-local and MU_PILOT_VLM_CLOUD=0 (opt in to allow)")
    provider, model, endpoint = _structured_route(provider, model, env)
    max_out = MAX_OUTPUT_TOKENS
    if query is not None:
        raw_max = query.get("max_output_tokens") if isinstance(query, dict) else getattr(query, "max_output_tokens", None)
        try:
            if raw_max:
                max_out = max(1, min(MAX_OUTPUT_TOKENS, int(raw_max)))
        except (TypeError, ValueError):
            pass
    images = _image_b64_list(png, crop_pngs)
    if not images:
        raise VisionUnavailable("no frame image to send to the structured VLM")
    if timeout is None:
        timeout = structured_timeout(spec, env)
    text_prompt = prompt if prompt is not None else build_query_prompt(query)
    start = time.monotonic()
    try:
        if provider == "ollama":
            text, in_tok, out_tok = _ollama_structured(client, model, text_prompt, images,
                                                       timeout, max_out)
        else:
            text, in_tok, out_tok = _openai_structured(client, provider, model, text_prompt,
                                                       images, timeout, max_out, endpoint)
    except VisionUnavailable:
        raise
    except Exception as exc:  # noqa: BLE001 - any transport/client failure is unavailable
        raise VisionUnavailable(f"{spec} unavailable: {type(exc).__name__}: {exc}") from exc
    seconds = time.monotonic() - start
    if seconds > timeout:
        raise VisionUnavailable(f"{spec} timed out after {seconds:.1f}s (limit {timeout:g}s)")
    usage = {"input_tokens": in_tok, "output_tokens": out_tok, "max_output_tokens": max_out}
    return str(text or ""), seconds, spec, usage


def structured_call(query: Any, png: str | Path | None, crop_pngs: Any = None,
                    timeout: float | None = None, *, client: Any = None,
                    backend: str | None = None, env: Any = None,
                    prompt: str | None = None) -> tuple[str, float, str]:
    """``(text, seconds, backend)`` wrapper around :func:`structured_call_usage`."""
    text, seconds, spec, _usage = structured_call_usage(
        query, png, crop_pngs, timeout, client=client, backend=backend, env=env, prompt=prompt)
    return text, seconds, spec
