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
the raw persona material the brief unit needs, with the **same keys on every row** (`None` or `[]` where a role
has none); `BRIEF_INPUT_KEYS` is that shape, and `BRIEF_CONSUMED_KEYS` is the subset `tools/voice_cast/brief.py`
documents it reads (its "Keys consumed on ``persona``" paragraph). The voice material comes from the reviewed
profiles and files already on disk:

    gm      the tenure's own `gm_profiles.voice_card` (register and samples); `template_role` is "GM"
    owner   the reviewed profile's `voice` (personality/owner_profiles.py), keyed `owner:<TEAM>`
    coach   the reviewed *head coach* profile's `voice` (personality/coach_profiles.py), keyed `coach:<TEAM>:HC`
    media   the archetype's `voice` (newsroom/config/agent_personas.json)

A profile file that is missing, unreadable or still a draft supplies no voice: the row carries `voice: None` and
`Cast.notes` says which person is short of one — a brief is never written from an unapproved file, and the cast
never fails over one. A profile is matched to the **person** it names, not to the club: a replaced head coach or
owner gets `voice: None` and a note rather than his predecessor's reviewed voice (audit-c1 F6). `gender` and `age`
are only ever copied from a field that states them (a profile doc); no column in `team_owners` or `coaches` carries
them today (db/init_db.sql:666, :3826) and **nothing is inferred from a name**, so both are `None` for the 2026 cast.

The cast is derived from tables that a tuning database may not have. Every optional table is therefore checked with
`to_regclass` first (the project idiom, newsroom/personas.py:280): a database without `persona_sliders`,
`team_owners` or `agent_memories` still yields a cast, plus a note in `Cast.notes` saying what is missing. Nothing
is ever invented except the beat *seats*, which are placeholders whose shape keeps a report stable, and they are
named as such.

    from tools.voice_cast.cast import cast, summarise
    rows = cast(cur, 2027)
    report = summarise(rows, registry)
