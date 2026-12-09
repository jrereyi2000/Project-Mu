"""builder-183's batch (M-4271) and builder-184's follow-up (M-4280).

NEW-F1a: `record_offseason_stop` pins `league_state` at (S, 24) for the whole offseason, so
`server/franchise_api._active_cycle` must read the latest WRITTEN `league_office_runs` row whenever the league is in
its offseason — not only below week 24. Otherwise the CUTDOWN roster limit reads 80 instead of 65, SIGN previews and
`/offers` look up free agents on season S instead of S+1, and the waiver lock is scoped to the week-24 run.

The staff presentation ids: `pipeline/league_office.record_staff_presentation_ids` stores the ids `staff.mjs`
allocated, and a profile still holding a new id (a rolled-back staff write, a coach deleted in the save, a save
restored to an earlier point) is stale by construction — the id is `max(live PresentationId) + 1`. M-4271 skipped
such a record, which left the holder linked to the save's new record and the created coach unlinked (M-4280 NEW-G1);
it is now cleared and reported before the new id is written, and `written` is the UPDATE's rowcount. The write's own
report is covered at `record_written` level: the clear is listed in `summary.staff` and warned, the recorded
`summary["warnings"]` counts that warning too, and a re-record of a profile's own id adds neither.

Both real tests use a scratch PostgreSQL database built from `db/init_db.sql`.
"""
import pathlib

import pytest

from tests.test_rookie_season_stamp import _dsn, _drop, _make_scratch, _player, _snapshot, _team_rows

ROOT = pathlib.Path(__file__).resolve().parent.parent
S = 2026


# ------------------------------------------------------------------- NEW-F1a: `_active_cycle` at the pinned week ---
class _CycleCur:
    """Answers `to_regclass` and the latest WRITTEN run, the way the endpoint's cursor does."""

    def __init__(self, row):
        self.row, self.sql = row, []

    def execute(self, sql, params=None):
        self.sql.append(" ".join(sql.split()))

    def fetchone(self):
        if "to_regclass" in self.sql[-1]:
            return ("league_office_runs",)
        return self.row


def test_the_written_offseason_run_is_read_at_the_pinned_week_24():
    """`week < 24` missed the whole offseason once `record_offseason_stop` pinned league_state at 24 (NEW-F1a)."""
    from engines import transactions_engine as te
    from server import franchise_api as fa

    assert fa._active_cycle(_CycleCur((S, 31, "CUTDOWN")), S, 24) == (S, "CUTDOWN", 31, S + 1)
    assert te.roster_limit("CUTDOWN") == te.ROSTER_LIMIT == 65
    assert fa._active_cycle(_CycleCur((S, 26, "FREE_AGENCY")), S, 24) == (S, "FREE_AGENCY", 26, S)
    # no WRITTEN run: the pinned week's own stage, the 80-man pre-cutdown limit
    assert fa._active_cycle(_CycleCur(None), S, 24) == (S, "OFFSEASON_START", 24, S)
    assert te.roster_limit("OFFSEASON_START") == te.OFFSEASON_ROSTER_LIMIT == 80
    # a run older than the league's own week is not taken over the current week
    assert fa._active_cycle(_CycleCur((S, 24, "OFFSEASON_START")), S, 26) == (S, "FREE_AGENCY", 26, S)


