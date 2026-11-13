"""Godfather trigger gates, part 1 (STAFF_CONTRACTS_AND_FULL_CONTROL_PLAN §2.3; CLOSE_OUT_CHECKLIST P1-27).

Offline: the carousel's candidate sliders come from legacy `persona_sliders` or the person lifecycle, and the GM
hot seat runs before the carousel so a same-cycle HC+GM sweep is a genuine dual vacancy.
"""
import json
import random
import sqlite3

from engines import coaching_carousel as cc
from engines import gm_rollover as gr, gm_voices
from tests.test_inbox_store import FakeCursor


def _personas_db():
    conn = sqlite3.connect(":memory:", isolation_level=None)
    conn.executescript("""
        CREATE TABLE persona_sliders (persona_type TEXT, persona_id TEXT, temperament INT, sociability INT,
                                      confidence INT, openness INT, warmth INT, drive INT);
        CREATE TABLE persona_core_aliases (universe_id TEXT, persona_type TEXT, namespace TEXT, external_id TEXT,
                                           persona_id TEXT);
        CREATE TABLE persona_core_profiles (universe_id TEXT, persona_type TEXT, persona_id TEXT, birth_key TEXT);
        CREATE TABLE persona_lifecycle_universes (universe_id TEXT, league_id TEXT, registration TEXT);
        CREATE TABLE league_state (id INT, madden_league_id BIGINT);
    """)
    return conn


def test_candidate_sliders_from_legacy_personas():
    conn = _personas_db()
    conn.execute("INSERT INTO persona_sliders VALUES ('coach', '41', 5, 5, 8, 5, 5, 9)")
    cur = FakeCursor(conn)
    sliders = cc.candidate_sliders(cur)
    assert sliders[("db-coach", "41")] == {"drive": 9, "ego": 8}          # ego is the confidence slider
    assert cc._sliders_for(sliders, "db-coach", 41) == {"drive": 9, "ego": 8}


def test_candidate_sliders_from_the_lifecycle_for_a_coordinator():
    conn = _personas_db()
    conn.execute("INSERT INTO league_state VALUES (1, 1287775425)")
    conn.execute("INSERT INTO persona_lifecycle_universes VALUES ('mu:abc', '1287775425', '{\"universe_id\": \"mu:abc\"}')")
    conn.execute("INSERT INTO persona_core_profiles VALUES ('mu:abc', 'coach', 'p-coord', 'source:1')")
    conn.execute("INSERT INTO persona_core_aliases VALUES ('mu:abc', 'coach', 'db-coordinator', '77', 'p-coord')")
    conn.execute("INSERT INTO persona_sliders VALUES ('coach', 'p-coord', 5, 5, 9, 5, 5, 8)")
    sliders = cc.candidate_sliders(FakeCursor(conn))
    assert sliders[("db-coordinator", "77")] == {"drive": 8, "ego": 9}
    assert cc._sliders_for(sliders, "db-coordinator", 77) == {"drive": 8, "ego": 9}


def test_candidate_sliders_never_fails_without_the_tables():
    cur = FakeCursor(sqlite3.connect(":memory:"))
    assert cc.candidate_sliders(cur) == {}


OWNER = {"traits": ["DEEP_POCKETS", "HEADLINE_HUNTER"]}


def test_the_godfather_trigger_fires_beyond_its_rarity_gates():
    """JR, 2026-11-10: the candidate needs a Super Bowl win AND a drive or ego above 8, and the rule applies to any
    head-coach hire (poached coordinator, former head coach, outside hire)."""
    gate = {"eligible": True}
    high_drive = {"key": "coach:9", "drive": 9, "ego": 4, "super_bowl_wins": 1}
    high_ego = {"key": "coach:10", "drive": 4, "ego": 9, "super_bowl_wins": 1}
    champion = {"key": "coach:11", "super_bowl_wins": 1, "champion": True, "drive": 9}
    for candidate in (high_drive, high_ego, champion):
        decision = cc.godfather_offer(gate=gate, owner_view=OWNER, cash_pool=cc.GODFATHER_CASH,
                                      hc_vacant=True, gm_vacant=True, candidate=candidate)
        assert decision["offer"] is True and decision["blockers"] == []
        assert decision["salary"] == cc.GODFATHER_SALARY and decision["years"] == cc.GODFATHER_YEARS