"""
import importlib
import inspect
import json

CAST_ROLES = ("gm", "owner", "media", "coach")
CAP = 200                       # Gemini's stored-voice project cap (VOICE_AGENTS_FEASIBILITY.md §10)
STOCK_ROLES = ("media:beat",)   # Q1: the beat is assigned from the catalogue, never designed

BEAT_ARCHETYPE = "LOCAL_BEAT_REPORTER"
SLIDER_FIELDS = ("temperament", "sociability", "confidence", "openness", "warmth", "drive")

# Every key `brief_input` carries, on every row. The brief unit trusts this shape (tools/voice_cast/brief.py), so it
# lives here as one tuple a test can hold both against.
BRIEF_INPUT_KEYS = (
    "role", "team", "team_city", "team_name", "display_name", "name", "gender", "age", "age_band",
    "sliders", "traits", "gm_traits", "samples", "voice", "voice_card", "voice_card_source", "template_role",
    "archetype", "handle", "persona_id", "profile_key", "slant", "schemes",
)
# The subset brief.py's module docstring states it reads ("Keys consumed on ``persona``"). When brief.py documents a
# new key, add it here and populate it in `_brief_input`, or its contract test fails: that is the point.
BRIEF_CONSUMED_KEYS = (
    "role", "team", "display_name", "name", "gender", "age", "age_band", "sliders", "traits", "gm_traits",
    "samples", "voice", "voice_card", "template_role",
)

# The reviewed profile modules, and the review states that count as reviewed (coach_profiles.REVIEWED). A draft
# profile never briefs a voice. Coach files are per team *and* role (`coach:<TEAM>:HC`); `coach_tenures` holds head
# coaches — coordinators live in `coordinator_tenures` (db/init_db.sql:673-690).
PROFILE_MODULES = {"owner": "personality.owner_profiles", "coach": "personality.coach_profiles"}
PROFILE_REVIEWED = ("approved", "edited")
HEAD_COACH_ROLE = "HC"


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
    profiles = _profile_docs(notes) if wanted & {"owner", "coach"} else {"owner": {}, "coach": {}}
    archetypes = _archetype_voices(notes) if "media" in wanted else {}

    collected = []
    for role in CAST_ROLES:                     # canonical order, so a re-run prints the same cast
        if role not in wanted:
            continue
        if role == "gm":
            collected.extend(_gm_rows(cur, season, teams, material))
        elif role == "owner":
            collected.extend(_owner_rows(cur, teams, material, profiles, notes))
        elif role == "media":
            collected.extend(_media_rows(cur, teams, by_id, material, archetypes, notes))
        elif role == "coach":
            collected.extend(_coach_rows(cur, season, teams, material, profiles, notes))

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
    """One row per team whose GM tenure is **open** at `season` (the shape of engines/gm_personas.read_open).

    The filter is the engine's, not `start_season <= season` (JR's ruling relayed in M-2219, closing audit-c1 F1):
    a tenure is the team's GM while it has no end season, or one that has not passed, which is why the 32 real
    tenures stamped `start_season = 2030` are the 2026 league's GMs instead of nobody. The ordering prefers a tenure
    that has already begun at `season` over one that starts later, then the newest — so the mid-season replacement
    still wins the seat the season he takes over (see `test_a_closed_tenure_and_the_next_one_do_not_both_get_a_seat`).

    A GM's register is the authored card itself, so `voice` stays None — brief.py reads `voice_card` for a GM — and
    the card's own `samples` are passed along when it has them. The tenure's 0-1 traits come from `gm_profiles`'
    own columns (`gm_traits`), which is the same material `engines.gm_personas._card_for` builds a fallback card from;
    `traits` stays the persona-trait *codes* list, so brief.py has both and drops neither (audit-c1 F9)."""
    cur.execute("""SELECT g.id, g.gm_name, g.start_season, t.abbreviation, g.voice_card, g.voice_card_source,
                          g.aggressiveness, g.risk_appetite, g.pick_affinity, g.youth_bias
                   FROM gm_profiles g JOIN teams t ON t.id = g.team_id
                   WHERE g.end_season IS NULL OR g.end_season >= %s
                   ORDER BY t.abbreviation, (g.start_season <= %s) DESC, g.start_season DESC, g.id DESC""",
                (season, season))
    rows, seen = [], set()
    for (gm_id, name, _start, abbr, card, card_source,
         aggressiveness, risk_appetite, pick_affinity, youth_bias) in cur.fetchall():
        abbr = str(abbr or "").strip().upper()
        if not abbr or abbr in seen:            # a team's newest tenure wins if two overlap a season
            continue
        seen.add(abbr)
        team = teams.get(abbr) or {}
        persona = material.get("gm", {}).get(str(gm_id), {})
        card = _json(card)
        samples = card.get("samples") if isinstance(card, dict) else None
        gm_traits = {name: float(value) for name, value in (
            ("aggressiveness", aggressiveness), ("risk_appetite", risk_appetite),
            ("pick_affinity", pick_affinity), ("youth_bias", youth_bias)) if value is not None}
        rows.append(_row(f"gm:{gm_id}", "gm", abbr, name, "design", "gm_profiles",
                         _brief_input(role="gm", team=abbr, team_city=team.get("city"),
                                      team_name=team.get("name"), display_name=name, name=name,
                                      sliders=persona.get("sliders"), traits=persona.get("traits"),
                                      gm_traits=gm_traits or None,
                                      samples=list(samples) if isinstance(samples, (list, tuple)) else None,
                                      voice_card=card, voice_card_source=card_source, template_role="GM",
                                      persona_id=str(gm_id))))
    return rows


def _owner_rows(cur, teams, material, profiles, notes):
    """One row per active `team_owners` row, or no owner rows and a note (never an invented owner).

    The owner's register is his reviewed profile's `voice` block, matched by the row's `profile_key`
    (`owner:<TEAM>`) or, failing that, by the club."""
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
        voice = _profile_voice(_owner_profile(profiles, key, abbr), "owner", abbr, f"owner:{abbr}", notes,
                               person_name=owner_name)
        rows.append(_row(f"owner:{abbr}", "owner", abbr, owner_name, "design", "team_owners",
                         _brief_input(role="owner", team=abbr, team_city=team.get("city"),
                                      team_name=team.get("name"), display_name=owner_name, name=owner_name,
                                      sliders=persona.get("sliders"), traits=persona.get("traits"),
                                      **voice, persona_id=key, profile_key=key)))
    return rows


def _media_rows(cur, teams, teams_by_id, material, archetypes, notes):
    """The national media personas (designed) plus every team's beat reporters (stock, Q1).

    A media voice is the archetype's `voice` in newsroom/config/agent_personas.json — the same register for every
    person filed under that archetype, the beat included. A national is an archetype **the press pool places in a
    tier** (JR, 2026-11-19, F2): the pool file's `excluded` list — fans, memes, the stats desk, the panel and the
    tweet-only duplicates — gets no seat and therefore no voice, which is what keeps Schefter and Bayless from each
    holding two."""
    memories = _agent_memories(cur, notes)
    first_by_archetype = {}
    for memory in memories:                     # first agent_memories row per archetype, as the press cast reads it
        first_by_archetype.setdefault(str(memory["archetype"] or "").upper(), memory)

    nationals = _national_pool()
    rows, skipped = [], []
    for persona_id in sorted(material.get("writer", {})):
        if persona_id.strip().upper() == BEAT_ARCHETYPE:
            continue        # the beat's template, not a person: the beat seats come from agent_memories below
        if persona_id.strip().upper() not in nationals:
            skipped.append(persona_id)
            continue
        persona = material["writer"][persona_id]
        known = first_by_archetype.get(persona_id.upper()) or {}
        display_name = known.get("display_name") or _humanise(persona_id)
        rows.append(_row(f"media:{persona_id}", "media", None, display_name, "design", "persona_sliders",
                         _brief_input(role="media", display_name=display_name, name=display_name,
                                      sliders=persona.get("sliders"), traits=persona.get("traits"),
                                      voice=_archetype_voice(archetypes, persona_id, notes),
                                      archetype=persona_id, handle=known.get("handle"),
                                      persona_id=persona_id)))
    if skipped:
        notes.append(f"{len(skipped)} writer archetype(s) are not in press_pool.json's tiers "
                     f"({', '.join(skipped)}): the pool's excluded list gets no media seat (JR, 2026-11-19)")

    beats = [m for m in memories
             if str(m["archetype"] or "").upper() == BEAT_ARCHETYPE and m["assigned_team_id"] is not None]
    beats.sort(key=lambda m: (m["assigned_team_id"], m["id"]))
    if not beats:
        notes.append(f"no {BEAT_ARCHETYPE} rows with an assigned team in agent_memories: "
                     f"{len(teams)} synthetic beat seats, one per team, so the cast keeps its shape")
        for abbr in sorted(teams):
            team = teams[abbr]
            display_name = f"{team.get('city') or abbr} beat reporter"
            rows.append(_row(f"media:beat:{abbr}", "media", abbr, display_name, "stock", "synthetic",
                             _brief_input(role="media", team=abbr, team_city=team.get("city"),
                                          team_name=team.get("name"), display_name=display_name,
                                          name=display_name,
                                          voice=_archetype_voice(archetypes, BEAT_ARCHETYPE, notes),
                                          archetype=BEAT_ARCHETYPE, persona_id=f"beat:{abbr}")))
        return rows

    for memory in beats:
        team = teams_by_id.get(memory["assigned_team_id"]) or {}
        abbr = team.get("abbr")
        identity = str(memory["person_key"] or memory["agent_id"])
        display_name = memory["display_name"] or memory["agent_id"]
        rows.append(_row(f"media:{identity}", "media", abbr, display_name, "stock", "agent_memories",
                         _brief_input(role="media", team=abbr, team_city=team.get("city"),
                                      team_name=team.get("name"), display_name=display_name,
                                      name=display_name,
                                      voice=_archetype_voice(archetypes, BEAT_ARCHETYPE, notes),
                                      archetype=BEAT_ARCHETYPE, handle=memory["handle"], persona_id=identity)))
    return rows


def _coach_rows(cur, season, teams, material, profiles, notes):
    """One row per team whose head-coach tenure is open at `season`; coaches answer at the presser, so they speak.

    Open tenure is the same rule as a GM's (M-2219): no end season, or one that has not passed — never
    `start_season <= season`, which dropped every tenure the data had stamped ahead of the league. The register is
    the reviewed head-coach profile for the club (`coach:<TEAM>:HC`), matched to the man the tenure names."""
    if not (_has_table(cur, "coaches") and _has_table(cur, "coach_tenures")):
        notes.append("no coaches/coach_tenures table: head coaches are absent from the cast")
        return []
    cur.execute("""SELECT c.id, c.coach_name, c.slant, c.offensive_scheme, c.defensive_scheme, t.abbreviation
                   FROM coach_tenures ct JOIN coaches c ON c.id = ct.coach_id
                   JOIN teams t ON t.id = ct.team_id
                   WHERE ct.end_season IS NULL OR ct.end_season >= %s
                   ORDER BY t.abbreviation, (ct.start_season <= %s) DESC, ct.start_season DESC, c.id DESC""",
                (season, season))
    rows, seen = [], set()
    for coach_id, name, slant, offense, defense, abbr in cur.fetchall():
        abbr = str(abbr or "").strip().upper()
        if not abbr or abbr in seen:
            continue
        seen.add(abbr)
        team = teams.get(abbr) or {}
        persona = material.get("coach", {}).get(str(coach_id), {})
        voice = _profile_voice(_coach_profile(profiles, abbr), "coach", abbr, f"coach:{coach_id}", notes,
                               person_name=name)
        rows.append(_row(f"coach:{coach_id}", "coach", abbr, name, "design", "coach_tenures",
                         _brief_input(role="coach", team=abbr, team_city=team.get("city"),
                                      team_name=team.get("name"), display_name=name, name=name,
                                      sliders=persona.get("sliders"), traits=persona.get("traits"),
                                      **voice, slant=slant,
                                      schemes={"offensive": offense, "defensive": defense},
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


# ------------------------------------------------------------------------------------ voice reads ---
def _profile_docs(notes):
    """{role: {profile key: {"team", "voice", "gender", "age", "age_band"}}} from the reviewed profiles on disk.

    Read through each module's own `load_profiles()`, so `_`-prefixed files stay skipped, and keep only a profile
    whose `review.status` is approved or edited (coach_profiles.REVIEWED): a draft is not reviewed, and a voice is
    never briefed from a file JR has not signed off. A missing module or directory is a note, never an exception —
    a machine without the profile files still gets a cast, with `voice: None` on the rows that wanted one.
    """
    out = {"owner": {}, "coach": {}}
    for role, module_name in PROFILE_MODULES.items():
        try:
            docs = importlib.import_module(module_name).load_profiles()
        except Exception as exc:                # noqa: BLE001 - optional material, the cast must still build
            notes.append(f"{module_name} unreadable ({exc}): no {role} voice blocks in the briefs")
            continue
        for doc in docs or ():
            if not isinstance(doc, dict) or (doc.get("review") or {}).get("status") not in PROFILE_REVIEWED:
                continue                        # a draft profile supplies no voice
            team = str(doc.get("team") or "").strip().upper()
            key = str(doc.get("key") or f"{role}:{team}").strip()
            if not team or not key:
                continue
            out[role][key] = {"team": team, "name": _text(doc.get("name")), "voice": doc.get("voice"),
                              "gender": _text(doc.get("gender")),
                              "age": doc.get("age"), "age_band": _text(doc.get("age_band"))}
    return out


def _owner_profile(profiles, profile_key, abbr):
    """The owner's reviewed profile: by the `team_owners.profile_key` (`owner:<TEAM>`), else by the club."""
    owners = profiles.get("owner", {})
    return owners.get(str(profile_key or "").strip()) or owners.get(f"owner:{abbr}")


