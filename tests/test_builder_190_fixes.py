"""Builder-190 fixes (board M-4350, the progression slice of the `a583802b` verdict M-4344).

NEW-1 (HIGH) — a state 2 or more seasons behind still refused the 2028 WEEK 1 plan after the 2028 offseason
skipped it (player 1628 on the p6reh3/p6window clones): `prepare_offseason` can only reconcile a state at
`season - 1`, and nothing at weekly time catches a straggler up. The pass now files a zero-development
catch-up receipt for an in-save state 2+ seasons behind — the save's own ratings as the target, `aligned: true`,
`catch_up_from` — so the week-1 plan can run. An in-save player the snapshot has no ratings for is named, not
invented.

NEW-2 (LOW) — `ahead` states were treated like `behind` and skipped, so re-running an already-applied offseason
prepared a partial pass (67 events, 2,987 warnings on madden_tune_wndw) instead of refusing.

LOW (audit-c1) — no test covered decision_compare's `fa_c_dropped`: a season dropped for a thin or unplayed
schedule must be named in the gate detail, never counted as a roster-observation gap (code is correct at
`a583802b`; this file pins it, and it fails on `7d5ef122`, whose `_dropped_season` reads a 0-game season as
"only 0 completed games").
"""
import copy

import pytest

from engines import ovr_weights as ow
from engines import progression_checkpoint as cp
from engines import progression_state as state
from engines.tuning import decision_compare as dc
from tests.test_decision_compare import observed, targets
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


def _save_player(pgid, status, first, last):
    fields = cp.psave.ovr_fields(DOC, "WR", BASE, [], None)
    return {"pgid": pgid, "status": status, "first_name": first, "last_name": last,
            "ratings": dict(BASE), "position": "WR", "traits": {}, "confidence": 50, "dev_trait": "Normal",
            "overall": fields["OverallRating"], "archetype": fields["PlayerType"],
            "archetype_grades": [fields.get(f"OverallGrade{i}", 0) for i in range(5)]}


def _snapshot(*players):
    return {"players": [dict(p) for p in players], "league_settings": {}}


def _player(pgid, status, first, last, ratings=None):
    p = _save_player(pgid, status, first, last)
    if ratings is not None:
        p["ratings"] = dict(ratings)
        fields = cp.psave.ovr_fields(DOC, p["position"], p["ratings"], [], None)
        p["overall"], p["archetype"] = fields["OverallRating"], fields["PlayerType"]
        p["archetype_grades"] = [fields.get(f"OverallGrade{i}", 0) for i in range(5)]
    return p


def _catch_up_ratings():
    """The save's own ratings: deliberately different from the stored 2026 base, so a real write would show."""
    return {**BASE, "Speed": BASE["Speed"] - 1}


def _apply_document(document, prior):
    """The save after the writer applies a progression document, by pgid (the 1-player helper generalised)."""
    out = copy.deepcopy(prior)
    by_pgid = {p["pgid"]: p for p in out["players"]}
    for edit in document["players"]:
        p = by_pgid[edit["pgid"]]
        for field, value in edit["set"].items():
            if field in ("ExperiencePoints", "SkillPoints"):
                continue
            if field.startswith("OverallGrade"):
                p["archetype_grades"][int(field.removeprefix("OverallGrade"))] = value
            elif field == "OverallRating":
                p["overall"] = value
            elif field == "PlayerType":
                p["archetype"] = value
            elif field == "ConfidenceRating":
                p["confidence"] = value
            elif field == "TraitDevelopment":
                p["dev_trait"] = value
            elif field.endswith("Rating"):
                p["ratings"][field.removesuffix("Rating")] = value
    return out


def _setup(monkeypatch, cur, states):
    """Players table + one bootstrap state per (player_id, season, pgid); no development run is allowed."""
    cur.execute("ALTER TABLE players ADD COLUMN madden_pgid INT")
    cur.execute("ALTER TABLE players ADD COLUMN full_name TEXT")
    cur.execute("UPDATE players SET madden_pgid = 100 + id, full_name = 'Player ' || id")
    cur.execute("""CREATE TABLE IF NOT EXISTS player_form (player_id INT, season INT, week INT, form NUMERIC,
                   overlay JSONB, UNIQUE(player_id,season,week))""")
    for player_id, season, pgid in states:
        _bootstrap(cur, player_id, season, pgid)

    def refuse(*args, **kwargs):                       # the development pass must never be reached
        raise AssertionError("prepare_offseason_pass developed a player it should not have")

    monkeypatch.setattr("engines.progression.run_progression", refuse)


