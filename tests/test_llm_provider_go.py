"""
Unit tests for the `go` provider in `engines/llm_provider.py`.
(GLM_5_3_UNIFICATION_PLAN §2.1 and §5 U1)

Offline only: every client is a fake and no test needs `OPENCODE_GO_API_KEY`, a network call or
a database. They pin the contract the rest of the plan builds on:

1. `resolve_provider` returns `go` for an explicit provider, a `go:`/`go/` model prefix, a
   per-label/per-source env value and the global env, and every existing case is unchanged.
2. `resolve_model("go", ...)` defaults to `glm-5.3-flash` (or `MU_GO_TEXT_MODEL`) and strips the
   `go:`/`go/` prefix.
3. `generate_text(..., provider="go")` calls the Go model through the injected client and logs
   under the same source/label with the Go model id.
4. A missing Go key raises the transport's `ValueError` and never answers with Gemini.
5. `GoText` exposes `.model`/`.label`/`__call__`/`.flush()`/`.meter`, shares one cached client per
   process, and `make_llm(label, provider="go")` builds it.
"""
import os
import unittest
from unittest import mock

from engines import llm_provider
from engines.llm_provider import (
    DEFAULT_GO_MODEL,
    DEFAULT_OLLAMA_MODEL,
    GoText,
    ProviderText,
    generate_text,
    resolve_model,
    resolve_provider,
)
from engines.gm_llm import DEFAULT_MODEL, make_llm


class FakeGoResponse:
    def __init__(self, text="Fake Go response text"):
        self.text = text
        self.usage_metadata = mock.MagicMock(
            prompt_token_count=90,
            cached_content_token_count=0,
            candidates_token_count=35,
            thoughts_token_count=12,
        )


class FakeGoModels:
    """A google-genai-shaped `models` object: `generate_content` runs through `_generate_content`,
    so a UsageMeter wrapped around the client counts the call just as it does in production."""

    def __init__(self, text="Fake Go response text"):
        self.text = text
        self.calls = []

    def generate_content(self, model=None, contents=None, config=None):
        return self._generate_content(model=model, contents=contents, config=config)

    def _generate_content(self, model=None, contents=None, config=None):
        self.calls.append({"model": model, "contents": contents, "config": config})
        return FakeGoResponse(self.text)


class FakeGoClient:
    def __init__(self, text="Fake Go response text"):
        self.models = FakeGoModels(text)


class UsageLimitError(Exception):
    """OpenCode Go's allowance answer as `google-genai` raises it: an HTTP 429 whose message says usage limit."""

    def __init__(self, message=("429 RESOURCE_EXHAUSTED: You have reached your weekly usage limit for "
                                "glm-5.3-flash"), code=429, status=None):
        super().__init__(message)
        self.code = code
        self.message = message
        if status is not None:
            self.status = status


class RaisingGoModels:
    def __init__(self, error):
        self.error = error
        self.calls = []

    def generate_content(self, model=None, contents=None, config=None):
        self.calls.append({"model": model, "contents": contents, "config": config})
        raise self.error


class RaisingGoClient:
    def __init__(self, error):
        self.models = RaisingGoModels(error)


def clear_go_client():
    """Forget the cached process client so a test can build or refuse one deterministically."""
    llm_provider._GO_CLIENT = None


