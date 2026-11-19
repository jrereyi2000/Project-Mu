"""The voice cast for a season: a database query, not a list (VOICE_CAST_SCAFFOLDING_PLAN.md §2.1).

`cast` answers who speaks in a season — the GMs whose tenure is open, the owners, the media (the writer personas
plus each team's beat reporters) and, on request, the head coaches — with one **id-based** `person_key` per person.
The key is what the voice registry is filed under, so it must survive a rename and change when a person is
replaced:

    gm:<gm_profiles.id>      owner:<TEAM abbreviation>      media:<persona_id>      coach:<coaches.id>

A replacement GM is a different person and therefore a different voice; that is the whole reason the key is an id
and never a name. The 2034 cast is that same query at 2034, not a list anybody maintains by hand.

`voice_source` is JR's Q1 split (2026-11-19): every beat reporter is assigned a **stock** catalogue voice and
spends no design slot and carries no TTL; the GMs, the owners, the national media personas and the head coaches are
**designed**. `summarise` does the cap arithmetic against `CAP` (200 stored voices per Gemini project) and refuses
a cast whose designed total exceeds it.

A row is:

    {"person_key", "role", "team", "display_name", "voice_source", "persona_source", "brief_input"}

`role` is one of `CAST_ROLES`; `team` is the club abbreviation, or None for a national media persona; `persona_source`
names the table the material came from (`gm_profiles`, `team_owners`, `persona_sliders`, `agent_memories`,
`coach_tenures`, or `synthetic` for a beat seat made up because no `agent_memories` rows exist). `brief_input` is
the raw persona material the brief unit needs, with the same keys on every row (None or [] where a role has none):
`team`, `team_city`, `team_name`, `sliders`, `traits`, `voice_card`, `voice_card_source`, `archetype`, `handle`,
`persona_id`, `profile_key`, `slant`, `schemes`.

The cast is derived from tables that a tuning database may not have. Every optional table is therefore checked with
`to_regclass` first (the project idiom, newsroom/personas.py:280): a database without `persona_sliders`,
`team_owners` or `agent_memories` still yields a cast, plus a note in `Cast.notes` saying what is missing. Nothing
is ever invented except the beat *seats*, which are placeholders whose shape keeps a report stable, and they are
named as such.

    from tools.voice_cast.cast import cast, summarise
    rows = cast(cur, 2027)
    report = summarise(rows, registry)
"""
import inspect
import json

CAST_ROLES = ("gm", "owner", "media", "coach")
CAP = 200                       # Gemini's stored-voice project cap (VOICE_AGENTS_FEASIBILITY.md §10)
STOCK_ROLES = ("media:beat",)   # Q1: the beat is assigned from the catalogue, never designed

BEAT_ARCHETYPE = "LOCAL_BEAT_REPORTER"
SLIDER_FIELDS = ("temperament", "sociability", "confidence", "openness", "warmth", "drive")


class Cast(list):
    """The cast rows, plus `notes` on what the database could not supply (e.g. no `team_owners` rows).

    A list subclass so callers iterate, index and compare it exactly like the rows themselves; the notes are how the
    command says "there are no owners yet" without inventing one.
    """

    def __init__(self, rows=(), notes=None):
        super().__init__(rows)
        self.notes = list(notes or ())


# ------------------------------------------------------------------------------------- casting ---
def cast(cur, season, *, roles=("gm", "owner", "media")) -> Cast:
    """Every person with a voice in `season`: GMs open at that season, owners, media (and coaches on request).

    `season` filters the GM and coach tenures; owners and media personas are season-independent. Unknown roles raise
    rather than being ignored, because an unrecognised seat must not silently vanish from a plan.
    """
    try:
        season = int(season)
    except (TypeError, ValueError):
        raise ValueError(f"season must be a year, got {season!r}") from None
    wanted = set(roles or ())
    unknown = sorted(wanted - set(CAST_ROLES))
    if unknown:
        raise ValueError(f"unknown cast role(s) {unknown}: CAST_ROLES are {CAST_ROLES}")

    notes = []
    teams = _teams(cur)
    by_id = {t["id"]: t for t in teams.values()}
    material = _persona_material(cur, notes)

    collected = []
    for role in CAST_ROLES:                     # canonical order, so a re-run prints the same cast
        if role not in wanted:
            continue
        if role == "gm":
            collected.extend(_gm_rows(cur, season, teams, material))
        elif role == "owner":
            collected.extend(_owner_rows(cur, teams, material, notes))
        elif role == "media":
            collected.extend(_media_rows(cur, teams, by_id, material, notes))
        elif role == "coach":
            collected.extend(_coach_rows(cur, season, teams, material, notes))

    rows, seen = [], set()
    for row in collected:
        if row["person_key"] in seen:
            notes.append(f"duplicate person_key {row['person_key']} dropped from the cast")
            continue
        seen.add(row["person_key"])
        rows.append(row)
    return Cast(rows, notes)


