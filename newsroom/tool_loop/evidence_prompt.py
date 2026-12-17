"""Availability-specific prompt blocks, dossier/pack rendering and slim tool sets (U1).

V3's prompt contamination came from copying the full writer prompt into a no-tools arm. Every
block here is generated from the tools actually exposed in the run's mode; the full mode keeps
the existing prompt text byte-for-byte through `swarm_dispatcher.compile_agent_prompt`.
"""
from __future__ import annotations

import copy
import hashlib
import json
import os
import re
from functools import lru_cache

from newsroom.tool_loop.tool_cache import READ_ONLY_TOOLS

CONFIG_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "config")
DOSSIER_TEMPLATES_PATH = os.path.join(CONFIG_DIR, "dossier_templates.json")
SLIM_TOOL_SETS_PATH = os.path.join(CONFIG_DIR, "slim_tool_sets.json")
ARTICLE_TYPES_PATH = os.path.join(CONFIG_DIR, "article_types.json")

TOOL_TOKEN_RE = re.compile(r"\b(?:get_[a-z0-9_]+|check_trade_package|search_league_memory)\b")
KNOWN_TOOL_NAMES = frozenset(READ_ONLY_TOOLS)


@lru_cache(maxsize=1)
def load_dossier_templates() -> dict:
    with open(DOSSIER_TEMPLATES_PATH, encoding="utf-8") as handle:
        return json.load(handle)


@lru_cache(maxsize=1)
def load_slim_tool_sets() -> dict:
    with open(SLIM_TOOL_SETS_PATH, encoding="utf-8") as handle:
        return json.load(handle)


@lru_cache(maxsize=1)
def load_article_types() -> dict:
    with open(ARTICLE_TYPES_PATH, encoding="utf-8") as handle:
        return json.load(handle).get("article_types", {})


def family_for_article_type(article_type: str | None, templates: dict | None = None) -> str | None:
    templates = templates or load_dossier_templates()
    wanted = str(article_type or "").strip().upper()
    if not wanted:
        return None
    for family, cfg in templates.get("families", {}).items():
        if wanted in {str(t).upper() for t in cfg.get("article_types", [])}:
            return family
    if wanted.startswith("FANTASY_") and "fantasy" in templates.get("families", {}):
        return "fantasy"
    return None


def validate_slim_config(known_tool_names: set[str] | frozenset[str] | None = None) -> None:
    """Raise ValueError when a configured slim tool name is not a real writer tool."""
    known = set(known_tool_names) if known_tool_names is not None else set(KNOWN_TOOL_NAMES)
    cfg = load_slim_tool_sets()
    names = list(cfg.get("default_followup_tools") or [])
    for family, fam_cfg in (cfg.get("families") or {}).items():
        names.extend(fam_cfg.get("tools") or [])
        if fam_cfg.get("max_tools") is not None and len(fam_cfg.get("tools") or []) > int(fam_cfg["max_tools"]):
            raise ValueError(f"slim tool family {family!r} exceeds max_tools")
    for at, tools in (cfg.get("per_type_overrides") or {}).items():
        names.extend(tools or [])
    missing = sorted({n for n in names if n not in known})
    if missing:
        raise ValueError("slim_tool_sets.json names unknown tools: " + ", ".join(missing))


def _named_tools_in_article_type(article_type: str) -> set[str]:
    info = load_article_types().get(str(article_type or "").upper()) or {}
    text = " ".join(str(info.get(key) or "") for key in (
        "name", "directive", "curatorial_autonomy", "data_queried", "focus",
        "example_prompt_hook", "structure_directive"))
    return {tok for tok in TOOL_TOKEN_RE.findall(text) if tok in KNOWN_TOOL_NAMES or tok.startswith("get_")}


