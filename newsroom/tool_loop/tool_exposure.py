"""C3 selective tool exposure and per-article-type tool budgets (Spike 5, M-5736).

Every national writer prompt currently carries all 49 tools (60 for FANTASY_*), even though an
article type's own directive and ``data_queried`` name only a handful
(WRITING_FRONTIER_RESEARCH_DEC2026.md §3.2 / §5.4 C3). This module computes a deterministic,
per-article-type exposure plan from the article type's own definition in
``newsroom/config/article_types.json`` plus a small core and a search/find mechanism:

* ``extract_article_tool_names`` scans ``data_queried`` and the directive/curatorial/structure prose
  for tool-shaped names; a name absent from the available catalog is reported as
  ``unsupported_required`` and triggers the explicit full fallback, never a silent drop.
* ``select_tools`` defaults to ``mode="full"`` - the exact existing tool list, byte/order identical,
  so the default writer loop is unchanged. With ``mode="selective"`` it returns the article's
  required tools + the configured core tools + the ``search_research_tools`` discovery tool, in a
  deterministic order (config core order, then sorted required names, then search tool last).
* If the required+core+search list exceeds the article's tool budget, or a required tool is not in
  the available catalog, the selector falls back to the FULL loop with an explicit
  ``fallback_reason`` instead of silently dropping a directive-named tool.
* Article types whose directives name analytical metrics rather than tool ids (e.g.
  ``MACRO_SLATE_RECAP``) use the explicit ``type_fallbacks`` mapping in
  ``newsroom/config/tool_exposure_sets.json``. ``type_overrides`` can add/remove tools and
  ``type_budgets`` can set a per-type budget.
* ``search_research_tools`` searches the registered full tool catalog (name + description) and is
  included in every selective plan; ``grant_discovered_tools`` adds discovered tools within the
  remaining budget (falling back to full if it would exceed the budget, never silent).

Nothing here edits ``SwarmDispatcher``; the integration point is documented in
``docs/reference/SPIKE5_A1A2C3_TOOLS.md``. Offline tests use the config + known tool descriptions.
"""
from __future__ import annotations

import json
import os
import re
from dataclasses import asdict, dataclass, field, replace
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from langchain_core.tools import tool

EXPOSURE_SCHEMA_VERSION = "mu.tool_exposure/v1"
CONFIG_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "config", "tool_exposure_sets.json")
TOOL_SEARCH_TOOL_NAME = "search_research_tools"
DEFAULT_MODE = "full"
VALID_MODES = ("full", "selective")

# Matches the tool-callable shapes used by newsroom.db_tools / fantasy_tools / bundles.
_TOOL_TOKEN_RE = re.compile(r"\b(?:get_[a-z0-9_]+|check_[a-z0-9_]+|search_[a-z0-9_]+)\b")

# Canonical field order for deterministic directive scanning and extraction.
_ARTICLE_TEXT_FIELDS = (
    "data_queried",
    "directive",
    "curatorial_autonomy",
    "structure_directive",
    "example_prompt_hook",
    "focus",
    "granularity",
    "name",
)


def tool_name(obj: Any) -> str:
    """Name of a tool callable / LangChain StructuredTool / fake tool object."""
    if isinstance(obj, str):
        return obj
    return getattr(obj, "name", None) or getattr(obj, "__name__", "") or str(obj)


def tool_description(obj: Any) -> str:
    if isinstance(obj, str):
        return ""
    desc = getattr(obj, "description", None)
    if desc:
        return str(desc)
    inner = getattr(obj, "func", obj)
    return str(getattr(inner, "__doc__", "") or "")


def load_exposure_config(path: Optional[str] = None) -> Dict[str, Any]:
    """Load the C3 exposure config JSON (default ``newsroom/config/tool_exposure_sets.json``)."""
    with open(path or CONFIG_PATH, "r", encoding="utf-8") as fh:
        return json.load(fh)