def _coach_profile(profiles, abbr):
    """The head coach's reviewed profile for `abbr` (`coach:<TEAM>:HC`), or the club's only profile if it is alone.

    `coach_tenures` holds head coaches — coordinators live in `coordinator_tenures` — so the club's `HC` file is the
    one that belongs to this row. A club with several profiles and no `HC` file is ambiguous and gets none."""
    coaches = profiles.get("coach", {})
    hit = coaches.get(f"coach:{abbr}:{HEAD_COACH_ROLE}")
    if hit is not None:
        return hit
    same_club = [doc for doc in coaches.values() if doc["team"] == abbr]
    return same_club[0] if len(same_club) == 1 else None


def _profile_voice(profile, role, team, person_key, notes, *, person_name=None):
    """{voice, gender, age, age_band} from a reviewed profile, or all None plus a note when there is no profile.

    `gender` and `age` are copied only when the profile states them; nothing is ever read from a name. The profile is
    matched to the *person*, not to the club (audit-c1 F6): a profile names the man it was written for, and when the
    tenure names someone else — a head coach or an owner who has been replaced — the row gets `voice: None` and a note
    rather than the predecessor's voice. A profile that carries no `name` cannot be checked, so it is used as it was
    before."""
    if profile is None:
        notes.append(f"no reviewed {role} profile for {team or person_key}: {person_key} has voice None "
                     f"({PROFILE_MODULES[role]})")
        return {"voice": None, "gender": None, "age": None, "age_band": None}
    profile_name = _text(profile.get("name"))
    if profile_name and person_name and not _same_person(profile_name, person_name):
        notes.append(f"{person_key} is {person_name}, but the reviewed {role} profile names {profile_name}: "
                     f"voice None rather than the predecessor's voice")
        return {"voice": None, "gender": None, "age": None, "age_band": None}
    age = profile.get("age")
    if isinstance(age, bool) or not isinstance(age, (int, float)):
        age = None
    return {"voice": profile.get("voice") or None, "gender": profile.get("gender"),
            "age": age, "age_band": profile.get("age_band")}