def test_each_gate_still_blocks_on_its_own():
    thin = {"key": "coach:12", "drive": 5, "ego": 5}
    assert "candidate stature" in cc.godfather_offer(
        gate={"eligible": True}, owner_view=OWNER, cash_pool=cc.GODFATHER_CASH, hc_vacant=True, gm_vacant=True,
        candidate=thin)["blockers"]
    assert "dual vacancy" in cc.godfather_offer(
        gate={"eligible": True}, owner_view=OWNER, cash_pool=cc.GODFATHER_CASH, hc_vacant=True, gm_vacant=False,
        candidate={"drive": 9, "super_bowl_wins": 1})["blockers"]
    assert "owner" in cc.godfather_offer(
        gate={"eligible": True}, owner_view={"traits": ["DEEP_POCKETS"]}, cash_pool=cc.GODFATHER_CASH,
        hc_vacant=True, gm_vacant=True, candidate={"drive": 9})["blockers"]


def _vacancy_db():
    conn = sqlite3.connect(":memory:", isolation_level=None)
    conn.executescript("""
        CREATE TABLE gm_profiles (team_id INT, end_season INT, coach_id INT, start_season INT);
        CREATE TABLE games (season INT, game_type TEXT, status TEXT);
        CREATE TABLE teams (id INT, abbreviation TEXT);
        CREATE TABLE gm_team_seasons (team_id INT, season INT, direction TEXT, fo_quality_at TEXT,
                                      hot_seat_score REAL, hot_seat_inputs TEXT);
        CREATE TABLE team_seasons (team_id INT, season INT, wins INT);
        CREATE TABLE gm_team_settings (team_id INT, user_controlled INT);
        CREATE TABLE draft_picks (draft_season INT, round INT, original_team_id INT, used INT);
    """)
    return conn


def test_the_gm_seat_is_vacant_right_after_the_hot_seat_fires_it():
    conn = _vacancy_db()
    conn.execute("INSERT INTO gm_profiles VALUES (5, NULL, NULL, 2030)")
    cur = FakeCursor(conn)
    assert cc._gm_vacant(cur, 5) is False
    conn.execute("UPDATE gm_profiles SET end_season = 2036 WHERE team_id = 5")
    assert cc._gm_vacant(cur, 5) is True                       # the carousel then sees the dual vacancy


def test_the_godfather_coach_gm_insert_writes_a_template_card():
    """A dual HC+GM vacancy inserts a coach-GM with a COACH_GM template card instead of a placeholder voice."""
    acc = cc.godfather_acceptance(2036, 5, 41, "Charles Grant", salary=cc.GODFATHER_SALARY,
                                  years=cc.GODFATHER_YEARS, slant="OFFENSIVE",
                                  trigger_reason="dual HC+GM vacancy")

    class Cur:
        def __init__(self):
            self.statements = []
            self.rowcount = 0

        def execute(self, sql, params=()):
            self.statements.append((sql, tuple(params)))
            self.rowcount = 0 if "UPDATE gm_profiles" in sql else 1

        def fetchone(self):
            return None

    cur = Cur()
    cc._extend_full_control(cur, acc)
    inserts = [(sql, params) for sql, params in cur.statements if "INSERT INTO gm_profiles" in sql]
    assert len(inserts) == 1
    sql, params = inserts[0]
    assert "voice_card" in sql and "voice_card_source" in sql
    assert sql.count("'TEMPLATE'") == 2                              # bio_source and voice_card_source
    card = gm_voices.parse_card(json.loads(params[4]))
    assert card is not None and card["register"].startswith("Talks like a coach")
    assert params[3] == gm_voices.one_line(card)                     # the voice one-liner, not a placeholder

    # The RNG draw order is part of the seed: risk_appetite takes the first draw (0.35-0.75), aggressiveness the
    # second (0.30-0.70), as every save seeded before the unilateral-trade plan has them.
    rng = random.Random("gm:5:2037:godfather")
    risk = round(rng.uniform(0.35, 0.75), 2)
    agg = round(rng.uniform(0.30, 0.70), 2)
    picks = round(rng.uniform(0.85, 1.20), 2)
    youth = round(rng.uniform(-0.5, 0.5), 2)
    assert (params[8], params[9], params[10], params[11]) == (risk, agg, picks, youth)