def validate_exposure_config(
    config: Mapping[str, Any],
    known_names: Iterable[str],
    *,
    article_type_ids: Optional[Iterable[str]] = None,
) -> List[str]:
    """Return configuration errors (unknown tool names, bad budgets, unknown type ids)."""
    known = set(known_names)
    errors: List[str] = []
    allowed_search = {TOOL_SEARCH_TOOL_NAME}
    max_tools = config.get("max_tools_default")
    if not isinstance(max_tools, int) or isinstance(max_tools, bool) or max_tools <= 0:
        errors.append("max_tools_default must be a positive integer")
    policy = config.get("fallback_policy", "full_on_over_budget")
    if policy not in ("full_on_over_budget",):
        errors.append(f"unsupported fallback_policy {policy!r}")
    for name in config.get("core_tools", []) or []:
        if name not in known:
            errors.append(f"core_tools names unknown tool {name!r}")
    search = config.get("search_mechanism") or {}
    if search.get("enabled", True):
        sname = search.get("tool")
        if not isinstance(sname, str) or not sname:
            errors.append("search_mechanism.tool must be a non-empty string when enabled")
        elif sname not in known and sname not in allowed_search:
            errors.append(f"search_mechanism.tool names unknown tool {sname!r}")
        mr = search.get("max_results", 8)
        if not isinstance(mr, int) or isinstance(mr, bool) or mr <= 0:
            errors.append("search_mechanism.max_results must be a positive integer")
    for type_id, names in (config.get("type_fallbacks") or {}).items():
        for name in names or []:
            if name not in known:
                errors.append(f"type_fallbacks[{type_id!r}] names unknown tool {name!r}")
    for type_id, override in (config.get("type_overrides") or {}).items():
        if not isinstance(override, Mapping):
            errors.append(f"type_overrides[{type_id!r}] must be an object")
            continue
        for key in ("add", "remove"):
            for name in override.get(key, []) or []:
                if name not in known:
                    errors.append(f"type_overrides[{type_id!r}].{key} names unknown tool {name!r}")
        for unknown_key in set(override) - {"add", "remove"}:
            errors.append(f"type_overrides[{type_id!r}] has unknown key {unknown_key!r}")
    for type_id, budget in (config.get("type_budgets") or {}).items():
        if not isinstance(budget, int) or isinstance(budget, bool) or budget <= 0:
            errors.append(f"type_budgets[{type_id!r}] must be a positive integer")
    if article_type_ids is not None:
        ids = set(article_type_ids)
        for section in ("type_fallbacks", "type_overrides", "type_budgets"):
            for type_id in (config.get(section) or {}):
                if type_id not in ids:
                    errors.append(f"{section} names unknown article type {type_id!r}")
    return errors


def _iter_article_texts(article_type_info: Mapping[str, Any]) -> List[Tuple[str, str]]:
    """Return ``(field, text)`` pairs for the fields that can name research tools."""
    out: List[Tuple[str, str]] = []
    for field_name in _ARTICLE_TEXT_FIELDS:
        if field_name not in article_type_info:
            continue
        value = article_type_info.get(field_name)
        if isinstance(value, str) and value:
            out.append((field_name, value))
        elif isinstance(value, (list, tuple)):
            for item in value:
                if isinstance(item, str) and item:
                    out.append((field_name, item))
    # Include any extra string/list fields not in the canonical order (deterministic by key).
    known_fields = set(_ARTICLE_TEXT_FIELDS) | {"id"}
    for field_name in sorted(k for k in article_type_info if k not in known_fields):
        if field_name == "allowed_writers":
            continue
        value = article_type_info.get(field_name)
        if isinstance(value, str) and value:
            out.append((field_name, value))
        elif isinstance(value, (list, tuple)):
            for item in value:
                if isinstance(item, str) and item:
                    out.append((field_name, item))
    return out


def extract_article_tool_names(
    article_type_info: Mapping[str, Any],
    known_names: Iterable[str],
) -> Dict[str, Any]:
    """Find tool names named by an article type's definition.

    ``data_queried`` tokens are ``declared``; tokens in directive/curatorial/structure/prose fields
    are ``prose_names``; ``required`` is the sorted union of all tool-shaped tokens. Tokens absent
    from ``known_names`` are returned as ``unrecognized`` so a caller can fall back explicitly
    instead of silently dropping a directive-named tool.
    """
    known = set(known_names)
    declared = set()
    prose = set()
    for field_name, text in _iter_article_texts(article_type_info):
        for match in _TOOL_TOKEN_RE.findall(text):
            if field_name == "data_queried":
                declared.add(match)
            else:
                prose.add(match)
    all_tokens = declared | prose
    return {
        "declared": sorted(declared),
        "prose": sorted(prose - declared),
        "required": sorted(all_tokens),
        "unrecognized": sorted(all_tokens - known),
    }