def summarise(people, registry) -> dict:
    """The cap arithmetic for a cast.

    {"by_role": {role: n}, "total": n, "designed": n, "stock": n, "headroom": CAP - stored voices, "over_cap": bool}

    Headroom is the registry's own count of **stored** voices — a `stock` row is a catalogue reference, so it never
    consumes a slot. `registry` may be a `Registry` (its `headroom()` is preferred, its `active()` rows are counted
    otherwise), or a plain int of stored voices. A cast whose designed total exceeds `CAP` is refused; `over_cap`
    reports the case a returned cast can still be in — a registry that itself holds more stored voices than the cap.
    """
    rows = list(people or ())
    voice_sources = {str(row.get("voice_source")) for row in rows}
    if voice_sources - {"design", "stock"}:
        raise ValueError(f"every person needs voice_source 'design' or 'stock', got {sorted(voice_sources)}")
    by_role = {}
    for role in CAST_ROLES:
        count = sum(1 for row in rows if str(row.get("role")) == role)
        if count:
            by_role[role] = count
    total = len(rows)
    designed = sum(1 for row in rows if row.get("voice_source") == "design")
    stock = sum(1 for row in rows if row.get("voice_source") == "stock")
    headroom = _headroom(registry)
    if designed > CAP:
        raise ValueError(f"the cast needs {designed} designed voices, over the cap of {CAP}")
    return {"by_role": by_role, "total": total, "designed": designed, "stock": stock,
            "headroom": headroom, "over_cap": headroom < 0}


def _headroom(registry) -> int:
    """CAP minus the stored voices the registry holds (stock rows never take a slot)."""
    if isinstance(registry, int) and not isinstance(registry, bool):
        if registry < 0:
            raise ValueError(f"stored voice count cannot be negative, got {registry}")
        return CAP - registry
    if registry is None:
        raise TypeError("summarise needs the registry (or its stored-voice count); got None")

    method = getattr(registry, "headroom", None)
    if callable(method):
        if _takes_an_argument(method):
            return int(method(CAP))
        return int(method())
    if isinstance(method, int) and not isinstance(method, bool):
        return int(method)

    active = getattr(registry, "active", None)
    if callable(active):
        return CAP - sum(1 for row in (active() or []) if not _is_stock(row))
    raise TypeError(f"summarise needs an object with headroom()/active(), or a stored-voice count; "
                    f"got {type(registry).__name__}")


def _takes_an_argument(method) -> bool:
    try:
        return len(inspect.signature(method).parameters) >= 1
    except (TypeError, ValueError):         # a builtin or a C callable: ask it for the default
        return False


def _is_stock(row) -> bool:
    """A registry row that is a catalogue reference, in either the dict shape or an object's attribute."""
    if isinstance(row, dict):
        if "stock" in row:
            return bool(row["stock"])
        return str(row.get("voice_source") or "") == "stock"
    stock = getattr(row, "stock", None)
    if stock is not None:
        return bool(stock)
    return str(getattr(row, "voice_source", "") or "") == "stock"


# ------------------------------------------------------------------------------------- roles ---
def _gm_rows(cur, season, teams, material):
    """One row per team whose GM tenure is open at `season` (the shape of engines/gm_personas.read_open)."""
    cur.execute("""SELECT g.id, g.gm_name, g.start_season, t.abbreviation, g.voice_card, g.voice_card_source
                   FROM gm_profiles g JOIN teams t ON t.id = g.team_id
                   WHERE g.start_season <= %s AND (g.end_season IS NULL OR g.end_season >= %s)
                   ORDER BY t.abbreviation, g.start_season DESC, g.id DESC""", (season, season))
    rows, seen = [], set()
    for gm_id, name, _start, abbr, card, card_source in cur.fetchall():
        abbr = str(abbr or "").strip().upper()
        if not abbr or abbr in seen:            # a team's newest tenure wins if two overlap a season
            continue
        seen.add(abbr)
        team = teams.get(abbr) or {}
        persona = material.get("gm", {}).get(str(gm_id), {})
        rows.append(_row(f"gm:{gm_id}", "gm", abbr, name, "design", "gm_profiles",
                         _brief_input(team=abbr, team_city=team.get("city"), team_name=team.get("name"),
                                      sliders=persona.get("sliders"), traits=persona.get("traits"),
                                      voice_card=_json(card), voice_card_source=card_source,
                                      persona_id=str(gm_id))))
    return rows