# ------------------------------------------------------------------------------------- NEW-2 (ahead) ----
@pytest.mark.integration
def test_offseason_refuses_a_state_ahead_of_the_season(scratch, monkeypatch):
    """NEW-2: a re-run offseason after rollover used to skip 2,987 ahead states and prepare 67 events with a
    warning each. It must refuse, naming a player, instead of preparing a partial pass."""
    conn, cur, _, _ = scratch
    _setup(monkeypatch, cur, [(1, 2028, 101), (2, 2027, 102)])   # 1 already applied 2028, 2 reconciles
    snap = _snapshot(_player(101, "Signed", "Applied", "Player"),
                     _player(102, "Signed", "Behind", "Player"))
    with pytest.raises(state.ProgressionStateError,
                       match=r"player 1 \(pgid 101, Applied Player\) is reconciled at 2028, ahead of the 2027->2028"):
        cp.prepare_offseason_pass(cur, snap, 2028, source_fingerprint="builder-190-ahead")
    # Nothing was prepared for the state that is legitimately at season-1 either: the pass refuses whole.
    assert not [e for e in state.load_events(cur, 2, 2027, status=None) if e["kind"] == "OFFSEASON"]


# ------------------------------------------------------------------------------------- NEW-1 (behind) ----
@pytest.mark.integration
def test_catch_up_receipt_is_zero_development_and_marked(scratch, monkeypatch):
    """NEW-1: an in-save state at 2026 gets a receipt that only moves his season forward, with the save's own
    ratings as the target; a 2+-behind player the save has no ratings for is named instead of invented."""
    conn, cur, _, _ = scratch
    _setup(monkeypatch, cur, [(1, 2026, 101), (2, 2027, 102)])

    def fake_run(connection, season, **kwargs):
        assert 1 not in kwargs["baseline_ratings"], "a catch-up is never a development row"
        return {"results": [{"player_id": 2, "target_ratings": dict(BASE), "position": "WR",
                             "target_band": dict(BAND)}]}

    monkeypatch.setattr("engines.progression.run_progression", fake_run)
    monkeypatch.setattr(cp, "document_for_events", lambda events, snapshot: {"players": [], "records": []})
    ratings = _catch_up_ratings()
    unrated = _player(103, "Retired", "No", "Ratings")
    unrated.pop("ratings")
    snap = _snapshot(_player(101, "PracticeSquad", "Seth", "McGowan", ratings),
                     _player(102, "Signed", "Live", "Player"), unrated)
    _bootstrap(cur, 3, 2026, 103)

    prepared = cp.prepare_offseason_pass(cur, snap, 2028, source_fingerprint="builder-190-catch-up")

    events = state.load_events(cur, 1, 2028, status=None)
    assert len(events) == 1, "the in-save straggler got no catch-up receipt"
    receipt = events[0]
    assert receipt["kind"] == "OFFSEASON" and receipt["ordinal"] == "catch-up:2026"
    assert receipt["metadata"]["aligned"] is True and receipt["metadata"]["catch_up_from"] == 2026
    assert receipt["metadata"]["annual_start"] == ratings
    assert receipt["candidate_base"] == ratings, "the save is the authority: no invented development"
    assert receipt["annual_deltas"] == {} and receipt["overlay"] == {}
    assert receipt["evidence_purpose"] == "offseason-catch-up"
    assert prepared["caught_up"] == [{"player_id": 1, "pgid": 101, "name": "Seth McGowan",
                                      "catch_up_from": 2026}]
    assert [row["player_id"] for row in prepared["stale_skipped"]] == [3]
    assert "no ratings" in prepared["stale_skipped"][0]["reason"]
    assert state.load_state(cur, 1)["application_season"] == 2026, "nothing moves before acknowledgement"
    assert state.load_state(cur, 2)["application_season"] == 2027