@dataclass
class ExposurePlan:
    article_type: Optional[str]
    mode: str
    tool_names: List[str] = field(default_factory=list)
    required_names: List[str] = field(default_factory=list)
    core_names: List[str] = field(default_factory=list)
    search_tool_name: Optional[str] = None
    declared_names: List[str] = field(default_factory=list)
    prose_names: List[str] = field(default_factory=list)
    unrecognized_mentions: List[str] = field(default_factory=list)
    unsupported_required: List[str] = field(default_factory=list)
    budget: Optional[int] = None
    fallback_reason: Optional[str] = None
    all_tool_count: int = 0
    omitted_count: int = 0

    def to_dict(self) -> Dict[str, Any]:
        payload = {"schema_version": EXPOSURE_SCHEMA_VERSION, **asdict(self)}
        payload["selected_count"] = len(self.tool_names)
        return payload


def _fallback_full(
    all_names: Sequence[str],
    article_type: Optional[str],
    *,
    required_names: Sequence[str] = (),
    core_names: Sequence[str] = (),
    search_tool_name: Optional[str] = None,
    declared_names: Sequence[str] = (),
    prose_names: Sequence[str] = (),
    unrecognized_mentions: Sequence[str] = (),
    unsupported_required: Sequence[str] = (),
    budget: Optional[int] = None,
    reason: str,
) -> ExposurePlan:
    """Full tool list with an explicit reason; used whenever a selective plan cannot be complete."""
    return ExposurePlan(
        article_type=article_type,
        mode="full",
        tool_names=list(all_names),
        required_names=list(required_names),
        core_names=list(core_names),
        search_tool_name=search_tool_name,
        declared_names=list(declared_names),
        prose_names=list(prose_names),
        unrecognized_mentions=list(unrecognized_mentions),
        unsupported_required=list(unsupported_required),
        budget=budget,
        fallback_reason=reason,
        all_tool_count=len(all_names),
        omitted_count=0,
    )


def select_tools(
    all_tools: Sequence[Any],
    article_type_info: Optional[Mapping[str, Any]] = None,
    *,
    config: Optional[Mapping[str, Any]] = None,
    mode: Optional[str] = None,
    extra_tools: Optional[Sequence[str]] = None,
) -> ExposurePlan:
    """Select the tools to expose for one article type.

    ``mode`` defaults to the config's ``default_mode`` (``"full"``), and ``"full"`` returns every
    available tool in its existing order - the default writer loop is unchanged. ``"selective"``
    returns required + core + search tool within the article type's budget, or falls back to the
    full list with an explicit ``fallback_reason``.
    """
    cfg = load_exposure_config() if config is None else config
    eff_mode = mode if mode is not None else cfg.get("default_mode", DEFAULT_MODE)
    if eff_mode not in VALID_MODES:
        raise ValueError(f"unknown tool exposure mode {eff_mode!r}; expected one of {VALID_MODES}")

    all_names = [tool_name(t) for t in all_tools]
    available_set = set(all_names)
    at_id: Optional[str] = None
    at_info: Mapping[str, Any] = {}
    if isinstance(article_type_info, str):
        at_id = article_type_info
    elif isinstance(article_type_info, Mapping):
        at_id = article_type_info.get("id") or article_type_info.get("article_type")
        at_info = article_type_info

    if eff_mode == "full":
        return ExposurePlan(
            article_type=at_id,
            mode="full",
            tool_names=list(all_names),
            all_tool_count=len(all_names),
            omitted_count=0,
        )

    if at_id is None and not at_info:
        return _fallback_full(
            all_names, None, reason="no_article_type_info",
        )

    # A bare id with no article definition can still use config fallback/overrides, but if it has
    # none we cannot derive required tools safely -> fall back to full.
    has_definition = any(k in at_info for k in ("directive", "data_queried", "curatorial_autonomy",
                                                "structure_directive", "focus"))
    extraction = extract_article_tool_names(at_info, available_set)
    declared = extraction["declared"]
    prose = extraction["prose"]
    unrecognized = extraction["unrecognized"]
    required = list(extraction["required"])

    fallbacks = cfg.get("type_fallbacks") or {}
    fallback_extra_missing: List[str] = []
    if not required and at_id in fallbacks:
        configured = list(fallbacks.get(at_id) or [])
        fallback_extra_missing = [n for n in configured if n not in available_set]
        required = sorted({n for n in configured if n in available_set})
    elif not required and not has_definition and at_id not in (cfg.get("type_overrides") or {}):
        return _fallback_full(all_names, at_id, reason="article_type_definition_missing")

    overrides = (cfg.get("type_overrides") or {}).get(at_id, {}) if at_id else {}
    add = list(overrides.get("add") or []) if isinstance(overrides, Mapping) else []
    remove = set(overrides.get("remove") or []) if isinstance(overrides, Mapping) else set()
    required = sorted((set(required) | set(add)) - remove)
    unsupported = sorted((set(required) | set(fallback_extra_missing)) - available_set)
    required_available = [n for n in required if n in available_set]
    if unsupported:
        return _fallback_full(
            all_names, at_id,
            required_names=required_available,
            declared_names=declared,
            prose_names=prose,
            unrecognized_mentions=unrecognized,
            unsupported_required=unsupported,
            reason="required_tool_unavailable: " + ",".join(unsupported),
        )

    core = [n for n in (cfg.get("core_tools") or []) if n in available_set]
    for name in extra_tools or []:
        if name in available_set and name not in core:
            core.append(name)

    search_cfg = cfg.get("search_mechanism") or {}
    search_name: Optional[str] = None
    if search_cfg.get("enabled", True):
        candidate = search_cfg.get("tool") or TOOL_SEARCH_TOOL_NAME
        if candidate in available_set or candidate == TOOL_SEARCH_TOOL_NAME:
            search_name = candidate
        else:
            return _fallback_full(
                all_names, at_id,
                required_names=required_available,
                core_names=core,
                declared_names=declared,
                prose_names=prose,
                unrecognized_mentions=unrecognized,
                reason=f"search_tool_unavailable: {candidate}",
            )

    budget = int(cfg.get("max_tools_default", 12))
    type_budgets = cfg.get("type_budgets") or {}
    if at_id in type_budgets:
        budget = int(type_budgets[at_id])

    ordered: List[str] = []
    for name in core + [n for n in required_available if n not in core] + ([search_name] if search_name else []):
        if name and name not in ordered:
            ordered.append(name)

    if budget and len(ordered) > budget:
        policy = cfg.get("fallback_policy", "full_on_over_budget")
        if policy == "full_on_over_budget":
            return _fallback_full(
                all_names, at_id,
                required_names=required_available,
                core_names=core,
                search_tool_name=search_name,
                declared_names=declared,
                prose_names=prose,
                unrecognized_mentions=unrecognized,
                budget=budget,
                reason=f"required_{len(ordered)}_exceeds_budget_{budget}",
            )
        raise ValueError(f"unsupported fallback_policy {policy!r}")

    omitted = sum(1 for n in all_names if n not in set(ordered))
    return ExposurePlan(
        article_type=at_id,
        mode="selective",
        tool_names=ordered,
        required_names=required_available,
        core_names=core,
        search_tool_name=search_name,
        declared_names=declared,
        prose_names=prose,
        unrecognized_mentions=unrecognized,
        budget=budget,
        fallback_reason=None,
        all_tool_count=len(all_names),
        omitted_count=omitted,
    )