@pytest.mark.integration
def test_a_cutdown_run_at_week_31_is_the_cycle_after_an_offseason_load():
    """NEW-F1a through the real loader: a week-18 save, then an offseason save, so league_state is (S, 24).

    The audit's repro (`cycle.py`): on `7d15a13a` every stage reads (S, 'OFFSEASON_START', 24, S) and the CUTDOWN
    roster limit is 80 instead of 65."""
    import psycopg

    from engines import transactions_engine as te
    from pipeline import load_save as ls
    from server import franchise_api as fa

    name = _make_scratch()
    try:
        with psycopg.connect(_dsn(name), autocommit=True) as conn:
            cur = conn.cursor()
            cur.executemany("INSERT INTO teams (id, name, city, abbreviation, conference, division) "
                            "VALUES (%s, %s, %s, %s, %s, %s)", _team_rows())
            cur.execute("INSERT INTO league_state (id, current_season, current_week) VALUES (1, %s, 1)", (S,))
            ls.load_snapshot(cur, _snapshot(S, "NFLSeason", "RegularSeason", 17,
                                            [_player(930001, "Some", "Body", "WR", 3, 26, 3)]), season=S)
            ls.load_snapshot(cur, _snapshot(S, "OffSeason", "OffSeason", 0,
                                            [_player(930001, "Some", "Body", "WR", 4, 27, 4)]), season=S)
            cur.execute("SELECT current_season, current_week FROM league_state")
            assert cur.fetchone() == (S, 24), "record_offseason_stop should pin the league at week 24"

            # no WRITTEN run yet: the pinned week's own stage
            assert fa._active_cycle(cur, S, 24) == (S, "OFFSEASON_START", 24, S)

            def written(stage, week):
                cur.execute("""INSERT INTO league_office_runs (season, week, stage, save_name, status, edits)
                               VALUES (%s, %s, %s, 'x', 'WRITTEN', '{}')""", (S, week, stage))

            written("CUTDOWN", 31)
            c_season, c_stage, c_week, fa_season = fa._active_cycle(cur, S, 24)
            assert (c_season, c_stage, c_week, fa_season) == (S, "CUTDOWN", 31, S + 1)
            assert te.roster_limit(c_stage) == 65

            written("FREE_AGENCY", 26)
            assert fa._active_cycle(cur, S, 24) == (S, "FREE_AGENCY", 26, S)
    finally:
        _drop(name)


# ------------------------------------ staff presentation ids: clear the stale holder, then write ---
@pytest.mark.integration
def test_a_stale_holder_is_cleared_and_the_new_presentation_id_written():
    """M-4280 NEW-G1: the new id is fresh by construction, so a profile still holding it is stale and cleared.

    `staff.mjs` allocates `max(live PresentationId) + 1`, so no live save coach has the id when the write happens.
    The guard M-4271 added skipped the record instead, which left the stale holder linked to the record the save had
    just created for someone else and the created coach unlinked; the next `plan_staff_edits` then released that
    record and recreated the coach (a duplicate), or moved the new record into the holder's seat (the wrong coach in
    the game). On `5118c479` this test reads `written == 1`, 900 keeps 700 and 902 stays NULL."""
    import psycopg

    from pipeline import league_office as lo

    name = _make_scratch()
    try:
        with psycopg.connect(_dsn(name), autocommit=True) as conn:
            with conn.cursor() as cur:
                _staff_profiles(cur)
                written = lo.record_staff_presentation_ids(cur, {"presentation_ids": [
                    {"key": "coach-902", "presentation_id": 700},
                    {"key": "coord-901", "presentation_id": 701},
                ]})
                assert written == 2, "both records are written, not one skipped"
                cur.execute("""SELECT person_kind, person_id, presentation_id FROM coach_madden_profiles
                               ORDER BY id""")
                rows = cur.fetchall()
                assert rows[0] == ("COACH", 900, None), "the stale holder is cleared"
                assert rows[1] == ("COORD", 901, 701), "the other record is applied"
                assert rows[2] == ("COACH", 902, 700), "the created coach gets the id"
    finally:
        _drop(name)


@pytest.mark.integration
def test_each_cleared_holder_is_reported():
    """M-4280: a clear is never silent — the caller gets one row per holder it unlinked (and warns on it)."""
    import psycopg

    from pipeline import league_office as lo

    name = _make_scratch()
    try:
        with psycopg.connect(_dsn(name), autocommit=True) as conn:
            with conn.cursor() as cur:
                _staff_profiles(cur)
                cleared = []
                written = lo.record_staff_presentation_ids(cur, {"presentation_ids": [
                    {"key": "coach-902", "presentation_id": 700},
                    {"key": "coord-901", "presentation_id": 701},
                ]}, cleared)
                assert written == 2
                assert cleared == [{"key": "coach-902", "presentation_id": 700,
                                    "person_kind": "COACH", "person_id": 900}]
    finally:
        _drop(name)