def _owner_rows(cur, teams, material, notes):
    """One row per active `team_owners` row, or no owner rows and a note (never an invented owner)."""
    found = []
    if _has_table(cur, "team_owners"):
        cur.execute("""SELECT o.owner_name, o.profile_key, t.abbreviation
                       FROM team_owners o JOIN teams t ON t.id = o.team_id
                       WHERE o.end_season IS NULL ORDER BY t.abbreviation""")
        found = cur.fetchall()
    if not found:
        notes.append("no team_owners rows: owners are absent from the cast; "
                     "personality.owner_profiles.ensure_owners seeds them (builder-81). The cast invents no owners")
        return []
    rows = []
    for owner_name, profile_key, abbr in found:
        abbr = str(abbr or "").strip().upper()
        if not abbr:                            # a club row with no abbreviation has no key to file a voice under
            continue
        team = teams.get(abbr) or {}
        key = str(profile_key or f"owner:{abbr}")
        persona = material.get("owner", {}).get(key, {})
        rows.append(_row(f"owner:{abbr}", "owner", abbr, owner_name, "design", "team_owners",
                         _brief_input(team=abbr, team_city=team.get("city"), team_name=team.get("name"),
                                      sliders=persona.get("sliders"), traits=persona.get("traits"),
                                      persona_id=key, profile_key=key)))
    return rows


def _media_rows(cur, teams, teams_by_id, material, notes):
    """The national media personas (designed) plus every team's beat reporters (stock, Q1)."""
    memories = _agent_memories(cur, notes)
    first_by_archetype = {}
    for memory in memories:                     # first agent_memories row per archetype, as the press cast reads it
        first_by_archetype.setdefault(str(memory["archetype"] or "").upper(), memory)

    rows = []
    for persona_id in sorted(material.get("writer", {})):
        if persona_id.strip().upper() == BEAT_ARCHETYPE:
            continue        # the beat's template, not a person: the beat seats come from agent_memories below
        persona = material["writer"][persona_id]
        known = first_by_archetype.get(persona_id.upper()) or {}
        rows.append(_row(f"media:{persona_id}", "media", None,
                         known.get("display_name") or _humanise(persona_id), "design", "persona_sliders",
                         _brief_input(sliders=persona.get("sliders"), traits=persona.get("traits"),
                                      archetype=persona_id, handle=known.get("handle"),
                                      persona_id=persona_id)))

    beats = [m for m in memories
             if str(m["archetype"] or "").upper() == BEAT_ARCHETYPE and m["assigned_team_id"] is not None]
    beats.sort(key=lambda m: (m["assigned_team_id"], m["id"]))
    if not beats:
        notes.append(f"no {BEAT_ARCHETYPE} rows with an assigned team in agent_memories: "
                     f"{len(teams)} synthetic beat seats, one per team, so the cast keeps its shape")
        for abbr in sorted(teams):
            team = teams[abbr]
            rows.append(_row(f"media:beat:{abbr}", "media", abbr,
                             f"{team.get('city') or abbr} beat reporter", "stock", "synthetic",
                             _brief_input(team=abbr, team_city=team.get("city"), team_name=team.get("name"),
                                          archetype=BEAT_ARCHETYPE, persona_id=f"beat:{abbr}")))
        return rows

    for memory in beats:
        team = teams_by_id.get(memory["assigned_team_id"]) or {}
        abbr = team.get("abbr")
        identity = str(memory["person_key"] or memory["agent_id"])
        rows.append(_row(f"media:{identity}", "media", abbr,
                         memory["display_name"] or memory["agent_id"], "stock", "agent_memories",
                         _brief_input(team=abbr, team_city=team.get("city"), team_name=team.get("name"),
                                      archetype=BEAT_ARCHETYPE, handle=memory["handle"], persona_id=identity)))
    return rows


def _coach_rows(cur, season, teams, material, notes):
    """One row per team whose head-coach tenure is open at `season`; coaches answer at the presser, so they speak."""
    if not (_has_table(cur, "coaches") and _has_table(cur, "coach_tenures")):
        notes.append("no coaches/coach_tenures table: head coaches are absent from the cast")
        return []
    cur.execute("""SELECT c.id, c.coach_name, c.slant, c.offensive_scheme, c.defensive_scheme, t.abbreviation
                   FROM coach_tenures ct JOIN coaches c ON c.id = ct.coach_id
                   JOIN teams t ON t.id = ct.team_id
                   WHERE ct.start_season <= %s AND (ct.end_season IS NULL OR ct.end_season >= %s)
                   ORDER BY t.abbreviation, ct.start_season DESC, c.id DESC""", (season, season))
    rows, seen = [], set()
    for coach_id, name, slant, offense, defense, abbr in cur.fetchall():
        abbr = str(abbr or "").strip().upper()
        if not abbr or abbr in seen:
            continue
        seen.add(abbr)
        team = teams.get(abbr) or {}
        persona = material.get("coach", {}).get(str(coach_id), {})
        rows.append(_row(f"coach:{coach_id}", "coach", abbr, name, "design", "coach_tenures",
                         _brief_input(team=abbr, team_city=team.get("city"), team_name=team.get("name"),
                                      sliders=persona.get("sliders"), traits=persona.get("traits"),
                                      slant=slant, schemes={"offensive": offense, "defensive": defense},
                                      persona_id=str(coach_id))))
    return rows


