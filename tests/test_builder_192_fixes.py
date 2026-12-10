"""Builder-192 fixes (board M-4372, the open MED and NITs of the `c28e0318` verdict M-4370).

NEW-A (MED) — `prepare_offseason_pass` refused the whole pass for a *bootstrap-seeded newcomer*: the watch
ingest seeds a never-tracked player at `setup_application_season(stage, season)` = `season + 1` at any offseason
stop after OFFSEASON_START, so when a failed OFFSEASON_START retried at a later stop, that newcomer read as
"ahead" and the retry refused whole (a refused retry is recorded as used and never runs again). The fix refuses
an ahead state only when the player has event history (this offseason produced it, or the application season was
set past the save, the `madden_tune_wndw` re-run); a bootstrap-only newcomer has no events by definition and is
named in the envelope as `ahead_skipped` and left out. The refusal also names and counts the whole ahead cohort
(NIT: it used to name only the first player).

The NITs pinned here: the `progression_state_check` docstring now names the in-save player with no ratings, and
the ambiguous-pgid warning names the pgid once (the conflict message already carries it).

Real-PG acceptance (the audit's own repro, `madden_tune_p6reh3` clone, one player's state deleted and the watch
ingest bootstrapping him at RESIGN/2028):
- on c28e0318 the retry REFUSES "player 2873 (pgid 2072) is reconciled at 2028 ...";
- on the fix the retry prepares the pass (3,097 events, 66 catch-ups on this clone), writes no event for 2873,
  leaves his state at 2028, and names him in `ahead_skipped`.
"""
import logging

import pytest

from engines import ovr_weights as ow
from engines import progression_checkpoint as cp
from engines import progression_state as state
from tests.test_form_engine import DOC, ratings_for
from tests.test_progression_state import scratch  # isolated, guarded DSN/schema fixture

BASE = ratings_for("WR", 75)
BAND = {"floor": ow.predict_ovr(DOC, "WR", BASE)[0] - 5, "spread": 3,
        "group_ceilings": {"physical": 90, "technical": ow.predict_ovr(DOC, "WR", BASE)[0],
                           "mental": ow.predict_ovr(DOC, "WR", BASE)[0]}}


def _bootstrap(cur, player_id, season, pgid):
    state.bootstrap_state(cur, player_id, season, BASE, BAND, "neutral-start", confidence=50, form_neutral=True)
    state.prepare_event(cur, player_id=player_id, earned_season=season, application_season=season, kind="CHECKPOINT",
                        ordinal="1", rules_version="v1", source_fingerprint="save", base_revision=0,
                        candidate_base=BASE, candidate_band=BAND, metadata={"pgid": pgid})


def _bootstrap_newcomer(cur, player_id, season):
    """A state the watch ingest seeds: no event history, which is exactly the bootstrap-only newcomer."""
    state.bootstrap_state(cur, player_id, season, BASE, BAND, "watch-ingest", confidence=61, form_neutral=True,
                          newcomer=True)


def _player(pgid, status, first, last, ratings=None):
    fields = cp.psave.ovr_fields(DOC, "WR", ratings or BASE, [], None)
    return {"pgid": pgid, "status": status, "first_name": first, "last_name": last,
            "ratings": dict(ratings or BASE), "position": "WR", "traits": {}, "confidence": 50,
            "dev_trait": "Normal", "overall": fields["OverallRating"], "archetype": fields["PlayerType"],
            "archetype_grades": [fields.get(f"OverallGrade{i}", 0) for i in range(5)]}


def _snapshot(*players):
    return {"players": [dict(p) for p in players], "league_settings": {}}


def _setup(monkeypatch, cur, states):
    """Players table + one bootstrap state per (player_id, season, pgid); no development run is allowed."""
    cur.execute("ALTER TABLE players ADD COLUMN madden_pgid INT")
    cur.execute("ALTER TABLE players ADD COLUMN full_name TEXT")
    cur.execute("UPDATE players SET madden_pgid = 100 + id, full_name = 'Player ' || id")
    cur.execute("""CREATE TABLE IF NOT EXISTS player_form (player_id INT, season INT, week INT, form NUMERIC,
                   overlay JSONB, UNIQUE(player_id,season,week))""")
    for player_id, season, pgid in states:
        _bootstrap(cur, player_id, season, pgid)

    def refuse(*args, **kwargs):
        raise AssertionError("prepare_offseason_pass developed a player it should not have")

    monkeypatch.setattr("engines.progression.run_progression", refuse)


def _one_result(player_id, *rest):
    return {"results": [{"player_id": player_id, "target_ratings": dict(BASE), "position": "WR",
                         "target_band": dict(BAND)}]}


