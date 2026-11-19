"""The voice cast and the cap (docs/in_progress/VOICE_CAST_SCAFFOLDING_PLAN.md §2.1, §4, U1).

Offline: an in-memory SQLite database shaped like the league tables the cast reads (`teams`, `gm_profiles`,
`team_owners`, the persona tables, `agent_memories`, `coaches`/`coach_tenures`), driven through the psycopg-like
FakeCursor from the inbox tests so `%s`, `now()` and `to_regclass` work as they do on PostgreSQL. No database
connection is opened and nothing on the network is touched.
"""
import sqlite3

import pytest

from tests.test_inbox_store import FakeCursor
from tools.voice_cast.cast import CAP, CAST_ROLES, STOCK_ROLES, Cast, cast, summarise

DDL = """
CREATE TABLE teams (id INTEGER PRIMARY KEY, abbreviation TEXT, city TEXT, name TEXT);
CREATE TABLE gm_profiles (id INTEGER PRIMARY KEY, team_id INT, gm_name TEXT, start_season INT, end_season INT,
                          voice_card TEXT, voice_card_source TEXT);
CREATE TABLE team_owners (id INTEGER PRIMARY KEY AUTOINCREMENT, team_id INT, owner_name TEXT, profile_key TEXT,
                          start_season INT, end_season INT);
CREATE TABLE persona_sliders (persona_type TEXT, persona_id TEXT, temperament INT, sociability INT, confidence INT,
                              openness INT, warmth INT, drive INT, PRIMARY KEY (persona_type, persona_id));
CREATE TABLE persona_traits (id INTEGER PRIMARY KEY AUTOINCREMENT, persona_type TEXT, persona_id TEXT,
                             trait_id TEXT, active BOOLEAN DEFAULT 1);
CREATE TABLE agent_memories (id INTEGER PRIMARY KEY AUTOINCREMENT, agent_id TEXT UNIQUE, archetype TEXT,
                             assigned_team_id INT, handle TEXT, display_name TEXT, person_key TEXT);
CREATE TABLE coaches (id INTEGER PRIMARY KEY, coach_name TEXT, slant TEXT, offensive_scheme TEXT,
                      defensive_scheme TEXT);
CREATE TABLE coach_tenures (id INTEGER PRIMARY KEY AUTOINCREMENT, coach_id INT, team_id INT, start_season INT,
                            end_season INT);
"""

CLUBS = [(1, "CAR", "Carolina", "Panthers"), (2, "ATL", "Atlanta", "Falcons")]
SLIDERS = (5, 5, 5, 5, 5, 5)          # a legal persona budget (24..36)


class Cursor(FakeCursor):
    def __init__(self, conn):
        super().__init__(conn)
        self.conn = conn