class GoProviderResolutionTests(unittest.TestCase):
    def setUp(self):
        clear_go_client()

    def tearDown(self):
        clear_go_client()

    def test_explicit_provider_go(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertEqual(resolve_provider("gm_rationale", provider="go"), "go")

    def test_provider_from_go_model_prefix(self):
        for model in ("go:glm-5.3-flash", "go/glm-5.3-flash"):
            with mock.patch.dict(os.environ, {}, clear=True):
                self.assertEqual(resolve_provider("press", model=model), "go")

    def test_provider_from_per_label_env(self):
        with mock.patch.dict(os.environ, {"LLM_PROVIDER_PRESS": "go"}, clear=True):
            self.assertEqual(resolve_provider("press"), "go")
            self.assertEqual(resolve_provider("press", source="press"), "go")
            self.assertEqual(resolve_provider("agent_memory"), "go")   # the Go default

    def test_provider_from_per_source_env(self):
        with mock.patch.dict(os.environ, {"LLM_PROVIDER_MEMORY": "go"}, clear=True):
            self.assertEqual(resolve_provider("summary @handle", source="memory"), "go")
            self.assertEqual(resolve_provider("summary @handle", source="inbox"), "go")

    def test_provider_from_global_env(self):
        with mock.patch.dict(os.environ, {"LLM_PROVIDER": "go"}, clear=True):
            self.assertEqual(resolve_provider("gm_rationale"), "go")

    def test_explicit_provider_beats_env_and_prefix(self):
        with mock.patch.dict(os.environ, {"LLM_PROVIDER": "go"}, clear=True):
            self.assertEqual(resolve_provider("press", model="ollama:qwen2.5:14b",
                                              provider="ollama"), "ollama")
        with mock.patch.dict(os.environ, {"LLM_PROVIDER": "ollama"}, clear=True):
            self.assertEqual(resolve_provider("press", model="go:glm-5.3-flash",
                                              provider="go"), "go")

    def test_existing_cases_unchanged(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertEqual(resolve_provider("gm_rationale"), "go")
            self.assertEqual(resolve_provider("gm_rationale", provider="ollama"), "ollama")
            self.assertEqual(resolve_provider("gm_persona", model="ollama:qwen2.5:14b"), "ollama")
            self.assertEqual(resolve_provider("gm_persona", model="ollama/qwen2.5:14b"), "ollama")
            self.assertEqual(resolve_provider("agent_wire", model="go:glm-5.3-flash:low"), "go")
            self.assertEqual(resolve_provider("agent_wire", model="go/glm-5.3-flash"), "go")

        with mock.patch.dict(os.environ, {"LLM_PROVIDER_AGENT_WIRE": "ollama"}):
            self.assertEqual(resolve_provider("agent_wire"), "ollama")
            self.assertEqual(resolve_provider("agent_memory"), "go")

        with mock.patch.dict(os.environ, {"LLM_PROVIDER": "ollama"}):
            self.assertEqual(resolve_provider("agent_memory"), "ollama")

    def test_unknown_provider_value_is_ignored(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertEqual(resolve_provider("press", provider="claude"), "go")
            self.assertEqual(resolve_provider("press", provider="go-go"), "go")
        with mock.patch.dict(os.environ, {"LLM_PROVIDER": "claude"}, clear=True):
            self.assertEqual(resolve_provider("press"), "go")
        with mock.patch.dict(os.environ, {"LLM_PROVIDER_PRESS": "claude"}, clear=True):
            self.assertEqual(resolve_provider("press"), "go")


class GoModelResolutionTests(unittest.TestCase):
    def test_default_go_model(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertEqual(resolve_model("go", "press"), "glm-5.3-flash")
            self.assertEqual(DEFAULT_GO_MODEL, "glm-5.3-flash")

    def test_mu_go_text_model_overrides_the_default(self):
        with mock.patch.dict(os.environ, {"MU_GO_TEXT_MODEL": "gpt-6-luna"}, clear=True):
            self.assertEqual(resolve_model("go", "press"), "gpt-6-luna")
            self.assertEqual(resolve_model("go", "press", model="go:glm-5.3-flash"), "glm-5.3-flash")

    def test_go_prefix_is_stripped(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertEqual(resolve_model("go", "press", model="go:glm-5.3-flash"), "glm-5.3-flash")
            self.assertEqual(resolve_model("go", "press", model="go/glm-5.3-flash"), "glm-5.3-flash")
            self.assertEqual(resolve_model("go", "press", model="  go:muse-spark-1.3  "), "muse-spark-1.3")

    def test_gemini_model_ids_are_rejected_clearly(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(ValueError):
                resolve_model("go", "press", model="gemini:some-model")
            with self.assertRaises(ValueError):
                resolve_model("go", "press", model="gemini-pro")
            with self.assertRaises(ValueError):
                resolve_model("gemini", "press")
            for model in ("models/gemini-x", "google/gemini-2.5-pro",
                          "go:gemini-3.8-flash", "go/gemini-3.8-flash",
                          "ollama:gemini-3.8-flash", "ollama/gemini-3.8-flash"):
                with self.assertRaises(ValueError, msg=model):
                    resolve_model("go", "press", model=model)

    def test_existing_model_resolution_unchanged(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertEqual(resolve_model("go", "press"), DEFAULT_GO_MODEL)
            self.assertEqual(resolve_model("go", "press", model="go:glm-5.3-flash:low"), "glm-5.3-flash:low")
            self.assertEqual(resolve_model("ollama", "press"), DEFAULT_OLLAMA_MODEL)
            self.assertEqual(resolve_model("ollama", "press", model="ollama:qwen2.5:14b"), "qwen2.5:14b")


class GenerateTextGoTests(unittest.TestCase):
    def setUp(self):
        clear_go_client()

    def tearDown(self):
        clear_go_client()

    def test_provider_go_calls_the_go_model(self):
        client = FakeGoClient("The line holds up.")
        with mock.patch.dict(os.environ, {}, clear=True):
            text = generate_text("Grade this line", source="press", label="press answer",
                                 provider="go", client=client, log_tokens=False)

        self.assertEqual(text, "The line holds up.")
        self.assertEqual(len(client.models.calls), 1)
        call = client.models.calls[0]
        self.assertEqual(call["model"], "glm-5.3-flash")
        self.assertEqual(call["contents"], "Grade this line")
        self.assertIsNotNone(call["config"].thinking_config)     # the resolved level (low) is applied

    def test_go_model_prefix_calls_that_model(self):
        client = FakeGoClient("ok")
        with mock.patch.dict(os.environ, {}, clear=True):
            text = generate_text("p", source="llm_compare", model="go:glm-5.3-flash:low",
                                 client=client, log_tokens=False)

        self.assertEqual(text, "ok")
        self.assertEqual(client.models.calls[0]["model"], "glm-5.3-flash")

    def test_return_usage_shape(self):
        client = FakeGoClient("ok")
        with mock.patch.dict(os.environ, {}, clear=True):
            result = generate_text("p", source="press", provider="go", client=client,
                                   return_usage=True, log_tokens=False)

        text, usage = result
        self.assertEqual(text, "ok")
        self.assertEqual(usage["input_tokens"], 90)
        self.assertEqual(usage["output_tokens"], 35)
        self.assertEqual(usage["cached_tokens"], 0)
        self.assertEqual(usage["thinking_tokens"], 12)

    def test_usage_is_logged_under_the_same_source_and_label(self):
        client = FakeGoClient("ok")
        with mock.patch.dict(os.environ, {}, clear=True), \
                mock.patch("engines.llm_provider.log_usage") as mock_log:
            generate_text("p", source="press", label="press answer", provider="go", client=client)

        mock_log.assert_called_once()
        kwargs = mock_log.call_args[1]
        self.assertEqual(kwargs["source"], "press")
        self.assertEqual(kwargs["label"], "press answer")
        self.assertEqual(kwargs["model"], "glm-5.3-flash")
        self.assertEqual(kwargs["input_tokens"], 90)
        self.assertEqual(kwargs["output_tokens"], 35)
        self.assertEqual(kwargs["thinking_tokens"], 12)

    def test_label_env_routes_to_go(self):
        client = FakeGoClient("from the label route")
        with mock.patch.dict(os.environ, {"LLM_PROVIDER_PRESS": "go"}, clear=True):
            text = generate_text("p", source="press", client=client, log_tokens=False)

        self.assertEqual(text, "from the label route")
        self.assertEqual(client.models.calls[0]["model"], "glm-5.3-flash")

    def test_missing_key_raises_and_never_answers_with_a_fallback(self):
        with mock.patch.dict(os.environ, {}, clear=True), \
                mock.patch("newsroom.tool_loop.go_transport.go_api_key", return_value=None), \
                mock.patch("google.genai.Client", side_effect=AssertionError("a client was built")) as built:
            with self.assertRaises(ValueError) as ctx:
                generate_text("p", source="press", provider="go", allow_fallback=True)

        self.assertEqual(str(ctx.exception), "OPENCODE_GO_API_KEY is not set")
        built.assert_not_called()

    def test_missing_key_raises_through_a_go_model_prefix(self):
        with mock.patch.dict(os.environ, {}, clear=True), \
                mock.patch("newsroom.tool_loop.go_transport.go_api_key", return_value=None), \
                mock.patch("google.genai.Client", side_effect=AssertionError("a client was built")) as built:
            with self.assertRaises(ValueError):
                generate_text("p", source="llm_compare", model="go:glm-5.3-flash", log_tokens=False)

        built.assert_not_called()

    def test_usage_meter_call_totals(self):
        # ProviderText shares the same call path; the meter counts the Go call and flush() returns
        # its totals (tests/conftest.py replaces UsageMeter.record, so no database is touched)
        client = FakeGoClient("metered")
        with mock.patch.dict(os.environ, {}, clear=True):
            llm = ProviderText(label="press answer", source="press", provider="go", client=client)
            self.assertEqual(llm("p"), "metered")
            totals = llm.flush()

        self.assertEqual(totals["calls"], 1)
        self.assertEqual(totals["input_tokens"], 90)
        self.assertEqual(totals["output_tokens"], 35)


class GoTextTests(unittest.TestCase):
    def setUp(self):
        clear_go_client()

    def tearDown(self):
        clear_go_client()

    def test_exposes_model_label_and_a_meter(self):
        client = FakeGoClient("text from go")
        with mock.patch.dict(os.environ, {}, clear=True):
            go = GoText(label="inbox", model="glm-5.3-flash", client=client)
        self.assertEqual(go.model, "glm-5.3-flash")
        self.assertEqual(go.model_name, "glm-5.3-flash")
        self.assertEqual(go.label, "inbox")
        self.assertIsNotNone(go.meter)
        self.assertEqual(go("p"), "text from go")

    def test_default_model_when_none(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            go = GoText(label="inbox", client=FakeGoClient())
        self.assertEqual(go.model, "glm-5.3-flash")

    def test_two_constructions_share_one_cached_client(self):
        shared = FakeGoClient("shared")
        with mock.patch.dict(os.environ, {}, clear=True), \
                mock.patch("newsroom.tool_loop.go_transport.go_client",
                           return_value=shared) as mock_build:
            first = GoText(label="gm_rationale")
            second = GoText(label="gm_persona")

        self.assertIs(first.client, shared)
        self.assertIs(second.client, shared)
        self.assertEqual(mock_build.call_count, 1)

    def test_one_cached_client_across_generate_text_calls(self):
        shared = FakeGoClient("shared")
        with mock.patch.dict(os.environ, {}, clear=True), \
                mock.patch("newsroom.tool_loop.go_transport.go_client",
                           return_value=shared) as mock_build:
            generate_text("p", source="press", provider="go", log_tokens=False)
            generate_text("p", source="press", provider="go", log_tokens=False)

        self.assertEqual(mock_build.call_count, 1)
        self.assertEqual(len(shared.models.calls), 2)

    def test_flush_totals(self):
        client = FakeGoClient("ok")
        with mock.patch.dict(os.environ, {}, clear=True):
            go = GoText(label="gm_rationale", client=client)
            go("p")
            self.assertEqual(go.meter.totals()["calls"], 1)
            totals = go.flush()

        self.assertEqual(totals["calls"], 1)
        self.assertEqual(totals["input_tokens"], 90)

    def test_flush_without_calls_still_returns_totals(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            go = GoText(label="gm_rationale", client=FakeGoClient())
            totals = go.flush()
        self.assertEqual(totals["calls"], 0)


class MakeLlmGoTests(unittest.TestCase):
    def setUp(self):
        clear_go_client()

    def tearDown(self):
        clear_go_client()

    def test_make_llm_builds_gotext_for_provider_go(self):
        client = FakeGoClient("gm line")
        with mock.patch.dict(os.environ, {}, clear=True):
            llm = make_llm("gm_rationale", provider="go", client=client)

        self.assertIsInstance(llm, GoText)
        self.assertEqual(llm.label, "gm_rationale")
        self.assertEqual(llm.model, "glm-5.3-flash")
        self.assertEqual(llm("Trade prompt"), "gm line")
        self.assertEqual(client.models.calls[0]["model"], "glm-5.3-flash")

    def test_make_llm_builds_gotext_for_a_go_model_prefix(self):
        client = FakeGoClient("gm line")
        with mock.patch.dict(os.environ, {}, clear=True):
            llm = make_llm("scout_report", model="go:glm-5.3-flash", client=client)

        self.assertIsInstance(llm, GoText)
        self.assertEqual(llm.model, "glm-5.3-flash")

    def test_make_llm_builds_gotext_from_a_label_env(self):
        client = FakeGoClient("gm line")
        with mock.patch.dict(os.environ, {"LLM_PROVIDER_GM_PERSONA": "go"}, clear=True):
            llm = make_llm("gm_persona", client=client)

        self.assertIsInstance(llm, GoText)
        self.assertEqual(llm.model, "glm-5.3-flash")

    def test_make_llm_returns_none_without_a_go_key(self):
        # None is make_llm's template contract; no Gemini client is built
        with mock.patch.dict(os.environ, {}, clear=True), \
                mock.patch("newsroom.tool_loop.go_transport.go_api_key", return_value=None), \
                mock.patch("google.genai.Client", side_effect=AssertionError("a client was built")) as built:
            self.assertIsNone(make_llm("gm_rationale", provider="go"))
        built.assert_not_called()

    def test_make_llm_ignores_foreign_api_keys(self):
        """A retired Gemini/Google API key can neither build a client nor enable a keyless Go call."""
        with mock.patch.dict(os.environ, {"GEMINI_API_KEY": "x", "GOOGLE_API_KEY": "y"}, clear=True), \
                mock.patch("newsroom.tool_loop.go_transport.go_api_key", return_value=None), \
                mock.patch("google.genai.Client", side_effect=AssertionError("a client was built")) as built:
            self.assertIsNone(make_llm("gm_rationale"))
        built.assert_not_called()

    def test_make_llm_builds_go_by_default(self):
        """P8-06a (D3, JR 2026-11-13): the GM short calls' own default is `glm-5.3-flash`, a Go id, so a
        bare `make_llm(label)` builds `GoText` — no provider env to say so."""
        client = FakeGoClient("gm line")
        with mock.patch.dict(os.environ, {}, clear=True):
            llm = make_llm("gm_rationale", client=client)
        self.assertIsInstance(llm, GoText)
        self.assertEqual(llm.model, DEFAULT_MODEL)
        self.assertEqual(DEFAULT_MODEL, "glm-5.3-flash")

    def test_make_llm_refuses_the_retired_gemini_route(self):
        """Naming Gemini (label env, provider arg or model id) raises a clear ValueError; no client is built."""
        with mock.patch.dict(os.environ, {"LLM_PROVIDER_GM_RATIONALE": "gemini"}, clear=True):
            with self.assertRaises(ValueError):
                make_llm("gm_rationale", client=mock.MagicMock())
        with mock.patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(ValueError):
                make_llm("gm_rationale", model="gemini-pro", client=mock.MagicMock())
            with self.assertRaises(ValueError):
                make_llm("inbox", model="glm-5.3-flash", provider="gemini", client=mock.MagicMock())


class MakeLlmSiteEnvTests(unittest.TestCase):
    """audit-c1 F2: the site default is a Go id, and it must read as *unnamed* when a provider is chosen, so the
    site's own env override wins again. Before the fix `make_llm` passed `glm-5.3-flash` as a caller-named model:
    `LLM_PROVIDER_<LABEL>=ollama` posted GLM to Ollama and ignored `OLLAMA_MODEL_*`, and `MU_GO_TEXT_MODEL` was
    ignored at every site. All offline: the Ollama call is never made and the Go client is injected."""

    def setUp(self):
        clear_go_client()

    def tearDown(self):
        clear_go_client()

    def test_ollama_label_env_model_wins(self):
        with mock.patch.dict(os.environ, {"LLM_PROVIDER_GM_RATIONALE": "ollama",
                                          "OLLAMA_MODEL_GM_RATIONALE": "qwen3:8b"}, clear=True):
            llm = make_llm("gm_rationale")
        self.assertIsInstance(llm, ProviderText)
        self.assertEqual(llm.provider, "ollama")
        self.assertEqual(llm.model, "qwen3:8b")

    def test_mu_go_text_model_wins_at_a_site(self):
        client = FakeGoClient("gm line")
        with mock.patch.dict(os.environ, {"LLM_PROVIDER": "go",
                                          "MU_GO_TEXT_MODEL": "muse-spark-1.3-contributor"}, clear=True):
            llm = make_llm("gm_rationale", client=client)
        self.assertIsInstance(llm, GoText)
        self.assertEqual(llm.model_name, "muse-spark-1.3-contributor")

    def test_no_env_still_goes_to_the_go_default(self):
        client = FakeGoClient("gm line")
        with mock.patch.dict(os.environ, {}, clear=True):
            llm = make_llm("gm_rationale", client=client)
        self.assertIsInstance(llm, GoText)
        self.assertEqual(llm.model_name, "glm-5.3-flash")

    def test_an_explicitly_named_go_model_still_wins(self):
        client = FakeGoClient("gm line")
        with mock.patch.dict(os.environ, {"MU_GO_TEXT_MODEL": "muse-spark-1.3-contributor"}, clear=True):
            llm = make_llm("gm_rationale", model="go:glm-5.3-flash", client=client)
        self.assertIsInstance(llm, GoText)
        self.assertEqual(llm.model_name, "glm-5.3-flash")


class GoAllowanceRaisesTests(unittest.TestCase):
    """D3 as JR ruled on 2026-11-29 (docs/reference/OPEN_DECISIONS.md): the Go weekly/monthly allowance error
    raises to the caller. There is no automatic answer through Gemini — the site's own template or its own
    failure is the outcome — so a spent Go allowance never buys a paid Gemini call. `allow_fallback` and
    `fallback_model` are still accepted and are no-ops."""

    def setUp(self):
        clear_go_client()
        self.usage = {"input_tokens": 120, "cached_tokens": 0, "output_tokens": 40, "thinking_tokens": 0}
        self.resp = mock.MagicMock()

    def tearDown(self):
        clear_go_client()

    def _generate(self, error, **kwargs):
        """generate_text on a Go route whose client raises `error`; usage logging and printing captured."""
        client = RaisingGoClient(error)
        printed: list[str] = []
        with mock.patch.dict(os.environ, {}, clear=True), \
                mock.patch("engines.llm_provider.log_usage") as log_usage, \
                mock.patch("builtins.print", side_effect=lambda *a, **k: printed.append(" ".join(str(x) for x in a))):
            kwargs.setdefault("source", "press")
            with self.assertRaises(Exception) as ctx:
                generate_text("Why the loss?", provider="go", client=client, **kwargs)
        return ctx.exception, client, log_usage, printed

    def test_a_usage_limit_raises_and_never_answers_with_a_fallback(self):
        error = UsageLimitError()
        raised, client, log_usage, printed = self._generate(error)

        self.assertIs(raised, error)
        self.assertEqual(len(client.models.calls), 1)                  # the Go call was tried, once
        log_usage.assert_not_called()
        self.assertEqual(printed, [])                                  # no swap line to claim

    def test_a_transient_429_is_not_the_allowance(self):
        """A bare 429 or a per-minute rate limit is a throttle, not the weekly/monthly allowance."""
        for message in ("429 Too many requests",
                        "429 RESOURCE_EXHAUSTED: rate limit: requests per minute exceeded",
                        "Rate limit reached for requests"):
            error = UsageLimitError(message=message, code=None, status=429)
            raised, _client, _used, printed = self._generate(error)
            self.assertIs(raised, error, message)
            self.assertEqual(printed, [])

    def test_allow_fallback_true_is_accepted_and_still_raises(self):
        """The kwarg survives for caller compatibility; it no longer buys a fallback answer."""
        error = UsageLimitError()
        raised, _client, _used, _printed = self._generate(error, allow_fallback=True,
                                                          fallback_model="glm-5.3-flash")
        self.assertIs(raised, error)

    def test_allow_fallback_false_still_raises(self):
        raised, _client, _used, _printed = self._generate(UsageLimitError(), allow_fallback=False)
        self.assertIsInstance(raised, UsageLimitError)

    def test_each_site_raises_with_its_own_call_and_no_fallback(self):
        for source, label in (("press", "press answer"), ("agent_memory", "summary @handle"),
                              ("inbox", "inbox"), ("agent_wire", "post")):
            raised, client, _used, printed = self._generate(
                UsageLimitError(), source=source, label=label)
            self.assertIsInstance(raised, UsageLimitError, source)
            self.assertEqual(len(client.models.calls), 1, source)
            self.assertEqual(printed, [])

    def test_a_malformed_request_still_raises(self):
        for error in (ValueError("400 INVALID_ARGUMENT: contents is required"),
                      RuntimeError("unsupported model glm-9"), ValueError("OPENCODE_GO_API_KEY is not set")):
            client = RaisingGoClient(error)
            with mock.patch.dict(os.environ, {}, clear=True), \
                    mock.patch("engines.llm_provider.log_usage") as log_usage, \
                    mock.patch("builtins.print") as printed:
                with self.assertRaises(Exception) as ctx:
                    generate_text("p", source="press", provider="go", client=client, log_tokens=False)
            self.assertIs(ctx.exception, error)
            log_usage.assert_not_called()
            printed.assert_not_called()

    def test_a_successful_go_call_logs_usage(self):
        client = FakeGoClient("The line holds up.")
        with mock.patch.dict(os.environ, {}, clear=True), \
                mock.patch("engines.llm_provider.log_usage") as log_usage:
            text = generate_text("p", source="press", provider="go", client=client)
        self.assertEqual(text, "The line holds up.")
        log_usage.assert_called_once()

    def test_the_limit_detector_reads_only_the_allowance_class(self):
        self.assertTrue(llm_provider.go_allowance_error(UsageLimitError()))
        # the message, not the status, is what makes it the allowance
        self.assertTrue(llm_provider.go_allowance_error(UsageLimitError(code=None, status=429)))
        self.assertTrue(llm_provider.go_allowance_error(
            Exception("monthly usage limit reached for this model")))
        self.assertTrue(llm_provider.go_allowance_error(Exception("weekly limit for glm-5.3-flash")))
        self.assertTrue(llm_provider.go_allowance_error(Exception("quota exceeded for this workspace")))
        self.assertFalse(llm_provider.go_allowance_error(ValueError("400 INVALID_ARGUMENT")))
        self.assertFalse(llm_provider.go_allowance_error(ValueError("OPENCODE_GO_API_KEY is not set")))
        self.assertFalse(llm_provider.go_allowance_error(RuntimeError("model not found")))
        # AUDIT glm-c8545f2 F4: a bare 429, too-many-requests or a per-minute rate limit is transient
        self.assertFalse(llm_provider.go_allowance_error(
            UsageLimitError(message="429 Too Many Requests", code=None, status=429)))
        self.assertFalse(llm_provider.go_allowance_error(
            UsageLimitError(message="429 RESOURCE_EXHAUSTED: rate limit: requests per minute exceeded")))
        self.assertFalse(llm_provider.go_allowance_error(Exception("RESOURCE_EXHAUSTED: rate limit")))
        # AUDIT glm-c8545f2 F4 residual: `quota` alone is a marker, so Google-style per-minute wording fell back
        self.assertFalse(llm_provider.go_allowance_error(Exception("quota per minute exceeded for this project")))
        self.assertFalse(llm_provider.go_allowance_error(Exception("429 quota exceeded: 60 requests per minute")))
        # ...while the allowance-only markers still count whatever the wording around them
        self.assertTrue(llm_provider.go_allowance_error(Exception("weekly quota per minute wording is a red herring",
                                                                  )))
        self.assertTrue(llm_provider.go_allowance_error(Exception("monthly usage limit reached")))


class GeminiRefusalTests(unittest.TestCase):
    """The Gemini Developer API is retired (JR, 2026-12-16): the provider name, prefixes, env values and model
    ids are refused with a clear ValueError and never build a Google-endpoint client or spend a key."""

    def setUp(self):
        clear_go_client()

    def tearDown(self):
        clear_go_client()

    def test_resolve_model_rejects_the_gemini_provider_and_ids(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(ValueError):
                resolve_model("gemini")
            for model in ("glm-5.3-flash", "gemini:some-model", "gemini-pro"):
                with self.assertRaises(ValueError, msg=model):
                    resolve_model("gemini", model=model)
            with self.assertRaises(ValueError):
                resolve_model("go", model="gemini-pro")

    def test_generate_text_refuses_gemini_without_building_a_client(self):
        with mock.patch.dict(os.environ, {}, clear=True), \
                mock.patch("google.genai.Client", side_effect=AssertionError("a client was built")) as built, \
                mock.patch("engines.llm_provider.log_usage") as log_usage:
            for kwargs in ({"provider": "gemini"}, {"model": "gemini:some-model"},
                           {"model": "gemini-pro"}, {"model": "glm-5.3-flash", "provider": "gemini"}):
                with self.assertRaises(ValueError, msg=str(kwargs)):
                    generate_text("p", source="inbox", log_tokens=False, **kwargs)
        built.assert_not_called()
        log_usage.assert_not_called()

    def test_provider_env_value_gemini_is_refused(self):
        for key in ("LLM_PROVIDER", "LLM_PROVIDER_INBOX"):
            with mock.patch.dict(os.environ, {key: "gemini"}, clear=True), \
                    mock.patch("google.genai.Client", side_effect=AssertionError("a client was built")) as built:
                with self.assertRaises(ValueError, msg=key):
                    generate_text("p", source="inbox", model="glm-5.3-flash", log_tokens=False)
                with self.assertRaises(ValueError, msg=key):
                    make_llm("inbox", model="glm-5.3-flash", client=mock.MagicMock())
            built.assert_not_called()

    def test_tagged_gemini_ids_are_refused_by_both_resolvers(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            for model in ("models/gemini-x", "google/gemini-2.5-pro",
                          "go:gemini-3.8-flash", "ollama:gemini-3.8-flash"):
                with self.assertRaises(ValueError, msg=model):
                    resolve_provider("press", model=model)
            with self.assertRaisesRegex(ValueError, "Gemini API is retired"):
                resolve_provider("press", model="ollama:gemini-3.8-flash")
            with self.assertRaisesRegex(ValueError, "Gemini API is retired"):
                resolve_model("go", "press", model="go:gemini-3.8-flash")

    def test_shared_gemini_id_predicate_covers_all_forms_but_keeps_gemma(self):
        from engines.llm_config import is_retired_gemini_id

        for model in ("gemini-x", "gemini/3", "gemini:3", "models/gemini-x",
                      "google/gemini-2.5-pro", "go:gemini-3.8-flash",
                      "go/gemini-3.8-flash", "ollama:gemini-3.8-flash",
                      "ollama/gemini-3.8-flash", "  GO:models/gemini-x  "):
            self.assertTrue(is_retired_gemini_id(model), model)
        for model in ("", None, "glm-5.3-flash", "go:glm-5.3-flash",
                      "gemma4:12b", "ollama:gemma4:12b", "gemma:7b"):
            self.assertFalse(is_retired_gemini_id(model), model)


class GoDefaultsTests(unittest.TestCase):
    def test_default_route_is_go_for_every_label(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            for label in ("press", "agent_memory", "inbox", "scouting_notes", "agent_wire", "gm_rationale"):
                self.assertEqual(resolve_provider(label), "go", label)
                self.assertEqual(resolve_model("go", label), DEFAULT_GO_MODEL, label)


class EstimateCostGoTests(unittest.TestCase):
    """AUDIT R6 F4 Deferral 2: `estimate_cost` priced every unlisted model at Gemini's (0.15, 0.60), so a
    Go model's cost was silently wrong instead of priced at its own list rate or reported unpriced. The
    retired Gemini rows are gone now: only Go allowance, local and unpriced bases remain."""

    # 2M input of which 1M was cached, 1M output. GLM-5.3-Flash's published rates are
    # 0.15 in / 0.03 cached read / 0.50 out per million (tools/article_model_compare.py PRICES):
    #   1M uncached * 0.15 + 1M cached * 0.03 + 1M out * 0.50 = 0.68
    # Gemini's fallback would answer 2M * 0.15 + 1M * 0.60 = 0.90.
    USAGE = {"input_tokens": 2_000_000, "cached_tokens": 1_000_000,
             "output_tokens": 1_000_000, "thinking_tokens": 0}

    def test_glm_5_3_flash_is_priced_at_its_published_rates(self):
        self.assertAlmostEqual(llm_provider.estimate_cost("glm-5.3-flash", dict(self.USAGE)),
                               0.68, places=9)
        self.assertNotAlmostEqual(llm_provider.estimate_cost("glm-5.3-flash", dict(self.USAGE)),
                                  0.90, places=9)          # never Gemini's numbers

    def test_the_cached_rate_is_used_for_cached_tokens(self):
        # 1M cached, nothing else: 0.03 at the cached-read rate, not 0.15 at the input rate.
        self.assertAlmostEqual(
            llm_provider.estimate_cost("glm-5.3-flash",
                                       {"input_tokens": 1_000_000, "cached_tokens": 1_000_000,
                                        "output_tokens": 0}),
            0.03, places=9)

    def test_the_repro_usage_no_longer_answers_geminis_number(self):
        # newsroom/social_writer.write_post's usage shape, 200 in / 0 cached / 50 out:
        # GLM lists 200 * 0.15 + 50 * 0.50 = 0.000055; the old Gemini fallback said 0.00006.
        usage = {"input": 200, "cached": 0, "output": 50, "thinking": 0}
        self.assertAlmostEqual(llm_provider.estimate_cost("glm-5.3-flash", usage), 0.000055, places=12)

    def test_a_go_call_says_its_dollars_are_an_allowance_not_cash(self):
        detail = llm_provider.cost_estimate("glm-5.3-flash", dict(self.USAGE))
        self.assertEqual(detail["basis"], "allowance")
        self.assertAlmostEqual(detail["usd"], 0.68, places=9)
        self.assertEqual(detail["cash_usd"], 0.0)          # the allowance pays; no card is charged
        self.assertIn("allowance", detail["note"].lower())
        self.assertIn("not $0", detail["note"])

    def test_an_unpriced_model_is_none_with_a_reason_not_gemini_numbers(self):
        self.assertIsNone(llm_provider.estimate_cost("some-unlisted-model-9", dict(self.USAGE)))
        detail = llm_provider.cost_estimate("some-unlisted-model-9", dict(self.USAGE))
        self.assertEqual(detail["basis"], "unpriced")
        self.assertIsNone(detail["usd"])
        self.assertIn("unpriced", detail["note"].lower())

    def test_a_retired_gemini_model_is_unpriced_not_cash(self):
        usage = {"input_tokens": 1_000_000, "output_tokens": 1_000_000, "thinking_tokens": 0}
        for model in ("gemini-3.8-flash", "gemini-2.5-pro",
                      "models/gemini-3.8-flash", "google/gemini-2.5-pro"):
            self.assertIsNone(llm_provider.estimate_cost(model, usage), model)
            detail = llm_provider.cost_estimate(model, usage)
            self.assertEqual(detail["basis"], "unpriced", model)
            self.assertIsNone(detail["usd"])
            self.assertIsNone(detail["cash_usd"])
            self.assertIn("unpriced", detail["note"].lower())

    def test_muse_ember_1_1_is_priced_at_its_published_rates(self):
        # Muse Ember 1.1 list prices (go_models_catalogue.json, 2026-12-17): 0.07 in / 0.002 cached / 0.35 out.
        self.assertAlmostEqual(llm_provider.estimate_cost("muse-ember-1.1", dict(self.USAGE)),
                               0.422, places=9)
        detail = llm_provider.cost_estimate("muse-ember-1.1", dict(self.USAGE))
        self.assertEqual(detail["basis"], "allowance")
        self.assertEqual(detail["cash_usd"], 0.0)

    def test_model_prices_holds_only_go_rows(self):
        self.assertTrue(llm_provider.MODEL_PRICES)
        self.assertEqual(set(llm_provider.MODEL_PRICES),
                         {"muse-ember-1.1", "glm-5.3-flash", "muse-spark-1.3-contributor",
                          "deepseek-v4.1-flash", "kimi-k3.1-pro", "qwen4-max", "minimax-m4",
                          "glm-5.3"})
        for key in llm_provider.MODEL_PRICES:
            self.assertFalse(key.startswith("gemini"), key)

    def test_primary_auditor_models_use_go_catalogue_list_prices(self):
        # D56 / go_models_catalogue.json (2026-12-17): 2M in (1M cached), 1M out.
        expected = {
            "kimi-k3.1-pro": (2.00, 0.20, 10.00),
            "qwen4-max": (1.50, 0.075, 4.50),
            "minimax-m4": (0.80, 0.05, 3.10),
            "glm-5.3": (1.40, 0.26, 4.40),
        }
        for model, (pin, pcached, pout) in expected.items():
            self.assertEqual(llm_provider.MODEL_PRICES[model], (pin, pcached, pout), model)
            self.assertAlmostEqual(
                llm_provider.estimate_cost(model, dict(self.USAGE)),
                pin + pcached + pout, places=9, msg=model)
            detail = llm_provider.cost_estimate(model, dict(self.USAGE))
            self.assertEqual(detail["basis"], "allowance", model)
            self.assertEqual(detail["cash_usd"], 0.0, model)

    def test_a_local_model_is_free_by_construction(self):
        self.assertEqual(llm_provider.estimate_cost("ollama/qwen2.5:14b", dict(self.USAGE)), 0.0)
        self.assertEqual(llm_provider.cost_estimate("ollama/qwen2.5:14b", dict(self.USAGE))["basis"],
                         "local")

    def test_a_longer_model_id_wins_over_its_prefix(self):
        # a Go id with a suffix must not be priced by a shorter key that happens to be inside it.
        self.assertEqual(llm_provider._price_for("glm-5.3-flash-preview")[0], "glm-5.3-flash")


class GoKeyIsolationTests(unittest.TestCase):
    """AUDIT R6 F1 and AUDIT_QUEUE_INVENTORY.md R11: a caller's foreign key can never authenticate, or become
    the cached credential of, the process's OpenCode Go client; the default is Go and Gemini ids are refused."""

    def setUp(self):
        clear_go_client()

    def tearDown(self):
        clear_go_client()

    def test_resolve_provider_sends_a_bare_go_id_to_go(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertEqual(resolve_provider(model="glm-5.3-flash"), "go")
            self.assertEqual(resolve_provider(model="muse-ember-1.1"), "go")
            self.assertEqual(resolve_provider(model="muse-spark-1.3-contributor"), "go")
            with self.assertRaises(ValueError):
                resolve_provider(model="gemini-pro")
            self.assertEqual(resolve_provider(model="qwen2.5:14b"), "go")    # unnamed default is Go; Ollama is explicit

    def test_a_caller_key_never_reaches_go_client(self):
        client = FakeGoClient("go text")
        with mock.patch("newsroom.tool_loop.go_transport.go_client", return_value=client) as built, \
                mock.patch("newsroom.tool_loop.go_transport.go_api_key", return_value="oc_sk_env"):
            text = generate_text("p", source="agent_memory", model="glm-5.3-flash",
                                 api_key="caller_key", log_tokens=False)

        self.assertEqual(text, "go text")
        built.assert_called_once()               # no key argument: the transport reads OPENCODE_GO_API_KEY itself
        self.assertEqual(built.call_args.args, ())
        self.assertNotIn("api_key", built.call_args.kwargs)
        self.assertEqual(built.call_args.kwargs.get("label"), "llm_provider")

    def test_a_foreign_key_cannot_stand_in_for_the_go_key(self):
        with mock.patch("google.genai.Client", side_effect=AssertionError("a client was built")) as built, \
                mock.patch("newsroom.tool_loop.go_transport.go_api_key", return_value=None):
            with self.assertRaises(ValueError) as ctx:
                generate_text("p", source="agent_memory", model="glm-5.3-flash",
                              api_key="caller_key", log_tokens=False)

        self.assertEqual(str(ctx.exception), "OPENCODE_GO_API_KEY is not set")
        built.assert_not_called()