def test_hot_seat_only_waits_for_the_super_bowl():
    cur = FakeCursor(_vacancy_db())
    rep = gr.hot_seat_only(cur, 2037, log=lambda *a: None)
    assert rep["skipped"] == "the Super Bowl isn't complete" and rep["fired"] == []


def test_hot_seat_only_does_not_decide_twice():
    conn = _vacancy_db()
    conn.execute("INSERT INTO games VALUES (2036, 'SUPER_BOWL', 'COMPLETED')")
    conn.execute("INSERT INTO teams VALUES (5, 'CAR')")
    conn.execute("INSERT INTO gm_profiles VALUES (5, NULL, NULL, 2030)")
    conn.execute("INSERT INTO gm_team_seasons VALUES (5, 2036, 'RETOOL', NULL, 0.2, '{}')")
    cur = FakeCursor(conn)
    rep = gr.hot_seat_only(cur, 2037, log=lambda *a: None)
    assert rep["skipped"] == "already decided"
    # and the preseason rollover sees the same decided state (it does not re-run the hot seat)
    state = gr.read_state(cur, 2037)
    assert state["hot_seat_decided"] is True and gr.rollover_actions(state)["hot_seat"] is None


# ------------------------------------------------------------------------------- part 2: the owner-trait gate ---
# The owner views are injected (audit F4): the tests never read `newsroom/config/owner_personas/*.json`, so editing a
# persona cannot change what they assert. CAR carries both §2.3 traits (plus MEDDLER, its reviewed profile's other
# one) and ATL HEADLINE_HUNTER alone; CLE has no view, so a test can hand it its own.
CAR_VIEW = {"key": "owner:CAR", "team": "CAR", "name": "David Tepper",
            "traits": ["MEDDLER", "HEADLINE_HUNTER", "DEEP_POCKETS"],
            "sliders": {"temperament": 4, "drive": 9, "openness": 6}}
ATL_VIEW = {"key": "owner:ATL", "team": "ATL", "name": "Arthur Blank", "traits": ["HEADLINE_HUNTER"],
            "sliders": {"temperament": 6, "drive": 7, "openness": 7}}
CLE_VIEW = {"key": "owner:CLE", "team": "CLE", "name": "Jimmy Haslam",
            "traits": ["DEEP_POCKETS", "HEADLINE_HUNTER"], "sliders": {"temperament": 5, "drive": 8, "openness": 5}}
INJECTED_VIEWS = {"CAR": CAR_VIEW, "ATL": ATL_VIEW, "CLE": CLE_VIEW}


def _owner_views(views=None):
    """`team_owner_views`'s shape from the injected views: the fake `teams` table joined by abbreviation."""
    views = INJECTED_VIEWS if views is None else views

    def read(cur, *, exclude=(), **_):
        cur.execute("SELECT id, abbreviation FROM teams WHERE abbreviation IS NOT NULL")
        skip = set(exclude or ())
        return {tid: views[str(abbr).upper()] for tid, abbr in cur.fetchall()
                if tid not in skip and str(abbr).upper() in views}
    return read


def _owner(conn, abbr):
    """The injected view for one team, keyed by its fake `teams` id."""
    return _owner_views()(FakeCursor(conn))[
        conn.execute("SELECT id FROM teams WHERE abbreviation = ?", (abbr,)).fetchone()[0]]