def build_db(*, clubs=2, personas=True, beats=True, owners=True, coaches=True):
    """A league with Carolina (1) and Atlanta (2) unless `clubs` asks for the full 32."""
    conn = sqlite3.connect(":memory:", isolation_level=None)
    conn.executescript(DDL)
    teams = CLUBS + [(n, f"T{n:02d}", f"City {n}", f"Team {n}") for n in range(3, clubs + 1)]
    conn.executemany("INSERT INTO teams VALUES (?, ?, ?, ?)", teams)
    conn.executemany("INSERT INTO gm_profiles VALUES (?, ?, ?, ?, ?, ?, ?)",
                     [(10, 1, "Dan Morgan", 2024, None, '{"register": "plain, quick, no flourishes"}', "AUTHORED"),
                      (20, 2, "Terry Fontenot", 2021, None, None, None)])
    if personas:
        conn.executemany("INSERT INTO persona_sliders VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                         [("writer", "ESPN", *SLIDERS), ("writer", "THE_ATHLETIC", *SLIDERS),
                          ("writer", "LOCAL_BEAT_REPORTER", *SLIDERS),   # the beat's template, not a person
                          ("gm", "10", *SLIDERS), ("gm", "20", *SLIDERS),
                          ("owner", "owner:CAR", *SLIDERS), ("owner", "owner:ATL", *SLIDERS),
                          ("coach", "41", *SLIDERS)])
        conn.executemany("INSERT INTO persona_traits (persona_type, persona_id, trait_id, active) VALUES (?, ?, ?, ?)",
                         [("writer", "ESPN", "HOT_TAKER", 1), ("writer", "ESPN", "RETIRED_TRAIT", 0),
                          ("gm", "10", "QUOTABLE", 1)])
    if owners:
        conn.executemany("INSERT INTO team_owners (team_id, owner_name, profile_key, start_season, end_season) "
                         "VALUES (?, ?, ?, ?, ?)",
                         [(1, "David Tepper", "owner:CAR", 2018, None), (2, "Arthur Blank", "owner:ATL", 2002, None)])
    if beats:
        conn.executemany("INSERT INTO agent_memories (agent_id, archetype, assigned_team_id, handle, display_name, "
                         "person_key) VALUES (?, ?, ?, ?, ?, ?)",
                         [("car_beat", "LOCAL_BEAT_REPORTER", 1, "@carbeat", "Joe Person", "car_beat"),
                          ("atl_beat", "LOCAL_BEAT_REPORTER", 2, "@atlbeat", "D. Orlando Ledbetter", "atl_beat"),
                          ("pool_beat", "LOCAL_BEAT_REPORTER", None, "@poolbeat", "Unassigned", "pool_beat"),
                          ("espn_desk", "ESPN", None, "@espndesk", "ESPN Desk", "espn_desk")])
    if coaches:
        conn.executemany("INSERT INTO coaches VALUES (?, ?, ?, ?, ?)",
                         [(41, "Dave Canales", "OFFENSIVE", "Wide Zone", "Cover 3"),
                          (42, "Raheem Morris", "DEFENSIVE", "Gap", "Cover 1")])
        conn.executemany("INSERT INTO coach_tenures (coach_id, team_id, start_season, end_season) "
                         "VALUES (?, ?, ?, ?)", [(41, 1, 2024, None), (42, 2, 2024, None)])
    return Cursor(conn)


def keys(rows, role=None):
    return [r["person_key"] for r in rows if role is None or r["role"] == role]


class FakeRegistry:
    """The parts of U3's Registry that `summarise` reads: `active()` rows (stock ones take no slot)."""

    def __init__(self, rows):
        self._rows = list(rows)

    def active(self):
        return list(self._rows)


class CappedRegistry:
    """A registry that answers `headroom(cap)` itself, as tools/voice_cast/registry.py does."""

    def __init__(self, stored):
        self.stored = stored

    def headroom(self, cap=CAP):
        return cap - self.stored


# ---------- the cast is a query ----------

def test_cast_returns_one_row_per_open_gm_owner_and_media_persona():
    rows = cast(build_db(), 2027)
    assert isinstance(rows, Cast)
    assert len(rows) == 8
    assert keys(rows, "gm") == ["gm:20", "gm:10"]        # ATL, then CAR
    assert keys(rows, "owner") == ["owner:ATL", "owner:CAR"]
    media = keys(rows, "media")
    assert media[:2] == ["media:ESPN", "media:THE_ATHLETIC"]          # nationals, sorted by persona id
    assert media[2:] == ["media:car_beat", "media:atl_beat"]          # the beat, by team
    assert "media:LOCAL_BEAT_REPORTER" not in media                   # the template is not a person
    assert "media:pool_beat" not in media                             # an unassigned beat is not a seat
    assert {r["team"] for r in rows if r["voice_source"] == "stock"} == {"CAR", "ATL"}
    assert not rows.notes


def test_person_keys_are_ids_never_names():
    rows = cast(build_db(), 2027, roles=CAST_ROLES)
    for row in rows:
        prefix, _, identity = row["person_key"].partition(":")
        assert prefix in CAST_ROLES and identity
        assert " " not in row["person_key"]
        assert row["display_name"] not in row["person_key"]
    assert "gm:10" in keys(rows) and "owner:CAR" in keys(rows) and "media:ESPN" in keys(rows)
    assert "coach:41" in keys(rows) and "coach:42" in keys(rows)
    # the names are in the display name, never in the key
    assert "Dan Morgan" not in " ".join(keys(rows))


def test_a_replacement_gm_is_a_different_key():
    cur = build_db()
    assert keys(cast(cur, 2027), "gm") == ["gm:20", "gm:10"]
    cur.execute("UPDATE gm_profiles SET end_season = 2026 WHERE id = 10")
    cur.execute("INSERT INTO gm_profiles VALUES (11, 1, 'New Hire', 2027, NULL, NULL, NULL)")
    replaced = cast(cur, 2027)
    assert keys(replaced, "gm") == ["gm:20", "gm:11"]
    assert "gm:10" not in keys(replaced)
    assert keys(cast(cur, 2026), "gm") == ["gm:20", "gm:10"]          # the season still in his tenure


