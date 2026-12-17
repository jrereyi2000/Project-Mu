"""
The text seam for the GM agents (docs/done/team_management/03_GM_AGENTS_PLAN.md §2.8; PROJECT_SPEC §3.3f).

Everything GM-related that may use an LLM (persona bios at seeding, trade rationale) takes an `llm` argument:
a callable prompt -> text, or None for the template fallback. make_llm() builds the live one only when its
provider has a key, metered through db.llm_usage.UsageMeter under the given label; tests pass a fake callable
and never reach a model. The model's id picks the provider (engines.llm_provider.resolve_provider): the site
default is a Go id, so the seam builds GoText on OpenCode Go and needs OPENCODE_GO_API_KEY only; local Ollama
is explicit (`ollama:`/`LLM_PROVIDER_<LABEL>=ollama`) and keyless. The retired Gemini API (provider name, prefix
or model id) is refused with a clear ValueError. The LLM never chooses or changes a deal.
"""
from engines.llm_config import GO_MODEL_FALLBACK

DEFAULT_MODEL = GO_MODEL_FALLBACK    # D3 (JR 2026-11-13): every short-call site on OpenCode Go, for allowance,
#                                      # the retired Gemini API is gone (JR, 2026-12-16); local Ollama is explicit.


def make_llm(label, model=DEFAULT_MODEL, enabled=True, thinking_level=None, client=None,
             provider=None, fallback_model=None):
    """The live prompt -> text callable, or None (template fallback) when disabled or without a Go key.

    `model` defaults to the site's Go id, and `resolve_model` treats a bare copy of it as *unnamed*: the provider
    that wins builds its own default model, so `LLM_PROVIDER_<LABEL>=ollama` reads `OLLAMA_MODEL_<LABEL>` /
    `OLLAMA_MODEL` and `MU_GO_TEXT_MODEL` wins on the Go route (audit-c1 F2). An explicitly prefixed id
    (`go:glm-5.3-flash`, `ollama:qwen2.5:14b`) is a caller's choice and is kept. A bare `glm-5.3-flash:low`
    reaches Go on the default provider with the thinking level parsed by `make_content_config`. A `gemini`
    provider/env or `gemini-*` model id raises ValueError (retired API); it never builds a Gemini client.
    """
    if not enabled:
        return None
    from engines.llm_provider import GoText, ProviderText, llm_disabled, resolve_model, resolve_provider
    if llm_disabled():
        return None
    prov = resolve_provider(label=label, model=model, provider=provider)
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
            )
        if prov == "go":
            return GoText(
                label=label,
                model=resolve_model("go", label=label, source=label, model=model),
                thinking_level=thinking_level,
                client=client,
            )
        raise ValueError(f"unsupported LLM provider {prov!r}; use 'go' or 'ollama'")
    except Exception as e:
        print(f"[gm_llm] LLM unavailable, using templates: {e}", flush=True)
        return None


def call(llm, prompt):
    """llm(prompt), or None when there's no llm, MU_NO_LLM forbids model calls, or the call fails (the caller falls
    back to its template)."""
    if llm is None:
        return None
    try:
        from engines.llm_provider import llm_disabled
        if llm_disabled():
            return None
    except Exception:      # noqa: BLE001 - a missing switch module leaves normal llm(prompt) behaviour
        pass
    try:
        return llm(prompt)
    except Exception as e:
        print(f"[gm_llm] call failed, using the template: {e}", flush=True)
        return None


def flush(llm):
    if llm is not None and hasattr(llm, "flush"):
        llm.flush()
