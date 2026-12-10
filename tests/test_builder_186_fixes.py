"""Builder-186 fixes (board M-4306).

F1 — 2027 game records cover 123 of 272 regular-season games: the save reader read only the largest table named
SeasonGame, while Madden stores a season's overflow games one per further SeasonGame table. The reader side is
covered by pipeline/save_reader/test/game_tables.test.mjs. Here: the gates say which season they left out, and the
loader keys games by the reader's cross-table key.

F2 — the 2028 week-1 plan refused on one player whose progression state was stuck two seasons behind: the offseason
reconcile selected players by `players.madden_pgid` + a `player_seasons` row for the earned season, so a player with
state whose save link had been cleared, or who had no row for that season, was dropped silently for ever.
"""
import inspect
import json

import pytest

from engines import progression_checkpoint as cp
from engines import progression_state as state
from engines.tuning import decision_compare as dc
from pipeline import league_office as lo
from tests.test_progression_state import scratch  # isolated, guarded DSN/schema fixture


# ------------------------------------------------------------------------------------------------ F1 gates ----
def test_three_season_gate_names_a_dropped_season_and_its_reason():
    """A window must not read "1 of 3 seasons" with no reason when a season was dropped for a thin schedule."""
    gate = dc._three_season_gate(
        "A4.in_season", "In-season trades", {2027: 22}, (3, 25), (5, 21), "3-25 each season",
        dropped=["2026 (only 123 completed games, needs 256)"])
    assert gate.verdict == dc.INCOMPLETE, "one measured season stays INCOMPLETE, never FAIL on the mean"
    assert "left out of this gate" in gate.detail
    assert "2026" in gate.detail and "123 completed games" in gate.detail


def test_three_season_gate_keeps_its_verdict_when_every_season_is_dropped():
    gate = dc._three_season_gate(
        "A3.between_seasons", "HC changes", {}, (4, 10), (4, 10), "4-10",
        missing_detail="none of seasons 2026-2028 has a simulated season",
        dropped=["2027 (only 123 completed games, needs 256)"])
    assert gate.verdict == dc.NOT_MEASURED
    assert "123 completed games" in gate.detail


def test_dropped_season_reports_the_shortfall_only_below_the_floor():
    assert dc._dropped_season({"completed_games": 123}) == "only 123 completed games, needs 256"
    assert dc._dropped_season({"completed_games": 272}) is None
    # A season with no games at all was never simulated: it is not "short of games" and needs no 256 (M-4319 LOW-1).
    assert dc._dropped_season({}) == "not simulated"
    assert dc._dropped_note([]) == ""
    assert dc._dropped_note(["x"]) == "left out of this gate: x"


# ------------------------------------------------------------------------------------------------ F2 selection ----
def _state_with_receipt(cur, player_id=1, pgid=101, season=2026, base=None):
    base = base or {"Awareness": 70, "Speed": 88}
    band = {"technical": 85, "mental": 90}
    state.bootstrap_state(cur, player_id, season, base, band, "neutral-start", confidence=50, form_neutral=True)
    state.prepare_event(cur, player_id=player_id, earned_season=season, application_season=season,
                        kind="CHECKPOINT", ordinal="1", rules_version="v1", source_fingerprint="save",
                        base_revision=0, candidate_base=base, candidate_band=band, metadata={"pgid": pgid})
    return base


def _save_player(pgid=101, status="PracticeSquad", first="Neville", last="Hewitt"):
    return {"pgid": pgid, "status": status, "first_name": first, "last_name": last}


@pytest.mark.integration
def test_reconcile_players_finds_a_state_whose_save_link_was_cleared(scratch):
    """load_save clears `players.madden_pgid` when a slot's identity changes and reclaims it later; the player's own
    receipts still record the pgid, so the reconcile must not drop him (M-4306 F2, player 1628). The recovery needs
    the save's holder to be the same person (M-4319 F2b)."""
    conn, cur, _, _ = scratch
    cur.execute("ALTER TABLE players ADD COLUMN madden_pgid INT")
    cur.execute("ALTER TABLE players ADD COLUMN full_name TEXT")
    _state_with_receipt(cur, player_id=1, pgid=101)
    cur.execute("UPDATE players SET madden_pgid = NULL, full_name = 'Neville Hewitt' WHERE id = 1")
    snapshot = {"players": [_save_player(status="PracticeSquad")]}
    assert cp.reconcile_players(cur, snapshot) == {1: 101}
    # a save that no longer carries him is still left alone
    assert cp.reconcile_players(cur, {"players": [_save_player(pgid=999)]}) == {}


