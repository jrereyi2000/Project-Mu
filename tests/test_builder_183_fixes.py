"""builder-183's batch (M-4271): NEW-F1a and the staff presentation-id guard.

NEW-F1a: `record_offseason_stop` pins `league_state` at (S, 24) for the whole offseason, so
`server/franchise_api._active_cycle` must read the latest WRITTEN `league_office_runs` row whenever the league is in
its offseason — not only below week 24. Otherwise the CUTDOWN roster limit reads 80 instead of 65, SIGN previews and
`/offers` look up free agents on season S instead of S+1, and the waiver lock is scoped to the week-24 run.

The staff guard: `pipeline/league_office.record_staff_presentation_ids` wrote a new `presentation_id` with no holder
check, so a profile still holding an id no live save coach has (a rolled-back staff write, a coach deleted in the
save, a save restored to an earlier point) collided with a new one and raised on `coach_madden_profiles_pid` *after*
the save was written.

Both real tests use a scratch PostgreSQL database built from `db/init_db.sql` and fail on `7d15a13a`.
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


# --------------------------------------- the staff presentation-id guard (coach_madden_profiles_pid) ---
@pytest.mark.integration
def test_a_presentation_id_a_stale_profile_holds_is_skipped_not_written_over():
    """A new Coach.PresentationId that a stale profile still holds is skipped, not raised (M-4271).

    `staff.mjs` allocates `max(live PresentationId) + 1`, so an id a profile holds for a coach no live save has can
    be reallocated. On `7d15a13a` the unguarded UPDATE raised `UniqueViolation` on `coach_madden_profiles_pid` and
    aborted the league-office transaction after the save write; the record must instead stay with the person the
    index already links, exactly as `coach_link._linked_by_other` leaves it."""
    import psycopg

    from pipeline import league_office as lo

    name = _make_scratch()
    try:
        with psycopg.connect(_dsn(name), autocommit=True) as conn:
            with conn.cursor() as cur:
                def profile(person_kind, person_id, pid, first):
                    cur.execute("""INSERT INTO coach_madden_profiles
                                       (person_kind, person_id, source, presentation_id, first_name, last_name, age,
                                        position, archetype, seed)
                                   VALUES (%s, %s, 'SAVE', %s, %s, 'Profile', 50, %s, 'Leader', %s)""",
                                (person_kind, person_id, pid, first,
                                 "HeadCoach" if person_kind == "COACH" else "OffensiveCoordinator",
                                 f"seed-{person_id}"))

                profile("COACH", 900, 700, "Stale")       # holds 700; his save coach is gone
                profile("COORD", 901, None, "Applied")    # the created coach the new id belongs to
                profile("COACH", 902, None, "Collided")   # the created coach whose id 700 is reused
                written = lo.record_staff_presentation_ids(cur, {"presentation_ids": [
                    {"key": "coach-902", "presentation_id": 700},
                    {"key": "coord-901", "presentation_id": 701},
                ]})
                assert written == 1
                cur.execute("""SELECT person_kind, person_id, presentation_id FROM coach_madden_profiles
                               ORDER BY id""")
                rows = cur.fetchall()
                assert rows[0] == ("COACH", 900, 700), "the stale holder keeps the id"
                assert rows[1] == ("COORD", 901, 701), "the other record is applied"
                assert rows[2] == ("COACH", 902, None), "the colliding record is skipped, not written"
    finally:
        _drop(name)