def slim_tool_plan(article_type: str | None, known_tool_names: set[str] | frozenset[str] | None = None) -> dict:
    """Return the deterministic slim tool plan for `article_type`.

    Result: `{"family": str|None, "fallback_full": bool, "tool_names": list[str], "reason": str}`.
    Exploratory types, types naming a tool outside their slim set, and types whose directive
    names more than `max_tools` tools fall back to the full loop rather than an incomplete set.
    """
    known = set(known_tool_names) if known_tool_names is not None else set(KNOWN_TOOL_NAMES)
    templates = load_dossier_templates()
    slim_cfg = load_slim_tool_sets()
    family = family_for_article_type(article_type, templates)
    if not family:
        return {"family": None, "fallback_full": True, "tool_names": [], "reason": "no family template"}
    tmpl = templates.get("families", {}).get(family, {})
    fam_cfg = (slim_cfg.get("families") or {}).get(family) or {}
    if tmpl.get("full_loop_fallback") or (family == "exploratory" and slim_cfg.get("exploratory_behavior") == "full_loop"):
        return {"family": family, "fallback_full": True, "tool_names": [], "reason": "full-loop fallback"}
    override = (slim_cfg.get("per_type_overrides") or {}).get(str(article_type or "").upper())
    base = list(override if override is not None else (fam_cfg.get("tools") or []))
    follow = list(slim_cfg.get("default_followup_tools") or [])
    ordered = []
    for name in base + follow:
        if name not in ordered:
            ordered.append(name)
    missing = sorted(n for n in ordered if n not in known)
    if missing:
        raise ValueError("slim set names unavailable tools: " + ", ".join(missing))
    max_tools = fam_cfg.get("max_tools")
    named = _named_tools_in_article_type(article_type)
    if max_tools is not None and len(named) > int(max_tools):
        return {"family": family, "fallback_full": True, "tool_names": [], "reason": "directive names too many tools"}
    absent = sorted(n for n in named if n not in ordered)
    if absent:
        return {"family": family, "fallback_full": True, "tool_names": [],
                "reason": "directive names tool outside slim set: " + ", ".join(absent)}
    return {"family": family, "fallback_full": False, "tool_names": ordered, "reason": "slim set"}


def slim_tool_names_for(article_type: str | None, known_tool_names: set[str] | frozenset[str] | None = None) -> list[str] | None:
    """The slim tool names, or None when the type falls back to the full loop."""
    plan = slim_tool_plan(article_type, known_tool_names)
    return None if plan.get("fallback_full") else list(plan["tool_names"])


def tool_inventory_block(mode: str, tool_names: list[str] | tuple[str, ...],
                         tool_descriptions: str) -> str:
    mode = normalize_tool_mode(mode)
    count = len(tool_names)
    if mode == "full":
        return (
            "AVAILABLE DATABASE REAC/TOOLS:\n"
            "You have autonomous access to query the simulation database using these functions:\n"
            f"{tool_descriptions}\n\n"
        )
    if mode == "slim":
        return (
            f"AVAILABLE DATABASE REAC/TOOLS (SLIM SET — {count} tools):\n"
            "The EVIDENCE DOSSIER below already contains the prefetched evidence. These are the only "
            "database tools available in this mode; call them only to fill explicit gaps or follow up:\n"
            f"{tool_descriptions}\n\n"
        )
    if mode in ("dossier_only", "planner_writer"):
        if count:
            return (
                f"AVAILABLE DATABASE REAC/TOOLS (WRITER FALLBACK — {count} tools):\n"
                "A frozen EVIDENCE DOSSIER (and PLANNER EVIDENCE PACK when supplied) is in your task. "
                "These fallback tools are the only database tools available:\n"
                f"{tool_descriptions}\n\n"
            )
        return (
            "AVAILABLE DATABASE REAC/TOOLS (NONE — DOSSIER ONLY):\n"
            "No database tools are available in this mode. Use the EVIDENCE DOSSIER (and PLANNER "
            "EVIDENCE PACK when supplied) only; if a fact is missing, do not invent it.\n\n"
        )
    raise ValueError(f"unknown tool mode {mode!r}")


def normalize_tool_mode(tool_mode: str | None) -> str:
    value = str(tool_mode or "full").strip().lower()
    aliases = {"none": "dossier_only", "no_tools": "dossier_only", "no-tools": "dossier_only",
               "dossier": "dossier_only", "planner": "planner_writer"}
    value = aliases.get(value, value)
    if value not in ("full", "slim", "dossier_only", "planner_writer"):
        raise ValueError(f"unknown tool_mode {tool_mode!r}")
    return value


def research_directives_for(mode: str, tool_names: list[str] | tuple[str, ...],
                            article_type: str | None = None,
                            directives_cfg: dict | None = None) -> str:
    """Mode-specific research instructions. Full mode is handled by the existing prompt text."""
    mode = normalize_tool_mode(mode)
    if mode == "full":
        return ""
    names = list(tool_names or [])
    listing = ", ".join(f"`{n}`" for n in names) if names else "none"
    if mode == "slim":
        return f"""
RESEARCH DIRECTIVES (SLIM TOOL SET — {len(names)} tools available):
- The EVIDENCE DOSSIER above is the prefetched, source-tagged evidence for this assignment. Treat it as the first research pass.
- The only database tools available in this run are: {listing}. Call them only to fill explicit gaps, omitted rows, or follow-ups; do not call or name any other tool.
- When the dossier reports MISSING or omits rows, either call an available tool listed above or treat the value as unknown. Never invent a number, name, quote, record, injury or transaction to fill a gap.
- Every figure you cite must come from the dossier, the assignment brief, or a tool result you actually received.
- Named quotes come only from the canonical quote ledger/transcript evidence when present in the dossier; never treat dossier analysis, takes or opinion-desk text as quote evidence, and never invent named speech.
- No numeric OVR or Madden rating numbers in published text.
"""
    return f"""
RESEARCH DIRECTIVES (DOSSIER + PLANNER EVIDENCE PACK ONLY):
- No database tools are available for the writer in this mode. Compose from the EVIDENCE DOSSIER and the PLANNER EVIDENCE PACK above.
- Treat missing or omitted facts as unknown; do not invent numbers, names, quotes, records, injuries or transactions to fill a gap.
- Named quotes come only from the canonical quote ledger/transcript evidence when present in the dossier; never treat dossier analysis, planner notes, takes or opinion-desk text as quote evidence, and never invent named speech.
- Every figure you cite must come from the dossier, the evidence pack, or the assignment brief.
- Follow the same persona, structure, editorial and natural-language rules as a normal assignment; no numeric OVR or Madden rating numbers in published text.
"""