def resolve_selected_tools(
    plan: ExposurePlan,
    all_tools: Sequence[Any],
    *,
    search_tool: Any = None,
) -> List[Any]:
    """Map an ExposurePlan's tool names back to tool objects, injecting the search mechanism.

    Raises ``KeyError`` if a selected name is neither in ``all_tools`` nor the search tool name,
    so a prompt can never list a tool the writer loop cannot call.
    """
    mapping = {tool_name(t): t for t in all_tools}
    out: List[Any] = []
    for name in plan.tool_names:
        if name in mapping:
            out.append(mapping[name])
        elif name == TOOL_SEARCH_TOOL_NAME and (plan.search_tool_name == TOOL_SEARCH_TOOL_NAME or search_tool is not None):
            out.append(search_tool if search_tool is not None else SEARCH_MECHANISM_TOOL)
        else:
            raise KeyError(f"selected tool {name!r} is not available in the tool catalog")
    return out


def grant_discovered_tools(
    plan: ExposurePlan,
    discovered_names: Sequence[str],
    all_tools: Sequence[Any],
) -> ExposurePlan:
    """Add tools discovered through ``search_research_tools`` to a selective plan.

    Unknown names are ignored (search only returns catalog names); already-exposed names are a
    no-op. If adding the valid names would exceed the plan's budget, the returned plan exposes the
    FULL tool list with an explicit ``fallback_reason`` rather than silently exceeding/dropping.
    """
    if plan.mode != "selective" or not discovered_names:
        return plan
    all_names = [tool_name(t) for t in all_tools]
    available = set(all_names)
    seen = set(plan.tool_names)
    additions: List[str] = []
    for name in discovered_names:
        if name in available and name not in seen:
            seen.add(name)
            additions.append(name)
    if not additions:
        return plan
    new_names = list(plan.tool_names) + additions
    if plan.budget and len(new_names) > plan.budget:
        return _fallback_full(
            all_names, plan.article_type,
            required_names=plan.required_names,
            core_names=plan.core_names,
            search_tool_name=plan.search_tool_name,
            declared_names=plan.declared_names,
            prose_names=plan.prose_names,
            unrecognized_mentions=plan.unrecognized_mentions,
            budget=plan.budget,
            reason=f"discovery_exceeds_budget_{len(new_names)}_{plan.budget}",
        )
    return replace(
        plan,
        tool_names=new_names,
        omitted_count=max(0, plan.all_tool_count - len([n for n in all_names if n in set(new_names)])),
    )