def _same_person(left, right):
    """Do two names name the same person? Case, spacing and punctuation are ignored; nothing else is guessed."""
    return _name_tokens(left) == _name_tokens(right)


def _name_tokens(value):
    """A name as its lower-cased word tokens: "Kevin  O'Connell" -> ("kevin", "oconnell")."""
    text = str(value or "").casefold()
    return tuple(token for token in "".join(ch if (ch.isalnum() or ch.isspace()) else "" for ch in text).split())


def _archetype_voices(notes):
    """{ARCHETYPE: voice} from newsroom/config/agent_personas.json — the media personas' registers, read once."""
    try:
        from newsroom.personas import load_personas_json
        archetypes = load_personas_json()
    except Exception as exc:                    # noqa: BLE001 - optional material, the cast must still build
        notes.append(f"newsroom/config/agent_personas.json unreadable ({exc}): no media voice blocks")
        return {}
    return {str(name).upper(): entry.get("voice") for name, entry in (archetypes or {}).items()
            if isinstance(entry, dict)}


def _archetype_voice(archetypes, archetype, notes):
    """One archetype's `voice`, or None plus a note when the config names no such archetype."""
    voice = archetypes.get(str(archetype or "").upper())
    if voice is None and str(archetype or "").strip():
        notes.append(f"no voice for archetype {archetype} in newsroom/config/agent_personas.json: "
                     f"the brief falls back to its own wording")
    return voice