def _written_plan(staff_written):
    """The smallest plan `record_written` walks: no pending moves, charts, injuries, offers, trades or mirror, so only
    the staff presentation-id block does anything. `summary["warnings"]` starts at the plan-time count (0)."""
    return {
        "db": {"pending": [], "charts": [], "injuries": [], "retirements": [], "offers": [],
               "staff": {"written": staff_written}},
        "edits": {}, "pid_by_pgid": {}, "team_ids": {},
        "calendar_year": S, "season": S, "week": 24,
        "summary": {"warnings": 0},
        "warnings": [],
    }


@pytest.mark.integration
def test_record_written_records_the_clear_and_warns_once():
    """M-4286 NIT-1 + NIT-3 at `record_written` level: the report and the warning the write itself makes.

    `test_the_next_plan_has_nothing_for_the_seat_after_the_clear` also passes on the parent, so it cannot carry the
    acceptance alone. This asserts `summary.staff.presentation_ids_cleared`, exactly one clear warning in both
    `plan["warnings"]` and the recorded `summary["warnings"]` count (plan-time 0 + the clear), and the rows the write
    left. On `9bb5d3fe` the summary counted only the plan-time warnings (NIT-3) and this test fails on it."""
    import psycopg

    from pipeline import league_office as lo

    name = _make_scratch()
    try:
        with psycopg.connect(_dsn(name), autocommit=True) as conn:
            with conn.cursor() as cur:
                _staff_profiles(cur)
                plan = _written_plan({"presentation_ids": [
                    {"key": "coach-902", "presentation_id": 700},
                    {"key": "coord-901", "presentation_id": 701},
                ]})
                lo.record_written(cur, plan, 77)

                staff = plan["summary"]["staff"]
                assert staff["presentation_ids_recorded"] == 2
                assert staff["presentation_ids_cleared"] == [
                    {"key": "coach-902", "presentation_id": 700, "person_kind": "COACH", "person_id": 900}]
                assert len(plan["warnings"]) == 1, plan["warnings"]
                assert "cleared presentation id 700" in plan["warnings"][0]
                assert plan["summary"]["warnings"] == 1, \
                    "the recorded summary counts the clear warning, not only the plan-time ones (NIT-3)"
                cur.execute("""SELECT person_kind, person_id, presentation_id FROM coach_madden_profiles
                               ORDER BY id""")
                assert cur.fetchall() == [("COACH", 900, None), ("COORD", 901, 701), ("COACH", 902, 700)]
    finally:
        _drop(name)


@pytest.mark.integration
def test_record_written_a_re_record_of_its_own_id_adds_no_clear_or_warning():
    """M-4286 NIT-1, the other half: the holder *is* the person, so nothing is cleared and nothing is warned.

    The update still runs (a re-record of its own id is not skipped)."""
    import psycopg

    from pipeline import league_office as lo

    name = _make_scratch()
    try:
        with psycopg.connect(_dsn(name), autocommit=True) as conn:
            with conn.cursor() as cur:
                cur.execute("""INSERT INTO coach_madden_profiles
                                   (person_kind, person_id, source, presentation_id, first_name, last_name, age,
                                    position, archetype, seed)
                               VALUES ('COACH', 902, 'CREATED', 700, 'Own', 'Profile', 50, 'HeadCoach',
                                       'Leader', 'seed-902')""")
                plan = _written_plan({"presentation_ids": [{"key": "coach-902", "presentation_id": 700}]})
                lo.record_written(cur, plan, 78)

                staff = plan["summary"]["staff"]
                assert staff["presentation_ids_recorded"] == 1
                assert "presentation_ids_cleared" not in staff
                assert plan["warnings"] == []
                assert plan["summary"]["warnings"] == 0
                cur.execute("SELECT presentation_id FROM coach_madden_profiles WHERE person_kind = 'COACH' "
                            "AND person_id = 902")
                assert cur.fetchone() == (700,)
    finally:
        _drop(name)


