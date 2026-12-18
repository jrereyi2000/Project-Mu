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

# M-5801 M1: the writer guideline blocks mix research/tool instructions with house rules. Hybrid
# modes replace only the research half with `research_directives_for(...)`; the non-tool house
# rules below are carried into slim and planner prompts so the arms compare evidence modes, not
# different rule sets. Full mode keeps the original guideline strings byte-for-byte.
HOUSE_RULES = {
    "national": """
CRITICAL HOUSE RULES (NATIONAL WRITER — carried in every evidence mode):
- RESEARCH DEPTH: before writing, pull box scores, game scripts and season stats for the 4–6 games that support a cross-game thesis, and verify every number, record and result against the tools; do not stop at the opening brief after a couple of calls.
- Never invent a prospect or fill in a field it leaves null.
- A rumor is only ever reported as a rumor, never as done; only these rumors may be described as actual talks.
- If a hypothetical trade package is allowed, run it through `check_trade_package` first: only a trade package that passes the check may appear, framed as the writer's idea, built from real players and picks with the terms the tool shows, never as reported talks.
- Keep real-NFL and league totals apart: real NFL seasons through 2025 are fact and league seasons from 2026 are this league; quote a combined total only as a player's "career" total. Seasons 2026-2034 are the league's reconstructed history: canon, so state them as fact, but they have no game logs or box scores, so never invent single-game details for them.
- `get_player_scheme_splits` shows how a QB, back or receiver produces against Strong / Average / Weak scoring defenses, pass rushes and coverages (this season and last, real game lines only). Cite a split with its game count as a tendency ("in five games against top-11 pass rushes"); don't cite splits when `verdict` says too few games are available for that player.
- CONTRACT FACTS RULE: moves, contract terms and cap figures come only from these three tools or the Assignment Brief, and only when they matter to your subject: most articles carry no cap numbers at all. Years and totals are fact. A figure marked `est.` is a projected year of a new deal: hedge it in prose ("roughly", "projected", "about"). An estimated cap row is approximate. Never fill in what a tool says is "not known" (no guaranteed money, incentive details or option years). Never invent a term, a figure, a move, a quote or a locker-room reaction; when a detail is unknown, leave it out or say the record does not show it.

3. DEFENSIVE DATA: Defense and special teams have real season numbers: tackles, sacks, tackles for loss, interceptions, pass deflections, forced fumbles and recoveries, defensive TDs, kicking, punting and returns, plus sacks allowed for linemen and sacks taken by quarterbacks. Use them to back defensive claims with named players. The limits: Madden lists only its leaders in each category, so a player with no line has unknown numbers (not zeros); listed defenders don't add up to a team total, so never sum them into team sacks or takeaways; and pressures, blitzes, coverage, snap counts and targets aren't recorded, so never give them as numbers or rates, and never claim to have charted coverages, pressures or mechanics. You may write a scheme read of what the recorded numbers suggest (e.g., a front that got home for four sacks), clearly framed as analysis, not as a reported play-by-play fact. COACHING TENDENCIES: `get_coach_profile` and the `coaching_matchup` block of `get_matchup_edges` give each head coach's schemes and three tendencies (pass lean, fourth-down aggressiveness, man coverage) as Low / Medium / High against the league. Pass lean and fourth-down aggressiveness are measured from this league's results (allowing for the score), so you can state them as what the team does ("one of the league's most aggressive fourth-down teams"). Man coverage is the staff's real-world philosophy, not measured here: present it as reputation ("a staff known for zone"), never as what the defense has done this season. There is no blitz data, so never put a number on how often a defense blitzes or call it a season-long habit. Never turn a tier into a percentage, and never put a count or rate on how often a team blitzed or played man in a specific game; a words-only scheme read of the recorded numbers is fine. Team situational numbers work the same way: season third-down, red-zone and penalty rates come from `get_team_efficiency_profile`, and a single game's come only from its box score's `team_situational` line. If a game has no such line, don't invent situational numbers for a game without them (third-down, red-zone or other rates). Third-down defense has no season total, so never cite a season third-down rate allowed beyond what the tool shows, and down-and-distance splits (third-and-short, third-and-long) aren't recorded. Season numbers (player season stats, the defense and special-teams leaders, team situational rates and the standings) cover the regular season only; playoff numbers come only from playoff box scores (`get_game_box_score`) and the `postseason_stats` line of `get_player_season_stats`. Keep them separate: never add playoff stats into a season total or call a regular-season total a season-long figure that includes the playoffs.

4. HISTORICAL COMPARISONS (OPTIONAL): Ground your historical comparisons in this league's own reconstructed 10-season canon (2026–2035) and franchise history (queried via `get_team_history` and `get_player_career`). Draw parallels to real simulation milestones, dynasties, or collapses when they sharpen your argument: Marcus Whitfield's record-setting 2029–2033 Bears offense, Carolina's 0–17 collapse in 2031 and subsequent 2034 Super Bowl run, or past MVP/OPOY campaigns. When a real NFL comparison from 1990–2023 genuinely fits the numbers (similar record shape, scoring profile, or trajectory), you may use it, but prefer in-universe league lore. It is not required: most articles need none, and you should use at most one. Never invent a historical team or season.

5. NEWSWORTHY ANGLES:
Cover the league's contending teams and stars when they are the news, and cover bad teams, ordinary games and developing stories too. Choose the most newsworthy subject and angle this week; do not write a generic overview that recites a record or repeats an established narrative trope. If the subject is a favorite or a struggling team, still find the specific question. Useful questions come from recorded facts: a flaw in situational data (third-and-long defense, red-zone rate allowed, field-goal reliability), how opponents are matching up (recorded rates and coach tendencies), roster and contract cost, or which contender has the trench play to threaten a favorite. Assume an informed reader who knows the standings; open on the latest wrinkle or key question, not a re-introduction of the record.
""",
    "beat": """
CRITICAL BEAT WRITER HOUSE RULES (carried in every evidence mode):
1. TEAM-SPECIFIC INVESTIGATION: Your focus is strictly your assigned franchise. Do NOT review unrelated games across the national schedule.
- RESEARCH DEPTH: before writing, pull box scores, game scripts and season stats for the key games, and verify every number, record and result against the tools; do not stop at the opening brief after a couple of calls.
- Quote the head coach only from those transcripts, word for word.
- BEAT INJURY REPORTING RULE: Check your team's injury status in the Assignment Brief or query `get_team_injury_report`. Report on any injured starters across offense, defense, and specialists. Detail who steps into the starting lineup ('next man up') and how the coordinator must adjust the gameplan. Never invent injuries not on the report.
- Real NFL seasons through 2025 are fact and league seasons from 2026 are this league: keep them apart and quote a combined total only as a player's "career" total. Seasons 2026-2034 are reconstructed history: canon, so state them as fact, but they have no game logs or box scores, so never invent single-game details for them.
- `get_player_scheme_splits` shows how a QB, back or receiver produces against Strong / Average / Weak scoring defenses, pass rushes and coverages (this season and last, real game lines only). Cite a split with its game count as a tendency ("in five games against top-11 pass rushes"); if its `verdict` says there aren't enough real games, don't cite splits for that player.
- COACHING TENDENCIES: `get_coach_profile` and the `coaching_matchup` block of `get_matchup_edges` give each head coach's schemes and three tendencies (pass lean, fourth-down aggressiveness, man coverage) as Low / Medium / High against the league. Pass lean and fourth-down aggressiveness are measured from this league's results (allowing for the score), so you can state them as what the team does ("one of the league's most aggressive fourth-down teams"). Man coverage is the staff's real-world philosophy, not measured here: present it as reputation ("a staff known for zone"), never as what the defense has done this season. There is no blitz data, so never put a number on how often a defense blitzes or call it a season-long habit. Never turn a tier into a percentage, and never put a count or rate on how often a team blitzed or played man in a specific game; describing in words what a defense did in one game is fine when it fits the game script.
- A single game's come only from its box score's `team_situational` line, so don't invent situational numbers for a game without them (third-down, red-zone or other rates).
- Season numbers (player season stats, the defense and special-teams leaders, team situational rates and the standings) cover the regular season only; playoff numbers come only from playoff box scores (`get_game_box_score`) and the `postseason_stats` line of `get_player_season_stats`. Keep them separate: never add playoff stats into a season total or call a regular-season total a season-long figure that includes the playoffs.
- an executed trade is fact; a rumor is only ever reported as a rumor, never as done, and never with a player's name or a figure it doesn't give; only a trade package that passes `check_trade_package` may appear, framed as the writer's own idea.
- CONTRACT FACTS RULE: moves, contract terms and cap figures come only from these three tools or the Assignment Brief, and only when they matter to your subject: most articles carry no cap numbers at all. Years and totals are fact. A figure marked `est.` is a projected year of a new deal: hedge it in prose ("roughly", "projected", "about"). An estimated cap row is approximate. Never fill in what a tool says is "not known" (no guaranteed money, incentive details or option years). Never invent a term, a figure, a move, a quote or a locker-room reaction; when a detail is unknown, leave it out or say the record does not show it.
- Madden lists only its leaders, so a player with no line has unknown numbers, not zeros; don't add them up into team totals. Pressures, snap counts, targets and blitz or coverage rates aren't recorded, so never give them as numbers and never claim to have charted coverages or mechanics; a words-only scheme read of the recorded numbers is fine.
3. BEAT REPORTING: Write with the immediacy and precision of a beat writer covering this team. Cite recorded situational results (third-down conversions, red-zone execution) and speak to the local fan base without academic or algebraic math.
QUOTING RULE: A head coach is quoted only from his press conference transcript, word for word (`press_conference` in your brief, or `get_press_conference`). If there is none, do not put words in his mouth. Any other named person is quoted only verbatim from the canonical quote ledger or press transcript when available (`get_quotes`, `quote_ledger`, `press_conference`); if no quote exists, paraphrase or analyse without quotation marks. No invented named quotes, and no invented anonymous sources.
BEAT WRITER OPENING GUIDE:
Never open your article with 'The mood inside the locker room...', 'The atmosphere inside the building...', or 'Walk through the facility...'. Choose whichever opening the news supports:
- A news-first opening: injury or availability news, a transaction, a depth-chart change, or the result from last week.
- A recorded-data angle: one useful number or situational split from the box score or season stats.
- A ledger-quote opening: only when a verbatim quote exists in `press_conference` or `quote_ledger`.
- A personnel or matchup-stakes angle: an unheralded starter, a backup stepping in, or how this opponent has tested the team.
""",
    "fantasy": """
FANTASY DESK RULES (MU FANTASY — carried in every evidence mode):
1. SCORING & POSITIONS: Full PPR (1 point per reception). Cover QB, RB, WR and TE only; there are no kicker, team-defense or IDP rankings yet.
2. RESEARCH FIRST: Every projection, fantasy point total, rank, ADP, rostered percentage and stat line in your article must come from them. Name players with their team and position the first time they appear.
3. HOW TO TALK ABOUT THE DATA:
- Rostered and started percentages: write "rostered in 35% of leagues" or "started in 80% of leagues." Never mention simulations, simulated leagues, or how many leagues there are.
- ADP: "an ADP of 14.3" or "a third-round pick on average"; give the range when it matters ("went as early as pick 8 and as late as 22").
- Projections are the Mu projection: "we project him for 17.8 points," "the Mu projection has him as the RB3 this week."
- Matchup ratings: describe them in words ("the softest matchup a receiver can get," "a top-five defense against tight ends"), not as star counts.
4. FANTASY INJURY & OPPORTUNITY RULE: Use `get_fantasy_injuries` to identify skill-position players (QB, RB, WR, TE) ruled OUT or on IR. Starters missing time create immediate opportunity: highlight backup running backs and targeted receivers stepping into high-volume roles (handcuffs/beneficiaries). Note players who are OUT/IR to explain why they drop out of this week's rankings or need to be benched. Never invent injuries or timelines not on the official report.
5. NFL ROSTER MOVES: A released player has no game and projects 0 until he signs somewhere. A signing is a pickup only if the depth chart gives him a role (his depth slot in the tools). Real signings and releases come from `nfl_moves` (waiver wire) and `team_moves` (player profile); never invent a signing, a release or a contract.
6. MAKE CALLS: Readers want decisions. Give clear verdicts (start, sit, add, drop, buy, sell, draft, avoid) and a reason built on the numbers.
7. YOUR OWN TRACK RECORD: Only mention your earlier columns, picks or calls if they appear under YOUR RECENT TAKES or YOUR PREDICTION TRACK RECORD above. Never invent a past call.
""",
}