def test_a_closed_tenure_and_the_next_one_do_not_both_get_a_seat():
    cur = build_db()
    cur.execute("UPDATE gm_profiles SET end_season = 2027 WHERE id = 10")
    cur.execute("INSERT INTO gm_profiles VALUES (11, 1, 'Mid-season Hire', 2027, NULL, NULL, NULL)")
    rows = [r for r in cast(cur, 2027) if r["role"] == "gm"]
    assert [r["person_key"] for r in rows if r["team"] == "CAR"] == ["gm:11"]      # the newest tenure
    assert len(rows) == 2


def test_roles_are_optional_and_unknown_roles_are_refused():
    cur = build_db()
    assert {r["role"] for r in cast(cur, 2027, roles=("gm",))} == {"gm"}
    assert {r["role"] for r in cast(cur, 2027, roles=("owner",))} == {"owner"}
    assert {r["role"] for r in cast(cur, 2027, roles=("coach",))} == {"coach"}
    with pytest.raises(ValueError, match="unknown cast role"):
        cast(cur, 2027, roles=("gm", "coordinator"))
    with pytest.raises(ValueError, match="season"):
        cast(cur, None)


def test_the_cast_is_deterministic():
    cur = build_db()
    first, second = cast(cur, 2027, roles=CAST_ROLES), cast(cur, 2027, roles=CAST_ROLES)
    assert first == second


def test_every_row_carries_the_brief_input_shape():
    rows = cast(build_db(), 2027, roles=CAST_ROLES)
    shape = {"team", "team_city", "team_name", "sliders", "traits", "voice_card", "voice_card_source",
             "archetype", "handle", "persona_id", "profile_key", "slant", "schemes"}
    for row in rows:
        assert set(row["brief_input"]) == shape
        assert "person_key" in row and "persona_source" in row
    gm = next(r for r in rows if r["person_key"] == "gm:10")
    assert gm["brief_input"]["voice_card"] == {"register": "plain, quick, no flourishes"}
    assert gm["brief_input"]["voice_card_source"] == "AUTHORED"
    assert gm["brief_input"]["sliders"] == dict(zip(("temperament", "sociability", "confidence", "openness",
                                                     "warmth", "drive"), SLIDERS))
    assert gm["brief_input"]["traits"] == ["QUOTABLE"]
    owner = next(r for r in rows if r["person_key"] == "owner:CAR")
    assert owner["brief_input"]["profile_key"] == "owner:CAR"
    assert owner["brief_input"]["sliders"]["warmth"] == 5


# ---------- owners ----------

def test_an_empty_team_owners_yields_no_owner_rows_and_a_note():
    cur = build_db(owners=False)
    rows = cast(cur, 2027)
    assert keys(rows, "owner") == []
    assert any("ensure_owners" in note for note in rows.notes)
    only_owners = cast(cur, 2027, roles=("owner",))
    assert len(only_owners) == 0 and any("team_owners" in note for note in only_owners.notes)


def test_a_missing_team_owners_table_is_a_note_not_a_crash():
    cur = build_db(owners=False)
    cur.execute("DROP TABLE team_owners")
    rows = cast(cur, 2027, roles=("owner",))
    assert len(rows) == 0 and any("team_owners" in note for note in rows.notes)


# ---------- the Q1 split: the beat is stock, everyone else is designed ----------

def test_every_beat_is_stock_and_every_gm_owner_and_national_is_designed():
    rows = cast(build_db(), 2027, roles=CAST_ROLES)
    beat = [r for r in rows if r["person_key"] in ("media:car_beat", "media:atl_beat")]
    assert len(beat) == 2 and all(r["voice_source"] == "stock" for r in beat)
    assert all(r["persona_source"] == "agent_memories" for r in beat)
    designed = [r for r in rows if r not in beat]
    assert designed and all(r["voice_source"] == "design" for r in designed)
    assert all(r["role"] == "media" for r in beat)