def _national_pool():
    """The archetypes `newsroom/config/press_pool.json` places in a tier — the 27 nationals (F2, JR 2026-11-19).

    The pool is the authority on who gets a national seat: its `tiers` are the seats, and its `excluded` list
    (fans, memes, the stats desk, the panel, and the tweet-only duplicates of people already placed) is the set
    that must not be cast. Read through `newsroom.press_cast`'s own loader, so the file has one reader. A pool
    that cannot be read, or that places nobody in a tier, **raises** (audit-c1 N3): the old empty-set fallback
    cast every excluded archetype again — 39 designed media instead of JR's 27 — so the ruling failed open
    toward spend. The cast is refused, never quietly bigger.
    """
    from newsroom import press_cast

    try:
        pool = press_cast.load_pool()
    except Exception as exc:                    # noqa: BLE001 - any unreadable config is a refusal, not a cast
        raise ValueError(
            f"newsroom/config/press_pool.json cannot be read ({exc}): refusing to cast the national media. "
            f"Falling back would design the excluded archetypes too (39 seats instead of JR's 27)"
        ) from None
    tiers = pool.get("tiers") or {}
    names = {str(name).strip().upper() for names in tiers.values() for name in (names or ())}
    if not names:
        raise ValueError(
            "press_pool.json places no archetype in a tier: refusing to cast the national media. "
            "An empty pool would design every writer persona, the excluded archetypes included"
        )
    return names


