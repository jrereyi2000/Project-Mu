"""Builder-188 fixes (board M-4319, the recheck of 7d5ef122).

F2c (HIGH) — the 2028 offseason pass raised for the whole league on one state 2 or more seasons behind: the fix's
selection fed every in-save state to `prepare_offseason`, which requires the state's application season to equal the
earned season. On madden_tune_p6window that is Tre Avery, Retired with his state at 2026, and p6reh3 holds 67 such
states, so the planned 2027 replay's 2028 OFFSEASON_START would have raised. The pass now reconciles only states at
`season - 1`, catches a 2+-behind state up with a zero-development receipt (M-4344 NEW-1), and marks an alignment
receipt `aligned: true`. The real-data acceptance (a scratch clone of madden_tune_p6window, 2,846 events) is
reported on the board; this file pins the selection against real PostgreSQL with the same shapes.
"""
import pytest

from engines import ovr_weights as ow
from engines import progression_checkpoint as cp
from engines import progression_state as state
from tests.test_form_engine import DOC, ratings_for
from tests.test_progression_state import scratch  # isolated, guarded DSN/schema fixture

BASE = ratings_for("WR", 75)
OVR = ow.predict_ovr(DOC, "WR", BASE)[0]
BAND = {"floor": OVR - 5, "spread": 3,
        "group_ceilings": {"physical": 90, "technical": OVR, "mental": OVR}}


def _bootstrap(cur, player_id, season, pgid):
    state.bootstrap_state(cur, player_id, season, BASE, BAND, "neutral-start", confidence=50, form_neutral=True)
    state.prepare_event(cur, player_id=player_id, earned_season=season, application_season=season, kind="CHECKPOINT",
                        ordinal="1", rules_version="v1", source_fingerprint="save", base_revision=0,
                        candidate_base=BASE, candidate_band=BAND, metadata={"pgid": pgid})


def _save_player(pgid, status, first, last):
    fields = cp.psave.ovr_fields(DOC, "WR", BASE, [], None)
    return {"pgid": pgid, "status": status, "first_name": first, "last_name": last,
            "ratings": dict(BASE), "position": "WR", "traits": {}, "confidence": 50, "dev_trait": "Normal",
            "overall": fields["OverallRating"], "archetype": fields["PlayerType"],
            "archetype_grades": [fields.get(f"OverallGrade{i}", 0) for i in range(5)]}


@pytest.mark.integration
def test_offseason_pass_catches_up_a_state_two_seasons_behind_and_names_him(scratch, monkeypatch):
    """M-4319 F2c / M-4344 NEW-1: a Retired state at 2026 must not stop the 2028 pass; the in-save straggler is
    caught up by a zero-development receipt (state still at 2026 until it is acknowledged), a state at 2027 is
    reconciled, and a player the roster query did not develop is aligned with his receipt marked `aligned`."""
    conn, cur, _, _ = scratch
    cur.execute("ALTER TABLE players ADD COLUMN madden_pgid INT")
    cur.execute("ALTER TABLE players ADD COLUMN full_name TEXT")
    cur.execute("UPDATE players SET madden_pgid = 100 + id, full_name = 'Player ' || id")
    _bootstrap(cur, 1, 2026, 101)                     # Tre Avery: two seasons behind the 2028 pass
    _bootstrap(cur, 2, 2027, 102)                     # developed by the roster query
    _bootstrap(cur, 3, 2027, 103)                     # no roster row: aligned, never developed
    snapshot = {"players": [_save_player(101, "Retired", "Tre", "Avery"),
                            _save_player(102, "PracticeSquad", "Live", "Player"),
                            _save_player(103, "Signed", "Aligned", "Player")],
                "league_settings": {}}
    seen = {}

    def fake_run(connection, season, **kwargs):
        seen["season"] = season
        seen["bases"] = kwargs["baseline_ratings"]
        return {"results": [{"player_id": 2, "target_ratings": dict(BASE), "position": "WR",
                             "target_band": dict(BAND)}]}

    monkeypatch.setattr("engines.progression.run_progression", fake_run)
    # The selection is what this test pins; the writer document is built from the same events elsewhere.
    monkeypatch.setattr(cp, "document_for_events", lambda events, snapshot: {"players": [], "records": []})

    prepared = cp.prepare_offseason_pass(cur, snapshot, 2028, source_fingerprint="builder-188-f2c")

    assert seen["season"] == 2028
    assert seen["bases"] == {2: BASE, 3: BASE}, "only states at season-1 reach the development pass; the straggler never does"
    assert prepared["stale_skipped"] == [], "an in-save straggler is caught up, not dropped"
    assert prepared["caught_up"] == [{"player_id": 1, "pgid": 101, "name": "Tre Avery", "catch_up_from": 2026}]
    assert "1" not in seen["bases"], "the catch-up is a zero-development receipt, never a run_progression row"
    assert [a["player_id"] for a in prepared["aligned"]] == [3]
    assert prepared["aligned"][0]["name"] == "Aligned Player" and prepared["aligned"][0]["pgid"] == 103
    events = state.load_events(cur, 3, 2027, status=None)
    assert events and events[-1]["metadata"]["aligned"] is True, "the alignment receipt says what it is"
    catch = state.load_events(cur, 1, 2028, status=None)
    assert len(catch) == 1 and catch[0]["metadata"]["aligned"] is True
    assert catch[0]["metadata"]["catch_up_from"] == 2026 and catch[0]["annual_deltas"] == {}
    assert catch[0]["candidate_base"] == BASE, "the save is the authority: no invented development"
    assert state.load_state(cur, 1)["application_season"] == 2026, "the straggler's state is left alone until ack"
    assert state.load_state(cur, 2)["application_season"] == 2027


@pytest.mark.integration
def test_offseason_pass_still_refuses_when_every_state_is_behind(scratch, monkeypatch):
    """The naming must not hide a real bootstrap failure: no state at season-1 is still a hard error."""
    conn, cur, _, _ = scratch
    cur.execute("ALTER TABLE players ADD COLUMN madden_pgid INT")
    cur.execute("UPDATE players SET madden_pgid = 100 + id")
    _bootstrap(cur, 1, 2026, 101)
    snapshot = {"players": [_save_player(101, "Retired", "Tre", "Avery")], "league_settings": {}}
    with pytest.raises(state.ProgressionStateError, match="explicit neutral bootstrap"):
        cp.prepare_offseason_pass(cur, snapshot, 2028, source_fingerprint="builder-188-f2c")