def render_dossier_block(dossier: dict, *, max_chars: int | None = None,
                         allowed_tool_names: list[str] | set[str] | tuple[str, ...] | None = None) -> str:
    """Deterministic compact writer-facing rendering of `mu.evidence_dossier/v1`."""
    if not dossier:
        return ""
    lines = [
        f"EVIDENCE DOSSIER ({dossier.get('schema_version', 'mu.evidence_dossier/v1')} · "
        f"dossier_id={dossier.get('dossier_id', '')})",
        f"Publication horizon: Season {(dossier.get('publication_horizon') or {}).get('season')} "
        f"Week {(dossier.get('publication_horizon') or {}).get('week')}; "
        f"article_type={dossier.get('article_type')}; slot={dossier.get('slot')}; "
        f"agent={dossier.get('agent_id')}",
    ]
    subject = dossier.get("subject") or {}
    lines.append(
        f"Subject: kind={subject.get('kind')} team_id={subject.get('team_id')} "
        f"game_id={subject.get('game_id')} note={subject.get('note') or ''}"
    )
    freshness = dossier.get("freshness") or {}
    lines.append(
        f"Freshness: as_of_rule={freshness.get('as_of_rule', '')}; latest_only_fields="
        f"{', '.join(freshness.get('latest_only_fields') or []) or 'none'}"
    )
    lines.append("Sections:")
    for section in dossier.get("sections") or []:
        source = section.get("source") or {}
        lines.append(
            f"### [{section.get('id')}] {section.get('title', '')} — status={section.get('status')} "
            f"(source={source.get('tool')}, args={json.dumps(source.get('args') or {}, sort_keys=True)})"
        )
        for card in section.get("cards") or []:
            bits = [str(card.get("value"))]
            if card.get("unit"):
                bits.append(str(card["unit"]))
            if card.get("scope"):
                bits.append(str(card["scope"]))
            if card.get("league_rank") not in (None, ""):
                bits.append(f"rank {card['league_rank']}")
            if card.get("as_of"):
                bits.append(str(card["as_of"]))
            suffix = " (" + ", ".join(bits[1:]) + ")" if len(bits) > 1 else ""
            lines.append(
                f"- {card.get('fact_id', '')} {card.get('label', '')}: {bits[0]}{suffix}"
                + (f" [source_field={card['source_field']}]" if card.get("source_field") else "")
            )
        if not (section.get("cards") or []):
            lines.append("- (no cards; status=" + str(section.get("status")) + ")")
        labels = section.get("labels") or {}
        for key in ("ranked_by", "metric_labels", "metric_scope", "not_recorded", "latest_only_fields", "source_conflict"):
            val = labels.get(key)
            if val not in (None, {}, [], ""):
                lines.append(f"  LABEL {key}: {json.dumps(val, sort_keys=True, ensure_ascii=False)}")
        if section.get("omissions"):
            lines.append(f"  OMISSIONS: {json.dumps(section['omissions'], sort_keys=True)}")
        if section.get("detail"):
            lines.append(f"  NOTE: {section['detail']}")
    lines.append("Missing / unknown:")
    missing = dossier.get("missing") or []
    if not missing:
        lines.append("- none")
    for item in missing:
        tool = (item.get("expand_tool") or "a listed tool")
        lines.append(
            f"- MISSING: {item.get('section')} — {item.get('reason')}; call {tool} or treat as unknown"
        )
    conflicts = dossier.get("source_conflicts") or []
    if conflicts:
        lines.append("Source conflicts (both values must be shown as conflicting, never silently resolved):")
        for item in conflicts:
            lines.append(f"- {item.get('section')}: {item.get('detail')}")
    quotes = dossier.get("quotes")
    if isinstance(quotes, dict) and quotes.get("available"):
        lines.append("Canonical quote ledger entries (the only citable named speech):")
        for entry in quotes.get("entries") or []:
            lines.append(f"- {json.dumps(entry, sort_keys=True, ensure_ascii=False)}")
    elif isinstance(quotes, dict) and quotes.get("note"):
        lines.append(f"Quote ledger: {quotes['note']}")
    lines.append("END EVIDENCE DOSSIER")
    text = "\n".join(lines) + "\n"
    if allowed_tool_names is not None:
        text = sanitize_tool_mentions(text, allowed_tool_names)
    effective_max = max_chars if max_chars is not None else dossier.get("max_chars")
    if effective_max is not None and len(text) > int(effective_max):
        budget = max(1, int(effective_max))
        marker = f"\n[EVIDENCE DOSSIER TRUNCATED: {len(text) - budget} chars omitted by max_chars safety cap]\n"
        if len(marker) >= budget:
            return marker[:budget]
        head = text[:budget - len(marker)]
        return head + marker
    return text


