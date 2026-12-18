"""Local Ollama embedding backend for League Memory (keyless, no paid API).

League Memory stores embeddings as PostgreSQL ``REAL[]`` vectors and ranks them by
brute-force cosine similarity. Vectors are produced locally by a keyless Ollama
embedding model (``POST /api/embed``; falls back to the older
``POST /api/embeddings`` shape when the server does not expose ``/api/embed``).

Model selection precedence (first non-empty wins):

1. ``LEAGUE_MEMORY_MODEL``
2. ``LOCAL_EMBED_MODEL``
3. ``OLLAMA_MODEL_LEAGUE_MEMORY``
4. :data:`DEFAULT_MODEL` (``qwen3-embedding:0.6b``, 1024-dimensional)

The server address comes from :func:`engines.llm_provider.get_ollama_base_url`
(``OLLAMA_HOST`` or ``http://localhost:11434``). No API key is read or sent, and
this module never downloads a model: when Ollama or the configured model is
missing it fails closed with :class:`LocalEmbeddingError` explaining what is
unavailable. Install a model manually (for example ``ollama pull
qwen3-embedding:0.6b``) before using the embedder.
"""

from __future__ import annotations

import os
from typing import Any, Callable, Dict, List, Optional, Sequence, Union

import requests

from newsroom import local_http

DEFAULT_MODEL = "qwen3-embedding:0.6b"
MODEL_ENV_VARS = ("LEAGUE_MEMORY_MODEL", "LOCAL_EMBED_MODEL", "OLLAMA_MODEL_LEAGUE_MEMORY")

DEFAULT_TIMEOUT_S = 60.0
TIMEOUT_ENV = "LOCAL_EMBED_TIMEOUT_S"
DEFAULT_BATCH_SIZE = 50

Embedding = List[float]
PostFn = Callable[..., Any]


class LocalEmbeddingError(RuntimeError):
    """Raised when the local embedding backend or model is unavailable or returns bad data."""


def default_model() -> str:
    """Resolve the configured local embedding model id (never a paid API model)."""
    for name in MODEL_ENV_VARS:
        value = os.environ.get(name)
        if value and value.strip():
            return value.strip()
    return DEFAULT_MODEL


def embedding_timeout(timeout: Optional[float] = None) -> float:
    """Per-request timeout in seconds: explicit value, then ``LOCAL_EMBED_TIMEOUT_S``, then 60s."""
    if timeout is not None:
        try:
            value = float(timeout)
            if value > 0 and value == value:
                return value
        except (TypeError, ValueError):
            pass
    raw = os.environ.get(TIMEOUT_ENV)
    if raw:
        try:
            value = float(raw)
            if value > 0 and value == value:
                return value
        except (TypeError, ValueError):
            pass
    return DEFAULT_TIMEOUT_S


def validate_local_model(model: str) -> str:
    """Validate a local embedding model tag (refuses blank and :cloud/-cloud tags)."""
    try:
        return local_http.validate_local_model(model, kind="local embedding model")
    except local_http.LocalEndpointError as exc:
        raise LocalEmbeddingError(f"local embedding unavailable: {exc}") from exc


def _base_url(base_url: Optional[str]) -> str:
    if base_url:
        raw = str(base_url)
    else:
        from engines.llm_provider import get_ollama_base_url
        raw = get_ollama_base_url()
    try:
        return local_http.validate_local_base_url(raw)
    except local_http.LocalEndpointError as exc:
        raise LocalEmbeddingError(f"local embedding unavailable: {exc}") from exc


def _error_detail(resp: Any) -> str:
    """Best-effort response body text for an error message."""
    try:
        data = resp.json()
        if isinstance(data, dict) and data.get("error"):
            return str(data["error"])
        if data is not None:
            return str(data)[:300]
    except Exception:
        pass
    try:
        text = resp.text
        if isinstance(text, str) and text.strip():
            return text.strip()[:300]
    except Exception:
        pass
    return ""


def _status_code(resp: Any) -> int:
    code = getattr(resp, "status_code", 200)
    try:
        return int(code)
    except (TypeError, ValueError):
        return 200


def _is_endpoint_missing(resp: Any) -> bool:
    """True for a bare 404 (old Ollama without /api/embed), not a JSON model-not-found 404."""
    if _status_code(resp) != 404:
        return False
    try:
        data = resp.json()
    except Exception:
        return True
    return not (isinstance(data, dict) and data.get("error"))


def _post_json(url: str, payload: Dict[str, Any], timeout: float, post: Optional[PostFn]) -> Any:
    try:
        resp = local_http.local_post(url, json=payload, timeout=timeout, post=post)
    except requests.exceptions.Timeout as exc:
        raise LocalEmbeddingError(
            f"local embedding unavailable: timed out after {timeout:g}s calling {url} "
            f"for model '{payload.get('model')}'"
        ) from exc
    except (requests.exceptions.RequestException, OSError) as exc:
        raise LocalEmbeddingError(
            f"local embedding unavailable: could not reach Ollama at {url} ({exc}); "
            f"is local Ollama running (OLLAMA_HOST) with model '{payload.get('model')}' installed?"
        ) from exc
    except local_http.LocalEndpointError as exc:
        raise LocalEmbeddingError(f"local embedding unavailable: {exc}") from exc
    if 300 <= _status_code(resp) < 400:
        raise LocalEmbeddingError(
            f"local embedding unavailable: HTTP {_status_code(resp)} redirect from {url} "
            f"refused (loopback only)"
        )
    return resp