def test_a_database_without_agent_memories_gets_one_synthetic_beat_seat_per_team():
    cur = build_db(clubs=32, beats=False)
    rows = cast(cur, 2027)
    beat = [r for r in rows if r["persona_source"] == "synthetic"]
    assert len(beat) == 32                                              # one per team, so the shape is stable
    assert all(r["voice_source"] == "stock" for r in beat)
    assert all(r["person_key"].startswith("media:beat:") for r in beat)
    assert {r["team"] for r in beat} == {f"T{n:02d}" for n in range(3, 33)} | {"CAR", "ATL"}
    assert any("synthetic beat seats" in note for note in rows.notes)
    assert "media:beat:CAR" in keys(rows) and "media:ESPN" in keys(rows)


def test_the_beat_takes_no_design_slot_whatever_the_team_count():
    cur = build_db(clubs=32, beats=False)
    summary = summarise(cast(cur, 2027), 0)
    assert summary["stock"] == 32 and summary["designed"] == 6          # 2 GMs + 2 owners + 2 writer personas
    assert summary["designed"] == summary["total"] - summary["stock"]


# ---------- the cap ----------

def test_headroom_counts_stored_voices_and_ignores_stock_rows():
    people = cast(build_db(), 2027)
    stored = [{"person_key": "gm:10", "stock": False}, {"person_key": "media:ESPN", "stock": False},
              {"person_key": "media:car_beat", "stock": True}]
    assert summarise(people, FakeRegistry(stored))["headroom"] == CAP - 2
    assert summarise(people, CappedRegistry(stored=7))["headroom"] == CAP - 7
    assert summarise(people, 7)["headroom"] == CAP - 7
    # the stock seats in the cast never consume a slot, however many there are
    many_beats = summarise(people, FakeRegistry([{"stock": True}] * 40))
    assert many_beats["headroom"] == CAP and many_beats["stock"] == 2


def test_a_designed_cast_over_the_cap_is_refused():
    people = [{"person_key": f"gm:{n}", "role": "gm", "voice_source": "design"} for n in range(CAP + 1)]
    with pytest.raises(ValueError, match="over the cap"):
        summarise(people, 0)
    at_cap = people[:CAP]
    assert summarise(at_cap, 0)["designed"] == CAP                      # exactly the cap is allowed


def test_by_role_total_designed_and_stock_are_right():
    rows = cast(build_db(), 2027, roles=CAST_ROLES)
    summary = summarise(rows, 0)
    assert summary == {"by_role": {"gm": 2, "owner": 2, "media": 4, "coach": 2},
                       "total": 10, "designed": 8, "stock": 2, "headroom": CAP, "over_cap": False}
    assert summarise([], 0) == {"by_role": {}, "total": 0, "designed": 0, "stock": 0, "headroom": CAP,
                                "over_cap": False}


def test_over_cap_reports_a_registry_already_past_the_cap():
    summary = summarise([{"role": "gm", "voice_source": "design"}], CAP + 1)
    assert summary["headroom"] == -1 and summary["over_cap"] is True


def test_summarise_refuses_a_row_with_no_known_voice_source():
    with pytest.raises(ValueError, match="voice_source"):
        summarise([{"role": "gm", "voice_source": "cloned"}], 0)
    with pytest.raises(TypeError, match="registry"):
        summarise([], None)


def test_the_constants_are_the_plan_s():
    assert CAST_ROLES == ("gm", "owner", "media", "coach")
    assert CAP == 200
    assert STOCK_ROLES == ("media:beat",)


# ---------- optional tables ----------

def test_a_database_without_persona_tables_still_casts_only_the_people_it_has():
    cur = build_db(personas=False)
    cur.execute("DROP TABLE persona_sliders")
    cur.execute("DROP TABLE persona_traits")
    rows = cast(cur, 2027)
    assert keys(rows, "gm") == ["gm:20", "gm:10"]        # ATL, then CAR
    assert keys(rows, "media") == ["media:car_beat", "media:atl_beat"]   # no writer personas to cast
    assert all(r["brief_input"]["sliders"] is None for r in rows if r["role"] == "gm")
    assert any("persona_sliders" in note for note in rows.notes)


def test_a_database_without_coach_tables_loses_only_the_coaches():
    cur = build_db(coaches=False)
    cur.execute("DROP TABLE coach_tenures")
    rows = cast(cur, 2027, roles=CAST_ROLES)
    assert keys(rows, "coach") == [] and any("coach" in note for note in rows.notes)
    assert keys(rows, "gm") == ["gm:20", "gm:10"]        # ATL, then CAR
