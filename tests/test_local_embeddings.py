"""Offline unit tests for the local Ollama embedding backend (newsroom/local_embeddings.py)."""

import json
import os
from unittest import mock

import pytest
import requests

from newsroom import local_embeddings
from newsroom.local_embeddings import (
    DEFAULT_MODEL,
    LocalEmbeddingError,
    default_model,
    embed_texts,
    embedding_timeout,
)

_NO_JSON = object()


class FakeResponse:
    """Minimal requests.Response stand-in for the local Ollama HTTP API."""

    def __init__(self, status_code=200, payload=None, text=None):
        self.status_code = status_code
        self._payload = payload
        if text is not None:
            self.text = text
        elif payload is not None and payload is not _NO_JSON:
            self.text = json.dumps(payload)
        else:
            self.text = ""

    def json(self):
        if self._payload is _NO_JSON:
            raise ValueError("no JSON body")
        return self._payload

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(f"HTTP {self.status_code}")


def test_default_model_is_local_and_env_configurable():
    assert DEFAULT_MODEL == "qwen3-embedding:0.6b"
    with mock.patch.dict(os.environ, {}, clear=True):
        assert default_model() == "qwen3-embedding:0.6b"
    with mock.patch.dict(os.environ, {"OLLAMA_MODEL_LEAGUE_MEMORY": "embeddinggemma:latest"}, clear=True):
        assert default_model() == "embeddinggemma:latest"
    with mock.patch.dict(
        os.environ,
        {"LOCAL_EMBED_MODEL": "local-b", "OLLAMA_MODEL_LEAGUE_MEMORY": "local-c"},
        clear=True,
    ):
        assert default_model() == "local-b"
    with mock.patch.dict(
        os.environ,
        {"LEAGUE_MEMORY_MODEL": "local-a", "LOCAL_EMBED_MODEL": "local-b"},
        clear=True,
    ):
        assert default_model() == "local-a"


def test_embedding_timeout_env_and_override():
    with mock.patch.dict(os.environ, {}, clear=True):
        assert embedding_timeout() == 60.0
        assert embedding_timeout(12.5) == 12.5
    with mock.patch.dict(os.environ, {local_embeddings.TIMEOUT_ENV: "9"}, clear=True):
        assert embedding_timeout() == 9.0
        assert embedding_timeout(3) == 3.0
    with mock.patch.dict(os.environ, {local_embeddings.TIMEOUT_ENV: "bad"}, clear=True):
        assert embedding_timeout() == 60.0


def test_embed_texts_uses_local_ollama_embed_endpoint_keyless():
    calls = []

    def fake_post(url, json=None, timeout=None, **kwargs):
        calls.append((url, json, timeout, kwargs))
        batch = json["input"]
        return FakeResponse(
            200,
            {"model": json["model"], "embeddings": [[0.1, 0.2] for _ in batch]},
        )

    vectors = embed_texts(
        ["hello", "world"],
        model="qwen3-embedding:0.6b",
        base_url="http://localhost:11434/",
        timeout=12.0,
        post=fake_post,
    )
    assert vectors == [[0.1, 0.2], [0.1, 0.2]]
    assert len(calls) == 1
    url, payload, timeout, kwargs = calls[0]
    assert url == "http://localhost:11434/api/embed"
    assert payload == {"model": "qwen3-embedding:0.6b", "input": ["hello", "world"]}
    assert timeout == 12.0
    assert "headers" not in kwargs and "auth" not in kwargs


def test_embed_texts_batches_and_single_string():
    calls = []

    def fake_post(url, json=None, timeout=None, **kwargs):
        calls.append(json["input"])
        return FakeResponse(
            200,
            {"embeddings": [[float(len(t)), 1.0] for t in json["input"]]},
        )

    vectors = embed_texts(["a", "bb", "ccc"], batch_size=2, post=fake_post)
    assert calls == [["a", "bb"], ["ccc"]]
    assert vectors == [[1.0, 1.0], [2.0, 1.0], [3.0, 1.0]]

    calls.clear()
    one = embed_texts("solo", post=fake_post)
    assert calls == [["solo"]]
    assert one == [[4.0, 1.0]]
    assert embed_texts([], post=fake_post) == []


