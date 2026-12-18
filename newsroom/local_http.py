"""Shared loopback-only URL/model validation and local HTTP helpers.

Used by the local-model spike prototypes (``newsroom.local_decision``,
``newsroom.local_triage``, ``tools.local_spikes``) and by the local Ollama embedder
(``newsroom.local_embeddings``, which League Memory uses).  A request may only go to
this machine: the scheme is http(s), there is no userinfo, and the host is exactly
``localhost`` or a canonical ``ipaddress`` loopback literal.  Requests use a
``requests.Session`` with ``trust_env=False`` and ``allow_redirects=False`` so an
environment proxy or a 3xx redirect cannot carry the payload off loopback.

``MU_NO_LLM`` (``engines.llm_provider.llm_disabled``) is honoured here: callers
check :func:`llm_disabled` and fail closed without issuing a request.
"""
from __future__ import annotations

import ipaddress
from typing import Any, Callable, Optional
from urllib.parse import urlsplit


class LocalEndpointError(ValueError):
    """A local endpoint URL or model tag is not loopback/local-only."""


def validate_local_base_url(base_url: Any) -> str:
    """Return a normalised loopback base URL or raise :class:`LocalEndpointError`.

    Accepted: ``http``/``https`` with no userinfo, query or fragment, and a host of
    exactly ``localhost`` or a canonical loopback IP literal (``127.0.0.1``,
    ``::1``, ``[::1]``).  Odd numeric/hex forms and dotless names other than
    ``localhost`` are refused before any socket is opened.
    """
    raw = str(base_url or "").strip()
    if not raw:
        raise LocalEndpointError("local endpoint URL is empty")
    try:
        parts = urlsplit(raw)
    except ValueError as exc:
        raise LocalEndpointError(f"invalid local endpoint URL {raw!r}: {exc}") from exc
    scheme = parts.scheme.lower()
    if scheme not in ("http", "https"):
        raise LocalEndpointError(
            f"local endpoint URL {raw!r} must use http or https, not {parts.scheme!r}")
    if not parts.netloc or not parts.hostname:
        raise LocalEndpointError(f"local endpoint URL {raw!r} has no host")
    if parts.username is not None or parts.password is not None or "@" in parts.netloc:
        raise LocalEndpointError(f"local endpoint URL {raw!r} must not carry userinfo")
    if parts.query or parts.fragment:
        raise LocalEndpointError(f"local endpoint URL {raw!r} must not carry a query or fragment")
    try:
        parts.port
    except ValueError as exc:
        raise LocalEndpointError(f"local endpoint URL {raw!r} has an invalid port: {exc}") from exc
    host = parts.hostname.lower()
    if host != "localhost":
        try:
            address = ipaddress.ip_address(host)
        except ValueError as exc:
            raise LocalEndpointError(
                f"local endpoint host {host!r} is not loopback (localhost or a loopback IP)") from exc
        if not address.is_loopback:
            raise LocalEndpointError(
                f"local endpoint host {host!r} is not loopback; only this machine is allowed")
    path = parts.path.rstrip("/")
    return f"{scheme}://{parts.netloc}{path}"


def validate_local_model(model: Any, *, kind: str = "local model") -> str:
    """Return a stripped local Ollama model tag; refuse empty and ``:cloud``/``-cloud`` tags."""
    if not isinstance(model, str) or not model.strip():
        raise LocalEndpointError(f"{kind} tag must be non-empty")
    tag = model.strip()
    low = tag.lower()
    if low.endswith(":cloud") or low.endswith("-cloud"):
        raise LocalEndpointError(
            f"cloud model tag {tag!r} is refused; only local models may be used")
    return tag


def llm_disabled() -> bool:
    """True when ``MU_NO_LLM`` forbids model calls (fail-soft if the provider is absent)."""
    try:
        from engines.llm_provider import llm_disabled as _disabled
        return bool(_disabled())
    except Exception:  # noqa: BLE001 - a missing provider module never grants model calls
        return False


def local_post(url: str, *, json: Any = None, timeout: float,
               post: Optional[Callable[..., Any]] = None) -> Any:
    """POST to a loopback URL, or delegate to an injected test ``post`` callable.

    The default path runs through a fresh ``requests.Session`` with ``trust_env=False``
    (ignores HTTP_PROXY/HTTPS_PROXY/ALL_PROXY and netrc) and ``allow_redirects=False``
    (a 3xx is returned to the caller and never followed).
    """
    validate_local_base_url(url)
    if post is not None:
        return post(url, json=json, timeout=timeout)
    import requests

    session = requests.Session()
    session.trust_env = False
    try:
        return session.post(url, json=json, timeout=timeout, allow_redirects=False)
    finally:
        session.close()


def local_get(url: str, *, timeout: float) -> Any:
    """GET a loopback URL without environment proxies or redirects."""
    validate_local_base_url(url)
    import requests

    session = requests.Session()
    session.trust_env = False
    try:
        return session.get(url, timeout=timeout, allow_redirects=False)
    finally:
        session.close()