# ------------------------------------------------------------------ NEW-A: bootstrap newcomer ahead, retry runs ----
@pytest.mark.integration
def test_retry_leaves_a_bootstrap_newcomer_ahead_and_names_him(scratch, monkeypatch):
    """The failed-OFFSEASON_START retry at a later stop: a newcomer the watch ingest seeded at season+1 has no
    events, so the retry must not refuse the whole pass. He is named in `ahead_skipped`, gets no event, and his
    state is untouched; the season-1 cohort is prepared and the state 3 behind is caught up."""
    conn, cur, _, _ = scratch
    _setup(monkeypatch, cur, [(2, 2027, 102), (3, 2025, 103)])   # 2 is the cohort; 3 is three seasons behind
    _bootstrap_newcomer(cur, 1, 2028)                            # the newcomer, seeded ahead at RESIGN
    ratings = {**BASE, "Speed": BASE["Speed"] - 1}
    snap = _snapshot(_player(101, "Signed", "Rookie", "Newcomer", ratings),
                     _player(102, "Signed", "Cohort", "Player"),
                     _player(103, "PracticeSquad", "Behind", "Player", ratings))
    monkeypatch.setattr("engines.progression.run_progression",
                        lambda connection, season, **kw: _one_result(2))
    monkeypatch.setattr(cp, "document_for_events", lambda events, snapshot: {"players": [], "records": []})

    prepared = cp.prepare_offseason_pass(cur, snap, 2028, source_fingerprint="builder-192-retry",
                                         replace_prepared=True)

    ahead = prepared["ahead_skipped"]
    assert [row["player_id"] for row in ahead] == [1], "the bootstrap newcomer must be the one left out"
    assert ahead[0]["pgid"] == 101 and ahead[0]["name"] == "Rookie Newcomer"
    assert ahead[0]["state_season"] == 2028 and "bootstrap-seeded newcomer" in ahead[0]["reason"]
    assert state.load_events(cur, 1, 2028, status=None) == [], "the newcomer got an event the pass did not earn"
    assert state.load_state(cur, 1)["application_season"] == 2028, "his state is left alone, not moved or deleted"
    assert prepared["caught_up"] == [{"player_id": 3, "pgid": 103, "name": "Behind Player",
                                      "catch_up_from": 2025}]
    cohort_events = state.load_events(cur, 2, 2027, status=None)
    assert [e["kind"] for e in cohort_events].count("OFFSEASON") == 1, "the season-1 cohort was prepared"
    assert len(state.load_events(cur, 3, 2028, status=None)) == 1, "the 3-behind straggler was caught up"


@pytest.mark.integration
def test_retry_still_refuses_an_ahead_state_with_event_history_and_names_the_cohort(scratch, monkeypatch):
    """M-4344 NEW-2 stays: an ahead state the offseason produced (receipts) still refuses, and the message names
    and counts the whole cohort instead of only the first player."""
    conn, cur, _, _ = scratch
    _setup(monkeypatch, cur, [(1, 2028, 101), (3, 2028, 103), (2, 2027, 102)])
    snap = _snapshot(_player(101, "Signed", "Applied", "Player"),
                     _player(103, "Signed", "Second", "Ahead"),
                     _player(102, "Signed", "Cohort", "Player"))
    with pytest.raises(state.ProgressionStateError) as caught:
        cp.prepare_offseason_pass(cur, snap, 2028, source_fingerprint="builder-192-ahead",
                                  replace_prepared=True)
    message = str(caught.value)
    assert message.startswith("2 players are reconciled ahead of the 2027->2028 offseason being prepared")
    assert "player 1 (pgid 101, Applied Player) at 2028" in message
    assert "player 3 (pgid 103, Second Ahead) at 2028" in message
    assert "reconcile each ahead state back to 2027" in message
    assert not [e for e in state.load_events(cur, 2, 2027, status=None) if e["kind"] == "OFFSEASON"], \
        "a refused pass writes no partial pass"


# -------------------------------------------------------------------------------------- NIT: one pgid in a line ----
@pytest.mark.integration
def test_ambiguous_pgid_warning_names_the_pgid_once(scratch, caplog):
    """The conflict message already says "pgid N: 2 live players"; the warning must not repeat the pgid."""
    conn, cur, _, _ = scratch
    cur.execute("ALTER TABLE players ADD COLUMN madden_pgid INT")
    snap = _snapshot(_player(101, "Signed", "One", "Holder"), _player(101, "Signed", "Two", "Holder"))
    with caplog.at_level(logging.WARNING, logger="engines.progression_checkpoint"):
        cp.reconcile_players(cur, snap)
    lines = [r.getMessage() for r in caplog.records if "out of the lookup" in r.getMessage()]
    assert len(lines) == 1 and lines[0].count("pgid 101") == 1, lines
    assert "2 live players" in lines[0]