# ---------------------------------------------------------------------------
# Search / find mechanism over the registered full tool catalog
# ---------------------------------------------------------------------------

_CATALOG: List[Dict[str, str]] = []


def register_tool_catalog(tools: Sequence[Any]) -> None:
    """Register the full available tool catalog for ``search_research_tools``."""
    entries = [{"name": tool_name(t), "description": tool_description(t)} for t in tools]
    entries.sort(key=lambda e: e["name"])
    _CATALOG[:] = entries


def reset_tool_catalog() -> None:
    _CATALOG.clear()


def get_tool_catalog() -> List[Dict[str, str]]:
    return [dict(e) for e in _CATALOG]


def search_catalog_entries(
    query: str,
    catalog: Optional[Sequence[Mapping[str, Any]]] = None,
    limit: int = 8,
) -> List[Dict[str, str]]:
    """Rank registered tools by a simple deterministic name/description match."""
    entries = list(_CATALOG if catalog is None else catalog)
    try:
        limit_i = max(1, min(int(limit), 50))
    except (TypeError, ValueError):
        limit_i = 8
    query_text = (query or "").strip()
    tokens = re.findall(r"[a-z0-9_]+", query_text.lower())
    if not tokens:
        return [{"name": e["name"], "description": str(e.get("description") or "")[:240]} for e in entries[:limit_i]]
    q_lower = query_text.lower()
    scored: List[Tuple[int, str, str]] = []
    for e in entries:
        name = str(e["name"])
        desc = str(e.get("description") or "")
        name_l = name.lower()
        desc_l = desc.lower()
        score = 0
        for tok in tokens:
            if tok == name_l:
                score += 20
            elif tok in name_l:
                score += 8
            if tok in desc_l:
                score += 2
        if q_lower in name_l:
            score += 6
        if q_lower in desc_l:
            score += 3
        if score > 0:
            scored.append((-score, name, desc))
    scored.sort(key=lambda item: (item[0], item[1]))
    out: List[Dict[str, str]] = []
    for _neg, name, desc in scored[:limit_i]:
        short = desc if len(desc) <= 240 else desc[:240] + " … (description truncated; call the tool schema for full parameters)"
        out.append({"name": name, "description": short})
    return out


def search_tool_result(query: str, limit: int = 8, *, catalog: Optional[Sequence[Mapping[str, Any]]] = None) -> str:
    """Pure JSON-string search result over the registered or supplied catalog."""
    entries = list(_CATALOG if catalog is None else catalog)
    if not entries:
        return json.dumps({
            "tool": TOOL_SEARCH_TOOL_NAME,
            "query": query,
            "error": "no_tool_catalog_registered",
            "hint": "The dispatcher must call register_tool_catalog(all_tools) before exposing search_research_tools.",
        }, separators=(",", ":"))
    cfg = load_exposure_config()
    max_results = int((cfg.get("search_mechanism") or {}).get("max_results", 8))
    try:
        limit_i = min(max(1, int(limit)), max_results, 50)
    except (TypeError, ValueError):
        limit_i = max_results
    matches = search_catalog_entries(query, entries, limit=limit_i)
    payload = {
        "tool": TOOL_SEARCH_TOOL_NAME,
        "query": query,
        "total_available": len(entries),
        "matches": matches,
        "hint": "These tools exist in the full catalog; ask for one only if it fills a specific gap. The dispatcher may grant a discovered tool within the article tool budget.",
    }
    return json.dumps(payload, separators=(",", ":"), ensure_ascii=False)


@tool
def search_research_tools(query: str, limit: int = 8) -> str:
    """Search the full research tool catalog (C3 find mechanism) by keywords over tool names and descriptions. Returns compact JSON with matching tool names, short descriptions and total_available. Use it when none of the currently available tools covers a gap; discovered tools can be granted within the article's tool budget, otherwise call the matching tool with narrower arguments."""
    return search_tool_result(query, limit=limit)


SEARCH_MECHANISM_TOOL = search_research_tools