def _godfather_db():
    """A league with three injected owner views (CAR both traits plus MEDDLER, ATL HEADLINE_HUNTER only, CLE both)
    and the §2.3 tables: staff_contracts, gm_profiles, full_control_history and the owner cash ledger. CAR's GM seat
    is already vacant (the hot seat ran first, P1-27), so the offer would make the new head coach the GM too."""
    conn = sqlite3.connect(":memory:", isolation_level=None)
    conn.executescript("""
        CREATE TABLE teams (id INT, abbreviation TEXT);
        CREATE TABLE staff_contracts (id INTEGER PRIMARY KEY AUTOINCREMENT, team_id INT, person_id INT,
                                      person_kind TEXT, annual_salary INT, total_years INT, remaining_years INT,
                                      signed_season INT, full_control INT, buyout_owed INT);
        CREATE TABLE gm_profiles (id INTEGER PRIMARY KEY AUTOINCREMENT, team_id INT, gm_name TEXT, bio TEXT,
                                  voice TEXT, voice_card TEXT, voice_card_source TEXT, bio_source TEXT,
                                  start_season INT, first_draft_season INT, coach_id INT, risk_appetite REAL,
                                  aggressiveness REAL, pick_affinity REAL, youth_bias REAL, position_bias TEXT,
                                  seed TEXT, end_season INT);
        CREATE TABLE full_control_history (id INTEGER PRIMARY KEY AUTOINCREMENT, season INT, team_id INT,
                                           coach_id INT, annual_salary INT, contract_years INT,
                                           trigger_reason TEXT);
        CREATE TABLE owner_cash_ledgers (team_id INT, season INT, total_cash_budget INT);
    """)
    conn.executemany("INSERT INTO teams VALUES (?, ?)", [(1, "CAR"), (2, "ATL"), (3, "CLE")])
    conn.executemany("INSERT INTO owner_cash_ledgers VALUES (?, 2037, ?)", [(1, 45_000_000), (2, 45_000_000),
                                                                            (3, 45_000_000)])
    return conn


CANDIDATE = {"key": "coach:41", "drive": 8, "ego": 4, "super_bowl_wins": 1}


def test_both_owner_traits_fire_the_branch_and_it_is_reported():
    """P5-13: an owner with DEEP_POCKETS and HEADLINE_HUNTER plus the §2.3 conditions unlocks the branch — the new
    head coach also becomes the GM, with the full-control contract and the history row — and the cycle can report
    that it did. A shadow season therefore sees the offer instead of a silent no-op."""
    conn = _godfather_db()
    cur = FakeCursor(conn)
    record = cc._maybe_godfather(cur, 2036, 1, "CAR", 41, "Charles Grant", "OFFENSIVE", CANDIDATE,
                                 _owner(conn, "CAR"), log=lambda *a: None)
    assert record["offer"] is True and record["blockers"] == []
    assert record["acceptance"]["staff_contract"]["full_control"] is True
    assert record["owner"]["missing"] == [] and record["owner"]["traits"] == ["MEDDLER", "HEADLINE_HUNTER",
                                                                             "DEEP_POCKETS"]
    assert conn.execute("SELECT person_kind, full_control FROM staff_contracts WHERE team_id = 1").fetchall() \
        == [("HC", 1)]
    assert conn.execute("SELECT coach_id FROM gm_profiles WHERE team_id = 1").fetchall() == [(41,)]
    history = conn.execute("SELECT season, team_id, coach_id, trigger_reason FROM full_control_history").fetchall()
    assert history and history[0][:3] == (2036, 1, 41) and "deep-pockets headline-hunter" in history[0][3]

    entry = cc.godfather_entry("CAR", "Charles Grant", record)
    assert entry["offer"] is True and entry["blockers"] == [] and entry["gate"]["eligible"] is True
    assert entry["owner"]["cash_ok"] is True and entry["owner"]["missing"] == []