def _text(value):
    """A stripped string, or None."""
    return value.strip() if isinstance(value, str) and value.strip() else None


# -------------------------------------------------------------------------------------- shape ---
def _row(person_key, role, team, display_name, voice_source, persona_source, brief_input):
    return {"person_key": person_key, "role": role, "team": team,
            "display_name": display_name if display_name else person_key,
            "voice_source": voice_source, "persona_source": persona_source, "brief_input": brief_input}


def _brief_input(*, role=None, team=None, team_city=None, team_name=None, display_name=None, name=None,
                 gender=None, age=None, age_band=None, sliders=None, traits=None, gm_traits=None, samples=None,
                 voice=None, voice_card=None, voice_card_source=None, template_role=None, archetype=None,
                 handle=None, persona_id=None, profile_key=None, slant=None, schemes=None):
    """The raw persona material, with the same keys on every row (`BRIEF_INPUT_KEYS`) so brief.py can rely on the shape.

    The identity fields (`role`, `display_name`, `name`) are the row's own; `voice` is the reviewed profile's or the
    archetype's register (None for a GM, whose `voice_card` is the register); `gender`, `age` and `age_band` are only
    ever what a source states; `samples` is the GM card's own lines; `gm_traits` is the tenure's 0-1 trait dict from
    `gm_profiles` (brief.py reads it in preference to `traits`, which carries the persona trait *codes*);
    `template_role` is "GM" for a GM row, the fallback brief.py uses when a card does not validate."""
    brief_input = {"role": role, "team": team, "team_city": team_city, "team_name": team_name,
                   "display_name": display_name, "name": name, "gender": gender, "age": age, "age_band": age_band,
                   "sliders": sliders, "traits": list(traits or ()), "gm_traits": gm_traits, "samples": samples,
                   "voice": voice, "voice_card": voice_card, "voice_card_source": voice_card_source,
                   "template_role": template_role, "archetype": archetype, "handle": handle,
                   "persona_id": persona_id, "profile_key": profile_key, "slant": slant, "schemes": schemes}
    missing = [key for key in BRIEF_INPUT_KEYS if key not in brief_input]
    if missing:                                 # a shape guard: every brief trusts these keys to exist
        raise RuntimeError(f"brief_input is missing {missing}; BRIEF_INPUT_KEYS says it must have all of them")
    return brief_input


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