def render_pack_block(pack: dict, *, max_chars: int | None = None) -> str:
    """Deterministic rendering of `mu.evidence_pack/v1`."""
    if not pack:
        return ""
    lines = [
        f"PLANNER EVIDENCE PACK ({pack.get('schema_version', 'mu.evidence_pack/v1')} · "
        f"pack_id={pack.get('pack_id', '')} · base_dossier_id={pack.get('base_dossier_id', '')})",
        f"Planner model: {pack.get('planner_model')}; planner_failed={bool(pack.get('planner_failed'))}",
    ]
    if pack.get("error"):
        lines.append(f"Planner error: {pack['error']}")
    calls = pack.get("calls") or []
    if not calls:
        lines.append("Follow-up calls: none.")
    for idx, call in enumerate(calls, 1):
        lines.append(
            f"### Call {idx}: {call.get('tool')} {json.dumps(call.get('args') or {}, sort_keys=True)} "
            f"status={call.get('status')} chars={call.get('chars', 0)}"
        )
        if call.get("text"):
            lines.append(str(call["text"]))
        if call.get("error"):
            lines.append(f"ERROR: {call['error']}")
    if pack.get("missing"):
        lines.append("Still missing / unknown:")
        for item in pack["missing"]:
            lines.append(f"- {item.get('fact')}: {item.get('why')}")
    lines.append("END PLANNER EVIDENCE PACK")
    text = "\n".join(lines) + "\n"
    if max_chars is not None and len(text) > int(max_chars):
        budget = max(1, int(max_chars))
        marker = f"\n[EVIDENCE PACK TRUNCATED: {len(text) - budget} chars omitted by max_chars safety cap]\n"
        if len(marker) >= budget:
            return marker[:budget]
        return text[:budget - len(marker)] + marker
    return text


def assert_no_unavailable_tool_mentions(prompt: str, allowed_tool_names: list[str] | set[str] | tuple[str, ...]) -> list[str]:
    """Names of database tools mentioned in `prompt` that are not in the exposed list.

    Returns a sorted unique list. Used in tests and experiment preflight; a non-empty list
    blocks a run rather than sending a prompt that names a tool the writer cannot call.
    """
    allowed = set(allowed_tool_names or [])
    catalog = set(KNOWN_TOOL_NAMES) | {"get_quotes"}
    mentioned = set(TOOL_TOKEN_RE.findall(prompt or ""))
    # Only registered tool names count; ordinary prose such as "get_team_profile" in an old
    # assignment note is not a callable and must not block the byte-identical full prompt.
    return sorted(tok for tok in mentioned if tok not in allowed and tok in catalog)


def sanitize_tool_mentions(text: str, allowed_tool_names: list[str] | set[str] | tuple[str, ...]) -> str:
    """Replace mentions of unavailable database tools with a neutral phrase (prompt hygiene)."""
    if not text:
        return text
    allowed = set(allowed_tool_names or [])

    def _replace(match):
        tok = match.group(0)
        if tok in allowed:
            return tok
        return "your available research tools"

    # Backticked unavailable tool names first, so we don't leave awkward backticks.
    def _backtick(match):
        tok = match.group(1)
        if tok in allowed:
            return match.group(0)
        return "the available research tools"

    text = re.sub(r"`(get_[a-z0-9_]+|check_trade_package|search_league_memory)`", _backtick, text)
    return TOOL_TOKEN_RE.sub(_replace, text)


def insert_before_task(task_instruction: str, block: str) -> str:
    """Insert an evidence block between ASSIGNMENT BRIEF and TASK (or append safely)."""
    if not block:
        return task_instruction
    marker = "\nTASK:\n"
    if marker in task_instruction:
        before, after = task_instruction.split(marker, 1)
        return before.rstrip("\n") + "\n\n" + block.rstrip("\n") + "\n\nTASK:\n" + after
    return task_instruction.rstrip("\n") + "\n\n" + block.rstrip("\n") + "\n"


def config_sha256(path: str) -> str:
    with open(path, "rb") as handle:
        return hashlib.sha256(handle.read()).hexdigest()