def test_one_owner_trait_alone_does_not_fire_and_names_the_missing_trait():
    """The pair is an AND (follow-up #47): HEADLINE_HUNTER alone or DEEP_POCKETS alone never opens the branch, and the
    report says which half was missing rather than blocking anonymously."""
    conn = _godfather_db()
    cur = FakeCursor(conn)
    atl = cc._maybe_godfather(cur, 2036, 2, "ATL", 42, "Raheem Morris", "DEFENSIVE", CANDIDATE,
                              _owner(conn, "ATL"), log=lambda *a: None)
    assert atl["offer"] is False and "owner" in atl["blockers"] and atl["acceptance"] is None
    assert atl["owner"]["missing"] == ["DEEP_POCKETS"] and atl["owner"]["ok"] is False

    deep_only = {"traits": ["DEEP_POCKETS"], "name": "Deep Only"}
    plain = cc._maybe_godfather(cur, 2036, 3, "CLE", 43, "Kevin Stefanski", "OFFENSIVE", CANDIDATE, deep_only,
                                log=lambda *a: None)
    assert plain["offer"] is False and plain["owner"]["missing"] == ["HEADLINE_HUNTER"]
    # nothing was written for either team, and the cash pool alone cannot open it
    assert conn.execute("SELECT count(*) FROM staff_contracts").fetchone()[0] == 0
    assert conn.execute("SELECT count(*) FROM full_control_history").fetchone()[0] == 0
    assert cc.godfather_owner_gate({**deep_only}, cc.GODFATHER_CASH)["ok"] is False


def test_the_owner_feature_mode_never_changes_the_gate(monkeypatch):
    """`off` and `shadow` decide identically: the §2.3 offer is not one of the switchboard's features, so it reads the
    reviewed owner view either way — and a league whose owners are not shadowing behaves as it did before P5-13. A
    read that fails (a malformed profile file) shuts the gate, never raises, and now says so."""
    conn = _godfather_db()
    cur = FakeCursor(conn)
    view = _owner(conn, "CAR")
    from engines import owner_context as octx

    # The cycle's one read is reused when a caller already holds it, and an empty one falls back to the same
    # reviewed views: one source, one verdict.
    monkeypatch.setattr(octx, "team_owner_views", _owner_views())
    from_off = cc.godfather_owner_views(cur, exclude=set())
    from_shadow = cc.godfather_owner_views(cur, exclude=set(), owners={1: view, 2: _owner(conn, "ATL")})
    assert from_off[1] == from_shadow[1] == view
    assert cc.godfather_owner_gate(from_off[1], cc.GODFATHER_CASH)["ok"] \
        == cc.godfather_owner_gate(from_shadow[1], cc.GODFATHER_CASH)["ok"] is True

    warnings, logged = [], []

    def broken(cur, *, exclude=(), **_):
        raise ValueError("malformed owner profile file")

    monkeypatch.setattr(octx, "team_owner_views", broken)
    assert cc.godfather_owner_views(cur, exclude=set(), log=logged.append, warnings=warnings) == {}
    # Audit F3: the failure is no longer silent.
    assert warnings == ["godfather: owner views unread (ValueError: malformed owner profile file); "
                        "the gate stays shut and no other owner term moves"]
    assert logged == ["  " + warnings[0]]
    blocked = cc._maybe_godfather(cur, 2036, 1, "CAR", 41, "Charles Grant", "OFFENSIVE", CANDIDATE, None,
                                  log=lambda *a: None)
    assert blocked["offer"] is False and "owner" in blocked["blockers"]
    assert conn.execute("SELECT count(*) FROM full_control_history").fetchone()[0] == 0
    # The failed read left the fake transaction usable (F2; the real-Postgres proof is below).
    assert conn.execute("SELECT count(*) FROM teams").fetchone()[0] == 3