# -------------------------------------------------------------------------------------- reads ---
def _teams(cur):
    """{abbr: {id, abbr, city, name}} for every club with an abbreviation."""
    cur.execute("SELECT id, abbreviation, city, name FROM teams WHERE abbreviation IS NOT NULL "
                "ORDER BY abbreviation")
    teams = {}
    for team_id, abbr, city, name in cur.fetchall():
        abbr = str(abbr).strip().upper()
        teams[abbr] = {"id": team_id, "abbr": abbr, "city": city, "name": name}
    return teams


def _persona_material(cur, notes):
    """{persona_type: {persona_id: {"sliders": {...}|None, "traits": [...]}}} — the brief unit's raw material.

    A missing persona table is a note, not an error: sliders and traits are brief material, not the cast.
    """
    if not (_has_table(cur, "persona_sliders") and _has_table(cur, "persona_traits")):
        notes.append("no persona_sliders/persona_traits table: no sliders or traits for the briefs "
                     "(newsroom.personas.seed_writers_to_db seeds the writer personas)")
        return {}
    out = {}
    cur.execute("SELECT persona_type, persona_id, " + ", ".join(SLIDER_FIELDS) + " "
                "FROM persona_sliders ORDER BY persona_type, persona_id")
    for row in cur.fetchall():
        persona_type, persona_id = str(row[0]), str(row[1])
        out.setdefault(persona_type, {})[persona_id] = {
            "sliders": dict(zip(SLIDER_FIELDS, (int(v) for v in row[2:]))), "traits": []}
    cur.execute("SELECT persona_type, persona_id, trait_id FROM persona_traits WHERE active = TRUE "
                "ORDER BY persona_type, persona_id, trait_id")
    for persona_type, persona_id, trait_id in cur.fetchall():
        entry = out.setdefault(str(persona_type), {}).setdefault(str(persona_id), {"sliders": None, "traits": []})
        entry["traits"].append(str(trait_id))
    return out


def _agent_memories(cur, notes):
    """Every agent_memories row the cast needs (the beat seats and the national display names), as dicts."""
    if not _has_table(cur, "agent_memories"):
        notes.append("no agent_memories table: no beat seats and no national display names")
        return []
    cur.execute("SELECT id, agent_id, archetype, person_key, handle, display_name, assigned_team_id "
                "FROM agent_memories ORDER BY id")
    columns = ("id", "agent_id", "archetype", "person_key", "handle", "display_name", "assigned_team_id")
    return [dict(zip(columns, row)) for row in cur.fetchall()]


def _has_table(cur, name) -> bool:
    """True when the relation exists. `to_regclass` returns NULL for a missing relation instead of raising, so an
    optional table can be checked without aborting the caller's transaction (the idiom at newsroom/personas.py:280).
    """
    cur.execute("SELECT to_regclass(%s) IS NOT NULL", (name,))
    row = cur.fetchone()
    return bool(row and row[0])


# -------------------------------------------------------------------------------------- shape ---
def _row(person_key, role, team, display_name, voice_source, persona_source, brief_input):
    return {"person_key": person_key, "role": role, "team": team,
            "display_name": display_name if display_name else person_key,
            "voice_source": voice_source, "persona_source": persona_source, "brief_input": brief_input}


def _brief_input(*, team=None, team_city=None, team_name=None, sliders=None, traits=None, voice_card=None,
                 voice_card_source=None, archetype=None, handle=None, persona_id=None, profile_key=None,
                 slant=None, schemes=None):
    """The raw persona material, with the same keys on every row so the brief unit (U2) can rely on the shape."""
    return {"team": team, "team_city": team_city, "team_name": team_name,
            "sliders": sliders, "traits": list(traits or ()),
            "voice_card": voice_card, "voice_card_source": voice_card_source,
            "archetype": archetype, "handle": handle, "persona_id": persona_id, "profile_key": profile_key,
            "slant": slant, "schemes": schemes}


def _json(value):
    """A JSONB column as a dict: psycopg hands back a dict, a text column hands back a string."""
    if isinstance(value, str):
        try:
            return json.loads(value)
        except ValueError:
            return None
    return value if isinstance(value, dict) else None


def _humanise(persona_id):
    """A display name from an archetype key: 'THE_ATHLETIC' -> 'The Athletic', 'ESPN' -> 'ESPN'."""
    return persona_id.replace("_", " ").title() if "_" in persona_id else persona_id