@pytest.mark.integration
def test_reconcile_players_never_adopts_a_draft_prospect_on_a_recycled_pgid(scratch):
    """M-4319 F2b: madden_tune_wndw's player 1057 Neville Hewitt had his state at pgid 2816, which the save now
    gives to Cody Knight, a 22-year-old Draft QB. The recovery adopted him (54 of 55 ratings differ) and the develop
    path would have written the veteran's targets onto the prospect's save row.

    The case is driven through whichever `reconcile_players` signature the checkout has, so on the pre-fix code the
    test fails on the adoption itself, not on the signature (audit-cp's parent-shape test, M-4345)."""
    conn, cur, _, _ = scratch
    cur.execute("ALTER TABLE players ADD COLUMN madden_pgid INT")
    cur.execute("ALTER TABLE players ADD COLUMN full_name TEXT")
    _state_with_receipt(cur, player_id=1, pgid=101)
    cur.execute("UPDATE players SET madden_pgid = NULL, full_name = 'Neville Hewitt' WHERE id = 1")
    knight = _save_player(pgid=101, status="Draft", first="Cody", last="Knight")
    saved = {101} if list(inspect.signature(cp.reconcile_players).parameters)[1] == "saved_pgids" else {
        "players": [knight]}
    assert cp.reconcile_players(cur, saved) == {}, f"adopted the Draft prospect: {cp.reconcile_players(cur, saved)}"
    # a non-Draft holder of the same slot is a different person too: the name still has to match
    vet = _save_player(pgid=101, status="Signed", first="Cody", last="Knight")
    assert cp.reconcile_players(cur, {"players": [vet]}) == {}
    # a slot with no name proves nothing either (M-4345's same_player_identity suspicion)
    nameless = _save_player(pgid=101, status="Signed", first="", last="")
    assert cp.reconcile_players(cur, {"players": [nameless]}) == {}
    # the same man in the same slot is still recoverable
    assert cp.reconcile_players(cur, {"players": [_save_player(status="Retired")]}) == {1: 101}


@pytest.mark.integration
def test_reconcile_players_never_takes_a_pgid_another_player_claims(scratch):
    """A genuinely reused PresentationId stays excluded: prepare_pass must keep refusing it, never adopt it."""
    conn, cur, _, _ = scratch
    cur.execute("ALTER TABLE players ADD COLUMN madden_pgid INT")
    _state_with_receipt(cur, player_id=1, pgid=101)
    cur.execute("UPDATE players SET madden_pgid = 101 WHERE id = 2")     # a live newcomer now owns the slot
    assert cp.reconcile_players(cur, {"players": [_save_player()]}) == {2: 101}


@pytest.mark.integration
def test_stale_alignment_rows_align_a_behind_player_from_the_save(scratch):
    conn, cur, _, _ = scratch
    cur.execute("ALTER TABLE players ADD COLUMN madden_pgid INT")
    base = _state_with_receipt(cur, player_id=1, pgid=101, season=2026)
    observed = {"ratings": {**base, "Awareness": base["Awareness"] + 1}, "position": "WR"}
    rows = cp.stale_alignment_rows(cur, {1: 101}, set(), {101: observed}, 2027, {1: base})
    assert len(rows) == 1 and rows[0]["player_id"] == 1
    assert rows[0]["target_ratings"] == observed["ratings"], "the save is authoritative: no invented development"
    assert rows[0]["target_band"] == {"technical": 85, "mental": 90}
    assert rows[0]["aligned"] is True, "the receipt is marked as an alignment, not development (M-4319 F2c)"
    # a player the roster query developed, or one already at the season, is never re-aligned
    assert cp.stale_alignment_rows(cur, {1: 101}, {1}, {101: observed}, 2027, {1: base}) == []
    assert cp.stale_alignment_rows(cur, {1: 101}, set(), {101: observed}, 2026, {1: base}) == []


# ------------------------------------------------------------------------------------------------ F2 wiring ----
class _SnapshotCur:
    """Just enough cursor for prepare_progression: no managed progression tables, so nothing is bootstrapped."""
    def execute(self, sql, params=None):
        self.sql = sql

    def fetchone(self):
        return (False,)


class _Deps:
    def __init__(self):
        self.seen = None

    def progression_offseason(self, cur, snapshot, target_season, source_fingerprint):
        self.seen = snapshot
        document = {"players": [], "records": []}
        return {"document": document, "event_ids": [] if False else [],
                "source_fingerprint": source_fingerprint,
                "edits_hash": lo.canonical_hash(document)}


def test_prepare_progression_keeps_a_retired_player_in_the_reconcile():
    """A retired player is still a row in the save and the writer accepts his rating edits; withholding him left 158
    states at 2026 and refused the whole 2028 WEEK 1 plan (M-4306 F2). Only a released player is withheld."""
    deps = _Deps()
    snapshot = {"players": [{"pgid": 111, "status": "Retired"}, {"pgid": 222, "status": "Signed"},
                            {"pgid": 333, "status": "Signed"}], "league_settings": {}}
    prepared, info = lo.prepare_progression(_SnapshotCur(), deps, snapshot, lo.OFFSEASON_START, 2026, 24,
                                            "f" * 64, released={222}, retired={111})
    assert prepared is not None
    assert [p["pgid"] for p in deps.seen["players"]] == [111, 333], "retired stays, released goes"
    assert info["kind"] == "OFFSEASON" and info["target_season"] == 2027
