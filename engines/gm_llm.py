"""
The text seam for the GM agents (docs/done/team_management/03_GM_AGENTS_PLAN.md §2.8; PROJECT_SPEC §3.3f).

Everything GM-related that may use an LLM (persona bios at seeding, trade rationale) takes an `llm` argument:
a callable prompt -> text, or None for the template fallback. make_llm() builds the live one only when its
provider has a key, metered through db.llm_usage.UsageMeter under the given label; tests pass a fake callable
and never reach a model. The model's id picks the provider (engines.llm_provider.resolve_provider): the site
default is a Go id, so the seam builds GoText on OpenCode Go and needs OPENCODE_GO_API_KEY only; a Gemini id
(or LLM_PROVIDER_<LABEL>=gemini) keeps the Gemini client and GEMINI_API_KEY. The LLM never chooses or changes
a deal.
"""
import os

from engines.llm_config import DEFAULT_MODEL as DEFAULT_GEMINI_MODEL

DEFAULT_MODEL = "glm-5.3-flash"       # D3 (JR 2026-11-13): every short-call site on OpenCode Go, for allowance,
#                                       # with the quality re-read still owed (GLM_UNIFICATION_MEASUREMENTS.md §1).
#                                       # `gemini-3.8-flash` stays the explicit fallback route, not the default.


def api_key():
    from pipeline.notify import env
    return os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY") or env("GEMINI_API_KEY")


class GeminiText:
    """prompt -> text through one genai client, every call counted by a UsageMeter. flush() writes the counted
    calls to llm_usage under `label` (never raises)."""

    def __init__(self, key, label, model=DEFAULT_GEMINI_MODEL, temperature=0.7, thinking_level=None, client=None):
        """A Gemini client with the Gemini default when no model is named. It used to default to the GM site's
        Go id (`glm-5.3-flash`), which reads as a caller-named model on a Gemini client; every caller passes one
        today, but the default is now the model this client can actually reach (audit-c1)."""
        from google import genai
        from db.llm_usage import UsageMeter
        from engines.llm_config import make_content_config, resolve_thinking_level

        self.label = label
        self.model = model
        self.temperature = temperature
        self.thinking_level = resolve_thinking_level(
            label=label,
            model=model,
            thinking_level=thinking_level,
            default="low",
        )
        self.config, self.model_name = make_content_config(
            model=model,
            thinking_level=self.thinking_level,
            temperature=temperature,
        )
        self.client = client if client is not None else genai.Client(api_key=key)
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
            print(f"[gm_llm] usage not recorded: {e}", flush=True)
            return None


def make_llm(label, model=DEFAULT_MODEL, enabled=True, thinking_level=None, client=None,
             provider=None, fallback_model=None):
    """The live prompt -> text callable, or None (template fallback) when disabled, without a key, or when the
    provider is unavailable.

    `model` defaults to the site's Go id, and `resolve_model` treats a bare copy of it as *unnamed*: the provider
    that wins builds its own default model, so `LLM_PROVIDER_<LABEL>=ollama` reads `OLLAMA_MODEL_<LABEL>` /
    `OLLAMA_MODEL` and `MU_GO_TEXT_MODEL` wins on the Go route (audit-c1 F2). An explicitly prefixed id
    (`go:glm-5.3-flash`) is a caller's choice and is kept. A bare `glm-5.3-flash:low` keeps its old routing (a
    `:level` id is not the bare Go id the provider rule recognises, so it resolves as Gemini); use
    `go:glm-5.3-flash:low` for the Go route with a thinking level.
    """
    if not enabled:
        return None
    from engines.llm_provider import GoText, ProviderText, llm_disabled, resolve_model, resolve_provider
    if llm_disabled():
        return None
    prov = resolve_provider(label=label, model=model, provider=provider)
    key = api_key()
    if prov == "gemini" and not key and client is None:
        return None
    if prov == "go" and client is None:
        from newsroom.tool_loop.go_transport import go_api_key
        if not go_api_key():
            return None
    try:
        if prov == "ollama":
            return ProviderText(
                label=label,
                source=label,
                model=model,
                provider="ollama",
                fallback_model=fallback_model,
                thinking_level=thinking_level,
                client=client,
                api_key=key,
            )
        if prov == "go":
            return GoText(
                label=label,
                model=resolve_model("go", label=label, source=label, model=model),
                thinking_level=thinking_level,
                client=client,
            )
        return GeminiText(key, label, resolve_model("gemini", label=label, source=label, model=model),
                          thinking_level=thinking_level, client=client)
    except Exception as e:
        print(f"[gm_llm] LLM unavailable, using templates: {e}", flush=True)
        return None


def call(llm, prompt):
    """llm(prompt), or None when there's no llm or the call fails (the caller falls back to its template)."""
    if llm is None:
        return None
    try:
        return llm(prompt)
    except Exception as e:
        print(f"[gm_llm] call failed, using the template: {e}", flush=True)
        return None


def flush(llm):
    if llm is not None and hasattr(llm, "flush"):
        llm.flush()