def _raise_http_error(resp: Any, url: str, model: str) -> None:
    code = _status_code(resp)
    detail = _error_detail(resp)
    hint = ""
    if code == 404 or "not found" in detail.lower():
        hint = (
            f" Model '{model}' is probably not installed; install it manually "
            f"(for example `ollama pull {model}`) — this tool never downloads models."
        )
    suffix = f": {detail}" if detail else ""
    raise LocalEmbeddingError(
        f"local embedding unavailable: HTTP {code} from {url} for model '{model}'{suffix}.{hint}"
    )


def _as_vector(value: Any, url: str, model: str) -> Embedding:
    if not isinstance(value, (list, tuple)) or not value:
        raise LocalEmbeddingError(
            f"local embedding unavailable: {url} returned an empty or malformed vector "
            f"for model '{model}'"
        )
    try:
        return [float(x) for x in value]
    except (TypeError, ValueError) as exc:
        raise LocalEmbeddingError(
            f"local embedding unavailable: {url} returned non-numeric embedding values "
            f"for model '{model}'"
        ) from exc


def _embed_modern(
    base_url: str, model: str, texts: Sequence[str], timeout: float, post: Optional[PostFn]
) -> Optional[List[Embedding]]:
    """POST /api/embed for a batch; returns None when the server lacks this endpoint."""
    url = f"{base_url}/api/embed"
    resp = _post_json(url, {"model": model, "input": list(texts)}, timeout, post)
    if _is_endpoint_missing(resp):
        return None
    if _status_code(resp) >= 400:
        _raise_http_error(resp, url, model)
    try:
        resp.raise_for_status()
    except Exception:
        _raise_http_error(resp, url, model)
    try:
        data = resp.json()
    except Exception as exc:
        raise LocalEmbeddingError(
            f"local embedding unavailable: {url} did not return JSON for model '{model}'"
        ) from exc
    embeddings = data.get("embeddings") if isinstance(data, dict) else None
    if not isinstance(embeddings, list) or len(embeddings) != len(texts):
        raise LocalEmbeddingError(
            f"local embedding unavailable: {url} returned {type(embeddings).__name__} "
            f"for {len(texts)} input(s) and model '{model}'"
        )
    return [_as_vector(vec, url, model) for vec in embeddings]


def _embed_legacy(
    base_url: str, model: str, texts: Sequence[str], timeout: float, post: Optional[PostFn]
) -> List[Embedding]:
    """POST /api/embeddings one text at a time (older Ollama API)."""
    url = f"{base_url}/api/embeddings"
    vectors: List[Embedding] = []
    for text in texts:
        resp = _post_json(url, {"model": model, "prompt": text}, timeout, post)
        if _status_code(resp) >= 400:
            _raise_http_error(resp, url, model)
        try:
            resp.raise_for_status()
        except Exception:
            _raise_http_error(resp, url, model)
        try:
            data = resp.json()
        except Exception as exc:
            raise LocalEmbeddingError(
                f"local embedding unavailable: {url} did not return JSON for model '{model}'"
            ) from exc
        if not isinstance(data, dict) or "embedding" not in data:
            raise LocalEmbeddingError(
                f"local embedding unavailable: {url} returned no embedding for model '{model}'"
            )
        vectors.append(_as_vector(data.get("embedding"), url, model))
    return vectors


def embed_texts(
    texts: Union[str, Sequence[str]],
    model: Optional[str] = None,
    base_url: Optional[str] = None,
    batch_size: Optional[int] = None,
    timeout: Optional[float] = None,
    post: Optional[PostFn] = None,
) -> List[Embedding]:
    """Embed one or more strings locally through Ollama.

    Always returns one vector per input text. Raises :class:`LocalEmbeddingError`
    when Ollama is unreachable, the model is missing, or the response is malformed.
    No API key is read or sent and no model is downloaded.
    """
    if isinstance(texts, str):
        text_list: List[str] = [texts]
    else:
        text_list = [str(t) for t in texts]
    if not text_list:
        return []

    effective_model = validate_local_model((model or "").strip() or default_model())
    base = _base_url(base_url)
    if local_http.llm_disabled():
        raise LocalEmbeddingError(
            "local embedding unavailable: model calls are disabled (MU_NO_LLM)")
    t_out = embedding_timeout(timeout)
    try:
        b_size = int(batch_size) if batch_size is not None else DEFAULT_BATCH_SIZE
    except (TypeError, ValueError):
        b_size = DEFAULT_BATCH_SIZE
    if b_size < 1:
        b_size = DEFAULT_BATCH_SIZE

    vectors: List[Embedding] = []
    legacy = False
    for start in range(0, len(text_list), b_size):
        batch = text_list[start : start + b_size]
        if legacy:
            vectors.extend(_embed_legacy(base, effective_model, batch, t_out, post))
            continue
        modern = _embed_modern(base, effective_model, batch, t_out, post)
        if modern is None:
            legacy = True
            vectors.extend(_embed_legacy(base, effective_model, batch, t_out, post))
        else:
            vectors.extend(modern)
    return vectors