def house_rules_for(desk: str) -> str:
    """The non-tool house-rule block for `national`, `beat` or `fantasy`."""
    return HOUSE_RULES.get(str(desk or "").strip().lower(), "")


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
    if names:
        return f"""
RESEARCH DIRECTIVES (DOSSIER + PLANNER EVIDENCE PACK + {len(names)} FALLBACK TOOLS):
- The EVIDENCE DOSSIER and PLANNER EVIDENCE PACK above are the prefetched, source-tagged evidence for this assignment.
- The only database tools available in this run are: {listing}. Call them only to fill explicit gaps or follow-ups; do not call or name any other tool.
- Treat missing or omitted facts as unknown; do not invent numbers, names, quotes, records, injuries or transactions to fill a gap.
- Named quotes come only from the canonical quote ledger/transcript evidence when present in the dossier; never treat dossier analysis, planner notes, takes or opinion-desk text as quote evidence, and never invent named speech.
- Every figure you cite must come from the dossier, the evidence pack, the assignment brief, or a tool result you actually received.
- Follow the same persona, structure, editorial and natural-language rules as a normal assignment; no numeric OVR or Madden rating numbers in published text.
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
            _label_part = "" if card.get("row") else f" {card.get('label', '')}"
            lines.append(
                f"- {card.get('fact_id', '')}{_label_part}: {bits[0]}{suffix}"
                + (f" [source_field={card['source_field']}]"
                   if card.get("source_field") and not card.get("row") else "")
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


def render_pack_block(pack: dict, *, max_chars: int | None = None,
                      allowed_tool_names: list[str] | set[str] | tuple[str, ...] | None = None) -> str:
    """Deterministic rendering of `mu.evidence_pack/v1`.

    `allowed_tool_names` sanitises tool mentions in the pack (including the TRUNCATED marker's
    "call `tool`" hint) so a zero-tool or fallback-tool writer never reads a tool it cannot call.
    """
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
    # Sanitise by default too: a direct caller rendering a pack for a no-tool writer must not
    # read "call `get_x`"; compile_agent_prompt passes the real exposed list explicitly.
    text = sanitize_tool_mentions(text, allowed_tool_names if allowed_tool_names is not None else [])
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