@pytest.mark.integration
def test_offseason_catch_up_lets_the_week_one_plan_run(scratch, monkeypatch):
    """NEW-1 acceptance gate: offseason 2028 -> acknowledge -> the same player has a 2028 row with his linked
    pgid -> the 2028 week-1 plan must not raise, and his state is at 2028.

    On the pre-fix code the pass skips player 1, the acknowledgement leaves his state at 2026, and the week-1
    plan refuses the whole league with `player 1 (pgid 101, ...) is still reconciled at 2026`.
    """
    conn, cur, _, _ = scratch
    _setup(monkeypatch, cur, [(1, 2026, 101), (2, 2027, 102)])

    def fake_run(connection, season, **kwargs):
        return {"results": [{"player_id": 2, "target_ratings": dict(BASE), "position": "WR",
                             "target_band": dict(BAND)}]}

    monkeypatch.setattr("engines.progression.run_progression", fake_run)
    ratings = _catch_up_ratings()
    snap = _snapshot(_player(101, "PracticeSquad", "Seth", "McGowan", ratings),
                     _player(102, "Signed", "Live", "Player"))

    prepared = cp.prepare_offseason_pass(cur, snap, 2028, source_fingerprint="builder-190-off")
    cp.acknowledge_pass(cur, prepared, _apply_document(prepared["document"], snap),
                        output_fingerprint="builder-190-out", writer_verified=True)
    assert state.load_state(cur, 1)["application_season"] == 2028
    assert state.load_state(cur, 1)["base_ratings"] == ratings
    assert state.load_state(cur, 2)["application_season"] == 2028

    # The 2028 WEEK 1 plan: the same two players are in it, and neither state is stale any more.
    inputs = {1: {"pgid": 101, "player_games": [], "team_games": [], "position": "WR"},
              2: {"pgid": 102, "player_games": [], "team_games": [], "position": "WR"}}
    monkeypatch.setattr("engines.progression_inputs.fetch_inputs", lambda *args: inputs)
    monkeypatch.setattr(cp.form, "weekly_form", lambda *args: {})
    plan = cp.prepare_weekly_pass(cur, snap, 2028, 1, source_fingerprint="builder-190-wk1")
    assert len(plan["event_ids"]) == 2


# ------------------------------------------------------------------- LOW: fa_c_dropped (decision_compare) ----
def _fa_in_season():
    measurable = {"completed_games": 285, "team_games": 320, "per_team_game": 0.0625,
                  "ticks_observed": 26, "min_tick": 1, "max_gap": 1, "max_tick": 26}
    by_season = {2025: {"completed_games": 0}, 2026: dict(measurable), 2027: {"completed_games": 123}}
    return {"in_season": by_season}


def _fa1c(report):
    return next(g for g in report.gates if g.code == "FA-1c")


def test_fa1c_names_a_dropped_season_and_never_calls_it_an_observation_gap():
    """The report-only branch: a season with no games is "not simulated", a thin one names its shortfall, and
    neither is reported as an in-season roster-observation gap (audit-c1 LOW; code fixed at a583802b)."""
    gate = _fa1c(dc.compare_decisions(observed(fa_resolution=_fa_in_season()), targets()))
    assert gate.verdict == dc.REPORT_ONLY
    assert ("left out of this gate: 2025 (not simulated); "
            "2027 (only 123 completed games, needs 256)") in gate.detail
    assert "roster observation ticks" not in gate.detail, "a dropped season is not an observation gap"


def test_fa1c_gated_branch_names_the_same_dropped_seasons():
    """The gated branch keeps the same line, beside its "1 of 3 seasons" verdict."""
    gated = targets()
    gated["in_season_signings"] = {"available": True, "rate": {"median": 0.0625, "lo": 0.05, "hi": 0.07}}
    gate = _fa1c(dc.compare_decisions(observed(fa_resolution=_fa_in_season()), gated))
    assert gate.verdict == dc.INCOMPLETE
    assert "1 of 3 seasons" in gate.detail
    assert "2025 (not simulated)" in gate.detail and "2027 (only 123 completed games, needs 256)" in gate.detail
    assert "roster observation ticks" not in gate.detail