def test_a_failed_owner_read_rolls_back_to_its_savepoint_on_postgres(scratch_pg, monkeypatch):
    """Audit F2 of 31a087b0: the read's `except: {}` had no SAVEPOINT, so on PostgreSQL (which aborts the transaction
    on a failed statement) the next query raised `InFailedSqlTransaction` and killed the cycle anyway. Only the real
    server shows this — the SQLite fake runs on. Run it with `INBOX_SAVEPOINT_TEST_DSN` set to a `mu_scratch_*` DSN
    (or madden_test); it skips otherwise."""
    cur = scratch_pg
    cur.execute("CREATE TEMP TABLE teams (id int, abbreviation text)")
    cur.execute("INSERT INTO teams VALUES (1, 'CAR')")
    from engines import owner_context as octx

    def bad_sql(c, *, exclude=(), **_):
        c.execute("SELECT * FROM no_such_table_f2")

    warnings = []
    monkeypatch.setattr(octx, "team_owner_views", bad_sql)
    assert cc.godfather_owner_views(cur, log=lambda m: None, warnings=warnings) == {}
    assert warnings and "no_such_table_f2" in warnings[0]
    cur.execute("SELECT count(*) FROM teams")               # InFailedSqlTransaction before the fix
    assert cur.fetchone()[0] == 1

    def bad_profile(c, *, exclude=(), **_):
        raise ValueError("malformed owner profile file")

    monkeypatch.setattr(octx, "team_owner_views", bad_profile)
    assert cc.godfather_owner_views(cur, log=lambda m: None) == {}
    cur.execute("SELECT 1")
    assert cur.fetchone() == (1,)                           # the transaction survived a Python failure too

    # F2's second half: the cash-pool read's own `ROLLBACK TO` is guarded. A transaction already failed by another
    # statement (the symptom that made the bare rollback raise InvalidSavepointSpecification out of the cycle) now
    # falls through to the baseline band instead of failing the cycle.
    try:
        cur.execute("SELECT * FROM no_such_table_f2b")
    except Exception:  # noqa: BLE001 - the point is that the transaction is now aborted
        pass
    assert cc._godfather_cash_pool(cur, 2036, 1, "CAR") >= 0


def test_the_rarity_gate_still_bounds_an_eligible_owner():
    """Nothing about the owner half relaxes §2.3's rarity: the first offer writes a full-control seat and a history
    row, and a second offer in the same window is blocked with `rarity gate` — one active seat is enough for the
    ceiling, and the cooldown alone stops a second offer in the same cycle."""
    conn = _godfather_db()
    cur = FakeCursor(conn)
    first = cc._maybe_godfather(cur, 2036, 1, "CAR", 41, "Charles Grant", "OFFENSIVE", CANDIDATE,
                                _owner(conn, "CAR"), log=lambda *a: None)
    assert first["offer"] is True and first["gate"]["eligible"] is True
    second = cc._maybe_godfather(cur, 2036, 3, "CLE", 43, "Some Coach", "OFFENSIVE", CANDIDATE,
                                 _owner(conn, "CLE"), log=lambda *a: None)
    assert second["offer"] is False and "rarity gate" in second["blockers"]
    assert second["gate"]["cooldown_ok"] is False and second["gate"]["last_godfather_season"] == 2036

    # the ceiling: two active full-control seats league-wide is the most the plan allows (cap 2)
    conn.execute("INSERT INTO staff_contracts (team_id, person_id, person_kind, annual_salary, total_years, "
                 "remaining_years, signed_season, full_control, buyout_owed) VALUES (2, 77, 'HC', 9000000, 5, 5, "
                 "2036, 1, 0)")
    conn.execute("INSERT INTO staff_contracts (team_id, person_id, person_kind, annual_salary, total_years, "
                 "remaining_years, signed_season, full_control, buyout_owed) VALUES (2, 78, 'HC', 9000000, 5, 5, "
                 "2036, 1, 0)")
    capped = cc._maybe_godfather(cur, 2042, 3, "CLE", 43, "Some Coach", "OFFENSIVE", CANDIDATE,
                                 _owner(conn, "CLE"), log=lambda *a: None)
    assert capped["offer"] is False and "rarity gate" in capped["blockers"]
    assert capped["gate"]["ceiling_ok"] is False and capped["gate"]["active_full_control"] == 3