def _staff_profiles(cur):
    """The acceptance fixture: COACH 900 holds 700 (his save coach is gone), COACH 902 and COORD 901 have none."""
    def profile(person_kind, person_id, pid, first):
        cur.execute("""INSERT INTO coach_madden_profiles
                           (person_kind, person_id, source, presentation_id, first_name, last_name, age,
                            position, archetype, seed)
                       VALUES (%s, %s, 'SAVE', %s, %s, 'Profile', 50, %s, 'Leader', %s)""",
                    (person_kind, person_id, pid, first,
                     "HeadCoach" if person_kind == "COACH" else "OffensiveCoordinator",
                     f"seed-{person_id}"))

    profile("COACH", 900, 700, "Stale")
    profile("COORD", 901, None, "Applied")
    profile("COACH", 902, None, "Created")


@pytest.mark.integration
def test_a_key_naming_no_profile_is_not_counted_as_written():
    """M-4278 NIT: `written` is the UPDATE's rowcount, so a key with no profile row is not counted."""
    import psycopg

    from pipeline import league_office as lo

    name = _make_scratch()
    try:
        with psycopg.connect(_dsn(name), autocommit=True) as conn:
            with conn.cursor() as cur:
                cur.execute("""INSERT INTO coach_madden_profiles
                                   (person_kind, person_id, source, presentation_id, first_name, last_name, age,
                                    position, archetype, seed)
                               VALUES ('COACH', 902, 'CREATED', NULL, 'Real', 'Profile', 50, 'HeadCoach',
                                       'Leader', 'seed-902')""")
                cleared = []
                written = lo.record_staff_presentation_ids(cur, {"presentation_ids": [
                    {"key": "coach-902", "presentation_id": 700},
                    {"key": "coach-999", "presentation_id": 701},   # no such profile
                ]}, cleared)
                assert written == 1, "only the row that was actually written counts"
                assert cleared == []
    finally:
        _drop(name)


def test_the_next_plan_has_nothing_for_the_seat_after_the_clear():
    """M-4280 acceptance: with the holder cleared and the created coach holding 700, the next plan is empty.

    The audit's `nextrun.py` scenario A on the fix: `plan_staff_edits` sees the seat already holds Mu's man (700).
    Under the M-4271 guard it released 700 and created coach-50 a second time."""
    from engines import coach_save_sync as cs
    from tests.test_coach_save_sync import (_coord, _db, _hc, _profile, _save_coach, _seat, _snapshot, FINISHED,
                                            TARGET)
    from tests.test_inbox_store import FakeCursor

    teams = [(1, "CAR", 0)]
    conn, snap = _db(teams), _snapshot(teams)
    _hc(conn, 41, "Old Coach", 1, FINISHED - 3, FINISHED)
    _profile(conn, "COACH", 41)                       # cleared by record_staff_presentation_ids
    _hc(conn, 50, "New Coach", 1, TARGET)
    _profile(conn, "COACH", 50, 700)                  # the created coach now holds the save's id
    _coord(conn, 300, "O C", 1, "OC", FINISHED - 2)
    _profile(conn, "COORD", 300, 101, "OffensiveCoordinator")
    _coord(conn, 301, "D C", 1, "DC", FINISHED - 2)
    _profile(conn, "COORD", 301, 102, "DefensiveCoordinator")
    _seat(snap, 0, "hc", 700)
    _seat(snap, 0, "oc", 101)
    _seat(snap, 0, "dc", 102)
    _save_coach(snap, 700, "New", "Coach", 0)
    _save_coach(snap, 749, "T", "Pl", 5)

    result = cs.plan_staff_edits(FakeCursor(conn), snap, TARGET)
    assert [a for a in result["staff"] if a.get("position") == "HeadCoach"] == [], result["staff"]
    assert result["staff"] == [], result["staff"]
    assert [s for s in result["skipped"] if s.get("role") == "HeadCoach"] == []