def test_embed_texts_default_base_url_comes_from_ollama_host():
    seen = {}

    def fake_post(url, json=None, timeout=None, **kwargs):
        seen["url"] = url
        return FakeResponse(200, {"embeddings": [[1.0, 0.0]]})

    with mock.patch.dict(os.environ, {"OLLAMA_HOST": "http://localhost:11434"}, clear=False):
        assert embed_texts(["x"], post=fake_post) == [[1.0, 0.0]]
    assert seen["url"] == "http://localhost:11434/api/embed"
    with mock.patch.dict(os.environ, {"OLLAMA_HOST": "http://192.168.1.10:11434"}, clear=False):
        with pytest.raises(LocalEmbeddingError):
            embed_texts(["x"], post=fake_post)


def test_embed_texts_never_reads_dotenv_or_network_for_config(monkeypatch):
    def fake_post(url, json=None, timeout=None, **kwargs):
        return FakeResponse(200, {"embeddings": [[0.5, 0.5]]})

    monkeypatch.setenv("OLLAMA_HOST", "http://localhost:11434")
    import builtins

    real_open = builtins.open

    def deny_dotenv(path, *args, **kwargs):
        if str(path).endswith(".env"):
            raise AssertionError("local embedder must not read .env")
        return real_open(path, *args, **kwargs)

    with mock.patch("builtins.open", side_effect=deny_dotenv):
        assert embed_texts(["x"], post=fake_post) == [[0.5, 0.5]]


def test_embed_texts_falls_back_to_legacy_embeddings_endpoint():
    calls = []

    def fake_post(url, json=None, timeout=None, **kwargs):
        calls.append((url, json))
        if url.endswith("/api/embed"):
            return FakeResponse(404, _NO_JSON, text="404 page not found")
        return FakeResponse(200, {"embedding": [float(len(json["prompt"])), 2.0]})

    vectors = embed_texts(["ab", "cde"], base_url="http://localhost:11434", post=fake_post)
    assert vectors == [[2.0, 2.0], [3.0, 2.0]]
    assert [u for u, _ in calls] == [
        "http://localhost:11434/api/embed",
        "http://localhost:11434/api/embeddings",
        "http://localhost:11434/api/embeddings",
    ]
    assert calls[1][1] == {"model": DEFAULT_MODEL, "prompt": "ab"}
    assert calls[2][1] == {"model": DEFAULT_MODEL, "prompt": "cde"}


def test_embed_texts_missing_model_fails_closed_with_clear_error():
    calls = []

    def fake_post(url, json=None, timeout=None, **kwargs):
        calls.append(url)
        return FakeResponse(404, {"error": "model 'qwen3-embedding:0.6b' not found"})

    with pytest.raises(LocalEmbeddingError) as excinfo:
        embed_texts(["hello"], base_url="http://localhost:11434", post=fake_post)
    message = str(excinfo.value)
    assert "local embedding unavailable" in message
    assert "404" in message
    assert "qwen3-embedding:0.6b" in message
    assert "ollama pull" in message
    assert calls == ["http://localhost:11434/api/embed"]


def test_embed_texts_unreachable_ollama_fails_closed():
    def fake_post(url, json=None, timeout=None, **kwargs):
        raise requests.exceptions.ConnectionError("connection refused")

    with pytest.raises(LocalEmbeddingError) as excinfo:
        embed_texts(["hello"], model="embeddinggemma:latest", post=fake_post)
    message = str(excinfo.value)
    assert "local embedding unavailable" in message
    assert "could not reach Ollama" in message
    assert "embeddinggemma:latest" in message


def test_embed_texts_timeout_fails_closed():
    def fake_post(url, json=None, timeout=None, **kwargs):
        raise requests.exceptions.Timeout("too slow")

    with pytest.raises(LocalEmbeddingError) as excinfo:
        embed_texts(["hello"], timeout=7, post=fake_post)
    assert "local embedding unavailable" in str(excinfo.value)
    assert "timed out after 7s" in str(excinfo.value)


def test_embed_texts_malformed_response_fails_closed():
    with pytest.raises(LocalEmbeddingError):
        embed_texts(
            ["a", "b"],
            post=lambda url, json=None, timeout=None, **kw: FakeResponse(
                200, {"embeddings": [[0.1, 0.2]]}
            ),
        )
    with pytest.raises(LocalEmbeddingError):
        embed_texts(
            ["a"],
            post=lambda url, json=None, timeout=None, **kw: FakeResponse(
                200, {"embeddings": [["not-a-number"]]}
            ),
        )
    with pytest.raises(LocalEmbeddingError):
        embed_texts(
            ["a"],
            post=lambda url, json=None, timeout=None, **kw: FakeResponse(200, _NO_JSON, text="oops"),
        )