def test_a_missing_owner_profile_is_neutral(monkeypatch):
    """A team whose owner has no reviewed profile (or a draft one) has no view at all: the gate stays shut, no other
    owner term moves, and nothing raises."""
    from engines import owner_context as octx
    conn = _godfather_db()
    cur = FakeCursor(conn)
    monkeypatch.setattr(octx, "team_owner_views", _owner_views())
    assert cc.godfather_owner_views(cur, exclude=set()) != {}
    cur.execute("DELETE FROM teams WHERE id = 1")             # no team row -> no view for it
    views = cc.godfather_owner_views(cur, exclude=set())
    assert 1 not in views
    record = cc._maybe_godfather(cur, 2036, 1, "CAR", 41, "Charles Grant", "OFFENSIVE", CANDIDATE,
                                 views.get(1), log=lambda *a: None)
    assert record["offer"] is False and "owner" in record["blockers"]
    assert record["owner"]["traits"] == [] and record["owner"]["missing"] == ["DEEP_POCKETS", "HEADLINE_HUNTER"]


def test_godfather_surfaces_a_reviewed_malformed_profile_as_a_warning(monkeypatch):
    """R1 of 7e4be81: a reviewed-but-malformed profile that team_owner_views drops is surfaced as its own warning
    line in godfather_owner_views, while a draft stays silent. (The whole-read failure's warning is the F3 path
    already tested above; this is the per-profile skip.)"""
    from engines import owner_context as octx
    conn = _godfather_db()
    cur = FakeCursor(conn)
    view = _owner(conn, "CAR")

    def skipped_view(cur, *, exclude=(), skipped=None):
        skipped.append(("CLE", "malformed", "KeyError: 'trait_evidence'"))
        skipped.append(("XXX", "draft", "ValueError: owner:XXX: only approved or edited profiles"))
        return {1: view}

    monkeypatch.setattr(octx, "team_owner_views", skipped_view)
    warnings, logged = [], []
    views = cc.godfather_owner_views(cur, exclude=set(), log=logged.append, warnings=warnings)
    assert views == {1: view}
    assert warnings == ["godfather: owner profile CLE skipped (KeyError: 'trait_evidence'); "
                        "that owner is neutral"]
    assert logged == ["  " + warnings[0]]


def test_patience_terms_fails_soft_and_threads_the_skipped_trace(monkeypatch):
    """N1 of 7e4be81 + JR's Godfather Q2 (M-1364/1365, fail soft with a logged warning): patience_terms never
    raises. A JSON-parse error in the owner read returns `{}` and logs a warning (no owner term moves); a
    reviewed-but-malformed profile is dropped and logged through `skipped`; drafts stay silent. Off-mode is the
    caller's concern and unchanged."""
    from engines import owner_context as octx
    conn = _godfather_db()
    cur = FakeCursor(conn)

    # The whole owner read fails (an unparseable <TEAM>.json makes load_profiles raise): never raises, returns {}.
    def raising(cur, *, exclude=(), views=None, skipped=None):
        raise ValueError("malformed owner profile file")

    monkeypatch.setattr(octx, "team_owner_views", raising)
    warnings, logged = [], []
    terms = octx.patience_terms(cur, skipped=[], log=logged.append, warnings=warnings)
    assert terms == {}
    assert warnings == ["owner patience terms unread (ValueError: malformed owner profile file); "
                        "no owner term moves"]
    assert logged == ["  " + warnings[0]]

    # A reviewed-but-malformed profile drops only its own team and is logged through the skipped list.
    def skipped_view(cur, *, exclude=(), views=None, skipped=None):
        skipped.append(("CLE", "malformed", "KeyError: 'trait_evidence'"))
        skipped.append(("XXX", "draft", "ValueError: owner:XXX: only approved or edited profiles"))
        return {}

    monkeypatch.setattr(octx, "team_owner_views", skipped_view)
    warnings, logged = [], []
    terms = octx.patience_terms(cur, log=logged.append, warnings=warnings)   # no skipped list passed
    assert terms == {}
    assert warnings == ["owner patience terms: profile CLE skipped (KeyError: 'trait_evidence'); "
                        "that owner is neutral"]
    assert logged == ["  " + warnings[0]]

